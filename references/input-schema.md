# Input schema and arithmetic

Compact `[G]/[T]/[S]` TXT (`references/txt-format.md`) is the preferred authoring
format; `txt_input.py` translates it into this canonical JSON shape. JSON input
is accepted directly. All field names are English and come from
`terms/core.json`.

## Top level

| Field | Type | Notes |
|---|---|---|
| `profile` | string | `general` (default) or a profile name under `user/profiles/<name>/`. |
| `template` | string | Optional template id or path; must belong to the active profile. |
| `presentation` | string | Optional profile presentation variant. |
| `uut` | object | Instrument being calibrated. |
| `standards` | array | Correction standards and environment recorders. |
| `points` | array | One object per setpoint (`setpoint`, `uut`, `std`, optional `tolerance`). |
| `sections` | array | Optional one object per function/range; missing section fields inherit top level, explicit `null`/`[]` wins. |
| `components` | array | User-supplied uncertainty components (top level or per point/section). |
| `variables` | — | Not supported. Values inside formulas come from input or from the user's answer. |
| `cmc` | array | `[{"lo": ..., "hi": ..., "u": ...}]` in the UUT unit. Omit when none or when conversion is active. |
| `environment` | object | `temperature`/`humidity`: `readings`, `resolution`, `cert_u`, `cert_k`, `unit`. |
| `conformity` | object | `enabled`, `tolerance`, `mode`, `guard`, `rule_text` (see below). |
| `conversion` | object | `{"from": std_unit, "to": uut_unit, "factor": ..., "offset": ...}`; direction standard -> UUT; `to` must match `unit`. |
| `unit`, `quantity`, `input_type`, `result_mode`, `correction_method` | scalar | Result mode `deviation`/`correction`; correction method `linear`/`nearest`. |
| `certificate_number` | string | Report certificate number supplied by the user. |
| `additional_reference`, `footnote`, `barometer`, `gravitation` | string | Report text/display values. |
| `iso17025_logo_file`, `iso17025_logo_width` | string | User-supplied logo file in `user/assets/` (or absolute path; no logo ships with the skill) and LaTeX width (default `4.2cm`). |
| `lab` | object | `procedure`, `accreditation`. |
| `options` | object | `skip_blocked_points` (bool). |

## `uut`

`asset_id`, `instrument_name`, `manufacturer`, `model`, `serial_number`,
`range`, `setpoint`, `resolution` (number, UUT unit), `reference`, `address`,
`customer`, `received_date`, `calibration_date` (ISO), `technician`, `approver`,
`calibration_location`.

`resolution` must be a positive number in the UUT unit. A percentage such as
`"2%"` is an anomaly: compute blocks and asks for the numeric value. If
`resolution` is missing, result decimals follow the standard.

## `standards`

Each entry: `asset_id`, `name`, `role` (`standard` or `environment`), `unit`,
`range` (optional maximum standard setpoint for drift formulas), `function`
(profile-defined, e.g. `counter_timer`), `certificate_number`, `due_date`,
`traceability`, `resolution`, `cert_u`, `cert_k`, `drift`,
`uniformity`, `stability`, `correction_method`, `corrections` as
`[{"setpoint": number, "correction": number}]`.

Keep every standard-domain value in one unit: `points[].std`,
`corrections[].setpoint`, `corrections[].correction`, `cert_u`, `drift`,
`resolution`. Only `role = standard` contributes corrections; `environment`
recorders feed the environment block and are excluded from `u_c`.

### Drift formulas

A numeric `drift` is used directly. A text formula is evaluated in the standard
unit before conversion. Safe expression names: `reading` (mean standard reading
at the setpoint), `range` (maximum standard setpoint, or `standard.range` when
given), numbers, `+ - * / ^`, parentheses, postfix `%` (`0.007% = 0.00007`).
Example: `(0.004+(0.007%*reading))`. Any other unknown name or invalid formula
blocks; ask the user.

## `components`

```json
{"name": "Drift Thermocouple", "type": "B",
 "value": "std.drift", "divisor": "k", "c": 1, "dof": "inf",
 "standard": "TC-01", "domain": "std"}
```

| Field | Required | Content |
|---|---|---|
| `name` | yes | Free label. |
| `type` | yes | `A` or `B`. |
| `value` | yes | Number or safe expression. |
| `divisor` | yes | Number or safe expression; must be positive. |
| `c` | yes | Sensitivity coefficient (number or expression). |
| `dof` | yes | Number, expression, or `inf`. |
| `domain` | when conversion active | `uut` or `std`. |
| `standard` | when `std.*` used with several standards | Standard `asset_id`. |

