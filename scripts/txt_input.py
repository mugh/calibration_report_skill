#!/usr/bin/env python3
"""Parse a compact G/T/S calibration TXT file into internal input JSON.

Format (strict scope order):

  1. Global file keys          ``key: value`` or ``key: value`` blocks
  2. ``[G label]``             optional batch/group; resets group scope
  3. ``[T label]``             one tool = one report PDF
  4. ``[S label]``             optional function/range inside one tool
  5. Data table                header ``sp inst std1 std2 std3`` then rows

Scopes inherit file -> [G] -> [T] -> [S]; the nearest value wins. A new [G]
starts fresh from file scope. Tags are case-insensitive, labels are free, and
closing tags are not used. Metadata keys must be registered aliases (unknown
keys fail with the source line number). Tables are whitespace-separated with a
decimal point; every row must have the header's field count.

The parser only translates TXT to the existing internal JSON shape.
``compute.py``, ``preflight.py``, ``render.py`` and ``calc.py`` stay the single
calculation/render path.

Usage:
    python txt_input.py input.txt --out-dir work/inputs
    python txt_input.py input.txt --check
    python txt_input.py legacy.txt --upgrade > upgraded.txt
"""

import argparse
import datetime
import json
import math
import os
import re
import sys

MAX_RAW_SLOTS = 10
PROFILES_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "profiles"
)
_PROFILE_TXT_CACHE = {}
NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
TAG_RE = re.compile(
    r"^\[\s*(group|g|tool|t|section|s)(?:\s+(.*?))?\s*\]$", re.I
)
META_RE = re.compile(
    r"^([A-Za-z][A-Za-z0-9_ /.\-]*?)\s*:\s*(.*)$"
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


# Left side is the normalized TXT key (lowercase, separators collapsed to _).
# Right side is the canonical key handled by this parser.
KEY_ALIASES = {
    # instrument / UUT metadata
    "id": "id", "nomet": "id", "asset": "id", "asset_id": "id",
    "nama": "nama", "name": "nama", "instrument": "nama",
    "merek": "merek", "merk": "merek", "manufacture": "merek",
    "manufacturer": "merek",
    "tipe": "tipe", "type": "tipe", "model": "tipe",
    "sn": "sn", "s_n": "sn", "serial": "sn", "serial_number": "sn",
    "range": "range", "kapasitas": "range", "capacity": "range",
    "res": "res", "resolusi": "res", "resolution": "res",
    "unit": "unit", "satuan": "unit",
    "lokasi": "lokasi", "location": "lokasi",
    "pelanggan": "pelanggan", "user": "pelanggan", "customer": "pelanggan",
    "alamat": "alamat", "address": "alamat",
    "no_cer": "no_cer", "uut_no_cer": "no_cer", "instrument_no_cert": "no_cer",
    "uut_setpoint": "uut_setpoint", "setpoint": "uut_setpoint",
    "uut": "uut_json",
    # dates / people
    "tgl": "tgl", "tgl_kal": "tgl", "tanggal_kal": "tgl",
    "tanggal_kalibrasi": "tgl", "tgl_kalibrasi": "tgl",
    "cal_date": "tgl", "calibration_date": "tgl",
    "trm": "trm", "tgl_terima": "trm", "tanggal_terima": "trm",
    "received": "trm", "received_date": "trm",
    "tek": "tek", "teknisi": "tek", "technician": "tek",
    "calibrated_by": "tek",
    "app": "app", "approver": "app", "approved_by": "app",
    # references / report text
    "ref": "ref", "referensi": "ref", "reference": "ref",
    "add": "add", "addref": "add", "additional_ref": "add",
    "additional_reference": "add", "referensi_tambahan": "add",
    "prosedur": "prosedur", "procedure": "prosedur",
    "doc_no": "doc_no", "document_no": "doc_no",
    "cert_no": "cert_no", "no_sertifikat": "cert_no",
    "certificate_no": "cert_no",
    "baro": "baro", "barometer": "baro",
    "grav": "grav", "gravitation": "grav", "gravitasi": "grav",
    "footnote": "footnote", "catatan": "footnote",
    "logo_file": "logo_file", "logo": "logo_file",
    "logo_width": "logo_width",
    # computation settings
    "profile": "profile",
    "template": "template",
    "presentation": "presentation", "variant": "presentation",
    "result_mode": "result_mode", "mode": "result_mode",
    "correction_method": "correction_method",
    "corr_method": "correction_method", "metode_koreksi": "correction_method",
    "qty": "quantity", "quantity": "quantity", "besaran": "quantity",
    "input_type": "input_type", "input": "input_type",
    "tipe_input": "input_type",
    # environment readings and budget metadata
    "env_t": "env_t", "env_temp": "env_t", "suhu": "env_t",
    "temperature": "env_t", "room_temp": "env_t", "suhu_ruang": "env_t",
    "env_rh": "env_rh", "rh": "env_rh", "humidity": "env_rh",
    "kelembaban": "env_rh", "kelembapan": "env_rh",
    "env_t_unit": "env_t_unit", "suhu_unit": "env_t_unit",
    "env_rh_unit": "env_rh_unit", "rh_unit": "env_rh_unit",
    "env_t_res": "env_t_res", "env_t_resolusi": "env_t_res",
    "suhu_res": "env_t_res", "suhu_resolusi": "env_t_res",
    "env_rh_res": "env_rh_res", "env_rh_resolusi": "env_rh_res",
    "rh_res": "env_rh_res", "rh_resolusi": "env_rh_res",
    "env_t_cert_u": "env_t_cert_u", "suhu_cert_u": "env_t_cert_u",
    "env_t_cert_k": "env_t_cert_k", "suhu_cert_k": "env_t_cert_k",
    "env_rh_cert_u": "env_rh_cert_u", "rh_cert_u": "env_rh_cert_u",
    "env_rh_cert_k": "env_rh_cert_k", "rh_cert_k": "env_rh_cert_k",
    # standards / structure / structured JSON fields
    "std": "std", "standar": "std", "standard": "std",
    "standard_used": "std", "standards_used": "std",
    "standards": "std",
    "env_alat": "env_alat", "env_device": "env_alat",
    "env_std": "env_alat", "environment_standard": "env_alat",
    "environment_standards": "env_alat",
    "components": "components", "komponen": "components",
    "uncertainty_components": "components",
    "cmc": "cmc",
    "conformity": "conformity",
    "tol": "tol", "toleransi": "tol", "tolerance": "tol",
    "conversion": "conversion", "konversi": "conversion",
    "lab": "lab", "options": "options",
    "label": "label",
    "points": "points",
    "display_setpoints": "display_setpoints",
}

UUT_FIELDS = {
    "id": ("nomet", "text"),
    "nama": ("nama", "text"),
    "merek": ("merek", "text"),
    "tipe": ("tipe", "text"),
    "sn": ("sn", "text"),
    "range": ("range", "text"),
    "res": ("resolusi", "number"),
    "no_cer": ("no_cer", "text"),
    "lokasi": ("lokasi", "text"),
    "pelanggan": ("pelanggan", "text"),
    "alamat": ("alamat", "text"),
    "tgl": ("tanggal_kalibrasi", "date"),
    "trm": ("tanggal_terima", "date"),
    "tek": ("teknisi", "text"),
    "app": ("approver", "text"),
    "ref": ("referensi", "text"),
    "uut_setpoint": ("setpoint", "text"),
}

TOP_TEXT_FIELDS = {
    "add": ("additional_reference", "text"),
    "cert_no": ("cert_no", "text"),
    "profile": ("profile", "text"),
    "template": ("template", "text"),
    "presentation": ("presentation", "text"),
    "baro": ("barometer", "text"),
    "grav": ("gravitation", "text"),
    "footnote": ("footnote", "text"),
    "logo_file": ("logo_file", "text"),
    "logo_width": ("logo_width", "text"),
}

# Section-level canonical keys allowed inside [S]. Report-level metadata
# (uut, dates, references, environment, profile/template, ...) belongs at
# file, [G], or [T] scope only. The rest are report-level metadata.
SECTION_CANONICALS = {
    "id", "unit", "quantity", "input_type", "res", "range", "result_mode",
    "correction_method", "conversion", "components", "cmc", "conformity",
    "tol", "label", "footnote", "std", "env_alat", "points",
    "presentation",
}
SECTION_FIELD_TARGETS = {
    "id": "id",
    "unit": "unit",
    "quantity": "quantity",
    "input_type": "input_type",
    "res": "resolusi",
    "range": "range",
    "result_mode": "result_mode",
    "correction_method": "correction_method",
    "conversion": "conversion",
    "components": "components",
    "cmc": "cmc",
    "footnote": "footnote",
    "points": "points",
    "presentation": "presentation",
}
STRUCTURED_KEYS = {
    "components": "list", "cmc": "list",
    "points": "list", "conversion": "dict", "lab": "dict",
    "options": "dict", "conformity": "dict", "uut_json": "dict",
    "display_setpoints": "dict",
}


class Scope:
    def __init__(self, kind, label="", line=0):
        self.kind = kind
        self.label = label
        self.line = line
        self.keys = {}
        self.profile_keys = {}
        self.table = None


def _normalize_key(raw):
    return re.sub(r"[^a-z0-9]+", "_", raw.strip().lower()).strip("_")


def _load_profile_txt_spec(profile_name):
    """Return profile-declared TXT keys/table spec, or an empty spec."""
    name = str(profile_name or "general")
    if name in _PROFILE_TXT_CACHE:
        return _PROFILE_TXT_CACHE[name]
    spec = {"keys": {}, "table": None}
    if name != "general" and re.fullmatch(r"[A-Za-z0-9_.-]+", name):
        manifest_path = os.path.join(PROFILES_DIR, name, "profile.json")
        try:
            with open(manifest_path, encoding="utf-8-sig") as handle:
                manifest = json.load(handle)
        except (OSError, ValueError):
            manifest = None
        if isinstance(manifest, dict):
            raw = manifest.get("txt_input")
            if isinstance(raw, dict):
                raw_keys = raw.get("keys")
                if isinstance(raw_keys, dict):
                    for canonical, decl in raw_keys.items():
                        if isinstance(decl, str):
                            decl = {"type": decl}
                        if not isinstance(decl, dict):
                            continue
                        typ = str(decl.get("type") or "text")
                        aliases = [canonical]
                        if isinstance(decl.get("aliases"), list):
                            aliases.extend(str(a) for a in decl["aliases"])
                        for alias in aliases:
                            spec["keys"][_normalize_key(alias)] = (
                                _normalize_key(canonical),
                                typ,
                            )
                table = raw.get("table")
                if isinstance(table, dict) and table.get("label_column"):
                    spec["table"] = {
                        "label_column": _normalize_key(table["label_column"])
                    }
    _PROFILE_TXT_CACHE[name] = spec
    return spec


def _effective_profile(file_scope, current_group, current_tool, current_scope):
    scopes = [
        file_scope,
        current_group,
        current_tool["scope"] if current_tool else None,
        current_scope,
    ]
    name = "general"
    for scope in scopes:
        if scope is not None and "profile" in scope.keys:
            value = scope.keys["profile"].get("value")
            if value:
                name = value
    return name


def _parse_profile_value(typ, text, key_label, line, source=None):
    if typ == "text":
        return text
    if typ == "number":
        return _number(text, f"profile key {key_label!r}", line, source)
    if typ == "number_list":
        return _number_list(text, f"profile key {key_label!r}", line, source)
    raise TxtInputError(
        line,
        f"profile key {key_label!r} has unsupported TXT type {typ!r}",
        source,
    )


def _parse_profile_table_header(line_text, line, label_column, source=None):
    tokens = line_text.split()
    if any("," in token for token in tokens):
        raise TxtInputError(
            line, "profile tables are whitespace-separated, not comma", source
        )
    columns = [token.lower() for token in tokens[1:]]
    if not columns:
        raise TxtInputError(line, "profile table needs at least one data column", source)
    for token in columns:
        if not re.fullmatch(r"[a-z][a-z0-9_]*", token):
            raise TxtInputError(
                line, f"invalid profile table column {token!r}", source
            )
    if len(set(columns)) != len(columns):
        raise TxtInputError(line, "duplicate profile table column", source)
    return {
        "kind": "profile",
        "label_column": label_column,
        "header": [label_column] + columns,
        "columns": columns,
        "line": line,
        "rows": [],
    }


def _parse_profile_table_row(line_text, table, line, source=None):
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
    row = {table["label_column"]: tokens[0].lower()}
    for column, token in zip(table["columns"], tokens[1:]):
        row[column] = token
    table["rows"].append((line, row))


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
        f"invalid {what} {raw!r}; use YYYY-MM-DD or e.g. '16 Des 2026'",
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
        {"nomet": nomet, "role": role}
        for nomet in _id_list(raw, f"{role} standards", line, source)
    ]


