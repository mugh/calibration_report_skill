# calibration_report_skill

An **AI agent skill** (OpenCode-compatible skill folder, identified by `SKILL.md`) that produces calibration reports: a certificate PDF plus a calculation/traceability PDF. Inputs are instrument data, readings, standard certificate data, user-supplied uncertainty components, environmental conditions and a report template.

This is not a standalone calculator. It is loaded by an AI agent that follows a fixed division of labour:

- **The agent organizes data.** It reads what the user sends, fills the gaps from the standards database or the user's uncertainty document, and writes everything into one compact TXT input.
- **The scripts calculate and render.** Corrections, GUM uncertainty, CMC floor, optional conformity and PDF generation all run in Python. Nothing is computed or rounded by hand.
- **The agent checks the output.** It runs QA on the PDFs and reports the file paths.
- **Locks decide what may issue a report.** Core scripts, templates and profiles must be locked by a human approver before production use.

## Architecture

![Calibration Report Skill architecture](architecture.svg)

| Layer | Responsibility | Lives in |
|---|---|---|
| Inputs | Field data (TXT), the user's uncertainty components, standard certificate data | user, `supabase-lab` MCP |
| AI agent | Ask what is missing, map and enrich the TXT, stop and ask on anything unresolved | `SKILL.md`, `references/` |
| Python scripts | Parse, compute, gate the template, render the certificate and the calculation sheet | `scripts/`, `assets/`, `templates/`, `profiles/` |
| QA and delivery | Text-level checks on both PDFs, sample rows compared with `result.json` | agent, poppler tools |
| Governance | SHA-256 locks with a human approver for the release, every template and every profile | `release.lock.json`, `template.lock.json`, `profile.lock.json` |

## Report workflow

```mermaid
flowchart TD
    TXT["User TXT: field data"] --> ENRICH
    UNC["User's uncertainty document"] --> ENRICH
    DB["Standards DB (MCP) or pasted data"] --> ENRICH
    ENRICH["Agent: ask what is missing,<br/>enrich the TXT"] --> PARSE
    PARSE["txt_input.py<br/>TXT to JSON per [T]"] --> COMPUTE
    COMPUTE["compute.py<br/>result.json"] -->|"ok = true"| PRE
    COMPUTE -->|"ok = false"| FIX
    PRE["preflight.py"] -->|"exit 0"| RENDER
    PRE -->|"exit 2: missing fields"| FIX
    FIX["Show blockers or missing fields,<br/>ask the user, edit the TXT"] --> PARSE
    RENDER["render.py: certificate PDF"] --> CALC
    CALC["calc.py: calculation PDF"] --> QA
    QA["Agent QA: pdfinfo, pdftotext, pdffonts,<br/>sample rows vs result.json"] --> DONE
    DONE["Deliver the two PDF paths"]
```

1. **Collect.** The agent asks only about what is missing or ambiguous: sections, unit conversion, conformity, result mode, template. It never asks for something the user already supplied.
2. **Enrich the TXT.** Standard certificate data, environment instrument data, CMC and the user's uncertainty components are written into the TXT as structured keys (`std:`, `env_alat:`, `env_t_*`, `env_rh_*`, `components:`, `cmc:`).
3. **Parse.** `txt_input.py` writes one input JSON per `[T]` tool and prints a manifest.
4. **Compute.** `compute.py` writes `result.json`. With `ok: false` the agent shows the blockers and stops.
5. **Preflight.** `preflight.py` checks that every placeholder in the chosen template can be filled. Exit 2 means missing values: ask the user, update the TXT, run again.
6. **Render and calculation sheet.** `render.py` fills the `.tex` template and compiles the certificate. `calc.py` builds the internal evidence sheet.
7. **QA.** Leftover tokens, warnings, page count, fonts, and three sample rows compared against `result.json`.

## Design principles

