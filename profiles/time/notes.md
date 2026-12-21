# Time profile notes

Profile-specific contract for `profiles/time`. The generic rules live in
`references/profile-contract.md`; the token registry lives in `profile.json`
(`tokens`).

This folder is an unlocked reference example for development. Before using it
to issue reports, run `profile_check.py time`, have a human review it, then run
`profile_lock.py time --approver "<name>"`. `KALIBRASI_PROFILE_DEV=1` is for
development only.

TXT input and template binding:

- Input uses `profile: time` and profile-declared TXT keys:
  `freq` (test frequency in Hz, one value per report; also used for the
  certificate correction lookup and `C_time`), and optional display keys
  `display_sec`, `display_min`, `display_hr` (space-separated setpoint lists).
- Raw data table under `[T]` (row labels `std` and `inst`, repeat pairs
  `startN endN`):

  ```text
  profile: time
  nama: Stopwatch Digital
  merek: Extech
  tipe: 365535
  sn: A123456
  range: 0 - 24 h
  tgl: 2026-12-16
  tek: Teknisi
  app: Approver
  res: 0.01
  freq: 1000
  display_sec: 1 30 60
  display_min: 10 30 60
  display_hr: 1 3
  presentation: count_up
  std: [certificate JSON as usual]
  components: [user components as usual]
  tol: {"value": 1, "unit": "s/min"}
  prosedur: IK-E016 Rev 2
  [T SW-1]
  id: SW-1
  type start1 end1 start2 end2 start3 end3
  std 100 10000 102 10002 105 10005
  inst 0.3 1:01:23.1 0.5 59:20.4 1 1:02:44.55
  ```

- `count_down`: same calculation as `count_up`. The `std` row still counts up
  (start < end); the UUT `inst` row counts down (start > end). Duration uses
  the absolute difference, so `duration_uut = start - end` in that direction.
  Select it with `presentation: count_down` (template variant maps to
  `time-default`).
- Multi-section one tool (for example `count_up` and `count_down` in the same
  report): put one table under each `[S]` and set `presentation` per section:

  ```text
  [T SW-1]
  id: SW-1
  [S count_up]
  presentation: count_up
  type start1 end1 start2 end2 start3 end3
  std 100 10000 102 10002 105 10005
  inst 0.3 1:01:23.1 0.5 59:20.4 1 1:02:44.55
  [S count_down]
  presentation: count_down
  type start1 end1 start2 end2 start3 end3
  std 100 10000 102 10002 105 10005
  inst 1:01:23.1 0.3 59:20.4 0.5 1:02:44.55 1
  ```

  Shared keys (`freq`, `display_sec/min/hr`, `std`, `components`, ...) stay at
  file/`[T]` scope. The template wraps the profile tokens in the section block,
  so tokens are section-prefixed (`S1_RELATIVE_ACCURACY_PCT`,
  `S1_SEC_1_DEV`, `S2_SEC_1_DEV`, ...).

- `std` row: frequency-totalizer counts. Per repeat
  `duration_std = (end - start) / freq` seconds.
- `inst` row: UUT clock readings; one part = seconds, two parts = `MM:SS.s`,
  three parts = `H:MM:SS.ss`; `duration_uut = |end - start|` seconds.
- Repeats are matched `startN`/`endN` pairs (1..10). `setpoint` = mean UUT
  duration; `D_std` = mean standard duration.
- The earlier structured `points: [...]` JSON input is still accepted for
  internal samples; `display_setpoints` remains as a fallback when the three
  display keys are absent.
- `tol: {"value": 1, "unit": "s/min"}` is routed to `data["tolerance"]`; use
  `prosedur:` for the reference procedure and `presentation:` for the variant.
- `profile.json` binds the default/variant templates
  (`templates.default`/`templates.variants.count_up`/`count_down` ->
  `time-default`). `render.py`/`preflight.py` pick it automatically when
  `--template` is omitted; `template check/preview` compile with
  `tests/input.example.json`, and the same template supports multi-section
  `count_up` + `count_down` reports.
- `time-default` (variant `default`) is the lab layout: page 1 instrument +
  quantity box + `In Second`/`In Minute`/`In Hour` deviation tables, page 2
  conformity/signature, page 3 raw data record with `RAW_` Start/End rows.
- `PRESENTATION_LABEL` renders `Count Up` / `Count Down` / `Timing Accuracy`
  for the chosen presentation variant. `RAW_` is a `profile_row_groups` entry
  whose fields are `NO`, `STD_START`, `STD_END`, `UUT_START`, `UUT_END` per
  repeat from the raw start/end readings.

Confirmed decisions:

1. Frequency and time correction:
   - `F_eff = F + C_counter_timer + C_freq_generator`
   - `C_time = 1 / F_eff - 1 / F` (correction in seconds)
   - Example: `1/100.0026 - 1/100 = -2.599932e-7 s`.
   - Standard reading corrected directly: `D_std_corr = D_std + C_time`
     (no cycle multiplication).
