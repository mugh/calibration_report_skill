#!/usr/bin/env python3
"""Early template placeholder gate.

Run after compute.py and before render.py/calc.py. Checks the user's LaTeX
``.tex`` template against the values that would be filled. If a placeholder is
unknown or resolves to '-' / 'N/A' because required information is missing,
print the missing list and exit 2 so the agent can ask the user first instead
of discovering leftover tokens at the end. An explicit '-' or 'N/A' supplied in
the input is accepted; a generated missing fallback is still reported.

Usage:
    python preflight.py --input input.json --result result.json \
        --template template.tex [--section id]
"""

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import render  # noqa: E402
from compute import (  # noqa: E402
    normalize_sections,
    require_release_lock,
    section_view,
)

SCALAR_HINTS = {
    "CERT_NO": "report certificate number (input cert_no or lab.cert_no)",
    "NO_CERT": "report certificate number (input cert_no or lab.cert_no)",
    "UUT_NO_CERT": "instrument's own certificate (uut.no_cer)",
    "STD_NO_CERT": "standard certificate numbers (standards[].no_cer)",
    "NOMET": "uut.nomet",
    "NAMA": "uut.nama",
    "MEREK": "uut.merek",
    "RANGE": "uut.range",
    "SN": "uut.sn",
    "TIPE": "uut.tipe",
    "RESOLUSI": "uut.resolusi",
    "REFERENSI": "uut.referensi",
    "ALAMAT": "uut.alamat",
    "PELANGGAN": "uut.pelanggan",
    "LOKASI": "uut.lokasi",
    "TGL_TERIMA": "uut.tanggal_terima",
    "TGL_KAL": "uut.tanggal_kalibrasi",
    "TEKNISI": "uut.teknisi",
    "APPROVER": "uut.approver",
    "BESARAN": "quantity",
    "INPUT_TYPE": "input_type",
    "SUHU": "environment.temperature readings",
    "RH": "environment.humidity readings",
    "BARO": "barometer",
    "GRAV": "gravitation",
    "PROSEDUR": "lab.procedure",
    "ADDITIONAL_REFERENCE": "additional_reference",
    "REFERENSI_TAMBAHAN": "additional_reference",
    "INSTRUMEN": "standards[]",
    "INSTRUMEN_KOREKSI": "standards[] with role standard",
    "INSTRUMEN_ENV": "standards[] with role environment",
    "STD_LIST": "standards[]",
    "FOOTNOTE": "footnote",
    "DOC_NO": "lab.doc_no",
    "LOGO": "accreditation logo asset (assets/logo_iso17025.png or input logo_file)",
}

ROW_SUFFIX_HINTS = {
    "SP": "setpoint",
    "UUT": "uut readings",
    "STD": "standard readings",
    "CSTD": "standard readings + corrections",
    "CORR": "standard corrections",
    "RES": "result",
    "UNC": "uncertainty result",
    "TOL": "tolerance/conformity",
    "RESO": "uut.resolusi",
}

SKIP_MISSING_PATTERNS = (
    r"^(?:S\d+_)?R\d+_(?:S|U|RAW)\d+$",
    r"(?:PCTERR|PCTRES)",
)

