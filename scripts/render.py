#!/usr/bin/env python3
"""Fill a LaTeX calibration template and compile the certificate PDF.

The template is a complete LaTeX ``.tex`` file with ``{{TOKEN}}``
placeholders. ``[[SECTION_BEGIN]] ... [[SECTION_END]]`` blocks repeat per
report section; ``[[ROWS_BEGIN]] ... [[ROWS_END]]`` blocks (or
``[[ROWS_BEGIN:GROUP]]``) repeat per data row. Values are LaTeX-escaped and
compiled with Tectonic; XeLaTeX is a fallback when Tectonic is unavailable or
fails. Only the PDF is delivered.

Usage:
    python render.py --input input.json --result result.json \
        --out Laporan_919974.pdf [--template path.tex]
"""

import argparse
import atexit
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date

from compute import normalize_sections, require_release_lock, section_view

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BASE = os.path.join(ROOT, "assets", "base_template.tex")
MAX_ROWS = 10
MAX_RAW_SLOTS = 10
LATEX_TIMEOUT = 900
TECTONIC_TIMEOUT = LATEX_TIMEOUT
XELATEX_PASSES = 2
XELATEX_DROP_PACKAGES = {"inputenc", "fontenc", "lmodern", "helvet"}

SECTION_BEGIN = "[[SECTION_BEGIN]]"
SECTION_END = "[[SECTION_END]]"
TOKEN_RE = re.compile(r"\{\{([A-Z0-9_]+)\}\}")
SECTION_BLOCK_RE = re.compile(
    r"\[\[SECTION_BEGIN\]\](.*?)\[\[SECTION_END\]\]", re.S
)
ROWS_BLOCK_RE = re.compile(
    r"\[\[ROWS_BEGIN(?::([A-Za-z0-9_]+))?\]\](.*?)\[\[ROWS_END\]\]",
    re.S,
)

# ---------------------------------------------------------------- format

def fmt(value, decimals=None):
    if value is None:
        return "N/A"
    if decimals is None:
        return f"{value:g}"
    if abs(value) < 0.5 * 10 ** (-decimals):
        value = 0.0
    return f"{value:.{decimals}f}"


def fmt_u(value):
    if value is None:
        return "N/A"
    if value == 0:
        return "0"
    places = 1 - math.floor(math.log10(abs(value)))
    places = max(places, 0)
    return f"{value:.{places}f}"


def fmt_date(text):
    if not text:
        return "-"
    try:
        return date.fromisoformat(str(text)).strftime("%d-%m-%y")
    except ValueError:
        return str(text)


UNIT_MAP = {
    "deg c": "\u00b0C", "deg f": "\u00b0F", "c": "\u00b0C", "f": "\u00b0F",
    "celsius": "\u00b0C", "celcius": "\u00b0C", "fahrenheit": "\u00b0F",
    "deg r": "\u00b0R", "kelvin": "K",
}


def unit_text(unit):
    if unit is None:
        return ""
    text = str(unit).strip()
    return UNIT_MAP.get(text.lower(), text)


def res_text(res, unit):
    if res is None or res == "":
        return "-"
    return f"{res:g} {unit_text(unit)}".strip()


def env_text(block, unit):
    if not block:
        return "N/A"
    dec = block.get("decimals")
    block_unit = unit_text(block.get("unit") or unit)
    text = f"{fmt(block['mean'], dec)} \u00b1 {fmt_u(block['U_report'])}"
    return f"{text} {block_unit}".strip()


def env_tokens(env, unit):
    """Placeholders for environment raw readings, mean, U, unit, count, res."""
    values = {}
    specs = (
        ("temperature", "SUHU", "ENV_TEMP", unit),
        ("humidity", "RH", "ENV_RH", "%RH"),
    )
    for key, prefix, alias, default_unit in specs:
        block = (env or {}).get(key)
        if not block:
            entries = {name: "N/A" for name in (
                "RAW", "MEAN", "U", "UNIT", "N", "RES",
            )}
        else:
            dec = block.get("decimals")
            readings = block.get("readings") or []
            resolution = block.get("resolution")
            entries = {
                "RAW": (
                    ", ".join(fmt(item, dec) for item in readings)
                    if readings else "N/A"
                ),
                "MEAN": fmt(block.get("mean"), dec),
                "U": fmt_u(block.get("U_report")),
                "UNIT": unit_text(block.get("unit") or default_unit),
                "N": str(block.get("n", len(readings))),
                "RES": fmt(resolution, dec) if resolution is not None else "N/A",
            }
        for name, value in entries.items():
            values[f"{prefix}_{name}"] = value
            values[f"{alias}_{name}"] = value
    return values


def correction_standards(standards):
    return [std for std in standards
            if std.get("role", "standard") == "standard"]


def pick_raw_side(data, point):
    """Choose the side shown by generic RAW tokens.

    Explicit repeatability source wins. Otherwise use the side that actually
    has repeats; when both sides repeat, UUT is the default. The report prints
    RAW_SIDE so the reviewer knows which readings are shown.
    """
    uuts = point.get("uut_readings", [])
    stds = point.get("std_readings", [])
    sources = [
        str(comp.get("source") or "")
        for comp in (data.get("components", []) or [])
    ]
    if "uut_repeatability" in sources and len(uuts) > 1:
        return "UUT", uuts
    if "std_repeatability" in sources and len(stds) > 1:
        return "Standard", stds
    if len(uuts) > 1 and len(stds) <= 1:
        return "UUT", uuts
    if len(stds) > 1 and len(uuts) <= 1:
        return "Standard", stds
    if len(uuts) > 1:
        return "UUT", uuts
    if stds:
        return "Standard", stds
    return "UUT", uuts


def instrument_text(standards, roles=None):
    parts = []
    for std in standards:
        role = std.get("role", "standard")
        if roles is not None and role not in roles:
            continue
        parts.append(
            f"{std.get('nama') or '-'} - Nomet : {std.get('nomet') or '-'}"
            f" - No Cert : {std.get('no_cer') or '-'}"
            f" - Due date : {fmt_date(std.get('due'))}"
            f" - traceable through : {std.get('traceable') or '-'}"
        )
    return "\n".join(parts) if parts else "N/A"

def strip_latex_comments(text):
    """Drop unescaped ``%`` comments (including the newline they consume)."""
    out = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\\":
            out.append(char)
            if index + 1 < length:
                out.append(text[index + 1])
                index += 2
            else:
                index += 1
            continue
        if char == "%":
            while index < length and text[index] != "\n":
                index += 1
            if index < length:
                index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