def _is_profile_tolerance(value):
    return (
        isinstance(value, dict)
        and "value" in value
        and set(value).issubset({"value", "unit"})
    )


def _parse_tol(text, line, source=None):
    raw = str(text).strip()
    if raw.startswith("{"):
        value = _json_value(raw, "tol", line, source)
        if not isinstance(value, dict):
            raise TxtInputError(line, "tol JSON must be an object", source)
        if _is_profile_tolerance(value):
            if (
                not isinstance(value.get("value"), (int, float))
                or isinstance(value.get("value"), bool)
            ):
                raise TxtInputError(
                    line, "tol profile value must be a number", source
                )
            if "unit" in value and not isinstance(value["unit"], str):
                raise TxtInputError(
                    line, "tol profile unit must be text", source
                )
            return value
        result = {"enabled": True, "mode": "simple"}
        result.update(value)
        return result
    cleaned = re.sub(
        r"\s*\(\s*(?:simple\s+acceptance|guard\s*band)\s*\)\s*$", "", raw,
        flags=re.I,
    ).strip()
    if re.search(r"%\s*(?:of\s+)?(?:reading|rdg)\b", cleaned, flags=re.I):
        raise TxtInputError(
            line,
            "tol '...% of reading' is not supported by the engine; use a "
            "fixed tolerance ('1.0') or percent of setpoint "
            "('5% of setpoint'), or JSON conformity",
            source,
        )
    match = re.fullmatch(
        r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*%\s*(?:of\s+)?"
        r"(?:setpoint|sp)\b",
        cleaned,
        flags=re.I,
    )
    if match:
        return {
            "enabled": True,
            "mode": "simple",
            "tolerance_percent": float(match.group(1)),
            "tolerance_basis": "setpoint",
        }
    if "%" in cleaned:
        raise TxtInputError(
            line,
            "tol with '%' is only supported for percent of setpoint "
            "('5% of setpoint'); use a fixed tolerance ('1.0') or JSON "
            "conformity for other tolerance rules",
            source,
        )
    match = re.fullmatch(
        r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?:[\s\u00b0]*[A-Za-z]+)?",
        cleaned,
    )
    if match:
        return {
            "enabled": True,
            "mode": "simple",
            "tolerance": float(match.group(1)),
        }
    raise TxtInputError(
        line,
        "tol text is not supported; use a fixed number ('1.0'), percent of "
        "setpoint ('5% of setpoint'), or JSON conformity: "
        f"{raw!r}",
        source,
    )