# Core template token -> canonical TXT metadata key (see references/txt-format.md).
TXT_TOKEN_KEYS = {
    "NOMET": ("id",),
    "NAMA": ("nama",),
    "MEREK": ("merek",),
    "TIPE": ("tipe",),
    "SN": ("sn",),
    "RANGE": ("range",),
    "RESOLUSI": ("res",),
    "TGL_KAL": ("tgl",),
    "TGL_TERIMA": ("trm",),
    "TEKNISI": ("tek",),
    "APPROVER": ("app",),
    "PELANGGAN": ("pelanggan",),
    "ALAMAT": ("alamat",),
    "LOKASI": ("lokasi",),
    "REFERENSI": ("ref",),
    "ADDITIONAL_REFERENCE": ("add",),
    "REFERENSI_TAMBAHAN": ("add",),
    "CERT_NO": ("cert_no",),
    "NO_CERT": ("cert_no",),
    "UUT_NO_CERT": ("no_cer",),
    "QUANTITY": ("quantity",),
    "BESARAN": ("quantity",),
    "INPUT_TYPE": ("input_type",),
    "PROSEDUR": ("prosedur",),
    "DOC_NO": ("doc_no",),
    "FOOTNOTE": ("footnote",),
    "BARO": ("baro",),
    "GRAV": ("grav",),
    "SUHU": ("env_t",),
    "RH": ("env_rh",),
    "STD_LIST": ("std",),
    "INSTRUMEN": ("std",),
    "INSTRUMEN_KOREKSI": ("std",),
    "INSTRUMEN_ENV": ("env_alat",),
    "STD_NO_CERT": ("std",),
    "UNIT": ("unit",),
    "RESULT_LABEL": ("result_mode",),
    "TOLERANSI": ("tol",),
    "CONFORMITY": ("tol",),
    "RULE": ("tol",),
    "RESULT_MODE": ("result_mode",),
}


def build_values_for_template(data, result, section=None, tokens=()):
    """Return (values, row_limits, group_limits, multiple_sections)."""
    common, sections = normalize_sections(data)
    section_results = result.get("sections") or []
    if section:
        index, sec = render.find_section(sections, section)
        if index > len(section_results):
            raise SystemExit("Result JSON is older than the input; recompute first.")
        values = render.build_values(
            section_view(common, sec), section_results[index - 1]
        )
        limits = {"": len(section_results[index - 1].get("points", []))}
        if any(re.match(r"S1_", token) for token in tokens):
            values.update(render.build_section_values(
                section_view(common, sec), section_results[index - 1], 1
            ))
            limits["S1_"] = len(section_results[index - 1].get("points", []))
        group_limits = dict(result.get("profile_row_groups") or {})
        if any(re.match(r"S1_", token) for token in tokens):
            for key, value in list(group_limits.items()):
                group_limits["S1_" + key] = value
        return values, limits, group_limits, False

    if len(sections) > 1:
        if len(section_results) != len(sections):
            raise SystemExit("Result JSON is older than the input; recompute first.")
        values = render.build_values(
            section_view(common, sections[0]), section_results[0]
        )
        for index, (sec, sec_result) in enumerate(
            zip(sections, section_results), start=1
        ):
            values.update(
                render.build_section_values(
                    section_view(common, sec), sec_result, index
                )
            )
        all_standards = []
        seen = set()
        sources = [common.get("standards", []) or []]
        sources.extend(
            section_view(common, sec).get("standards", []) or []
            for sec in sections
        )
        for standards in sources:
            for std in standards:
                key = str(std.get("nomet"))
                if key not in seen:
                    seen.add(key)
                    all_standards.append(std)
        values["INSTRUMEN"] = render.instrument_text(all_standards)
        values["INSTRUMEN_KOREKSI"] = render.instrument_text(
            all_standards, roles=("standard",)
        )
        values["INSTRUMEN_ENV"] = render.instrument_text(
            all_standards, roles=("environment",)
        )
        resolutions = {
            (item.get("uut") or {}).get("resolusi") for item in section_results
        }
        if len(resolutions) > 1:
            values["RESOLUSI"] = "Per section"
        limits = {
            f"S{index}_": len(sec_result.get("points", []))
            for index, sec_result in enumerate(section_results, start=1)
        }
        group_limits = dict(result.get("profile_row_groups") or {})
        for index, sec_result in enumerate(section_results, start=1):
            for key, value in (sec_result.get("profile_row_groups") or {}).items():
                group_limits[f"S{index}_{key}"] = value
        return values, limits, group_limits, True
    values = render.build_values(data, result)
    limits = {"": len(result.get("points", []))}
    group_limits = dict(result.get("profile_row_groups") or {})
    if any(re.match(r"S1_", token) for token in tokens):
        values.update(render.build_section_values(data, result, 1))
        limits["S1_"] = len(result.get("points", []))
        for key, value in list(group_limits.items()):
            group_limits["S1_" + key] = value
    return values, limits, group_limits, False


