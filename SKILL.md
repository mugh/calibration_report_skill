---
name: laporan-kalibrasi
description: Build a calibration report (laporan/sertifikat kalibrasi) as PDF, plus a calculation/traceability PDF, from instrument data, standard certificate data in the supabase-lab database, calibration readings, user-supplied uncertainty components, environment readings, and a report example. Computes correction by linear interpolation, deviation/correction, GUM uncertainty, CMC floor, environment uncertainty, and optional conformity. Use when the user says "buat laporan kalibrasi", "bikin sertifikat kalibrasi", "hitung ketidakpastian kalibrasi", "deviasi/koreksi", "report kalibrasi", or supplies calibration readings plus a report template.
---

# Calibration Report (`laporan-kalibrasi`)

Build a calibration report. The user supplies the instrument, readings,
uncertainty components, environment data, and a report example. The database
supplies standard-certificate corrections and CMC. The scripts in this skill
do the arithmetic, render the certificate PDF, and build the calculation
sheet PDF. Never compute or round by hand.

## Context loading (read only what the task needs)

Do not explore the skill folder or read every file. `SKILL.md` is the operating
manual. Open a reference only when its topic is needed. Scripts, templates,
locks, examples, tests, and profile code are runtime assets; the scripts read
them.

| Task | Read | Do not read unless required |
|---|---|---|
| Normal report: collect input, compute, preflight, render, calc, QA | `SKILL.md`; `references/txt-format.md` when writing TXT; `references/input-schema.md` for field details | `templates/`, `assets/base_template.tex`, `scripts/`, `profiles/`, `tests/`, `examples/`, `docs/`, `README.md`, lock files |
| Check available templates or match a user-named template | Run `python scripts/template.py list` (all profiles) or `list --profile <profile>`; `show <id>` for tokens/markers | `templates/<id>/template.tex`, `template.lock.json` |
| Write or edit a LaTeX template | `references/placeholders.md`; the one `.tex` being edited; `template.py show <id>` for its tokens/markers | Other templates, `scripts/render.py`, `scripts/template_registry.py` |
| Diagnose a template check, preview, or render failure | JSON output first; open the `.tex` only when the error names a line, token, marker, or layout issue in it; `references/placeholders.md` for token details | Other templates and scripts |
| Build or change a profile | `references/profile-contract.md`; the specific `profiles/<name>/` files | Core scripts unless core behavior changes |
| Change skill code or tests | `tests/run_tests.py` and only the affected script or reference | Unrelated templates and profile code |

- `preflight.py`, `render.py`, and `template.py check/preview/sync` already read
  the template `.tex`; do not open it first.
- `preflight.py` output names missing tokens and input fields. Use that output
  to ask the user or fix the input; inspect the `.tex` only if the token or
  layout question remains.
- A user-supplied custom `.tex` may be read when mapping its layout or
  answering a token question. Read only that file.
- Never bulk-read `templates/`, `profiles/`, `scripts/`, or `references/`. Read
  one reference at a time, and search within it when only one section is
  needed.

## Requirements

Check these before running any script. Do not assume this machine's paths.

1. **Python 3.8+** with standard library only. No pip packages are needed.
   Run scripts from this skill's folder (the one containing this `SKILL.md`):
   `python scripts/compute.py ...`.
2. **LaTeX engine** is required by both `render.py` and `calc.py` to compile
   the certificate and calculation sheet `.tex` files directly to PDF.
   Tectonic is primary; XeLaTeX (TeX Live) is the fallback when Tectonic is
   missing or its compile fails. Scripts resolve `TECTONIC`, then `tectonic`
   on `PATH`, then `~/.local/bin/tectonic`; for the fallback they resolve
   `XELATEX`, then `xelatex` on `PATH`, then `~/.local/bin/xelatex`. Install
   Tectonic (tested with 0.17.0) and/or XeLaTeX from TeX Live. Tectonic's
   first compile downloads and caches its bundle from
   `relay.fullyjustified.net`, so it needs internet access once unless
   cached; XeLaTeX uses local TeX Live packages. Set `KALIBRASI_LATEX` to
   `auto` (default: Tectonic then XeLaTeX), `tectonic`, or `xelatex` to force
   one engine. On the XeLaTeX fallback, the temporary compile copy drops
   pdfLaTeX-only preamble packages (`inputenc`, `fontenc`, `lmodern`,
   `helvet`) and compiles twice. If no engine is found or both fail, the
   script exits with the LaTeX error and no PDF is delivered; stop and ask
   the user to fix the engine or template. No DOCX, officecli, Microsoft
   Word, or LibreOffice stage is used by either PDF path.
3. **PDF QA** uses poppler utilities (`pdfinfo`, `pdftotext`, `pdffonts`,
   `pdfimages`, `pdftoppm`); on Linux install them with
   `sudo apt install poppler-utils`.
