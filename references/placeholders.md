# Template placeholders

Every placeholder is `{{TOKEN}}` with uppercase letters, digits, `_` only, and
must be registered in `terms/core.json` or the active profile `terms.tokens`.
Templates are LaTeX `.tex` files; DOCX templates are rejected. Render fills the
tokens present, leaves unknown tokens as text, and reports leftover tokens as a
warning. No token is mandatory.

Production templates are registered and human-locked with `template.py`
(`new/check/preview/sync`). A custom template must be a registered, locked
`.tex`; `template.py check` validates tokens, markers, compile, glyphs,
overfull boxes, and the lock.

## Core scalar tokens

| Token | Value |
|---|---|
| `{{ASSET_ID}}` | `uut.asset_id` |
| `{{INSTRUMENT_NAME}}` | `uut.instrument_name` |
| `{{MANUFACTURER}}` | `uut.manufacturer` |
| `{{MODEL}}` | `uut.model` |
| `{{SERIAL_NUMBER}}` | `uut.serial_number` |
| `{{RANGE}}` | `uut.range` |
| `{{SETPOINT}}` | explicit `uut.setpoint`, else computed setpoint list |
| `{{RESOLUTION}}` | UUT resolution with unit |
| `{{UNIT}}` | UUT unit |
| `{{CALIBRATION_LOCATION}}` | `uut.calibration_location` (default On Site) |
| `{{CUSTOMER}}` | `uut.customer` |
| `{{ADDRESS}}` | `uut.address` |
| `{{CALIBRATION_DATE}}` | `uut.calibration_date`, formatted with user `date_format` preference (default `DD-MM-YY`) |
| `{{RECEIVED_DATE}}` | `uut.received_date`, formatted with user `date_format` preference (default `DD-MM-YY`) |
| `{{TECHNICIAN}}` | `uut.technician` |
| `{{APPROVER}}` | `uut.approver` |
| `{{QC}}` | `uut.quality_inspector` |
| `{{REFERENCE}}` | `uut.reference` |
| `{{ADDITIONAL_REFERENCE}}` | `additional_reference` (report only) |
| `{{PROCEDURE}}` | `lab.procedure` |
| `{{CERTIFICATE_NUMBER}}` | report `certificate_number` |
| `{{BAROMETER}}` | `barometer` display value |
| `{{GRAVITATION}}` | `gravitation` display value |
| `{{QUANTITY}}` | `quantity` |
| `{{INPUT_TYPE}}` | `input_type` |
| `{{RESULT_LABEL}}` | `Deviation` or `Correction` |
| `{{ENV_TEMPERATURE}}` | temperature `mean ± U unit` |
| `{{ENV_TEMPERATURE_RAW}}`, `_MEAN`, `_U`, `_UNIT`, `_N`, `_RES` | temperature details |
| `{{ENV_HUMIDITY}}` and `_RAW`, `_MEAN`, `_U`, `_UNIT`, `_N`, `_RES` | humidity details |
| `{{INSTRUMENTS}}` | all standards and environment instruments |
| `{{INSTRUMENTS_CORRECTION}}` | correction standards only |
| `{{INSTRUMENTS_ENVIRONMENT}}` | environment instruments only |
| `[[INSTRUMENTS_BEGIN]]` ... `[[INSTRUMENTS_END]]` | repeating row per instrument; see Instrument rows below |
| `{{STANDARD_LIST}}` | comma-joined correction standard `asset_id` |
| `{{STANDARD_CERTIFICATE_NUMBERS}}` | comma-joined standard certificate numbers |
| `{{TOLERANCE}}` | acceptable tolerance text (empty when conformity off) |
| `{{CONFORMITY}}` | PASS/FAIL statement; `Conformity assessment not requested.` when off |
| `{{DECISION_RULE}}` | decision rule text |
| `{{SCOPE_NOTE}}` | accreditation scope note |
| `{{FOOTNOTE}}` | footnote plus result warnings and scope note |
| `{{ISO17025_LOGO}}` | user accreditation logo image from `user/assets/` |

`{{ISO17025_LOGO}}` uses `uut.iso17025_logo_file` / input
`iso17025_logo_file` (a file name under `user/assets/` or an absolute path;
no logo is bundled with the skill; set `iso17025_logo_file` to use yours) and
`iso17025_logo_width` (default `4.2cm`). It expands to nothing when
`accreditation.show_logo` is false; templates must use this token instead of a
direct `\includegraphics` of the logo.

## Result row tokens

`{n}` is the point index `1`..`10`: `{{R{n}_<FIELD>}}`.

| Field | Value |
|---|---|
| `NO` | point number |
| `SETPOINT` | setpoint; prefixed `* ` for an out-of-scope point when the logo is shown |
| `MARK` | `*` for out-of-scope point, else empty |
| `IN_SCOPE` | `Y` or `N` |
| `STANDARD` | standard mean (UUT unit) |
| `UUT` | UUT mean |
| `CORRECTION` | total standard correction |
| `STANDARD_CORRECTED` | corrected standard mean |
| `RESULT` | deviation or correction per `result_mode` |
| `ERROR_PERCENT` | absolute deviation as percent of the tolerance basis (2 decimals) |
| `UNCERTAINTY` | reported `U`, 2 significant figures |
| `TOLERANCE` | tolerance for the point |
| `RESOLUTION` | UUT resolution |
| `STANDARD_RAW` | all standard readings, comma-joined |
| `UUT_RAW` | all UUT readings, comma-joined |
| `RAW_SIDE` | `UUT` or `Standard` |
| `RAW_COUNT` | number of readings shown |
| `RAW_MEAN` | mean of selected side |
| `RAW_UNIT` | display unit |