def token_trimmed(token, limits, group_limits):
    match = re.fullmatch(r"(?:S(\d+)_)?R(\d+)_[A-Z0-9_]+", token)
    if match:
        prefix = f"S{match.group(1)}_" if match.group(1) else ""
        limit = limits.get(prefix)
        if limit is not None and int(match.group(2)) > limit:
            return True
    for prefix, limit in (group_limits or {}).items():
        match = re.fullmatch(
            re.escape(prefix) + r"(\d+)_[A-Z0-9_]+", token
        )
        if match and int(match.group(1)) > limit:
            return True
    return False


def hint_for(token):
    base = re.sub(r"^S\d+_", "", token)
    if base in SCALAR_HINTS:
        return "Provide " + SCALAR_HINTS[base] + " in input JSON."
    if base.startswith("SUHU_") or base.startswith("ENV_TEMP_"):
        return "Provide environment.temperature readings in input JSON."
    if base.startswith("RH_") or base.startswith("ENV_RH_"):
        return "Provide environment.humidity readings in input JSON."
    match = re.fullmatch(r"R(\d+)_([A-Z0-9_]+)", base)
    if match:
        suffix = match.group(2)
        if suffix in ROW_SUFFIX_HINTS:
            return (
                f"Row {match.group(1)} needs {ROW_SUFFIX_HINTS[suffix]} "
                "from input/result data."
            )
        return f"Row {match.group(1)} token {suffix} has no value in result."
    return (
        "Placeholder is not recognized by core or the active profile. Fix/remove "
        "the token in the template, or provide the matching data/profile token."
    )


def _txt_meta(data):
    txt = data.get("_txt")
    return txt if isinstance(txt, dict) else None


def _txt_key_lookup(txt, keys):
    keys_info = (txt or {}).get("keys") or {}
    for key in keys:
        if key in keys_info:
            item = keys_info[key]
            return key, item
    return None, None


def txt_hint_for(token, txt):
    """Return a TXT-specific missing-data hint, or None for non-TXT input."""
    if not txt:
        return None
    base = re.sub(r"^S\d+_", "", token)
    keys = TXT_TOKEN_KEYS.get(base)
    if keys is None and (base.startswith("SUHU") or base.startswith("ENV_TEMP")):
        if base.endswith("_UNIT"):
            keys = ("env_t_unit",)
        elif base.endswith("_RES"):
            keys = ("env_t_res",)
        elif base.endswith("_U"):
            keys = ("env_t_cert_u", "env_t_cert_k")
        else:
            keys = ("env_t",)
    if keys is None and (base.startswith("RH") or base.startswith("ENV_RH")):
        if base.endswith("_UNIT"):
            keys = ("env_rh_unit",)
        elif base.endswith("_RES"):
            keys = ("env_rh_res",)
        elif base.endswith("_U"):
            keys = ("env_rh_cert_u", "env_rh_cert_k")
        else:
            keys = ("env_rh",)
    if keys:
        found_key, info = _txt_key_lookup(txt, keys)
        if found_key:
            scope = info.get("scope") or "file"
            label = info.get("scope_label") or ""
            where = f"{scope} scope" + (f" '{label}'" if label else "")
            return (
                f"TXT key '{found_key}' exists at line {info.get('line')} "
                f"({where}) but did not yield a usable value; fill in "
                f"'{found_key}:' at file, [G], [T], or [S] scope."
            )
        return (
            f"TXT is missing metadata key '{keys[0]}'; add "
            f"'{keys[0]}: <value>' at file, [G], [T], or [S] scope "
            "(aliases such as res/std/tol/tgl_kal are accepted)."
        )

    row = re.fullmatch(r"R(\d+)_([A-Z0-9_]+)", base)
    if row:
        suffix = row.group(2)
        columns = txt.get("columns") or {}
        tables = txt.get("tables") or []
        if suffix == "SP":
            if not columns.get("sp"):
                return (
                    "TXT has no setpoint column; add a data table under "
                    "[T] or [S] with whitespace header 'sp inst std' and rows."
                )
        elif suffix in ("UUT",) or re.fullmatch(r"U\d+", suffix):
            if not columns.get("inst"):
                return (
                    "TXT data table has no 'inst' column; add columns "
                    "'inst' (or inst1 inst2 ...) to the table header and one "
                    "reading per row."
                )
            if columns.get("inst", 0) == 0:
                return (
                    "TXT data table has no 'inst' column; add 'inst' to the "
                    "table header."
                )
        elif suffix in ("STD", "CSTD") or re.fullmatch(r"S\d+", suffix):
            if not columns.get("std"):
                return (
                    "TXT data table has no 'std' column; add 'std' (or "
                    "std1 std2 ...) to the table header, or provide a "
                    "'std: [...]' JSON key for standard identities."
                )
            if columns.get("std", 0) == 0:
                return (
                    "TXT data table has no 'std' column; add 'std' to the "
                    "table header."
                )
        if tables:
            first = tables[0]
            return (
                f"TXT data table at line {first.get('line')} has header "
                f"{' '.join(first.get('header') or [])} with "
                f"{first.get('rows')} row(s); check that every row has all "
                "columns filled and enough rows/slots for this token."
            )
        return (
            "TXT has no data table; add a whitespace table header such as "
            "'sp inst std' followed by one row per setpoint under [T] or [S]."
        )

    if re.search(r"_\d+_[A-Z0-9_]+$", base):
        return (
            "Profile row token; supply the profile data in TXT with a 'points: "
            "[...]' JSON key (or a supported data table) inside [T]/[S] scope."
        )
    return None