4. **Standards database (optional)**: step 2 uses the `supabase-lab` MCP server,
   project `data_standar_lab` (or the lab's Recall System). The Python scripts
   do not query it directly; the agent reads it during input collection. If the
   MCP server or database is unavailable, ask the user to paste the standard
   data and correction table; never invent corrections or CMC.
5. **Templates**: `assets/base_template.tex` is bundled as a complete LaTeX
   document for `general`. A custom user template must also be a complete LaTeX
   `.tex` file; DOCX templates are rejected. Multi-section and row-block
   templates use the marker syntax in `references/placeholders.md`.
   Production templates live in the registry (`templates/<id>/template.tex`,
   `template.lock.json`) and are managed with
   `scripts/template.py` (`list`, `show`, `new`, `check`, `preview`, `sync`);
   an unregistered, unlocked, or changed template is rejected at render time
   unless `KALIBRASI_TEMPLATE_DEV=1` or `KALIBRASI_DEV=1` (development only).
6. **Release/profile governance**: core `general` runtime files (including TXT
   parser and template registry scripts) are protected by `release.lock.json`;
   run `python scripts/release_lock.py --approver "<name>"` after tests and
   human review. Profiles must be checked, human-reviewed, and locked
   (`profile_lock.py`). Templates have their own separate
   `template.lock.json` per template; approve with
   `python scripts/template.py sync <id> --approver "<name>"` after review.
   `compute.py`/`render.py`/`calc.py` reject unlocked or modified core files
   unless `KALIBRASI_DEV=1` (development only); `compute.py` rejects unlocked
   profiles unless `KALIBRASI_PROFILE_DEV=1`; `render.py`/`preflight.py` reject
   unapproved templates unless `KALIBRASI_TEMPLATE_DEV=1` or `KALIBRASI_DEV=1`
   (development only). Calculation sheet footers print skill version/commit,
   core release lock hash/approver, and profile version/lock stamp.

## Hard rules

1. Never extrapolate a correction. A reading outside the certificate range is
   a blocked point. Ask the user: continue without that point, or stop.
2. An expired standard certificate stops the whole report. "Expired" means
   `data_standard.due` is earlier than the calibration date. Also enforce
   `list_standard.allowed = 'Y'`.
3. Uncertainty components come from the user. Do not add a component the user
   did not list. Ask when a value, distribution, or sensitivity coefficient is
   unclear.
4. Report `U` with 2 significant figures. Instrument and standard readings use
   their own resolution. Deviation/correction uses the finer of the two.
5. If the computed `U` is smaller than the CMC for that IK and setpoint, report
   the CMC. If no CMC exists, report the computed `U` and write no CMC note.
   When unit conversion is active, CMC does not apply: the CMC scope is defined
   for the original unit and does not cover the converted quantity. Report the
   computed `U` and add a warning; never apply the CMC floor.
6. Environment temperature and humidity are separate budgets: repeatability,
   certificate, resolution. They are reported as mean ± U and never added to
   the calibration `u_c`.
7. Conformity is optional. Ask first. Without it, the report must not contain
   PASS/FAIL. With simple acceptance, PASS if `|result| <= tolerance`. With a
   guard band (`mode: "guardband"`), PASS if `|result| <= tolerance - w`, FAIL
   if `|result| > tolerance + w`, otherwise INDETERMINATE. `w` must be numeric
   `guard` supplied by the user; a free-text `rule_text` is printed, never
   executed. All points must PASS for an overall PASS. `% of reading` is
   unsupported; ask the user for clarification.
8. Follow the user's template. Fill only the placeholders that exist in it.
   No field is mandatory. A custom template must be a complete LaTeX `.tex`
   document; DOCX, PDF, or image templates are rejected, so ask for a `.tex`
   file. Do not claim pixel-perfect layout from a PDF.
9. Never deliver a report when `result.ok` is false.
10. The certificate report shows the final `U` only, never the component
    budget. The component budget belongs to the separate calculation sheet
    generated in step 7.
11. Unit conversion is explicit, never silent. `conversion` in the input is
    `{"from": "mA", "to": "V", "factor": 500}` for `1 mA = 500 V`, meaning
    `uut_value = std_value * factor`. Standard reading + standard correction
    stay in the standard unit and the corrected total is converted to the UUT
    unit. Standard-domain uncertainty `ui` values stay in the standard unit;
    their effective sensitivity coefficient becomes
    `c = c_template * factor` (for example `1 * 500 = 500 V/mA`). Never scale
    both `ui` and `c` by the factor. A template's `c = 1` is valid only when
    standard and UUT units are the same; with conversion, recompute `c`.
    The report displays every value in the UUT unit. No `conversion` block
    means both sides use the same unit. With conversion, the CMC floor is
    disabled (rule 5).
12. Drift formulas may be evaluated only with these symbols: `RDG` = mean
    standard reading at that setpoint, `Range` = maximum standard setpoint
    used for the calibration (or `standard.range` when supplied), numbers,
    `+ - * / ^`, parentheses, and postfix `%` where `N% = N/100` (so `0.007%`
    is `0.00007`, not `0.07`). Evaluate in the standard unit before conversion.
    Any other symbol or an invalid formula is a blocker; ask the user.
13. Ask the user when an input is anomalous instead of guessing. Examples:
    resolution written as a percentage such as `2%` (not a numeric resolution
    in the UUT unit), unit mismatch without conversion, or missing numeric
    data needed by a listed component. `compute.py` reports these as blockers.
    Ask only for the missing value, not for the component list the user
    already attached. Do not re-ask anything present in the template or the
    database.
14. Result mode defaults to `deviation` when no report example is supplied.
    Follow the example only when one is given. An uncertainty model (for
    example `CIUUT = (Ical + Ccal) - Iuut`) defines the uncertainty budget; it
    does not change the report result column or set `result_mode`.
15. Tolerance can be fixed (`conformity.tolerance`) or per setpoint
    (`conformity.tolerance_percent`, with `tolerance_basis: "setpoint"`).
    Example: `5% of setpoint` gives 0 at 0, ±12.5 at 250, ±25 at 500.
16. Reading counts are independent per side. Either the standard or the UUT
    may have 1, 2, 3, or more readings at a setpoint; neither side is assumed
    to be the repeated one. Average the readings on each side separately.
    The standard mean is corrected in the standard unit and converted to the
    UUT unit; the UUT mean is never corrected. Result = UUT mean - corrected
    standard mean. For a repeatability component, use
    `std_repeatability` when the standard has repeats and the UUT has one
    reading; use `uut_repeatability` when the UUT has repeats and the standard
    has one reading; if both sides have repeats and the template does not say
    which, ask. A source that needs repeatability from a side with only one
    reading is a blocker.
17. A multi-section report is all-or-nothing. If any section is blocked, the
    certificate is blocked. Do not issue a partial certificate with one
    function missing.
18. Accreditation logo rule: a point is in scope when it has CMC coverage
    (`cmc`/cakupan range; conversion active means out of scope). Show the logo
    only when in-scope points are strictly more than 50% of total setpoints
    across the whole report. Templates place the logo with the `{{LOGO}}`
    placeholder; the renderer resolves the file from `assets/`
    (`assets/logo_iso17025.png` by default; override with `logo_file` or
    `lab.logo_file`, width via `logo_width`, default `4.2cm`) and copies it
    into the compile working directory. If <=50%, `{{LOGO}}` expands to empty
    and no rows are marked. If shown and some points are out of scope, prepend
    `* ` to those rows' setpoint values (`* 40` via `R#_SP`, `S#_R#_SP`) and
    add the scope footnote. Templates must use `{{LOGO}}`; direct
    `\includegraphics` of a logo is not auto-hidden. Never modify the user's
    template layout; the template is user input.
19. Compact TXT input is one report PDF per `[T]` block; `[S]` blocks are
    functions/ranges of the same tool and `[G]` blocks are optional batches.
    Follow the strict order and inheritance rules in
    `references/txt-format.md`; unknown keys are rejected with the source line.
    The TXT parser only translates to internal JSON; compute/render stay the
    single path. Never silently map `% of reading` tolerance to a fixed or
    setpoint tolerance — the parser rejects it and asks for clarification.
20. A production template must be registered and locked, and pass
    `template.py check` (tokens/markers, core + profile registry, compile,
    leftover tokens, LaTeX errors, missing glyphs, overfull boxes). `template.py preview` output is a marked `PREVIEW / DRAFT - NOT A
    CERTIFICATE`; never deliver a preview as a certificate.
21. Reference and procedure document codes are resolved to their current
    revision when possible. When the user gives a code such as `IK-T002`
    (`uut.referensi`/`ref:`, or `lab.procedure`/`prosedur:`) without a
    revision, query `list_ik` in step 2 for `no_ik` and `revisi`, then write
    `IK-T002 Rev 3` into the input so every report and calculation output
    shows it. Append only for one unambiguous row with a non-empty `revisi`.
    Keep a user-supplied revision verbatim; if it differs from the database,
    tell the user instead of silently changing it. If the lookup fails or is
    ambiguous, keep the code as given and never invent a revision.

## Workflow

### 1. Collect the input

Ask for, or extract from the user's message:

- Instrument: identifier (`nomet`/`id`), name (`nama`), brand (`merek`), range,
  setpoint, serial number (`sn`), type (`tipe`), resolution (`resolusi`),
  reference (`referensi`), address (`alamat`), customer (`pelanggan`), date
  received (`tanggal_terima`), calibration date (`tanggal_kalibrasi`),
  technician (`teknisi`), approver, instrument's own certificate number
  (`no_cer`, optional).
- Report certificate number (`cert_no`, optional): the number printed on the
  certificate being created. The user supplies it; never derive it from the
  instrument or a standard. Leave it empty until the user gives one.
- Standard(s): nomet and role (`standard` or `environment`), standard unit
  (for example `mA`), and optional `range` when a drift formula needs it. A
  thermohygro used only to record room conditions is `environment`, not a
  correction standard.
- Calibration readings per setpoint: UUT readings (UUT unit) and standard
  readings (standard unit). Counts do not need to match: standard 3 + UUT 1
  and standard 1 + UUT 3 are both valid; mean each side separately.
- Sections: ask whether one certificate covers one function or several. A
  multimeter, calibrator, or multi-channel logger needs one section per
  function. Each section has its own label, quantity, unit, resolution,
  points, components, CMC, conformity, and result mode. Common instrument
  metadata and environment stay shared.
- Conversion: when standard and UUT use different units, get the explicit
  mapping (`from`, `to`, `factor`). Example: `1 mA = 500 V` means
  `{"from": "mA", "to": "V", "factor": 500}`. If absent, units must match.
- Uncertainty components: name, type A/B, distribution, value, divisor or
  sensitivity coefficient, degrees of freedom. Do not invent them.
  If the user attaches an uncertainty template (for example `UNCER
  IK-E006.docx`), read its component table and use those rows as the
  component list: name, type, distribution, `c`, and dof are already given.
  Do not ask the user to repeat the component list. Convert each row into a
  component source using the attached data: repeatability from the readings
  that have repeats (standard or UUT), resolution from UUT resolution,
  calibrator from the standard certificate (`cert_U`, `cert_k`), drift from
  the standard `drift` formula. The numeric `ui` column in the template is
  blank because the skill computes it. Treat the template `c` as the
  original-domain coefficient: if conversion is active, a standard-domain
  component gets `c_effective = c_template * factor`; do not change a
  UUT-domain `c`. Ask only for a value that is truly
  absent or ambiguous (for example the UUT resolution when the written value
  is a typo like `2%`, or repeatability when both UUT and standard have
  multiple readings and the template does not say which one).
- Environment readings: temperature and humidity, with the thermohygro
  resolution and certificate U/k. Skip when not measured.
- Conformity: `enabled`? `mode` (`simple` or `guardband`)? fixed `tolerance`
  or `tolerance_percent` with `tolerance_basis: "setpoint"`? numeric `guard`
  for guardband? `rule_text`? `% of reading` is unsupported.
- Result mode: `deviation` or `correction`, taken from the report example.
  No example: use the base template and `deviation`.
- Template: base, a registered template id from `template.py list`, or a
  LaTeX `.tex` path. DOCX templates are rejected. Before matching any template
  the user names, run `python scripts/template.py list` to see all available
  templates and their `id`, `profile`, and `variant`. Match the user's query
  against that list; only use an id that appears there. If the query is
  ambiguous or matches nothing, show the list and ask. Never match from
  hardcoded names in this file. No example: base.
- Anomalies: if a value looks wrong (for example resolution `2%`), ask the
  user and wait. Do not guess or silently drop it.

Ask only about what is missing or ambiguous. Do not re-ask answered items.

### 2. Query the standards database

Use the `supabase-lab` MCP server, project `data_standar_lab`
(`qgswtzqylsgomjjlwoci`).

```sql
select nomet, nama, no_cer, due, traceable
from data_standard
where nomet in ('71355', '919892');

select nomet, nama, no_cer, due, traceable, allowed
from list_standard
where nomet in ('71355', '919892');

select besaran, urut, setpoin, koreksi, unce, resolusi, drift
from koreksi
where nomet = 71355
order by besaran, setpoin;

select besaran, koreksi
from koreksi
where nomet = 71355
  and (besaran ilike '%Uniformity%' or besaran ilike '%Stability%');

select no_ik, judul, revisi
from list_ik
order by no_ik;

select ik, setpoin, uncer, base
from cakupan
where ik like 'IK-T006%'
order by ik, setpoin;
```

Notes:

- `koreksi.besaran` includes the nomet and the measured quantity, e.g.
  `71355. Chill Oil Bath Thamson TV12LT-Deg C`. Pick the row group that matches
  the calibration quantity, not humidity or stability.
- `koreksi.drift` is sometimes a text formula such as
  `(0.015%*RDG+(0.005%*Range))` or `(0.004+(0.007%*RDG))`. Use rule 12:
  `RDG` is the standard mean reading at that setpoint and `Range` is the
  maximum standard setpoint used for the calibration. `0.007%` = `0.00007`.
  Put the formula in `standard.drift`; add `standard.range` if the lab uses a
  specific standard range instead of the maximum calibration setpoint. Any
  other symbol or ambiguous unit is a blocker; ask the user.
- Keep all standard-domain input values in one unit: `points[].std`,
  `corrections[].setpoint`, `corrections[].koreksi`, `cert_U`, `drift`, and
  `resolusi`. For example, if the standard readings are in mA, convert
  `koreksi` rows from the database A values to mA before writing the input.
- `cakupan.base` may differ from the UUT unit. When `conversion` is active,
  do not use `cakupan` CMC at all: the converted calibration is outside the
  CMC scope. Leave `cmc` empty and let `compute.py` warn. When there is no
  conversion, CMC and setpoints must use the same UUT unit.
- `koreksi_field` holds per-channel field data (`channel`, `index`, `setpoin`,
  `koreksi`, `unce`, `resolusi`). If it has rows for the standard and the
  calibration is on site, ask which channel/index applies.
- `cakupan` stores CMC as boundary pairs. Pair rows in order: row 1 = lower
  bound, row 2 = upper bound, same `uncer`. `base` is the unit. Match the exact
  IK label to the instrument's input type (for example
  `IK-T006 (TC Type J)`), not every row returned by `like 'IK-T006%'`. Ignore
  `IK-T006 (Other)` with `uncer = 0` unless the lab confirms it applies. On an
  overlapping boundary, use the higher CMC.