- **TXT is the user's interface.** Users write a compact, human-friendly TXT. JSON is an internal format produced by `txt_input.py`; JSON input is still accepted when a user already has it.
- **Uncertainty is supplied by the user, never embedded.** The skill ships no component catalogue and does not key off reference codes (`IK-...` or anything else), so any lab's naming and any list of components works. Rows are mapped by formula (table below), and anything that cannot be mapped is a question for the user.
- **The agent does data work inside the TXT.** Mapping database rows, converting units, pairing CMC boundary rows and turning an uncertainty table into `components:` are all done by writing values into the TXT. The agent does not create helper `.py` files.
- **Scripts are run, not read.** Their JSON output says what to fix. A failed script, a rejected lock or an unresolvable blocker ends in "show the JSON and ask the user", not in a workaround.
- **Extend with profiles, not forks.** A new calibration type is a profile (defaults, hooks, tokens, templates) on top of the unchanged core.
- **Locks are the production gate.** An unlocked or modified release, template or profile is rejected at runtime.

## Package layout

The distributed skill package contains everything needed to produce reports and to build templates and profiles. Tests, this README and the diagrams live only in the development repository.

```text
laporan-kalibrasi/                  distribution package
├── SKILL.md                        operating manual (about 230 lines)
├── VERSION
├── release.lock.json
├── assets/
│   ├── base_template.tex
│   └── logo_iso17025.png
├── examples/
│   ├── input.example.json
│   └── input.multisection.json
├── references/                     opened only when a step names them
│   ├── standards-db.md             database queries and how to read the rows
│   ├── txt-format.md               every TXT key, alias and error
│   ├── worked-example.md           one complete job, TXT to two PDFs
│   ├── rules.md                    hard rules 1 to 21 (stable numbering)
│   ├── input-schema.md             JSON fields, when the user supplies JSON
│   ├── placeholders.md             template tokens
│   ├── profile-contract.md         building a profile
│   └── maintainer.md               templates, locks, releases, known issues
├── scripts/
│   ├── txt_input.py  compute.py  preflight.py  render.py  calc.py
│   ├── template.py  template_registry.py
│   ├── profile_check.py  profile_lock.py  release_lock.py
├── templates/                      registered, locked templates
│   ├── general-default/
│   ├── general-report-errornom/
│   ├── general-report-errorpercent/
│   └── time-count_up/
└── profiles/
    └── time/                       reference profile (not locked yet)

development repository only
├── README.md
├── docs/architecture.svg
└── tests/run_tests.py
```

## Features

- **Standard corrections**: linear interpolation (default) or nearest certificate point (`correction_method: "nearest"`); never extrapolates.
- **Deviation or correction** per section (`result_mode`), with explicit unit conversion (`from`, `to`, `factor`). CMC is not applied when conversion is active.
- **GUM uncertainty**: Type A repeatability, user-supplied Type B components, `u_c`, Welch–Satterthwaite, `k`, `U` with 2 significant figures, CMC floor.
- **Separate environment budget** for temperature and humidity, with raw readings, mean and `U`.
- **Tolerance and conformity**: fixed or percent of setpoint; optional simple acceptance or guard band.
- **Multi-section reports** with their own unit, standards, components, CMC, tolerance and result mode per section; all-or-nothing delivery.
- **Flexible readings**: independent reading counts for the UUT and the standard.
- **Templates**: complete LaTeX documents with `{{TOKEN}}` placeholders, `[[SECTION_BEGIN]]` blocks, automatic row trimming and an accreditation logo scope rule (`{{LOGO}}`). Full token list in `references/placeholders.md`.
- **Profiles**: extension layer for a raw input shape, a calculation model or a presentation, with hooks in `hooks.py` (see **Profiles: extending to a unique calibration type**). `time` (stopwatch/timer calibration) is the reference profile.
- **Compact TXT input** with strict `[G]/[T]/[S]` blocks, alias keys, whitespace tables and per-line errors.
- **Version stamp** on the calculation sheet: skill version, git commit when available, release lock hash and approver, profile version and lock.

## Compact TXT input

What the user typically sends is field data only (values below are illustrative):

```text
result_mode: deviation
app: Approver Name
tek: Technician Name
lokasi: Lab Temperature
env_t: 26.79 28.61 28.97
env_rh: 61.4 54.8 52.6
std: 100001
Tol: 10% of setpoint
tgl: 16 Des 2026
trm: 16 Des 2026
ref: IK-XXX

[t]
id: 200001
besaran: Temperature
res: 1
nama: THERMOMETER
merek: BRAND
range: 0-60 DEG C
sn: 123
pelanggan: Customer Name
sp inst std1 std2 std3
20 20 20.1 20.1 20.1
30 30 29.82 29.81 29.82
```

