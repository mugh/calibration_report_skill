#!/usr/bin/env python3
"""Translate calibration TXT input into canonical internal JSON.

The parser reads only canonical English terms from ``terms/core.json`` and the
active profile's ``terms`` block. User terms (including legacy Indonesian
aliases) are mapped through the bundled/user local naming files. Unknown terms are rejected
with the source line number.

Usage:
    python txt_input.py input.txt --out-dir work/inputs
    python txt_input.py input.txt --check
    python txt_input.py input.txt --convert --out canonical.txt
"""

import argparse
import datetime
import json
import math
import os
import re
import sys

import terms

MAX_RAW_SLOTS = terms.load_registry()["table"]["max_slots"]
NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
MISSING_MARKERS = ("-", "N/A")
TAG_RE = re.compile(
    r"^\[\s*(group|g|tool|t|section|s)(?:\s+(.*?))?\s*\]$", re.I
)
META_RE = re.compile(
    r"^([A-Za-z][A-Za-z0-9_ ./\-]*?)\s*:\s*(.*)$"
)
MONTHS = {
    "jan": 1, "january": 1, "januari": 1,
    "feb": 2, "february": 2, "februari": 2,
    "mar": 3, "march": 3, "maret": 3,
    "apr": 4, "april": 4,
    "may": 5, "mei": 5,
    "jun": 6, "june": 6, "juni": 6,
    "jul": 7, "july": 7, "juli": 7,
    "aug": 8, "agu": 8, "ags": 8, "agt": 8, "august": 8, "agustus": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "okt": 10, "october": 10, "oktober": 10,
    "nov": 11, "november": 11,
    "dec": 12, "des": 12, "december": 12, "desember": 12,
}


class TxtInputError(ValueError):
    """Parse error carrying the source line number."""

    def __init__(self, line, message, source=None):
        self.line = int(line or 1)
        self.message = message
        self.source = source
        super().__init__(f"line {self.line}: {message}")


class Scope:
    def __init__(self, kind, label="", line=0):
        self.kind = kind
        self.label = label
        self.line = line
        self.keys = {}
        self.profile_keys = {}
        self.profile_name = None
        self.table = None


def _normalize_key(raw):
    return terms.normalize_term(raw)


def _strip_inline_comment(line):
    """Strip a trailing # comment outside quotes (only at line start/space)."""
    in_quote = None
    escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
            continue
        if char == "\\" and in_quote:
            escaped = True
            continue
        if in_quote:
            if char == in_quote:
                in_quote = None
            continue
        if char in ("'", '"'):
            in_quote = char
            continue
        if char == "#" and (index == 0 or line[index - 1].isspace()):
            return line[:index]
    return line


def _json_balance(text):
    depth = 0
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
    return depth


def _number(text, what, line, source=None):
    value = str(text).strip()
    if not NUMBER_RE.fullmatch(value):
        raise TxtInputError(
            line,
            f"{what} must be a plain number with decimal point '.' and no "
            f"unit/text: {text!r}",
            source,
        )
    parsed = float(value)
    if not math.isfinite(parsed):
        raise TxtInputError(line, f"{what} is not finite: {text!r}", source)
    return parsed


def _date(text, what, line, source=None):
    raw = str(text).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        try:
            return datetime.date.fromisoformat(raw).isoformat()
        except ValueError:
            raise TxtInputError(line, f"invalid {what}: {raw!r}", source)
    match = re.fullmatch(
        r"(\d{1,2})[\s/.-]+([A-Za-z]+|\d{1,2})[\s/.-]+(\d{4})", raw
    )
    if match:
        day = int(match.group(1))
        token = match.group(2)
        if token.isdigit():
            month = int(token)
        else:
            month = MONTHS.get(token.lower())
        year = int(match.group(3))
        if month:
            try:
                return datetime.date(year, month, day).isoformat()
            except ValueError:
                pass
    raise TxtInputError(
        line,
        f"invalid {what} {raw!r}; use YYYY-MM-DD or e.g. '16 Dec 2026'",
        source,
    )


def _number_list(text, what, line, source=None):
    tokens = [item for item in re.split(r"[\s,]+", str(text).strip()) if item]
    if not tokens:
        raise TxtInputError(line, f"{what} is empty", source)
    return [_number(item, what, line, source) for item in tokens]


def _id_list(text, what, line, source=None):
    tokens = [item for item in re.split(r"[\s,]+", str(text).strip()) if item]
    if not tokens:
        raise TxtInputError(line, f"{what} is empty", source)
    return tokens


def _json_value(text, what, line, source=None):
    raw = str(text).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise TxtInputError(
            line, f"{what} must be valid JSON ({exc.msg}): {raw!r}", source
        )


def _standard_objects(text, role, line, source=None):
    raw = str(text).strip()
    if raw.upper() in ("-", "N/A", "NA"):
        return []
    if raw.startswith("[") or raw.startswith("{"):
        value = _json_value(raw, f"{role} standards", line, source)
        items = value if isinstance(value, list) else [value]
        result = []
        for item in items:
            if not isinstance(item, dict):
                raise TxtInputError(
                    line, f"{role} standards JSON must contain objects", source
                )
            obj = dict(item)
            obj.setdefault("role", role)
            result.append(obj)
        return result
    return [
        {"asset_id": asset_id, "role": role}
        for asset_id in _id_list(raw, f"{role} standards", line, source)
    ]


def _resolve_component_fields(item, local_maps, registry, line, source=None, name_hint=None):
    if not isinstance(item, dict):
        raise TxtInputError(line, "component entries must be JSON objects", source)
    allowed = registry["component_fields"]
    aliases = local_maps.get("component") or {}
    out = {}
    for raw_key, value in item.items():
        norm = terms.normalize_term(raw_key)
        canonical = aliases.get(norm)
        if canonical not in allowed:
            canonical = norm if norm in allowed else None
        if canonical is None:
            label = name_hint or item.get("name") or "component"
            raise TxtInputError(
                line,
                f'Component "{label}": unknown field "{raw_key}"',
                source,
            )
        if canonical in out:
            raise TxtInputError(
                line, f'Component: field "{canonical}" supplied twice', source
            )
        out[canonical] = value
    return out


