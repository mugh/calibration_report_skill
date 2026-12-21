# Profile contract

A profile extends the `general` core for an instrument type or quantity that
differs in **raw input**, **calculation model**, or **presentation**. The core
still owns: no extrapolation, expired-certificate blocking, GUM combination,
`U` two significant figures, and the result envelope.

Core support: `profile: "general"` (default) or a profile folder under
`profiles/<name>/`. `compute.py` loads the profile manifest, applies defaults,
then calls `hooks.compute(data, api, manifest)` when present. Without a
`compute` hook, a profile is defaults-only and the general engine runs.

## Folder layout

```text
profiles/<name>/
  profile.json          # required manifest (defaults, tokens, templates, hooks)
  hooks.py              # optional, listed in manifest.hooks
  components.json       # optional preset data (free-form)
  templates/            # optional source .tex templates copied by `template.py new`
  tests/input.example.json  # sample input; profile_check + template check/preview use it
  notes.md              # assumptions and limitations
```

Production templates are registered separately under
`templates/<id>/template.tex` with `template.lock.json`. `profile.lock.json`
(when present) hashes the profile
folder including `profiles/<name>/templates/*`; template locks are separate
and belong to the template registry.

Validate with:

```bash
python scripts/profile_check.py time
```

The checker verifies manifest fields, schema version, hook functions, runs
every `tests/*.json` input through `compute.py`, validates manifest
`templates` references (the template id must exist under `templates/<id>/`
and be owned by this profile), and runs the full template check on registry
templates owned by that profile (tokens/markers, core + profile registry,
compile, leftover tokens, LaTeX errors, missing glyphs, overfull boxes,
and template lock state).

## Manifest `profile.json`

Required fields:

| Field | Meaning |
|---|---|
| `name` | Must match the folder name. |
| `version` | Profile version string. |
| `result_schema_version` | Core result schema version; currently `1`. |

Recommended fields:

| Field | Meaning |
|---|---|
| `description` | One-line purpose. |
| `applies_to` | Instrument types, quantity, raw type. |
| `defaults` | Input defaults merged under the user's explicit input. Nested dicts merge; explicit user values always win. |
| `standards` | Required standard functions/roles and units. |
| `presentation` | Named variants with fields and row groups; default variant. |
| `tokens` | Token registry: `{"scalars": {"NAME": "description"}, "row_groups": {"SEC_": {"factor":1,"unit":"s","fields":["SP","DEV"],"description":"..."}}}`. Required when the profile emits `profile_tokens`; `profile_check` rejects undocumented tokens. |
| `templates` | Optional template registry binding: `{"default": "<template-id>", "variants": {"<presentation>": "<template-id>"}}`. `render.py`/`preflight.py` use the variant or default template when `--template` is omitted; every referenced template must exist in `templates/<id>/` and be owned by this profile. |
| `txt_input` | Optional TXT extension: `{"keys": {"<key>": {"type": "text|number|number_list", "aliases": ["..."]}}, "table": {"label_column": "<col>"}}`. The core parser accepts these profile keys (file/`[G]`/`[T]` scope) and a row-labelled table under `[T]` or each `[S]`, and passes the raw values to the hook as `data["profile_txt"] = {"keys": {...}, "tables": [...]}` (a section's table sits in that section's `profile_txt.tables`). |
| `hooks` | `{"file": "hooks.py", "functions": ["validate", "compute", "calc"]}`. |
| `rules` | Repeats core hard rules and profile-specific constraints. |

## Hook API

`hooks.py` is plain Python (standard library only), loaded from the profile
folder. Allowed functions:

- `validate(data, manifest) -> list[str]`
  Returns blocker strings. Called before compute. Use for required fields,
  standard functions, expired certificates, and invalid enum values.
