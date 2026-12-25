#!/usr/bin/env python3
"""One-command pipeline: TXT -> parse -> compute -> preflight -> render -> calc.

Usage:
    python scripts/run.py data.txt [--out-dir DIR] [--template ID_OR_PATH]
    python scripts/run.py data.txt --convert [--out canonical.txt]
"""

import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable or "python3"


def run_script(name, args):
    cmd = [PY, os.path.join(HERE, name)] + [str(item) for item in args]
    result = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    return result


def fail(message, payload=None):
    print(message, file=sys.stderr)
    if payload is not None:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    raise SystemExit(2)


def main():
    parser = argparse.ArgumentParser(
        description="Run the full calibration report pipeline from one TXT input."
    )
    parser.add_argument("input", help="TXT input file")
    parser.add_argument("--out-dir", default=None, help="Output directory for PDFs and work files")
    parser.add_argument("--local-naming", default=None, help="Optional user local_naming.txt")
    parser.add_argument("--template", default=None, help="Template id or .tex path")
    parser.add_argument("--convert", action="store_true", help="Translate user terms to canonical TXT")
    parser.add_argument("--out", default=None, help="Output file for --convert")
    args = parser.parse_args()

    if args.convert:
        cmd = [args.input, "--convert"]
        if args.local_naming:
            cmd += ["--local-naming", args.local_naming]
        if args.out:
            cmd += ["--out", args.out]
        result = run_script("txt_input.py", cmd)
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
        raise SystemExit(result.returncode)

    out_dir = os.path.abspath(args.out_dir or os.getcwd())
    os.makedirs(out_dir, exist_ok=True)
    work_dir = os.path.join(out_dir, "work")
    inputs_dir = os.path.join(work_dir, "inputs")

    parse_cmd = [args.input, "--out-dir", inputs_dir]
    if args.local_naming:
        parse_cmd += ["--local-naming", args.local_naming]
    parsed = run_script("txt_input.py", parse_cmd)
    if parsed.returncode != 0:
        sys.stderr.write(parsed.stderr)
        sys.stdout.write(parsed.stdout)
        raise SystemExit(parsed.returncode)
    try:
        manifest = json.loads(parsed.stdout)
    except ValueError:
        fail("Could not read txt_input manifest.", {"stdout": parsed.stdout})
    tools = manifest.get("tools") or []
    if not tools:
        fail("No [T] tool block found in the TXT input.")

    outputs = []
    for tool in tools:
        input_json = tool.get("input_json")
        if not input_json:
            fail("Parser did not produce an input JSON for a tool.", tool)
        stem = tool.get("output_stem") or "Laporan"
        result_json = os.path.join(work_dir, f"{stem}.result.json")
        cert_pdf = os.path.join(out_dir, f"{stem}.pdf")
        calc_pdf = os.path.join(out_dir, f"{stem}_perhitungan.pdf")

        computed = run_script("compute.py", [input_json, "-o", result_json])
        if computed.returncode != 0:
            sys.stderr.write(computed.stderr)
            payload = None
            try:
                payload = json.loads(computed.stdout)
            except ValueError:
                pass
            fail(f"Compute blocked for {tool.get('label') or tool.get('id') or stem}.",
                 payload or {"stdout": computed.stdout})

        preflight_cmd = ["--input", input_json, "--result", result_json]
        if args.template:
            preflight_cmd += ["--template", args.template]
        checked = run_script("preflight.py", preflight_cmd)
        if checked.returncode != 0:
            payload = None
            try:
                payload = json.loads(checked.stdout)
            except ValueError:
                pass
            fail(f"Preflight failed for {tool.get('label') or tool.get('id') or stem}.",
                 payload or {"stdout": checked.stdout, "stderr": checked.stderr})

        render_cmd = [
            "--input", input_json, "--result", result_json,
            "--out", cert_pdf,
        ]
        if args.template:
            render_cmd += ["--template", args.template]
        rendered = run_script("render.py", render_cmd)
        if rendered.returncode != 0:
            sys.stderr.write(rendered.stderr)
            sys.stderr.write(rendered.stdout)
            raise SystemExit(rendered.returncode)

        calc_cmd = [
            "--input", input_json, "--result", result_json,
            "--out", calc_pdf,
        ]
        calculated = run_script("calc.py", calc_cmd)
        if calculated.returncode != 0:
            sys.stderr.write(calculated.stderr)
            sys.stderr.write(calculated.stdout)
            raise SystemExit(calculated.returncode)

        outputs.append({
            "label": tool.get("label"),
            "id": tool.get("id"),
            "profile": tool.get("profile"),
            "input_json": input_json,
            "result_json": result_json,
            "certificate_pdf": cert_pdf,
            "calculation_pdf": calc_pdf,
        })

    print(json.dumps({"ok": True, "out_dir": out_dir, "reports": outputs},
                     indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
