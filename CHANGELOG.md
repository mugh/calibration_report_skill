# Changelog

## 0.9.8 (2026-12-30)

- Add `report_only` profile flag for checklist/report profiles with no
  measurement points and no uncertainty budget. TXT input does not require a
  data table, and rendering accepts an empty point list for these profiles.
- Accept `-` or `N/A` for standards input as an empty list.

## 0.9.7 (2026-12-29)

- Add `coverage_factor_mode` input (`2` default fixed K=2, `dof` uses
  Welch-Satterthwaite effective dof with Student t 95%; aliases `fixed2` and
  `welch_satterthwaite` accepted). Report-level or per-section override.
- Add core section token `{{S#_K_LABEL}}` (`K=2` or `K=dof`); templates use the
  placeholder instead of hardcoded K=2. Calculation sheet shows actual `k` and
  mode per point.

## 0.9.6 (2026-12-29)

- Conformity percentage tolerance at zero basis (for example `10% * setpoint`
  at setpoint 0) is skipped per point as `NOT_EVALUATED`, not treated as a
  missing-value blocker or fail. The point is excluded from the overall
  conformity result, and templates receive an explicit `N/A` tolerance.

## 0.9.5 (2026-12-29)

- Core composition: one report can mix section profiles. A `[S]` section may
  declare `profile: <name>`, use that profile's keys/table/tokens, and is
  dispatched to its own calculation engine while core still owns GUM/U/CMC,
  conformity, standards gates, and envelope. Sections carry their own
  standards, components, CMC, conformity, unit, resolution, and procedure.
- Template composition: template meta may declare `profiles=general,time`;
  validation merges token registries. `[[SECTION_BEGIN:<profile>]]` repeats
  only matching sections while keeping their real `S#_` index. New core token
  `{{S#_PROFILE}}`. Per-section profile row groups and calculation blocks are
  supported.
- New template `lab_field_recorder` for field recorder reports: repeated
  temperature sections plus one time profile test at the end.

## 0.9.4 (2026-12-28)

- Normalize lowercase/mixed-case `n/a` input to canonical `N/A` for text
  fields (barometer, gravitation, etc.) and environment missing markers, so
  reports show a consistent `N/A`.

## 0.9.3 (2026-12-28)

- Per-user report date format in `user/preferences.json`
  (`{"date_format": "<strftime>"}`), applied to certificate and calculation
  PDFs; defaults to `%d-%m-%y`. Onboarding asks for the preference.

## 0.9.2 (2026-12-28)

- Repeating instrument blocks `[[INSTRUMENTS_BEGIN]]` / `[[INSTRUMENTS_END]]`
  (role variants `:standard`, `:environment`) with per-instrument tokens
  `{{INST_NAME}}`, `{{INST_ASSET_ID}}`, `{{INST_CERTIFICATE}}`,
  `{{INST_DUE_DATE}}`, `{{INST_TRACEABILITY}}`, `{{INST_ROLE}}`. Indexed
  `{{INST<n>_<FIELD>}}` tokens support fixed layouts. Existing
  `{{INSTRUMENTS*}}` text-list tokens remain unchanged.

## 0.9.1 (2026-12-28)

- Environment temperature and humidity accept an explicit `N/A` (or `-`)
  marker in TXT/JSON, for example on-site calibration where the room
  condition was not recorded. The quantity is omitted from the environment
  budget and its report tokens render as explicit `N/A` so preflight passes;
  an absent environment block is still blocked.

## 0.9.0 (2026-12-25)

- Conformity at negative setpoints: tolerance and guard expressions use absolute
  percent-basis values; negative literal tolerance/guard still block.
- `ERROR_PERCENT` always positive (absolute basis); component `ui` displayed as
  a non-negative magnitude.
- Core standard gates: missing or unreadable `due_date` and `calibration_date`
  block; `allowed` field removed from gates, calculation sheet, schema, examples
  and docs.
- Safe expression evaluator converts overflow / power errors / non-finite
  results into blockers naming the component or tolerance field.
- Unit conversion helpers restored (`units_same`, `derive_affine`) with
  conversion tests (`mV -> A`, `deg C -> deg F`, corrections, rejections).
- Test suite added under `tests/` (stdlib unittest, outside the locked package).
- README workflow aligned with ISO/IEC 17025 section; outputs named
  `Report_<asset_id>_<YYYYMMDD>.pdf` and `_calculation.pdf`; user-owned logos
  under `user/assets/` (no bundled logo); MPL-2.0 license.
