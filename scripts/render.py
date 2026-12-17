#!/usr/bin/env python3
"""Fill the calibration report DOCX from compute.py output.

All DOCX mutations go through officecli. PDF export uses Word COM
(Windows) so the PDF matches the DOCX exactly.

Usage:
    python render.py --input input.json --result result.json \
        --out Laporan_919974.docx [--template path.docx] [--pdf]
"""

import argparse
import copy
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import date
from pathlib import Path

from compute import normalize_sections, require_release_lock, section_view

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BASE = os.path.join(ROOT, "assets", "base_template.docx")
OFFICECLI = os.environ.get("OFFICECLI") or (
    shutil.which("officecli")
    or shutil.which("officecli.exe")
    or (
        r"C:\Users\MUGHN\.config\opencode\bin\officecli.exe"
        if os.path.exists(r"C:\Users\MUGHN\.config\opencode\bin\officecli.exe")
        else "officecli"
    )
)

MAX_ROWS = 10
MAX_RAW_SLOTS = 10

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SECTION_BEGIN = "[[SECTION_BEGIN]]"
SECTION_END = "[[SECTION_END]]"

ET.register_namespace("w", W_NS)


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
    return "  |  ".join(parts) if parts else "N/A"


# ---------------------------------------------------------------- officecli

def run(args, check=True):
    if not (os.path.isfile(OFFICECLI) or shutil.which(OFFICECLI)):
        raise SystemExit(
            "officecli not found. Install officecli and add it to PATH, or "
            "set the OFFICECLI environment variable to the officecli "
            "executable path. See SKILL.md Requirements."
        )
    result = subprocess.run(
        [OFFICECLI, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and result.returncode != 0:
        sys.stderr.write("officecli failed: " + " ".join(args) + "\n")
        sys.stderr.write(result.stdout + result.stderr + "\n")
        raise SystemExit(1)
    return result


def doc_tokens(path):
    """Read {{TOKEN}} placeholders directly from the DOCX package.

    Uses Python zip/XML instead of an officecli subprocess. Text runs in each
    paragraph are joined, so tokens split across Word runs are still detected.
    """
    try:
        with zipfile.ZipFile(path) as source:
            raw = source.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError, OSError) as exc:
        raise SystemExit(f"Could not read DOCX template {path}: {exc}")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise SystemExit(f"Could not parse DOCX XML {path}: {exc}")
    text = "".join(
        node.text or "" for node in root.iter(f"{{{W_NS}}}t")
    )
    return set(re.findall(r"\{\{([A-Z0-9_]+)\}\}", text))


# ---------------------------------------------------------------- values

def build_values(data, result):
    uut = data.get("uut", {})
    uut_res = result.get("uut", {}).get("resolusi")
    conversion = data.get("conversion") or {}
    unit = unit_text(data.get("unit") or conversion.get("to") or "\u00b0C")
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
    cert_no = (
        data.get("cert_no")
        or data.get("lab", {}).get("cert_no")
        or "-"
    )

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
    additional_reference_text = str(extra_reference).strip() if extra_reference else "-"

    values = {
        "NOMET": uut.get("nomet", "-"),
        "NAMA": uut.get("nama", "-"),
        "MEREK": uut.get("merek", "-"),
        "RANGE": uut.get("range", "-"),
        "SETPOINT": uut.get("setpoint") or setpoints or "-",
        "SN": uut.get("sn", "-"),
        "TIPE": uut.get("tipe", "-"),
        "RESOLUSI": res_text(uut_res, unit),
        "REFERENSI": uut.get("referensi") or "-",
        "ADDITIONAL_REFERENCE": additional_reference_text,
        "REFERENSI_TAMBAHAN": additional_reference_text,
        "ALAMAT": uut.get("alamat", "-"),
        "PELANGGAN": uut.get("pelanggan", "-"),
        "TGL_TERIMA": fmt_date(uut.get("tanggal_terima")),
        "TGL_KAL": fmt_date(uut.get("tanggal_kalibrasi")),
        "TEKNISI": uut.get("teknisi", "-"),
        "APPROVER": uut.get("approver", "-"),
        "LOKASI": uut.get("lokasi", "On Site"),
        "SUHU": env_text(result.get("environment", {}).get("temperature"), unit),
        "RH": env_text(result.get("environment", {}).get("humidity"), "%RH"),
        "BARO": data.get("barometer", "N/A"),
        "GRAV": data.get("gravitation", "N/A"),
        "BESARAN": data.get("quantity", "Temperature"),
        "INPUT_TYPE": data.get("input_type", "-"),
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
        "PROSEDUR": data.get("lab", {}).get("procedure", "-"),
        "TOLERANSI": tol_text,
        "CONFORMITY": conformity_text,
        "RULE": rule,
        "FOOTNOTE": footnote_joined,
        "SCOPE_NOTE": scope_note,
        "ACCREDITATION_NOTE": scope_note,
        "DOC_NO": data.get("lab", {}).get("doc_no", ""),
        "STD_LIST": ", ".join(
            str(s.get("nomet"))
            for s in correction_standards(data.get("standards", []))
        ),
        "NO_CERT": cert_no,
        "CERT_NO": cert_no,
        "STD_NO_CERT": ", ".join(
            str(s.get("no_cer"))
            for s in correction_standards(data.get("standards", []))
            if s.get("no_cer")
        ) or "-",
        "UUT_NO_CERT": (
            uut.get("no_cer") or uut.get("no_cert") or "-"
        ),
    }
    values.update(env_tokens(result.get("environment", {}), unit))
    values.update(result.get("profile_tokens") or {})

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
    values = {prefix + token: value for token, value in base.items()}
    values.update({
        prefix + "ID": result.get("id", ""),
        prefix + "LABEL": result.get("label", ""),
        prefix + "QUANTITY": result.get("quantity", ""),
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


# ---------------------------------------------------------------- fill

TOKEN_ROW_RE = re.compile(r"\{\{(?:S(\d+)_)?R(\d+)_[A-Z0-9_]+\}\}")


def build_trim_commands(path, limits, group_limits=None):
    """Remove data rows whose point index is beyond the section point count.

    ``limits`` maps a token prefix (``""`` or ``"S1_"``) to its point count.
    ``group_limits`` maps a profile row-group prefix (for example ``"SEC_"``)
    to its row count. Only rows that carry row tokens are considered; a row is
    removed when every token on it points past its limit.
    """
    if not limits and not group_limits:
        return []
    group_limits = group_limits or {}
    with zipfile.ZipFile(path) as source:
        root = ET.fromstring(source.read("word/document.xml"))
    body = root.find(f"{{{W_NS}}}body")
    removals = {}
    table_index = 0
    for child in list(body):
        if child.tag != f"{{{W_NS}}}tbl":
            continue
        table_index += 1
        for row_number, row in enumerate(child.findall(f"{{{W_NS}}}tr"), start=1):
            row_text = _element_text(row)
            checks = []
            for section, point in TOKEN_ROW_RE.findall(row_text):
                prefix = f"S{section}_" if section else ""
                checks.append((limits.get(prefix), int(point)))
            for token in re.findall(r"\{\{([^{}]+)\}\}", row_text):
                for prefix, limit in group_limits.items():
                    match = re.fullmatch(
                        rf"{re.escape(prefix)}(\d+)_[A-Z0-9_]+", token
                    )
                    if match:
                        checks.append((limit, int(match.group(1))))
            if not checks:
                continue
            removable = all(
                limit is not None and number > limit
                for limit, number in checks
            )
            if removable:
                removals.setdefault(table_index, []).append(row_number)
    commands = []
    for table in sorted(removals):
        for row_number in sorted(removals[table], reverse=True):
            commands.append({
                "command": "remove",
                "path": f"/body/tbl[{table}]/tr[{row_number}]",
            })
    return commands


def fill(path, values, limits=None, group_limits=None):
    tokens = doc_tokens(path)
    commands = build_trim_commands(path, limits, group_limits)
    for token in sorted(tokens):
        if token in values:
            commands.append({
                "command": "set", "path": "/",
                "props": {"find": "{{" + token + "}}",
                          "replace": str(values[token])},
            })

    if commands:
        handle, batch_path = tempfile.mkstemp(suffix=".json")
        os.close(handle)
        try:
            with open(batch_path, "w", encoding="utf-8") as stream:
                json.dump(commands, stream, ensure_ascii=False)
            run(["batch", path, "--input", batch_path, "--stop-on-error"])
        finally:
            os.remove(batch_path)

    run(["close", path])
    return doc_tokens(path)


# ---------------------------------------------------------------- PDF

def export_pdf(docx_path, pdf_path):
    docx_path = os.path.abspath(docx_path)
    pdf_path = os.path.abspath(pdf_path)
    errors = []

    if os.name == "nt" and shutil.which("powershell"):
        script = f"""
$ErrorActionPreference = 'Stop'
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
try {{
    $doc = $word.Documents.Open('{docx_path}', $false, $true)
    $doc.SaveAs([ref]'{pdf_path}', [ref]17)
    $doc.Close($false)
}} finally {{
    $word.Quit()
    [System.Runtime.InteropServices.Marshal]::ReleaseComObject($word) | Out-Null
    Start-Sleep -Milliseconds 300
}}
"""
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode == 0 and os.path.exists(pdf_path):
            return
        errors.append(
            "Microsoft Word export failed: "
            + (result.stdout + result.stderr).strip()[:500]
        )

    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice:
        outdir = os.path.dirname(pdf_path)
        os.makedirs(outdir, exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(prefix="lo-profile-") as profile:
                profile_uri = Path(profile).as_uri()
                result = subprocess.run(
                    [
                        soffice,
                        "--headless",
                        "--norestore",
                        f"-env:UserInstallation={profile_uri}",
                        "--convert-to",
                        "pdf",
                        "--outdir",
                        outdir,
                        docx_path,
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=300,
                )
            produced = os.path.join(
                outdir,
                os.path.splitext(os.path.basename(docx_path))[0] + ".pdf",
            )
            if produced != pdf_path and os.path.exists(produced):
                os.replace(produced, pdf_path)
            if os.path.exists(pdf_path):
                return
            errors.append(
                "LibreOffice export produced no PDF: "
                + (result.stdout + result.stderr).strip()[:500]
            )
        except (OSError, subprocess.SubprocessError) as exc:
            errors.append(f"LibreOffice export failed: {exc}")
    else:
        errors.append("LibreOffice (soffice/libreoffice) not found")

    sys.stderr.write("\n".join(errors) + "\n")
    raise SystemExit(
        "PDF export failed. PDF export needs Microsoft Word on Windows or "
        "LibreOffice (soffice) on PATH. The DOCX was still written."
    )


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


def _element_text(element):
    return "".join(node.text or "" for node in element.iter(f"{{{W_NS}}}t"))


def _replace_token_prefix(element, old, new):
    for node in element.iter(f"{{{W_NS}}}t"):
        if node.text and old in node.text:
            node.text = node.text.replace(old, new)


def _set_page_break_before(paragraph):
    pPr = paragraph.find(f"{{{W_NS}}}pPr")
    if pPr is None:
        pPr = ET.Element(f"{{{W_NS}}}pPr")
        paragraph.insert(0, pPr)
    if pPr.find(f"{{{W_NS}}}pageBreakBefore") is not None:
        return
    index = 0
    for position, child in enumerate(list(pPr)):
        if child.tag.split("}")[-1] in ("pStyle", "keepNext", "keepLines"):
            index = position + 1
    pPr.insert(index, ET.Element(f"{{{W_NS}}}pageBreakBefore"))


def _page_break_paragraph():
    paragraph = ET.Element(f"{{{W_NS}}}p")
    pPr = ET.SubElement(paragraph, f"{{{W_NS}}}pPr")
    spacing = ET.SubElement(pPr, f"{{{W_NS}}}spacing")
    spacing.set(f"{{{W_NS}}}before", "0")
    spacing.set(f"{{{W_NS}}}after", "0")
    run = ET.SubElement(paragraph, f"{{{W_NS}}}r")
    br = ET.SubElement(run, f"{{{W_NS}}}br")
    br.set(f"{{{W_NS}}}type", "page")
    return paragraph


def expand_section_blocks(path, count):
    """Clone every marker-delimited section block ``count`` times.

    A template may hold several blocks (for example one on the certificate
    page and one on the raw-data page). Each block is written once with ``S1_``
    tokens between ``[[SECTION_BEGIN]]`` and ``[[SECTION_END]]``. Each block is
    copied for sections 2..count with the prefix rewritten; clones after the
    first start on a new page. Markers are removed.

    Returns True when markers were found, False for a manual template without
    markers.
    """
    with zipfile.ZipFile(path) as source:
        order = [info.filename for info in source.infolist()]
        entries = {name: source.read(name) for name in order}

    document = "word/document.xml"
    raw_xml = entries[document].decode("utf-8", errors="replace")
    declarations = re.findall(r'xmlns:([A-Za-z0-9_.]+)\s*=\s*"([^"]*)"', raw_xml)
    for prefix, uri in declarations:
        try:
            ET.register_namespace(prefix, uri)
        except ValueError:
            pass

    root = ET.fromstring(entries[document])
    body = root.find(f"{{{W_NS}}}body")
    children = list(body)

    markers = []
    for element in children:
        text = _element_text(element).strip()
        if text in (SECTION_BEGIN, SECTION_END):
            markers.append((text, element))

    if not markers:
        return False
    if len(markers) % 2:
        raise SystemExit(
            "Section markers are incomplete. Every [[SECTION_BEGIN]] needs a "
            "matching [[SECTION_END]]."
        )
    for index in range(0, len(markers), 2):
        if markers[index][0] != SECTION_BEGIN or markers[index + 1][0] != SECTION_END:
            raise SystemExit(
                "Section markers are out of order. Put [[SECTION_BEGIN]] "
                "before [[SECTION_END]] for each block."
            )

    for index in range(0, len(markers), 2):
        begin_marker = markers[index][1]
        end_marker = markers[index + 1][1]
        current = list(body)
        start = current.index(begin_marker)
        stop = current.index(end_marker)
        block = current[start + 1:stop]
        if not block:
            raise SystemExit("A block between section markers is empty.")
        for number in range(2, count + 1):
            clones = []
            for element in block:
                clone = copy.deepcopy(element)
                _replace_token_prefix(clone, "S1_", f"S{number}_")
                clones.append(clone)
            if clones:
                if clones[0].tag == f"{{{W_NS}}}p":
                    _set_page_break_before(clones[0])
                else:
                    clones.insert(0, _page_break_paragraph())
            for clone in clones:
                body.insert(list(body).index(end_marker), clone)

    for _, marker in markers:
        body.remove(marker)

    entries[document] = _serialize_document(root, declarations)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as target:
        for name in order:
            target.writestr(name, entries[name])
    return True


def _serialize_document(root, declarations):
    """Serialize document.xml and keep every original namespace prefix.

    Word stores prefix names in ``mc:Ignorable`` attribute values. If a prefix
    declaration is dropped because ElementTree finds it unused, Word reports the
    file as corrupted. Re-add any missing declaration explicitly.
    """
    text = ET.tostring(root, encoding="unicode")
    end = text.find(">")
    head = text[:end]
    extra = ""
    for prefix, uri in declarations:
        if f"xmlns:{prefix}=" not in head:
            extra += f' xmlns:{prefix}="{uri}"'
    text = head + extra + text[end:]
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n' + text
    ).encode("utf-8")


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


def coalesce_tokens_in_docx(path):
    """Join {{TOKEN}} fragments split across Word runs inside each paragraph.

    Word frequently splits a typed placeholder across multiple ``w:t`` runs.
    The fill step searches for the whole token string, so coalescing makes the
    replacement reliable. Only document.xml is touched; markers are not braces.
    """
    with zipfile.ZipFile(path) as source:
        order = [entry.filename for entry in source.infolist()]
        entries = {name: source.read(name) for name in order}
    changed_any = False
    for part in ("word/document.xml",):
        if part not in entries:
            continue
        raw_xml = entries[part].decode("utf-8", errors="replace")
        declarations = re.findall(r'xmlns:([A-Za-z0-9_.]+)\s*=\s*"([^"]*)"', raw_xml)
        for prefix, uri in declarations:
            try:
                ET.register_namespace(prefix, uri)
            except ValueError:
                pass
        root = ET.fromstring(entries[part])
        changed = False

        def set_node_text(node, value):
            node.text = value
            if value and (value[0].isspace() or value[-1].isspace()):
                node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")

        for paragraph in root.iter(f"{{{W_NS}}}p"):
            nodes = list(paragraph.iter(f"{{{W_NS}}}t"))
            if not nodes:
                continue
            while True:
                texts = [node.text or "" for node in nodes]
                joined = "".join(texts)
                starts = []
                position = 0
                for item in texts:
                    starts.append(position)
                    position += len(item)
                split = None
                for match in re.finditer(r"\{\{[^{}]+\}\}", joined):
                    start, end = match.span()
                    hit = [
                        index for index in range(len(nodes))
                        if starts[index] < end
                        and starts[index] + len(texts[index]) > start
                    ]
                    if len(hit) > 1:
                        split = (match, hit, start, end, texts)
                        break
                if split is None:
                    break
                match, hit, start, end, texts = split
                first, last = hit[0], hit[-1]
                first_rel = start - starts[first]
                last_rel = end - starts[last]
                set_node_text(
                    nodes[first],
                    texts[first][:first_rel] + match.group(0),
                )
                for index in hit[1:]:
                    if index == last:
                        set_node_text(nodes[index], texts[index][last_rel:])
                    else:
                        set_node_text(nodes[index], "")
                changed = True
        if changed:
            entries[part] = _serialize_document(root, declarations)
            changed_any = True
    if changed_any:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as target:
            for name in order:
                target.writestr(name, entries[name])
    return changed_any


def apply_logo_policy(path, result, data):
    """Hide or keep the accreditation logo image based on scope ratio.

    The template is supplied by the user. Detection matches the standardized
    logo filename (default ``logo_iso17025.png``; ``logo_iso17025*.png`` is
    accepted) OR identical bytes to the reusable asset
    ``assets/logo_iso17025.png`` (so a Word-inserted copy named image1.png is
    still recognized). Override with ``logo_file`` / ``lab.logo_file``.
    When ``result.accreditation.show_logo`` is false the matching drawing is
    removed from document/header/footer XML parts.
    """
    accreditation = result.get("accreditation") or {}
    logo_file = str(
        accreditation.get("logo_file")
        or data.get("logo_file")
        or (data.get("lab") or {}).get("logo_file")
        or "logo_iso17025.png"
    )
    show_logo = bool(accreditation.get("show_logo"))
    logo_base = os.path.basename(logo_file).lower()
    logo_stem = os.path.splitext(logo_base)[0]
    ref_path = (
        logo_file if os.path.isabs(logo_file)
        else os.path.join(ROOT, "assets", os.path.basename(logo_file))
    )
    ref_bytes = None
    if os.path.isfile(ref_path):
        with open(ref_path, "rb") as handle:
            ref_bytes = handle.read()
    info = {
        "logo_file": logo_base,
        "logo_source": None,
        "show_logo": show_logo,
        "logo_found": False,
        "logo_hidden": False,
        "other_images": [],
    }
    with zipfile.ZipFile(path) as source:
        order = [entry.filename for entry in source.infolist()]
        entries = {name: source.read(name) for name in order}

    parts = [
        name for name in order
        if re.fullmatch(r"word/(document|header\d*|footer\d*)\.xml", name)
    ]
    found = {}
    other_images = set()
    for part in parts:
        rels_name = "word/_rels/" + os.path.basename(part) + ".rels"
        if rels_name not in entries:
            continue
        rel_root = ET.fromstring(entries[rels_name])
        ids = set()
        for rel in rel_root:
            target = rel.get("Target", "")
            base = os.path.basename(target).lower()
            rel_type = rel.get("Type", "")
            if not rel_type.endswith("/image"):
                continue
            matched = None
            if base == logo_base or (
                base.startswith(logo_stem) and base.endswith(".png")
            ):
                matched = "filename"
            elif ref_bytes is not None:
                media_path = os.path.normpath(
                    os.path.join(os.path.dirname(part), target.lstrip("/"))
                ).replace("\\", "/")
                if media_path in entries and entries[media_path] == ref_bytes:
                    matched = "reference_asset"
            if matched:
                ids.add(rel.get("Id"))
                if info["logo_source"] != "filename":
                    info["logo_source"] = matched
            else:
                other_images.add(os.path.basename(target))
        if ids:
            found[part] = ids

    info["logo_found"] = bool(found)
    info["other_images"] = sorted(other_images)
    if show_logo or not found:
        return info

    for part, ids in found.items():
        raw_xml = entries[part].decode("utf-8", errors="replace")
        declarations = re.findall(r'xmlns:([A-Za-z0-9_.]+)\s*=\s*"([^"]*)"', raw_xml)
        for prefix, uri in declarations:
            try:
                ET.register_namespace(prefix, uri)
            except ValueError:
                pass
        root = ET.fromstring(entries[part])
        parent_map = {
            child: parent for parent in root.iter() for child in parent
        }
        for wrapper in ("drawing", "pict"):
            for element in list(root.iter(f"{{{W_NS}}}{wrapper}")):
                refs = set()
                for node in element.iter():
                    for attr, value in node.attrib.items():
                        if (
                            attr.endswith("}embed")
                            or attr.endswith("}id")
                            or attr.endswith("}link")
                        ):
                            refs.add(value)
                if refs & ids:
                    parent = parent_map.get(element)
                    if parent is not None:
                        parent.remove(element)
        entries[part] = _serialize_document(root, declarations)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as target:
        for name in order:
            target.writestr(name, entries[name])
    info["logo_hidden"] = True
    return info


def render_multi(args, data, result, common, sections):
    """Render one DOCX with section-prefixed tokens ``S1_``, ``S2_``, ..."""
    section_results = result.get("sections") or []
    if os.path.abspath(args.template) == os.path.abspath(BASE):
        raise SystemExit(
            "The base template holds one section. Use a custom template with "
            "S1_, S2_, ... tokens, or render one section with --section <id>."
        )

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    run(["close", args.out], check=False)
    shutil.copyfile(args.template, args.out)
    expanded = expand_section_blocks(args.out, len(sections))
    logo_info = apply_logo_policy(args.out, result, data)
    coalesce_tokens_in_docx(args.out)

    first_view = section_view(common, sections[0])
    values = build_values(first_view, section_results[0])
    for index, (section, section_result) in enumerate(
        zip(sections, section_results), start=1
    ):
        view = section_view(common, section)
        values.update(build_section_values(view, section_result, index))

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
    values["INSTRUMEN_KOREKSI"] = instrument_text(
        all_standards, roles=("standard",)
    )
    values["INSTRUMEN_ENV"] = instrument_text(
        all_standards, roles=("environment",)
    )
    resolutions = {
        (section_result.get("uut") or {}).get("resolusi")
        for section_result in section_results
    }
    if len(resolutions) > 1:
        values["RESOLUSI"] = "Per bagian"

    template_tokens = doc_tokens(args.out)
    if not any(re.match(r"S\d+_", token) for token in template_tokens):
        raise SystemExit(
            "Multi-section template needs section tokens such as "
            "{{S1_LABEL}}, {{S1_R1_SP}}, {{S2_LABEL}}, or {{S2_R1_UUT}}."
        )

    leftover = fill(args.out, values, {
        f"S{index}_": len(section_result.get("points", []))
        for index, section_result in enumerate(section_results, start=1)
    }, group_limits=result.get("profile_row_groups") or {})
    warnings = []
    if (not logo_info["show_logo"] and not logo_info["logo_found"]
            and logo_info["other_images"]):
        warnings.append(
            f"Logo file {logo_info['logo_file']!r} not found in template; "
            f"other images: {', '.join(logo_info['other_images'])}. "
            "Logo visibility rule was not applied; standardize the logo filename."
        )
    if not expanded and len(sections) > 1:        warnings.append(
            "Template has no [[SECTION_BEGIN]]/[[SECTION_END]] markers; "
            "only the section blocks already in the template are filled. "
            "Wrap one block with markers to repeat it automatically."
        )
    for index, (section, section_result) in enumerate(
        zip(sections, section_results), start=1
    ):
        view = section_view(common, section)
        label = f"[{section_result.get('label') or section.get('id')}]"
        warnings.extend(check_raw_warnings(
            template_tokens,
            view,
            section_result.get("points", []),
            prefix=f"S{index}_",
            label=label,
        ))
        warnings.extend(check_row_warnings(
            template_tokens,
            section_result.get("points", []),
            prefix=f"S{index}_",
            label=label,
        ))

    if leftover:
        warnings.append(
            "Template tokens without values were left as-is: "
            + ", ".join("{{" + token + "}}" for token in sorted(leftover))
        )

    pdf_path = os.path.splitext(args.out)[0] + ".pdf"
    if args.pdf:
        export_pdf(args.out, pdf_path)

    print(json.dumps({
        "docx": os.path.abspath(args.out),
        "pdf": os.path.abspath(pdf_path) if args.pdf else None,
        "sections": [
            {
                "id": section.get("id"),
                "label": section.get("label"),
                "points": len(section.get("points", [])),
            }
            for section in section_results
        ],
        "points": sum(len(section.get("points", [])) for section in section_results),
        "logo": logo_info,
        "leftover_tokens": sorted(leftover),
        "warnings": warnings,
    }, indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--template", default=BASE)
    parser.add_argument("--section", default=None,
                        help="Render one section id or index from a multi-section result.")
    parser.add_argument("--pdf", action="store_true")
    args = parser.parse_args()
    require_release_lock()

    with open(args.input, encoding="utf-8-sig") as handle:
        data = json.load(handle)
    with open(args.result, encoding="utf-8-sig") as handle:
        result = json.load(handle)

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
        render_multi(args, data, result, common, sections)
        return

    if not result.get("ok"):
        sys.stderr.write("Report blocked:\n")
        for item in result.get("blockers", []):
            sys.stderr.write("  - " + item + "\n")
        raise SystemExit(2)

    points = result.get("points", [])
    is_base = os.path.abspath(args.template) == os.path.abspath(BASE)
    if is_base and len(points) > MAX_ROWS:
        raise SystemExit(f"Base template fits {MAX_ROWS} points; got {len(points)}.")
    if not points:
        raise SystemExit("No computed points to render.")

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    # Drop any officecli resident cache for a previous render at this path.
    run(["close", args.out], check=False)
    shutil.copyfile(args.template, args.out)
    expanded = expand_section_blocks(args.out, 1)
    logo_info = apply_logo_policy(args.out, result, data)
    coalesce_tokens_in_docx(args.out)

    values = build_values(data, result)
    if expanded:
        # One section rendered on a template that carries section tokens.
        values.update(build_section_values(data, result, 1))
    template_tokens = doc_tokens(args.out)
    prefix = "S1_" if expanded else ""
    row_indexes = [
        int(match.group(1))
        for token in template_tokens
        if (match := re.match(rf"{re.escape(prefix)}R(\d+)_", token))
    ]
    leftover = fill(args.out, values, (
        {"": len(points), "S1_": len(points)} if expanded
        else {"": len(points)}
    ), group_limits=result.get("profile_row_groups") or {})
    warnings = []
    if (not logo_info["show_logo"] and not logo_info["logo_found"]
            and logo_info["other_images"]):
        warnings.append(
            f"Logo file {logo_info['logo_file']!r} not found in template; "
            f"other images: {', '.join(logo_info['other_images'])}. "
            "Logo visibility rule was not applied; standardize the logo filename."
        )
    has_raw_tokens = any(
        re.fullmatch(
            rf"{re.escape(prefix)}R\d+_(S\d+|U\d+|STD_RAW|UUT_RAW|RAW\d+|"
            rf"RAW_SIDE|RAW_MEAN|RAW_COUNT|RAW_UNIT)",
            token,
        )
        for token in template_tokens
    )
    if has_raw_tokens:
        for index, point in enumerate(points, start=1):
            uut_n = len(point.get("uut_readings", []))
            std_n = len(point.get("std_readings", []))
            raw_side, raw_values = pick_raw_side(data, point)
            std_slots = max(
                (int(match.group(1)) for token in template_tokens
                 if (match := re.fullmatch(rf"{re.escape(prefix)}R{index}_S(\d+)", token))),
                default=0,
            )
            uut_slots = max(
                (int(match.group(1)) for token in template_tokens
                 if (match := re.fullmatch(rf"{re.escape(prefix)}R{index}_U(\d+)", token))),
                default=0,
            )
            raw_slots = max(
                (int(match.group(1)) for token in template_tokens
                 if (match := re.fullmatch(rf"{re.escape(prefix)}R{index}_RAW(\d+)", token))),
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
                        f"Row {index}: the template has {raw_slots} generic "
                        f"RAW slots but {len(raw_values)} {target} readings "
                        f"were supplied; only the first {raw_slots} are shown."
                    )
                if uut_n > 1 and std_n > 1:
                    warnings.append(
                        f"Row {index}: both UUT and standard have multiple "
                        f"readings; generic RAW tokens show {raw_side}. Use "
                        f"explicit R{index}_S#/R{index}_U# tokens to show both."
                    )

            if uut_n > 1:
                if not uut_slots and not has_uut_join:
                    warnings.append(
                        f"Row {index}: {uut_n} UUT readings were averaged, but "
                        f"the template has no UUT raw-reading placeholder "
                        f"({{{{R{index}_U1}}}}... or {{{{R{index}_UUT_RAW}}}})."
                    )
                elif not has_uut_join and uut_n > uut_slots:
                    warnings.append(
                        f"Row {index}: the template has {uut_slots} UUT raw "
                        f"slots but {uut_n} readings were supplied; only the "
                        f"first {uut_slots} are shown. Add slots or "
                        f"{{{{R{index}_UUT_RAW}}}}."
                    )
            if std_n > 1:
                if not std_slots and not has_std_join:
                    warnings.append(
                        f"Row {index}: {std_n} standard readings were averaged, "
                        f"but the template has no standard raw-reading "
                        f"placeholder ({{{{R{index}_S1}}}}... or "
                        f"{{{{R{index}_STD_RAW}}}})."
                    )
                elif not has_std_join and std_n > std_slots:
                    warnings.append(
                        f"Row {index}: the template has {std_slots} standard "
                        f"raw slots but {std_n} readings were supplied; only "
                        f"the first {std_slots} are shown. Add slots or "
                        f"{{{{R{index}_STD_RAW}}}}."
                    )
    if leftover:
        warnings.append(
            "Template tokens without values were left as-is: "
            + ", ".join("{{" + token + "}}" for token in sorted(leftover))
        )
    if row_indexes and len(points) > max(row_indexes):
        warnings.append(
            f"Template has row placeholders up to R{max(row_indexes)}; "
            f"{len(points)} points supplied."
        )

    pdf_path = os.path.splitext(args.out)[0] + ".pdf"
    if args.pdf:
        export_pdf(args.out, pdf_path)

    print(json.dumps({
        "docx": os.path.abspath(args.out),
        "pdf": os.path.abspath(pdf_path) if args.pdf else None,
        "points": len(points),
        "logo": logo_info,
        "leftover_tokens": sorted(leftover),
        "warnings": warnings,
    }, indent=2))


if __name__ == "__main__":
    main()