- Reference/procedure revision: for a document code supplied as
  `uut.referensi` (`ref:`/`referensi:`) or `lab.procedure`
  (`prosedur:`/`procedure:`) without a revision, look up `list_ik` by `no_ik`
  (base code, ignoring any suffix such as `(TC Type J)`) and read `revisi`.
  Write the resolved text back into the input before compute/render; for
  example `IK-T002` with `revisi = 3` becomes `IK-T002 Rev 3`. Require a
  single unambiguous row; if the user already supplied a revision, keep it
  and report any mismatch instead of overwriting it. If not found or the
  database is unavailable, leave the text unchanged; never invent a revision.

### 3. Gate the standards

Before computing:

- `due >= tanggal_kalibrasi`, otherwise stop and tell the user which standard
  expired and when.
- `allowed = 'Y'`, otherwise stop.
- For every setpoint, the standard reading must fall inside the certificate
  points of every `standard` role. If a point is outside, stop that point and
  ask: continue without it or stop the report. Do not clamp, do not
  extrapolate.

### 4. Write the input JSON (or compact TXT input)

Preferred compact input: write one `.txt` file in the strict `[G]/[T]/[S]`
format from `references/txt-format.md` (one `[T]` = one report PDF; use the
table or `points:` JSON per section), then translate it:

```bash
python scripts/txt_input.py input.txt --out-dir work/inputs
```

This writes one internal input JSON per `[T]` into `work/inputs/` and prints
the tool manifest JSON (with `input_json` and `output_stem`) to stdout. It
keeps the existing compute/preflight/render/calc path. `--check` only
validates and prints the manifest without writing files. Check `profile`
(default `general`) and use `presentation: <variant>` for profile variants.
For the compact TXT input format, follow `references/txt-format.md`.
If the user already supplies JSON, use it directly.

Use the schema in `references/input-schema.md`. Keep user values verbatim.
Resolve reference/procedure document codes with `list_ik.revisi` before
writing the input (rule 21): `IK-T002` becomes `IK-T002 Rev 3`. Keep the
user's text unchanged when no unambiguous revision is found or the user
already supplied one.
Set `options.skip_blocked_points` only after the user agrees to continue
without a blocked point.

### 5. Compute

Run commands from this skill's folder (the folder containing this `SKILL.md`).
Use absolute paths for input, result, and output files.

```bash
python scripts/compute.py input.json -o result.json
```

If `ok` is false, show `blockers` to the user and stop. If `true`, continue.
The script applies linear interpolation (or nearest-point lookup when
`correction_method` is `nearest`) in the standard unit, explicit unit
conversion to the UUT unit, drift formulas, deviation/correction, GUM
combination, Welch–Satterthwaite, CMC floor, environment budgets, per-point
tolerance, and conformity.

