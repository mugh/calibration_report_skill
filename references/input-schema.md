# Input schema and arithmetic

Compact `[G]/[T]/[S]` TXT input (see `references/txt-format.md`) is the
preferred authoring format; `txt_input.py` translates it into this JSON shape.
TXT-parsed input may carry a `_txt` provenance block (`keys`, `key_uses`,
`tables`, `columns`) used only by `preflight.py` for TXT key/column hints;
compute/render ignore it. JSON input remains fully supported without `_txt`.

## Top level

| Field | Type | Notes |
|---|---|---|
| `profile` | string | `general` (default) or a profile name under `profiles/<name>/`. See `references/profile-contract.md`. |
| `template` | string | Optional. Registry template id or path for this report; must belong to the active profile. Overrides the profile default when `--template` is not passed; see `references/profile-contract.md`. |
| `presentation` | string | Optional profile presentation variant (for example `count_up` / `timing_accuracy` for `time`); selects the variant template when registered. |
| `uut` | object | Instrument being calibrated. |
| `standards` | array | Standards and environment recorders. |
| `points` | array | One object per setpoint. Legacy flat input: use one `sections` entry instead for multi-function work. |
| `sections` | array | Optional. One object per function or range group. When present, the top-level fields below are defaults and each section overrides them. |
| `components` | array | User-supplied uncertainty components. |
| `cmc` | array | CMC ranges for the IK, in the UUT unit. Optional. Not applied when `conversion` is active. |
| `environment` | object | `temperature` and/or `humidity`. Optional. |
| `conformity` | object | Optional. Simple acceptance or guard band; fixed tolerance or percent of setpoint. See `conformity`. |
| `tolerance` | object | Profile-hook tolerance route (for example `time` uses `{"value": 1, "unit": "s/min"}` from TXT `tol:`). Not the general conformity block; see `references/profile-contract.md`. |
| `cert_no` | string | Report certificate number for this certificate. Supplied by the user; never derived from the instrument or a standard. `lab.cert_no` is accepted as a fallback. |
| `additional_reference` | string or array | Free-text additional reference printed in the report only (`{{ADDITIONAL_REFERENCE}}`). Not looked up, validated, or used in any calculation. `uut.additional_reference` is accepted as a fallback. |
| `result_mode` | string | `deviation` or `correction`. Default `deviation`. |
| `correction_method` | string | `linear` (default) or `nearest`. Section and per-standard `correction_method` override it. Never extrapolates. |
| `conversion` | object | Optional. `{"from":"mA","to":"V","factor":500}` means `UUT = std * factor`. |
| `unit` | string | UUT unit. Default `conversion.to`, else `°C`. All report values use this unit. |
| `quantity` | string | Measured quantity for the report caption (`{{BESARAN}}`, `{{S#_BESARAN}}`, `{{S#_QUANTITY}}`). No hardcoded default; preflight flags `{{BESARAN}}` when missing. Profiles may supply a default. |
| `input_type` | string | e.g. `TC Type J`, `PT-100`, `1mA=500V`, `-`. |
| `barometer` | string | Display value, default `N/A`. |
| `gravitation` | string | Display value, default `N/A`. |
| `footnote` | string | Extra note for page 1. A scope footnote is appended automatically when the logo is shown and some points are out of scope. |
| `logo_file` | string | Optional. Accreditation logo asset file name under `assets/` (or absolute path); default `logo_iso17025.png` -> `assets/logo_iso17025.png`. `lab.logo_file` is also accepted. Templates place the logo with the `{{LOGO}}` placeholder; not a LaTeX file rewrite. |
| `logo_width` | string | Optional. LaTeX width for `{{LOGO}}`, default `4.2cm` (for example `3cm`). |
| `lab` | object | `procedure` (reference procedure; resolved with `list_ik.revisi`, e.g. `IK-T002 Rev 3`), `doc_no`, `accreditation`, `cert_no`. |
| `options` | object | `skip_blocked_points` (bool). |