def _parse_value(canonical, raw, line, source=None):
    text = str(raw).strip()
    if not text:
        raise TxtInputError(line, f"key {canonical!r} has an empty value", source)
    if canonical in UUT_FIELDS:
        _, kind = UUT_FIELDS[canonical]
        if kind == "number":
            return _number(text, canonical, line, source)
        if kind == "date":
            return _date(text, canonical, line, source)
        return text
    if canonical in TOP_TEXT_FIELDS:
        return text
    if canonical in ("prosedur", "doc_no"):
        return text
    if canonical in ("env_t", "env_rh"):
        return _number_list(text, canonical, line, source)
    if canonical in ("env_t_unit", "env_rh_unit"):
        return text
    if canonical in (
        "env_t_res", "env_t_cert_u", "env_t_cert_k",
        "env_rh_res", "env_rh_cert_u", "env_rh_cert_k",
    ):
        return _number(text, canonical, line, source)
    if canonical == "std":
        return _standard_objects(text, "standard", line, source)
    if canonical == "env_alat":
        return _standard_objects(text, "environment", line, source)
    if canonical in STRUCTURED_KEYS:
        value = _json_value(text, canonical, line, source)
        expected = STRUCTURED_KEYS[canonical]
        if expected == "list" and not isinstance(value, list):
            raise TxtInputError(line, f"{canonical} must be a JSON array", source)
        if expected == "dict" and not isinstance(value, dict):
            raise TxtInputError(line, f"{canonical} must be a JSON object", source)
        if canonical in ("components", "cmc", "points"):
            for item in value:
                if canonical == "points" and not isinstance(item, dict):
                    raise TxtInputError(
                        line, "points entries must be JSON objects", source
                    )
                if canonical in ("components", "cmc") and not isinstance(item, dict):
                    raise TxtInputError(
                        line, f"{canonical} entries must be JSON objects", source
                    )
        return value
    if canonical == "tol":
        return _parse_tol(text, line, source)
    if canonical == "result_mode":
        if text not in ("deviation", "correction"):
            raise TxtInputError(
                line, "result_mode must be 'deviation' or 'correction'", source
            )
        return text
    if canonical == "correction_method":
        if text not in ("linear", "nearest"):
            raise TxtInputError(
                line, "correction_method must be 'linear' or 'nearest'", source
            )
        return text
    if canonical in (
        "id", "unit", "quantity", "input_type", "profile", "template",
        "presentation", "label",
    ):
        return text
    raise TxtInputError(line, f"key {canonical!r} is not registered", source)