ESCAPED_TOKEN_RE = re.compile(r"\\\{\\\{([^{}\n]+?)\\\}\\\}")
RAW_TOKEN_RE = re.compile(r"\{\{([^{}\n]+?)\}\}")
BRACKET_MARKER_RE = re.compile(r"\[\[([^\[\]\n]*)\]\]")
WRAPPED_MARKER_RE = re.compile(
    r"\{\\[A-Za-z]+\s*(\[\[(?:SECTION_BEGIN|SECTION_END|"
    r"ROWS_BEGIN(?::[A-Za-z0-9_]+)?|ROWS_END)\]\])\s*\}\s*(?:\\\\)?"
)


def normalize_template_syntax(text):
    """Accept LaTeX-escaped placeholders and wrapped marker lines.

    Editors/exporters sometimes escape ``{{TOKEN}}`` as
    ``\\{\\{TOKEN\\}\\}``, write marker underscores as ``\\_``, or wrap a
    marker in a hidden text group such as ``{\\tiny[[SECTION_BEGIN]]\\n}\\\\``.
    Normalize only those forms so the rest of the LaTeX source stays
    untouched.
    """
    def fix_token(match):
        return "{{" + match.group(1).replace("\\_", "_") + "}}"

    def fix_brackets(match):
        return "[[" + match.group(1).replace("\\_", "_") + "]]"

    text = ESCAPED_TOKEN_RE.sub(fix_token, text)
    text = RAW_TOKEN_RE.sub(fix_token, text)
    text = BRACKET_MARKER_RE.sub(fix_brackets, text)
    return WRAPPED_MARKER_RE.sub(lambda match: match.group(1) + "\n", text)


def load_template(path):
    """Read, strip comments, and normalize a LaTeX ``.tex`` template."""
    if not str(path).lower().endswith(".tex"):
        raise SystemExit(
            "Template must be a LaTeX .tex file; DOCX templates are no "
            f"longer supported: {path}"
        )
    try:
        with open(path, encoding="utf-8-sig") as handle:
            source = handle.read()
    except OSError as exc:
        raise SystemExit(f"Could not read LaTeX template {path}: {exc}")
    return normalize_template_syntax(strip_latex_comments(source))


# ---------------------------------------------------------------- values

MISSING_MARKERS = ("-", "N/A")


class ExplicitValue(str):
    """Input text explicitly set to '-' or 'N/A', not a generated fallback."""


# Backward-compatible name for callers/tests that use the old marker class.
ExplicitNA = ExplicitValue


def explicit_text(value):
    """Mark explicit '-' / 'N/A' input so preflight can tell it from a default."""
    if isinstance(value, str) and value.strip() in MISSING_MARKERS:
        return ExplicitValue(value)
    return value


def mark_explicit(raw, rendered):
    """Mark a derived value when its raw input was an explicit missing marker."""
    if isinstance(raw, str) and raw.strip() in MISSING_MARKERS:
        return ExplicitValue(str(rendered))
    return rendered


def input_text(mapping, key, default="-"):
    """Return an explicit input marker when the field exists, else the default."""
    if isinstance(mapping, dict) and key in mapping:
        return explicit_text(mapping[key])
    return default


