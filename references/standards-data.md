# Standards data contract (step 2)

The skill does not assume a particular database, table name, or MCP server.
Standards data comes from the user's chosen source (see
`references/standards-sources.md` and `user/standards_source.md`). Whatever the
source, the AI must obtain and validate the datasets below before computing,
then write the canonical keys into the input TXT/JSON.

## Datasets needed

### 1. Standards and environment instruments

For each correction standard and environment recorder:

| Canonical field | Meaning |
|---|---|
| `asset_id` | Identifier shown on the certificate (database `nomet`/`asset_id`/meter number). |
| `name` | Display name. |
| `role` | `standard` (contributes correction) or `environment` (recorder only). |
| `unit` | Reading unit, e.g. `mA`, `deg C`, `Hz`. |
| `range` | Optional maximum standard setpoint used for drift formulas. |
| `certificate_number` | Certificate number. |
| `due_date` | Certificate due date, ISO `YYYY-MM-DD`. |
| `allowed` | `Y`/`N` (or YES/TRUE/1) from the controlled list. |
| `traceability` | Traceability statement. |
| `resolution` | Numeric resolution in the standard unit. |
| `cert_u`, `cert_k` | Certificate expanded uncertainty and coverage factor. |
| `drift`, `uniformity`, `stability` | Numeric bounds in the standard unit, or drift formula. |
| `correction_method` | Optional `linear`/`nearest` override per standard. |
| `function` | Profile-specific standard function (e.g. `counter_timer`). |

### 2. Certificate correction points

For each correction standard: `setpoint` and `correction` pairs in the standard
unit (database columns may be named `setpoin`, `koreksi`, etc.). Keep all points
for the matching quantity/range group. Keep every standard-domain value in one
unit: readings, correction points, `cert_u`, `drift`, `resolution`. Convert
units before writing the input if the database uses another unit.

Unit alignment: keep all standard-domain values (readings, correction points,
`cert_u`, `resolution`, `drift`, `uniformity`, `stability`) in one standard unit.
If certificate data uses another unit (e.g. corrections in V while readings are
in mV), convert the certificate values into the chosen standard unit first, then
interpolate/sum, then apply the instrument `conversion` factor (and offset for
absolute temperature scales only) to the corrected total. Different-dimension
ratios such as 10 mV = 1000 A are instrument transfer ratios and use an explicit
`conversion.factor`; unit-registry conversions like V<->mV or deg C<->deg F are
same-dimension conversions. The report stays in the user's UUT unit.

`drift` may be a numeric bound or a text formula. Formula names are `reading`
(mean standard reading at that setpoint) and `range` (maximum standard setpoint
used, or `standard.range` when supplied), with numbers, `+ - * / ^`, parentheses,
and postfix `%` (`0.007% = 0.00007`). Convert legacy names `RDG` -> `reading`
and `Range` -> `range` when writing. Any other symbol or ambiguous unit is a
blocker; ask the user.

### 3. CMC scope

`cmc` rows are `{"lo": ..., "hi": ..., "u": ...}` in the UUT unit. Sources often
store boundary pairs (lower row, upper row, same uncertainty) or range rows;
pair them in order when needed. Match the exact scope/IK label to the
instrument's input type, not every row returned by a prefix search. Ignore
explicitly excluded rows (e.g. `Other` with zero uncertainty) unless the user
confirms they apply. On overlapping ranges use the highest `u`; if no range
covers a setpoint there is no CMC for that point.

When unit conversion is active, do not use CMC at all: the converted calibration
is outside the original CMC scope. Leave `cmc` empty and let compute warn if it
is present. Without conversion, CMC and setpoints must use the same UUT unit.

### 4. Reference and procedure revisions

If the user supplies a document code (e.g. `IK-T002`) as `uut.reference`
(`reference:`) or `lab.procedure` (`procedure:`) without a revision, look up
the code's revision in the user's source and write `CODE Rev N` into the input.
Require a single unambiguous revision. If the user already supplied a revision,
keep it and report any mismatch instead of overwriting. If the lookup fails or
is ambiguous, leave the text unchanged; never invent a revision.

### 5. Optional per-channel field data

If the source has per-channel field rows (`channel`, `index`, `setpoint`,
`correction`, `uncertainty`, `resolution`), and the calibration is on site, ask
which channel/index applies. Do not silently choose one.

## Gates before computing

Core enforces these gates for every profile:

- `due_date >= calibration_date`, else blocker naming the standard and dates.
- `allowed = 'Y'` (accepted: Y, YES, TRUE, 1), else blocker naming the standard.
- For every setpoint, the standard reading must fall inside the certificate
  points of every `standard` role. Outside range blocks that point (or skips it
  with a warning when `options.skip_blocked_points` is true). Never clamp or
  extrapolate.

## Freshness and traceability

Fetch standards data fresh for each job from the configured source; do not treat
a cached copy inside the skill as authoritative because certificates, due dates,
and corrections change. Keep the per-job snapshot in the work folder for audit.
If the configured source is unavailable, stop and tell the user; never invent
corrections, CMC, or due dates.
