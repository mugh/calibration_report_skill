#!/usr/bin/env python3
"""Canonical term registry and user term aliases.

``terms/core.json`` is the single source of core input keys, structured
component fields, and template placeholder names. The optional user file
``user/local_naming.txt`` (or a file beside the input TXT / ``--local-naming``)
maps user terms to those canonical terms. There is no bundled alias default.
"""

import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REGISTRY_PATH = os.path.join(ROOT, "terms", "core.json")
USER_LOCAL_NAMING = os.path.join(ROOT, "user", "local_naming.txt")
PROFILES_DIR = os.path.join(ROOT, "user", "profiles")

_REGISTRY_CACHE = None


def normalize_term(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").strip().lower()).strip("_")


def load_registry(path=None):
    global _REGISTRY_CACHE
    target = path or REGISTRY_PATH
    if path is None and _REGISTRY_CACHE is not None:
        return _REGISTRY_CACHE
    with open(target, encoding="utf-8-sig") as handle:
        registry = json.load(handle)
    for section in ("inputs", "component_fields", "tokens", "table"):
        if section not in registry:
            raise ValueError(f"{target}: missing section {section!r}")
    if path is None:
        _REGISTRY_CACHE = registry
    return registry


def core_tokens(registry=None):
    registry = registry or load_registry()
    tokens = registry["tokens"]
    return {
        "scalars": set(tokens["scalars"]),
        "row_fields": set(tokens["row_fields"]),
        "raw_slot_groups": dict(tokens["raw_slot_groups"]),
        "instrument_fields": set(tokens.get("instrument_fields") or {}),
        "section_fields": set(tokens["section_fields"]),
    }


def _parse_local_text(text, source, errors):
    """Return {namespace: {alias: canonical}} from a local_naming text."""
    maps = {
        "keys": {}, "table": {}, "values": {}, "component": {},
        "profiles": {}, "profile_tables": {},
    }
    seen = {}
    namespace = "keys"
    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            name = line[1:-1].strip()
            low = name.lower()
            if low in ("core", "keys"):
                namespace = "keys"
            elif low == "table":
                namespace = "table"
            elif low == "values":
                namespace = "values"
            elif low == "component":
                namespace = "component"
            elif low.endswith(".table"):
                pname = low[: -len(".table")].strip()
                namespace = f"profile_table:{pname}"
            else:
                namespace = f"profile:{low}"
            continue
        if "=" not in line:
            errors.append(f"{source}:{line_no}: expected 'canonical = alias, alias'")
            continue
        canonical, rhs = line.split("=", 1)
        canonical = normalize_term(canonical)
        if not canonical:
            errors.append(f"{source}:{line_no}: empty canonical term")
            continue
        aliases = [normalize_term(item) for item in rhs.split(",")]
        aliases = [item for item in aliases if item]
        if not aliases:
            errors.append(f"{source}:{line_no}: no aliases for {canonical!r}")
            continue
        for alias in aliases:
            key = (namespace, alias)
            previous = seen.get(key)
            if previous is not None and previous != canonical:
                errors.append(
                    f"{source}:{line_no}: alias {alias!r} in [{namespace}] "
                    f"maps to both {previous!r} and {canonical!r}"
                )
                continue
            seen[key] = canonical
        target = _namespace_target(maps, namespace)
        for alias in aliases:
            target[alias] = canonical
    return maps


def _namespace_target(maps, namespace):
    if ":" not in namespace:
        return maps[namespace]
    kind, name = namespace.split(":", 1)
    bucket = maps["profiles"] if kind == "profile" else maps["profile_tables"]
    return bucket.setdefault(name, {})


def parse_local_naming_text(text, source="<local_naming>"):
    errors = []
    parsed = _parse_local_text(text, source, errors)
    if errors:
        raise ValueError("; ".join(errors))
    return parsed


def _merge_naming(base, extra):
    merged = {
        "keys": dict(base["keys"]),
        "table": dict(base["table"]),
        "values": dict(base["values"]),
        "component": dict(base["component"]),
        "profiles": {k: dict(v) for k, v in base["profiles"].items()},
        "profile_tables": {
            k: dict(v) for k, v in base["profile_tables"].items()
        },
    }
    merged["keys"].update(extra["keys"])
    merged["table"].update(extra["table"])
    merged["values"].update(extra["values"])
    merged["component"].update(extra["component"])
    for name, mapping in extra["profiles"].items():
        merged["profiles"].setdefault(name, {}).update(mapping)
    for name, mapping in extra["profile_tables"].items():
        merged["profile_tables"].setdefault(name, {}).update(mapping)
    return merged


def load_local_naming(user_path=None):
    """Load the user's local_naming.txt and an optional explicit file.

    There is no bundled alias default: without a user file only canonical
    English terms are accepted.
    """
    paths = []
    if os.path.isfile(USER_LOCAL_NAMING):
        paths.append(USER_LOCAL_NAMING)
    if user_path:
        paths.append(user_path)
    merged = None
    for path in paths:
        if not os.path.isfile(path):
            if path == user_path:
                raise FileNotFoundError(f"local naming file not found: {path}")
            continue
        with open(path, encoding="utf-8-sig") as handle:
            parsed = parse_local_naming_text(handle.read(), path)
        merged = parsed if merged is None else _merge_naming(merged, parsed)
    if merged is None:
        merged = _parse_local_text("", "<empty>", [])
    return merged


def load_profile_manifest(profile_name):
    """Return one profile manifest object (empty when absent or invalid)."""
    if not profile_name or profile_name == "general":
        return {}
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", str(profile_name)):
        return {}
    path = os.path.join(PROFILES_DIR, str(profile_name), "profile.json")
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8-sig") as handle:
            manifest = json.load(handle)
    except (OSError, ValueError):
        return {}
    return manifest if isinstance(manifest, dict) else {}


def load_profile_terms(profile_name):
    """Return the manifest terms block for a profile (empty when absent)."""
    terms = load_profile_manifest(profile_name).get("terms")
    return terms if isinstance(terms, dict) else {}


def profile_report_only(profile_name):
    """True when a profile declares a report-only result without points."""
    return bool(load_profile_manifest(profile_name).get("report_only"))


def resolve_key(raw_key, profile, local_maps, registry=None):
    """Return (canonical, origin) where origin is 'profile' or 'core'."""
    registry = registry or load_registry()
    norm = normalize_term(raw_key)
    if not norm:
        return None, None
    if profile and profile != "general":
        pkeys = local_maps["profiles"].get(profile, {})
        declared = load_profile_terms(profile).get("keys") or {}
        if norm in pkeys:
            candidate = pkeys[norm]
            if candidate in declared:
                return candidate, "profile"
        if norm in declared:
            return norm, "profile"
    alias = local_maps["keys"].get(norm)
    if alias and alias in registry["inputs"]:
        return alias, "core"
    if norm in registry["inputs"]:
        return norm, "core"
    return None, None


def resolve_core_table_header(token, local_maps, registry=None):
    """Resolve one core TXT table header token to its canonical column name."""
    registry = registry or load_registry()
    columns = registry["table"]["columns"]
    match = re.fullmatch(r"([a-z_]+)(\d*)", normalize_term(token))
    if not match:
        return None
    base, digits = match.groups()
    alias = local_maps["table"].get(base)
    canonical = alias if alias in columns else (base if base in columns else None)
    if canonical is None:
        return None
    if canonical == "setpoint" and digits:
        return None
    return canonical + digits


def resolve_profile_table_word(word, profile, local_maps, terms, allow_suffix=True):
    """Resolve a profile table header word or row label."""
    norm = normalize_term(word)
    table = terms.get("table") or {}
    label_column = normalize_term(table.get("label_column") or "")
    bases = [normalize_term(item) for item in (table.get("columns") or [])]
    labels = [normalize_term(item) for item in (table.get("row_labels") or [])]
    aliases = local_maps["profile_tables"].get(profile, {})
    match = re.fullmatch(r"([a-z_]+)(\d*)", norm)
    base, digits = match.groups() if match else (norm, "")
    if digits and not allow_suffix:
        return None
    candidates = []
    if norm in aliases:
        candidates.append(aliases[norm])
    candidates.append(norm)
    if base in aliases:
        candidates.append(aliases[base])
    if base != norm:
        candidates.append(base)
    for candidate in candidates:
        if candidate == label_column and not digits:
            return candidate
        if candidate in bases:
            return candidate + digits
        if candidate in labels and not digits:
            return candidate
    return None


def profile_table_columns_ok(columns, terms):
    table = terms.get("table") or {}
    bases = [normalize_term(item) for item in (table.get("columns") or [])]
    seen = {}
    for column in columns:
        match = re.fullmatch(r"([a-z_]+)(\d+)", normalize_term(column))
        if not match or match.group(1) not in bases:
            return False, f"column {column!r} is not declared in profile terms"
        base, number = match.groups()
        seen.setdefault(base, set()).add(int(number))
    bases_present = sorted(seen)
    if not bases_present:
        return False, "profile table needs at least one declared data column"
    numbers = None
    for base in bases_present:
        if numbers is None:
            numbers = seen[base]
        elif seen[base] != numbers:
            return False, f"profile table needs matching {bases} columns"
    if numbers != set(range(1, len(numbers) + 1)):
        return False, "profile table repeat columns must be numbered from 1"
    return True, ""


_UNIT_INDEX = None


def normalize_unit_text(value):
    return re.sub(r"\s+", " ", str(value or "").strip().casefold())


def unit_index():
    global _UNIT_INDEX
    if _UNIT_INDEX is not None:
        return _UNIT_INDEX
    registry = load_registry()
    index = {}
    for canonical, spec in (registry.get("units") or {}).items():
        for alias in [canonical] + list(spec.get("aliases") or []):
            key = normalize_unit_text(alias)
            if key in index and index[key] != canonical:
                raise ValueError(
                    f"unit alias {alias!r} maps to both {index[key]!r} and {canonical!r}"
                )
            index[key] = canonical
    _UNIT_INDEX = index
    return index


def unit_spec(value):
    canonical = unit_index().get(normalize_unit_text(value))
    if canonical is None:
        return None, None
    return canonical, load_registry()["units"][canonical]


def units_same(left, right):
    lc, _ = unit_spec(left)
    rc, _ = unit_spec(right)
    if lc is not None and rc is not None:
        return lc == rc
    return normalize_unit_text(left) == normalize_unit_text(right)


def derive_affine(from_unit, to_unit):
    """Return (factor, offset) for same-dimension known units, else None."""
    _cf, sf = unit_spec(from_unit)
    _ct, st = unit_spec(to_unit)
    if not sf or not st or sf.get("dimension") != st.get("dimension"):
        return None
    factor = float(sf["scale"]) / float(st["scale"])
    offset = (float(sf["offset"]) - float(st["offset"])) / float(st["scale"])
    return factor, offset