def build_values(data, result):
    uut = data.get("uut", {})
    uut_res = result.get("uut", {}).get("resolusi")
    conversion = data.get("conversion") or {}
    unit_source = data.get("unit") or conversion.get("to")
    unit = (
        explicit_text(unit_text(unit_source))
        if unit_source else unit_text("\u00b0C")
    )
    points = result.get("points", [])
    setpoints = ", ".join(f"{p['setpoint']:g}" for p in points)
    conformity = result.get("conformity", {})
    overall = result.get("overall", "NO_CONFORMITY")

    if conformity.get("enabled"):
        if overall == "PASS":
            conformity_text = "PASS [X]     FAIL [ ]"
        elif overall == "FAIL":
            conformity_text = "PASS [ ]     FAIL [X]"
        elif overall == "INDETERMINATE":
            conformity_text = "PASS [ ]     FAIL [ ]     INDETERMINATE"
        else:
            conformity_text = "PASS [ ]     FAIL [ ]"
        mode = conformity.get("mode")
        if conformity.get("rule_text"):
            rule = conformity["rule_text"]
        elif mode == "simple":
            rule = ("Decision rule: simple acceptance. "
                    "Pass if |result| <= tolerance.")
        else:
            rule = ("Decision rule: guard band (ILAC-G8). "
                    "Pass if |result| <= tolerance - w; "
                    "fail if |result| > tolerance + w.")
    else:
        conformity_text = "Conformity assessment not requested."
        rule = ""

    tolerance = conformity.get("tolerance")
    tolerance_percent = conformity.get("tolerance_percent")
    if not conformity.get("enabled"):
        tol_text = ""
    elif tolerance_percent is not None:
        tol_text = (
            f"Acceptable tolerance: \u00b1 {tolerance_percent:g}% of setpoint"
        )
    elif tolerance is not None:
        tol_text = f"Acceptable tolerance: \u00b1 {tolerance:g} {unit}".strip()
    else:
        tol_text = "Acceptable tolerance: -"

    # The report certificate number is assigned by the lab and supplied by the
    # user. Never derive it from the instrument or a standard certificate.
    cert_raw = (
        data.get("cert_no")
        or (data.get("lab") or {}).get("cert_no")
    )
    cert_no = explicit_text(cert_raw) if cert_raw else "-"

    accreditation = result.get("accreditation") or {}
    show_logo = bool(accreditation.get("show_logo"))
    any_out_of_scope = show_logo and any(
        not point.get("in_scope") for point in points
    )
    scope_note = (
        "* Setpoint not part of accreditation scope" if any_out_of_scope else ""
    )
    footnote_items = [data.get("footnote", "")] + list(result.get("warnings", []))
    footnote_joined = " ".join(
        str(item) for item in footnote_items if item
    )
    if scope_note and "* Setpoint not part of" not in footnote_joined:
        footnote_joined = (footnote_joined + " " + scope_note).strip()

    # Free-text reference supplied by the user for the report only. It is not
    # looked up, validated, or used in any calculation.
    extra_reference = data.get("additional_reference")
    if extra_reference in (None, ""):
        extra_reference = uut.get("additional_reference")
    if isinstance(extra_reference, (list, tuple)):
        extra_reference = ", ".join(str(item) for item in extra_reference if item)
    additional_reference_text = (
        mark_explicit(
            extra_reference, str(extra_reference).strip() if extra_reference else "-"
        )
    )

    baro_value = input_text(data, "barometer", "N/A")
    grav_value = input_text(data, "gravitation", "N/A")

    quantity_raw = data.get("quantity")
    if quantity_raw:
        besaran_value = explicit_text(quantity_raw)
    elif (result.get("profile") or "general") != "general" and result.get("quantity"):
        besaran_value = result.get("quantity")
    else:
        besaran_value = "-"

    std_certs = [
        str(s.get("no_cer"))
        for s in correction_standards(data.get("standards", []))
        if s.get("no_cer")
    ]
    std_no_cert = ", ".join(std_certs) or "-"
    if std_certs and all(item.strip() in MISSING_MARKERS for item in std_certs):
        std_no_cert = ExplicitValue(std_no_cert)

    referensi_raw = uut.get("referensi")
    setpoint_raw = uut.get("setpoint")
    proc_raw = (data.get("lab") or {}).get("procedure")
    uut_cert_raw = uut.get("no_cer") or uut.get("no_cert")

    values = {
        "NOMET": input_text(uut, "nomet", "-"),
        "NAMA": input_text(uut, "nama", "-"),
        "MEREK": input_text(uut, "merek", "-"),
        "RANGE": input_text(uut, "range", "-"),
        "SETPOINT": (
            explicit_text(setpoint_raw) if setpoint_raw else (setpoints or "-")
        ),
        "SN": input_text(uut, "sn", "-"),
        "TIPE": input_text(uut, "tipe", "-"),
        "RESOLUSI": res_text(uut_res, unit),
        "REFERENSI": explicit_text(referensi_raw) if referensi_raw else "-",
        "ADDITIONAL_REFERENCE": additional_reference_text,
        "REFERENSI_TAMBAHAN": additional_reference_text,
        "ALAMAT": input_text(uut, "alamat", "-"),
        "PELANGGAN": input_text(uut, "pelanggan", "-"),
        "TGL_TERIMA": mark_explicit(
            uut.get("tanggal_terima"), fmt_date(uut.get("tanggal_terima"))
        ),
        "TGL_KAL": mark_explicit(
            uut.get("tanggal_kalibrasi"), fmt_date(uut.get("tanggal_kalibrasi"))
        ),
        "TEKNISI": input_text(uut, "teknisi", "-"),
        "APPROVER": input_text(uut, "approver", "-"),
        "LOKASI": input_text(uut, "lokasi", "On Site"),
        "SUHU": env_text(result.get("environment", {}).get("temperature"), unit),
        "RH": env_text(result.get("environment", {}).get("humidity"), "%RH"),
        "BARO": baro_value,
        "GRAV": grav_value,
        "BESARAN": besaran_value,
        "INPUT_TYPE": input_text(data, "input_type", "-"),
        "UNIT": unit,
        "RESULT_LABEL": "Correction" if result.get("result_mode") == "correction"
                        else "Deviation",
        "INSTRUMEN": instrument_text(data.get("standards", [])),
        "INSTRUMEN_KOREKSI": instrument_text(
            data.get("standards", []), roles=("standard",)
        ),
        "INSTRUMEN_ENV": instrument_text(
            data.get("standards", []), roles=("environment",)
        ),
        "PROSEDUR": input_text(data.get("lab") or {}, "procedure", "-"),
        "TOLERANSI": tol_text,
        "CONFORMITY": conformity_text,
        "RULE": rule,
        "FOOTNOTE": explicit_text(footnote_joined),
        "SCOPE_NOTE": scope_note,
        "ACCREDITATION_NOTE": scope_note,
        "DOC_NO": input_text(data.get("lab") or {}, "doc_no", ""),
        "STD_LIST": ", ".join(
            str(s.get("nomet"))
            for s in correction_standards(data.get("standards", []))
        ),
        "NO_CERT": cert_no,
        "CERT_NO": cert_no,
        "STD_NO_CERT": std_no_cert,
        "UUT_NO_CERT": explicit_text(uut_cert_raw) if uut_cert_raw else "-",
        "LOGO": "",
    }
    values.update(env_tokens(result.get("environment", {}), unit))
    proc_explicit = (
        isinstance(proc_raw, str) and proc_raw.strip() in MISSING_MARKERS
    )
    for token, value in (result.get("profile_tokens") or {}).items():
        if (
            token in ("REFERENSI", "PROSEDUR")
            and proc_explicit
            and isinstance(value, str)
            and value.strip() == proc_raw.strip()
        ):
            value = ExplicitValue(value)
        values[token] = value

    for index, point in enumerate(points, start=1):
        dec = point.get("decimals", {})
        uut_dec = dec.get("uut")
        std_dec = dec.get("std")
        res_dec = dec.get("result")
        stds = point.get("std_readings", [])
        uuts = point.get("uut_readings", [])
        raw_side, raw_values = pick_raw_side(data, point)
        raw_dec = uut_dec if raw_side == "UUT" else std_dec
        values[f"R{index}_RAW_SIDE"] = raw_side
        values[f"R{index}_RAW_UNIT"] = unit
        values[f"R{index}_RAW_COUNT"] = str(len(raw_values))
        values[f"R{index}_RAW_MEAN"] = (
            fmt(sum(raw_values) / len(raw_values), raw_dec)
            if raw_values else "-"
        )
        in_scope = bool(point.get("in_scope"))
        out_marked = show_logo and not in_scope
        values[f"R{index}_NO"] = str(index)
        values[f"R{index}_SP"] = (
            ("* " if out_marked else "") + f"{point['setpoint']:g}"
        )
        values[f"R{index}_MARK"] = "*" if out_marked else ""
        values[f"R{index}_IN_SCOPE"] = "Y" if in_scope else "N"
        values[f"R{index}_STD"] = fmt(point.get("std_mean"), std_dec)
        values[f"R{index}_UUT"] = fmt(point.get("uut_mean"), uut_dec)
        values[f"R{index}_UUT_RAW"] = ", ".join(fmt(x, uut_dec) for x in uuts)
        values[f"R{index}_STD_RAW"] = ", ".join(fmt(x, std_dec) for x in stds)
        values[f"R{index}_CORR"] = fmt(point.get("std_correction"), std_dec)
        values[f"R{index}_CSTD"] = fmt(point.get("std_corrected"), std_dec)
        values[f"R{index}_RES"] = fmt(point.get("result_value"), res_dec)
        values[f"R{index}_PCTERR"] = fmt(point.get("pct_error"), 2)
        values[f"R{index}_PCTERR_SP"] = fmt(point.get("pct_error_setpoint"), 2)
        values[f"R{index}_PCTERR_STD"] = fmt(point.get("pct_error_std"), 2)
        values[f"R{index}_PCTERR_UUT"] = fmt(point.get("pct_error_uut"), 2)
        values[f"R{index}_PCTRES"] = fmt(point.get("pct_result"), 2)
        values[f"R{index}_PCTRES_SP"] = fmt(point.get("pct_result_setpoint"), 2)
        values[f"R{index}_PCTRES_STD"] = fmt(point.get("pct_result_std"), 2)
        values[f"R{index}_PCTRES_UUT"] = fmt(point.get("pct_result_uut"), 2)
        values[f"R{index}_UNC"] = fmt_u(point.get("U_report_2sf"))
        values[f"R{index}_TOL"] = fmt(point.get("tolerance"), res_dec)
        values[f"R{index}_RESO"] = fmt(uut_res, result.get("uut", {}).get("decimals"))
        for slot in range(MAX_RAW_SLOTS):
            values[f"R{index}_S{slot + 1}"] = (
                fmt(stds[slot], std_dec) if slot < len(stds) else "-"
            )
            values[f"R{index}_U{slot + 1}"] = (
                fmt(uuts[slot], uut_dec) if slot < len(uuts) else "-"
            )
            values[f"R{index}_RAW{slot + 1}"] = (
                fmt(raw_values[slot], raw_dec) if slot < len(raw_values) else "-"
            )

    return values