### conversion

```json
"conversion": {"from": "mA", "to": "V", "factor": 500}
```

- `1 mA = 500 V` means `factor = 500`: `value_uut = value_std * factor`.
- Standard reading + standard correction stay in the standard unit. Convert
  the corrected value to the UUT unit only after adding the correction.
- Drift formulas and standard-domain uncertainty `ui` values are evaluated in
  the standard unit and stay in that unit. Their effective sensitivity
  coefficient is `c = c_template * factor` (V per mA for `1 mA = 500 V`).
  Never multiply both `ui` and `c` by the factor.
- A template's `c = 1` is valid only when standard and UUT units match. With
  conversion, recompute it; do not copy `c = 1` blindly.
- CMC does not apply when conversion is active. Leave `cmc` empty; the CMC
  scope in the original unit does not cover the converted quantity.
- Without `conversion`, UUT and standard must use the same unit.
- `unit` must match `conversion.to` when both are given.
- The report displays everything in the UUT unit. Result JSON keeps the raw
  standard-unit values under `*_raw`.

## sections

Multi-function or multi-range report: put one object per group in `sections`.

```json
{
  "profile": "general",
  "uut": {"nomet": "MM-1", "nama": "Digital Multimeter"},
  "standards": [],
  "cert_no": "KAL-2026-001",
  "sections": [
    {
      "id": "dcv",
      "label": "DC Voltage",
      "quantity": "Voltage",
      "unit": "V",
      "input_type": "DCV",
      "resolusi": 0.01,
      "points": [],
      "components": [],
      "cmc": [],
      "conformity": {}
    },
    {
      "id": "dca",
      "label": "DC Current",
      "quantity": "Current",
      "unit": "A",
      "input_type": "DCA",
      "resolusi": 0.0001,
      "points": [],
      "components": []
    }
  ]
}
```

Section fields: `id`, `label`, `quantity`, `unit`, `std_unit`, `conversion`,
`correction_method`, `result_mode`, `input_type`, `resolusi`, `range`, `points`,
`components`, `cmc`, `conformity`, `tolerance` (profile-hook route, not general
conformity), `standards`, `footnote`.

- A missing section field inherits the top-level value. An explicit `null` or
  `[]` wins, so a section can turn off a shared conversion or component list.
- `id` is a slug of `label` when omitted. Duplicate ids get `-2`, `-3`.
- `resolusi` and `range` override `uut.resolusi` and `uut.range` for that
  section.
- `standards` overrides the top-level standard list for that section. Use it
  when functions use different standard units; each section can carry the
  relevant standard object and its corrections.
- `uut`, `environment`, `lab`, `cert_no`, `barometer`, and `gravitation` stay
  common to all sections.
- A legacy flat input without `sections` becomes one section with id `general`
  and label `quantity`.
- The result JSON has `sections[]`. A single-section result also mirrors the old
  top-level keys (`points`, `overall`, `conformity`, `result_mode`,
  `conversion`). A multi-section result leaves those top-level keys empty and
  fills `sections[]` only.

## uut

`nomet`, `nama`, `merek`, `range`, `setpoint`, `sn`, `tipe`, `resolusi`
(number, in the UUT unit), `referensi`, `alamat`, `pelanggan`,
`tanggal_terima`, `tanggal_kalibrasi` (ISO `YYYY-MM-DD`), `teknisi`,
`approver`, `lokasi`, `no_cer` (the instrument's own existing certificate,
optional; `no_cert` is accepted as an alias). The report's certificate number
is top-level `cert_no`, not `uut.no_cer`.

`referensi` (TXT `ref:` / `referensi:`) and `lab.procedure` (TXT `prosedur:` /
`procedure:`) are document references. If the user supplies only the document
code (for example `IK-T002`), the agent looks up `list_ik.revisi` and writes
the resolved text (for example `IK-T002 Rev 3`) into the input before
compute/render. `additional_reference` is never looked up.

