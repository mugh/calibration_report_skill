---
name: laporan-kalibrasi
description: Build a calibration report (laporan/sertifikat kalibrasi) as PDF, plus a calculation/traceability PDF, from instrument data, standard certificate data in the supabase-lab database, calibration readings, user-supplied uncertainty components, environment readings, and a report example. Computes correction by linear interpolation, deviation/correction, GUM uncertainty, CMC floor, environment uncertainty, and optional conformity. Use when the user says "buat laporan kalibrasi", "bikin sertifikat kalibrasi", "hitung ketidakpastian kalibrasi", "deviasi/koreksi", "report kalibrasi", or supplies calibration readings plus a report template.
---

# Calibration Report (`laporan-kalibrasi`)

The user supplies the instrument, readings, uncertainty components, environment
data and (optionally) a report template, usually as a compact TXT file. The
database supplies standard-certificate corrections and CMC. The scripts in this
skill do all arithmetic and build both PDFs. Never compute or round by hand.

## How to work (read first)

- This file is the complete operating manual. Open a reference only at the step
  that names it. Scripts, templates, profiles, locks and tests are runtime
  assets: run them, do not read them.
- The path is fixed: `txt_input.py` -> `compute.py` -> `preflight.py` ->
  `render.py` -> `calc.py`. Each script prints JSON that says what to fix.
- Data work is yours, and it happens inside the input TXT. Mapping database rows
  to `std:`, `cmc:` and `env_*` keys, converting units, pairing CMC rows, and
  turning the user's uncertainty table into `components:` are all done by
  writing the values into the TXT, then re-running the pipeline. Do not create
  `.py` helper scripts or intermediate converters.
- While producing a report, never edit, patch or bypass anything in `scripts/`,
  `templates/`, `profiles/`, `assets/` or any `*.lock.json`, and never set
  `KALIBRASI_*` environment variables. (Building or changing templates,
  profiles or skill code is a separate task: see "Maintenance tasks" below.)
- If a script fails, a lock or template gate rejects something, or a blocker
  remains that the user's data cannot resolve: stop, show the script's JSON
  output, and ask the user. Do not read script source to find a workaround.
- Run commands from this skill's folder with absolute paths for inputs and
  outputs (`python scripts/compute.py ...`; `python3` if `python` is missing).

## Requirements

1. Python 3.8+ (standard library only).
2. A LaTeX engine for `render.py` and `calc.py`: Tectonic first, XeLaTeX as
   fallback (automatic). If neither exists or compilation fails, no PDF is
   delivered: tell the user the engine is missing or show the LaTeX error.
3. poppler utilities (`pdfinfo`, `pdftotext`, `pdffonts`) for QA.
4. Standards database: the `supabase-lab` MCP server (project `data_standar_lab`).
   If that tool is not available, do not look for alternatives: ask the user to
   paste the standard data (certificate points, `cert_U`/`k`, drift, uniformity,
   stability, due date) and the CMC table. Never invent corrections or CMC.

## Non-negotiables (full text and numbering: `references/rules.md`)

- Never extrapolate a correction; a point outside the certificate range is
  blocked (rule 1). An expired or not-allowed standard stops the report (2).
- Uncertainty components come from the user; add none of your own. If a value,
  distribution, divisor or sensitivity coefficient is unclear, ask (3, 13).
- `U` has 2 significant figures; CMC floor only without unit conversion (4, 5).
- Environment temperature/humidity are separate budgets, never added to `u_c` (6).
- Conformity is optional; ask first. Without it, no PASS/FAIL anywhere (7).
- The certificate shows final `U` only; the budget lives in the calculation
  sheet (10). Unit conversion is explicit, never silent (11).
- Never deliver anything when `result.ok` is false (9). A multi-section report
  is all-or-nothing (17).
- A TXT `[T]` is one report; follow `references/txt-format.md` when writing TXT
  keys (19). Never fill a template field the user did not design (8).

## Workflow

### 1. Collect and read the user's input

The user's TXT normally holds only field data: instrument metadata, readings
(`sp inst std1 std2 ...`), environment readings, tolerance, references, dates,
people. It usually does not hold standard certificate data, CMC, environment
instrument resolution/certificate U, or uncertainty components. Those come from
step 2 and from the user's uncertainty document.