def blocker_txt_hints(blockers, txt):
    """Map compute blockers to TXT key/column hints when input came from TXT."""
    if not txt:
        return []
    hints = []
    columns = txt.get("columns") or {}
    tables = txt.get("tables") or []
    for blocker in blockers or []:
        low = str(blocker).lower()
        hint = None
        if "point" in low:
            if tables:
                first = tables[0]
                hint = (
                    f"TXT data table at line {first.get('line')} has header "
                    f"{' '.join(first.get('header') or [])} and "
                    f"{first.get('rows')} row(s); add rows under [S]/[T] or "
                    "supply a 'points: [...]' JSON key in [S]/[T] scope."
                )
            else:
                hint = (
                    "TXT has no data table; add a whitespace table header "
                    "'sp inst std' with rows under [T] or [S], or add a "
                    "'points: [...]' JSON key in [S]/[T] scope."
                )
        elif "frequency" in low or "generator" in low:
            hint = (
                "Add the frequency generator to a 'std: [...]' JSON list at "
                "[T]/[G]/file scope (nomet, function/role metadata, "
                "corrections) and list the standard in the data table."
            )
        elif "counter" in low or "timer" in low:
            hint = (
                "Add the counter/timer to a 'std: [...]' JSON list at "
                "[T]/[G]/file scope (function counter_timer, corrections) "
                "and list the standard in the data table."
            )
        elif "standard" in low or "std" in low:
            hint = (
                "Add or fix the 'std: [...]' JSON list at [T]/[G]/file scope "
                "(standard identity, due date, corrections); 'std' table "
                "columns carry only readings."
            )
        elif "tol" in low or "tolerance" in low:
            hint = (
                "Add 'tol: <number>' (or 'tol: <n>% of setpoint', or JSON) at "
                "file/[G]/[T] scope; a [S] 'tol' overrides it per section."
            )
        elif "presentation" in low or "variant" in low:
            hint = "Add 'presentation: <variant>' at file/[G]/[T] scope."
        elif "temperature" in low or "suhu" in low or "humidity" in low or "environment" in low:
            hint = (
                "Add 'suhu:' and/or 'rh:' reading lists at file/[G]/[T] scope "
                "(space-separated numbers)."
            )
        elif "component" in low or "uncertainty" in low:
            hint = (
                "Add 'components: [...]' JSON at file/[G]/[T]/[S] scope for "
                "the uncertainty budget."
            )
        elif "unit" in low or "quantity" in low or "result_mode" in low:
            hint = (
                "Add 'unit:', 'quantity:', and/or 'result_mode:' metadata "
                "keys at file/[G]/[T] scope (optionally overridden in [S])."
            )
        else:
            if columns:
                hint = (
                    "Check the TXT metadata keys and data table columns "
                    f"(sp={columns.get('sp')}, inst={columns.get('inst')}, "
                    f"std={columns.get('std')}); fill or add the missing key "
                    "or table column."
                )
            else:
                hint = (
                    "Check the TXT metadata keys (key: value) and add a data "
                    "table with 'sp inst std' columns if readings are needed."
                )
        hints.append({"blocker": str(blocker), "txt_hint": hint})
    return hints


