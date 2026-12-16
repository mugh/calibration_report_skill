#!/usr/bin/env python3
"""Lock a reviewed profile for production use.

Usage:
    python profile_lock.py <name|folder> --approver "Human Name" [--note "..."]

Run profile_check.py first, review the profile manually, then lock it. The lock
records SHA-256 hashes of runtime files (profile.json, hooks.py, components.json,
templates/*). compute.py refuses unlocked or modified profiles unless
KALIBRASI_PROFILE_DEV=1 (development only).
"""

import argparse
import datetime
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import compute  # noqa: E402
import profile_check  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target", help="Profile name or folder")
    parser.add_argument("--approver", required=True,
                        help="Human reviewer/approver name")
    parser.add_argument("--note", default="", help="Review note")
    parser.add_argument("--date", default=datetime.date.today().isoformat())
    args = parser.parse_args()

    folder = profile_check.resolve_folder(args.target)
    os.environ["KALIBRASI_PROFILE_DEV"] = "1"
    errors = profile_check.check(folder)
    if errors:
        for item in errors:
            sys.stderr.write("ERROR: " + item + "\n")
        raise SystemExit("Profile check failed; not locking.")

    with open(os.path.join(folder, "profile.json"), encoding="utf-8-sig") as handle:
        manifest = json.load(handle)

    files = {}
    for rel in compute.profile_runtime_files(folder):
        files[rel] = compute.sha256_file(os.path.join(folder, rel))

    lock = {
        "name": manifest["name"],
        "version": manifest["version"],
        "result_schema_version": manifest["result_schema_version"],
        "approved_by": args.approver,
        "approved_at": args.date,
        "note": args.note,
        "files": files,
    }
    lock_path = os.path.join(folder, compute.PROFILE_LOCK_FILE)
    with open(lock_path, "w", encoding="utf-8") as handle:
        json.dump(lock, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(f"Profile locked: {lock_path}")
    print(f"  version {lock['version']}, approver {lock['approved_by']}")


if __name__ == "__main__":
    main()