Ask only about what is missing or ambiguous, never what is already supplied:

- Sections: one function per certificate, or several? (one `[S]` each)
- Unit conversion between standard and UUT, if the units differ.
- Conformity: yes or no; simple or guard band; fixed or `% of setpoint` tolerance.
- Result mode `deviation` or `correction` (default `deviation` without a report example).
- Template: base by default. If the user names one, run
  `python scripts/template.py list` and match against that output only.
- Anything preflight (step 5) reports as missing for the chosen template. The
  template decides which fields are needed (for example `cert_no`, `prosedur`);
  do not ask for fields the template does not contain.
- Anomalies (resolution written as `2%`, unit mismatch, missing readings): ask and wait.

**Uncertainty components.** The user supplies them in their own format (table,
formulas, a lab document). Use exactly that list, nothing added or dropped,
except entries the user's own note excludes for this setup. Map each row by its
formula, not by its name or by the reference code, to a `source`:

| User's formula | `source` | Notes |
|---|---|---|
| stddev/sqrt(n) from UUT readings | `uut_repeatability` | needs 2+ UUT readings |
| stddev/sqrt(n) from standard readings | `std_repeatability` | needs 2+ standard readings |
| (Res/2)/sqrt(3) of the UUT | `uut_resolution` | |
| (Res/2)/sqrt(3) of the standard | `std_resolution` | |
| U/k from the standard certificate | `std_cert` | add `nomet` if >1 standard |
| drift/sqrt(3) | `std_drift` | numeric or formula (rule 12) |
| uniformity/sqrt(3) | `std_uniformity` | |
| stability/sqrt(3) | `std_stability` | |
| any other value | `fixed` + `value` + `divisor` or `distribution` + `domain` | value must come from the user |

Each component carries `name`, `type` (A/B), `distribution`, `c` (the user's
sensitivity coefficient) and `nomet` for `std_*` when more than one standard is
present. Ask the user instead of guessing when a row has a value that depends on
the setpoint, a degrees-of-freedom rule other than infinite or n-1, a divisor
that differs from the table, an unclear type or distribution, or repeats on both
sides without saying which one is the repeatability (rule 16). With unit
conversion, the compute script multiplies a standard-domain component's `c` by
the factor (rule 11); write the user's original `c`.

### 2. Query the standards database

Read `references/standards-db.md` for the queries and the rules for reading the
rows (correction groups, drift formulas, unit alignment, CMC boundary pairs,
reference revisions). Then write the results into the TXT:

- `std:` JSON with `nomet`, `nama`, `role`, `due`, `allowed`, `resolusi`,
  `cert_U`, `cert_k`, `drift`, `uniformity`, `stability`, `corrections`.
- `env_alat:` (or `env_std:`) JSON for the thermohygro, with `role: environment`,
  `due`, `allowed`; and `env_t_res`, `env_t_cert_u`, `env_t_cert_k`,
  `env_rh_res`, `env_rh_cert_u`, `env_rh_cert_k` for its resolution and certificate U.
- `cmc:` as `[{"lo": ..., "hi": ..., "u": ...}]`; omit when there is none or when
  unit conversion is active.
- Resolve document codes (`ref:`, `prosedur:`) to `CODE Rev N` as described in
  rule 21 when the database has one unambiguous revision.

Gate the standards before computing: `due >= calibration date`,
`allowed = 'Y'`, and every setpoint inside the certificate range. Otherwise stop
and tell the user which standard or point failed.

### 3. Translate TXT to JSON

```bash
python scripts/txt_input.py /abs/path/input.txt --out-dir /abs/path/work/inputs
```

This writes one input JSON per `[T]` and prints a manifest (`input_json`,
`output_stem`). Steps 4 to 7 run once per tool in the manifest. A parse error
names the TXT line: fix that line. `references/txt-format.md` has all keys.
If the user already supplied JSON, use it directly (`references/input-schema.md`).

### 4. Compute

```bash
python scripts/compute.py /abs/path/work/inputs/<id>.json -o /abs/path/work/<id>.result.json
```