def _translate_components(value, local_maps, registry, line, source=None):
    if not isinstance(value, list):
        raise TxtInputError(line, "components must be a JSON array", source)
    translated = []
    for item in value:
        if not isinstance(item, dict):
            raise TxtInputError(line, "components entries must be JSON objects", source)
        translated.append(
            _resolve_component_fields(item, local_maps, registry, line, source)
        )
    return translated


def _parse_tolerance_shorthand(text, line, source=None):
    raw = str(text).strip()
    if raw.startswith("{"):
        value = _json_value(text, "tolerance", line, source)
        if not isinstance(value, dict):
            raise TxtInputError(line, "tolerance JSON must be an object", source)
        return {"conformity": value}
    cleaned = re.sub(
        r"\s*\(\s*(?:simple\s+acceptance|guard\s*band)\s*\)\s*$", "", raw,
        flags=re.I,
    ).strip()
    if not cleaned:
        raise TxtInputError(line, "tolerance is empty", source)
    match = re.fullmatch(
        r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*%\s*(?:of\s+)?(?:setpoint|sp)\b",
        cleaned,
        flags=re.I,
    )
    if match:
        cleaned = f"{match.group(1)}% * setpoint"
    return {
        "conformity": {
            "enabled": True,
            "mode": "simple",
            "tolerance": cleaned,
        }
    }


def _parse_value(canonical, spec, raw, line, local_maps, registry, source=None):
    text = str(raw).strip()
    if not text:
        raise TxtInputError(line, f"key {canonical!r} has an empty value", source)
    if spec.get("allow_missing") and text.upper() in MISSING_MARKERS:
        return "N/A" if text.upper() == "N/A" else "-"
    kind = spec["kind"]
    if kind == "text":
        if text.lower() == "n/a":
            return "N/A"
        return text
    if kind == "number":
        return _number(text, canonical, line, source)
    if kind == "date":
        return _date(text, canonical, line, source)
    if kind == "number_list":
        return _number_list(text, canonical, line, source)
    if kind == "enum":
        norm = terms.normalize_term(text)
        mapped = local_maps["values"].get(norm, norm)
        aliases = {
            terms.normalize_term(alias): target
            for alias, target in (spec.get("aliases") or {}).items()
        }
        mapped = aliases.get(mapped, mapped)
        allowed = spec.get("values") or []
        if mapped not in allowed:
            raise TxtInputError(
                line,
                f"{canonical} must be one of {', '.join(allowed)}; got {text!r}",
                source,
            )
        return mapped
    if kind == "standards":
        return _standard_objects(text, "standard", line, source)
    if kind == "env_instruments":
        return _standard_objects(text, "environment", line, source)
    if kind == "json_dict":
        value = _json_value(text, canonical, line, source)
        if not isinstance(value, dict):
            raise TxtInputError(line, f"{canonical} must be a JSON object", source)
        return value
    if kind == "json_list":
        value = _json_value(text, canonical, line, source)
        if not isinstance(value, list):
            raise TxtInputError(line, f"{canonical} must be a JSON array", source)
        if canonical == "components":
            return _translate_components(value, local_maps, registry, line, source)
        for item in value:
            if not isinstance(item, dict):
                raise TxtInputError(
                    line, f"{canonical} entries must be JSON objects", source
                )
        return value
    if kind == "tolerance":
        return _parse_tolerance_shorthand(text, line, source)
    raise TxtInputError(line, f"key {canonical!r} has unsupported kind {kind!r}", source)


def _parse_core_header(line_text, line, local_maps, registry, source=None):
    tokens = line_text.split()
    if not tokens:
        raise TxtInputError(line, "empty table header", source)
    names = []
    inst_cols = {}
    std_cols = {}
    sp_col = None
    for index, token in enumerate(tokens):
        if "," in token:
            raise TxtInputError(
                line, "new format tables are whitespace-separated, not comma",
                source,
            )
        canonical = terms.resolve_core_table_header(token, local_maps, registry)
        if canonical is None:
            raise TxtInputError(
                line,
                f"unknown table column {token!r}; allowed: setpoint, uut/uutN, "
                "standard/standardN",
                source,
            )
        match = re.fullmatch(r"(setpoint|uut|standard)(\d*)", canonical)
        column, number_text = match.groups()
        if column == "setpoint":
            if number_text or sp_col is not None:
                raise TxtInputError(line, f"duplicate or invalid column {token!r}", source)
            sp_col = index
            names.append("sp")
            continue
        target = inst_cols if column == "uut" else std_cols
        if number_text:
            number = int(number_text)
            if number < 1 or number > MAX_RAW_SLOTS:
                raise TxtInputError(
                    line,
                    f"column {token!r}: repeat slot must be 1..{MAX_RAW_SLOTS}",
                    source,
                )
            if number in target:
                raise TxtInputError(line, f"duplicate column {token!r}", source)
            target[number] = index
        else:
            if 0 in target:
                raise TxtInputError(line, f"duplicate column {token!r}", source)
            target[0] = index
        names.append(column + number_text)
    if sp_col is None:
        raise TxtInputError(line, "table header needs a 'setpoint' column", source)
    for column, target, label in (
        ("uut", inst_cols, "uut"), ("standard", std_cols, "standard")
    ):
        if not target:
            raise TxtInputError(
                line, f"table header needs at least one {label} column", source
            )
        bare = 0 in target
        if bare and len(target) > 1:
            raise TxtInputError(
                line,
                f"use either bare '{label}' or numbered '{label}1 {label}2 ...', "
                "not both",
                source,
            )
        if not bare:
            numbers = sorted(target)
            if numbers != list(range(1, len(numbers) + 1)):
                raise TxtInputError(
                    line,
                    f"{label} columns must be numbered consecutively from 1; "
                    f"got {sorted(name for name in names if name.startswith(label))}",
                    source,
                )
    return {
        "kind": "core",
        "header": names,
        "sp_col": sp_col,
        "inst_cols": inst_cols,
        "std_cols": std_cols,
        "line": line,
        "rows": [],
    }


