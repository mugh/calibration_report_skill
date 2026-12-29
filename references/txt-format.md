# Canonical TXT format

`txt_input.py` translates a compact TXT file into the canonical input JSON.
All canonical terms are English and come from `terms/core.json`; the active
profile's `terms` block supplies profile-specific keys and table words. User
terms (including legacy Indonesian aliases) are mapped through
the user's optional local naming files. There is no bundled alias default;
canonical terms are always accepted.

## Local naming

Aliases are resolved only from user files: `user/local_naming.txt` (loaded
automatically when present), then an optional `local_naming.txt` beside the
input TXT or passed with `--local-naming` (later files add to or override
earlier ones). If none exists, only canonical English terms are accepted.

```text
# top level: core input keys
manufacturer = merek, merk, pabrikan

[table]
setpoint = sp, titik
uut = inst, alat
standard = std

[values]
deviation = deviasi
correction = koreksi

[component]
divisor = pembagi
c = koefisien, sensitivitas

[time]
frequency = freq
display_seconds = display_sec

[time.table]
standard = std
uut = inst, alat
```

- Format: `canonical_term = alias one, alias two`.
- An alias may map to only one canonical term within its namespace; a
  duplicate is rejected with the file and line number.
- Unknown terms are rejected with the TXT line number. Convert mode reports all
  unknown terms at once:

```bash
python scripts/txt_input.py data.txt --convert --out data.canonical.txt
```

The original file is not modified. Convert mode translates metadata keys,
profile keys, enum values, core and profile table headers, and profile row
labels. Nested JSON blocks use canonical English field names (component fields
may also use `[component]` aliases).

## Structure

```text
# comments start with #
profile: time          # optional, default general
<report metadata>
[G optional group]
[T tool id]
<tool metadata>
<data table OR points: [...] OR [S] sections>
[S section id]
<section metadata>
<data table OR points: [...]>
```

Scopes inherit file -> `[G]` -> `[T]` -> `[S]`; the nearest value wins. A new
`[G]` resets to file scope. Tags are case-insensitive and labels are free. One
`[T]` produces one certificate report. A new metadata key must appear above the
table in the same scope; a table ends the metadata section of that scope.

## Data tables

Core tables are whitespace-separated with `.` as decimal separator. Header
names are reduced by local naming to canonical columns:

```text
setpoint uut standard1 standard2 standard3
10       10.0 6.59      6.60      6.80
```

- `setpoint` is required once.
- `uut` or `uut1 uut2 ...` (up to 10 slots).
- `standard` or `standard1 standard2 ...` (up to 10 slots).
- Slots must be numbered consecutively from 1; do not mix bare and numbered
  columns of the same side. A bare column means one reading; repeatability
  needs numbered slots or a `points:` JSON list.

Profile tables are declared in the profile `terms.table` block. For `time`:

```text
side start1 end1 start2 end2
standard 100 10000 102 10002
uut 0.3 1:01:23.1 0.5 59:20.4
```

The first word resolves to the declared label column (`type`), remaining words
resolve to declared repeat columns (`start`, `end`), and row labels resolve to
the declared row labels (`standard`, `uut`). Profiles with a table read their
own keys from the same file/group/tool scope.

## Canonical input keys

See `terms/core.json` for the complete registry (types, scope, tokens). Groups:

- Instrument (stored under `uut`): `asset_id`, `instrument_name`,
  `manufacturer`, `model`, `serial_number`, `range`, `resolution`, `setpoint`,
  `calibration_location`, `customer`, `address`, `reference`,
  `calibration_date`, `received_date`, `technician`, `approver`.
- Report metadata: `certificate_number`, `additional_reference`, `footnote`,
  `procedure`, `barometer`, `gravitation`, `iso17025_logo_file`,
  `iso17025_logo_width`, `profile`, `template`, `presentation`, `quantity`,
  `input_type`, `unit`, `result_mode`, `correction_method`, `label`.
- Coverage factor: `coverage_factor_mode`: `2` (default fixed K=2) or `dof`
  (Welch-Satterthwaite effective dof, Student t 95%); aliases `fixed2`,
  `welch_satterthwaite`; allowed report or section scope.