Parsed as is, `compute.py` returns blockers for the missing standard certificate data, environment instrument data and uncertainty components. That is the expected starting point. The agent fills those gaps in the same file (see `references/worked-example.md`) and runs the pipeline again.

- One `[T]` tool is one report PDF. `[G]` batches, `[S]` sections of the same tool.
- Inheritance is `file -> [G] -> [T] -> [S]`, nearest wins. Unknown keys and duplicates fail with the source line.
- Structured values (`std`, `env_alat`, `components`, `cmc`, ...) may span several indented lines.
- Full format: `references/txt-format.md`.

```bash
python scripts/txt_input.py input.txt --out-dir work/inputs
python scripts/txt_input.py input.txt --check
```

## Uncertainty components

The user supplies components in their own format. The agent maps each row by its formula:

| User's formula | `source` | Notes |
|---|---|---|
| stddev/√n of UUT readings | `uut_repeatability` | needs 2+ readings |
| stddev/√n of standard readings | `std_repeatability` | needs 2+ readings |
| (Res/2)/√3 of the UUT | `uut_resolution` | |
| (Res/2)/√3 of the standard | `std_resolution` | |
| U/k from the standard certificate | `std_cert` | add `nomet` with several standards |
| drift/√3 | `std_drift` | numeric or formula |
| uniformity/√3 | `std_uniformity` | |
| stability/√3 | `std_stability` | |
| any other value | `fixed` | value must come from the user |

The agent asks instead of guessing when a row depends on the setpoint, uses a degrees-of-freedom rule other than infinite or n−1, uses a divisor that differs from the table, has an unclear type or distribution, or repeats on both sides without saying which is the repeatability.

## Profiles: extending to a unique calibration type

The `general` engine covers any calibration whose data is "instrument readings versus standard certificate corrections", for any quantity, with unit conversion, several sections and a separate environment budget. A **profile** extends it for an instrument type whose raw data, calculation model or presentation is different, without forking the core. The `time` profile (stopwatch and timer calibration) is the reference implementation.

### Do you need a profile?

| The new calibration differs in | Use | What you write |
|---|---|---|
| Certificate layout only | a new template for `general` | `template.py new <id> --profile general` |
| Defaults only (quantity, unit, correction method, procedure text) | a defaults-only profile, no hooks | `profile.json` and a template |
| Raw input shape (for example start/end times instead of reading lists) | a profile with a `compute` hook | `hooks.py` |
| Calculation model (derived frequency, scaled deviation, relative accuracy) | a profile with a `compute` hook | `hooks.py` |
| Extra tokens, row tables or a custom proof sheet | profile tokens, row groups, a `calc` hook | manifest `tokens`, `hooks.py` |
| A new TXT key, alias or table column | a **core** parser change, not a profile | `txt_input.py`, tests, version bump, new release lock |

### What a profile can and cannot do

A profile can change the raw input shape, the calculation model and the presentation. The core still owns the rest, and `profile_check.py` and the runtime enforce it:

- No bypass of the hard rules: no extrapolation, an expired standard blocks the report, `U` has 2 significant figures.
- **No hardcoded uncertainty components.** They come from the user's `components`, exactly like `general`. A profile may ship sample components as an illustration only; hooks must not add components the user did not supply, and missing components block the report.
- No forked GUM combination or rounding: hooks call `api["combine"]` and `api["round_sig"]`.
- No network, no database, no files outside the profile folder.
- Defaults never overwrite explicit user input.

### How a profile plugs into the pipeline

```mermaid
flowchart LR
    IN["Input (TXT or JSON)<br/>profile: NAME"] --> LOAD["compute.py loads<br/>profiles/NAME/profile.json"]
    LOAD --> GATE{"profile.lock.json<br/>valid?"}
    GATE -->|"no"| STOP["Rejected in production<br/>(KALIBRASI_PROFILE_DEV is for development only)"]
    GATE -->|"yes"| DEF["Merge defaults<br/>under explicit input"]
    DEF --> VAL["hooks.validate()<br/>returns blockers"]
    VAL --> COMP["hooks.compute(data, api, manifest)<br/>or the general engine if no hook"]
    COMP --> RES["result.json: core envelope<br/>+ profile_tokens + profile_row_groups"]
    RES --> REND["render.py<br/>template from manifest templates"]
    RES --> CALC["calc.py<br/>hooks.calc() or generic sheet"]
```