2. Raw data: no separate `raw_time` field. The TXT type table is converted to
   derived points with start/end durations; the internal JSON point shape
   remains:
   ```json
   {
     "setpoint": 10800,
     "frequency": 100,
     "uut": {"start": 0.0, "end": 11100.0},
     "std": {"start": 0.0, "end": 10800.0}
   }
   ```
   `uut` / `std` may be one object or a list of `{start, end}` for repeats.
   Duration = `end - start` for the standard; for UUT count_up
   `end - start`, for count_down `start - end` (absolute difference). For the
   TXT table, `setpoint` is the mean UUT duration and `std` counts are divided
   by `freq`.
3. `T` divisor for relative accuracy is the **nominal setpoint duration**
   (seconds).
4. Sign: `delta_t = duration_uut - duration_std_corrected`
   (instrument minus standard).
5. Presentation variant is chosen by the user through `presentation`
   (`count_up` default, `count_down`, or `timing_accuracy`; also allowed per
   `[S]` section). Default `count_up` shows the setpoint table.
6. `timing_accuracy` value is absolute accuracy in s/min:
   `relative_accuracy * 60`. `0.1 s/min` is that computed value.
7. Uncertainty components are supplied by the user in `components[]`
   (top-level or per point), exactly like the general profile; the profile
   does not hardcode components. For the camera/interval method, supply a
   `fixed` component with value 0 for hand reaction/reading capability, or omit
   them. Example:
   ```json
   "components": [
     {"name": "Resolution UUT", "source": "uut_resolution",
      "type": "B", "distribution": "rectangular"},
     {"name": "Counter timer cert", "source": "std_cert",
      "nomet": "CT-01", "type": "B", "c": -0.0001},
     {"name": "Frequency generator cert", "source": "std_cert",
      "nomet": "FG-01", "type": "B", "c": -0.0001},
     {"name": "Hand reaction", "source": "fixed", "value": 0,
      "type": "B", "distribution": "rectangular"}
   ]
   ```
   `c` is user-supplied (`-1/F^2` for frequency standard certs at that F).
   Standard sources (`uut_resolution`, `std_cert`, `std_resolution`,
   `std_repeatability`, `fixed`, ...) resolve through the core
   `resolve_component` helper. Missing components block the report.

Input standards: two standards with `role: "standard"` and
`function: "frequency_generator"` / `"counter_timer"`, each with certificate
fields and `corrections[]`. Frequency corrections use `correction_method`
default `nearest` (core also supports `linear`).

Derived values per point:

```text
D_uut       = mean(end_uut - start_uut)
D_std       = mean(end_std - start_std)
C_time      = 1 / F_eff - 1 / F
D_std_corr  = D_std + C_time
delta_t     = D_uut - D_std_corr
relative    = delta_t / setpoint_seconds
abs_s_min   = relative * 60
deviation(S) = relative * S_seconds
```

Uncertainty components are user-supplied (`components[]`), same concept as
general. Common time sources: `uut_repeatability` (UUT durations),
`std_repeatability` (standard durations), `uut_resolution`, `std_cert`
(use `c = -1/F^2` for frequency standards), and `fixed` for reaction/reading
values (set 0 for camera method). The hook only calls `api.resolve_component`
and `api.combine`; it does not add components the user did not supply.

Display rows: `display_sec`, `display_min`, `display_hr` TXT keys (mapped to
the same `second`/`minute`/`hour` lists; `display_setpoints` also works).
Deviation = `relative * seconds` (`minute` x 60, `hour` x 3600).
Row tokens and counts:

- `SEC_<n>_SP`, `SEC_<n>_DEV` (seconds)
- `MIN_<n>_SP`, `MIN_<n>_DEV` (minutes)
- `HOUR_<n>_SP`, `HOUR_<n>_DEV` (hours)

`profile_row_groups` publishes the row count per prefix, so template tables can
carry spare rows and the renderer trims unused ones automatically.

Scalar tokens: `TIME_CORRECTION` (alias `TIME_PERIOD_CORRECTION`),
`TIME_FREQUENCY`, `TIME_F_EFF`, `TIME_DURATION`, `RELATIVE_ACCURACY`,
`RELATIVE_ACCURACY_PCT`, `ABSOLUTE_ACCURACY_S_PER_MIN`, `ABSOLUTE_ACCURACY`,
`TIMING_ACCURACY`, `U95`, `UNCERTAINTY`, `TOLERANSI`, `TOLERANCE_VALUE`,
`REFERENSI`, `PROSEDUR`, `RESOLUSI`.

Calculation sheet: `calc` hook emits narrative paragraphs (no fixed tables):
instrument/standard info, per point raw start/end, frequency corrections,
`F_eff`, `C_time`, `D_std_corr`, `delta_t`, relative/absolute accuracy, each
display setpoint deviation, then per point component lines (`ui`, `c`,
`c * ui`, `dof`), `u_c`, `nu_eff`, `k`, `U`, `U report`. Environment raw/mean/U
is appended when present.

Uncertainty samples (the components in `tests/input.example.json`) are only a
complete-case illustration. For camera/interval jobs the user may omit hand
reaction/reading components or supply them as `fixed` value 0; the profile must
never add them automatically.
