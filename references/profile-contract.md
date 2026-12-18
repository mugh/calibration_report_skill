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
  profile.json          # required manifest
  hooks.py              # optional, listed in manifest.hooks
  components.json       # optional preset data (free-form)
  templates/            # optional LaTeX templates (.tex) for presentation variants
  tests/input.*.json    # sample inputs; profile_check runs them
  notes.md              # assumptions and limitations
```

Production templates are registered separately under
`templates/<id>/template.tex` with `template.lock.json` and
`input.suggested.txt`. `profile.lock.json` (when present) hashes the profile
folder including `profiles/<name>/templates/*`; template locks are separate
and belong to the template registry.

Validate with:

```bash
python scripts/profile_check.py time
```

The checker verifies manifest fields, schema version, hook functions, runs
every `tests/*.json` input through `compute.py`, and runs the full template
check on registry templates owned by that profile (tokens/markers, core +
profile registry, compile, leftover tokens, LaTeX errors, missing glyphs,
overfull boxes, suggested TXT).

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
  writes `template.lock.json` (profile, variant, template/suggested hashes,
  tokens, checker version, approver). `render.py`/`preflight.py` reject
  unregistered, unlocked, changed, or wrong-profile templates unless
  `KALIBRASI_TEMPLATE_DEV=1` (or `KALIBRASI_DEV=1`). Template locks are
  separate from `profile.lock.json` and `release.lock.json`. `template.py
  preview` always renders a marked `PREVIEW / DRAFT - NOT A CERTIFICATE`.
- **Immutability**: after locking, do not edit profile or template runtime
  files. Make a new version, re-check, human-review, and re-lock.

Every calculation sheet footer prints a version stamp from the result
(`software.version`, optional git commit, `profile_version`, `profile_lock`
hash/approver) so the validated software and profile version are traceable.

## Worked example

`profiles/time` is the reference implementation. Its profile-specific
decisions, formulas, tokens, and notes live in `profiles/time/notes.md`;
keep this contract generic.

## Adding a new profile: agent checklist

1. Decide what differs from `general`: raw input, calculation, presentation.
   If only defaults change, use `defaults` without a `compute` hook.
2. Create `profiles/<name>/` with `profile.json` (`name`, `version`,
   `result_schema_version: 1`, `defaults`, `presentation`, `tokens`, `hooks`).
   List every profile token in `tokens.scalars` / `tokens.row_groups`.
3. Write `hooks.py`:
   - `validate` checks required fields/standards/certificates.
   - `compute` returns the core envelope; reuse `api` helpers for correction
     lookup, GUM, rounding.
   - Add `profile_tokens` for profile-specific template placeholders.
4. Add at least one input in `tests/` and document expected values in
   `notes.md` (hand calculation for at least one point).
5. Add templates under `profiles/<name>/templates/` (`.tex`) if presentation
   differs. Use `profile_tokens` plus normal core tokens. Document exact row
   counts. Register production templates with
   `python scripts/template.py new <id> --profile <name> [--variant v]`, then
   `template.py check <id>` and `template.py preview <id>`.
6. Run `python scripts/profile_check.py <name>` until OK.
7. A human reviews the formulas, components, tokens, and sample output; then
   locks the profile with
   `python scripts/profile_lock.py <name> --approver "<human name>"` and
   approves each template with
   `python scripts/template.py sync <id> --approver "<human name>"`.
   Never edit locked runtime files; create a new version and re-lock.
8. Update this contract only if you add a new hook or result field.