def _parse_header(line_text, line, source=None):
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
        name = token.lower()
        if name == "sp":
            if sp_col is not None:
                raise TxtInputError(line, "duplicate sp column", source)
            sp_col = index
            names.append("sp")
            continue
        match = re.fullmatch(r"(inst|std)(\d*)", name)
        if not match:
            raise TxtInputError(
                line,
                f"unknown table column {token!r}; allowed: sp, inst/instN, "
                "std/stdN",
                source,
            )
        side, number_text = match.groups()
        target = inst_cols if side == "inst" else std_cols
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
        names.append(name)
    if sp_col is None:
        raise TxtInputError(line, "table header needs an 'sp' column", source)
    for side, target, label in (
        ("inst", inst_cols, "inst"), ("std", std_cols, "std")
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
                f"value {token!r} contains a comma; new format tables are "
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


def _apply_common(entries, data):
    # Structured uut first, then scalar uut fields override it.
    if "uut_json" in entries:
        data.setdefault("uut", {}).update(entries["uut_json"]["value"])
    uut = data.setdefault("uut", {})
    for canonical, item in entries.items():
        if canonical in UUT_FIELDS:
            field, _kind = UUT_FIELDS[canonical]
            uut[field] = item["value"]
    for canonical, (field, _kind) in TOP_TEXT_FIELDS.items():
        if canonical in entries:
            data[field] = entries[canonical]["value"]
    for key in (
        "unit", "quantity", "input_type", "result_mode", "correction_method",
        "conversion", "components", "cmc", "options", "points",
        "display_setpoints",
    ):
        if key in entries:
            data[key] = entries[key]["value"]
    if "tol" in entries:
        tol_value = entries["tol"]["value"]
        if _is_profile_tolerance(tol_value):
            data["tolerance"] = tol_value
        else:
            data["conformity"] = tol_value
    elif "conformity" in entries:
        data["conformity"] = entries["conformity"]["value"]
    lab = dict(data.get("lab") or {})
    if "lab" in entries:
        lab = dict(entries["lab"]["value"])
    if "prosedur" in entries:
        lab["procedure"] = entries["prosedur"]["value"]
    if "doc_no" in entries:
        lab["doc_no"] = entries["doc_no"]["value"]
    if lab:
        data["lab"] = lab
    env = dict(data.get("environment") or {})
    for side, reading_key, unit_key, res_key, cu_key, ck_key, default_unit in (
        ("temperature", "env_t", "env_t_unit", "env_t_res",
         "env_t_cert_u", "env_t_cert_k", "deg C"),
        ("humidity", "env_rh", "env_rh_unit", "env_rh_res",
         "env_rh_cert_u", "env_rh_cert_k", "%RH"),
    ):
        side_keys = [reading_key, unit_key, res_key, cu_key, ck_key]
        if not any(key in entries for key in side_keys):
            continue
        block = dict(env.get(side) or {})
        if reading_key in entries:
            block["readings"] = entries[reading_key]["value"]
        if unit_key in entries:
            block["unit"] = entries[unit_key]["value"]
        if res_key in entries:
            block["resolusi"] = entries[res_key]["value"]
        if cu_key in entries:
            block["cert_U"] = entries[cu_key]["value"]
        if ck_key in entries:
            block["cert_k"] = entries[ck_key]["value"]
        block.setdefault("unit", default_unit)
        env[side] = block
    if env:
        data["environment"] = env
    standards = _standards_from_entries(entries)
    if standards:
        data["standards"] = standards
    return data


def _standards_from_entries(entries):
    merged = []
    seen = set()
    for key in ("std", "env_alat"):
        if key not in entries:
            continue
        items = entries[key]["value"]
        for item in items:
            if not isinstance(item, dict):
                continue
            ident = (str(item.get("nomet")), item.get("role", "standard"))
            if ident in seen:
                continue
            seen.add(ident)
            merged.append(item)
    return merged


def _apply_section(entries, section, outer_entries):
    for canonical, item in entries.items():
        if canonical in ("std", "env_alat"):
            continue
        if canonical == "label":
            section["label"] = item["value"]
            continue
        if canonical in ("tol", "conformity"):
            if canonical == "tol" and _is_profile_tolerance(item["value"]):
                section["tolerance"] = item["value"]
            else:
                section["conformity"] = item["value"]
            continue
        if canonical in SECTION_FIELD_TARGETS:
            section[SECTION_FIELD_TARGETS[canonical]] = item["value"]
            continue
        raise TxtInputError(
            item.get("line"),
            f"key {item.get('key', canonical)!r} is not allowed inside [S]",
            item.get("source"),
        )
    if any(key in entries for key in ("std", "env_alat")):
        # Nearest scope wins per key: a [S] std overrides the outer std while
        # an untouched env_alat still comes from the outer scope.
        standard_entries = {}
        for key in ("std", "env_alat"):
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
    ident = str(uut.get("nomet") or tool.get("label") or f"tool{index}")
    ident = re.sub(r"[^A-Za-z0-9_.-]+", "_", ident).strip("_") or f"tool{index}"
    date_text = str(uut.get("tanggal_kalibrasi") or "")
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", date_text)
    date_part = "".join(match.groups()) if match else "no_date"
    return f"Laporan_{ident}_{date_part}"


def _key_info(item, scope_kind):
    return {
        "key": item.get("raw_key") or item.get("key", ""),
        "canonical": item.get("key", ""),
        "line": item.get("line"),
        "scope": scope_kind,
        "scope_label": item.get("scope_label", ""),
    }


def _json_balance(text):
    """Return bracket balance outside JSON strings; 0 means balanced."""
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


def parse_text(text, source="<input>", name="input.txt", line_map=None):
    """Parse new-format TXT text into a list of tool dicts."""
    scopes = []
    file_scope = Scope("file", line=1)
    current_group = None
    current_tool = None
    current_scope = None
    tools = []

    def mapped(line_no):
        if line_map and 1 <= line_no <= len(line_map):
            return line_map[line_no - 1]
        return line_no

    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for line_no, line_text, meta_entry in _prepare_lines(lines, mapped):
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

        # A profile table row can contain clock text like '1:01:23.1';
        # META_RE may mistake the left part for a key. Once the table has
        # started, every non-tag line belongs to the table.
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
            alias = KEY_ALIASES.get(key_norm)
            if alias is None:
                profile_name = _effective_profile(
                    file_scope, current_group, current_tool, current_scope
                )
                profile_spec = _load_profile_txt_spec(profile_name)
                profile_key = profile_spec["keys"].get(key_norm)
                if profile_key is not None:
                    canonical, typ = profile_key
                    if current_scope.kind == "section":
                        raise TxtInputError(
                            line_no,
                            f"profile key {key_raw!r} is not allowed inside [S]; "
                            "move it to file, [G], or [T] scope",
                            source,
                        )
                    if current_scope.table is not None:
                        raise TxtInputError(
                            line_no,
                            "metadata key appears after the data table in the same "
                            "scope; move keys above the table or open a new "
                            "[S]/[T]/[G]",
                            source,
                        )
                    if canonical in current_scope.profile_keys:
                        raise TxtInputError(
                            line_no,
                            f"duplicate key {key_raw!r} in the same scope",
                            source,
                        )
                    value = _parse_profile_value(
                        typ, value_raw, key_raw, line_no, source
                    )
                    current_scope.profile_keys[canonical] = {
                        "value": value,
                        "line": line_no,
                        "key": key_norm,
                        "raw_key": key_raw,
                        "scope": current_scope.kind,
                        "scope_label": current_scope.label,
                        "source": source,
                    }
                    continue
                raise TxtInputError(
                    line_no,
                    f"unknown key {key_raw!r} (normalized {key_norm!r}); see "
                    "references/txt-format.md",
                    source,
                )
            if current_scope.table is not None:
                raise TxtInputError(
                    line_no,
                    "metadata key appears after the data table in the same "
                    "scope; move keys above the table or open a new [S]/[T]/[G]",
                    source,
                )
            if alias in current_scope.keys:
                raise TxtInputError(
                    line_no, f"duplicate key {key_raw!r} in the same scope",
                    source,
                )
            if current_scope.kind == "section" and alias not in SECTION_CANONICALS:
                raise TxtInputError(
                    line_no,
                    f"report-level key {key_raw!r} is not allowed inside [S]; "
                    "move it to file, [G], or [T] scope (only section keys "
                    "are overridable per [S])",
                    source,
                )
            scope_name = current_scope.kind
            value = _parse_value(alias, value_raw, line_no, source)
            current_scope.keys[alias] = {
                "value": value,
                "line": line_no,
                "key": key_norm,
                "raw_key": key_raw,
                "scope": scope_name,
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
            profile_name = _effective_profile(
                file_scope, current_group, current_tool, current_scope
            )
            profile_spec = _load_profile_txt_spec(profile_name)
            table_spec = profile_spec.get("table") or {}
            label_column = table_spec.get("label_column")
            tokens = line_text.split()
            if label_column and tokens and tokens[0].lower() == label_column:
                current_scope.table = _parse_profile_table_header(
                    line_text, line_no, label_column, source
                )
            else:
                current_scope.table = _parse_header(line_text, line_no, source)
        elif current_scope.table.get("kind") == "profile":
            _parse_profile_table_row(
                line_text, current_scope.table, line_no, source
            )
        else:
            _parse_row(line_text, current_scope.table, line_no, source)

    if not tools:
        raise TxtInputError(
            1,
            "no [T] tool block found; use strict G/T/S format or legacy format",
            source,
        )

    parsed = []
    for index, tool in enumerate(tools, start=1):
        tool_scope = tool["scope"]
        sections = tool["sections"]
        outer_scopes = [file_scope]
        if tool.get("group") is not None:
            outer_scopes.append(tool["group"])
        outer_scopes.append(tool_scope)
        outer_entries = _merge_scopes(outer_scopes)

        # Validate section tables / data sources.
        if sections:
            if tool_scope.table is not None:
                raise TxtInputError(
                    tool["line"], "tool mixes a direct table with [S] sections",
                    source,
                )
            for section in sections:
                has_points_key = "points" in section.keys
                if section.table is not None and has_points_key:
                    raise TxtInputError(
                        section.keys["points"]["line"],
                        "section has both 'points:' JSON and a data table; use "
                        "one data source",
                        source,
                    )
                if section.table is None and not has_points_key and "points" not in outer_entries:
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
            if tool_scope.table is not None and has_points_key:
                raise TxtInputError(
                    outer_entries["points"]["line"],
                    "tool has both 'points:' JSON and a data table; use one "
                    "data source",
                    source,
                )
            if tool_scope.table is None and not has_points_key:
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

        # Report-level keys are resolved only from file -> [G] -> [T].
        # Section keys inside [S] are per-section overrides.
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
                _apply_section(section_entries, section_payload, outer_entries)
                outer_plain = _plain(outer_entries)
                if "resolusi" not in section_payload and "res" in outer_plain:
                    section_payload["resolusi"] = outer_plain["res"]
                if "range" not in section_payload and "range" in outer_plain:
                    section_payload["range"] = outer_plain["range"]
                if section.table is not None:
                    if section.table.get("kind") == "profile":
                        section_payload["profile_txt"] = {
                            "tables": [{
                                "line": section.table["line"],
                                "label_column": section.table["label_column"],
                                "columns": section.table["columns"],
                                "rows": [
                                    row for _line, row in section.table["rows"]
                                ],
                            }]
                        }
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
                            "inst_columns": _ordered_columns(
                                section.table["inst_cols"]
                            ),
                            "std_columns": _ordered_columns(
                                section.table["std_cols"]
                            ),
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
                    data.setdefault("_profile_tables", []).append({
                        "line": tool_scope.table["line"],
                        "label_column": tool_scope.table["label_column"],
                        "columns": tool_scope.table["columns"],
                        "rows": [
                            row for _line, row in tool_scope.table["rows"]
                        ],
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
                        "inst_columns": _ordered_columns(
                            tool_scope.table["inst_cols"]
                        ),
                        "std_columns": _ordered_columns(
                            tool_scope.table["std_cols"]
                        ),
                        "rows": len(tool_scope.table["rows"]),
                    })

        profile_keys = {}
        for scope in outer_scopes:
            for key, item in scope.profile_keys.items():
                profile_keys[key] = item["value"]
        profile_tables = data.pop("_profile_tables", [])
        if profile_keys or profile_tables:
            data["profile_txt"] = {
                "keys": profile_keys,
                "tables": profile_tables,
            }

        # Provenance for preflight hints (ignored by compute/render).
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
            "id": str((data.get("uut") or {}).get("nomet") or ""),
            "output_stem": _safe_stem(tool, index, data),
            "data": data,
        })
    return parsed


