# calibration_report_skill

A skill for producing calibration reports (certificate DOCX/PDF + calculation/traceability sheets) from instrument data, standard certificate data, readings, user-supplied uncertainty components, environmental conditions, and a report template.

No arithmetic is done by hand: corrections, GUM uncertainty, CMC floor, optional conformity, and document rendering are all executed by the Python scripts in this repo.

## Workflow

![Calibration Report Skill workflow](docs/workflow.svg)

Editable draw.io source: [`docs/workflow.drawio`](docs/workflow.drawio) — open it in [app.diagrams.net](https://app.diagrams.net/) or draw.io desktop.

In short:

1. **The AI agent only sorts and organizes data**: reads the user's data / standard database, maps units, roles (standard vs environment), uncertainty components, sections, profile, and template into an input JSON. No manual calculation.
2. **`compute.py` performs all calculations**: standard corrections (linear interpolation or nearest point), unit conversion, deviation/correction, GUM uncertainty, CMC, conformity, and environment budgets. Output: `result.json`. If `ok=false`, the agent shows `blockers` and stops.
3. **`render.py`** fills the template placeholders, clones multi-section blocks, trims unused rows, and exports DOCX + PDF. **`calc.py`** builds the calculation evidence sheet (DOCX + PDF), using a profile `calc` hook when present.
4. **The AI agent performs QA**: checks leftover tokens, page count, tables, and compares sample rows against `result.json` (not recomputing by hand), then reports file paths.

Profiles such as `time` are also Python code (`profiles/time/hooks.py`), called by `compute.py` / `calc.py`. An AI agent may draft a new profile **during development only**; before it is used to issue reports, the profile must pass `profile_check.py`, be reviewed and locked by a human, and carry a lock file (see **Profile lifecycle & ISO/IEC 17025**). All calculations are still executed by the scripts.

The calculation sheet footer carries a version stamp: skill version (`VERSION`), git commit when the skill folder has `.git`, profile version, and the profile lock hash/approver when locked. This gives assessors a traceable record of the validated software/profile version used for a report.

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
- **Multi-section templates**: `[[SECTION_BEGIN]] ... [[SECTION_END]]` blocks are cloned per section; clones after the first start on a new page.
- **Automatic row trimming**: result/point rows (`R#`) and profile row groups (`SEC_`, `MIN_`, `HOUR_`, ...) beyond the data count are removed automatically.
- **Profile layer**: `general` is the core; other profiles add defaults, validation/computation hooks, profile-specific tokens, a token registry, templates, and optional calculation sheets via the contract in `references/profile-contract.md`.
- **Reference `time` profile**: stopwatch/timer calibration from raw start/end times of UUT and frequency-generator + counter-timer standards, relative accuracy, with `count_up` / `timing_accuracy` presentation.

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
- Single-section (base or custom template) and multi-section reports with marker blocks, automatic row trimming, and DOCX/PDF output; calculation evidence sheet with no PASS/FAIL conclusions.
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

The checker verifies the manifest, `result_schema_version`, hook functions, token registry (`tokens.scalars` / `tokens.row_groups`), and runs all test inputs in the profile folder.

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
   - `profile.json` with defaults, presentation variants, token registry, hooks list;
   - `hooks.py` with `validate`, `compute`, and optional `calc`;
   - `tests/input.example.json` (plus expected notes);
   - `notes.md` documenting formulas, assumptions, limitations, and tokens.
3. Run `python scripts/profile_check.py <name>` until it passes.
4. A human reviews the result, then locks it:
   `python scripts/profile_lock.py <name> --approver "<human name>"`.
5. Use `"profile": "<name>"` in the input JSON for compute, render, and calculation sheet. Do not edit `hooks.py` after locking without re-running check and re-locking.

`compute` and `calc` remain in Python; the agent only writes/maps the profile code and input data during development. Examples and profiles should document every profile token in the manifest registry.

## Requirements

1. **Python 3.8+** (standard library only, no `pip install`).
2. **officecli CLI** for DOCX editing/reading. Scripts resolve:
   1. environment variable `OFFICECLI`,
   2. `officecli` / `officecli.exe` on `PATH`,
   3. legacy Windows path `C:\Users\MUGHN\.config\opencode\bin\officecli.exe`.
3. **PDF export** uses:
   - Windows: Microsoft Word + PowerShell COM (`Word.Application`), then
   - fallback: LibreOffice headless (`soffice` / `libreoffice`).
   Without either, the DOCX is still produced and the script exits with a clear message.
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

Set the officecli path if it is not on `PATH`:

```powershell
$env:OFFICECLI = "C:\path\to\officecli.exe"
```

```bash
export OFFICECLI=/path/to/officecli
```

Check the example profile:

```bash
python scripts/profile_check.py time
```

## Usage

Run from the skill folder (the folder containing `SKILL.md`).

### 1. Compute

```bash
python scripts/compute.py input.json -o result.json
```

If `result.ok` is false, show `blockers` to the user and stop.

### 2. Render the certificate

Base template:

```bash
python scripts/render.py --input input.json --result result.json \
  --out "Laporan_<nomet>_<YYYYMMDD>.docx" --pdf
```

Custom template:

```bash
python scripts/render.py --input input.json --result result.json \
  --template "path/template.docx" \
  --out "Laporan_<nomet>_<YYYYMMDD>.docx" --pdf
```

Multi-section templates use marker blocks:

```text
[[SECTION_BEGIN]]
{{S1_NO}}. {{S1_LABEL}} ({{S1_UNIT}})
{{S1_R1_SP}}  {{S1_R1_UUT}}  {{S1_R1_STD}}  {{S1_R1_RES}}  {{S1_R1_UNC}}
[[SECTION_END]]
```

### 3. Calculation/traceability sheet

```bash
python scripts/calc.py --input input.json --result result.json \
  --out "Laporan_<nomet>_<YYYYMMDD>_perhitungan.pdf"
```

The calculation sheet is internal calculation evidence, not a certificate, and contains no PASS/FAIL or conformity conclusions. A profile may define a `calc` hook for flexible content (for example narrative paragraphs instead of tables).

### 4. Profiles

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

## Repository structure

```text
.
├── SKILL.md
├── README.md
├── VERSION
├── assets/
│   └── base_template.docx
├── docs/
│   ├── workflow.drawio
│   └── workflow.svg
├── examples/
│   ├── input.example.json
│   └── input.multisection.json
├── references/
│   ├── input-schema.md
│   ├── placeholders.md
│   └── profile-contract.md
├── scripts/
│   ├── compute.py
│   ├── render.py
│   ├── calc.py
│   ├── make_base.py
│   ├── profile_check.py
│   └── profile_lock.py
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
- A custom template must be DOCX; the base template supports one section only.
- A multi-section report is all-or-nothing: one blocked section blocks the whole report.
- Profiles cannot bypass core hard rules.

## References

- Input schema, arithmetic, and error messages: `references/input-schema.md`
- Template placeholder list: `references/placeholders.md`
- Profile contract and expansion guide: `references/profile-contract.md`
- Time profile notes: `profiles/time/notes.md`
- Full agent workflow: `SKILL.md`

## Status

The `general` core is stable for single and multi-section calibrations, including conversion, flexible readings, and environment. The `time` profile is the reference implementation for future profile expansion.