### 6. Preflight template placeholders (early gate)

Before rendering or building the calculation sheet, check the user's LaTeX
`.tex` template against the result:

```bash
python scripts/preflight.py --input input.json --result result.json \
  --template "path/template.tex"
```

Omit `--template` to check `assets/base_template.tex`. Add `--section <id>`
when rendering one section with unprefixed tokens.

- Exit code 0 (`ok: true`): continue to render.
- Exit code 2 (`ok: false`): stop. Show `missing[]` to the user and ask for the
  missing information first (the `hint` says which input field/token is
  needed), or ask them to fix/remove unknown placeholders in the template.
  Do not render first and clean up leftover tokens at the end.
- Unknown tokens (`issue: unknown_token`) are placeholders the core and active
  profile do not produce. Missing values (`issue: missing_value`, value `-` or
  `N/A`) mean the template asks for information the input does not supply yet
  (for example `CERT_NO`, `SUHU`, `BARO`, `ADDITIONAL_REFERENCE`). A generated
  `N/A` or `-` fallback is still missing; an `N/A` or `-` typed explicitly in
  the input is treated as supplied and passes preflight.
- Rows that will be auto-trimmed are ignored (extra `R#` rows beyond the point
  count, and extra profile row-group rows such as `SEC_4` beyond the display
  count). Slot tokens such as `S2`/`U2` beyond the actual reading count are not
  treated as missing.
- The base template is caught early for multi-section input (`template_capability`).
- When the input JSON came from TXT (`_txt` provenance), each missing entry
  carries `txt_hint` naming the TXT metadata key or data-table column to add.
  If compute is blocked, the blocked payload includes `hints[]` with a
  `txt_hint` per blocker. Fix the TXT and re-parse/re-compute instead of
  guessing.
- `preflight.py`, like `render.py`, verifies the template gate. A production
  template must be a registered and locked registry template (or the built-in
  base for one `general` section); unregistered/changed templates need
  `KALIBRASI_TEMPLATE_DEV=1` during development.

### 7. Render PDF

`--out` is the PDF path (must end in `.pdf`). Tectonic compiles the filled
`.tex` template directly, with XeLaTeX as fallback when Tectonic is missing or
fails; there is no DOCX template or officecli stage. Only the PDF is delivered.

Base template (neutral, follows the common two-page layout):

```bash
python scripts/render.py --input input.json --result result.json \
  --out "Laporan_<nomet>_<YYYYMMDD>.pdf"
```

Custom template:

```bash
python scripts/render.py --input input.json --result result.json \
  --template "path/template.tex" --out "Laporan_<nomet>_<YYYYMMDD>.pdf"
```

Multi-section report: use a custom LaTeX `.tex` template with each repeated
block wrapped in `[[SECTION_BEGIN]]` / `[[SECTION_END]]` (one block for
certificate rows, one for raw-data rows if needed). The renderer copies every
block once per section, fills `S1_`, `S2_`, ... tokens, trims unused rows,
and inserts `\clearpage` before each section clone after the first. The base
template holds one section and is rejected for multi-section input.

```bash
python scripts/render.py --input input.json --result result.json \
  --template "template-multifungsi.tex" --out "Laporan_<nomet>_<YYYYMMDD>.pdf"
```

Render one section with the normal template tokens:

```bash
python scripts/render.py --input input.json --result result.json \
  --section dcv --out "Laporan_<nomet>_<YYYYMMDD>_dcv.pdf"
```

`render.py` compiles the filled `.tex` with Tectonic, falling back to XeLaTeX
when Tectonic is missing or fails (`KALIBRASI_LATEX` overrides the engine).
It verifies the template
registry gate first: in production use a locked registry template (`--template
<id>` or `--template templates/<id>/template.tex`) or `base` for single-section
`general`; unknown or modified templates are rejected unless development mode
(`KALIBRASI_TEMPLATE_DEV=1`/`KALIBRASI_DEV=1`) is set. Without `--template`,
render/preflight pick the input `template:` key, else the profile manifest
`templates.variants[presentation]` / `templates.default` (`base` for
`general`). If TeX compilation fails, it exits with the LaTeX error and no PDF
is delivered; do not deliver a fallback file as if it were the report.

### 8. Build the calculation sheet

Two user-facing deliverables, both PDF:

1. `Laporan_<nomet>_<YYYYMMDD>.pdf` - certificate report.
2. `Laporan_<nomet>_<YYYYMMDD>_perhitungan.pdf` - internal calculation and
   traceability sheet, not a certificate.

```bash
python scripts/calc.py --input input.json --result result.json \
  --out "Laporan_<nomet>_<YYYYMMDD>_perhitungan.pdf"
```