# ---------------------------------------------------------------- legacy

LEGACY_HEADER_RE = re.compile(
    r"^([A-Za-z][A-Za-z0-9 /._-]*?)\s*:\s*(.*)$"
)
LEGACY_TOOL_RE = re.compile(r"^(?:nomet|id)\s*:?\s+(\S+)\s*$", re.I)
LEGACY_RES_RE = re.compile(
    r"^res(?:olusi)?\s*:?\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(.*)$", re.I
)
LEGACY_KEY_MAP = {
    "env": "__skip_empty__",
    "t": "env_t",
    "suhu": "env_t",
    "rh": "env_rh",
    "standard_used": "std",
    "standards_used": "std",
    "standard": "std",
    "standards": "std",
    "tolerance": "tol",
    "toleransi": "tol",
    "teknisi": "tek",
    "approver": "app",
    "tanggal_kal": "tgl",
    "tanggal_kalibrasi": "tgl",
    "tanggal_terima": "trm",
    "ref": "ref",
    "referensi": "ref",
    "additional_ref": "add",
    "additional_reference": "add",
    "referensi_tambahan": "add",
    "prosedur": "prosedur",
    "catatan": "footnote",
    "barometer": "baro",
    "gravitasi": "grav",
}
LEGACY_UNIT_MAP = {
    "deg c": "deg C", "deg f": "deg F", "c": "deg C", "f": "deg F",
    "celsius": "deg C", "celcius": "deg C", "fahrenheit": "deg F",
}