### Anatomy of a profile

```text
profiles/<name>/
├── profile.json              required manifest
├── hooks.py                  optional: validate, compute, calc
├── components.json           optional preset data (free-form)
├── templates/                optional .tex sources copied by `template.py new`
├── tests/input.example.json  sample input used by profile_check and template check/preview
└── notes.md                  formulas, assumptions, limitations, tokens
```

Production templates are registered separately under `templates/<id>/template.tex` with their own `template.lock.json`, and each must be owned by the profile.

**Manifest `profile.json`.** Required: `name` (must match the folder), `version`, `result_schema_version` (currently `1`). Recommended:

| Field | Meaning |
|---|---|
| `description`, `applies_to` | Purpose; instrument types, quantity, raw type |
| `defaults` | Merged under the user's input (for example `quantity`, `unit`, `result_mode`, `correction_method`, `input_type`) |
| `standards` | Required standard functions or roles and their units |
| `presentation` | Named variants with their fields and row groups, plus the default variant |
| `tokens` | Token registry for everything the profile emits; `profile_check` rejects undocumented tokens |
| `templates` | Which registered template is used by default and per presentation variant |
| `hooks` | `{"file": "hooks.py", "functions": ["validate", "compute", "calc"]}` |
| `rules` | Core hard rules plus profile-specific constraints |

A defaults-only profile needs no hooks. This minimal manifest passes `profile_check.py` once its template is registered:

```json
{
  "name": "mytype",
  "version": "0.1.0",
  "result_schema_version": 1,
  "description": "Defaults-only profile: general engine, different defaults and template.",
  "defaults": {"result_mode": "deviation"},
  "presentation": {
    "default": "default",
    "variants": {"default": {"description": "Same layout as general.", "fields": [], "row_groups": []}}
  },
  "templates": {"default": "mytype-main", "variants": {"default": "mytype-main"}},
  "tokens": {"scalars": {}, "row_groups": {}}
}
```

**Hooks.** Plain Python, standard library only:

| Hook | Signature | Role |
|---|---|---|
| `validate` | `validate(data, manifest) -> list[str]` | Blockers before compute: required fields, standard functions, expired certificates, invalid values. Every message names the section, point or standard. |
| `compute` | `compute(data, api, manifest) -> dict` | The full result in the core envelope. Without this hook the profile is defaults-only and the general engine runs. |
| `calc` | `calc(data, result, manifest) -> {"blocks": [...]}` | Optional calculation-sheet content as `heading`, `para` or `table` blocks. Without it, `calc.py` uses the generic four-part sheet. |

```python
def validate(data, manifest):
    blockers = []
    # required fields, standard roles, expiry; name the section, point or standard
    return blockers

def compute(data, api, manifest):
    # api["correction_lookup"], api["combine"], api["round_sig"], ...; never extrapolate
    # return ok, blockers, warnings, sections, points, uut, standards, environment,
    # profile_tokens, profile_row_groups
    ...

def calc(data, result, manifest):
    return {"blocks": [{"type": "heading", "text": "Proof"}, {"type": "para", "text": "..."}]}
```

`api` exposes the core's pure helpers: `as_float`, `round_sig`, `fmt_num`, `mean`, `sample_sd`, `percent_of`, `combine`, `resolve_component`, `find_standard`, `normalize_correction_method`, `correction_lookup`, `decimals_from_resolution`, `env_block`.

**Result contract.** Keep the general envelope so `render.py` and `calc.py` keep working: `ok`, `blockers`, `warnings`, `profile`, `presentation`, `sections[]` (with `points[]`), top-level mirrors of `sections[0]`, and per point the usual keys (`setpoint`, `uut_mean`, `std_mean`, `std_corrected`, `deviation`, `correction`, `result_value`, `components`, `uc`, `nu_eff`, `k`, `U_report_2sf`, ...). Profiles add two things:

- `profile_tokens`: extra template placeholders as formatted strings. Prefix them (`TIME_*`) so they never collide with core tokens.
- `profile_row_groups`: for example `{"SEC_": 3, "MIN_": 3}`. `render.py` deletes template rows whose `{{SEC_n_...}}` tokens are all past the count, so a template can carry spare rows.