- `compute(data, api, manifest) -> dict`
  Full result. Must return the core result envelope (`ok`, `blockers`,
  `warnings`, `sections`, `points`, `uut`, `standards`, `environment`,
  `profile_tokens`) with `sections[0]` mirroring top-level keys for
  single-section rendering.
- `calc(data, result, manifest) -> {"blocks": [...]}` (optional)
  Calculation sheet content as flexible paragraphs/tables. Blocks:
  `{"type": "heading", "text": ...}`, `{"type": "para", "text": ..., "bold":
  bool, "italic": bool}` or `{"type": "table", "rows": [...], "widths":
  [...]}`. Prefer paragraphs for profile-specific proof so layouts do not
  depend on fixed tables.
- Optional future hooks (not yet called by core): `present`.
  Document them in the manifest before adding.

`api` exposes pure helpers from `compute.py`:

`as_float`, `round_sig`, `fmt_num`, `mean`, `sample_sd`, `percent_of`,
`combine`, `resolve_component`, `find_standard`,
`normalize_correction_method`, `correction_lookup`,
`decimals_from_resolution`, `env_block`.

Rules for hooks:

- No network, no database, no reading files outside the profile folder.
- Do not fork GUM or rounding; call `api["combine"]` and `api["round_sig"]`.
- Do not extrapolate: use `api["correction_lookup"]` and block on
  `OUT_OF_RANGE`.
- Input values are never overwritten by `defaults`.
- **Uncertainty is never hardcoded.** Components must come from the user's
  input (`components[]`, top-level or per point), exactly like `general`. A
  profile may ship example/preset components or sample input only as an
  illustration of a complete case; hooks must not add components the user did
  not supply. Missing components block the report.
- `profile_tokens` are extra template tokens; `render.py` merges them into the
  fill values. Prefix them (`TIME_*`) to avoid collisions with core tokens.
- Profile row groups: add `"profile_row_groups": {"PREFIX_": count}` to the
  result. `render.py` deletes table rows whose `{{PREFIX_n_...}}` tokens are
  all past the count, so the template can carry spare rows (same idea as
  `R1..R10` in the general sheet).
- Every blocker message names the section/point/standard.

## Result contract

Keep the general envelope so `render.py` and `calc.py` keep working:

- `ok`, `blockers`, `warnings`, `profile`, `presentation`
- `sections[]` with `id`, `label`, `quantity`, `unit`, `points[]`
- top-level mirrors of `sections[0]` (`points`, `uut`, `standards`,
  `conversion`, `overall`, `result_mode`, `environment`)
- each point uses the usual keys where possible: `setpoint`, `uut_mean`,
  `std_mean`, `std_corrected`, `deviation`, `correction`, `result_value`,
  `components`, `uc`, `nu_eff`, `k`, `U_computed`, `U_report`, `U_report_2sf`,
  `decimals`
- `profile_tokens`: map of extra placeholder names to formatted strings.
  Every scalar token must be listed in `manifest.tokens.scalars`, and every row
  group prefix in `manifest.tokens.row_groups` (with allowed fields such as
  `SP`/`DEV`). That manifest block is the profile's token registry.
- `profile_row_groups`: optional map `{"SEC_": 3, "MIN_": 3, "HOUR_": 2}` for
  auto-trimming profile table rows.

`render.py` auto-trims profile rows when `profile_row_groups` is present.
`calc.py` calls the profile `calc` hook when defined; without it, `calc.py`
uses the generic four-part sheet on the profile `sections`.

## TXT input, defaults, and template bindings

A profile is selected in TXT or JSON input with `profile: <name>` (file or
`[T]` scope; `profile` defaults to `general`). The TXT parser only translates
TXT to the existing internal JSON; profile hooks and compute/render still run
on that JSON.

- Common metadata uses the core TXT key aliases (`id`, `nama`, `res`, `std`,
  `env_alat`, `tol`, `tgl`, `trm`, `tek`, `app`, ...). See `references/txt-format.md`.