`ok: false`: show `blockers` (each has a TXT hint) and fix the TXT with data the
user or database gave you, or ask. Do not continue until `ok` is true.

### 5. Preflight the template

```bash
python scripts/preflight.py --input <id>.json --result <id>.result.json [--template <id-or-path>]
```

Exit 0: continue. Exit 2: `missing[]` lists template tokens the input does not
fill; each has a hint. Ask the user for those values (or for the unknown token
to be removed from their template), add them to the TXT, and redo steps 3 to 5.

### 6. Render the certificate

```bash
python scripts/render.py --input <id>.json --result <id>.result.json \
  [--template <id-or-path>] --out "Laporan_<nomet>_<YYYYMMDD>.pdf"
```

Use the manifest's `output_stem` for names. `--out` must end in `.pdf`.
Multi-section: a template with `[[SECTION_BEGIN]]/[[SECTION_END]]` blocks
(`references/placeholders.md`); the base template takes one section. A custom
template must be a registered, locked `.tex`; if the gate rejects it, tell the
user (do not bypass). A previewed or failed render is never a certificate.

### 7. Calculation sheet

```bash
python scripts/calc.py --input <id>.json --result <id>.result.json \
  --out "Laporan_<nomet>_<YYYYMMDD>_perhitungan.pdf"
```

Internal evidence sheet (English labels): instrument, raw readings, correction,
uncertainty budget. No tolerance and no PASS/FAIL.

### 8. QA, then deliver

Cheap text checks first; render a page to PNG only when something looks wrong.

1. `render.py` JSON: `leftover_tokens` empty; read `warnings`; `pdf` is the requested path.
2. `pdfinfo` on both PDFs: page count sane. `pdffonts`: fonts embedded.
3. `pdftotext -layout` on the certificate: names, dates, standard list, result
   label, PASS/FAIL only if conformity was requested, every section present,
   logo/scope (`*` rows) as `render.py` reports it.
4. Compare three random rows against `result.json` (standard, corrected
   standard, result, `U`). Do not trust the template to round.
5. Calculation sheet: raw readings, correction arithmetic, `c`, `U`, CMC note,
   version footer, four sections.
6. Report the two PDF paths only: certificate and `_perhitungan.pdf`.

## Maintenance tasks (only when the user asks for them)

Producing a report never needs this section. When the user asks to build or
change a template, a profile, or the skill itself, read only what the task needs:

| Task | Read | Run |
|---|---|---|
| See or match available templates | nothing | `template.py list [--profile <p>]`, `show <id>` |
| Write or edit a LaTeX template | `references/placeholders.md`, the one `.tex` being edited, `references/maintainer.md` | `template.py new`, `check`, `preview`, then `sync <id> --approver "<human>"` |
| Diagnose a template check, preview or render failure | the JSON output first; the `.tex` only if the error names a line, token or marker | |
| Build or change a profile | `references/profile-contract.md`, the specific `profiles/<name>/` files | `profile_check.py <name>`, then a human locks it (`profile_lock.py`) |
| Change skill code | `references/maintainer.md` and only the affected script | tests live in the development repository, not in this package |

Rules for these tasks: editing `templates/` and `profiles/` is allowed here, and
the development flags in `references/maintainer.md` may be used for development
only, never to issue a report. Never invent or reuse an approver name: a human
approves, then you run `sync`, `profile_lock.py` or `release_lock.py` with that
name. `template.py preview` is marked `PREVIEW / DRAFT` and is never delivered
as a certificate.

## References (open only when the step says so)

| File | Use |
|---|---|
| `references/standards-db.md` | step 2: queries, reading rows, gate details |
| `references/txt-format.md` | writing or fixing TXT keys, tolerance forms, sections |
| `references/worked-example.md` | one complete job from user TXT to PDFs |
| `references/rules.md` | full text of rules 1 to 21 |
| `references/input-schema.md` | JSON fields, only when the user supplies JSON |
| `references/placeholders.md` | template tokens, only for template questions |
| `references/profile-contract.md`, `references/maintainer.md` | building or locking profiles/templates; never needed for a report |