**Token registry.** Every emitted token is documented in the manifest:

```json
"tokens": {
  "scalars": {"TIME_F_EFF": "Effective frequency F + counter correction + generator correction, in Hz"},
  "row_groups": {"SEC_": {"factor": 1, "unit": "s", "fields": ["SP", "DEV"], "description": "Seconds table rows"}}
}
```

**Template binding.** Register templates with `template.py new <id> --profile <name> [--variant <v>]`, then bind them:

```json
"templates": {"default": "time-count_up", "variants": {"count_up": "time-count_up"}}
```

Without `--template`, render and preflight pick the input `template:` key, else `templates.variants[presentation]`, else `templates.default` (`base` for `general`). Every referenced template must exist in `templates/<id>/` and be owned by the profile.

### Worked example: the `time` profile

| Aspect | `time` |
|---|---|
| Raw input | per point `{setpoint, frequency, uut: {start, end}, std: {start, end}}`; `uut` and `std` may be lists for repeats |
| Standards | a frequency generator and a counter-timer, each with certificate corrections (`correction_method` defaults to `nearest`) |
| Model | `F_eff = F + C_counter + C_generator`; `C_time = 1/F_eff − 1/F`; `D_std_corr = D_std + C_time`; `Δt = D_uut − D_std_corr`; relative accuracy `= Δt / setpoint duration` |
| Presentation | `count_up` (default: paired second/minute setpoint table) and `timing_accuracy` (compact box, absolute accuracy in s/min = relative accuracy × 60) |
| Tokens | scalars such as `TIME_F_EFF`, `TIME_CORRECTION`, `RELATIVE_ACCURACY_PCT`, `UNCERTAINTY`; row groups `SEC_`, `MIN_`, `HOUR_` driven by `display_setpoints` |
| Template | `time-count_up`, bound through `templates.default` |
| Uncertainty | user-supplied `components` (no hardcoded values) |

Structured raw data travels through the existing generic TXT keys. No profile-specific parser is needed:

```text
profile: time
presentation: count_up
tol: {"value": 1, "unit": "s/min"}

[t]
id: 300001
nama: STOPWATCH
points:
  [
    {"setpoint": 10800, "frequency": 100,
     "uut": {"start": 0.0, "end": 11100.0},
     "std": {"start": 0.0, "end": 10800.0}}
  ]
```

`profiles/time/notes.md` documents the formulas and decisions in full. The profile is an unlocked reference: test it, then lock it before production use.

### Building a new profile, step by step

An AI agent may draft a profile during development only. A production run never edits `profiles/`, and a lock always needs a human approver.

1. **Decide** with the table at the top: many needs are met by a template or a defaults-only profile.
2. **Gather inputs for the agent**: a raw input example, the calculation formulas with units and sign convention, the lab's uncertainty component list (as a sample), the desired layout, and the standard roles the model needs.
3. **Agent drafts** `profiles/<name>/` following `references/profile-contract.md`: manifest, `hooks.py`, `tests/input.example.json` (it should compute `ok: true` and exercise every profile token), `notes.md`, optional `templates/*.tex`.
4. **Register templates**: `template.py new <id> --profile <name>`, edit, `template.py check <id>`, `template.py preview <id>`; then add the ids to `templates` in the manifest.
5. **Validate**: `python scripts/profile_check.py <name>` until it passes. It checks the manifest and schema version, hook functions, every `tests/*.json` through `compute.py`, the token registry, template references (exist and owned by the profile) and the full template check on owned templates. It needs no bypass flag.
6. **Human review**: formulas and sign convention, rounding through core helpers only, every token documented, no hardcoded components, template previews, sample output.
7. **Human approval**: `template.py sync <id> --approver "<name>"` for each template, then `profile_lock.py <name> --approver "<name>"`.
8. **Use it**: `profile: <name>` at file or `[T]` scope in the TXT. `compute.py` rejects an unlocked profile in production.
9. **After locking, never edit runtime files** (`profile.json`, `hooks.py`, `components.json`, `templates/*`). Make a new version, re-check, re-review and re-lock.

To try an unlocked profile or template locally, `KALIBRASI_PROFILE_DEV=1` and `KALIBRASI_TEMPLATE_DEV=1` bypass the production gates. They are for development only and must never be used to issue a report.