`resolusi` must be a positive number in the UUT unit. A percentage such as
`"2%"` is an anomaly, not a resolution: it blocks the compute and asks for the
numeric value. If `resolusi` is missing, result decimals follow the standard;
a component using `uut_resolution` then blocks and asks for the value.

## standards

Each entry:

| Field | Notes |
|---|---|
| `nomet` | Meter number, string or number. |
| `nama` | Display name. |
| `role` | `standard` or `environment`. |
| `unit` | Standard reading unit, e.g. `mA`. Must match `conversion.from`. |
| `range` | Optional maximum standard setpoint used, for `Range` in drift formulas. Default: max UUT setpoint / `factor`. |
| `no_cer` | Certificate number. |
| `due` | Due date, ISO. |
| `allowed` | `Y` / `N` from `list_standard`. |
| `traceable` | Traceability statement. |
| `resolusi` | Numeric standard resolution, in the standard unit. Scaled by `factor` to get UUT-unit display decimals. |
| `cert_U`, `cert_k` | Certificate expanded uncertainty (standard unit) and coverage factor. |
| `drift` | Numeric bound in the standard unit, or a formula (see below). |
| `uniformity`, `stability` | Numeric bounds in the standard unit. |
| `corrections` | `[{"setpoint": number, "koreksi": number}, ...]` in the standard unit. |

Keep every standard-domain value in one unit: `points[].std`,
`corrections[].setpoint`, `corrections[].koreksi`, `cert_U`, `drift`, and
`resolusi`. If the database stores `koreksi` in A but readings are in mA,
convert the rows to mA before writing the input.

Only `role = standard` contributes to the correction sum. `role = environment`
is a recorder: it feeds the environment block and is excluded from `u_c`.

### Drift formulas

Numeric `drift` is used directly. A text formula is evaluated in the standard
unit before conversion. Allowed tokens:

- numbers, `+ - * / ^`, parentheses
- `RDG` = mean standard reading at that setpoint
- `Range` = maximum standard setpoint used for this calibration, or
  `standard.range` when supplied
- postfix `%`: `N% = N / 100`, so `0.007% = 0.00007` (not `0.07`)

Example: `(0.004+(0.007%*RDG))` with `RDG = 0.477 mA`:

```
drift = 0.004 + 0.00007 * 0.477 = 0.00403339 mA
bound in UUT unit = 0.00403339 * 500 = 2.016695 V
```

Any other name or an invalid formula is a blocker. Ask the user; do not guess.

## points

```json
{"setpoint": 250, "uut": [250], "std": [0.477, 0.477, 0.477]}
```

- `setpoint` and `uut` are in the UUT unit.
- `std` readings are in the standard unit and are converted for display.
- Counts are independent per side. UUT 1 + standard 3 and UUT 3 + standard 1
  are both valid. Mean each side separately; the standard mean is corrected,
  then compared with the UUT mean.
- `uut_repeatability` needs at least two UUT readings; `std_repeatability`
  needs at least two standard readings. Map a template's repeatability row to
  the side that has repeats. If both sides have repeats and the template is
  ambiguous, ask which side to use.
- Optional numeric `tolerance` overrides the conformity tolerance for that
  point (fixed tolerance, or the setpoint-derived percent value). Conformity
  still requires a section/top-level `conformity.tolerance` or
  `conformity.tolerance_percent` when enabled; a point override alone does not
  satisfy that check.

## components

```json
{"name": "Resolution UUT", "type": "B", "distribution": "rectangular",
 "source": "uut_resolution", "c": 1}
```

