#!/usr/bin/env python3
"""Early template placeholder gate.

Run after compute.py and before render.py/calc.py. Checks the user's LaTeX
``.tex`` template against the values that would be filled. If a placeholder is
unknown or resolves to '-' / 'N/A' because required information is missing,
print the missing list and exit 2 so the agent can ask the user first instead
of discovering leftover tokens at the end.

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
        group_limits = result.get("profile_row_groups") or {}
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
            values["RESOLUSI"] = "Per bagian"
        limits = {
            f"S{index}_": len(sec_result.get("points", []))
            for index, sec_result in enumerate(section_results, start=1)
        }
        group_limits = result.get("profile_row_groups") or {}
        return values, limits, group_limits, True
    values = render.build_values(data, result)
    limits = {"": len(result.get("points", []))}
    if any(re.match(r"S1_", token) for token in tokens):
        values.update(render.build_section_values(data, result, 1))
        limits["S1_"] = len(result.get("points", []))
    return values, limits, result.get("profile_row_groups") or {}, False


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
            "missing": missing,
            "warnings": warnings,
            "tokens_checked": len(tokens),
        }

    for token in tokens:
        if token_trimmed(token, limits, group_limits):
            continue
        if token not in values:
            missing.append({
                "token": token,
                "issue": "unknown_token",
                "hint": hint_for(token),
            })
            continue
        value = str(values[token]).strip()
        if value in ("-", "N/A"):
            if any(re.search(pattern, token) for pattern in SKIP_MISSING_PATTERNS):
                continue
            missing.append({
                "token": token,
                "issue": "missing_value",
                "value": value,
                "hint": hint_for(token),
            })
    return {
        "ok": not missing,
        "template": template,
        "missing": missing,
        "warnings": warnings,
        "tokens_checked": len(tokens),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--template", default=render.BASE)
    parser.add_argument("--section", default=None)
    args = parser.parse_args()
    require_release_lock()

    with open(args.input, encoding="utf-8-sig") as handle:
        data = json.load(handle)
    with open(args.result, encoding="utf-8-sig") as handle:
        result = json.load(handle)

    if not result.get("ok"):
        print(json.dumps({
            "ok": False,
            "result_ok": False,
            "blockers": result.get("blockers", []),
        }, indent=2, ensure_ascii=False))
        raise SystemExit(2)

    report = check_template(data, result, args.template, args.section)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not report["ok"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