- Structured profile raw input can use the existing generic structured keys in
  TXT, for example `points: [...]`, `std: [...]`, `components: [...]`,
  `tol: ...`, and `presentation: <variant>`. JSON values may stay on one line
  or span multiple indented lines.
- A profile may declare its own TXT keys and a row-labelled table in
  `profile.json` under `txt_input`; the parser stores them in internal JSON
  as `profile_txt.keys` and `profile_txt.tables`. Profile-specific key names,
  table layout, and interpretation belong in that profile's `notes.md`.
  `profiles/time` is the worked example: it declares `freq`,
  `display_sec`, `display_min`, `display_hr` and a `type` row table, and its
  hook converts the raw totalizer/clock data into time points.
- `presentation` is also a section key, so one tool can have `[S]` sections
  with different presentation variants. For multi-section templates, profile
  tokens are section-prefixed (`S1_`, `S2_`, ...); per-section row groups live
  in each section result's `profile_row_groups`, and the hook copies
  `profile_tokens` / `profile_row_groups` onto each `sections[]` entry so the
  renderer can expand `S1_SEC_1_DEV`-style tokens with per-section counts.
- If a new profile needs a brand-new metadata alias, section key, or table
  column name, that is a core TXT-parser change (`scripts/txt_input.py` and
  docs/tests, followed by a new core release lock), not a profile-only edit.
- `manifest.defaults` are merged under explicit input (for example `unit`,
  `quantity`, `result_mode`, `correction_method`, `input_type`).
  `presentation.default` supplies the variant when the input omits
  `presentation`.

Template binding in `profile.json`:

```json
"templates": {
  "default": "time-default",
  "variants": {
    "count_up": "time-default",
    "count_down": "time-default"
  }
}
```

- `default` is the template id used when `--template` is omitted and no
  variant matches; `variants[presentation]` wins when the input selects that
  presentation variant. `general` needs no manifest block and defaults to
  `base` (or an explicit registry template).
- Referenced ids live in the registry (`templates/<id>/template.tex`) and
  must be owned by the profile (`profile` field in `template.lock.json` /
  template header). `profile_check.py` validates these references.
- `profiles/<name>/templates/*.tex` are optional source examples copied by
  `template.py new <id> --profile <name> [--variant <v>]`; production
  templates are registered under `templates/<id>/` and locked separately with
  `template.py sync`.
- `tests/input.example.json` (or the first `tests/*.json` sample) is the
  valid sample used by `profile_check.py` and by `template.py check`/`preview`
  compile tests; it must compute `ok: true` and should exercise every
  profile token.

## Profile lifecycle and locking

Core software `general` has its own release lock: `release.lock.json` at the
skill root hashes `VERSION` and the core runtime scripts/templates listed in
`compute.CORE_RUNTIME_FILES`. After editing core files, run tests/review,
bump `VERSION`, re-lock templates with
`python scripts/template.py sync <ids> --approver "<name>"`, then run
`python scripts/release_lock.py --approver "<name>"`. `KALIBRASI_DEV=1`
bypasses the core gate for development only.

- **Development phase**: an AI agent may create or edit the profile folder.
  Test with `KALIBRASI_PROFILE_DEV=1` or `profile_check.py`.
- **Verification**: `python scripts/profile_check.py <name>` must pass (manifest,
  hooks, token registry, sample tests, owned registry templates). Review
  formulas and sample output manually.
- **Approval & lock**: a human runs
  `python scripts/profile_lock.py <name> --approver "<human name>"`. This
  writes `profile.lock.json` with `approved_by`, `approved_at`, version, and
  SHA-256 of runtime files (`profile.json`, `hooks.py`, `components.json`,
  `templates/*`).
- **Production gate**: `compute.py` blocks unlocked profiles and profiles whose
  locked files changed. `KALIBRASI_PROFILE_DEV=1` is development-only and must
  not be used to issue reports.