Raw slots: `{{R{n}_STANDARD_1}}`..`_10`, `{{R{n}_UUT_1}}`..`_10`, and generic
`{{R{n}_RAW_1}}`..`_10`. Slots beyond the reading count render `-`. Generic
`RAW_*` tokens show the side that repeats; when both sides repeat the UUT is
selected and the renderer warns. Use explicit tokens to show both sides.

`ERROR_PERCENT` is always positive: `|deviation| / basis * 100`. Its basis is
the single percent basis of the tolerance rule (`standard`, `setpoint`, or
`uut`); default `standard` when the tolerance is absolute or conformity is off.

## Instrument rows

Wrap repeated instrument rows in an instrument block:

```latex
[[INSTRUMENTS_BEGIN]]
{{INST_NAME}} & {{INST_ASSET_ID}} & {{INST_CERTIFICATE}} & {{INST_DUE_DATE}} & {{INST_TRACEABILITY}} \\
[[INSTRUMENTS_END]]
```

The renderer repeats the block once per instrument and fills these bare tokens:

| Token | Value |
|---|---|
| `{{INST_NAME}}` | instrument name |
| `{{INST_ASSET_ID}}` | asset id |
| `{{INST_CERTIFICATE}}` | certificate number |
| `{{INST_DUE_DATE}}` | certificate due date |
| `{{INST_TRACEABILITY}}` | traceability |
| `{{INST_ROLE}}` | `standard` or `environment` |

Role-filtered variants: `[[INSTRUMENTS_BEGIN:standard]]` repeats correction
standards only; `[[INSTRUMENTS_BEGIN:environment]]` repeats environment
instruments only; bare `[[INSTRUMENTS_BEGIN]]` repeats all. A block with no
matching instrument renders nothing. The older `{{INSTRUMENTS}}`,
`{{INSTRUMENTS_CORRECTION}}`, and `{{INSTRUMENTS_ENVIRONMENT}}` text-list tokens
still work unchanged. Indexed `{{INST<n>_<FIELD>}}` tokens also work outside a
block for fixed layouts.

## Sections

Prefix tokens with `S<n>_` (first section `S1_`). Section extras:
`{{S1_ID}}`, `{{S1_LABEL}}`, `{{S1_QUANTITY}}`, `{{S1_UNIT}}`,
`{{S1_STANDARD_UNIT}}`, `{{S1_NUMBER}}`, `{{S1_COUNT}}`,
`{{S1_RESULT_MODE}}`, `{{S1_PROFILE}}`, `{{S1_K_LABEL}}` (`K=2` or
`K=dof`). Any scalar or row token can be section-prefixed.

Wrap a block in `[[SECTION_BEGIN]]`/`[[SECTION_END]]`; write the block with
`S1_` tokens and the renderer clones it per section. Each cloned section starts
on a new page unless the template meta sets `section_sep=space`. Rows whose
point index exceeds the section count are removed.
Use `[[SECTION_BEGIN:<profile>]]` to repeat only sections computed by that
profile; the cloned block keeps the section's actual `S#_` index.

A composed template declares its compatible profiles in the header, for example
`% kalibrasi-template: id=lab_field_recorder profile=general profiles=general,time`.
Token validation then accepts core plus every declared profile token.

### Repeating table rows

Wrap one row in `[[ROWS_BEGIN]]`/`[[ROWS_END]]` and write it with `R1_` tokens;
the renderer clones it per point. For a profile row group, name the group with
its trailing underscore: `[[ROWS_BEGIN:SECONDS_]]` with
`{{SECONDS_1_SETPOINT}}`, `{{SECONDS_1_DEVIATION}}`, etc. The row count comes
from `result.profile_row_groups`.

## Profile tokens

Profile tokens must be declared in `profile.json` `terms.tokens.scalars` and
must start with the uppercase profile name and `_` (for example `TIME_`). Row
groups are declared in `terms.tokens.row_groups` with allowed fields. The
`time` profile defines:

- Scalars: `TIME_FREQUENCY`, `TIME_ACCEPTABLE_TOLERANCE`,
  `TIME_TOLERANCE_VALUE`, `TIME_LABEL`, `TIME_RELATIVE_ACCURACY_PERCENT`,
  `TIME_ABSOLUTE_ACCURACY_S_PER_MIN`, `TIME_UNCERTAINTY`, `TIME_K`.
- Row groups: `TABLE_` with fields `SECOND_SETPOINT`, `SECOND_DEVIATION`,
  `MINUTE_SETPOINT`, `MINUTE_DEVIATION`, `HOUR_SETPOINT`, `HOUR_DEVIATION`;
  `RAW_` with fields `NO`, `STANDARD_START`, `STANDARD_END`, `UUT_START`,
  `UUT_END`.
- The profile template uses `[[SECTION_BEGIN]]`/`[[SECTION_END]]` with `S1_`
  tokens; absent sections are not rendered.

## Fill behaviour

- Only tokens present in the template are filled.
- A token with no value stays in the output as literal escaped text, is listed
  in `leftover_tokens`, and triggers a warning. Ask the user for the value or
  remove the token.
- No row, column, or section is invented for a custom template.
- A `.tex` with no placeholders compiles as-is.
- Fixed table rows are auto-trimmed when each row is on its own line; use row
  blocks for reliable repetition.
- Multi-section input fills section-prefixed copies of every token; unprefixed
  result tokens point at section 1 and should not be used in multi-section
  templates.
