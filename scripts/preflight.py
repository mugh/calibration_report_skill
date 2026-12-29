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

import terms  # noqa: E402

_REGISTRY = terms.load_registry()

SCALAR_HINTS = {
    token: description
    for token, description in _REGISTRY["tokens"]["scalars"].items()
}
SCALAR_HINTS.update({
    "ISO17025_LOGO": "user logo in user/assets/<file> (set input iso17025_logo_file); no logo is bundled",
})

ROW_SUFFIX_HINTS = {
    suffix: description
    for suffix, description in _REGISTRY["tokens"]["row_fields"].items()
}

SKIP_MISSING_PATTERNS = (
    r"^(?:S\d+_)?R\d+_(?:STANDARD|UUT|RAW)_\d+$",
    r"ERROR_PERCENT",
)

TXT_TOKEN_KEYS = {}
for _key, _spec in _REGISTRY["inputs"].items():
    for _token in _spec.get("tokens") or []:
        TXT_TOKEN_KEYS[_token] = (_key,)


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
        all_standards = render.merge_standards(data)
        values["INSTRUMENTS"] = render.instrument_text(all_standards)
        values["INSTRUMENTS_CORRECTION"] = render.instrument_text(
            all_standards, roles=("standard",)
        )
        values["INSTRUMENTS_ENVIRONMENT"] = render.instrument_text(
            all_standards, roles=("environment",)
        )
        render.apply_instrument_values(values, all_standards)
        resolutions = {
            (item.get("uut") or {}).get("resolution") for item in section_results
        }
        if len(resolutions) > 1:
            values["RESOLUTION"] = "Per section"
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
    if base.startswith("ENV_TEMPERATURE"):
        return "Provide environment.temperature readings in input JSON."
    if base.startswith("ENV_HUMIDITY"):
        return "Provide environment.humidity readings in input JSON."
    if re.match(r"INST\d+_[A-Z0-9_]+$", base):
        return "Provide the matching field in the standards list in input JSON."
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
    if keys is None and base.startswith("ENV_TEMPERATURE"):
        if base.endswith("_UNIT"):
            keys = ("env_temperature_unit",)
        elif base.endswith("_RES"):
            keys = ("env_temperature_resolution",)
        elif base.endswith("_U"):
            keys = ("env_temperature_cert_u", "env_temperature_cert_k")
        elif base.endswith("_UNIT"):
            keys = ("env_temperature_unit",)
        else:
            keys = ("env_temperature",)
    if keys is None and base.startswith("ENV_HUMIDITY"):
        if base.endswith("_UNIT"):
            keys = ("env_humidity_unit",)
        elif base.endswith("_RES"):
            keys = ("env_humidity_resolution",)
        elif base.endswith("_U"):
            keys = ("env_humidity_cert_u", "env_humidity_cert_k")
        else:
            keys = ("env_humidity",)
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
        if suffix == "SETPOINT":
            if not columns.get("sp"):
                return (
                    "TXT has no setpoint column; add a data table under "
                    "[T] or [S] with whitespace header 'setpoint uut standard' and rows."
                )
        elif suffix == "UUT" or re.fullmatch(r"UUT_\d+", suffix):
            if not columns.get("inst"):
                return (
                    "TXT data table has no 'uut' column; add columns "
                    "'uut' (or uut1 uut2 ...) to the table header and one "
                    "reading per row."
                )
            if columns.get("inst", 0) == 0:
                return (
                    "TXT data table has no 'uut' column; add 'uut' to the "
                    "table header."
                )
        elif suffix in ("STANDARD", "STANDARD_CORRECTED", "CORRECTION") or re.fullmatch(r"STANDARD_\d+", suffix):
            if not columns.get("std"):
                return (
                    "TXT data table has no 'standard' column; add 'standard' (or "
                    "standard1 standard2 ...) to the table header, or provide a "
                    "'standards: [...]' JSON key for standard identities."
                )
            if columns.get("std", 0) == 0:
                return (
                    "TXT data table has no 'standard' column; add 'standard' to the "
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
            "'setpoint uut standard' followed by one row per setpoint under [T] or [S]."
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
                    "'setpoint uut standard' with rows under [T] or [S], or add a "
                    "'points: [...]' JSON key in [S]/[T] scope."
                )
        elif "frequency" in low or "generator" in low:
            hint = (
                "Add the frequency generator to a 'standards: [...]' JSON list at "
                "[T]/[G]/file scope (asset_id, function/role metadata, "
                "corrections) and list the standard in the data table."
            )
        elif "counter" in low or "timer" in low:
            hint = (
                "Add the counter/timer to a 'standards: [...]' JSON list at "
                "[T]/[G]/file scope (function counter_timer, corrections) "
                "and list the standard in the data table."
            )
        elif "standard" in low or "std" in low:
            hint = (
                "Add or fix the 'standards: [...]' JSON list at [T]/[G]/file scope "
                "(standard identity, due date, corrections); 'standard' table "
                "columns carry only readings."
            )
        elif "tol" in low or "tolerance" in low:
            hint = (
                "Add 'tolerance: <expression>' (for example '1.0' or '5% * setpoint') "
                "or a 'conformity: {...}' JSON object at file/[G]/[T] scope; a [S] "
                "value overrides it per section."
            )
        elif "presentation" in low or "variant" in low:
            hint = "Add 'presentation: <variant>' at file/[G]/[T] scope."
        elif "temperature" in low or "suhu" in low or "humidity" in low or "environment" in low:
            hint = (
                "Add 'env_temperature:' and/or 'env_humidity:' reading lists at "
                "file/[G]/[T] scope (space-separated numbers)."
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
                    f"(setpoint={columns.get('sp')}, uut={columns.get('inst')}, "
                    f"standard={columns.get('std')}); fill or add the missing key "
                    "or table column."
                )
            else:
                hint = (
                    "Check the TXT metadata keys (key: value) and add a data "
                    "table with 'setpoint uut standard' columns if readings are needed."
                )
        hints.append({"blocker": str(blocker), "txt_hint": hint})
    return hints


def check_template(data, result, template, section=None):
    template = os.path.abspath(template)
    source = render.load_template(template)
    common, sections = normalize_sections(data)
    if section:
        _, sec = render.find_section(sections, section)
        instrument_data = render.section_view(common, sec)
    else:
        instrument_data = data
    section_count = 1 if section else len(sections)
    section_results = result.get("sections") or []
    if section:
        index, _sec = render.find_section(sections, section)
        selected_result = (
            section_results[index - 1]
            if index - 1 < len(section_results) else result
        )
        profiles = [
            selected_result.get("profile")
            or data.get("profile") or "general"
        ]
    else:
        report_profile = data.get("profile") or result.get("profile") or "general"
        profiles = [
            (section_result.get("profile") or report_profile)
            for section_result in section_results
        ] or [report_profile]
    expanded_source, _ = render.expand_sections_tex(
        source, section_count, profiles=profiles
    )
    expanded_source = render.expand_instruments_tex(
        expanded_source, render.merge_standards(instrument_data)
    )
    tokens = sorted(set(render.TOKEN_RE.findall(expanded_source)))
    values, limits, group_limits, multiple = build_values_for_template(
        data, result, section, tokens
    )
    missing = []
    warnings = []
    txt = _txt_meta(data)
    input_format = "txt" if txt else "json"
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
            "Template id or .tex path; default is the profile's registered "
            "default (general requires an explicit template)"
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
        args.template = template_registry.resolve_template_ref(requested_template, profile=template_profile)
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