def _ordered_columns(mapping):
    if 0 in mapping:
        return [mapping[0]]
    return [mapping[index] for index in sorted(mapping)]


def _parse_row(line_text, table, line, source=None):
    tokens = line_text.split()
    if len(tokens) != len(table["header"]):
        raise TxtInputError(
            line,
            f"row has {len(tokens)} fields, header has {len(table['header'])}; "
            "use whitespace between values and no commas",
            source,
        )
    values = []
    for token in tokens:
        if "," in token:
            raise TxtInputError(
                line,
                f"value {token!r} contains a comma; tables are "
                "whitespace-separated and decimal point is '.'",
                source,
            )
        values.append(_number(token, f"table value {token!r}", line, source))
    point = {
        "setpoint": values[table["sp_col"]],
        "uut": [values[index] for index in _ordered_columns(table["inst_cols"])],
        "std": [values[index] for index in _ordered_columns(table["std_cols"])],
    }
    table["rows"].append((line, point))


def _parse_profile_table_header(
    line_text, line, profile, terms_block, local_maps, source=None
):
    table_spec = terms_block.get("table") or {}
    label_column = terms.normalize_term(table_spec.get("label_column") or "")
    raw_tokens = line_text.split()
    if any("," in token for token in raw_tokens):
        raise TxtInputError(
            line, "profile tables are whitespace-separated, not comma", source
        )
    if not raw_tokens:
        raise TxtInputError(line, "empty profile table header", source)
    first = terms.resolve_profile_table_word(
        raw_tokens[0], profile, local_maps, terms_block, allow_suffix=False
    )
    if first != label_column:
        return None
    columns = []
    for token in raw_tokens[1:]:
        resolved = terms.resolve_profile_table_word(
            token, profile, local_maps, terms_block, allow_suffix=True
        )
        if resolved is None or resolved == label_column:
            raise TxtInputError(
                line,
                f"unknown profile table column {token!r} for profile {profile!r}",
                source,
            )
        columns.append(resolved)
    if not columns:
        raise TxtInputError(line, "profile table needs at least one data column", source)
    if len(set(columns)) != len(columns):
        raise TxtInputError(line, "duplicate profile table column", source)
    ok, reason = terms.profile_table_columns_ok(columns, terms_block)
    if not ok:
        raise TxtInputError(line, reason, source)
    return {
        "kind": "profile",
        "label_column": label_column,
        "header": [label_column] + columns,
        "columns": columns,
        "line": line,
        "rows": [],
    }


def _parse_profile_table_row(
    line_text, line, table, profile, terms_block, local_maps, source=None
):
    tokens = line_text.split()
    if len(tokens) != len(table["header"]):
        raise TxtInputError(
            line,
            f"row has {len(tokens)} fields, header has {len(table['header'])}; "
            "use whitespace between values and no commas",
            source,
        )
    if any("," in token for token in tokens):
        raise TxtInputError(
            line,
            "value contains a comma; tables are whitespace-separated",
            source,
        )
    label = terms.resolve_profile_table_word(
        tokens[0], profile, local_maps, terms_block, allow_suffix=False
    )
    row_labels = [
        terms.normalize_term(item)
        for item in ((terms_block.get("table") or {}).get("row_labels") or [])
    ]
    if label is None or (row_labels and label not in row_labels):
        raise TxtInputError(
            line,
            f"unknown profile table row label {tokens[0]!r} for profile {profile!r}",
            source,
        )
    row = {table["label_column"]: label}
    for column, token in zip(table["columns"], tokens[1:]):
        row[column] = token
    table["rows"].append((line, row))


def _effective_profile(file_scope, current_group, current_tool, current_scope):
    scopes = [
        file_scope,
        current_group,
        current_tool["scope"] if current_tool else None,
        current_scope,
    ]
    name = "general"
    for scope in scopes:
        if scope is None:
            continue
        if getattr(scope, "profile_name", None):
            name = scope.profile_name
        elif "profile" in scope.keys:
            value = scope.keys["profile"].get("value")
            if value:
                name = value
    return name


def _valid_section_profile(name):
    value = str(name or "").strip()
    if value == "general":
        return value
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
        return None
    manifest = os.path.join(terms.PROFILES_DIR, value, "profile.json")
    if not os.path.isfile(manifest):
        return None
    return value


def _prepare_lines(lines, mapped):
    """Join multi-line JSON values into one logical metadata entry."""
    prepared = []
    index = 0
    total = len(lines)
    while index < total:
        line_no = mapped(index + 1)
        cleaned = _strip_inline_comment(lines[index]).strip()
        meta = META_RE.match(cleaned)
        if not meta:
            prepared.append((line_no, cleaned, None))
            index += 1
            continue
        key_text = meta.group(1).strip()
        value = meta.group(2).strip()
        starts_json = value[:1] in ("{", "[")
        next_json = False
        if not value:
            look = index + 1
            while look < total:
                nxt = _strip_inline_comment(lines[look]).strip()
                if nxt:
                    break
                look += 1
            if look < total:
                next_json = _strip_inline_comment(lines[look]).strip()[:1] in ("{", "[")
        if not starts_json and not next_json:
            prepared.append((line_no, cleaned, (key_text, value)))
            index += 1
            continue
        parts = [value] if value else []
        cursor = index + 1
        while True:
            if parts and _json_balance("\n".join(parts)) <= 0:
                break
            if cursor >= total:
                break
            nxt = _strip_inline_comment(lines[cursor]).strip()
            if nxt and TAG_RE.match(nxt):
                break
            if nxt:
                parts.append(nxt)
            cursor += 1
        combined = "\n".join(parts)
        prepared.append((line_no, cleaned, (key_text, combined)))
        index = cursor
    return prepared