| Field | Notes |
|---|---|
| `name` | Label shown in the budget (not in the base report). |
| `type` | `A` or `B`. |
| `distribution` | `normal`, `rectangular`, `triangular`, `u-shaped`, `none`. |
| `source` | Auto value, see below. |
| `value` | Numeric value when not using a source, in the UUT unit by default. |
| `domain` | For `fixed`: `uut` (default) or `std`. `std` values stay in the standard unit and get `c * factor`. |
| `divisor` | Explicit divisor. Overrides distribution. |
| `k` | Coverage factor for a normal distribution. |
| `c` | Template sensitivity coefficient in its original domain, default 1. Standard-domain components get effective `c = c * factor`; UUT-domain components keep `c`. |
| `dof` | Degrees of freedom. Type A from data; Type B default infinite. |
| `nomet` | Target standard when several are present. |

Sources:

| Source | Value | Divisor |
|---|---|---|
| `uut_repeatability` | `s / sqrt(n)` from UUT readings, UUT unit | 1, dof `n-1` |
| `uut_resolution` | `q / 2`, UUT unit | `sqrt(3)` |
| `std_repeatability` | `s / sqrt(n)` from standard readings, standard unit | 1, dof `n-1` |
| `std_cert` | `cert_U`, standard unit | `cert_k` |
| `std_resolution` | `q / 2`, standard unit | `sqrt(3)` |
| `std_drift` | `drift` or evaluated formula, standard unit | `sqrt(3)` |
| `std_uniformity` | `uniformity`, standard unit | `sqrt(3)` |
| `std_stability` | `stability`, standard unit | `sqrt(3)` |
| `fixed` | `value` in `domain` (default `uut`) | distribution or `divisor` |

Every `std_*` source is divided by its divisor or distribution factor and
stays in the standard unit as `ui`. Its effective sensitivity coefficient is
`c = c_template * factor`, so `c * ui` is in the UUT unit. The skill never adds
a component. If the user lists one that needs data the input does not have,
ask; do not substitute.

## cmc

```json
[{"lo": 0, "hi": 600, "u": 0.37}]
```

Values are in the UUT unit. Rows from `cakupan` may use another base unit.
When `conversion` is active, CMC does not apply: the converted calibration is
outside the original scope. Leave `cmc` empty; do not convert a CMC across the
unit change. Without conversion, CMC and setpoints use the same UUT unit. If
several ranges contain the setpoint, use the highest `u`. If none contains it,
no CMC.

A point is **in accreditation scope** when `cmc` has a range covering its
setpoint (`in_scope: true` in result JSON). Across the whole report, the
accreditation logo is kept only when `in_scope_points / total_points > 0.5`
(strictly more than 50%); otherwise `{{LOGO}}` expands to an empty string (the
logo asset is not emitted) and no rows are marked. When the logo is shown and
some points are out of scope, those rows get `* ` prepended to `R#_SP` /
`S#_R#_SP` (for example `* 40`) and the scope footnote is added. Result JSON
exposes `accreditation: {logo_file, total_points, in_scope_points,
out_of_scope_points, ratio, threshold, show_logo}` per report and per section.
The logo asset is resolved from `assets/` (`assets/logo_iso17025.png` by
default, or `logo_file`/`lab.logo_file`); templates place it with the
`{{LOGO}}` placeholder (`logo_width` defaults to `4.2cm`). Templates must
use `{{LOGO}}`; direct `\includegraphics` of a logo is not auto-hidden.

## environment

```json
"temperature": {"readings": [23.1, 23.2, 23.1], "resolusi": 0.01,
                "cert_U": 1.234, "cert_k": 2, "unit": "deg C"}
```

Exactly three components per quantity:

1. Repeatability `s / sqrt(n)`; if one reading, zero with a note.
2. Certificate `cert_U / cert_k`.
3. Resolution `(q/2) / sqrt(3)`.

No drift, uniformity, or stability in the environment budget unless the user
explicitly asks for a different model.

## conformity

Fixed tolerance, simple acceptance:

```json
{"enabled": true, "mode": "simple", "tolerance": 1.0,
 "rule_text": "..."}
```

Fixed tolerance, guard band:

```json
{"enabled": true, "mode": "guardband", "tolerance": 1.0,
 "guard": 0.43, "rule_text": "..."}
```

Percent of setpoint, per point:

```json
{"enabled": true, "mode": "simple", "tolerance_percent": 5,
 "tolerance_basis": "setpoint", "rule_text": "..."}
```

- `enabled`: boolean. `enabled=false`: no PASS/FAIL anywhere.
- Provide either `tolerance` or `tolerance_percent`, not both.
- `tolerance_percent` applies to each point's setpoint: 5% gives 0 at setpoint
  0, ±12.5 at 250, ±25 at 500. It must not be negative. Only
  `tolerance_basis: "setpoint"` is supported.
- `mode`: `simple` (default) or `guardband`. Spelling is exact: `guardband`,
  one word; the guard field is `guard`, not `guard_band`.
- `simple`: `|result| <= tolerance` is PASS.
- `guardband`: `w = guard` (numeric, required; ignored in `simple` mode); PASS
  if `|result| <= tolerance - w`, FAIL if `|result| > tolerance + w`, else
  INDETERMINATE. A free-text rule is printed but never executed.
- `% of reading` / `% rdg` tolerance is not supported; never map it to a fixed
  number or setpoint tolerance. Ask the user for clarification.
- Overall: any FAIL = FAIL; else any INDETERMINATE = INDETERMINATE; else all
  PASS = PASS.
- `rule_text` is printed as-is. Arbitrary logic is not executed.

## Arithmetic

Interpolation is linear in the standard unit between certificate points by
default. Set `correction_method` to `nearest` to use the correction at the
nearest certificate point instead (inside the certificate range only; outside
the range is still blocked). A standard may override `correction_method` on its
own object. Tie in nearest mode goes to the lower setpoint.

```
C(x) = y0 + (x - x0) * (y1 - y0) / (x1 - x0)
```

If `x` is outside `[min, max]`, the point is blocked. No clamping, no
extrapolation.

```
STD_mean_raw      = mean(std readings)                 # standard unit
C_total_raw       = sum over standards of C(STD_mean_raw)
STD_corrected_raw = STD_mean_raw + C_total_raw         # standard unit
STD_mean_uut      = STD_mean_raw * factor              # UUT unit
STD_corrected_uut = STD_corrected_raw * factor         # UUT unit
UUT_mean          = mean(uut readings)                 # UUT unit
deviation         = UUT_mean - STD_corrected_uut
correction        = -deviation
result_value      = deviation (deviation mode) or correction (correction mode)
```

Percent forms:

```
%error            = deviation  / reference * 100
%result           = result_value / reference * 100
reference         = STD_corrected_uut (standard / true value, default)
                  | setpoint (nominal)
                  | UUT_mean (indicated reading)
```

The default `%error` reference is the corrected standard (true value), which is
the usual metrological definition of relative error. Use `setpoint` when the
report is setpoint-based, for example tolerance is `% of setpoint`. A zero
reference yields `null` in JSON and `N/A` in the report.

Drift formula and standard uncertainty components:

```
drift_raw = formula(RDG=STD_mean_raw, Range=max(setpoint)/factor)
u_drift   = drift_raw / sqrt(3)                        # standard unit
c_drift   = c_template * factor                        # V per standard unit
contribution = c_drift * u_drift                       # UUT unit
```

Uncertainty:

```
u_i   = value / divisor          (Type B)
u_A   = s / sqrt(n)              (Type A)
u_c   = sqrt(sum((c_i * u_i)^2))
nu_eff = u_c^4 / sum((c_i*u_i)^4 / nu_i)
k     = t(0.975, nu_eff); k=2 when all nu_i are infinite
U     = k * u_c
```

Independence is assumed. Correlated components are not supported; ask the user
to merge them or supply a combined value.

Rounding:

- `U` is shown with 2 significant figures.
- UUT readings: UUT resolution, UUT unit.
- Standard readings and corrected standard: displayed in the UUT unit;
  decimals come from `standard.resolusi * factor`.