Unknown field names are rejected with the component name and field name
(`Component "Drift": unknown field "divsor"`). Missing required fields block and
ask. There is no implicit divisor, no default `c`, and no preset component
type.

### Safe expressions

Supported in `value`, `divisor`, `c`, `dof`, drift formulas, and conformity
tolerance/guard:

- numbers, `+ - * / ^`, `**` alias for `^`, parentheses, implicit multiplication
  (`0.5(100/R)^2`), postfix `%` (`5% = 0.05`).
- functions: `sqrt(x)`, `abs(x)`, `stdev(readings)`, `mean(readings)`,
  `n(readings)`.
- names: `setpoint`, `reading` (mean standard reading), `range` (standard
  range), `n` (UUT reading count), `uut.resolution`, `uut.mean`,
  `uut.readings`, `uut.stdev`, `std.cert_u`, `std.cert_k`, `std.resolution`,
  `std.drift`, `std.uniformity`, `std.stability`, `std.readings`, `std.mean`,
  `std.stdev`.

`std.*` refers to the selected standard (`standard` field, or the only
correction standard). If several standards exist and `standard` is missing, the
blocker tells you to set it. Unknown names or missing values block and name the
symbol.

Uncertainty arithmetic:

```
u_i = value / divisor
u_c = sqrt(sum((c_i * u_i)^2))
nu_eff = u_c^4 / sum((c_i*u_i)^4 / nu_i)
k = t(0.975, nu_eff); k = 2 when all nu_i are infinite or absent
U_computed = k * u_c
U_report = max(U_computed, CMC)   # no conversion active; otherwise U_computed
```

With conversion active, a component with `domain: "std"` keeps `ui` in the
standard unit and gets effective `c = c_template * factor`; `domain` is
required. `U` is shown with 2 significant figures. Decimal places for UUT,
standard, and result follow the finer UUT/standard resolution.

## `conformity`

```json
{"enabled": true, "mode": "simple", "tolerance": "5% * setpoint",
 "guard": "0", "rule_text": ""}
```

- `enabled`: boolean. False/absent: no PASS/FAIL anywhere; `ERROR_PERCENT`
  basis defaults to `standard`.
- `mode`: `simple` (default) or `guardband` (spelling exact).
- `tolerance`: number or expression using the shared percent-basis names
  `standard` (corrected standard / true value), `setpoint` (nominal), `uut`
  (UUT mean). One rule may reference at most one basis. Examples: `"1.0"`,
  `"5% * setpoint"`, `"1% * standard"`, `"0.5 + 0.2% * standard"`.
- `guard`: number or expression for guard-band width; required for `guardband`,
  ignored/optional for `simple`.
- `rule_text`: free text printed in the report, never executed.
- Decisions: `simple`: `|result| <= tolerance` PASS. `guardband`:
  `|result| <= tolerance - guard` PASS; `|result| > tolerance + guard` FAIL;
  else INDETERMINATE. Overall: any FAIL -> FAIL; else any INDETERMINATE ->
  INDETERMINATE; else all PASS -> PASS.

Per-point `tolerance` overrides only the limit and keeps the section percent
basis. If a point override references another basis, it blocks.

`ERROR_PERCENT` token = `|deviation| / basis * 100` (positive), basis from the
tolerance rule (default `standard`).

## `conversion`

```json
{"from": "mV", "to": "A", "factor": 100}
{"from": "deg C", "to": "deg F", "factor": 1.8, "offset": 32}
```

Direction is always **standard -> UUT**: `value_uut = value_std * factor + offset`.
The report/UUT unit is authoritative: `unit` (when supplied) must equal
`conversion.to`; conversion never changes UUT readings or the report unit.

- For a transducer/ratio across different dimensions (for example 10 mV = 1000 A):
  `{"from": "mV", "to": "A", "factor": 100}` (100 A per mV). `factor` is required
  and is an instrument transfer ratio, not an SI unit conversion. Example:
  standard shunt reading 10 mV and correction 0.05 mV -> corrected 10.05 mV x 100
  = 1005 A; UUT readings stay in A; report is in A.
- For same-dimension known units (V<->mV, A<->mA, deg C<->deg F, ...), the unit
  registry (`terms/core.json` `units`) derives `factor` and `offset`; an explicit
  `factor`/`offset` must match the derivation. For `deg C` -> `deg F` the derived
  conversion is factor 1.8, offset 32. `offset` applies only to absolute readings
  and means; corrections, `drift`, `resolution`, `cert_u`, `uniformity`,
  `stability`, and standard-domain `ui` are scaled by `factor` only (offset
  cancels for differences).
