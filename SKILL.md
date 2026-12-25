---
name: calibration-report-skill
description: Build a calibration certificate PDF plus a calculation/traceability PDF from instrument data, standards data, readings, user-supplied uncertainty components, environment readings, and a report template. Computes correction by certificate interpolation, deviation/correction, GUM uncertainty, CMC floor, environment uncertainty, and optional conformity. Use when the user asks to create or calculate a calibration report, uncertainty budget, deviation/correction, or supplies calibration readings plus a report template.
---

# Calibration Report Skill (`calibration-report-skill`)

All skill content, canonical terms, and script messages are English. The user
may write input terms in their own language; the user's optional
`user/local_naming.txt` (or `--local-naming` / a file beside the TXT) maps those
terms to the canonical English registry in `terms/core.json`. There is no
bundled alias default. The user supplies
instrument, readings, uncertainty components, environment data, and optionally
a template, usually as a compact TXT file. The scripts do all arithmetic and
produce both PDFs. Never compute or round by hand.

## How to work (read first)

- The pipeline is `run.py data.txt` (parse -> compute -> preflight -> render ->
  calc), or the individual scripts in that order. Each script prints JSON that
  says what to fix.
- Data work happens inside the input TXT. Map database rows to canonical keys
  (`standards:`, `cmc:`, `env_temperature:`, ...), convert units, pair CMC rows,
  and write the user's uncertainty rows into `components:` as canonical fields.
  Do not create helper Python scripts or intermediate converters.
- Uncertainty components come from the user's document exactly as written:
  `name`, `type`, `value`, `divisor`, `c`, `dof`, optional `domain` and
  `standard`. Follow the user's document; do not correct their method. Ask only
  when a field is missing, ambiguous, or cannot be mapped. If data is complete,
  compute without asking for confirmation.