- Deviation/correction: the finer (more decimal places) of the UUT and
  converted standard resolutions.
- `U_report = max(U_computed, CMC)` when no conversion is active; if CMC is
  absent or conversion is active, `U_report = U_computed`.

## Result JSON

`ok`, `blockers`, `warnings`, `conversion`, `points`, `overall`,
`environment`, `conformity`, `result_mode`, `accreditation`,
`software`, `release_lock`, `profile`, `profile_version`,
`profile_locked`, `profile_lock`.

Each point: `setpoint`, `uut_readings`, `std_readings` (UUT unit),
`std_readings_raw` (standard unit), `uut_mean`, `std_mean`, `std_mean_raw`,
`corrections` (`value` raw, `value_uut`, `method`, `status`, `detail`), `std_correction`,
`std_correction_raw`, `std_corrected`, `std_corrected_raw`, `deviation`,
`correction`, `result_value`, `pct_error`, `pct_error_setpoint`,
`pct_error_std`, `pct_error_uut`, `pct_result`, `pct_result_setpoint`,
`pct_result_std`, `pct_result_uut`, `components` (`ui` in its source unit,
`c_template` original, `c` effective for the UUT unit, `domain`, `note`
records formula and sensitivity conversion), `uc`, `nu_eff`, `k`,
`U_computed`, `U_report`, `cmc`, `cmc_applied`, `in_scope`, `tolerance`,
`tolerance_percent`, `status`, `decimals`.

## Report raw-reading tokens

| Token | Value |
|---|---|
| `{{R1_S1}}`..`{{R1_S10}}` | Standard readings, converted to UUT unit; `-` beyond count |
| `{{R1_U1}}`..`{{R1_U10}}` | UUT readings; `-` beyond count |
| `{{R1_STD_RAW}}` | Standard readings comma-joined |
| `{{R1_UUT_RAW}}` | UUT readings comma-joined |
| `{{R1_RAW1}}`..`{{R1_RAW10}}` | Readings of the selected side, displayed in the UUT unit; `-` beyond count |
| `{{R1_RAW_SIDE}}` | `UUT` or `Standard` |
| `{{R1_RAW_COUNT}}` | Number of readings shown |
| `{{R1_RAW_MEAN}}` | Mean of the selected side, in the UUT unit |
| `{{R1_RAW_UNIT}}` | Display unit (the UUT unit) |
| `{{R1_UUT}}` | UUT mean |
| `{{R1_STD}}` | Standard mean (UUT unit) |

`R1_` is the row index, 1..10. The renderer fills any of these tokens present
in the template; absent tokens are ignored.

Generic `RAW` tokens follow the side that repeats: `uut_repeatability` with
more than one UUT reading selects the UUT, `std_repeatability` with more than
one standard reading selects the standard, otherwise the side that actually
repeats. Standard readings are displayed in the UUT unit. When both sides
repeat, the UUT is selected and a warning suggests explicit tokens.

The renderer warns when a row has multiple readings on a side but the template
has no raw token for that side, because only the mean appears in the report.
It also warns when the template has fewer slots than readings, because the
extra readings are not shown; a joined token such as `{{R1_STD_RAW}}` never
truncates. Full token reference: `references/placeholders.md`.

## Multi-section report

The base template holds one section. For more than one section, use a custom
LaTeX `.tex` template that fills section-prefixed tokens (`S1_`, `S2_`, ...);
DOCX templates are rejected:

```bash
python scripts/render.py --input input.json --result result.json \
  --template "template-multifungsi.tex" --out "Laporan_<nomet>_<YYYYMMDD>.pdf"
```