- Keep every standard-domain value in one unit before writing input: readings,
  certificate correction points, `cert_u`, `resolution`, `drift`, `uniformity`,
  `stability`. For example, if standard readings are in mV but the certificate
  correction is in V, convert the correction and standard certificate data to mV
  first (x1000), interpolate/sum in mV, then apply `factor` to the corrected
  total. If working in V instead, convert readings to V and use `factor` in
  A per V (100000 for 10 mV = 1000 A).
- Standard reading + correction stay in the standard unit until the corrected
  total is converted. Standard-domain uncertainty `ui` stays in the standard
  unit with effective `c = c_template * factor`; `domain` is required when
  conversion is active. Expression references must match the domain: a component
  whose expression uses `std.*`/`std` cannot declare `domain: uut`, and vice
  versa (blocker).
- Standard `unit` must match `conversion.from` (for example both `mV`), using
  unit aliases so `°C` and `deg C` match.
- Tolerance, `ERROR_PERCENT`, and all reported result tokens use the UUT unit
  (`to`); percent bases evaluate on values already converted to the UUT unit.
- CMC does not apply when conversion is active (leave `cmc` empty; compute warns
  if present). Without conversion, UUT and standard must use the same unit.
- If both sides are physically in the same unit (for example mV) but the report
  must be in another unit (for example A), standard-only conversion is not
  enough; UUT readings must be expressed in the report unit explicitly (or a
  dedicated UUT/display scaling rule is needed). Do not hide this as a standard
  conversion factor.

## `environment`

```json
{"temperature": {"readings": [23.1, 23.2, 23.1], "resolution": 0.01,
                 "cert_u": 1.234, "cert_k": 2, "unit": "deg C"}}
```

Budget per quantity: repeatability `s/sqrt(n)` (zero with note when one
reading), certificate `cert_u/cert_k`, resolution `(q/2)/sqrt(3)`. Environment
budgets are never added to calibration `u_c`. A quantity may instead have
`"readings": "N/A"` or `"-"` (case insensitive, so `"n/a"` is accepted) to mark
it as not recorded; it is omitted from the environment result, and its report
tokens render as explicit `N/A`.

## Arithmetic and rounding

```
STD_mean_raw      = mean(std readings)
C_total_raw       = sum over standards of C(STD_mean_raw)   # interpolate or nearest
STD_corrected_raw = STD_mean_raw + C_total_raw
STD_corrected_uut = STD_corrected_raw * factor
UUT_mean          = mean(uut readings)
deviation         = UUT_mean - STD_corrected_uut
correction        = -deviation
result_value      = deviation (deviation mode) or correction (correction mode)
```

Correction lookup never extrapolates: outside the certificate range blocks
(unless `options.skip_blocked_points` skips that point with a warning).
Interpolation is linear in the standard unit; `nearest` uses the nearest
certificate point, ties to the lower setpoint.

## Result JSON (internal contract)

Top level: `ok`, `blockers`, `warnings`, `profile`, `profile_version`,
`profile_locked`, `profile_lock`, `software`, `release_lock`, `sections[]`,
`accreditation`, `environment`, `options`, and for single-section reports the
section fields mirrored at top level (`points`, `uut`, `standards`, `overall`,
`conformity`, `result_mode`, `conversion`, `correction_method`, `std_unit`).

`uut`: `asset_id`, `instrument_name`, `manufacturer`, `model`, `serial_number`,
`range`, `resolution`, `decimals`, `unit`.
`standards`: `asset_id`, `name`, `role` (+ `function` when present).

Each point: `index`, `setpoint`, `uut_readings`, `std_readings`,
`std_readings_raw`, `uut_mean`, `std_mean`, `std_mean_raw`, `corrections`
(`asset_id`, `value`, `value_uut`, `method`, `status`, `detail`),
`std_correction`, `std_correction_raw`, `std_corrected`, `std_corrected_raw`,
`deviation`, `correction`, `result_value`, `error_percent`,
`error_percent_basis`, `components` (`ui`, `c`, `c_template`, `domain`, `dof`,
`note`), `uc`, `nu_eff`, `k`, `U_computed`, `U_computed_2sf`, `cmc`,
`cmc_applied`, `in_scope`, `U_report`, `U_report_2sf`, `tolerance`, `status`,
`decimals`.

`conformity` result: `enabled`, `mode`, `tolerance`, `guard`, `rule_text`,
`basis`. `accreditation`: `logo_file`, `total_points`, `in_scope_points`,
`out_of_scope_points`, `ratio`, `threshold`, `show_logo`. The logo is shown
when in-scope points / total points > 0.5; out-of-scope rows get `* ` and the
scope footnote when the logo is shown.
