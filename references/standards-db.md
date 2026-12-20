# Standards database (step 2) and standards gate (step 3)

Use the `supabase-lab` MCP server, project `data_standar_lab`
(`qgswtzqylsgomjjlwoci`).

```sql
select nomet, nama, no_cer, due, traceable
from data_standard
where nomet in ('71355', '919892');

select nomet, nama, no_cer, due, traceable, allowed
from list_standard
where nomet in ('71355', '919892');

select besaran, urut, setpoin, koreksi, unce, resolusi, drift
from koreksi
where nomet = 71355
order by besaran, setpoin;

select besaran, koreksi
from koreksi
where nomet = 71355
  and (besaran ilike '%Uniformity%' or besaran ilike '%Stability%');

select no_ik, judul, revisi
from list_ik
order by no_ik;

select ik, setpoin, uncer, base
from cakupan
where ik like 'IK-T006%'
order by ik, setpoin;
```

Notes:

- `koreksi.besaran` includes the nomet and the measured quantity, e.g.
  `71355. Chill Oil Bath Thamson TV12LT-Deg C`. Pick the row group that matches
  the calibration quantity, not humidity or stability.
- `koreksi.drift` is sometimes a text formula such as
  `(0.015%*RDG+(0.005%*Range))` or `(0.004+(0.007%*RDG))`. Use rule 12:
  `RDG` is the standard mean reading at that setpoint and `Range` is the
  maximum standard setpoint used for the calibration. `0.007%` = `0.00007`.
  Put the formula in `standard.drift`; add `standard.range` if the lab uses a
  specific standard range instead of the maximum calibration setpoint. Any
  other symbol or ambiguous unit is a blocker; ask the user.
- Keep all standard-domain input values in one unit: `points[].std`,
  `corrections[].setpoint`, `corrections[].koreksi`, `cert_U`, `drift`, and
  `resolusi`. For example, if the standard readings are in mA, convert
  `koreksi` rows from the database A values to mA before writing the input.
- `cakupan.base` may differ from the UUT unit. When `conversion` is active,
  do not use `cakupan` CMC at all: the converted calibration is outside the
  CMC scope. Leave `cmc` empty and let `compute.py` warn. When there is no
  conversion, CMC and setpoints must use the same UUT unit.
- `koreksi_field` holds per-channel field data (`channel`, `index`, `setpoin`,
  `koreksi`, `unce`, `resolusi`). If it has rows for the standard and the
  calibration is on site, ask which channel/index applies.
- `cakupan` stores CMC as boundary pairs. Pair rows in order: row 1 = lower
  bound, row 2 = upper bound, same `uncer`. `base` is the unit. Match the exact
  IK label to the instrument's input type (for example
  `IK-T006 (TC Type J)`), not every row returned by `like 'IK-T006%'`. Ignore
  `IK-T006 (Other)` with `uncer = 0` unless the lab confirms it applies. On an
  overlapping boundary, use the higher CMC.
- Reference/procedure revision: for a document code supplied as
  `uut.referensi` (`ref:`/`referensi:`) or `lab.procedure`
  (`prosedur:`/`procedure:`) without a revision, look up `list_ik` by `no_ik`
  (base code, ignoring any suffix such as `(TC Type J)`) and read `revisi`.
  Write the resolved text back into the input before compute/render; for
  example `IK-T002` with `revisi = 3` becomes `IK-T002 Rev 3`. Require a
  single unambiguous row; if the user already supplied a revision, keep it
  and report any mismatch instead of overwriting it. If not found or the
  database is unavailable, leave the text unchanged; never invent a revision.

### 3. Gate the standards

Before computing:

- `due >= tanggal_kalibrasi`, otherwise stop and tell the user which standard
  expired and when.
- `allowed = 'Y'`, otherwise stop.
- For every setpoint, the standard reading must fall inside the certificate
  points of every `standard` role. If a point is outside, stop that point and
  ask: continue without it or stop the report. Do not clamp, do not
  extrapolate.