def build_section_values(data, result, index):
    """Return tokens for one section, prefixed with ``S<index>_``."""
    base = build_values(data, result)
    prefix = f"S{index}_"
    quantity_value = result.get("quantity", "")
    if (
        isinstance(data.get("quantity"), str)
        and data["quantity"].strip() in MISSING_MARKERS
    ):
        quantity_value = ExplicitValue(quantity_value)
    values = {prefix + token: value for token, value in base.items()}
    values.update({
        prefix + "ID": result.get("id", ""),
        prefix + "LABEL": result.get("label", ""),
        prefix + "QUANTITY": quantity_value,
        prefix + "UNIT": unit_text(result.get("unit")),
        prefix + "STD_UNIT": unit_text(result.get("std_unit")),
        prefix + "NO": str(index),
        prefix + "COUNT": str(len(result.get("points", []))),
        prefix + "RESULT_MODE": result.get("result_mode", ""),
    })
    return values


def find_section(sections, section_id):
    text = str(section_id)
    for index, section in enumerate(sections, start=1):
        if text in (str(section.get("id")), str(section.get("label")), str(index)):
            return index, section
    raise SystemExit(
        "Unknown section "
        f"{section_id!r}. Available: "
        + ", ".join(str(section.get("id")) for section in sections)
    )

# ---------------------------------------------------------------- LaTeX

TEX_ESCAPES = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "$": r"\$",
    "&": r"\&",
    "#": r"\#",
    "%": r"\%",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
    "\u00b0": r"\ensuremath{^\circ}",
    "\u00b1": r"\ensuremath{\pm}",
    "\u00b5": r"\ensuremath{\mu}",
    "\u03bc": r"\ensuremath{\mu}",
    "\u00d7": r"\ensuremath{\times}",
    "\u2264": r"\ensuremath{\le}",
    "\u2265": r"\ensuremath{\ge}",
    "\u2212": r"\ensuremath{-}",
    "\u00b2": r"\ensuremath{^2}",
    "\u00b3": r"\ensuremath{^3}",
    "\u03a9": r"\ensuremath{\Omega}",
    "\u2126": r"\ensuremath{\Omega}",
    "\u0394": r"\ensuremath{\Delta}",
    "\u03b8": r"\ensuremath{\theta}",
    "\u2013": "--",
    "\u2014": "---",
    "\u2018": "`",
    "\u2019": "'",
    "\u201c": "``",
    "\u201d": "''",
    "\u2026": r"\ldots{}",
    "\u00a0": "~",
    "\u2009": r"\,",
    "\n": r"\\",
}


def escape_latex(value):
    if value is None:
        return ""
    return "".join(TEX_ESCAPES.get(char, char) for char in str(value))


def expand_sections_tex(text, count):
    """Clone ``[[SECTION_BEGIN]]`` blocks ``count`` times with S#_ prefixes."""
    if SECTION_BEGIN not in text and SECTION_END not in text:
        return text, False
    blocks = list(SECTION_BLOCK_RE.finditer(text))
    if not blocks:
        raise SystemExit("Section markers are incomplete or out of order.")
    if (
        text.count(SECTION_BEGIN) != len(blocks)
        or text.count(SECTION_END) != len(blocks)
    ):
        raise SystemExit(
            "Section markers are incomplete. Every [[SECTION_BEGIN]] needs a "
            "matching [[SECTION_END]]."
        )
    if not blocks[0].group(1).strip():
        raise SystemExit("A block between section markers is empty.")

    def prefix_bare_row_tokens(piece, number):
        return re.sub(
            r"\{\{(R\d+_[A-Z0-9_]+\}\})",
            lambda match: "{{S" + str(number) + "_" + match.group(1),
            piece,
        )

    def replace(match):
        block = match.group(1)
        if block.startswith("\n"):
            block = block[1:]
        if block.endswith("\n"):
            block = block[:-1]
        pieces = []
        for number in range(1, count + 1):
            piece = block if number == 1 else block.replace("S1_", f"S{number}_")
            pieces.append(prefix_bare_row_tokens(piece, number))
        return "\n\\clearpage\n".join(pieces)

    expanded = SECTION_BLOCK_RE.sub(replace, text)
    if SECTION_BEGIN in expanded or SECTION_END in expanded:
        raise SystemExit("Section markers are incomplete or out of order.")
    return expanded, True


def expand_rows_tex(text, limits, group_limits):
    """Expand ``[[ROWS_BEGIN]]`` blocks using R1_ or GROUP1_ tokens."""
    if "[[ROWS_BEGIN" not in text and "[[ROWS_END]]" not in text:
        return text
    if text.count("[[ROWS_BEGIN") != len(list(ROWS_BLOCK_RE.finditer(text))):
        raise SystemExit("Row markers are incomplete or out of order.")

    def replace(match):
        group = match.group(1) or "R"
        block = match.group(2)
        if block.startswith("\n"):
            block = block[1:]
        if block.endswith("\n"):
            block = block[:-1]
        token_re = re.compile(
            rf"(?P<prefix>S\d+_)?(?P<group>{re.escape(group)})1"
            r"(?P<rest>_[A-Z0-9_]+)"
        )
        hit = token_re.search(block)
        if not hit:
            raise SystemExit(
                f"Row block [[ROWS_BEGIN:{group}]] must contain a "
                f"{{{{{group}1_...}}}} placeholder."
            )
        prefix = hit.group("prefix") or ""
        if group == "R":
            count = limits.get(prefix)
            if count is None:
                count = limits.get("", 0)
        else:
            candidates = []
            if prefix:
                candidates.append(prefix + group)
                if not group.endswith("_"):
                    candidates.append(prefix + group + "_")
            candidates.append(group + "_")
            if group.endswith("_"):
                candidates.append(group)
            count = None
            for key in candidates:
                if key in (group_limits or {}):
                    count = group_limits[key]
                    break
            if count is None:
                raise SystemExit(
                    f"Row block [[ROWS_BEGIN:{group}]] has no row count in "
                    "result.profile_row_groups."
                )
        count = int(count)
        if count <= 0:
            return ""
        old = f"{prefix}{group}1_"
        pieces = []
        for index in range(1, count + 1):
            pieces.append(
                block
                if index == 1
                else block.replace(old, f"{prefix}{group}{index}_")
            )
        return "\n".join(pieces)

    expanded = ROWS_BLOCK_RE.sub(replace, text)
    if "[[ROWS_BEGIN" in expanded or "[[ROWS_END]]" in expanded:
        raise SystemExit("Row markers are incomplete or out of order.")
    return expanded


