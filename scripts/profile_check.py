#!/usr/bin/env python3
"""Validate a calibration profile folder against the profile contract.

Usage:
    python profile_check.py time
    python profile_check.py time
"""

import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PROFILES_DIR = os.path.join(ROOT, "user", "profiles")
sys.path.insert(0, HERE)

import compute as core  # noqa: E402

REQUIRED_FIELDS = ("name", "version", "result_schema_version")


def resolve_folder(target):
    if os.path.isdir(target):
        return os.path.abspath(target)
    candidate = os.path.join(PROFILES_DIR, target)
    if os.path.isdir(candidate):
        return candidate
    raise SystemExit(f"Profile folder not found: {target}")


def check(folder):
    os.environ["KALIBRASI_PROFILE_DEV"] = "1"
    os.environ["KALIBRASI_DEV"] = "1"
    errors = []
    manifest_path = os.path.join(folder, "profile.json")
    if not os.path.isfile(manifest_path):
        return ["profile.json missing"]
    try:
        with open(manifest_path, encoding="utf-8-sig") as handle:
            manifest = json.load(handle)
    except Exception as exc:
        return [f"profile.json invalid: {exc}"]
    for field in REQUIRED_FIELDS:
        if field not in manifest:
            errors.append(f"manifest missing field {field!r}")
    if manifest.get("result_schema_version") != core.SUPPORTED_PROFILE_SCHEMA:
        errors.append(
            f"result_schema_version must be {core.SUPPORTED_PROFILE_SCHEMA}"
        )
    hooks_spec = manifest.get("hooks") or {}
    if isinstance(hooks_spec, dict) and hooks_spec.get("file"):
        hooks_path = os.path.join(folder, hooks_spec["file"])
        if not os.path.isfile(hooks_path):
            errors.append(f"hooks file missing: {hooks_spec['file']}")
        else:
            try:
                spec = importlib.util.spec_from_file_location(
                    "profile_check_hooks", hooks_path
                )
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
            except Exception as exc:
                errors.append(f"hooks import failed: {exc}")
                module = None
            if module is not None:
                for name in hooks_spec.get("functions") or []:
                    if not callable(getattr(module, name, None)):
                        errors.append(f"hook function missing: {name}")
    terms_spec = manifest.get("terms") or {}
    if not isinstance(terms_spec, dict):
        errors.append("manifest terms must be an object")
        terms_spec = {}
    tokens_spec = terms_spec.get("tokens")
    scalar_names = set()
    group_fields = {}
    if tokens_spec is not None:
        if not isinstance(tokens_spec, dict):
            errors.append("manifest tokens must be an object")
        else:
            scalars = tokens_spec.get("scalars") or {}
            groups = tokens_spec.get("row_groups") or {}
            if not isinstance(scalars, dict):
                errors.append("tokens.scalars must be an object")
            else:
                scalar_names = set(scalars)
            if not isinstance(groups, dict):
                errors.append("tokens.row_groups must be an object")
            else:
                for prefix, spec in groups.items():
                    if not re.fullmatch(r"[A-Z0-9]+_", str(prefix)):
                        errors.append(
                            f"tokens.row_groups prefix {prefix!r} must end with '_'"
                        )
                    fields = (spec or {}).get("fields") or []
                    group_fields[str(prefix)] = [str(f) for f in fields]
    templates_spec = manifest.get("templates")
    if templates_spec is not None:
        try:
            import template_registry
            refs = []
            if isinstance(templates_spec, str):
                refs.append(templates_spec)
            elif isinstance(templates_spec, dict):
                default = templates_spec.get("default")
                if default:
                    refs.append(str(default))
                variants = templates_spec.get("variants") or {}
                if isinstance(variants, dict):
                    for variant, item in variants.items():
                        if isinstance(item, str):
                            refs.append(item)
                        elif isinstance(item, dict):
                            ref = item.get("template") or item.get("id")
                            if ref:
                                refs.append(str(ref))
                if not refs:
                    errors.append(
                        "manifest templates must define 'default' and/or 'variants'"
                    )
            else:
                errors.append("manifest templates must be a string or object")
            for ref in sorted(set(refs)):
                path = template_registry.registry_template(ref, profile=manifest.get('name'))
                if not os.path.isfile(path):
                    errors.append(
                        f"manifest templates references missing registry template {ref!r}"
                    )
                    continue
                owner = template_registry.template_profile(path)
                if owner != manifest.get("name"):
                    errors.append(
                        f"manifest templates references template {ref!r} owned by "
                        f"profile {owner!r}, expected {manifest.get('name')!r}"
                    )
        except Exception as exc:
            errors.append(f"manifest templates validation failed: {exc}")
    keys_spec = terms_spec.get("keys")
    if keys_spec is not None:
        if not isinstance(keys_spec, dict):
            errors.append("manifest terms.keys must be an object")
        else:
            for key_name, decl in keys_spec.items():
                if not re.fullmatch(r"[a-z][a-z0-9_]*", str(key_name)):
                    errors.append(f"terms key {key_name!r} must be snake_case")
                if isinstance(decl, str):
                    decl = {"type": decl}
                if not isinstance(decl, dict):
                    errors.append(f"terms key {key_name!r} must be a string type or an object")
                    continue
                value_type = decl.get("type", "text")
                if value_type not in ("text", "number", "number_list", "json_dict"):
                    errors.append(
                        f"terms key {key_name!r} has invalid type {value_type!r}"
                    )
                if "aliases" in decl:
                    errors.append(
                        f"terms key {key_name!r} must not declare aliases; "
                        "user aliases belong in local_naming.txt"
                    )
    table_spec = terms_spec.get("table")
    if table_spec is not None:
        if not isinstance(table_spec, dict):
            errors.append("terms.table must be an object")
        else:
            label_column = table_spec.get("label_column")
            if not isinstance(label_column, str) or not re.fullmatch(
                r"[a-z][a-z0-9_]*", label_column
            ):
                errors.append("terms.table.label_column must be a snake_case string")
            columns = table_spec.get("columns") or []
            if not isinstance(columns, list) or not columns or any(
                not isinstance(col, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", col)
                for col in columns
            ):
                errors.append("terms.table.columns must be a list of snake_case words")
            row_labels = table_spec.get("row_labels") or []
            if not isinstance(row_labels, list) or any(
                not isinstance(item, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", item)
                for item in row_labels
            ):
                errors.append("terms.table.row_labels must be a list of snake_case words")
    core_terms = {}
    try:
        import terms as terms_mod
        core_terms = terms_mod.load_registry()
    except Exception:
        core_terms = {}
    core_keys = set((core_terms.get("inputs") or {}).keys())
    for key_name in (terms_spec.get("keys") or {}):
        if key_name in core_keys:
            errors.append(f"terms key {key_name!r} collides with a core input key")
    for token in (tokens_spec or {}).get("scalars", {}) if isinstance(tokens_spec, dict) else {}:
        if token in (core_terms.get("tokens") or {}).get("scalars", {}):
            errors.append(f"profile token {token!r} collides with a core token")
        if not str(token).startswith(str(manifest.get("name", "")).upper() + "_"):
            errors.append(
                f"profile token {token!r} must start with "
                f"{str(manifest.get('name', '')).upper()}_"
            )
    produced_scalars = set()
    tests_folder = os.path.join(folder, "tests")
    if os.path.isdir(tests_folder):
        for filename in sorted(os.listdir(tests_folder)):
            if not filename.endswith(".json") or "expected" in filename:
                continue
            path = os.path.join(tests_folder, filename)
            try:
                with open(path, encoding="utf-8-sig") as handle:
                    data = json.load(handle)
            except Exception as exc:
                errors.append(f"test input {filename} invalid JSON: {exc}")
                continue
            result = core.compute(data)
            if not result.get("ok"):
                errors.append(
                    f"test input {filename} blocked: {result.get('blockers')}"
                )
                continue
            produced = result.get("profile_tokens") or {}
            if tokens_spec is not None:
                for token in produced:
                    if token in scalar_names:
                        produced_scalars.add(token)
                        continue
                    documented = False
                    for prefix, fields in group_fields.items():
                        match = re.fullmatch(
                            re.escape(prefix) + r"(\d+)_([A-Z0-9_]+)", token
                        )
                        if match and (not fields or match.group(2) in fields):
                            documented = True
                            break
                    if not documented:
                        errors.append(
                            f"{filename}: token {token!r} is not documented in "
                            f"manifest tokens"
                        )
                row_groups = result.get("profile_row_groups") or {}
                for prefix in row_groups:
                    if prefix not in group_fields:
                        errors.append(
                            f"{filename}: row group {prefix!r} is not documented "
                            f"in manifest tokens.row_groups"
                        )
    if tokens_spec is not None:
        missing = sorted(scalar_names - produced_scalars)
        if missing and produced_scalars:
            errors.append(
                "manifest tokens.scalars not produced by any test: "
                + ", ".join(missing)
            )
    # Registry templates owned by this profile must pass the template contract.
    try:
        import template_registry
    except Exception as exc:
        errors.append(f"template registry unavailable: {exc}")
        template_registry = None
    if template_registry is not None:
        os.environ.setdefault("KALIBRASI_TEMPLATE_DEV", "1")
        for tid in template_registry.list_registry_ids():
            path = template_registry.registry_template(tid)
            try:
                owner = template_registry.template_profile(path)
            except Exception as exc:
                errors.append(f"template {tid}: cannot read profile: {exc}")
                continue
            if owner != manifest.get("name"):
                continue
            report = template_registry.check_template_file(
                path, profile=owner, compile_check=True
            )
            for issue in report.get("issues", []):
                if issue.get("severity") == "error":
                    errors.append(
                        f"template {tid}: [{issue.get('code')}] "
                        f"{issue.get('message')}"
                    )
    lock_path = os.path.join(folder, core.PROFILE_LOCK_FILE)
    if os.path.isfile(lock_path):
        locked, info = core.verify_profile_lock(folder, manifest)
        if not locked:
            errors.append(f"profile lock invalid: {info}")
    return errors


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else None
    if not target:
        raise SystemExit("Usage: python profile_check.py <name|folder>")
    folder = resolve_folder(target)
    errors = check(folder)
    if errors:
        for item in errors:
            sys.stderr.write("ERROR: " + item + "\n")
        raise SystemExit(1)
    print(f"Profile OK: {folder}")


if __name__ == "__main__":
    main()