def _merge_scopes(scopes):
    merged = {}
    for scope in scopes:
        if scope is None:
            continue
        for key, item in scope.keys.items():
            merged[key] = item
    return merged


def _plain(entries):
    return {key: item["value"] for key, item in entries.items()}


def _set_path(data, path, value):
    parts = path.split(".")
    cursor = data
    for part in parts[:-1]:
        cursor = cursor.setdefault(part, {})
    cursor[parts[-1]] = value


def _standards_from_entries(entries):
    merged = []
    seen = set()
    for key in ("standards", "environment_instruments"):
        if key not in entries:
            continue
        items = entries[key]["value"]
        for item in items:
            if not isinstance(item, dict):
                continue
            ident = (str(item.get("asset_id")), item.get("role", "standard"))
            if ident in seen:
                continue
            seen.add(ident)
            merged.append(item)
    return merged


def _apply_common(entries, data):
    if "uut" in entries:
        data.setdefault("uut", {}).update(entries["uut"]["value"] or {})
    registry = terms.load_registry()
    for canonical, item in entries.items():
        spec = registry["inputs"].get(canonical)
        if spec is None:
            continue
        if canonical == "uut":
            continue
        if canonical in ("standards", "environment_instruments"):
            continue
        if canonical in ("tolerance", "conformity"):
            continue
        target = spec.get("target")
        if target and target.startswith("uut."):
            data.setdefault("uut", {})[target.split(".", 1)[1]] = item["value"]
        elif target:
            _set_path(data, target, item["value"])
    if "tolerance" in entries:
        data["conformity"] = dict(entries["tolerance"]["value"]["conformity"])
    elif "conformity" in entries:
        data["conformity"] = entries["conformity"]["value"]
    env = data.get("environment")
    if isinstance(env, dict):
        for side, default_unit in (("temperature", "deg C"), ("humidity", "%RH")):
            block = env.get(side)
            if isinstance(block, dict):
                block.setdefault("unit", default_unit)
    standards = _standards_from_entries(entries)
    if standards:
        data["standards"] = standards
    return data


def _apply_section(entries, section, outer_entries):
    registry = terms.load_registry()
    for canonical, item in entries.items():
        if canonical in ("standards", "environment_instruments"):
            continue
        spec = registry["inputs"].get(canonical)
        if spec is None:
            continue
        if canonical == "label":
            section["label"] = item["value"]
            continue
        if canonical == "tolerance":
            section["conformity"] = dict(item["value"]["conformity"])
            continue
        if canonical == "conformity":
            section["conformity"] = item["value"]
            continue
        target = spec.get("target")
        if target and target.startswith("uut."):
            section[target.split(".", 1)[1]] = item["value"]
        elif target:
            section[target.split(".")[-1]] = item["value"]
        else:
            raise TxtInputError(
                item.get("line"),
                f"key {item.get('raw_key', canonical)!r} is not allowed inside [S]",
                item.get("source"),
            )
    if any(key in entries for key in ("standards", "environment_instruments")):
        standard_entries = {}
        for key in ("standards", "environment_instruments"):
            if key in entries:
                standard_entries[key] = entries[key]
            elif key in outer_entries:
                standard_entries[key] = outer_entries[key]
        standards = _standards_from_entries(standard_entries)
        if standards:
            section["standards"] = standards
    return section


def _safe_stem(tool, index, data):
    uut = data.get("uut") or {}
    ident = str(uut.get("asset_id") or tool.get("label") or f"tool{index}")
    ident = re.sub(r"[^A-Za-z0-9_.-]+", "_", ident).strip("_") or f"tool{index}"
    date_text = str(uut.get("calibration_date") or "")
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", date_text)
    date_part = "".join(match.groups()) if match else "no_date"
    return f"Report_{ident}_{date_part}"


def _key_info(item, scope_kind):
    return {
        "key": item.get("raw_key") or item.get("key", ""),
        "canonical": item.get("key", ""),
        "line": item.get("line"),
        "scope": scope_kind,
        "scope_label": item.get("scope_label", ""),
    }