def check_template(data, result, template, section=None):
    template = os.path.abspath(template)
    source = render.load_template(template)
    section_count = 1 if section else len(normalize_sections(data)[1])
    expanded_source, _ = render.expand_sections_tex(source, section_count)
    tokens = sorted(set(render.TOKEN_RE.findall(expanded_source)))
    values, limits, group_limits, multiple = build_values_for_template(
        data, result, section, tokens
    )
    missing = []
    warnings = []
    txt = _txt_meta(data)
    input_format = "txt" if txt else "json"
    if multiple and os.path.abspath(template) == os.path.abspath(render.BASE):
        missing.append({
            "token": "(base template)",
            "issue": "template_capability",
            "hint": (
                "The base template supports one section only. Provide a custom "
                "multi-section LaTeX template (.tex) with [[SECTION_BEGIN]] "
                "blocks."
            ),
        })
        return {
            "ok": False,
            "template": template,
            "input_format": input_format,
            "missing": missing,
            "warnings": warnings,
            "tokens_checked": len(tokens),
        }

    for token in tokens:
        if token_trimmed(token, limits, group_limits):
            continue
        txt_hint = txt_hint_for(token, txt)
        if token not in values:
            entry = {
                "token": token,
                "issue": "unknown_token",
                "hint": hint_for(token),
            }
            if txt_hint:
                entry["txt_hint"] = txt_hint
            missing.append(entry)
            continue
        raw_value = values[token]
        value = str(raw_value).strip()
        if value in ("-", "N/A"):
            if isinstance(raw_value, render.ExplicitValue):
                continue
            if any(re.search(pattern, token) for pattern in SKIP_MISSING_PATTERNS):
                continue
            entry = {
                "token": token,
                "issue": "missing_value",
                "value": value,
                "hint": hint_for(token),
            }
            if txt_hint:
                entry["txt_hint"] = txt_hint
            missing.append(entry)
    return {
        "ok": not missing,
        "template": template,
        "input_format": input_format,
        "missing": missing,
        "warnings": warnings,
        "tokens_checked": len(tokens),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument(
        "--template", default=None,
        help=(
            "Registry template id or .tex path; default is the profile's "
            "registered default template (base for general)"
        ),
    )
    parser.add_argument("--section", default=None)
    args = parser.parse_args()
    require_release_lock()

    with open(args.input, encoding="utf-8-sig") as handle:
        data = json.load(handle)
    with open(args.result, encoding="utf-8-sig") as handle:
        result = json.load(handle)

    import template_registry
    template_profile = (
        data.get("profile") or result.get("profile") or "general"
    )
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
    gate_ok, gate_info = template_registry.verify_template(
        args.template, template_profile
    )
    if not gate_ok:
        raise SystemExit(
            "Template is not approved for production: " + str(gate_info)
        )

    txt = _txt_meta(data)
    if not result.get("ok"):
        blockers = result.get("blockers", [])
        payload = {
            "ok": False,
            "result_ok": False,
            "input_format": "txt" if txt else "json",
            "blockers": blockers,
        }
        hints = blocker_txt_hints(blockers, txt)
        if hints:
            payload["hints"] = hints
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        raise SystemExit(2)

    report = check_template(data, result, args.template, args.section)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not report["ok"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