If the new calibration needs a TXT key, alias or table column that does not exist, that is a core change: update `scripts/txt_input.py`, the docs and the tests, bump `VERSION`, re-sync the templates and re-lock the release (see **Governance**).

## Governance

Nothing is hardcoded as trusted. Three independent locks, each written only when a human approver name is supplied:

| Lock | Covers | Written by | Checked by |
|---|---|---|---|
| `release.lock.json` | `VERSION` and SHA-256 of core runtime files (`compute`, `render`, `calc`, `preflight`, `txt_input`, `template`, `template_registry`, base template, logo) | `release_lock.py --approver "<name>"` | `compute`, `render`, `calc` |
| `templates/<id>/template.lock.json` | template hash, tokens, markers, checker version | `template.py sync <id> --approver "<name>"` | `render`, `preflight` |
| `profiles/<name>/profile.lock.json` | `profile.json`, `hooks.py`, `components.json`, `templates/*` | `profile_lock.py <name> --approver "<name>"` | `compute` |

- An approver is always a human. The agent never invents or reuses a name.
- Development bypasses exist for testing only: `KALIBRASI_DEV=1`, `KALIBRASI_TEMPLATE_DEV=1`, `KALIBRASI_PROFILE_DEV=1`. Never use them to issue a report.
- **Template locks store `checker_version`, which equals `VERSION`.** Bumping `VERSION` makes every template lock stale: run `template.py sync --all --approver "<name>"` before `release_lock.py`. A fix that leaves `VERSION` unchanged keeps existing template locks valid.
- The `time` profile is an unlocked reference example. Test it, then lock it before production use.

## Building templates and profiles

Only when the user asks. Producing a report never needs this section.

**Template.** A complete LaTeX `.tex` document with `{{TOKEN}}` placeholders (DOCX, PDF and image templates are rejected). There is no mandatory token gate: a template with only the tokens it needs works, and preflight checks exactly the tokens the template contains.

```bash
python scripts/template.py list [--profile <profile>]
python scripts/template.py show <id|path>
python scripts/template.py new <id> --profile <profile> [--variant <v>] [--from path] [--blank]
python scripts/template.py check <id|path> [--no-compile]
python scripts/template.py preview <id|path> [--force]
python scripts/template.py sync <id> --approver "<human name>"
```

`preview` renders sample data with a visible `PREVIEW / DRAFT - NOT A CERTIFICATE` banner and caches the result under `cache/preview/`. A preview is never a certificate. Template selection without `--template`: the input `template:` key, else the profile's `templates.variants[presentation]` or `templates.default` (`base` for `general`).

**Profile.** Profiles have their own section: **Profiles: extending to a unique calibration type** (when you need one, the manifest and hook contract, the `time` worked example, and the build, review and lock steps). The full contract is `references/profile-contract.md`.

## Requirements and installation

1. **Python 3.8+**, standard library only.
2. **LaTeX engine** for `render.py` and `calc.py`. Tectonic is primary, XeLaTeX (TeX Live) is the automatic fallback. Engine lookup: `TECTONIC` / `tectonic` on `PATH` / `~/.local/bin/tectonic`, then `XELATEX` / `xelatex`. Force one with `KALIBRASI_LATEX=auto|tectonic|xelatex`. Tested with Tectonic 0.17.0. Tectonic downloads and caches its TeX bundle on first use, so it needs internet access once; XeLaTeX uses local TeX Live packages. If neither engine works, no PDF is delivered.
3. **poppler utilities** (`pdfinfo`, `pdftotext`, `pdffonts`) for QA.
4. **Standards database** (optional): the `supabase-lab` MCP server. The scripts never query it. Without it, the agent asks the user to paste the standard data and the CMC table.

Copy the package into the agent's skills directory (OpenCode example: `~/.config/opencode/skills/laporan-kalibrasi/`) or clone the repository:

```bash
git clone https://github.com/mugh/calibration_report_skill.git calibration_report_skill
tectonic --version     # primary engine
xelatex --version      # optional fallback
python scripts/profile_check.py time
```

## Usage

Run from the skill folder (the one containing `SKILL.md`). Steps 2 to 5 repeat for every tool in the manifest.