def parse_text(text, source="<input>", name="input.txt", local_maps=None):
    """Parse strict G/T/S TXT text into a list of tool dicts."""
    local_maps = local_maps or terms.load_local_naming()
    registry = terms.load_registry()
    scopes = []
    file_scope = Scope("file", line=1)
    current_group = None
    current_tool = None
    current_scope = None
    tools = []

    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for line_no, line_text, meta_entry in _prepare_lines(lines, lambda n: n):
        if not line_text and meta_entry is None:
            continue
        if line_text == "--":
            continue

        if meta_entry is None:
            tag = TAG_RE.match(line_text)
            if tag:
                keyword = tag.group(1).lower()
                label = (tag.group(2) or "").strip()
                kind = (
                    "G" if keyword in ("g", "group")
                    else "T" if keyword in ("t", "tool")
                    else "S"
                )
                if kind == "G":
                    current_group = Scope("group", label, line_no)
                    current_tool = None
                    current_scope = current_group
                    continue
                if kind == "T":
                    current_tool = {
                        "label": label,
                        "line": line_no,
                        "scope": Scope("tool", label, line_no),
                        "sections": [],
                        "group": current_group,
                    }
                    tools.append(current_tool)
                    current_scope = current_tool["scope"]
                    continue
                if current_tool is None:
                    raise TxtInputError(line_no, "[S] must follow a [T] block", source)
                if current_tool["scope"].table is not None:
                    raise TxtInputError(
                        line_no,
                        "do not mix a direct [T] table with [S] sections; put the "
                        "data table under each [S]",
                        source,
                    )
                section = Scope("section", label, line_no)
                current_tool["sections"].append(section)
                current_scope = section
                continue

        if current_scope is None:
            current_scope = file_scope

        profile_name = _effective_profile(
            file_scope, current_group, current_tool, current_scope
        )
        profile_terms = terms.load_profile_terms(profile_name)

        if (
            meta_entry is not None
            and current_scope.table is not None
            and current_scope.table.get("kind") == "profile"
        ):
            meta_entry = None

        if meta_entry is not None:
            key_raw = meta_entry[0].strip()
            key_norm = _normalize_key(key_raw)
            value_raw = meta_entry[1].strip()
            canonical, origin = terms.resolve_key(
                key_raw, profile_name, local_maps, registry
            )
            if canonical is None:
                raise TxtInputError(
                    line_no,
                    f"unknown key {key_raw!r} (normalized {key_norm!r}); add the "
                    "term to local_naming.txt or see references/txt-format.md",
                    source,
                )
            if current_scope.table is not None:
                raise TxtInputError(
                    line_no,
                    "metadata key appears after the data table in the same "
                    "scope; move keys above the table or open a new [S]/[T]/[G]",
                    source,
                )
            if canonical == "profile" and current_scope.kind == "section":
                selected = _valid_section_profile(value_raw)
                if selected is None:
                    raise TxtInputError(
                        line_no,
                        f"unknown profile {value_raw!r} in section [S]",
                        source,
                    )
                if current_scope.profile_name is not None:
                    raise TxtInputError(
                        line_no, "duplicate profile key in the same scope", source
                    )
                current_scope.profile_name = selected
                profile_terms = terms.load_profile_terms(selected)
                continue
            if origin == "profile":
                if canonical in current_scope.profile_keys:
                    raise TxtInputError(
                        line_no, f"duplicate key {key_raw!r} in the same scope",
                        source,
                    )
                decl = (profile_terms.get("keys") or {}).get(canonical) or {}
                typ = str(decl.get("type") or "text")
                value = _parse_profile_value(typ, value_raw, key_raw, line_no, source)
                current_scope.profile_keys[canonical] = {
                    "value": value,
                    "line": line_no,
                    "key": canonical,
                    "raw_key": key_raw,
                    "scope": current_scope.kind,
                    "scope_label": current_scope.label,
                    "source": source,
                }
                continue
            spec = registry["inputs"][canonical]
            if canonical in ("tolerance", "conformity") and (
                ("tolerance" in current_scope.keys and canonical == "conformity")
                or ("conformity" in current_scope.keys and canonical == "tolerance")
            ):
                raise TxtInputError(
                    line_no,
                    "use either conformity or tolerance shorthand in one scope, not both",
                    source,
                )
            if current_scope.kind == "section" and "section" not in spec.get("scopes", []):
                raise TxtInputError(
                    line_no,
                    f"report-level key {key_raw!r} is not allowed inside [S]; "
                    "move it to file, [G], or [T] scope (only section keys "
                    "are overridable per [S])",
                    source,
                )
            if canonical in current_scope.keys:
                raise TxtInputError(
                    line_no, f"duplicate key {key_raw!r} in the same scope", source
                )
            value = _parse_value(
                canonical, spec, value_raw, line_no, local_maps, registry, source
            )
            current_scope.keys[canonical] = {
                "value": value,
                "line": line_no,
                "key": canonical,
                "raw_key": key_raw,
                "scope": current_scope.kind,
                "scope_label": current_scope.label,
                "source": source,
            }
            continue

        if current_scope.kind in ("file", "group"):
            raise TxtInputError(
                line_no,
                "metadata keys at file/group scope use 'key: value'; data "
                "table must be under [T] or [S]",
                source,
            )
        if current_scope.kind == "tool" and current_tool["sections"]:
            raise TxtInputError(
                line_no,
                "tool already has [S] sections; put the data table under a [S]",
                source,
            )
        if current_scope.table is None:
            table_spec = profile_terms.get("table") or {}
            if table_spec and profile_name != "general":
                table = _parse_profile_table_header(
                    line_text, line_no, profile_name, profile_terms,
                    local_maps, source,
                )
            else:
                table = None
            if table is None:
                table = _parse_core_header(
                    line_text, line_no, local_maps, registry, source
                )
            current_scope.table = table
        elif current_scope.table.get("kind") == "profile":
            _parse_profile_table_row(
                line_text, line_no, current_scope.table, profile_name, profile_terms,
                local_maps, source,
            )
        else:
            _parse_row(line_text, current_scope.table, line_no, source)

    if not tools:
        raise TxtInputError(1, "no [T] tool block found", source)

    parsed = []
    for index, tool in enumerate(tools, start=1):
        tool_scope = tool["scope"]
        sections = tool["sections"]
        outer_scopes = [file_scope]
        if tool.get("group") is not None:
            outer_scopes.append(tool["group"])
        outer_scopes.append(tool_scope)
        outer_entries = _merge_scopes(outer_scopes)

        if sections:
            if tool_scope.table is not None:
                raise TxtInputError(
                    tool["line"], "tool mixes a direct table with [S] sections",
                    source,
                )
            for section in sections:
                has_points_key = "points" in section.keys
                section_profile = _effective_profile(
                    file_scope, tool.get("group"), tool, section
                )
                section_report_only = terms.profile_report_only(section_profile)
                if section.table is not None and has_points_key:
                    raise TxtInputError(
                        section.keys["points"]["line"],
                        "section has both 'points:' JSON and a data table; use "
                        "one data source",
                        source,
                    )
                if (
                    section.table is None
                    and not has_points_key
                    and "points" not in outer_entries
                    and not section_report_only
                ):
                    raise TxtInputError(
                        section.line,
                        f"section {section.label or index!r} has no data table "
                        "or 'points:' JSON",
                        source,
                    )
                if section.table is not None and not section.table["rows"]:
                    raise TxtInputError(
                        section.table["line"], "data table has a header but no rows",
                        source,
                    )
        else:
            has_points_key = "points" in outer_entries
            tool_profile = _effective_profile(
                file_scope, tool.get("group"), tool, tool_scope
            )
            tool_report_only = terms.profile_report_only(tool_profile)
            if tool_scope.table is not None and has_points_key:
                raise TxtInputError(
                    outer_entries["points"]["line"],
                    "tool has both 'points:' JSON and a data table; use one "
                    "data source",
                    source,
                )
            if (
                tool_scope.table is None
                and not has_points_key
                and not tool_report_only
            ):
                raise TxtInputError(
                    tool["line"],
                    f"tool {tool['label'] or index!r} has no data table or "
                    "'points:' JSON",
                    source,
                )
            if tool_scope.table is not None and not tool_scope.table["rows"]:
                raise TxtInputError(
                    tool_scope.table["line"], "data table has a header but no rows",
                    source,
                )

        section_entries_list = [section.keys for section in sections]
        effective_report_entries = dict(outer_entries)
        data = {}
        _apply_common(effective_report_entries, data)
        data.setdefault("uut", {})

        tables_info = []
        if sections:
            section_payloads = []
            for section, section_entries in zip(sections, section_entries_list):
                section_payload = {}
                if section.label:
                    section_payload["label"] = section.label
                if section.profile_name:
                    section_payload["profile"] = section.profile_name
                section_profile_keys = {
                    key: item["value"]
                    for key, item in section.profile_keys.items()
                }
                if section_profile_keys:
                    section_payload.setdefault("profile_txt", {})["keys"] = section_profile_keys
                _apply_section(section_entries, section_payload, outer_entries)
                outer_plain = _plain(outer_entries)
                if "resolution" not in section_payload and "resolution" in outer_plain:
                    section_payload["resolution"] = outer_plain["resolution"]
                if "range" not in section_payload and "range" in outer_plain:
                    section_payload["range"] = outer_plain["range"]
                if section.table is not None:
                    if section.table.get("kind") == "profile":
                        section_payload.setdefault("profile_txt", {})["tables"] = [{
                            "line": section.table["line"],
                            "label_column": section.table["label_column"],
                            "columns": section.table["columns"],
                            "rows": [row for _line, row in section.table["rows"]],
                        }]
                        tables_info.append({
                            "scope": "section",
                            "label": section.label,
                            "line": section.table["line"],
                            "header": section.table["header"],
                            "kind": "profile",
                            "columns": section.table["columns"],
                            "rows": len(section.table["rows"]),
                        })
                    else:
                        section_payload["points"] = [
                            point for _line, point in section.table["rows"]
                        ]
                        tables_info.append({
                            "scope": "section",
                            "label": section.label,
                            "line": section.table["line"],
                            "header": section.table["header"],
                            "inst_columns": _ordered_columns(section.table["inst_cols"]),
                            "std_columns": _ordered_columns(section.table["std_cols"]),
                            "rows": len(section.table["rows"]),
                        })
                elif "points" in section_entries:
                    section_payload["points"] = section_entries["points"]["value"]
                section_payloads.append(section_payload)
            data["sections"] = section_payloads
        else:
            if tool_scope.table is not None:
                if tool_scope.table.get("kind") == "profile":
                    tables_info.append({
                        "scope": "tool",
                        "label": tool.get("label", ""),
                        "line": tool_scope.table["line"],
                        "header": tool_scope.table["header"],
                        "kind": "profile",
                        "columns": tool_scope.table["columns"],
                        "rows": len(tool_scope.table["rows"]),
                    })
                    data.setdefault("profile_txt", {}).setdefault("tables", []).append({
                        "line": tool_scope.table["line"],
                        "label_column": tool_scope.table["label_column"],
                        "columns": tool_scope.table["columns"],
                        "rows": [row for _line, row in tool_scope.table["rows"]],
                    })
                else:
                    data["points"] = [
                        point for _line, point in tool_scope.table["rows"]
                    ]
                    tables_info.append({
                        "scope": "tool",
                        "label": tool.get("label", ""),
                        "line": tool_scope.table["line"],
                        "header": tool_scope.table["header"],
                        "inst_columns": _ordered_columns(tool_scope.table["inst_cols"]),
                        "std_columns": _ordered_columns(tool_scope.table["std_cols"]),
                        "rows": len(tool_scope.table["rows"]),
                    })
            elif "points" in outer_entries:
                data["points"] = outer_entries["points"]["value"]

        profile_keys = {}
        for scope in outer_scopes:
            for key, item in scope.profile_keys.items():
                profile_keys[key] = item["value"]
        if profile_keys:
            data.setdefault("profile_txt", {})["keys"] = profile_keys

        keys_info = {}
        key_uses = []
        for key, item in effective_report_entries.items():
            info = _key_info(item, item.get("scope", "file"))
            keys_info[key] = info
            key_uses.append(dict(info, canonical_key=key))
        for section in sections:
            for key, item in section.keys.items():
                info = _key_info(item, "section")
                info["scope_label"] = section.label
                keys_info[key] = info
                key_uses.append(dict(info, canonical_key=key))
        columns = {
            "sp": any("sp" in table["header"] for table in tables_info),
            "inst": max(
                (len(table.get("inst_columns") or []) for table in tables_info),
                default=0,
            ),
            "std": max(
                (len(table.get("std_columns") or []) for table in tables_info),
                default=0,
            ),
            "headers": [table["header"] for table in tables_info],
        }
        data["_txt"] = {
            "source": os.path.abspath(source) if os.path.exists(str(source)) else str(source),
            "line": tool["line"],
            "label": tool.get("label", ""),
            "keys": keys_info,
            "key_uses": key_uses,
            "tables": tables_info,
            "columns": columns,
        }

        profile = data.get("profile") or "general"
        parsed.append({
            "label": tool.get("label", ""),
            "line": tool["line"],
            "profile": profile,
            "id": str((data.get("uut") or {}).get("asset_id") or ""),
            "output_stem": _safe_stem(tool, index, data),
            "data": data,
        })
    return parsed