One block is enough. Wrap it in `[[SECTION_BEGIN]]` / `[[SECTION_END]]` and the
renderer copies it once per section, rewriting `S1_` to `S2_`, `S3_`, and so on.
A template may hold several marker blocks (for example certificate and raw-data
pages); each block is repeated. Clones after section 1 are preceded by
`\clearpage`, so each starts on a new page. Markers are removed from the output.
Without markers, the template must contain one manual block per section; a
missing block is reported as a leftover token. Data rows beyond a section's
point count are trimmed automatically (use `[[ROWS_BEGIN]] ... [[ROWS_END]]`
blocks to generate table rows reliably; see `references/placeholders.md`). See
`references/placeholders.md` for `S1_LABEL`, `S1_R1_SP`, `S1_R1_UUT`,
`S1_CONFORMITY`, and the other section tokens.

To render one section with the normal unprefixed tokens, select it by id,
label, or 1-based index:

```bash
python scripts/render.py --input input.json --result result.json \
  --section dcv --out "Laporan_dcv.pdf"
```

A multi-section template must not be the base template. The base template is
rejected because its fixed two-page layout only holds one section.

## Calculation sheet

`scripts/calc.py` builds `Laporan_<nomet>_<YYYYMMDD>_perhitungan.pdf` (LaTeX
compiled with Tectonic, or XeLaTeX fallback; no DOCX or officecli stage) from
the same input and result JSON:

```bash
python scripts/calc.py --input input.json --result result.json \
  --out "Laporan_<nomet>_<YYYYMMDD>_perhitungan.pdf"
```

Sections: instrument information, raw readings, result calculation
(correction/deviation), and uncertainty calculation. The uncertainty section
shows `ui`, its unit, `c_template`, effective `c`, `c * ui`, `u_c`, `nu_eff`,
`k`, `U` computed, CMC, and `U` report. It is calculation evidence only: no
tolerance, no PASS/FAIL, no conformity conclusion. The summary table column
Conversion Factor holds the conversion factor when conversion is active, else
`-`. A multi-section input produces one calculation document with one block per
section, plus the common instrument and standard information. It is an internal
review document, not a certificate, and it is only built when `result.ok` is
true.

## Error messages

- `Standard <nomet> certificate expired (<due>) before calibration date (<date>).`
- `Standard <nomet> reading <x> outside correction range <lo>..<hi>; extrapolation is not allowed.`
- `Standard <nomet> is not allowed for use.`
- `uut.resolusi '2%' is a percentage, not a numeric resolution in V; ask the user for the resolution.`
- `Standard <nomet> reads in 'mA' but UUT unit is 'V'; define conversion (from, to, factor).`
- `Standard <nomet> unit 'mA' does not match conversion.from 'A'.`
- `conversion.factor must be a positive number.`
- `Top-level unit 'V' does not match conversion.to 'mA'.`
- `<component>: standard drift formula '<formula>' cannot be evaluated: <reason>; ask the user for a numeric drift or confirm the formula values`
- `Conformity enabled but tolerance or tolerance_percent is missing.`
- `Provide either conformity.tolerance or conformity.tolerance_percent, not both.`
- `conformity.mode must be 'simple' or 'guardband'.`
- `Guard band mode requires a numeric conformity.guard.`
- `conformity.tolerance_percent must not be negative.`
- `conformity.tolerance_percent supports only tolerance_basis 'setpoint'.`
- `No uncertainty components supplied.`
- `Repeatability needs at least 2 UUT readings at setpoint <sp>.`
- `<component>: repeatability needs at least 2 standard readings at setpoint <sp>.`
- `CMC not applied: unit conversion is active, so the CMC scope defined in the
  original unit does not cover this calibration.` (warning, not a blocker)
- `Template tokens without values were left as-is: {{...}}` (warning, not a
  blocker)
- `Row <n>: <count> UUT readings were averaged, but the template has no UUT
  raw-reading placeholder...` (warning; raw UUT values are not shown)
- `Row <n>: the template has <slots> standard raw slots but <count> readings
  were supplied; only the first <slots> are shown...` (warning; extra raw
  values are not shown)