- User terms: if `run.py --convert` (or `txt_input.py --convert`) reports
  unknown terms, ask the user what each term means, add the confirmed alias to
  `user/local_naming.txt` (or the user's own local naming file), and rerun. Do not
  guess silently.
- While producing a report, never edit, patch, or bypass anything in `scripts/`,
  `terms/`, or any locked template/profile file (`*.lock.json`), and
  never set `KALIBRASI_*` environment variables. Building or changing templates,
  profiles, local naming, or skill code is a separate maintenance task; user
  configuration lives in `user/`.
- If a script fails, a lock/template gate rejects something, or a blocker
  remains that the user's data cannot resolve: stop, show the JSON output, and
  ask the user. Do not read script source for a workaround.
- Run commands from the skill folder with absolute paths for inputs and outputs.

## Requirements

1. Python 3.8+ (standard library only).
2. A LaTeX engine for `render.py` and `calc.py`: Tectonic first, XeLaTeX as
   fallback (automatic). If neither exists or compilation fails, no PDF is
   delivered: tell the user the engine is missing or show the LaTeX error.
3. poppler utilities (`pdfinfo`, `pdftotext`, `pdffonts`) for QA.
4. Standards data source: configured by the user in `user/standards_source.md`
   (manual values, export file, MCP server, or read-only SQL). The skill does
   not require any specific database or MCP. If no source is configured, run
   onboarding (`references/onboarding.md`) or ask the user for the data. Never
   invent corrections, CMC, or due dates.

## Non-negotiables (full text: `references/rules.md`)

- Never extrapolate a correction; a point outside the certificate range is
  blocked (rule 1). An expired standard (or missing/invalid calibration date) stops
  the report (2).
- Uncertainty components come from the user; add none of your own and do not
  replace their divisor, sensitivity coefficient, or degrees of freedom (3, 13).
- `U` has 2 significant figures; CMC floor only without unit conversion (4, 5).
- Environment temperature/humidity are separate budgets, never added to `u_c` (6).
- Conformity is optional; ask first. Without it, no PASS/FAIL anywhere (7).
- The certificate shows final `U` only; the budget lives in the calculation
  sheet (10). Unit conversion is explicit, never silent (11).
- Never deliver anything when `result.ok` is false (9). A multi-section report
  is all-or-nothing (17).
- A TXT `[T]` is one report; follow `references/txt-format.md` for canonical
  terms (19). Never fill a template field the user did not design (8).

## Workflow

### 0. First-time setup (onboarding)

Read `user/standards_source.md` if it exists. If it is missing or still
`status: draft`, run `references/onboarding.md`: choose the user's standards
source (`manual`, `file`, `mcp`, or `sql`), map its fields to the canonical
contract, dry-run one job, and save `status: configured`. The same onboarding
can create `user/local_naming.txt` from a sample TXT, create a general template
in `user/templates/` (no template ships with the skill), and create a profile
in `user/profiles/` only if the method or raw data differs from general. Later
sessions reuse these files without asking again.

### 1. Collect input and resolve user terms

User terms are resolved only from the user's local naming:
`user/local_naming.txt` (loaded automatically when present), then an optional
`local_naming.txt` beside the TXT or passed with `--local-naming` (which adds
to/overrides it). There is no bundled alias default: without these files only
canonical English terms are accepted. If a term is not recognized, ask the user
and add it to `user/local_naming.txt` (see onboarding/writing-local-naming).

```bash
python scripts/run.py data.txt --convert --out data.canonical.txt
```

The convert report lists every unknown term with its line. Ask the user only
about unknown or ambiguous terms, update the local naming file, and repeat until
`ok` is true. The original TXT is never modified. Write the canonical data to a
copy and work from that copy.

Ask only about what is missing or ambiguous:

- Sections: one function per report, or several (`[S]` each)?
- Unit conversion between standard and UUT when units differ.
- Conformity: yes/no; simple or guard band; tolerance expression.
- Result mode `deviation` or `correction` (default `deviation` if the report
  example does not say otherwise).
- Template: profile default or user template in `user/templates/`; the general
  route requires an explicit `template: <id>` (or `--template <id>`). If the user
  names one, match `python scripts/template.py list`; if none exists yet, run
  onboarding / `references/writing-template.md`.
- Anything preflight reports as missing. The template decides which fields are
  needed; do not ask for fields the template does not contain.
- Anomalies (resolution written as `2%`, unit mismatch, missing readings): ask.

**Uncertainty components.** The user supplies them in their own format (table,
formulas, lab document). Use exactly that list, nothing added or dropped except
entries the user's own note excludes. Each component uses canonical fields:

```json
{"name": "Drift Thermocouple", "type": "B",
 "value": "std.drift", "divisor": "k", "c": 1, "dof": "inf",
 "standard": "TC-01"}
```

| Field | Content |
|---|---|
| `name` | Free label shown in the budget. |
| `type` | `A` or `B`. |
| `value` | Number or expression from the user's document. |
| `divisor` | Number or expression from the user's document. |
| `c` | User's sensitivity coefficient (number or expression). |
| `dof` | Number, expression, or `inf`. |
| `domain` | `uut` or `std`; required when unit conversion is active. `std` gets `c = c_template * factor`. |
| `standard` | Standard `asset_id` when the expression refers to `std.*` and several standards exist. |

Expressions are written as in the user's document using the safe evaluator:
numbers, `+ - * / ^`, parentheses, postfix `%` (`5% = 0.05`), implicit
multiplication (`0.5(100/R)^2`), functions `sqrt`, `abs`, `stdev`, `mean`, `n`,
and names `setpoint`, `reading` (mean standard reading), `range` (standard
range), `uut.resolution`, `uut.mean`, `uut.readings`, `uut.stdev`, `std.cert_u`,
`std.cert_k`, `std.resolution`, `std.drift`, `std.uniformity`, `std.stability`,
`std.readings`, `std.mean`, `std.stdev`. The symbol `n` alone is the UUT reading
count.

If an expression uses a symbol that is not available and cannot be derived from
the input or standards database, the script blocks and names the symbol. Ask the
user for that value and write the answer into the component exactly as the user
declares it. There is no `variables` key and no default divisor or sensitivity.

**Units.** The report/UUT unit is the user's UUT unit (input `unit`); the
engine never rewrites UUT readings or the report unit. `conversion` maps only
the standard side into the UUT unit and its `to` must equal `unit`. It supports
both instrument ratios across dimensions (e.g. 10 mV = 1000 A ->
`{"from":"mV","to":"A","factor":100}`) and same-dimension unit conversions with
an optional offset (e.g. `deg C` to `deg F` factor 1.8 offset 32; offset applies
to absolute readings only, not corrections/uncertainty). Keep all standard-domain
data (readings, correction points, `cert_u`, `resolution`, `drift`,
`uniformity`, `stability`) in one standard unit; sum corrections in that unit,
then convert the corrected total. With conversion active, component `domain`
(`uut`/`std`) is required and must match `std.*`/`uut.*` references. Tolerance
and `ERROR_PERCENT` are in the UUT unit. Ask when units are ambiguous; never
convert silently.

**Tolerance and conformity.** The core `conformity` object is
`{enabled, tolerance, mode, guard, rule_text}`. `tolerance` and `guard` are
numbers or expressions using the shared percent-basis names `standard`
(corrected standard / true value), `setpoint` (nominal), and `uut` (UUT mean):

```json
{"enabled": true, "tolerance": "5% * setpoint", "mode": "simple",
 "guard": "0", "rule_text": ""}
```

One tolerance rule may use only one percent basis. A per-point `tolerance`
overrides only the limit and keeps the section basis. The single percent
placeholder `ERROR_PERCENT` is `|deviation| / basis * 100` (always positive),
where the basis comes from the tolerance rule and defaults to `standard` when
the tolerance is absolute or conformity is off.

### 2. Get standards data

Use the configured source in `user/standards_source.md` (connection and column
mapping). Read `references/standards-data.md` for the canonical datasets, gates,
and reading rules (correction groups, drift formulas, unit alignment, CMC
boundary pairs, reference revisions) and `references/standards-sources.md` for
source types and mapping. Fetch fresh data per job; do not rely on a stale
cached copy. Write results into the canonical TXT:

- `standards:` JSON list with `asset_id`, `name`, `role`, `unit`, `range`,
  `certificate_number`, `due_date`, `traceability`, `resolution`,
  `cert_u`, `cert_k`, `drift`, `uniformity`, `stability`, `corrections: [{"setpoint": ..., "correction": ...}]`.
- `environment_instruments:` JSON for the thermohygro (`role: environment`,
  `due_date`, ...), and `env_temperature_resolution`,
  `env_temperature_cert_u`, `env_temperature_cert_k`,
  `env_humidity_resolution`, `env_humidity_cert_u`, `env_humidity_cert_k`.
- `cmc:` as `[{"lo": ..., "hi": ..., "u": ...}]`; omit when there is none or
  when unit conversion is active.
- Resolve document codes (`reference:`, `procedure:`) to `CODE Rev N` as
  described in rule 21 when the database has one unambiguous revision.

Standards gates (`due_date` present and valid, `calibration_date` present and
valid, `due_date >= calibration_date`, setpoint inside
certificate range) are enforced in core for every profile. Otherwise stop and
tell the user which standard or point failed.

### 3. Run the pipeline

```bash
python scripts/run.py data.canonical.txt --out-dir /abs/path/out
```

This parses TXT into `work/inputs/`, computes, preflights the template, renders
the certificate, and builds the calculation sheet for each `[T]`. It prints a
JSON summary with `input_json`, `result_json`, `certificate_pdf`, and
`calculation_pdf` per report. Intermediate JSON stays in `work/` for
traceability.

If running individual scripts:

```bash
python scripts/txt_input.py input.txt --out-dir work/inputs
python scripts/compute.py work/inputs/<id>.json -o work/<id>.result.json
python scripts/preflight.py --input <id>.json --result <id>.result.json [--template <id-or-path>]
python scripts/render.py --input <id>.json --result <id>.result.json [--template <id-or-path>] --out "Report_<asset_id>_<YYYYMMDD>.pdf"
python scripts/calc.py --input <id>.json --result <id>.result.json --out "Report_<asset_id>_<YYYYMMDD>_calculation.pdf"
```

- `compute.py` `ok: false`: show `blockers` (they carry hints) and fix the TXT
  with data from the user/database, or ask. Do not continue until `ok` is true.
- `preflight.py` exit 2: `missing[]` lists tokens the input does not fill; ask
  the user for those values or remove the unknown token from their template.
- A custom template must be a registered, locked `.tex`; if the gate rejects it,
  tell the user (do not bypass). A previewed or failed render is never a
  certificate.

### 4. QA, then deliver

1. `run.py` / `render.py` JSON: `leftover_tokens` empty; read `warnings`.
2. `pdfinfo` on both PDFs: page count sane. `pdffonts`: fonts embedded.
3. `pdftotext -layout` on the certificate: names, dates, standard list, result
   label, PASS/FAIL only if conformity was requested, every section present,
   logo/scope (`*` rows) as reported.
4. Compare three random rows against `result.json` (standard, corrected
   standard, result, `U`). Do not trust the template to round.
5. Calculation sheet: raw readings, correction arithmetic, `c`, `U`, CMC note,
   version footer, four sections.
6. Report the two PDF paths only: certificate and `_calculation.pdf`.

## Maintenance tasks (only when the user asks)

Producing a report never needs this section. When the user asks to build or
change a canonical term, template, profile, or skill code:

| Task | Read | Run |
|---|---|---|
| See available templates | nothing | `template.py list [--profile <p>]`, `show <id>` |
| Create/update local naming | `references/writing-local-naming.md` | `txt_input.py --convert` / `run.py --convert` |
| Write or edit a LaTeX template | `references/writing-template.md`, `references/placeholders.md`, the `.tex` being edited | `template.py new` (in `user/templates/` or profile folder), `check`, `preview`, then `sync <id> --approver "<human>"` |
| Build or change a profile | `references/writing-profile.md`, `references/profile-contract.md`, the `user/profiles/<name>/` files | `profile_check.py <name>`, then a human runs `profile_lock.py` |
| Configure the user's standards source | `references/onboarding.md`, `references/standards-sources.md`, `references/standards-data.md` | dry-run one job, save `user/standards_source.md` |
| Change skill code | `references/maintainer.md`, `scripts/terms.py`, `terms/core.json` | run the checks in `references/maintainer.md` |

Rules: editing `terms/` and creating/editing templates or profiles under
`user/` belongs to maintenance/onboarding tasks; development flags may be used
for development only, never to issue a report. Never invent or reuse an approver
name: a human approves, then you run `sync`, `profile_lock.py`, or
`release_lock.py` with that name.

Who locks what:
- `release.lock.json` (core engine: scripts, terms/core.json, engine, assets) is
  approved and locked by the **skill maintainer/owner** when core is released.
  Users do not lock or modify the core engine.
- `template.lock.json` and `profile.lock.json` under `user/` are approved and
  locked by the **user / lab's authorized reviewer** for their own templates and
  profiles. The skill maintainer does not approve user templates or profiles.
- `general` has no profile and no profile lock (it is the built-in core engine);
  a template used for the general route is a user template in `user/templates/`
  and is locked by the user/lab like any other template.
`template.py preview` is marked `PREVIEW / DRAFT` and is never delivered as a
certificate.

## References (open only when the step says so)

| File | Use |
|---|---|
| `references/standards-data.md` | step 2: canonical standards data contract, reading rules, gates |
| `references/standards-sources.md` | step 2: choosing/configuring a source (manual/file/MCP/SQL) |
| `references/onboarding.md` | step 0: one-time setup of source and optional local naming |
| `user/README.md`, `user/standards_source.example.md` | user-owned folder, source config template |
| `references/txt-format.md` | writing or fixing canonical TXT keys, tables, sections |
| `references/input-schema.md` | JSON fields for input and result |
| `references/placeholders.md` | template token reference |
| `references/rules.md` | full text of rules 1 to 21 |
| `references/profile-contract.md` | profile boundary and hook contract |
| `references/writing-local-naming.md` | AI runbook: create/update local naming |
| `references/writing-profile.md` | AI runbook: create/update a profile |
| `references/writing-template.md` | AI runbook: create/update a template |
| `references/maintainer.md` | changing skill code, locks, tests |
| `references/worked-example.md` | one complete job from TXT to PDFs |