def _parse_profile_value(typ, text, key_label, line, source=None):
    if typ == "text":
        return text
    if typ == "number":
        return _number(text, f"profile key {key_label!r}", line, source)
    if typ == "number_list":
        return _number_list(text, f"profile key {key_label!r}", line, source)
    if typ == "json_dict":
        value = _json_value(text, f"profile key {key_label!r}", line, source)
        if not isinstance(value, dict):
            raise TxtInputError(
                line, f"profile key {key_label!r} must be a JSON object", source
            )
        return value
    raise TxtInputError(
        line,
        f"profile key {key_label!r} has unsupported TXT type {typ!r}",
        source,
    )


# ---------------------------------------------------------------- convert terms

def convert_terms(text, source, local_maps, profile_hint=None):
    """Translate user terms to canonical terms and report unknown ones.

    Returns ``(converted_text, unknown_terms)``. The scan is structural (does
    not evaluate data) so incomplete inputs still convert.
    """
    registry = terms.load_registry()
    unknown = []
    out_lines = []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    file_profile = profile_hint or "general"
    group_profile = None
    tool_profile = None
    section_profile = None
    active_profile = file_profile
    table_header_done = True
    json_active = False
    json_key = None
    json_prefix = None
    json_parts = []
    json_start_line = 1

    def add_unknown(line_no, term, context):
        unknown.append({
            "line": line_no, "term": term, "context": context, "source": source,
        })

    def resolve_profile_value(value):
        return str(value or "").strip() or "general"

    def finish_json():
        nonlocal json_active, json_key, json_prefix, json_parts
        combined = "\n".join(json_parts)
        if json_key == "components":
            try:
                parsed = json.loads(combined)
                if isinstance(parsed, list):
                    translated = []
                    aliases = local_maps.get("component") or {}
                    allowed = registry["component_fields"]
                    for item in parsed:
                        if isinstance(item, dict):
                            mapped = {}
                            for field, val in item.items():
                                norm = terms.normalize_term(field)
                                canon = aliases.get(norm)
                                if canon not in allowed:
                                    canon = norm if norm in allowed else None
                                if canon is None:
                                    add_unknown(json_start_line, field, "component field")
                                    mapped[field] = val
                                else:
                                    mapped[canon] = val
                            translated.append(mapped)
                        else:
                            translated.append(item)
                    combined = json.dumps(translated, ensure_ascii=False, indent=2)
            except ValueError:
                pass
        out_lines.append(json_prefix)
        out_lines.append(combined)
        json_active = False
        json_key = None
        json_prefix = None
        json_parts = []

    for line_no, raw in enumerate(lines, start=1):
        stripped = _strip_inline_comment(raw).strip()

        if json_active:
            if not stripped and not json_parts:
                out_lines.append(raw)
                continue
            json_parts.append(raw.strip())
            if _json_balance("\n".join(json_parts)) <= 0:
                finish_json()
            continue

        if not stripped:
            out_lines.append(raw)
            continue
        if stripped.startswith("#"):
            out_lines.append(raw)
            continue

        tag = TAG_RE.match(stripped)
        if tag:
            keyword = tag.group(1).lower()
            label = (tag.group(2) or "").strip()
            if keyword in ("g", "group"):
                group_profile = file_profile
                tool_profile = None
                section_profile = None
                active_profile = group_profile
                out_lines.append(f"[G {label}]" if label else "[G]")
            elif keyword in ("t", "tool"):
                tool_profile = group_profile or file_profile
                section_profile = None
                active_profile = tool_profile
                out_lines.append(f"[T {label}]" if label else "[T]")
            else:
                section_profile = tool_profile or active_profile
                active_profile = section_profile
                out_lines.append(f"[S {label}]" if label else "[S]")
            table_header_done = False
            continue

        meta = META_RE.match(stripped)
        if meta:
            key_raw = meta.group(1).strip()
            value = meta.group(2).strip()
            canonical, origin = terms.resolve_key(
                key_raw, active_profile, local_maps, registry
            )
            if canonical is None:
                add_unknown(line_no, key_raw, "key")
                out_lines.append(raw)
                continue
            if origin == "core" and canonical == "profile":
                active_profile = resolve_profile_value(value)
                if active_profile != "general":
                    base_pt = terms.load_profile_terms(active_profile)
                    if not base_pt:
                        add_unknown(line_no, value, "profile")
                if section_profile is not None:
                    section_profile = active_profile
                elif tool_profile is not None:
                    tool_profile = active_profile
                elif group_profile is not None:
                    group_profile = active_profile
                else:
                    file_profile = active_profile
            if origin == "core" and canonical in ("result_mode", "correction_method"):
                norm = terms.normalize_term(value)
                value = local_maps["values"].get(norm, norm)
            starts_json = value[:1] in ("{", "[")
            next_is_json = False
            if not value or starts_json:
                look = line_no
                while look < len(lines):
                    nxt = _strip_inline_comment(lines[look]).strip()
                    if nxt:
                        break
                    look += 1
                if look < len(lines):
                    next_is_json = _strip_inline_comment(lines[look]).strip()[:1] in ("{", "[")
            if starts_json or (not value and next_is_json):
                json_active = True
                json_key = canonical if origin == "core" else None
                json_prefix = f"{canonical}:"
                json_parts = [value] if value else []
                json_start_line = line_no
                if value and _json_balance(value) <= 0:
                    finish_json()
                continue
            out_lines.append(f"{canonical}: {value}".rstrip())
            continue

        # table header or data row
        if table_header_done:
            # Data row: profile tables may have a localizable label in column 0.
            profile_terms = terms.load_profile_terms(active_profile)
            table_spec = profile_terms.get("table") or {}
            tokens = stripped.split()
            if table_spec and tokens:
                label = terms.resolve_profile_table_word(
                    tokens[0], active_profile, local_maps, profile_terms,
                    allow_suffix=False,
                )
                row_labels = [
                    terms.normalize_term(item)
                    for item in (table_spec.get("row_labels") or [])
                ]
                if label is None or (row_labels and label not in row_labels):
                    add_unknown(line_no, tokens[0], "table row label")
                    out_lines.append(raw)
                else:
                    tokens[0] = label
                    out_lines.append(" ".join(tokens))
            else:
                out_lines.append(raw)
            continue

        # header line
        profile_terms = terms.load_profile_terms(active_profile)
        table_spec = profile_terms.get("table") or {}
        tokens = stripped.split()
        if table_spec and tokens:
            first = terms.resolve_profile_table_word(
                tokens[0], active_profile, local_maps, profile_terms,
                allow_suffix=False,
            )
            if first is not None and first == terms.normalize_term(table_spec.get("label_column") or ""):
                converted = [first]
                for token in tokens[1:]:
                    resolved = terms.resolve_profile_table_word(
                        token, active_profile, local_maps, profile_terms,
                        allow_suffix=True,
                    )
                    if resolved is None:
                        add_unknown(line_no, token, "table header")
                        converted.append(token)
                    else:
                        converted.append(resolved)
                out_lines.append(" ".join(converted))
                table_header_done = True
                continue
        converted = []
        ok = True
        for token in tokens:
            resolved = terms.resolve_core_table_header(token, local_maps, registry)
            if resolved is None:
                add_unknown(line_no, token, "table header")
                converted.append(token)
                ok = False
            else:
                converted.append(resolved)
        out_lines.append(" ".join(converted))
        table_header_done = True

    return "\n".join(out_lines) + ("\n" if text.endswith("\n") else ""), unknown