The calculation sheet contains four sections: instrument information, raw
readings, result calculation (correction/deviation), and uncertainty
calculation. It shows the component budget, the effective sensitivity
coefficient, `u_c`, `nu_eff`, `k`, `U` computed, CMC, and `U` report. It is a
calculation evidence sheet only: no tolerance, no PASS/FAIL, no conformity
status. The summary table's Conversion Factor column shows the conversion
factor when `conversion` is active, else `-`. With a multi-section input it
writes one block per section in the same document. It is built as LaTeX and
compiled with Tectonic (XeLaTeX fallback; no DOCX or officecli stage).

Use English labels in the calculation sheet; it is an internal document for
review. Never deliver it when `result.ok` is false.

### 9. QA before delivery

QA runs on the final PDFs. Both the certificate and the calculation sheet are
compiled directly from `.tex`, primarily by Tectonic with XeLaTeX fallback;
no DOCX or officecli artifact exists to validate or inspect. Use cheap text/metadata checks first. Render a page to
PNG only
when layout is new/changed, a check flags an issue, or a visual spot-check is
genuinely needed; screenshots cost vision tokens.

1. Read the `render.py` JSON: `leftover_tokens` must be empty; review
   `warnings` (row overflow, truncated raw slots, missing markers). `preflight.py`
   must already have passed. Confirm `pdf` matches the requested output path.
2. Run `pdfinfo "<out>.pdf"` and check page count and size are sane.
3. Run `pdftotext -layout "<out>.pdf" -` and check content: names, dates,
   standard list, result-mode label, PASS/FAIL only when requested,
   multi-section blocks, and the logo scope. Check the render JSON `logo` field:
   when `result.accreditation.show_logo` is false `{{LOGO}}` was empty
   (`logo_hidden: true`); when true and `out_of_scope_points` > 0, those
   setpoint rows must show `*`; if `logo_token` is true and `logo_found` is
   false, the asset was missing from `assets/`. Use `pdfimages -list
   "<out>.pdf"` when logo presence needs confirmation.
4. For a custom template compare extracted text against the user's layout;
   leftover `{{...}}` tokens are reported by the renderer and must be resolved
   with the user. For a multi-section report check every section block: label,
   unit, rows, result, and PASS/FAIL; a missing block leaves `S#_` tokens
   behind.
5. Compare three random rows from the extracted text against `result.json`
   (STD, corrected STD, result, U). Do not trust the template to round.
6. Calculation sheet: run `pdfinfo` and `pdftotext -layout` on
   `"<out>_perhitungan.pdf"`; verify raw readings, correction arithmetic,
   `c_template` vs effective `c`, `U`, CMC note, version stamp footer, and the
   four sections. Run `pdffonts` on both PDFs to confirm fonts are embedded.
7. Only if needed, render the specific suspect page with
   `pdftoppm -f <page> -l <page> -png -r 110 "<out>.pdf" page` and read the
   image. Never default to screenshotting every page of both PDFs.
8. Report the certificate PDF path and the calculation PDF path only.

## Template registry

Production certificate templates are managed by `scripts/template.py`. The
built-in `assets/base_template.tex` is still used at runtime as `base`: it is
the default template for single-section `general` reports and is protected by
`release.lock.json`. Do not remove it when registry templates live under
`templates/`. Registry layout:

```text
templates/<id>/template.tex
templates/<id>/template.lock.json
```

The template header comment `% kalibrasi-template: id=<id> profile=<profile>
variant=<variant>` records ownership fallback; the lock records the profile,
variant, template SHA-256, token list, checker version/`checked_by` tool,
date, and human approver. Template locks are
separate from `profile.lock.json` and `release.lock.json`.

```bash
python scripts/template.py list [--profile <profile>]
python scripts/template.py show <id|path>
python scripts/template.py new <id> --profile <profile> [--variant <variant>] \
  [--from <path>] [--blank] [--force]
python scripts/template.py check <id|path> [--profile <profile>] [--no-compile]
python scripts/template.py preview <id|path> [--profile <profile>] [--force]
python scripts/template.py preview --profile <profile> | --all
python scripts/template.py sync <id> [<id>...] [--profile <profile> | --all] \
  [--approver "<Human Name>"] [--date YYYY-MM-DD] [--note "..."] [--no-compile]
```

- `new` copies a profile template from `profiles/<profile>/templates/`
  (matching `--variant` when possible), else the base template for `general`
  or a generated profile starter; `--blank` creates a minimal document;
  `--from` copies an existing `.tex`. It never locks.
- `check` validates tokens and markers against the core + profile registry,
  compiles the sample data, rejects leftover tokens, LaTeX errors, missing
  glyphs, and overfull boxes, and reports hash/token list/checker version/
  approver lock state. Exit code 0 = pass, 1 = fail, 2 = usage/setup error. JSON output is
  always printed.
- `preview` renders the sample data with a visible
  `PREVIEW / DRAFT - NOT A CERTIFICATE` banner into
  `cache/preview/<id>/<template+data hash>/preview.pdf` and `preview.png`
  (plus `preview-N.png` for later pages). Cached results are reused unless
  `--force`; never deliver a preview as a certificate.
- `sync` runs the check and writes `template.lock.json` only when
  `--approver "<human name>"` is supplied. Without an approver it never locks;
  it only warns when a re-lock is needed. **Never invent or reuse an approver
  name**: ask a human to approve, then run sync with their name.