def trim_latex_rows(text, limits, group_limits=None):
    """Remove a line whose row placeholders all point past their limits.

    Row blocks are expanded before this runs. Fixed LaTeX table rows still
    auto-trim: a line is dropped only when it carries at least one R# or
    group placeholder and every such placeholder is beyond its point/group
    count. Put each table row on its own source line (or use a
    [[ROWS_BEGIN]] block) for reliable trimming.
    """
    if not limits and not group_limits:
        return text
    group_limits = group_limits or {}
    kept = []
    for line in text.splitlines(keepends=True):
        checks = []
        for token in TOKEN_RE.findall(line):
            match = re.fullmatch(r"(?:S(\d+)_)?R(\d+)_[A-Z0-9_]+", token)
            if match:
                prefix = f"S{match.group(1)}_" if match.group(1) else ""
                checks.append((limits.get(prefix), int(match.group(2))))
            for prefix, limit in group_limits.items():
                group_match = re.fullmatch(
                    re.escape(prefix) + r"(\d+)_[A-Z0-9_]+", token
                )
                if group_match:
                    checks.append((limit, int(group_match.group(1))))
        if checks and all(
            limit is not None and number > limit for limit, number in checks
        ):
            continue
        kept.append(line)
    return "".join(kept)


def fill_tokens(text, values, raw_tokens=()):
    raw = set(raw_tokens or ())

    def replace(match):
        token = match.group(1)
        if token in values:
            if token in raw:
                # Pre-rendered LaTeX fragment (for example {{LOGO}}), inserted
                # as-is instead of being escaped into literal text.
                return str(values[token])
            return escape_latex(values[token])
        return match.group(0)

    return TOKEN_RE.sub(replace, text)


def escape_leftover_tokens(text):
    """Typeset unfilled placeholders literally so LaTeX still compiles."""
    def replace(match):
        return r"\texttt{" + escape_latex(match.group(0)) + "}"

    return TOKEN_RE.sub(replace, text)


def _resolve_logo_asset(logo_file):
    """Resolve a logo filename to the assets folder (or explicit absolute path)."""
    raw = str(logo_file or "").strip()
    if not raw:
        raw = "logo_iso17025.png"
    if os.path.isabs(raw) and os.path.isfile(raw):
        return os.path.abspath(raw), "absolute"
    asset_path = os.path.join(ROOT, "assets", os.path.basename(raw))
    if os.path.isfile(asset_path):
        return os.path.abspath(asset_path), "assets"
    return None, None


def prepare_logo(text, template_path, result, data):
    """Build the ``{{LOGO}}`` value from the asset folder.

    The logo asset is resolved from ``assets/`` (default
    ``assets/logo_iso17025.png``; override with ``logo_file`` or
    ``lab.logo_file``).  When ``accreditation.show_logo`` is true the
    placeholder expands to ``\\includegraphics[width=<logo_width>]{<asset>}``
    and the asset is copied into the compile work directory.  Otherwise the
    placeholder expands to an empty string.
    """
    accreditation = result.get("accreditation") or {}
    raw_logo = str(
        accreditation.get("logo_file")
        or data.get("logo_file")
        or (data.get("lab") or {}).get("logo_file")
        or "logo_iso17025.png"
    )
    show_logo = bool(accreditation.get("show_logo"))
    logo_base = os.path.basename(raw_logo).lower()
    logo_path, logo_source = _resolve_logo_asset(raw_logo)
    uses_logo_token = bool(
        re.search(r"\{\{(?:S\d+_)?LOGO\}\}", text)
    )
    info = {
        "logo_file": logo_base,
        "logo_source": logo_source,
        "logo_token": uses_logo_token,
        "show_logo": show_logo,
        "logo_found": bool(logo_path) if uses_logo_token else False,
        "logo_hidden": bool(uses_logo_token and not show_logo and logo_path),
    }
    logo_latex = ""
    extra_assets = {}
    if uses_logo_token and show_logo and logo_path:
        dest_name = os.path.basename(logo_path)
        width = str(
            data.get("logo_width")
            or accreditation.get("logo_width")
            or "4.2cm"
        ).strip() or "4.2cm"
        extra_assets[dest_name] = logo_path
        logo_latex = f"\\includegraphics[width={width}]{{{dest_name}}}"
    return text, info, logo_latex, extra_assets


def _find_executable(env_name, name):
    candidates = [
        os.environ.get(env_name),
        shutil.which(name),
        os.path.expanduser(f"~/.local/bin/{name}"),
    ]
    for candidate in candidates:
        if candidate and (
            os.path.isfile(candidate) or shutil.which(candidate)
        ):
            return candidate
    return None


def find_tectonic(required=True):
    exe = _find_executable("TECTONIC", "tectonic")
    if exe:
        return exe
    if required:
        raise SystemExit(
            "tectonic not found. Install Tectonic or set the TECTONIC environment "
            "variable to its executable. See SKILL.md Requirements."
        )
    return None


def find_xelatex(required=True):
    exe = _find_executable("XELATEX", "xelatex")
    if exe:
        return exe
    if required:
        raise SystemExit(
            "xelatex not found. Install TeX Live with XeLaTeX or set the "
            "XELATEX environment variable to its executable. "
            "See SKILL.md Requirements."
        )
    return None


def latex_backends():
    choice = (os.environ.get("KALIBRASI_LATEX") or "auto").strip().lower()
    if choice not in ("auto", "tectonic", "xelatex"):
        raise SystemExit(
            "KALIBRASI_LATEX must be 'auto', 'tectonic', or 'xelatex'."
        )
    if choice == "tectonic":
        return [("tectonic", find_tectonic())]
    if choice == "xelatex":
        return [("xelatex", find_xelatex())]
    backends = []
    tectonic = find_tectonic(required=False)
    if tectonic:
        backends.append(("tectonic", tectonic))
    xelatex = find_xelatex(required=False)
    if xelatex:
        backends.append(("xelatex", xelatex))
    if not backends:
        raise SystemExit(
            "No LaTeX engine found. Install Tectonic (preferred) or XeLaTeX "
            "(TeX Live fallback), or set TECTONIC / XELATEX to the executable. "
            "See SKILL.md Requirements."
        )
    return backends