def parse_file(path, local_naming_path=None):
    try:
        with open(path, encoding="utf-8-sig") as handle:
            text = handle.read()
    except OSError as exc:
        raise TxtInputError(1, f"cannot read {path}: {exc}", path)
    if local_naming_path is None:
        candidate = os.path.join(os.path.dirname(os.path.abspath(path)), "local_naming.txt")
        if os.path.isfile(candidate):
            local_naming_path = candidate
    local_maps = terms.load_local_naming(local_naming_path)
    return parse_text(text, source=path, name=path, local_maps=local_maps)


def main():
    parser = argparse.ArgumentParser(
        description="Parse calibration TXT into canonical internal JSON."
    )
    parser.add_argument("input", help="TXT input file")
    parser.add_argument(
        "--out-dir", default=None,
        help="Write one internal JSON per [T] tool into this directory",
    )
    parser.add_argument(
        "--check", action="store_true",
        help="Parse/validate only; do not write JSON files",
    )
    parser.add_argument(
        "--local-naming", default=None,
        help="Optional user local_naming.txt (overrides/extends the bundled file)",
    )
    parser.add_argument(
        "--convert", action="store_true",
        help="Translate user terms to canonical terms; report unknown terms",
    )
    parser.add_argument(
        "--out", default=None,
        help="Output file for --convert",
    )
    args = parser.parse_args()

    try:
        if args.convert:
            with open(args.input, encoding="utf-8-sig") as handle:
                text = handle.read()
            naming_path = args.local_naming
            if naming_path is None:
                candidate = os.path.join(
                    os.path.dirname(os.path.abspath(args.input)), "local_naming.txt"
                )
                if os.path.isfile(candidate):
                    naming_path = candidate
            local_maps = terms.load_local_naming(naming_path)
            converted, unknown = convert_terms(text, args.input, local_maps)
            if args.out:
                with open(args.out, "w", encoding="utf-8") as handle:
                    handle.write(converted)
            print(json.dumps({
                "ok": not unknown,
                "source": os.path.abspath(args.input),
                "output": os.path.abspath(args.out) if args.out else None,
                "unknown_terms": unknown,
            }, ensure_ascii=False, indent=2))
            if unknown:
                raise SystemExit(2)
            return
        tools = parse_file(args.input, local_naming_path=args.local_naming)
    except TxtInputError as exc:
        sys.stderr.write(f"ERROR {args.input}:{exc.line}: {exc.message}\n")
        raise SystemExit(2)
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"ERROR {args.input}: {exc}\n")
        raise SystemExit(2)

    manifest = {"source": os.path.abspath(args.input), "tools": []}
    used_files = set()
    for index, tool in enumerate(tools, start=1):
        data = tool["data"]
        txt_meta = data.get("_txt") or {}
        entry = {
            "index": index,
            "label": tool["label"],
            "line": tool["line"],
            "id": tool["id"],
            "profile": tool["profile"],
            "output_stem": tool["output_stem"],
            "source": txt_meta.get("source"),
            "columns": txt_meta.get("columns", {}),
        }
        if args.out_dir and not args.check:
            os.makedirs(args.out_dir, exist_ok=True)
            base = tool["id"] or f"tool{index}"
            base = re.sub(r"[^A-Za-z0-9_.-]+", "_", base) or f"tool{index}"
            filename = f"{base}.json"
            serial = 2
            while filename in used_files:
                filename = f"{base}_{serial}.json"
                serial += 1
            used_files.add(filename)
            out_path = os.path.abspath(os.path.join(args.out_dir, filename))
            with open(out_path, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            entry["input_json"] = out_path
        manifest["tools"].append(entry)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
