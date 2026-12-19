# calibration_report_skill

An **AI agent skill** (OpenCode-compatible skill folder, identified by `SKILL.md`) for producing calibration reports — certificate PDF plus a calculation/traceability PDF — from instrument data, standard certificate data, readings, user-supplied uncertainty components, environmental conditions, and a report template.

This repository is not just a standalone Python calculator. It is meant to be loaded as a **skill for an AI agent**:

- The AI agent reads `SKILL.md`, collects and organizes information (user data, standard database, template, report example), and maps it into the input JSON.
- All calculations and document rendering are delegated to the Python scripts in this repo; the agent does not calculate or round by hand.
- The agent performs QA on the generated output and reports the file paths.

No arithmetic is done by hand: corrections, GUM uncertainty, CMC floor, optional conformity, and document rendering are all executed by the Python scripts in this repo.

## Workflow

![Calibration Report Skill workflow](docs/workflow.svg)

Editable draw.io source: [`docs/workflow.drawio`](docs/workflow.drawio) — open it in [app.diagrams.net](https://app.diagrams.net/) or draw.io desktop.

In short:

1. **The AI agent only sorts and organizes data**: reads the user's data / standard database, maps units, roles (standard vs environment), uncertainty components, sections, profile, and template into compact `[G]/[T]/[S]` TXT input (preferred) or input JSON. `txt_input.py` translates TXT to the existing internal JSON shape; it never calculates. No manual calculation.
2. **`compute.py` performs all calculations**: standard corrections (linear interpolation or nearest point), unit conversion, deviation/correction, GUM uncertainty, CMC, conformity, and environment budgets. Output: `result.json`. If `ok=false`, the agent shows `blockers` and stops.
3. **`preflight.py` checks the template before rendering**: if any placeholder is unknown or resolves to `-`/missing `N/A`, the agent stops and asks the user first (not after rendering). An `N/A` or `-` typed explicitly in the input is accepted; a generated fallback is still flagged. For TXT input, missing entries include `txt_hint` naming the TXT key or table column; blocked results include per-blocker TXT hints.
4. **`render.py`** fills a LaTeX `.tex` template's placeholders, clones multi-section and row blocks, trims unused rows, and compiles the certificate PDF with Tectonic (XeLaTeX fallback when Tectonic is unavailable or fails). It verifies the template registry gate first (registered and human-locked template; `KALIBRASI_TEMPLATE_DEV=1` for development only). **`calc.py`** builds the calculation evidence PDF as LaTeX with the same engine, using a profile `calc` hook when present; no DOCX, officecli, Word, or LibreOffice stage is used. Only PDFs are delivered.
5. **The AI agent performs QA on the PDFs**: checks leftover tokens and render warnings, `pdfinfo`/`pdftotext` page and content, `pdffonts` embedding, and compares sample rows against `result.json` (not recomputing by hand), then reports the PDF paths. Page rendering with `pdftoppm` is conditional-only for new/changed layouts, flagged issues, or specific suspect pages-not every page by default. `preflight.py` and `render.py` read the `.tex` template directly; the agent does not need to open it unless diagnosing a layout or token issue. Nothing calls officecli.

Profiles such as `time` are also Python code (`profiles/time/hooks.py`), called by `compute.py` / `calc.py`. An AI agent may draft a new profile **during development only**; before it is used to issue reports, the profile must pass `profile_check.py`, be reviewed and locked by a human, and carry a lock file (see **Profile lifecycle & ISO/IEC 17025**). All calculations are still executed by the scripts.

The calculation sheet footer carries a version stamp: skill version (`VERSION`), git commit when the skill folder has `.git`, core release lock hash/approver, profile version, and profile lock hash/approver when locked. This gives assessors a traceable record of the validated software/profile version used for a report.

## Features

- **Standard corrections**: linear interpolation (default) or nearest certificate point (`correction_method: "nearest"`); never extrapolates.
- **Deviation/correction** with `result_mode` per section.
- **Explicit unit conversion** (`from`, `to`, `factor`); CMC is not applied when conversion is active.
- **GUM uncertainty**: Type A repeatability, user-supplied Type B components, `u_c`, Welch–Satterthwaite, `k`, `U` with 2 significant figures, CMC floor.
- **Separate environment budget**: temperature and humidity with raw readings, mean, and `U`.
- **Per-point tolerance** (fixed or percent of setpoint) and optional conformity (simple acceptance / guard band).
- **Multi-section**: one report for several functions/ranges; each section has its own unit, standards, components, CMC, tolerance, conformity, resolution, and result mode.
- **Flexible readings**: independent reading counts for UUT and standard at each point.
- **Complete placeholders**: scalar, row, explicit raw (`S#`, `U#`), joined raw (`STD_RAW`, `UUT_RAW`), generic `RAW*`, `% error` / `% result`, environment, and additional reference.
- **Multi-section templates**: `[[SECTION_BEGIN]] ... [[SECTION_END]]` blocks are cloned per section; clones after the first are preceded by `\clearpage`.
- **Automatic row trimming**: result/point rows (`R#`) and profile row groups (`SEC_`, `MIN_`, `HOUR_`, ...) beyond the data count are removed automatically.
- **Accreditation logo scope rule**: points in CMC/accredited scope are counted across the whole report; templates place the logo with `{{LOGO}}`, which the renderer resolves from `assets/logo_iso17025.png` (override with `logo_file`/`lab.logo_file`, width `logo_width` default `4.2cm`) and copies into the compile work directory. The placeholder expands only when in-scope points are strictly >50% (otherwise empty). When kept, out-of-scope setpoint rows get `* ` prefix (e.g. `* 40`) and the scope footnote when the template uses `FOOTNOTE`/`SCOPE_NOTE`. Templates must use `{{LOGO}}` for the logo; direct `\includegraphics` logos are not auto-hidden; templates remain user input.
- **Profile layer**: `general` is the core; other profiles add defaults, validation/computation hooks, profile-specific tokens, a token registry, templates, and optional calculation sheets via the contract in `references/profile-contract.md`.
- **Reference `time` profile**: stopwatch/timer calibration from raw start/end times of UUT and frequency-generator + counter-timer standards, relative accuracy, with `count_up` / `timing_accuracy` presentation.
- **Compact TXT input**: strict `[G]/[T]/[S]` blocks, alias metadata keys, whitespace tables with repeated `inst`/`std` columns, nearest-scope inheritance, per-line errors, and legacy sample upgrade (`txt_input.py`).
- **Template registry**: profile-owned templates at `templates/<id>/template.tex` with `template.lock.json`; `template.py list/show/new/check/preview/sync`; runtime gate in render/preflight; marked draft previews.

## What the default `general` profile can do

`general` is the full calibration engine, not a toy fallback. It covers ordinary calibrations where the data consists of standard certificate corrections and instrument readings, without any instrument-specific formula:

- Any measured quantity with a single section, or several functions/ranges through `sections[]`.
- Multiple correction standards with linear interpolation or nearest-point lookup, per standard or per section.
- Explicit unit conversion (`standard unit -> UUT unit`) including frequency/rotary/ratio conversions defined as `factor`; CMC automatically disabled when conversion is active.
- Deviation or correction result mode per section, per-point tolerance, and optional conformity (simple or guard band).
- Full GUM budget: repeatability from repeated readings, UUT/standard resolution, certificate uncertainty, drift (numeric or formula), uniformity, stability, fixed/user values, Welch–Satterthwaite, CMC floor, and `U` with 2 significant figures.
- Flexible reading counts on the UUT and standard sides; raw readings can be shown explicitly, joined, or through generic `RAW*` tokens.
- Separate temperature/humidity environment budget with raw, mean, and `U`.
- `% error` / `% result` tokens against the corrected standard, setpoint, or UUT reading.
- Single-section (base or custom template) and multi-section reports with marker blocks, automatic row trimming, and PDF output; calculation evidence sheet with no PASS/FAIL conclusions.
- Strict hard rules: no extrapolation, expired standard certificates block the report, user-supplied uncertainty components only, environment budget kept separate, conformity optional, multi-section reports are all-or-nothing.

If a calibration needs a different raw input shape, a special calculation model, or a different presentation, that is when a profile is useful.

## Why profiles?

A profile is an extension layer for a specific instrument type or domain. It lets you change three things without forking the core engine:

1. **Raw input shape** — for example the `time` profile reads start/end times for UUT and standard instead of plain reading lists.
2. **Calculation model** — profile hooks can derive frequencies, corrections, relative accuracy, and scaled deviations, while still using the core correction lookup, GUM combination, rounding, and hard rules.
3. **Presentation** — profile-specific placeholders (`profile_tokens`), a token registry in `profile.json`, presentation variants, templates, and a custom calculation-sheet hook (`calc`).

Important boundaries:

- Uncertainty components are **never hardcoded** in a profile. They come from the user's `components[]` input, exactly like `general`; samples in a profile test are only illustrations. Missing components block the report.
- A profile may provide defaults (unit, quantity, correction method, procedure) but explicit user input always wins.
- Profiles cannot bypass core rules: no extrapolation, expired certificate blocks, `U` with 2 significant figures, no fabricated components.

Validate a profile with:

```bash
python scripts/profile_check.py <name>
```

The checker verifies the manifest, `result_schema_version`, hook functions, token registry (`tokens.scalars` / `tokens.row_groups`), manifest `templates` references, runs all test inputs in the profile folder, and runs the full template check on registry templates owned by that profile.

## Core release lock (general)

`general` is the built-in core, but it is still controlled software. `release.lock.json` at the skill root records the approved release: `VERSION` and SHA-256 hashes of core runtime files (`scripts/compute.py`, `scripts/render.py`, `scripts/calc.py`, `scripts/preflight.py`, `scripts/txt_input.py`, `scripts/template.py`, `scripts/template_registry.py`, `assets/base_template.tex`, `assets/logo_iso17025.png`).

- `compute.py`, `render.py`, and `calc.py` verify `release.lock.json` before running and refuse an unlocked release or changed core files.
- After editing core files, run tests/review, bump `VERSION`, then lock:
  `python scripts/release_lock.py --approver "<human name>"`. Before this, re-lock registry templates with `template.py sync <ids> --approver "<human name>"` (template locks store the checker version).
- Development only: set `KALIBRASI_DEV=1` to bypass the core release gate while testing. Do not use it to issue reports.
- `release.lock.json` must be committed alongside the core files.

## Template registry

Registry templates live at `templates/<id>/template.tex` with a separate
`template.lock.json`. Template locks are independent from `profile.lock.json`
and `release.lock.json`.

```bash
python scripts/template.py list [--profile <profile>]
python scripts/template.py show <id|path>
python scripts/template.py new <id> --profile <profile> [--variant <variant>] [--from path] [--blank]
python scripts/template.py check <id|path> [--profile <profile>] [--no-compile]
python scripts/template.py preview <id|path> [--force]
python scripts/template.py preview --profile <profile> | --all
python scripts/template.py sync <id> [--profile <profile> | --all] --approver "<human name>"
```

- `new` copies `profiles/<profile>/templates/*.tex` (preferring the requested variant), else base for `general` or a generated starter; `--blank` makes a minimal document; `--from` copies a provided `.tex`.
- `check` validates tokens/markers against the core + profile registry, compiles sample data, rejects leftover tokens, LaTeX errors, missing glyphs and overfull boxes, and checks hashes/tokens/checker version/approver.
- `preview` renders sample data with a visible `PREVIEW / DRAFT - NOT A CERTIFICATE` banner and caches PDF/PNG under `cache/preview/<id>/<template+data hash>/`. A preview is never a certificate.
- `sync` checks the template and writes `template.lock.json` only when `--approver "<human name>"` is supplied (never invent or reuse an approver; ask a human).
- Runtime gate: `render.py`/`preflight.py` reject unregistered, unlocked, changed, or wrong-profile templates in production. Development bypass: `KALIBRASI_TEMPLATE_DEV=1` or `KALIBRASI_DEV=1`.
- Template selection without `--template`: input `template:` key if present, else the profile manifest `templates.variants[presentation]` or `templates.default` (for `general`, `base`). Profiles register their default/variant templates in `profile.json` under `templates` (for example `time` uses `time-count_up`); overrides must be registered and locked for the active profile.
- Reference templates: `general-default` (`general`) and `time-count_up` (`time`, variant `count_up`).

## Compact TXT input

`txt_input.py` translates a compact TXT file into the existing internal JSON
shape; compute/preflight/render/calc stay the single path.

```bash
python scripts/txt_input.py input.txt --out-dir work/inputs
python scripts/txt_input.py input.txt --check
python scripts/txt_input.py legacy.txt --upgrade > upgraded.txt
```

- One `[T]` tool = one report PDF. Optional `[G]` batches; `[S]` functions/ranges of the same tool. Tags are case-insensitive, labels free, no closing tags.
- Strict order: global file keys, `[G]`, `[T]`, `[S]`, then data table. Inheritance is `file -> [G] -> [T] -> [S]`, nearest wins; a new `[G]` resets to file scope. Report-level keys only at file/`[G]`/`[T]`; `[S]` overrides section keys only.
- Metadata is `key: value` with aliases (`res`, `std`, `tol`, `tgl_kal`, `id`/`nomet`, ...). Unknown keys, duplicates in the same scope, and disallowed `[S]` keys fail with the source line.
- Tables are whitespace-separated (decimal point `.`): header `sp` plus `inst`/`inst1..N` and `std`/`std1..N` columns (repeats allowed independently; fixed column count per section); every row must match the header count. `#` comments are ignored. Profile structured points (e.g. `time`) use `points: [...]` JSON in the same scope.
- Structured JSON values (`std`, `components`, `points`, ...) may stay on one line or span multiple indented lines (balanced `{}`/`[]`; a tag line stops collection). JSON errors point to the `key:` line.
- `tol:` accepts fixed numbers, `% of setpoint`, or JSON conformity. Profile tolerance objects of the shape `{"value": 1, "unit": "s/min"}` are routed to `data["tolerance"]` for profile hooks. `% of reading` is rejected, never silently mapped.
- Parsed input JSON carries `_txt` provenance (`keys`, `key_uses`, `tables`, `columns`) that `preflight.py` uses for TXT-specific missing-data hints (`txt_hint` and blocked `hints[]`).
- Full format, aliases, and errors: `references/txt-format.md`.

## Profile lifecycle & ISO/IEC 17025

- **Development only**: an AI agent or developer may create or modify `profiles/<name>/` (manifest, `hooks.py`, tokens, tests). This is not allowed at production runtime.
- **Verification**: run `python scripts/profile_check.py <name>` until it passes; review the formulas, components, tokens, and sample output manually.
- **Human approval & locking**: a human runs
  `python scripts/profile_lock.py <name> --approver "<human name>"`.
  This writes `profile.lock.json` containing the profile version and SHA-256
  hashes of runtime files (`profile.json`, `hooks.py`, `components.json`,
  `templates/*`).
- **Production gate**: `compute.py` refuses an unlocked profile, or a profile
  whose locked files changed, and exits with an explicit message. For
  development testing only, set `KALIBRASI_PROFILE_DEV=1`; that must not be
  used to issue reports.
- **Version stamp**: every calculation sheet footer prints skill version,
  git commit when available, profile name/version, and the profile lock
  hash + approver when locked. The time profile in this repo is an unlocked
  reference example; approve and lock it before production use.

## Extending for a specific calibration

If you need a calibration that `general` does not cover, you can ask another AI agent to add a profile instead of modifying the core (development phase):

1. Give the agent the raw input example, the calculation formula, the uncertainty component list/sample, and the desired report layout.
2. Ask it to create `profiles/<name>/` following `references/profile-contract.md`:
   - `profile.json` with defaults, presentation variants, token registry, `templates` binding (`default`/`variants`), and hooks list;
   - `hooks.py` with `validate`, `compute`, and optional `calc`;
   - `tests/input.example.json` (plus expected notes; also the sample used by `template.py check`/`preview` compile tests);
   - optional `templates/*.tex` source examples for `template.py new`;
   - `notes.md` documenting formulas, assumptions, limitations, and tokens.
3. Register each production template from the profile:
   `python scripts/template.py new <id> --profile <name> [--variant v]`,
   then `template.py check <id>`, `template.py preview <id>` (marked
   `PREVIEW / DRAFT`), and put the template ids into
   `profile.json` under `templates.default` / `templates.variants`.
4. Run `python scripts/profile_check.py <name>` until it passes; it also
   validates `templates` references and the full check on owned templates.
   Test TXT input with `python scripts/txt_input.py input.txt --out-dir work/inputs`
   (structured profile points use `points: [...]`; see `references/txt-format.md`).
5. A human reviews the formulas, tokens, template previews, and sample output; then approves templates with
   `python scripts/template.py sync <id> --approver "<human name>"` and locks
   the profile with
   `python scripts/profile_lock.py <name> --approver "<human name>"`.
6. Use `"profile": "<name>"` in TXT/JSON input for compute, render, and
   calculation sheet. When `--template` is omitted, render/preflight use the
   input `template:` key, else `templates.variants[presentation]`, else
   `templates.default`. Do not edit locked runtime files after locking without
   re-running check and re-locking.

`compute` and `calc` remain in Python; the agent only writes/maps the profile code and input data during development. Examples and profiles should document every profile token in the manifest registry, every template binding, and the TXT input shape (using core aliases/structured keys). The compact TXT input format is documented in `references/txt-format.md`.

## Requirements

1. **Python 3.8+** (standard library only, no `pip install`).
2. **LaTeX engine** for `render.py` and `calc.py`: Tectonic is primary and
   XeLaTeX (TeX Live) is the fallback. The script tries Tectonic first and
   uses XeLaTeX only when Tectonic is missing or its compile fails:
   1. environment variable `TECTONIC`,
   2. `tectonic` on `PATH`,
   3. `~/.local/bin/tectonic`;
   fallback: `XELATEX`, `xelatex` on `PATH`, `~/.local/bin/xelatex`.
   Tested with Tectonic 0.17.0. Tectonic's first compile downloads and caches
   the default TeX bundle from `relay.fullyjustified.net`, so it needs internet
   access once unless already cached; XeLaTeX uses local TeX Live packages.
   Set `KALIBRASI_LATEX=auto` (default), `tectonic`, or `xelatex` to force an
   engine. On the XeLaTeX fallback the temporary compile copy omits
   pdfLaTeX-only preamble packages (`inputenc`, `fontenc`, `lmodern`, `helvet`)
   and runs two passes. If no engine is found or both fail, the script exits
   with the LaTeX error and no PDF is delivered. Both certificate and
   calculation sheet use the same engine path; no DOCX, officecli, Word, or
   LibreOffice is required.
3. **PDF QA** uses poppler utilities (`pdfinfo`, `pdftotext`, `pdffonts`, `pdfimages`, `pdftoppm`).
4. **Standards database (optional)**: the agent workflow can read `supabase-lab` / Recall System. The Python scripts do not access the database; if it is unavailable, ask the user to supply standard data manually.

## Installation

Copy the skill folder into your OpenCode skills directory, for example:

```text
~/.config/opencode/skills/laporan-kalibrasi/
```

Or clone this repo:

```bash
git clone https://github.com/mugh/calibration_report_skill.git calibration_report_skill
```

Install Tectonic as the primary engine and verify it is available:

```bash
tectonic --version
```

XeLaTeX from TeX Live is an optional fallback when Tectonic is missing or its
compile fails (for example when the bundle relay is blocked):

```bash
xelatex --version
```

Set `KALIBRASI_LATEX=auto` (default), `tectonic`, or `xelatex` to choose the
engine explicitly.

Check the example profile:

```bash
python scripts/profile_check.py time
```

## Usage

Run from the skill folder (the folder containing `SKILL.md`).

### 1. Parse TXT (preferred) and compute

```bash
python scripts/txt_input.py input.txt --out-dir work/inputs
# one JSON per [T] is written; take input_json/output_stem from stdout manifest
python scripts/compute.py work/inputs/<id>.json -o result.json
```

If `result.ok` is false, show `blockers` (and `hints` from preflight when input came from TXT) to the user and stop. JSON input can go straight to `compute.py`.

### 2. Preflight template placeholders (early gate)

Before rendering, check that the template's placeholders can all be filled:

```bash
python scripts/preflight.py --input input.json --result result.json \
  --template <template-id-or-path>
```

Omit `--template` to use the input `template:` key or the profile's registered default template (`base` for `general`), and add `--section <id>` when rendering one section. The template may be a registry id (`general-default`, `time-count_up`), `base`, or a `.tex` path; the runtime template gate applies.

- Exit code 0 (`ok: true`) → continue.
- Exit code 2 (`ok: false`) → stop and ask the user for the missing information, or ask them to fix/remove unknown placeholders in the template. Do not render first and fix leftover tokens at the end.
- `missing[].hint` tells which input field/token is needed. `missing_value` means a token resolves to `-`/`N/A` because the input lacks that info (for example `CERT_NO`, `SUHU`, `BARO`, `ADDITIONAL_REFERENCE`). `unknown_token` means the token is not produced by core or the active profile. `template_capability` catches the base template used for multi-section input. With TXT input each entry also has `txt_hint` (which key/column to add); blocked results include `hints[]` with per-blocker TXT hints.
- Auto-trimmed rows (extra `R#` rows and extra profile row groups) are ignored; slot tokens beyond reading count (`S2`/`U2`) are not treated as missing.

### 3. Render the certificate

Base template:

```bash
python scripts/render.py --input input.json --result result.json \
  --out "Laporan_<nomet>_<YYYYMMDD>.pdf"
```

Custom template:

```bash
python scripts/render.py --input input.json --result result.json \
  --template "path/template.tex" \
  --out "Laporan_<nomet>_<YYYYMMDD>.pdf"
```

`--out` is the certificate PDF and must end in `.pdf`. `--template` accepts a
registry id (`general-default`, `time-count_up`), `base`, or a `.tex` path; if
omitted, the input `template:` key or the profile's registered default
template (`base` for `general`) is used. In production the template must be
registered and locked for the active profile (development bypass:
`KALIBRASI_TEMPLATE_DEV=1`/`KALIBRASI_DEV=1`). Tectonic compiles the filled
`.tex` directly (XeLaTeX fallback when Tectonic is missing or fails); no DOCX
template or working copy is used for the certificate. Only the PDF is
delivered.

Multi-section templates use marker blocks (the base template holds one section; use a custom `.tex` for more):

```text
[[SECTION_BEGIN]]
{{S1_NO}}. {{S1_LABEL}} ({{S1_UNIT}})
{{S1_R1_SP}}  {{S1_R1_UUT}}  {{S1_R1_STD}}  {{S1_R1_RES}}  {{S1_R1_UNC}}
[[SECTION_END]]
```

### 4. Calculation/traceability sheet

```bash
python scripts/calc.py --input input.json --result result.json \
  --out "Laporan_<nomet>_<YYYYMMDD>_perhitungan.pdf"
```

The calculation sheet is internal calculation evidence, not a certificate, and contains no PASS/FAIL or conformity conclusions. A profile may define a `calc` hook for flexible content (for example narrative paragraphs instead of tables).

### 5. Profiles

```bash
# development/checking (unlocked profile allowed in this process only)
export KALIBRASI_PROFILE_DEV=1   # PowerShell: $env:KALIBRASI_PROFILE_DEV = "1"
python scripts/compute.py profiles/time/tests/input.example.json -o result.json
python scripts/profile_check.py time
```

Production use requires human approval and a lock file:

```bash
python scripts/profile_lock.py time --approver "Mughni Yumashar"
python scripts/compute.py profiles/time/tests/input.example.json -o result.json
```

Profile contract: `references/profile-contract.md`.
Reference implementation: `profiles/time/` (notes in `profiles/time/notes.md`).

## Building templates and using placeholders

A certificate template is a complete LaTeX `.tex` document with its preamble
and `\begin{document}...\end{document}` body. Put `{{TOKEN}}` placeholders in
body text or table cells; `render.py` fills them from `result.json` and compiles
the result with Tectonic, falling back to XeLaTeX when Tectonic is missing or
fails. The full token list is in
`references/placeholders.md`. DOCX, PDF, or image templates are rejected; ask
the user for a `.tex` file. Rendered values are LaTeX-escaped by `render.py`, so
the template only needs normal LaTeX escaping for its own static text.

Placeholders are optional: there is no mandatory token gate. A template with
only the tokens it needs works; fields not present in the template simply stay
absent. Unknown tokens are left in the PDF as literal text and reported in
`leftover_tokens`/`warnings`, so remove or fix them. LaTeX comments (`%` to the
end of the line) are stripped before placeholders are parsed; escape a literal
percent sign as `\%` and do not put a placeholder you need inside a comment.
LaTeX-escaped forms like `\{\{TOKEN\}\}`, `[[SECTION\_BEGIN]]`, and hidden
marker groups (`{\tiny[[SECTION_BEGIN]]` ... `}\\`) are accepted.

### Creating a single-section template

1. Start from a normal LaTeX document using standard packages available in
   Tectonic's default bundle or TeX Live (for the XeLaTeX fallback), for
   example:
   ```latex
   \documentclass[10pt]{article}
   \usepackage[a4paper,margin=1.8cm]{geometry}
   \usepackage[T1]{fontenc}
   \usepackage{lmodern}
   \begin{document}
   ...
   \end{document}
   ```
2. Type placeholders directly in the body or cells, for example:

   ```text
   Instrument: {{NAMA}}        Nomet: {{NOMET}}
   Serial Number: {{SN}}       Date: {{TGL_KAL}}
   Certificate No.: {{CERT_NO}}
   ```

   Result table header and one row template:

   ```text
   Set Point ({{UNIT}}) | Inst ({{UNIT}}) | Standard ({{UNIT}}) | {{RESULT_LABEL}} ({{UNIT}}) | U ({{UNIT}})
   {{R1_SP}} | {{R1_UUT}} | {{R1_STD}} | {{R1_RES}} | {{R1_UNC}}
   {{R2_SP}} | {{R2_UUT}} | {{R2_STD}} | {{R2_RES}} | {{R2_UNC}}
   ```

3. Keep each `{{TOKEN}}` as plain text in the body. A row block
   (`[[ROWS_BEGIN]] ... [[ROWS_END]]`) is the most reliable way to generate
   table rows from `R1` placeholders; see `references/placeholders.md`.
4. Render:

   ```bash
   python scripts/render.py --input input.json --result result.json \
     --template "my-template.tex" --out "Laporan.pdf"
   ```

5. Check the JSON output: `leftover_tokens` should be empty, and `warnings` should not report truncated raw readings or missing rows.

Rows are auto-trimmed: a table row whose `R#` tokens all point past the number of points is removed, so a 10-row table works for 2, 3, or 10 points. Put each fixed table row on its own source line for reliable trimming, or use a `[[ROWS_BEGIN]] ... [[ROWS_END]]` block. If the template has fewer row placeholders than points, the renderer warns and the extra points are not shown; add rows or use the base template (up to 10 points).

### Placeholder categories

| Category | Examples | Notes |
|---|---|---|
| Instrument/common scalars | `{{NAMA}}`, `{{MEREK}}`, `{{SN}}`, `{{TIPE}}`, `{{RANGE}}`, `{{RESOLUSI}}`, `{{TGL_TERIMA}}`, `{{TGL_KAL}}`, `{{TEKNISI}}`, `{{APPROVER}}` | Static info from input JSON |
| Certificate/reference | `{{CERT_NO}}` (alias `{{NO_CERT}}`), `{{UUT_NO_CERT}}`, `{{STD_NO_CERT}}`, `{{ADDITIONAL_REFERENCE}}` (alias `{{REFERENSI_TAMBAHAN}}`), `{{PROSEDUR}}` | Report certificate number is user-supplied, never derived |
| Standard/tolerance/conformity | `{{INSTRUMEN}}` (all standards incl. environment), `{{INSTRUMEN_KOREKSI}}`, `{{INSTRUMEN_ENV}}`, `{{STD_LIST}}`, `{{TOLERANSI}}`, `{{CONFORMITY}}`, `{{RULE}}` | Conformity tokens show `not requested` when disabled |
| Environment | `{{SUHU}}`, `{{RH}}`, `{{BARO}}`, `{{GRAV}}`, `{{SUHU_RAW}}`, `{{SUHU_MEAN}}`, `{{SUHU_U}}`, `{{RH_RAW}}`, `{{RH_MEAN}}`, `{{RH_U}}` | `ENV_TEMP_*` and `ENV_RH_*` are aliases |
| Result rows | `{{R1_SP}}`, `{{R1_UUT}}`, `{{R1_STD}}`, `{{R1_CORR}}`, `{{R1_CSTD}}`, `{{R1_RES}}`, `{{R1_UNC}}`, `{{R1_TOL}}`, `{{R1_RESO}}`, `{{R1_PCTERR}}`, `{{R1_PCTRES}}` | `R1`..`R10`; use `R{n}_...` pattern |
| Raw readings | `{{R1_UUT_RAW}}`, `{{R1_STD_RAW}}`, `{{R1_S1}}`..`{{R1_S10}}`, `{{R1_U1}}`..`{{R1_U10}}`, `{{R1_RAW1}}`..`{{R1_RAW10}}`, `{{R1_RAW_SIDE}}` | `UUT_RAW` / `STD_RAW` join all readings with commas (any count); explicit slots show per column |
| Multi-section | `{{S1_LABEL}}`, `{{S1_UNIT}}`, `{{S1_NO}}`, `{{S1_CONFORMITY}}`, `{{S1_R1_SP}}` ... | Prefix `S<n>_`; see multi-section templates below |

### Multi-section templates

Wrap a block in `[[SECTION_BEGIN]]` / `[[SECTION_END]]` markers (each on its own line, outside LaTeX comments). Write the block with `S1_` tokens only; the renderer clones it once per section, rewrites the prefix to `S2_`, `S3_`, etc., removes markers, and inserts `\clearpage` before each clone after the first.

```text
[[SECTION_BEGIN]]
{{S1_NO}}. {{S1_LABEL}} ({{S1_UNIT}})
{{S1_R1_SP}}  {{S1_R1_UUT}}  {{S1_R1_STD}}  {{S1_R1_RES}}  {{S1_R1_UNC}}
{{S1_CONFORMITY}}
[[SECTION_END]]
```

A template can contain several marker blocks (for example one for certificate results, one for raw data); each block is repeated per section. Section-specific tables use `S1_R#` tokens and are auto-trimmed per section; section and environment/tolerance tokens use `S1_` prefix too. The base template supports one section only; multi-section requires a custom LaTeX `.tex` template. A `[[ROWS_BEGIN]] ... [[ROWS_END]]` block can repeat a table row per point (or use `[[ROWS_BEGIN:GROUP]]` for profile row groups); see `references/placeholders.md`.

### Profile placeholders

Profiles can emit their own tokens through `result.json` → `profile_tokens`. They are merged by `render.py` with core tokens, and must be registered in the profile manifest under `tokens` (scalars and row groups) so `profile_check.py` can reject undocumented tokens.

Example for the `time` profile (`profiles/time/profile.json`, tokens described in `profiles/time/notes.md`):

```text
Time | Resolution: {{RESOLUSI}} | Reference: {{REFERENSI}}
Relative Accuracy: {{RELATIVE_ACCURACY_PCT}} %
Absolute Accuracy: {{ABSOLUTE_ACCURACY}}     Uncertainty @95% K=2: {{UNCERTAINTY}}
{{TOLERANSI}}

In Second                    In Minute
Set Point | Deviation        Set Point | Deviation
{{SEC_1_SP}} | {{SEC_1_DEV}}      {{MIN_1_SP}} | {{MIN_1_DEV}}
{{SEC_2_SP}} | {{SEC_2_DEV}}      {{MIN_2_SP}} | {{MIN_2_DEV}}
{{SEC_3_SP}} | {{SEC_3_DEV}}      {{MIN_3_SP}} | {{MIN_3_DEV}}
```

Time profile tokens include:

- Scalars: `RELATIVE_ACCURACY_PCT`, `RELATIVE_ACCURACY`, `ABSOLUTE_ACCURACY`, `ABSOLUTE_ACCURACY_S_PER_MIN`, `TIMING_ACCURACY`, `U95`, `UNCERTAINTY`, `TOLERANSI`, `TOLERANCE_VALUE`, `REFERENSI`, `RESOLUSI`, `TIME_CORRECTION` (alias `TIME_PERIOD_CORRECTION`), `TIME_FREQUENCY`, `TIME_F_EFF`, `TIME_DURATION`.
- Row groups: `SEC_<n>_SP`, `SEC_<n>_DEV` (seconds), `MIN_<n>_SP`, `MIN_<n>_DEV` (minutes), `HOUR_<n>_SP`, `HOUR_<n>_DEV` (hours). Rows come from `display_setpoints` in the input; the result publishes `profile_row_groups`, so a template with spare rows is auto-trimmed per group.
- `presentation: "count_up"` (default) shows the setpoint table; `presentation: "timing_accuracy"` is a compact variant using `TIMING_ACCURACY` (= absolute accuracy in s/min), `UNCERTAINTY`, `TOLERANSI`, `REFERENSI`.

When adding a profile, document every token in the manifest `tokens` registry, write profile templates under `profiles/<name>/templates/`, register production templates with `template.py new/check/sync`, and keep the profile and templates locked (see **Profile lifecycle & ISO/IEC 17025** and **Template registry**) before production use.

## Repository structure

```text
.
├── SKILL.md
├── README.md
├── VERSION
├── release.lock.json
├── assets/
│   ├── base_template.tex
│   └── logo_iso17025.png
├── docs/
│   ├── workflow.drawio
│   └── workflow.svg
├── examples/
│   ├── input.example.json
│   └── input.multisection.json
├── references/
│   ├── input-schema.md
│   ├── placeholders.md
│   ├── profile-contract.md
│   └── txt-format.md
├── scripts/
│   ├── compute.py
│   ├── render.py
│   ├── calc.py
│   ├── preflight.py
│   ├── txt_input.py
│   ├── template_registry.py
│   ├── template.py
│   ├── profile_check.py
│   ├── profile_lock.py
│   └── release_lock.py
├── templates/
│   ├── general-default/
│   │   ├── template.tex
│   │   ├── template.lock.json
│   └── time-count_up/
│       ├── template.tex
│       ├── template.lock.json
├── tests/
│   └── run_tests.py
└── profiles/
    └── time/
        ├── profile.json
        ├── hooks.py
        ├── notes.md
        └── tests/input.example.json
```

## Hard rules

- Never extrapolate. A reading outside the certificate range is a blocker.
- An expired standard certificate stops the whole report.
- Uncertainty components must come from the user; a profile must not add components the user did not supply.
- Report `U` with 2 significant figures.
- The environment budget is separate from calibration `u_c`.
- Conformity is optional.
- A custom template must be a complete LaTeX `.tex` file; DOCX, PDF, and image templates are rejected. The base template supports one section only.
- A multi-section report is all-or-nothing: one blocked section blocks the whole report.
- Profiles cannot bypass core hard rules.

## References

- Input schema, arithmetic, and error messages: `references/input-schema.md`
- Compact TXT input format: `references/txt-format.md`
- Template placeholder list: `references/placeholders.md`
- Profile contract and expansion guide: `references/profile-contract.md`
- Time profile notes: `profiles/time/notes.md`
- Full agent workflow: `SKILL.md`

## Status

The `general` core is stable for single and multi-section calibrations, including conversion, flexible readings, and environment. The `time` profile is the reference implementation for future profile expansion.