- Runtime gate: `render.py` and `preflight.py` call
  `template_registry.verify_template` for the template and active profile.
  Unregistered, unlocked, changed, or wrong-profile templates are rejected in
  production. Development bypass: `KALIBRASI_TEMPLATE_DEV=1` (or
  `KALIBRASI_DEV=1`), which must not be used to issue reports.
- Template selection when `--template` is omitted: use the input `template:`
  key if set, else the profile manifest `templates.variants[presentation]`
  or `templates.default` (for `general`, default is `base`). Override only
  with a template registered/locked for the active profile.
- Template names change as templates are added or locked. Run
  `python scripts/template.py list` to get the current set (`id`, `profile`,
  `variant`, lock status) and match the user's request against that output
  instead of a remembered list. To inspect a template's tokens or markers, run
  `python scripts/template.py show <id>` instead of opening
  `templates/<id>/template.tex`.
- Release order: bump `VERSION`, run tests, obtain human approval, run
  `python scripts/template.py sync <ids> --approver "<human>"` to re-lock
  templates with the new checker version, lock profiles if changed
  (`profile_lock.py`), then `python scripts/release_lock.py --approver
  "<human>"`.

## Input schema

Full example: `references/input-schema.md`. Minimum shape:

```json
{
  "uut": {"nomet": "919974", "nama": "THERMOMETER", "merek": "WIKA",
          "range": "0 - 160 deg C", "sn": "1915301952", "tipe": "EN13190",
          "resolusi": 0.1, "pelanggan": "PT ...", "alamat": "DM-ST",
          "tanggal_terima": "2026-11-20", "tanggal_kalibrasi": "2026-11-20",
          "teknisi": "...", "approver": "..."},
  "standards": [
    {"nomet": "71355", "nama": "Chill Oil Bath", "role": "standard",
     "due": "2027-05-07", "allowed": "Y", "resolusi": 0.01,
     "cert_U": 2.7, "cert_k": 2, "drift": 0.01,
     "uniformity": 0.74, "stability": 0.09,
     "corrections": [{"setpoint": -20, "koreksi": -0.22},
                     {"setpoint": 30, "koreksi": 1.0},
                     {"setpoint": 80, "koreksi": 1.27}]}
  ],
  "points": [
    {"setpoint": 10, "uut": [10], "std": [6.59, 6.6, 6.8]}
  ],
  "components": [
    {"name": "Resolution UUT", "type": "B", "distribution": "rectangular",
     "source": "uut_resolution", "c": 1}
  ],
  "cmc": [{"lo": 0, "hi": 600, "u": 0.37}],
  "environment": {
    "temperature": {"readings": [23.1, 23.2, 23.1], "resolusi": 0.01,
                    "cert_U": 1.234, "cert_k": 2, "unit": "deg C"},
    "humidity": {"readings": [55, 56, 55], "resolusi": 0.1,
                 "cert_U": 3.8, "cert_k": 2, "unit": "%RH"}
  },
  "conformity": {"enabled": true, "mode": "simple", "tolerance": 1.0},
  "result_mode": "deviation"
}
```

Add `"conversion": {"from": "mA", "to": "V", "factor": 500}` when the
standard unit differs from the UUT unit. For tolerance as a percentage of each
setpoint, replace `tolerance` with `"tolerance_percent": 5,
"tolerance_basis": "setpoint"`. Guard band uses `"mode": "guardband"` with a
numeric `"guard"`; `% of reading` is unsupported.
Readings, corrected standard, deviation/correction, uncertainty, and tolerance
use the UUT unit in the report; result JSON keeps raw standard-unit values
under `*_raw`. With conversion, omit `cmc`: CMC does not apply.

Component sources: `uut_repeatability`, `std_repeatability`,
`uut_resolution`, `std_cert`, `std_resolution`, `std_drift`,
`std_uniformity`, `std_stability`, `fixed`. `std_*` sources stay in the
standard unit; their `c` is multiplied by `conversion.factor`, so `c * ui`
is in the UUT unit. `uut_*` sources stay in the UUT unit with `c` unchanged.
For `fixed`, `domain: "std"` also gets `c * factor`; `domain: "uut"` does not.
Use `nomet` inside a component to point at a specific standard when more than
one is present. If the user gives a numeric value, pass `value`; if they give
a half-width and distribution, pass `divisor` or let the distribution map to
`sqrt(3)`, `sqrt(6)`, or `k`.

For a multi-function certificate, replace the top-level `points`, `components`,
`cmc`, `conformity`, `result_mode`, `unit`, and `resolusi` with `sections`:

```json
{
  "uut": {"nomet": "MM-1", "nama": "Digital Multimeter"},
  "standards": [],
  "cert_no": "KAL-2026-001",
  "sections": [
    {"id": "dcv", "label": "DC Voltage", "quantity": "Voltage", "unit": "V",
     "resolusi": 0.01, "points": [], "components": [], "cmc": []},
    {"id": "dca", "label": "DC Current", "quantity": "Current", "unit": "A",
     "resolusi": 0.0001, "points": [], "components": []}
  ]
}
```

Top-level values become defaults; a section overrides them. An explicit
`null` or `[]` in a section also overrides, so a section can drop a shared
conversion or component list. A flat input without `sections` still works and
is treated as one section. Example: `examples/input.multisection.json`.

## Base template contract

`assets/base_template.tex` is a complete neutral LaTeX document: no letterhead,
no logo, two pages. Page 1 = certificate-style results. Page 2 = raw data
record. Its tables use `[[ROWS_BEGIN]] ... [[ROWS_END]]` blocks so the single
`R1` row expands to one row per point (max 10).

Placeholders:

- Scalars: `{{NOMET}}`, `{{NAMA}}`, `{{MEREK}}`, `{{RANGE}}`, `{{SETPOINT}}`,
  `{{SN}}`, `{{TIPE}}`, `{{RESOLUSI}}`, `{{REFERENSI}}`, `{{ALAMAT}}`,
  `{{PELANGGAN}}`, `{{TGL_TERIMA}}`, `{{TGL_KAL}}`, `{{TEKNISI}}`,
  `{{APPROVER}}`, `{{LOKASI}}`, `{{SUHU}}`, `{{RH}}`, `{{BARO}}`, `{{GRAV}}`,
  `{{SUHU_RAW}}`, `{{SUHU_MEAN}}`, `{{SUHU_U}}`, `{{RH_RAW}}`, `{{RH_MEAN}}`,
  `{{RH_U}}`, `{{BESARAN}}`, `{{INPUT_TYPE}}`, `{{UNIT}}`, `{{RESULT_LABEL}}`,
  `{{INSTRUMEN}}` (all standards), `{{INSTRUMEN_KOREKSI}}`,
  `{{INSTRUMEN_ENV}}`, `{{ADDITIONAL_REFERENCE}}`, `{{PROSEDUR}}`,
  `{{TOLERANSI}}`, `{{CONFORMITY}}`,
  `{{RULE}}`, `{{FOOTNOTE}}`, `{{DOC_NO}}`, `{{STD_LIST}}`,
  `{{CERT_NO}}`, `{{NO_CERT}}`, `{{UUT_NO_CERT}}`, `{{STD_NO_CERT}}`.
  `{{CERT_NO}}` (alias `{{NO_CERT}}`) is the report certificate number from
  top-level `cert_no`, supplied by the user and never derived.
  `{{UUT_NO_CERT}}` is the instrument's own certificate, and
  `{{STD_NO_CERT}}` the comma-joined standard certificate numbers. The base
  info table shows `Certificate No.`; `Std. Certificate` stays available for
  custom templates.
- Rows 1..10: `{{R1_NO}}`, `{{R1_SP}}`, `{{R1_STD}}`, `{{R1_UUT}}`,
  `{{R1_CORR}}`, `{{R1_CSTD}}`, `{{R1_RES}}`, `{{R1_UNC}}`,
  `{{R1_RESO}}`, then R2..R10.
  Optional per-row tolerance token: `{{R1_TOL}}` .. `{{R10_TOL}}`.
- Raw readings, rows 1..10, slots 1..10: `{{R1_S1}}`..`{{R1_S10}}` are
  standard readings (displayed in the UUT unit); `{{R1_U1}}`..`{{R1_U10}}`
  are UUT readings. `{{R1_STD_RAW}}` and `{{R1_UUT_RAW}}` are comma-joined
  lists for a single cell. Slots beyond the number of readings render `-`.
  The base raw-data table uses `{{R1_UUT_RAW}}` for the `Alat` column and
  `{{R1_S1}}`..`{{R1_S3}}` for the standard columns. More than 3 standard
  readings are truncated in the base layout; the renderer warns and points to
  `{{R1_STD_RAW}}` or extra `S` slots.
- Flexible raw tokens, rows 1..10: `{{R1_RAW1}}`..`{{R1_RAW10}}`,
  `{{R1_RAW_SIDE}}`, `{{R1_RAW_COUNT}}`, `{{R1_RAW_MEAN}}`, `{{R1_RAW_UNIT}}`.
  They follow the side that repeats that job: UUT when the UUT has repeats,
  standard when the standard has repeats, UUT when both repeat (with a
  warning). Values are displayed in the UUT unit. Use these when a template has
  one "Readings" column and the repeated side changes between jobs.
  If a template has raw tokens but no UUT raw token for a row with multiple
  UUT readings (or no standard raw token for multiple standard readings), the
  renderer reports a warning that those repeat readings are only shown as a
  mean; ask the user to add the missing token/column or accept the mean.
  When the slot count is smaller than the reading count, the extra readings
  are not shown and the renderer warns.
- Full token reference with examples: `references/placeholders.md`.

No placeholder is mandatory. The renderer fills whatever tokens the user's
`.tex` contains and leaves the rest of the LaTeX layout untouched. Fields absent
from the template stay absent; do not add rows, columns, or sections the user
did not design. A token the skill cannot fill is left in the PDF as literal
text (`\texttt`-escaped) and reported as a warning; ask the user for the value
or tell them to remove the token. Unused data rows are removed automatically:
a table row whose `R#` tokens all point past the section's point count is
deleted, so a 10-row table works for fewer points. Row blocks
(`[[ROWS_BEGIN]] ... [[ROWS_END]]`) generate exactly the needed rows and are
more reliable for multi-line LaTeX tables. If the template has fewer row
placeholders than points, the renderer warns instead of adding rows. A `.tex`
with no placeholders is compiled as-is (comments are stripped by the renderer
before parsing); say so instead of inventing fields.

## Reference

`references/input-schema.md` has every field, the component sources, the
arithmetic, and the error messages. `references/txt-format.md` documents the
compact `[G]/[T]/[S]` TXT input format, aliases, tables, tolerance rules,
provenance hints, and legacy upgrade.
`references/placeholders.md` lists every template token with examples.
`references/profile-contract.md` defines how to build or extend a profile
(`profiles/<name>/profile.json` with defaults, token registry, `templates`
binding + optional `hooks.py`), including TXT input shape, registry template
registration/preview, and the human lock workflow, with `profiles/time` as the
worked example. Validate a profile with
`python scripts/profile_check.py <name>` and templates with
`python scripts/template.py check <id>`.
