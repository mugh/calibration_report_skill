#!/usr/bin/env python3
"""Lock the core software release (general engine) for production use.

Usage:
    python release_lock.py --approver "Human Name" [--note "..."]

Run tests/review first. This records SHA-256 of core runtime files in
release.lock.json. compute.py, render.py, and calc.py refuse to run when core
files change or the lock is missing, unless KALIBRASI_DEV=1 (development only).
"""

import argparse
import datetime
import json
import os
import py_compile
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

os.environ["KALIBRASI_DEV"] = "1"
os.environ["KALIBRASI_PROFILE_DEV"] = "1"

import compute  # noqa: E402
import profile_check  # noqa: E402
import template_registry  # noqa: E402


def run_checks():
    errors = []
    for rel in compute.CORE_RUNTIME_FILES:
        if not rel.startswith("scripts/"):
            continue
        path = os.path.join(ROOT, rel)
        try:
            py_compile.compile(path, doraise=True)
        except py_compile.PyCompileError as exc:
            errors.append(f"compile failed {rel}: {exc}")
    for rel in (
        "examples/input.example.json",
        "examples/input.multisection.json",
        "examples/input.composed.json",
    ):
        path = os.path.join(ROOT, rel)
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8-sig") as handle:
            data = json.load(handle)
        result = compute.compute(data)
        if not result.get("ok"):
            errors.append(f"example {rel} blocked: {result.get('blockers')}")
    # Validate all profiles in development mode too.
    profiles_dir = os.path.join(ROOT, "user", "profiles")
    if os.path.isdir(profiles_dir):
        for name in sorted(os.listdir(profiles_dir)):
            folder = os.path.join(profiles_dir, name)
            if os.path.isfile(os.path.join(folder, "profile.json")):
                for item in profile_check.check(folder):
                    errors.append(f"profile {name}: {item}")
    # Registry templates must pass the full contract and be human-locked.
    os.environ["KALIBRASI_TEMPLATE_DEV"] = "1"
    for tid in template_registry.list_registry_ids():
        path = template_registry.registry_template(tid)
        report = template_registry.check_template_file(
            path, compile_check=True
        )
        for issue in report.get("issues", []):
            if issue.get("severity") == "error":
                errors.append(
                    f"template {tid}: [{issue.get('code')}] "
                    f"{issue.get('message')}"
                )
        if report.get("ok") and not report.get("locked"):
            errors.append(
                f"template {tid}: not locked; run `python scripts/template.py "
                f"sync {tid} --approver \"<name>\"` after human review"
            )
    return errors


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--approver", required=True,
                        help="Human reviewer/approver name")
    parser.add_argument("--note", default="", help="Release/review note")
    parser.add_argument("--date", default=datetime.date.today().isoformat())
    args = parser.parse_args()

    errors = run_checks()
    if errors:
        for item in errors:
            sys.stderr.write("ERROR: " + item + "\n")
        raise SystemExit("Core checks failed; release not locked.")

    version_path = os.path.join(ROOT, "VERSION")
    version = "unknown"
    if os.path.isfile(version_path):
        with open(version_path, encoding="utf-8") as handle:
            version = handle.read().strip() or "unknown"
    files = {}
    for rel in compute.CORE_RUNTIME_FILES:
        full = os.path.join(ROOT, rel)
        if not os.path.isfile(full):
            raise SystemExit(f"Core runtime file missing: {rel}")
        files[rel] = compute.sha256_file(full)
    lock = {
        "name": "calibration-report-skill",
        "version": version,
        "approved_by": args.approver,
        "approved_at": args.date,
        "note": args.note,
        "files": files,
    }
    lock_path = os.path.join(ROOT, compute.RELEASE_LOCK_FILE)
    with open(lock_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(lock, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(f"Release locked: {lock_path}")
    print(f"  version {version}, approver {lock['approved_by']}")


if __name__ == "__main__":
    main()