```bash
# 1. TXT to JSON (one file per [T])
python scripts/txt_input.py input.txt --out-dir work/inputs

# 2. Compute (ok: false means blockers; stop and ask)
python scripts/compute.py work/inputs/<id>.json -o work/<id>.result.json

# 3. Preflight (exit 2 means missing template values; ask, update the TXT, repeat from 1)
python scripts/preflight.py --input work/inputs/<id>.json --result work/<id>.result.json [--template <id|path>]

# 4. Certificate
python scripts/render.py --input work/inputs/<id>.json --result work/<id>.result.json \
  [--template <id|path>] --out "Laporan_<nomet>_<YYYYMMDD>.pdf"

# 5. Calculation sheet
python scripts/calc.py --input work/inputs/<id>.json --result work/<id>.result.json \
  --out "Laporan_<nomet>_<YYYYMMDD>_perhitungan.pdf"
```

The calculation sheet is internal evidence, not a certificate, and carries no PASS/FAIL conclusion. Certificate placeholders and multi-section markers are documented in `references/placeholders.md`.

## Hard rules

Full text and numbering in `references/rules.md`.

- Never extrapolate; a reading outside the certificate range is a blocker.
- An expired or not-allowed standard stops the whole report.
- Uncertainty components come from the user; none are added by a profile or the agent.
- `U` is reported with 2 significant figures.
- The environment budget is separate from the calibration `u_c`.
- Conformity is optional; without it no PASS/FAIL appears anywhere.
- A multi-section report is all-or-nothing.
- Nothing is delivered when `result.ok` is false.
- Profiles cannot bypass core hard rules.

## Testing and release (development repository)

```bash
python tests/run_tests.py          # 28 tests; 2 are skipped without Tectonic
```

Release order after touching core files: tests, human review, then `release_lock.py --approver "<name>"`. If `VERSION` changed, re-sync the templates first (see **Governance**). Commit `release.lock.json` together with the core files.

## What changed in this revision

- **Leaner agent instructions.** `SKILL.md` went from 787 to about 230 lines. Hard rules, database queries and maintainer notes moved to `references/` with the original numbering kept, so existing rule citations still resolve.
- **One input path.** The user supplies TXT; JSON is produced by `txt_input.py`. The agent enriches the TXT instead of hand-writing JSON.
- **Stop-and-ask policy.** If a script fails, a lock rejects something or a blocker cannot be resolved from the user's data, the agent shows the JSON output and asks. It does not write helper scripts, read script source for workarounds, or set `KALIBRASI_*` variables.
- **Generic uncertainty mapping.** A formula-to-`source` table replaces any per-reference catalogue. Nothing lab-specific is embedded.
- **Maintenance routing.** `SKILL.md` has a "Maintenance tasks" section for building templates, profiles and skill code, with the carve-out that editing `templates/` and `profiles/` is allowed in those tasks only.
- **Lean package.** `cache/`, `__pycache__/`, `tests/`, `docs/` and the old README are no longer shipped (about 3.8 MB down to about 170 KB).
- **Example fixed.** `examples/input.example.json` now includes `cert_no`, so it passes preflight against the base template, which contains `{{CERT_NO}}`.
- **XeLaTeX preview fix.** `template.py preview` used to name its temporary source `.preview_<pid>_<key>.tex`. TeX Live's default `openout_any = p` refuses to write the `.aux` file of a dot-file, so previews failed whenever Tectonic was not installed. The temporary file is now `preview_tmp_<pid>_<key>.tex`, and the test now asserts the name does not start with a dot. The release was re-locked by Mughni Yumashar on 2026-12-20; `VERSION` stays 0.7.4, so template locks are unaffected.

## References

- Operating manual for the agent: `SKILL.md`
- Standards database queries: `references/standards-db.md`
- Compact TXT format: `references/txt-format.md`
- A complete job, TXT to PDFs: `references/worked-example.md`
- Hard rules: `references/rules.md`
- JSON input schema: `references/input-schema.md`
- Template placeholders: `references/placeholders.md`
- Profile contract: `references/profile-contract.md`
- Templates, locks, releases, known issues: `references/maintainer.md`
- Time profile notes: `profiles/time/notes.md`

## Status

The `general` core is stable for single and multi-section calibrations, including unit conversion, flexible readings and the environment budget. The `time` profile is the reference implementation for future profiles and is not yet locked.
