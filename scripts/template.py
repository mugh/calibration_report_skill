#!/usr/bin/env python3
"""Template registry CLI for laporan-kalibrasi.

Subcommands:
    list    [--profile PROFILE]
    show    <id|path>
    new     <id> [--profile PROFILE] [--variant VARIANT] [--from PATH]
                [--blank] [--force]
    preview [<id|path>] [--profile PROFILE] [--all] [--force]
    check   <id|path> [--profile PROFILE] [--variant VARIANT]
                [--no-compile] [--no-suggested]
    sync    [<id> ...] [--profile PROFILE] [--all]
                [--approver "Human Name"] [--date YYYY-MM-DD] [--note TEXT]
                [--no-compile]

All commands print JSON to stdout. Exit code 0 means success, 1 means the
requested check/operation failed, and 2 means usage or setup error.
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import template_registry as registry  # noqa: E402


def _print(payload, code=0):
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return code


def _check_profile_exists(profile):
    if not profile or profile == "general":
        return
    registry.profile_spec(profile)


def cmd_list(args):
    if args.profile and args.profile != "general":
        _check_profile_exists(args.profile)
    entries = registry.list_templates(args.profile)
    return _print({
        "ok": True,
        "profile": args.profile,
        "templates": entries,
    })


def cmd_show(args):
    info = registry.show_template(args.ref)
    return _print({"ok": True, "template": info})


def cmd_new(args):
    if args.from_path and args.blank:
        return _print({
            "ok": False,
            "error": "--from and --blank cannot be used together",
        }, 2)
    _check_profile_exists(args.profile)
    result = registry.new_template(
        args.id,
        profile=args.profile,
        variant=args.variant,
        blank=args.blank,
        from_path=args.from_path,
        force=args.force,
    )
    return _print({"ok": True, "template": result})


def _preview_single(ref, profile=None, force=False):
    try:
        return registry.preview_template(ref, profile=profile, force=force)
    except BaseException as exc:
        return {
            "ok": False,
            "ref": ref,
            "issues": [{
                "severity": "error",
                "code": "preview_error",
                "message": str(exc),
            }],
        }


def cmd_preview(args):
    if args.ref:
        if args.all:
            return _print({
                "ok": False,
                "error": "Use either a template ref or --all, not both.",
            }, 2)
        result = _preview_single(args.ref, profile=args.profile, force=args.force)
        return _print(result, 0 if result.get("ok") else 1)

    if args.profile:
        _check_profile_exists(args.profile)
        if args.all or True:
            result = registry.preview_profile(args.profile, force=args.force)
            return _print(result, 0 if result.get("ok") else 1)

    if args.all:
        results = []
        results.append(_preview_single("base", force=args.force))
        for tid in registry.list_registry_ids():
            results.append(_preview_single(tid, force=args.force))
        payload = {
            "ok": all(item.get("ok") for item in results),
            "previews": results,
        }
        return _print(payload, 0 if payload["ok"] else 1)

    return _print({
        "ok": False,
        "error": "Specify a template ref, --profile PROFILE, or --all.",
    }, 2)


def cmd_check(args):
    try:
        path = registry.resolve_template_ref(args.path)
    except BaseException:
        path = os.path.abspath(args.path)
    report = registry.check_template_file(
        path,
        profile=args.profile,
        variant=args.variant,
        compile_check=not args.no_compile,
        check_suggested=not args.no_suggested,
    )
    return _print(report, 0 if report.get("ok") else 1)


def cmd_sync(args):
    if args.ids and (args.all or args.profile):
        return _print({
            "ok": False,
            "error": "Use explicit IDs or --profile/--all, not both.",
        }, 2)
    if not args.ids and not args.all and not args.profile:
        return _print({
            "ok": False,
            "error": "Specify one or more template IDs, --profile PROFILE, or --all.",
        }, 2)
    if args.profile:
        _check_profile_exists(args.profile)
    ids = args.ids or None
    if args.all:
        ids = list_registry_ids()
        if args.profile:
            ids = [
                tid for tid in ids
                if registry.template_profile(registry.registry_template(tid))
                == args.profile
            ]
        if not ids:
            return _print({
                "ok": False,
                "error": "No registry templates matched the selection.",
            }, 1)
    use_profile_filter = bool(args.profile and not args.ids and not args.all)
    result = registry.sync_templates(
        ids=ids,
        profile=args.profile,
        approver=args.approver,
        date=args.date,
        note=args.note,
        compile_check=not args.no_compile,
        all_templates=use_profile_filter,
    )
    return _print(result, 0 if result.get("ok") else 1)


def build_parser():
    parser = argparse.ArgumentParser(
        description="Manage laporan-kalibrasi template registry."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List built-in and registry templates.")
    p_list.add_argument("--profile", default=None, help="Filter by profile.")
    p_list.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", help="Show one template and its lock state.")
    p_show.add_argument("ref", help="Registry template id, 'base', or .tex path.")
    p_show.set_defaults(func=cmd_show)

    p_new = sub.add_parser("new", help="Create a new registry template.")
    p_new.add_argument("id", help="New template id (folder name).")
    p_new.add_argument("--profile", default="general", help="Owning profile.")
    p_new.add_argument("--variant", default="default", help="Presentation variant.")
    source = p_new.add_mutually_exclusive_group()
    source.add_argument("--from", dest="from_path", default=None,
                        help="Copy from an existing .tex template.")
    source.add_argument("--blank", action="store_true",
                        help="Create a minimal blank LaTeX document.")
    p_new.add_argument("--force", action="store_true",
                       help="Overwrite an existing template folder.")
    p_new.set_defaults(func=cmd_new)

    p_preview = sub.add_parser("preview", help="Render a marked preview PDF/PNG.")
    p_preview.add_argument("ref", nargs="?", default=None,
                           help="Registry template id, 'base', or .tex path.")
    p_preview.add_argument("--profile", default=None,
                           help="Preview all templates owned by this profile.")
    p_preview.add_argument("--all", action="store_true",
                           help="Preview all templates (optionally filtered).")
    p_preview.add_argument("--force", action="store_true",
                           help="Ignore cached preview.")
    p_preview.set_defaults(func=cmd_preview)

    p_check = sub.add_parser("check", help="Run full template checks.")
    p_check.add_argument("path", help="Registry template id or .tex path.")
    p_check.add_argument("--profile", default=None, help="Profile override.")
    p_check.add_argument("--variant", default=None, help="Variant override.")
    p_check.add_argument("--no-compile", action="store_true",
                         help="Skip LaTeX compile check.")
    p_check.add_argument("--no-suggested", action="store_true",
                         help="Skip registry input.suggested.txt comparison.")
    p_check.set_defaults(func=cmd_check)

    p_sync = sub.add_parser(
        "sync", help="Regenerate suggested TXT, check, and optionally lock."
    )
    p_sync.add_argument("ids", nargs="*", help="Registry template id(s).")
    p_sync.add_argument("--profile", default=None,
                        help="Select all templates owned by profile.")
    p_sync.add_argument("--all", action="store_true",
                        help="Select all registry templates.")
    p_sync.add_argument("--approver", default=None,
                        help="Human reviewer/approver name (required to write lock).")
    p_sync.add_argument("--date", default=None, help="Approval date YYYY-MM-DD.")
    p_sync.add_argument("--note", default="", help="Review note.")
    p_sync.add_argument("--no-compile", action="store_true",
                        help="Skip LaTeX compile check.")
    p_sync.set_defaults(func=cmd_sync)
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.func(args)
    except BaseException as exc:
        if isinstance(exc, KeyboardInterrupt):
            return 130
        message = str(exc) or exc.__class__.__name__
        return _print({
            "ok": False,
            "error": message,
        }, 1)


if __name__ == "__main__":
    sys.exit(main())
