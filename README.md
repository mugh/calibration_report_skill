# laporan-kalibrasi

A calibration certificate and calculation-sheet generator. It reads a compact
TXT or JSON input, computes corrections from standard certificate points,
deviation/correction, GUM uncertainty, CMC floor, environment uncertainty, and
optional conformity, then renders two PDFs: the certificate and an internal
calculation/traceability sheet.

## Requirements

- Python 3.8+ (standard library only)
- Tectonic (preferred) or XeLaTeX for PDF compilation
- poppler (`pdfinfo`, `pdftotext`, `pdffonts`) for QA
- Standards data from the user's chosen source (manual values, export file,
  MCP server, or read-only SQL), configured once in `user/standards_source.md`
  during onboarding

## Quick start

```bash
# 1. Convert user terms to canonical English terms (report unknown terms)
python scripts/run.py data.txt --convert --out data.canonical.txt

# 2. Complete the canonical TXT with standard data, CMC, and the user's
#    uncertainty components (see SKILL.md)

# 3. Run parse -> compute -> preflight -> render -> calc
#    General requires a user template: pass --template <id> or `template: <id>`
python scripts/run.py data.canonical.txt --template <id> --out-dir /abs/out
```

Or use the individual scripts:

```bash
python scripts/txt_input.py data.canonical.txt --out-dir work/inputs
python scripts/compute.py work/inputs/<id>.json -o work/<id>.result.json
python scripts/preflight.py --input work/inputs/<id>.json --result work/<id>.result.json --template <id>
python scripts/render.py --input work/inputs/<id>.json --result work/<id>.result.json --template <id> --out Laporan_<id>_<YYYYMMDD>.pdf
python scripts/calc.py --input work/inputs/<id>.json --result work/<id>.result.json --out Laporan_<id>_<YYYYMMDD>_perhitungan.pdf
```

## First-time onboarding and `user/` folder

`user/` holds user-owned configuration and assets inside the skill folder:
preserved on updates, excluded from package zips, and not hashed by
`release.lock.json`. The AI runs `references/onboarding.md` once to configure:

- `user/standards_source.md` (manual/file/MCP/SQL standards source),
- optional `user/local_naming.txt` (term aliases),
- a general template in `user/templates/<id>/` (required for general reports;
  no template ships with the skill),
- optional profile in `user/profiles/<name>/` when raw data or the calculation
  model differs from general.

Configuration files (`standards_source.md`, `local_naming.txt`) are unlocked;
templates and profiles under `user/` get their own human-approved locks before
production use. Later sessions reuse these files. The skill carries no
lab-specific SQL, project IDs, or credentials. A starter SQL schema is in
`examples/standards-db/schema.sql` (example only). See
`references/standards-data.md`, `references/standards-sources.md`, and
`references/onboarding.md`.

In git, real `user/` contents are ignored; only `user/README.md` and
`user/standards_source.example.md` are tracked as examples.

## Canonical terms and local naming

- `terms/core.json` is the single source of core input keys, component fields,
  and template tokens.
- There is no bundled alias default. `user/local_naming.txt` (loaded
  automatically when present) holds user aliases; an optional `local_naming.txt`
  beside the input TXT or passed with `--local-naming` overrides/extends it.
  Without these files only canonical English terms are accepted; onboarding
  creates `user/local_naming.txt` from the user's confirmed terms.
- Unknown terms are rejected with line numbers; convert mode lists all unknown
  terms at once.

## Uncertainty components

Components come from the user's document exactly as written:

```json
{"name": "Drift Thermocouple", "type": "B",
 "value": "std.drift", "divisor": "k", "c": 1, "dof": "inf",
 "standard": "TC-01"}
```

Required: `name`, `type`, `value`, `divisor`, `c`, `dof`. Optional `domain`
(`uut`/`std`, required with unit conversion) and `standard` (when several
standards exist and the expression uses `std.*`). Values accept safe numbers or
expressions (`sqrt(3)`, `k`, `0.001*setpoint`, `0.5(100/R)^2`, `stdev(uut)`).
There are no preset component types, no default divisors, and no `eval()`.

## Conformity and percent

`conformity` = `enabled`, `tolerance`, `mode` (`simple`/`guardband`), `guard`,
`rule_text`. Tolerance and guard are numbers or expressions using the shared
percent bases `standard`, `setpoint`, `uut`. The single percent placeholder
`ERROR_PERCENT` is `|deviation| / basis * 100` (always positive), using the
tolerance rule's basis and defaulting to `standard`.

### Conformity and ISO/IEC 17025

Conformity is optional and used only when a statement of conformity is
requested by the customer or required by the specification (ISO/IEC 17025:2017
clause 7.8.6). Without it the report must not contain PASS/FAIL. Decision is
made per point on absolute deviation against the tolerance:

- `simple` (simple acceptance): PASS if `|result| <= tolerance`, else FAIL.
- `guardband`: PASS if `|result| <= tolerance - guard`, FAIL if
  `|result| > tolerance + guard`, otherwise INDETERMINATE. The guard width
  `guard` must be supplied by the user/lab with a documented risk basis
  (ILAC-G8 guidance); the skill does not choose it or derive it automatically
  from `U`.
- Overall: any FAIL → FAIL; else any INDETERMINATE → INDETERMINATE; else all
  PASS → PASS; disabled → `NO_CONFORMITY`.

To use conformity in practice, the user/lab must provide the specification and
tolerance (in the report/UUT unit, or a percent expression using `standard`,
`setpoint`, or `uut`; one percent basis per rule), the decision rule, the guard
band when applicable, and `rule_text`. The template must place
`{{TOLERANCE}}`, `{{DECISION_RULE}}`, and `{{CONFORMITY}}` (and `R{n}_TOLERANCE`
/ `R{n}_UNCERTAINTY` as needed) so the statement and decision rule are reported
clearly. The input/result JSON records the rule, tolerance, and statuses.

### Data-processing tools and human review

ISO/IEC 17025 (clause 7.11 for control of data and information management;
clause 6.2 for personnel authorization; clause 7.8 for review/release of
reports) requires controlled tools and accountable human review:

- **Controlled tools and records.** Production uses locked scripts and
  `terms/core.json` (`release.lock.json`), locked templates (`template.lock.json`),
  and locked profiles (`profile.lock.json`). Development flags
  (`KALIBRASI_*_DEV`) are never for issuing reports. `result.json` and the
  calculation-sheet footer record software version/commit and lock metadata;
  keep input JSON, result JSON, calculation PDF, certificate PDF, and
  version/lock records for traceability. Any change to scripts, terms,
  templates, or profiles requires checks, human review, and re-lock. Changes
  to user-owned configuration (`user/standards_source.md`,
  `user/local_naming.txt`) are also reviewed by the human (source mappings,
  aliases, units, standard data). The standards source is fetched fresh per
  job; do not cache authoritative certificate data in the skill.
- **Human review; AI does not count.** The AI assistant is a data-processing
  aid: it may extract, map, convert, write canonical TXT/JSON, run scripts, and
  explain results, but an AI/agent is not a human reviewer, approver, or
  signatory and does not count as human review/authorization. The certificate
  `approver` and `technician` values and every lock approver must be real
  authorized people; never use an AI or invented person. Before release, a
  competent human reviews the conformity decision rule/tolerance/guard/unit,
  input data and standards/CMC selection, uncertainty components from the
  user's document, blockers/warnings, sample values against `result.json`, the
  calculation sheet, template preview, and the final certificate PDF; the
  laboratory retains that review/approval evidence under its quality system.
  AI checks and `template.py preview` (`PREVIEW / DRAFT`) do not replace that
  human review, and a preview is never delivered as a certificate.

## Profiles

A profile extends core for different raw data, calculation model, presentation,
or templates. Core owns parsing, component evaluation, GUM, rounding, `U` two
significant figures, CMC floor, expired/not-allowed gates, no extrapolation,
and the result envelope. Hooks are `validate`, `compute` (measurement/result
values only), `present` (profile tokens/row groups after U is filled), optional
`calc`. Templates and profiles are user-owned: general templates live in
`user/templates/<id>/`; profile templates live in
`user/profiles/<name>/templates/<id>/`. There is no built-in base template:
the general route needs a user template selected via `template: <id>` or
`--template <id>` (create one during onboarding).

See `references/writing-profile.md`, `references/writing-template.md`,
`references/writing-local-naming.md`, and `references/profile-contract.md`.

## Maintenance and locks

Development flags (`KALIBRASI_DEV=1`, `KALIBRASI_PROFILE_DEV=1`,
`KALIBRASI_TEMPLATE_DEV=1`) are for development only. Production requires
human-approved locks, with different approvers depending on what is locked:

- **User templates and profiles** under `user/` are reviewed and locked by the
  user / lab's authorized reviewer:

```bash
python scripts/template.py check <id> --no-compile
python scripts/template.py sync <id> --approver "<user/lab reviewer>"
python scripts/profile_check.py <profile>
python scripts/profile_lock.py <profile> --approver "<user/lab reviewer>"
```

- **Core engine** (`release.lock.json`: scripts, `terms/core.json`, `engine.py`,
  assets) is reviewed and locked only by the skill maintainer/owner:

```bash
python scripts/release_lock.py --approver "<skill maintainer/owner>"
```

`general` is built-in core and has no profile lock; a general-route template is
still a user template locked by the user/lab. Never invent an approver name.
`template.py preview` is marked `PREVIEW / DRAFT` and is never a certificate.

The complete operating manual is `SKILL.md`; references are in `references/`.