def prepare_xelatex_source(source):
    """Drop pdfLaTeX-only preamble packages that clash with XeLaTeX."""
    out = []
    pattern = re.compile(
        r"^(\s*)\\usepackage\s*(\[[^\]]*\])?\s*\{([^}]+)\}(.*?)(\r?\n?)$"
    )
    for line in source.splitlines(keepends=True):
        match = pattern.match(line)
        if match:
            names = [name.strip() for name in match.group(3).split(",")]
            kept = [name for name in names if name not in XELATEX_DROP_PACKAGES]
            if not kept:
                continue
            if len(kept) != len(names):
                line = (
                    match.group(1) + "\\usepackage"
                    + "{" + ",".join(kept) + "}"
                    + match.group(4) + match.group(5)
                )
        out.append(line)
    return "".join(out)


def latex_log_summary(log):
    return {
        "overfull": len(re.findall(r"^Overfull \\[hv]box", log, re.M)),
        "underfull": len(re.findall(r"^Underfull \\[hv]box", log, re.M)),
        "undefined": len(re.findall(r"Undefined control sequence", log)),
        "missing_characters": len(re.findall(r"Missing character", log)),
    }


def latex_error_lines(log, stderr):
    lines = log.splitlines()
    errors = []
    for index, line in enumerate(lines):
        lowered = line.lower()
        if (
            line.startswith("!")
            or "undefined control sequence" in lowered
            or lowered.startswith("error")
        ):
            snippet = line.strip()
            if index + 1 < len(lines) and lines[index + 1].strip():
                snippet += " | " + lines[index + 1].strip()
            errors.append(snippet)
        if len(errors) >= 12:
            break
    if not errors:
        tail = (stderr or "").strip().splitlines()[-12:]
        errors = [line.rstrip() for line in tail if line.strip()]
    return errors[:12]


class LatexCompileError(RuntimeError):
    pass


def _run_compile(cmd, cwd=None, timeout=LATEX_TIMEOUT):
    try:
        return subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise LatexCompileError(
            f"LaTeX compile timed out after {timeout}s."
        )
    except OSError as exc:
        raise LatexCompileError(str(exc))


def _read_log(work_dir, tex_name):
    log_path = os.path.join(work_dir, os.path.splitext(tex_name)[0] + ".log")
    if not os.path.isfile(log_path):
        return ""
    with open(log_path, encoding="utf-8", errors="replace") as handle:
        return handle.read()


def _compile_tectonic(exe, tex_path, work_dir, tex_name):
    result = _run_compile(
        [exe, "--outdir", work_dir, "--keep-logs", tex_path]
    )
    return result, _read_log(work_dir, tex_name)


def _compile_xelatex(exe, tex_path, work_dir, tex_name):
    cmd = [
        exe,
        "-interaction=nonstopmode",
        "-halt-on-error",
        "-file-line-error",
        tex_name,
    ]
    result = None
    for _ in range(XELATEX_PASSES):
        result = _run_compile(cmd, cwd=work_dir)
        if result.returncode != 0:
            break
    return result, _read_log(work_dir, tex_name)


def compile_latex(template_path, source, pdf_path, extra_assets=None):
    backends = latex_backends()
    template_path = os.path.abspath(template_path)
    template_dir = os.path.dirname(template_path)
    tex_name = os.path.basename(template_path)
    os.makedirs(os.path.dirname(os.path.abspath(pdf_path)), exist_ok=True)
    failures = []
    for backend, exe in backends:
        work_dir = tempfile.mkdtemp(prefix="kalibrasi-latex-")
        atexit.register(shutil.rmtree, work_dir, ignore_errors=True)
        try:
            ignore = shutil.ignore_patterns(
                ".git", "__pycache__", "*.aux", "*.log", "*.out", "*.pdf",
                ".DS_Store",
            )
            shutil.copytree(
                template_dir, work_dir, dirs_exist_ok=True, ignore=ignore
            )
            for dest_name, source_path in (extra_assets or {}).items():
                safe_name = os.path.basename(str(dest_name))
                if not safe_name:
                    continue
                shutil.copyfile(source_path, os.path.join(work_dir, safe_name))
            tex_path = os.path.join(work_dir, tex_name)
            compile_source = source
            if backend == "xelatex":
                compile_source = prepare_xelatex_source(source)
            with open(tex_path, "w", encoding="utf-8") as handle:
                handle.write(compile_source)
            try:
                if backend == "tectonic":
                    result, log = _compile_tectonic(
                        exe, tex_path, work_dir, tex_name
                    )
                else:
                    result, log = _compile_xelatex(
                        exe, tex_path, work_dir, tex_name
                    )
            except LatexCompileError as exc:
                failures.append(f"{backend}: {exc}")
                continue
            stderr = (result.stderr or "") + "\n" + (result.stdout or "")
            produced = os.path.splitext(tex_path)[0] + ".pdf"
            if result.returncode != 0 or not os.path.isfile(produced):
                lines = latex_error_lines(log, stderr.strip())
                detail = "\n".join(lines or [stderr.strip()[:500]])
                failures.append(f"{backend}: {detail}")
                continue
            shutil.copyfile(produced, pdf_path)
            info = latex_log_summary(log)
            info["backend"] = backend
            if failures:
                info["fallback_from"] = failures[0].split("\n", 1)[0]
            return info
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
    if len(failures) == 1:
        raise SystemExit("LaTeX compile failed:\n" + failures[0])
    raise SystemExit(
        "LaTeX compile failed with all available engines:\n"
        + "\n\n".join(failures)
    )


def render_document(template_path, values, limits, group_limits, section_count,
                    pdf_path, result, data):
    template_path = os.path.abspath(template_path)
    if not template_path.lower().endswith(".tex"):
        raise SystemExit(
            "Template must be a LaTeX .tex file; DOCX templates are no "
            f"longer supported: {template_path}"
        )
    source = load_template(template_path)
    text, expanded = expand_sections_tex(source, section_count)
    text, logo_info, logo_latex, extra_assets = prepare_logo(
        text, template_path, result, data
    )
    logo_tokens = {
        token for token in TOKEN_RE.findall(text)
        if token == "LOGO" or re.fullmatch(r"S\d+_LOGO", token)
    }
    for token in logo_tokens:
        values[token] = logo_latex
    text = expand_rows_tex(text, limits, group_limits)
    text = trim_latex_rows(text, limits, group_limits)
    template_tokens = set(TOKEN_RE.findall(text))
    filled = fill_tokens(text, values, raw_tokens=logo_tokens)
    leftover = sorted(set(TOKEN_RE.findall(filled)))
    filled = escape_leftover_tokens(filled)
    latex_info = compile_latex(
        template_path, filled, pdf_path, extra_assets=extra_assets
    )
    return {
        "leftover": leftover,
        "template_tokens": template_tokens,
        "expanded": expanded,
        "logo": logo_info,
        "latex": latex_info,
        "has_row_blocks": "[[ROWS_BEGIN" in source,
    }


