# Profile contract

A profile extends the core `general` engine for an instrument type or quantity
that differs in **raw input**, **calculation model**, **result presentation**,
or **templates**. Core always owns: TXT parsing and template validation,
uncertainty component evaluation, GUM combination, rounding, `U` two
significant figures, CMC floor, expired-certificate gates, no
extrapolation, and the result envelope. A profile never computes uncertainty,
GUM, CMC, or certificate gates itself; it supplies measurement values and result
values, and the core completes each point and builds the envelope.

## Folder layout

```text
user/profiles/<name>/
  profile.json                  # manifest (terms, defaults, presentation, tokens, hooks)
  hooks.py                      # validate/compute/present (optional calc)
  components.json               # optional preset data (illustration only; hooks must not add components)
  templates/<template-id>/      # profile templates: template.tex + template.lock.json
  tests/input.example.json      # profile sample input
  notes.md                      # assumptions and limitations
  profile.lock.json             # human lock hashing profile files including templates/
```

General templates live under `user/templates/<id>/`. Profile templates live
inside the profile folder so a profile folder is self-contained when copied to
another instance. No templates or profiles ship with the skill package; they
are created during onboarding/maintenance under `user/`. `template_registry` discovers both locations; every template lock is
separate from `profile.lock.json`.

Validate with `python scripts/profile_check.py <name>` (checks manifest, terms,
hooks, test inputs, owned templates, and lock state when locked). A human then
runs `python scripts/profile_lock.py <name> --approver "<name>"`.

## Manifest `profile.json`

Required: `name` (matches folder), `version`, `result_schema_version` (1).

Recommended fields:

| Field | Meaning |
|---|---|
| `description`, `applies_to` | purpose, instrument types/quantity/raw type |
| `report_only` | optional boolean; profile returns a report with zero measurement points (no uncertainty budget). TXT parsing does not require a data table and rendering accepts empty `points`. Templates must not rely on point tokens. |
| `defaults` | input defaults merged under the user's explicit input |
| `standards` | required standard functions/roles and units |
| `presentation` | named variants with fields and row groups; default variant |
| `templates` | `{"default": "<id>", "variants": {presentation: id}}`; must resolve to template owned by this profile |
| `terms` | profile canonical terms: keys, table, tokens (below) |
| `hooks` | `{"file": "hooks.py", "functions": ["validate", "compute", "present"]}` |

Unread `rules` blocks are not used; keep rules in core docs.

### `terms`

```json
"terms": {
  "keys": {
    "frequency": {"type": "number"},
    "display_seconds": {"type": "number_list"},
    "acceptable_tolerance": {"type": "json_dict"}
  },
  "table": {
    "label_column": "type",
    "columns": ["start", "end"],
    "row_labels": ["standard", "uut"]
  },
  "tokens": {
    "scalars": {"TIME_FREQUENCY": "Frequency setpoint in Hz"},
    "row_groups": {
      "SECONDS_": {"factor": 1, "unit": "s", "fields": ["SETPOINT", "DEVIATION"]}
    }
  }
}
```

- Key types: `text`, `number`, `number_list`, `json_dict`. Keys must not declare
  aliases and must not collide with core input keys; user aliases live in
  `local_naming.txt` under `[<profile>]`.
- Table declares the label column, data column bases (numbered `1..10` in the
  header), and allowed row labels. Users can alias these words under
  `[<profile>.table]`.
- Tokens must start with `<PROFILE>_` and must not collide with core tokens.
  Row groups declare allowed field names.
- Parser core reads the active profile's terms; hooks only receive canonical
  keys (`data.profile_txt.keys`, tables) and canonical term values.

## Hook contract

`hooks.py` is plain Python (standard library only), loaded from the profile
folder.

- `validate(data, manifest) -> list[str]`
  Profile-specific required fields, required standard functions, point shape,
  presentation variant. Do not repeat expired-certificate gates: core
  runs `standard_gate_blockers` for every profile before compute. Do not compute
  uncertainty.

