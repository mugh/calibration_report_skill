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

## Models Suggestion and Token Usage
From test, the skill at minimum should be run by model in same tier as deepseek 4.1 flash, mimo 2.6 flash or glm 5.3 flash.
Lower local model such as qwen3:32b, nemotron 3.5 super vl or gemma4:31b wont give good result.

Opencode free tier give you free access to deepseek 4.1 flash 1214.

Per run it can cost you around 100k-200k token with mostly consumed for input and cached. Output quite minimal, because AI mostly read the input data, read reference. 
In output side only fixing/completing TXT input data and executing run.py. 
From my test one .txt could consist more than 1 instruments calibration data and its not changed much token usage. So put as much calibration data into 1 .txt. 
Also having a well written data (having all required label) will also save you some tokens. 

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
  `setpoint`, `std.cert_u`, ...), no `eval()`. `coverage_factor_mode` selects
  fixed `2` (default) or `dof` (Welch-Satterthwaite Student t 95%).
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
  CMC floor, expired-certificate gates, no extrapolation, and the envelope.
- **Templates**: `user/templates/<id>/` (general) and
  `user/profiles/<name>/templates/<id>/` (profile); `template.py`
  new/check/preview/sync. `scripts/docx_extract.py` extracts a DOCX layout for
  writing a `.tex` template. Templates may declare
  `profiles=general,time` and use `[[SECTION_BEGIN:<profile>]]` for composed
  reports; `section_sep=space` flows sections instead of one page per section.
- **Composed reports**: one `[T]` report can mix section profiles. A `[S]`
  section may declare `profile: <name>` and carry its own standards, components,
  CMC, conformity, unit, resolution, and procedure. Core dispatches each section
  to its profile engine while still owning GUM, `U`, CMC floor, gates,
  conformity evaluation, and the result envelope.

See `SKILL.md` for the full workflow and `references/` for details.

## Workflow aligned with ISO/IEC 17025

The workflow follows the principles of ISO/IEC 17025:2017. AI is only an
assistant tool: calculations are deterministic Python, and verification,
review and approval stay with authorized people.

1. **Equipment and traceability (6.4, 6.5):** only unexpired
   standards are used, with no extrapolation of corrections.
2. **Uncertainty (7.6):** GUM method using the laboratory's own uncertainty
   components, with CMC floor.
3. **Technical records (7.5):** inputs, results and calculation sheet are
   traceable.
4. **Reporting (7.8):** the laboratory's own template; statements of
   conformity only when requested or required.
5. **Data and software control (7.11):** core scripts, templates and profiles
   are hash-locked, and changes need human approval.

This describes the workflow design, not an accreditation or certification.
Each laboratory validates the skill for its own use.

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

## Report Template Creation
Skill accept template from docx or latex. Docx will be converted to .tex and placeholder will be decided by AI. User can review the result and asking for improvement afterwards, use model with vision capabilities to make changes easier by giving screenshots.
Template also support multisection, ask ai to make multisection for an area (eg. data table) to support calibration of instruments with multi functions. The multisection can be on each new page, or continue from previous table with some spacing

Converting template from docx to .tex needed more powerful model, giving template in .tex is much more easier for lighter models. 
Better approach is asking claude sonnet or using gemini hydrogen from google ai studio playground to convert from docx to latex and use it as base for template creation.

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

## Tests

The reference test suite uses only the standard library and lives in `tests/`
(outside the locked core):

```bash
python -m unittest discover -s tests -v
python scripts/compute.py examples/input.example.json > /dev/null
```

`.github/workflows/tests.yml` runs the same checks on every push and pull
request across supported Python versions. CI complements local runs: run tests
locally while iterating, and let CI verify every pushed commit (and catch a
missing release lock).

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