def check_raw_warnings(template_tokens, data, points, prefix="", label=""):
    """Warn when a template shows fewer raw readings than supplied."""
    warnings = []
    label_text = f"{label} " if label else ""
    escaped = re.escape(prefix)
    has_raw_tokens = any(
        re.fullmatch(
            rf"{escaped}R\d+_(S\d+|U\d+|STD_RAW|UUT_RAW|RAW\d+|RAW_SIDE|"
            rf"RAW_MEAN|RAW_COUNT|RAW_UNIT)",
            token,
        )
        for token in template_tokens
    )
    if not has_raw_tokens:
        return warnings

    for index, point in enumerate(points, start=1):
        uut_n = len(point.get("uut_readings", []))
        std_n = len(point.get("std_readings", []))
        raw_side, raw_values = pick_raw_side(data, point)
        std_slots = max(
            (int(match.group(1)) for token in template_tokens
             if (match := re.fullmatch(rf"{escaped}R{index}_S(\d+)", token))),
            default=0,
        )
        uut_slots = max(
            (int(match.group(1)) for token in template_tokens
             if (match := re.fullmatch(rf"{escaped}R{index}_U(\d+)", token))),
            default=0,
        )
        raw_slots = max(
            (int(match.group(1)) for token in template_tokens
             if (match := re.fullmatch(rf"{escaped}R{index}_RAW(\d+)", token))),
            default=0,
        )
        has_std_join = f"{prefix}R{index}_STD_RAW" in template_tokens
        has_uut_join = f"{prefix}R{index}_UUT_RAW" in template_tokens

        if raw_slots:
            if raw_side == "UUT":
                uut_slots = max(uut_slots, raw_slots)
            else:
                std_slots = max(std_slots, raw_slots)
            if len(raw_values) > raw_slots:
                target = "UUT" if raw_side == "UUT" else "standard"
                warnings.append(
                    f"{label_text}Row {index}: the template has {raw_slots} "
                    f"generic RAW slots but {len(raw_values)} {target} "
                    f"readings were supplied; only the first {raw_slots} are "
                    f"shown."
                )
            if uut_n > 1 and std_n > 1:
                warnings.append(
                    f"{label_text}Row {index}: both UUT and standard have "
                    f"multiple readings; generic RAW tokens show {raw_side}. "
                    f"Use explicit R{index}_S#/R{index}_U# tokens to show both."
                )

        if uut_n > 1:
            if not uut_slots and not has_uut_join:
                warnings.append(
                    f"{label_text}Row {index}: {uut_n} UUT readings were "
                    f"averaged, but the template has no UUT raw-reading "
                    f"placeholder ({{{{R{index}_U1}}}}... or "
                    f"{{{{R{index}_UUT_RAW}}}})."
                )
            elif not has_uut_join and uut_n > uut_slots:
                warnings.append(
                    f"{label_text}Row {index}: the template has {uut_slots} "
                    f"UUT raw slots but {uut_n} readings were supplied; only "
                    f"the first {uut_slots} are shown. Add slots or "
                    f"{{{{R{index}_UUT_RAW}}}}."
                )
        if std_n > 1:
            if not std_slots and not has_std_join:
                warnings.append(
                    f"{label_text}Row {index}: {std_n} standard readings were "
                    f"averaged, but the template has no standard raw-reading "
                    f"placeholder ({{{{R{index}_S1}}}}... or "
                    f"{{{{R{index}_STD_RAW}}}})."
                )
            elif not has_std_join and std_n > std_slots:
                warnings.append(
                    f"{label_text}Row {index}: the template has {std_slots} "
                    f"standard raw slots but {std_n} readings were supplied; "
                    f"only the first {std_slots} are shown. Add slots or "
                    f"{{{{R{index}_STD_RAW}}}}."
                )
    return warnings

def check_row_warnings(template_tokens, points, prefix, label):
    """Warn when a section has more points than the template has rows."""
    escaped = re.escape(prefix)
    rows = [
        int(match.group(1))
        for token in template_tokens
        if (match := re.fullmatch(rf"{escaped}R(\d+)_.+", token))
    ]
    if rows and len(points) > max(rows):
        return [
            f"{label} Template has row placeholders up to R{max(rows)}; "
            f"{len(points)} points supplied."
        ]
    return []

