# Maintainer notes (changing skill code, terms, templates, profiles, locks)

Producing a report never needs this file. Read it when a user asks to build or
change the skill itself.

## Canonical term registry

`terms/core.json` is the single source of core terms:

- `inputs`: canonical TXT/JSON key, `kind`, `target`, allowed `scopes`, related
  template `tokens`, description.
- `component_fields`: required/optional fields for uncertainty components.
- `expression`: allowed functions, component/tolerance names, percent bases,
  default percent basis.
- `table`: core table columns (`setpoint`, `uut`, `standard`) and max slots.
- `tokens`: `scalars`, `row_fields`, `raw_slot_groups`, `section_fields`.

Scripts consume it through `scripts/terms.py`:
`txt_input.py` (keys/kinds/tables/scopes), `template_registry.py` (token
recognition and hints), `render.py` (fill values), `preflight.py` (hints),
`compute.py`/`engine.py` (component fields, percent bases). Do not re-add
hardcoded term lists in scripts. When a core term/token changes, update
`terms/core.json`, the scripts that emit/read the value, templates, and the
reference docs together.

There is no bundled alias default. `user/local_naming.txt` is optional and
loaded automatically (an explicit file beside the TXT / `--local-naming` adds
to it); without it only canonical terms are accepted. Its format and namespaces (`[table]`, `[values]`, `[component]`, `[<profile>]`,
`[<profile>.table]`) are documented in `references/txt-format.md`. Convert mode
(`txt_input.py --convert`, `run.py --convert`) reports all unknown terms with
line numbers.

## Engine modules

- `scripts/terms.py`: registry loader, local naming loader/merger, key/table
  resolvers, profile terms lookup.
- `scripts/engine.py`: safe expression evaluator (`eval_expression`,
  `eval_drift_formula`), component resolution (`resolve_component`), standard
  lookup, tolerance basis helpers. No Python `eval`.
- `scripts/compute.py`: core gates (`standard_gate_blockers`), general engine,
  conformity parsing/evaluation, CMC floor, GUM combine, profile envelope
  completion, `present` hook invocation. Profile hooks never receive
  `resolve_component`/`combine` in `profile_api()`.
- `scripts/txt_input.py`: strict G/T/S parser + convert mode; writes canonical
  input JSON.
- `scripts/render.py`, `scripts/calc.py`, `scripts/preflight.py`: fill/render,
  calculation sheet, placeholder gate.
- `scripts/run.py`: one-command pipeline (and `--convert`).

`CORE_RUNTIME_FILES` in `compute.py` lists files hashed by `release.lock.json`.
Add new core runtime files there (terms registry, engine, run.py). User files
under `user/` (local naming, templates, profiles, standards source) are never
hashed by the core release lock.

## Templates

- General templates: `user/templates/<id>/template.tex` + `template.lock.json`.
- Profile templates: `user/profiles/<name>/templates/<id>/template.tex` + lock;
  profile check/lock includes them.
- No built-in base template ships: `template.py new` for `general` requires
  `--from <file.tex>` or `--blank`; create templates during onboarding.
- CLI:

```bash
python scripts/template.py list [--profile NAME]
python scripts/template.py show <id>
python scripts/template.py new <id> --profile <p> [--from file.tex|--blank]
python scripts/template.py check <id> [--no-compile]
python scripts/template.py preview <id|--profile NAME|--all>
python scripts/template.py sync <id> --approver "<human>"
```

A template must be a complete `.tex`. Tokens are validated against core +
profile registry; markers `[[SECTION_BEGIN]]/[[SECTION_END]]`,
`[[ROWS_BEGIN]]/[[ROWS_END]]`, `[[ROWS_BEGIN:<GROUP_>]]`,
`[[INSTRUMENTS_BEGIN]]/[[INSTRUMENTS_END]]` (or role variants
`[[INSTRUMENTS_BEGIN:standard]]`, `[[INSTRUMENTS_BEGIN:environment]]`) are
supported.
`preview` is marked PREVIEW/DRAFT and is never delivered as a certificate. A
lock records token list, hash, checker version, approver, and date.

## Profiles

Full contract: `references/profile-contract.md`. Key points:

- Profiles live in `user/profiles/<name>/` (user-owned, preserved on update).
  `profile.json` `terms` declares all profile keys, table columns/row labels,
  and tokens; aliases are forbidden in the manifest (they live in
  `user/local_naming.txt`).
- Hooks: `validate(data, manifest)`, `compute(data, api, manifest)` returning
  measurement/result values only, `present(result, manifest)` returning tokens
  and row groups after core fills uncertainty/CMC, optional `calc(data, result,
  manifest)`.
- Core owns: parser, template validation, component evaluation, GUM, rounding,
  `U` 2 significant figures, CMC floor, expired-certificate gates, no
  extrapolation, envelope.
- Profile owns: raw data shape, result model, presentation/tokens, templates,
  required standards/defaults, profile validation, profile terms.

Checks:

```bash
python scripts/profile_check.py <name>     # manifest, terms, hooks, tests, templates
python scripts/profile_lock.py <name> --approver "<human>"
```

## Development flags (development only, never for issuing reports)

| Flag | Effect |
|---|---|
| `KALIBRASI_DEV=1` | bypass core release lock |
| `KALIBRASI_PROFILE_DEV=1` | bypass profile lock |
| `KALIBRASI_TEMPLATE_DEV=1` | bypass template lock / profile mismatch |

Never invent an approver name. After review and checks pass, run the lock
command with the authorized human's name:
- Core engine: the **skill maintainer/owner** reviews and runs
  `release_lock.py --approver "<owner>"` when releasing core.
- User templates/profiles under `user/`: the **user / lab's authorized reviewer**
  runs `template.py sync <ids> --approver "<user reviewer>"` and
  `profile_lock.py <name> --approver "<user reviewer>"`. The skill maintainer
  does not lock or approve user templates/profiles.
- `general` is part of core and has no profile lock; a general-route template is
  still a user template under `user/templates/` and is locked by the user/lab.

`release_lock.py` compiles every script, computes examples, checks all user
profiles and templates (requiring valid locks), then records `release.lock.json`.
`user/` contents are never hashed by the core release lock.
Bump `VERSION` when releasing a new core package and rebuild
`calibration-report-skill.zip`.

## Verification checklist

- `python scripts/run.py examples/input.example.json` is not applicable (needs
  TXT); use a TXT built from the example or run scripts individually on JSON.
- `python scripts/txt_input.py <txt> --convert --out <file>`: unknown terms list
  is empty for canonical input; user aliases resolve through
  `user/local_naming.txt` (or an explicit file) when present.
- `python scripts/compute.py <input> -o <result>`: `ok` true; component missing
  or unknown fields block with component/field names; CMC floor applies without
  conversion and is skipped with warning when conversion active.
- `python scripts/preflight.py --input ... --result ...` passes for user
  templates with complete input.
- `python scripts/render.py` and `calc.py` produce PDFs; QA with `pdfinfo`,
  `pdffonts`, `pdftotext -layout`; `leftover_tokens` empty.
- `python scripts/profile_check.py <name>`, `template.py check <id>` pass after
  human re-lock (or with development flags during development).
- `user/` is user-owned configuration: never hash it in `release.lock.json`,
  profile/template locks, or include real user files in package zips (ship only
  `user/README.md` and `user/standards_source.example.md`).
- Uses: `tests/` in the development repository when available (this package's
  skill folder has no separate tests directory).