- `compute(data, api, manifest) -> dict`
  Returns a draft measurement result. Either `{"sections": [section, ...], ...}`
  or a single section dict, where each section carries `points` with measured
  values and result values (`setpoint`, `uut_readings`, `std_readings_raw`,
  `std_mean`/`std_mean_raw`, `uut_mean`, `std_corrected`, `deviation`,
  `correction`, `result_value`, profile-specific fields such as `frequency`,
  `f_eff`, `relative_accuracy`, `decimals`, presentation extras). It must NOT
  return `components`, `uc`, `nu_eff`, `k`, `U_*`, `cmc`, `cmc_applied`,
  `in_scope`, or `error_percent`; core fills those for every point from the
  user's `components` using the point's measurement fields as context.

  `api` exposes only pure helpers: `as_float`, `round_sig`, `fmt_num`, `mean`,
  `sample_sd`, `percent_of`, `normalize_correction_method`, `correction_lookup`,
  `find_standard`, `decimals_from_resolution`. `resolve_component`, `combine`,
  and `env_block` are internal core functions and are not exposed.

- `present(result, manifest) -> dict`
  Called after core has filled uncertainty, CMC floor, U, and the envelope.
  Returns `{"profile_tokens": {...}, "profile_row_groups": {...},
  "presentation": ...}`. Profile tokens must be declared in `terms.tokens`.
  Core mirrors the returned tokens and row groups into each section.

- `calc(data, result, manifest) -> {"blocks": [...]}` (optional)
  Calculation-sheet blocks. Without it, the generic calculation sheet runs.
  Blocks: `{"type": "heading", "text": ...}`, `{"type": "para", "text": ...,
  "bold": bool, "italic": bool}`, or `{"type": "table", "rows": [...],
  "widths": [...]}`.

Rules for hooks:

- No network, no database, no reading files outside the profile folder.
- Do not fork GUM or rounding; core does them.
- Do not extrapolate: use `api["correction_lookup"]`.
- Input values are never overwritten by `defaults`.
- Uncertainty components are never hardcoded or added by a profile; they come
  from the user's input. Missing components block the report.
- Hooks receive canonical keys only; no localized terms or TXT parsing logic.

## Result envelope

Core builds the general envelope so `render.py` and `calc.py` keep working:

- `ok`, `blockers`, `warnings`, `profile`, `presentation`
- `sections[]` with `id`, `label`, `quantity`, `unit`, `std_unit`, `points[]`
- top-level mirrors of `sections[0]` for single-section results: `points`,
  `uut`, `standards`, `conversion`, `overall`, `result_mode`, `environment`
- each point: `setpoint`, `uut_mean`, `std_mean`, `std_mean_raw`, `std_corrected`,
  `deviation`, `correction`, `result_value`, `error_percent`,
  `error_percent_basis`, `components`, `uc`, `nu_eff`, `k`, `U_computed`,
  `U_report`, `U_computed_2sf`, `U_report_2sf`, `cmc`, `cmc_applied`,
  `in_scope`, `tolerance`, `status`, `decimals`, plus hook-provided measurement
  and result fields
- `profile_tokens`, `profile_row_groups`, `presentation` from `present`
- `lab`, `profile_txt`, `environment`, `options`, `accreditation`

## Profile selection and terms in input

`profile: <name>` selects a profile. Core parser resolves core terms from
`terms/core.json`, profile terms from the active `profile.json`, and aliases
from local naming (profile `[<name>]` first, then core). A profile key is
allowed at file/`[G]`/`[T]` scope only. Profile table headers/row labels are
resolved through `[<name>.table]`; values are stored in
`data["profile_txt"] = {"keys": {...}, "tables": [...]}`.

## Template ownership

`profile.json` `templates` references must resolve to templates inside the
profile folder (`user/profiles/<name>/templates/<id>/template.tex`). A template lock
records `id`, `profile`, `variant`, token list, hash, checker version, and human
approver. `profile_check` validates template ownership, tokens, compile, and
lock state.
