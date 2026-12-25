# calibration-report-skill

An onboarding-first calibration report generator. From a compact TXT or JSON
input it computes corrections from standard certificate points,
deviation/correction, GUM uncertainty from user-supplied components, CMC floor,
environment uncertainty, and optional conformity, then renders a calibration
certificate PDF and an internal calculation/traceability PDF.

The skill is generic: it does **not** ship lab-specific SQL, templates, or
profiles. Standards data, templates, local terms, and optional profiles live in
the user-owned `user/` folder and are set up once through onboarding.

## Requirements

- Python 3.8+ (standard library only)
- Tectonic (preferred) or XeLaTeX for PDF compilation
- poppler (`pdfinfo`, `pdftotext`, `pdffonts`) for QA

## Installation

Place/clone this repository in your agent's skills directory, for example:

```bash
git clone https://github.com/mugh/calibration_report_skill.git \
  ~/.config/opencode/skills/calibration-report-skill
# or ~/.claude/skills/calibration-report-skill (adjust to your agent)
```

Install Tectonic (or XeLaTeX) and poppler, then start a chat with the agent. On
first use the agent reads `SKILL.md` and runs `references/onboarding.md` to set
up `user/` for your lab; no templates or profiles are bundled.

`user/` is preserved on updates, excluded from package zips, not hashed by
`release.lock.json`, and its real contents are git-ignored (only `README.md` and
`standards_source.example.md` are tracked as examples).

## Usage via chat

Examples of requests you can give the agent:

- "Set up this skill for my lab. My standards data is in a Supabase MCP server;
  help me map the tables and create a template from my certificate DOCX."
- "Create a calibration report from `job.txt` using my `general-default`
  template."
- "Convert my Indonesian TXT terms to canonical terms; ask me about any terms
  you do not recognize."
- "Create a `time` profile for stopwatch calibration from this uncertainty
  document and sample readings."
- "Explain the uncertainty budget in `result.json` and check it against my
  uncertainty document."
- "Add a statement of conformity to the report using this specification and
  decision rule."

The agent will ask only for missing or ambiguous data (standards source,
template, tolerance/conformity rule, units, missing components) and will stop
with a clear message on blockers or lock gates.

## Quick start (CLI)

```bash
# 1. Convert user terms to canonical English (reports unknown terms)
python scripts/run.py data.txt --convert --out data.canonical.txt

# 2. Complete the canonical TXT with standards data, CMC, components, units
#    (the agent does this using user/standards_source.md and your documents)

# 3. Parse -> compute -> preflight -> render -> calc
#    General requires a user template: template: <id> or --template <id>
python scripts/run.py data.canonical.txt --template <id> --out-dir /abs/out
```

Individual stages are available as `txt_input.py`, `compute.py`,
`preflight.py`, `render.py`, and `calc.py` (see `SKILL.md`).

## What it does

- **Canonical terms**: `terms/core.json` is the single registry of input keys,
  component fields, template tokens, and units. `user/local_naming.txt` holds
  optional user aliases; there is no bundled alias default.
- **Uncertainty**: user components with `name`, `type`, `value`, `divisor`,
  `c`, `dof`, optional `domain`/`standard`; safe expressions (`sqrt`, `stdev`,
  `setpoint`, `std.cert_u`, ...), no `eval()`.
- **Units**: explicit standard-to-UUT conversion with `factor` and optional
  `offset` (e.g. `10 mV = 1000 A -> factor: 100`, `deg C -> deg F -> 1.8, 32`).
  Report/display unit is the user's UUT unit; corrections are summed in the
  standard unit before conversion.
- **Conformity**: optional `simple` or `guardband` decision rule with tolerance
  and guard as expressions; single positive `ERROR_PERCENT`; tokens
  `CONFORMITY`, `DECISION_RULE`, `TOLERANCE`.
- **Profiles**: `user/profiles/<name>/` with `profile.json` (`terms`, defaults,
  presentation, tokens), hooks (`validate`, `compute`, `present`, optional
  `calc`), templates, tests, and `profile.lock.json`. Core owns GUM, rounding,
  CMC floor, expired/allowed gates, no extrapolation, and the envelope.
- **Templates**: `user/templates/<id>/` (general) and
  `user/profiles/<name>/templates/<id>/` (profile); `template.py`
  new/check/preview/sync. `scripts/docx_extract.py` extracts a DOCX layout for
  writing a `.tex` template.

See `SKILL.md` for the full workflow and `references/` for details.
Conformity and ISO/IEC 17025 practice, control of data-processing tools, and
human review versus AI are summarized in the sections below.

## Conformity and ISO/IEC 17025

Conformity is optional and used only when a statement is requested by the
customer or required by the specification (ISO/IEC 17025:2017 clause 7.8.6).
Without it the report must not contain PASS/FAIL.

- `simple`: PASS if `|result| <= tolerance`, else FAIL.
- `guardband`: PASS if `|result| <= tolerance - guard`; FAIL if
  `|result| > tolerance + guard`; otherwise INDETERMINATE. The guard width
  `guard` is supplied by the user/lab with a documented risk basis
  (ILAC-G8 guidance); the skill does not choose it or derive it automatically
  from `U`.