- Environment: `env_temperature`, `env_temperature_unit`,
  `env_temperature_resolution`, `env_temperature_cert_u`,
  `env_temperature_cert_k`; the same set for `env_humidity_*` with default unit
  `%RH`. Set `env_temperature` or `env_humidity` to `N/A` or `-` (case
  insensitive, so `n/a` is accepted) when that quantity was not recorded (for
  example on-site calibration); its report tokens render as explicit `N/A` and
  resolution/certificate values are not required for that quantity.
- Structure: `standards`, `environment_instruments`, `components`, `cmc`,
  `conformity`, `tolerance`, `conversion`, `lab`, `options`, `points`, `uut`.

`tolerance:` is a shorthand for simple conformity; `conformity:` accepts the
full JSON object. Use one of them in a scope, not both.

`conversion:` JSON is `{"from": <standard unit>, "to": <UUT unit>, "factor":
<number>, "offset": <number, optional>}`; direction is always standard -> UUT
and `to` must match `unit`. `offset` is needed for absolute temperature scales
(deg C <-> deg F) and applies only to absolute readings, not corrections or
uncertainty. Cross-dimension instrument ratios (e.g. 10 mV = 1000 A) use an
explicit `factor`; same-dimension known units derive factor/offset from the unit
registry. The report unit always stays the user's UUT unit.

## Values

| Kind | Format |
|---|---|
| `text` | free text |
| `number` | plain number with decimal point; no unit or `%` |
| `date` | `YYYY-MM-DD` or e.g. `16 Dec 2026` |
| `number_list` | space-separated numbers |
| `enum` | `result_mode`: `deviation`/`correction`; `correction_method`: `linear`/`nearest` (local value aliases allowed) |
| `standards` / `environment_instruments` | JSON list of objects, or space-separated asset ids (role set automatically) |
| `json_dict` / `json_list` | JSON object / array |
| `tolerance` | number/expression shorthand or JSON conformity object |

Multi-line JSON values are joined until brackets balance.

## `standards` object

```json
{
  "asset_id": "71355", "name": "Chill Oil Bath", "role": "standard",
  "unit": "deg C", "range": 100, "certificate_number": "621-001/...",
  "due_date": "2027-05-07", "traceability": "KAN",
  "resolution": 0.01, "cert_u": 2.7, "cert_k": 2,
  "drift": 0.01, "uniformity": 0.74, "stability": 0.09,
  "corrections": [{"setpoint": -20, "correction": -0.22}]
}
```

`role` is `standard` or `environment`; `environment_instruments:` entries get
`role: environment`. `drift` may be a number or a formula using `reading` and
`range`. Standard-domain values stay in one unit (the standard unit).

## `components` object

```json
{
  "name": "Drift Thermocouple", "type": "B",
  "value": "std.drift", "divisor": "sqrt(3)", "c": 1, "dof": "inf",
  "standard": "TC-01", "domain": "std"
}
```

Fields: `name`, `type`, `value`, `divisor`, `c`, `dof` required; `domain`
(`uut`/`std`, required when conversion is active) and `standard` optional.
Unknown fields are rejected with the component name and field name. `value`,
`divisor`, `c`, and `dof` accept numbers or safe expressions; `dof` may be
`inf`. See `references/input-schema.md` for expression names.

## `conformity`

```json
{"enabled": true, "mode": "simple", "tolerance": "5% * setpoint",
 "guard": "0", "rule_text": ""}
```

- `mode`: `simple` or `guardband` (guard required for guardband).
- `tolerance`, `guard`: number or expression using `standard`, `setpoint`, `uut`.
- One tolerance rule uses one percent basis. `ERROR_PERCENT` uses the same
  basis; default `standard`.
- `enabled` false or absent: no PASS/FAIL, `ERROR_PERCENT` basis `standard`.

## Profiles and sections

- `profile: <name>` selects a profile. Profile keys declared in `profile.json`
  `terms.keys` are written like core keys and stored in `profile_txt.keys`.
- `[S]` sections allow only keys whose registry entry includes the `section`
  scope. Report-level metadata stays at file/`[G]`/`[T]` scope.
- Multi-section templates use `S1_`, `S2_` prefixed tokens and
  `[[SECTION_BEGIN]]`/`[[SECTION_END]]` blocks.

## Convert mode output

`--convert --out FILE` writes canonical TXT. `unknown_terms[]` entries carry
`line`, `term`, `context`, `source`; add confirmed aliases to `user/local_naming.txt`
and repeat. `--check` validates only. `--out-dir` writes one input JSON per
`[T]` and prints a manifest.