def render_multi(args, data, result, common, sections, pdf_path):
    """Render one LaTeX document with section-prefixed tokens S1_, S2_, ..."""
    if os.path.abspath(args.template) == os.path.abspath(BASE):
        raise SystemExit(
            "The base template holds one section. Use a custom .tex template "
            "with S1_, S2_, ... tokens, or render one section with --section."
        )
    section_results = result.get("sections") or []
    values = build_values(
        section_view(common, sections[0]), section_results[0]
    )
    for index, (section, section_result) in enumerate(
        zip(sections, section_results), start=1
    ):
        values.update(build_section_values(
            section_view(common, section), section_result, index
        ))
    all_standards = []
    seen_standards = set()
    sources = [common.get("standards", []) or []]
    sources.extend(
        section_view(common, section).get("standards", []) or []
        for section in sections
    )
    for standards in sources:
        for std in standards:
            key = str(std.get("nomet"))
            if key not in seen_standards:
                seen_standards.add(key)
                all_standards.append(std)
    values["INSTRUMEN"] = instrument_text(all_standards)
    values["INSTRUMEN_KOREKSI"] = instrument_text(all_standards, roles=("standard",))
    values["INSTRUMEN_ENV"] = instrument_text(all_standards, roles=("environment",))
    resolutions = {
        (section_result.get("uut") or {}).get("resolusi")
        for section_result in section_results
    }
    if len(resolutions) > 1:
        values["RESOLUSI"] = "Per section"

    source = load_template(args.template)
    expanded_text, expanded = expand_sections_tex(source, len(sections))
    preview_tokens = set(TOKEN_RE.findall(expanded_text))
    if not any(re.match(r"S\d+_", token) for token in preview_tokens):
        raise SystemExit(
            "Multi-section template needs section tokens such as "
            "{{S1_LABEL}}, {{S1_R1_SP}}, {{S2_LABEL}}, or {{S2_R1_UUT}}."
        )

    limits = {
        f"S{index}_": len(section_result.get("points", []))
        for index, section_result in enumerate(section_results, start=1)
    }
    group_limits = dict(result.get("profile_row_groups") or {})
    for index, section_result in enumerate(section_results, start=1):
        for key, value in (section_result.get("profile_row_groups") or {}).items():
            group_limits[f"S{index}_{key}"] = value
    rendered = render_document(
        args.template, values, limits, group_limits, len(sections),
        pdf_path, result, data,
    )
    warnings = []
    logo_info = rendered["logo"]
    if logo_info.get("logo_token") and logo_info["show_logo"] and not logo_info["logo_found"]:
        warnings.append(
            f"Logo asset {logo_info['logo_file']!r} not found in assets/; "
            "the {{LOGO}} placeholder was left empty."
        )
    if not expanded and len(sections) > 1:
        warnings.append(
            "Template has no [[SECTION_BEGIN]]/[[SECTION_END]] markers; "
            "manual S1_/S2_ blocks are used as provided."
        )
    template_tokens = rendered["template_tokens"]
    for index, (section, section_result) in enumerate(
        zip(sections, section_results), start=1
    ):
        view = section_view(common, section)
        label = f"[{section_result.get('label') or section.get('id')}]"
        warnings.extend(check_raw_warnings(
            template_tokens, view, section_result.get("points", []),
            prefix=f"S{index}_", label=label,
        ))
        if not rendered["has_row_blocks"]:
            warnings.extend(check_row_warnings(
                template_tokens, section_result.get("points", []),
                prefix=f"S{index}_", label=label,
            ))
    if rendered["leftover"]:
        warnings.append(
            "Template tokens without values were left as-is: "
            + ", ".join("{{" + token + "}}" for token in rendered["leftover"])
        )
    print(json.dumps({
        "pdf": os.path.abspath(pdf_path),
        "template": os.path.abspath(args.template),
        "latex": rendered["latex"],
        "sections": [
            {
                "id": section.get("id"),
                "label": section.get("label"),
                "points": len(
                    (section_results[index - 1] if index - 1 < len(section_results) else {})
                    .get("points", [])
                ),
            }
            for index, section in enumerate(sections, start=1)
        ],
        "points": sum(len(section.get("points", [])) for section in sections),
        "logo": logo_info,
        "leftover_tokens": rendered["leftover"],
        "warnings": warnings,
    }, indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--out", required=True, help="Output PDF path")
    parser.add_argument(
        "--template", default=None,
        help=(
            "Registry template id or .tex path; default is the profile's "
            "registered default template (base for general)"
        ),
    )
    parser.add_argument("--section", default=None,
                        help="Render one section id or index from a multi-section result.")
    args = parser.parse_args()
    require_release_lock()

    pdf_path = os.path.abspath(args.out)
    if not pdf_path.lower().endswith(".pdf"):
        raise SystemExit("--out must be a .pdf path")
    import template_registry

    with open(args.input, encoding="utf-8-sig") as handle:
        data = json.load(handle)
    with open(args.result, encoding="utf-8-sig") as handle:
        result = json.load(handle)

    template_profile = data.get("profile") or result.get("profile") or "general"
    requested_template = template_registry.runtime_template_ref(
        template_profile,
        requested=args.template,
        data_template=data.get("template"),
        presentation=data.get("presentation"),
    )
    try:
        args.template = template_registry.resolve_template_ref(requested_template)
    except SystemExit:
        args.template = os.path.abspath(requested_template)
    if not str(args.template).lower().endswith(".tex"):
        raise SystemExit(
            "Template must be a LaTeX .tex file; DOCX templates are no "
            f"longer supported: {args.template}"
        )

    gate_ok, gate_info = template_registry.verify_template(
        args.template, template_profile
    )
    if not gate_ok:
        raise SystemExit(
            "Template is not approved for production: " + str(gate_info)
        )

    common, sections = normalize_sections(data)
    section_results = result.get("sections") or []

    if args.section:
        index, section = find_section(sections, args.section)
        if index > len(section_results):
            raise SystemExit("Result JSON is older than the input; recompute first.")
        data = section_view(common, section)
        result = section_results[index - 1]
    elif len(sections) > 1:
        if not result.get("ok"):
            sys.stderr.write("Report blocked:\n")
            for item in result.get("blockers", []):
                sys.stderr.write("  - " + item + "\n")
            raise SystemExit(2)
        os.makedirs(os.path.dirname(pdf_path), exist_ok=True)
        render_multi(args, data, result, common, sections, pdf_path)
        return

    if not result.get("ok"):
        sys.stderr.write("Report blocked:\n")
        for item in result.get("blockers", []):
            sys.stderr.write("  - " + item + "\n")
        raise SystemExit(2)

    points = result.get("points", [])
    if not points:
        raise SystemExit("No computed points to render.")
    if os.path.abspath(args.template) == os.path.abspath(BASE) and len(points) > MAX_ROWS:
        raise SystemExit(f"Base template fits {MAX_ROWS} points; got {len(points)}.")

    source = load_template(args.template)
    _, expanded = expand_sections_tex(source, 1)
    values = build_values(data, result)
    limits = {"": len(points)}
    if expanded:
        values.update(build_section_values(data, result, 1))
        limits["S1_"] = len(points)
    group_limits = dict(result.get("profile_row_groups") or {})
    if expanded:
        for key, value in list(group_limits.items()):
            group_limits["S1_" + key] = value
    rendered = render_document(
        args.template, values, limits,
        group_limits, 1,
        pdf_path, result, data,
    )
    prefix = "S1_" if expanded else ""
    warnings = []
    logo_info = rendered["logo"]
    if logo_info.get("logo_token") and logo_info["show_logo"] and not logo_info["logo_found"]:
        warnings.append(
            f"Logo asset {logo_info['logo_file']!r} not found in assets/; "
            "the {{LOGO}} placeholder was left empty."
        )
    template_tokens = rendered["template_tokens"]
    warnings.extend(check_raw_warnings(
        template_tokens, data, points, prefix=prefix
    ))
    if not rendered["has_row_blocks"]:
        warnings.extend(check_row_warnings(template_tokens, points, prefix, ""))
    if rendered["leftover"]:
        warnings.append(
            "Template tokens without values were left as-is: "
            + ", ".join("{{" + token + "}}" for token in rendered["leftover"])
        )
    print(json.dumps({
        "pdf": os.path.abspath(pdf_path),
        "template": os.path.abspath(args.template),
        "latex": rendered["latex"],
        "points": len(points),
        "logo": logo_info,
        "leftover_tokens": rendered["leftover"],
        "warnings": warnings,
    }, indent=2))


if __name__ == "__main__":
    main()
