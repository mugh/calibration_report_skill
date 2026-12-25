# AI runbook: create or update a profile

This runbook is for the AI assistant when a user asks for a new profile or a
change to an existing profile. A profile changes raw input, calculation model,
result presentation, and templates. Core owns uncertainty evaluation, GUM,
rounding, CMC, certificate gates, no extrapolation, and the result envelope.

## 1. Ask the user to choose profile vs template

Ask: "Does the calculation method or raw data differ from the general engine,
or only the report layout?"

- Only layout/presentation → template only (`references/writing-template.md`).
- Different raw data shape, calculation model, result type, tolerance policy,
  presentation/token set, or required standards → profile (then template).

If the answer is not clear from the user's document/example, ask for one fully
worked example (raw readings, calculation steps, expected result).

## 2. Gather the data contract

Ask for or confirm:

- Instrument type(s) and quantity.
- Raw readings shape (for example start/end pairs, list per point, table
  columns) and a sample raw input.
- The result calculation model: formulas, inputs, result type, units, rounding
  rules that differ from core.
- Required standards and functions (for example frequency generator and counter
  timer), with their database identity and units.
- Defaults (quantity, unit, result mode, correction method, input type) that
  should apply only when the user did not supply a value.
- Presentation variants (e.g. count up / count down) and which tokens/row
  groups each variant needs.
- Profile-specific TXT keys and table columns/row labels (canonical English
  names only; user aliases go in `user/local_naming.txt`).
- Profile-specific standard fields if any (for example `function`).

Do not copy formulas or components from another profile without asking. Never
add a component the user did not supply. If an uncertainty row uses a value
only the profile knows, add a measurement field to the draft points so core's
component expressions can read it.

## 3. Write the profile files

Folder `user/profiles/<name>/`:

1. `profile.json`: `name`, `version`, `result_schema_version` (1),
   `description`, `applies_to`, `defaults`, `standards`, `presentation`,
   `templates`, `terms`, `hooks`.
   - `terms.keys`: profile input keys with type (`text`, `number`,
     `number_list`, `json_dict`). No aliases.
   - `terms.table`: `label_column`, `columns` bases (`start`, `end`, ...),
     `row_labels`.
   - `terms.tokens.scalars`: every profile token, prefixed `<PROFILE>_`.
   - `terms.tokens.row_groups`: prefix ending `_` and allowed `fields`.
2. `hooks.py`:
   - `validate(data, manifest)` — only profile-specific requirements; do not
     repeat expired/`allowed` checks (core runs them).
   - `compute(data, api, manifest)` — return `{"sections": [...]}` or a single
     section with points carrying measured values and result values. Do not
     return components, `uc`, `nu_eff`, `k`, `U_*`, CMC, scope, or
     `error_percent`; core fills them from the user's `components`.
   - `present(result, manifest)` — return `profile_tokens`,
     `profile_row_groups`, optional `presentation` from the final result (U
     already filled).
   - Optional `calc(data, result, manifest)` for a custom calculation sheet;
     otherwise the generic sheet is used.
3. `templates/<id>/template.tex` inside the profile folder (profile-owned production template) with its
   lock written later by `template.py sync`.
4. `tests/input.example.json` (and TXT samples) covering every variant and
   token group; make sure they compute with `ok: true`.
5. `notes.md`: assumptions and limits.

For user aliases and sample TXT terms, write `user/local_naming.txt` entries under
`[<name>]` and `[<name>.table]` (see `references/writing-local-naming.md`).

## 4. Check and stop points

Run:

```bash
python scripts/profile_check.py <name>
python scripts/template.py check <id>
python scripts/template.py preview <id>
```

Stop and ask the user to review:
- the profile's calculated numbers against their worked example,
- sample output/preview against their expected presentation.

Only after the user (or their lab's authorized reviewer) confirms, ask them
for their approver name and run `profile_lock.py <name> --approver "<name>"`
and `template.py sync <id> --approver "<name>"`. This is a user/lab approval for
their own profile; core `release.lock.json` is approved only by the skill
maintainer/owner. Never invent an approver name.
Development flags (`KALIBRASI_PROFILE_DEV=1`, `KALIBRASI_TEMPLATE_DEV=1`) are
for development checks only and never for issuing a report.