- Overall: any FAIL -> FAIL; else any INDETERMINATE -> INDETERMINATE; else all
  PASS -> PASS; disabled -> `NO_CONFORMITY`.

Tolerance and guard are numbers or expressions in the report/UUT unit using
`standard`, `setpoint`, or `uut` (one percent basis per rule). The input/result
JSON records the rule, tolerance, and statuses; the template must place
`{{TOLERANCE}}`, `{{DECISION_RULE}}`, and `{{CONFORMITY}}` so the decision rule
and result are reported clearly. `rule_text` is printed verbatim, never executed.

## Data-processing tools and human review

ISO/IEC 17025 (clause 7.11 for control of data and information management,
clause 6.2 for personnel authorization, clause 7.8 for review/release of
reports) requires controlled tools and accountable human review:

- **Controlled tools and records.** Production runs use locked scripts and
  `terms/core.json` (`release.lock.json`), locked user templates
  (`template.lock.json`), and locked user profiles (`profile.lock.json`).
  Development flags (`KALIBRASI_*_DEV`) are never for issuing reports.
  `result.json` and the calculation-sheet footer record software version/commit
  and lock metadata; keep input JSON, result JSON, calculation PDF, certificate
  PDF, and version/lock records for traceability. Any change to scripts, terms,
  templates, or profiles requires checks, human review, and re-lock. Changes to
  `user/` configuration (`standards_source.md`, `local_naming.txt`) are
  reviewed by the human. Standards data is fetched fresh per job; do not cache
  authoritative certificate data in the skill.
- **Human review; AI does not count.** The AI assistant is a data-processing
  aid: it may extract, map, convert, write canonical TXT/JSON, run scripts, and
  explain results, but an AI/agent is not a human reviewer, approver, or
  signatory and does not count as human review/authorization. `approver` and
  `technician` values and every lock approver must be real authorized people,
  never an AI or invented name. Before release, a competent human reviews the
  conformity decision rule/tolerance/guard/unit, input data and standards/CMC
  selection, uncertainty components from the user's document, blockers/warnings,
  sample values against `result.json`, the calculation sheet, template preview,
  and the final certificate PDF; the lab retains that review/approval evidence.
  AI checks and `template.py preview` (`PREVIEW / DRAFT`) do not replace human
  review, and a preview is never delivered as a certificate.

## Architecture

![Skill architecture](architecture.svg)

See [architecture.svg](architecture.svg) for the diagram source.

## User folder and onboarding

`user/` holds user-owned configuration and assets:

- `standards_source.md` — chosen standards source (manual/file/MCP/SQL) and
  canonical field mappings (template: `standards_source.example.md`)
- `local_naming.txt` — optional user term aliases
- `templates/<id>/` — general templates (`template.tex` + `template.lock.json`)
- `profiles/<name>/` — optional profiles (`profile.json`, `hooks.py`,
  `templates/`, `tests/`, `profile.lock.json`)
- `assets/` — optional lab logo or other user assets in `user/assets/` (kept local/git-ignored)

No templates or profiles are shipped with the skill. Onboarding
(`references/onboarding.md`) sets up the source, creates a general template in
`user/templates/` (required for general reports), and creates a profile only
when the method or raw data differs from general. General has no profile lock;
a general-route template is a user template locked by the user/lab like any
other template.

## Maintenance and locks

Development flags (`KALIBRASI_DEV=1`, `KALIBRASI_PROFILE_DEV=1`,
`KALIBRASI_TEMPLATE_DEV=1`) are for development only.

- **User templates and profiles** under `user/` are reviewed and locked by the
  user / lab's authorized reviewer:

```bash
python scripts/template.py check <id> --no-compile
python scripts/template.py sync <id> --approver "<user/lab reviewer>"
python scripts/profile_check.py <name>
python scripts/profile_lock.py <name> --approver "<user/lab reviewer>"
```

- **Core engine** (`release.lock.json`: scripts, `terms/core.json`,
  `engine.py`, assets) is reviewed and locked only by the skill
  maintainer/owner:

```bash
python scripts/release_lock.py --approver "<skill maintainer/owner>"
```

Never invent an approver name. `template.py preview` is marked
`PREVIEW / DRAFT` and is never a certificate. `user/` configuration and real
user assets are not hashed by `release.lock.json`.

## References

- `references/standards-data.md` — canonical standards data contract and gates
- `references/standards-sources.md` — manual/file/MCP/SQL source setup
- `references/onboarding.md` — one-time setup (source, naming, template, profile)
- `references/txt-format.md` — canonical TXT keys, tables, components, sections
- `references/input-schema.md` — JSON fields, arithmetic, result contract
- `references/placeholders.md` — template token reference
- `references/profile-contract.md` — profile boundary and hook contract
- `references/writing-local-naming.md`, `writing-profile.md`,
  `writing-template.md` — AI runbooks for user requests
- `references/worked-example.md`, `references/rules.md`,
  `references/maintainer.md`

## License

This project is licensed under the Mozilla Public License 2.0 (MPL-2.0).
Copyright (c) 2026 Mughni Yumashar. See [LICENSE](LICENSE) for the full text.