def _looks_legacy(text):
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if any(TAG_RE.match(_strip_inline_comment(line).strip()) for line in lines):
        return False
    has_tool = any(LEGACY_TOOL_RE.match(line.strip()) for line in lines)
    has_sep = any(line.strip() == "--" for line in lines)
    has_csv_header = any(
        re.match(r"^sp\s*,", line.strip(), flags=re.I) for line in lines
    )
    return has_tool and (has_sep or has_csv_header or True)


def upgrade_legacy(text):
    """Convert a legacy flat ``nomet``/CSV sample into strict G/T/S text.

    Returns ``(converted_text, line_map)``. ``line_map`` maps each generated
    line to its original source line so parser errors keep real line numbers.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out_lines = []
    line_map = []

    def emit(line, original_line):
        out_lines.append(line)
        line_map.append(original_line)

    index = 0
    total = len(lines)
    in_tools = False
    tool_open = False

    while index < total:
        raw_line = lines[index]
        original_line = index + 1
        line_text = raw_line.strip()
        if not line_text or line_text == "--":
            if line_text == "--":
                in_tools = True
                if tool_open:
                    tool_open = False
                # Ensure next tool starts cleanly.
                index += 1
                continue
            index += 1
            continue
        if line_text.startswith("#"):
            index += 1
            continue

        tool_match = LEGACY_TOOL_RE.match(line_text)
        if not in_tools and tool_match:
            # Legacy file without a '--' separator: tool blocks start here.
            in_tools = True

        if not in_tools:
            if True:
                header = LEGACY_HEADER_RE.match(line_text)
                if header:
                    key_norm = _normalize_key(header.group(1))
                    inline = header.group(2).strip()
                    value_parts = []
                    value_line = original_line
                    if inline:
                        value_parts.append(inline)
                    look = index + 1
                    while look < total:
                        candidate = lines[look].strip()
                        if (
                            not candidate
                            or candidate == "--"
                            or candidate.startswith("#")
                            or LEGACY_HEADER_RE.match(candidate)
                            or LEGACY_TOOL_RE.match(candidate)
                        ):
                            break
                        value_parts.append(candidate)
                        look += 1
                    value = " ".join(part for part in value_parts if part).strip()
                    canonical = LEGACY_KEY_MAP.get(key_norm)
                    if canonical is None:
                        # Try the general alias registry.
                        canonical = KEY_ALIASES.get(key_norm)
                    if canonical == "__skip_empty__":
                        if value:
                            canonical = "env_t"
                        else:
                            canonical = None
                    if canonical is None:
                        if value:
                            raise TxtInputError(
                                value_line,
                                f"unknown legacy key {header.group(1).strip()!r}",
                                "<legacy>",
                            )
                        index = look
                        continue
                    if not value:
                        raise TxtInputError(
                            value_line,
                            f"legacy key {header.group(1).strip()!r} has no value",
                            "<legacy>",
                        )
                    if canonical in ("env_t", "env_rh", "std"):
                        value = " ".join(
                            item for item in re.split(r"[\s,]+", value) if item
                        )
                    emit(f"{canonical}: {value}", value_line)
                    index = look
                    continue
                # Unknown non-key line before tools.
                raise TxtInputError(
                    original_line,
                    "legacy file has an unrecognized line before tools; use "
                    "strict G/T/S format",
                    "<legacy>",
                )

        # Tool section (after '--' or after first nomet line).
        tool_match = LEGACY_TOOL_RE.match(line_text)
        if tool_match:
            if tool_open:
                # Start a new [T] tool; previous scope closes implicitly.
                pass
            emit(f"[T {tool_match.group(1)}]", original_line)
            emit(f"id: {tool_match.group(1)}", original_line)
            tool_open = True
            index += 1
            continue
        if not tool_open:
            raise TxtInputError(
                original_line,
                "legacy tool block must start with 'nomet <id>'",
                "<legacy>",
            )
        res_match = LEGACY_RES_RE.match(line_text)
        if res_match:
            number = res_match.group(1)
            unit = res_match.group(2).strip()
            emit(f"res: {number}", original_line)
            if unit:
                normalized_unit = LEGACY_UNIT_MAP.get(unit.lower(), unit)
                emit(f"unit: {normalized_unit}", original_line)
            index += 1
            continue
        header = LEGACY_HEADER_RE.match(line_text)
        if header and not line_text.startswith("sp"):
            key_norm = _normalize_key(header.group(1))
            value = header.group(2).strip()
            canonical = LEGACY_KEY_MAP.get(key_norm) or KEY_ALIASES.get(key_norm)
            if canonical is None:
                raise TxtInputError(
                    original_line,
                    f"unknown legacy key {header.group(1).strip()!r}",
                    "<legacy>",
                )
            if canonical == "__skip_empty__":
                if not value:
                    index += 1
                    continue
                canonical = "env_t"
            if not value:
                look = index + 1
                parts = []
                while look < total:
                    candidate = lines[look].strip()
                    if (
                        not candidate or candidate == "--"
                        or candidate.startswith("#")
                        or LEGACY_HEADER_RE.match(candidate)
                        or LEGACY_TOOL_RE.match(candidate)
                    ):
                        break
                    parts.append(candidate)
                    look += 1
                value = " ".join(parts).strip()
                index = look
            else:
                index += 1
            if not value:
                raise TxtInputError(
                    original_line,
                    f"legacy key {header.group(1).strip()!r} has no value",
                    "<legacy>",
                )
            emit(f"{canonical}: {value}", original_line)
            continue
        # CSV/whitespace table header or row: comma becomes whitespace.
        converted = " ".join(
            token for token in line_text.replace(",", " ").split() if token
        )
        if not converted:
            index += 1
            continue
        # If tool has opened, keep lines. A new tool's metadata keys are above
        # its table; legacy tool metadata order is nomet, res, header, rows.
        emit(converted, original_line)
        index += 1

    return "\n".join(out_lines) + "\n", line_map


def parse_file(path):
    try:
        with open(path, encoding="utf-8-sig") as handle:
            text = handle.read()
    except OSError as exc:
        raise TxtInputError(1, f"cannot read {path}: {exc}", path)
    if _looks_legacy(text):
        try:
            converted, line_map = upgrade_legacy(text)
        except TxtInputError as exc:
            raise TxtInputError(exc.line, exc.message, path)
        return parse_text(converted, source=path, name=path, line_map=line_map)
    return parse_text(text, source=path, name=path)


def parse_string(text, source="<input>"):
    """Parse TXT text (auto-detecting legacy) for tests and tooling."""
    text = str(text).lstrip("\ufeff")
    if _looks_legacy(text):
        converted, line_map = upgrade_legacy(text)
        return parse_text(converted, source=source, line_map=line_map)
    return parse_text(text, source=source)


def main():
    parser = argparse.ArgumentParser(
        description="Parse compact G/T/S calibration TXT into internal JSON."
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
        "--upgrade", action="store_true",
        help="Print strict G/T/S TXT upgraded from a legacy sample",
    )
    args = parser.parse_args()

    try:
        if args.upgrade:
            with open(args.input, encoding="utf-8-sig") as handle:
                text = handle.read()
            converted, _ = upgrade_legacy(text)
            sys.stdout.write(converted)
            return
        tools = parse_file(args.input)
    except TxtInputError as exc:
        sys.stderr.write(f"ERROR {args.input}:{exc.line}: {exc.message}\n")
        raise SystemExit(2)
    except OSError as exc:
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