- **Templates**: register presentation templates under `templates/<id>/`
  with `template.py new <id> --profile <name> [--variant <v>]`, validate with
  `template.py check <id>`, preview with `template.py preview <id>`, and have a
  human approve with `template.py sync <id> --approver "<human name>"`. This
  writes `template.lock.json` (profile, variant, template hash, tokens,
  checker version, approver). Declare the profile default/variant
  template ids in `profile.json` under `templates`. `render.py`/`preflight.py`
  choose `--template` if given, else the input `template:` key, else the
  profile's `templates.variants[presentation]` or `templates.default` (base
  for `general`). They reject unregistered, unlocked, changed, or
  wrong-profile templates unless `KALIBRASI_TEMPLATE_DEV=1` (or
  `KALIBRASI_DEV=1`). Template locks are separate from `profile.lock.json`
  and `release.lock.json`. `template.py preview` always renders a marked
  `PREVIEW / DRAFT - NOT A CERTIFICATE`.
- **Immutability**: after locking, do not edit profile or template runtime
  files. Make a new version, re-check, human-review, and re-lock.

Every calculation sheet footer prints a version stamp from the result
(`software.version`, optional git commit, `profile_version`, `profile_lock`
hash/approver) so the validated software and profile version are traceable.

## Worked example

`profiles/time` is the reference implementation. Its profile-specific
decisions, formulas, tokens, TXT input (`points`, `display_setpoints`,
tolerance object), template binding (`templates.default`/`variants` ->
`time-default`), and notes live in `profiles/time/notes.md`; keep this
contract generic. Its `profiles/time/tests/input.example.json` is the sample
used by `profile_check.py` and by `template.py check`/`preview` compile tests.

## Adding a new profile: agent checklist

1. Decide what differs from `general`: raw input, calculation, presentation.
   If only defaults change, use `defaults` without a `compute` hook.
2. Create `profiles/<name>/` with `profile.json` (`name`, `version`,
   `result_schema_version: 1`, `defaults`, `presentation`, `tokens`,
   `templates`, `hooks`). List every profile token in `tokens.scalars` /
   `tokens.row_groups`. Set `defaults` (and `presentation.default`) to the
   values the profile owns.
3. Write `hooks.py`:
   - `validate` checks required fields/standards/certificates.
   - `compute` returns the core envelope; reuse `api` helpers for correction
     lookup, GUM, rounding.
   - Add `profile_tokens` for profile-specific template placeholders.
4. Add at least one input in `tests/` (prefer `tests/input.example.json`) and
   document expected values in `notes.md` (hand calculation for at least one
   point). This sample is used by `profile_check.py` and by
   `template.py check`/`preview` compile tests.
5. Decide the TXT input shape using core TXT keys; for structured raw points
   use `points: [...]` or declare profile keys/row table in `profile.json`
   `txt_input` and document the layout in `profiles/<name>/notes.md` (see
   `profiles/time`). Test the sample through `txt_input.parse_string` if it
   should be usable from TXT.
6. Add templates under `profiles/<name>/templates/` (`.tex`) if presentation
   differs. Use `profile_tokens` plus normal core tokens. Document exact row
   counts. Register production templates with
   `python scripts/template.py new <id> --profile <name> [--variant v]`, then
   `template.py check <id>`, `template.py preview <id>`, and
   `template.py sync <id> --approver "<human name>"`. Add the template ids to
   `profile.json` under `templates.default` / `templates.variants`.
7. Run `python scripts/profile_check.py <name>` until OK.
8. A human reviews the formulas, components, tokens, template previews, and
   sample output; then locks the profile with
   `python scripts/profile_lock.py <name> --approver "<human name>"` and
   approves each template with
   `python scripts/template.py sync <id> --approver "<human name>"`.
   Never edit locked runtime files; create a new version and re-lock.
9. Update this contract only if you add a new hook, result field, or TXT key
   schema (the latter is a core change plus release re-lock).
