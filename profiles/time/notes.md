# Time profile notes

Profile-specific contract for `profiles/time`. The generic rules live in
`references/profile-contract.md`; the token registry lives in `profile.json`
(`tokens`).

This folder is an unlocked reference example for development. Before using it
to issue reports, run `profile_check.py time`, have a human review it, then run
`profile_lock.py time --approver "<name>"`. `KALIBRASI_PROFILE_DEV=1` is for
development only.

TXT input and template binding:

- Input uses `profile: time`; structured points go in `points: [...]`
  (setpoint, frequency, uut/std `{start, end}`), and display rows come from
  `display_setpoints: {...}`. `tol: {"value": 1, "unit": "s/min"}` is routed
  to `data["tolerance"]`; use `prosedur:` for the reference procedure and
  `presentation:` for the variant.
- `profile.json` binds the default/variant template
  (`templates.default`/`templates.variants.count_up` -> `time-count_up`).
  `render.py`/`preflight.py` pick it automatically when `--template` is
  omitted; `template check/preview` compile with
  `tests/input.example.json`, and `templates/time-count_up/input.suggested.txt`
  is the fill-in guide generated from the template tokens + these defaults.

Confirmed decisions:

1. Frequency and time correction:
   - `F_eff = F + C_counter_timer + C_freq_generator`
   - `C_time = 1 / F_eff - 1 / F` (correction in seconds)
   - Example: `1/100.0026 - 1/100 = -2.599932e-7 s`.
   - Standard reading corrected directly: `D_std_corr = D_std + C_time`
     (no cycle multiplication).
2. Raw data: no separate `raw_time` field. Each point carries start/end times
   directly:
   ```json
   {
     "setpoint": 10800,
     "frequency": 100,
     "uut": {"start": 0.0, "end": 11100.0},
     "std": {"start": 0.0, "end": 10800.0}
   }
   ```
   `uut` / `std` may be one object or a list of `{start, end}` for repeats.
   Duration = `end - start`.
3. `T` divisor for relative accuracy is the **nominal setpoint duration**
   (seconds).
4. Sign: `delta_t = duration_uut - duration_std_corrected`
   (instrument minus standard).
5. Presentation variant is chosen by the user through `presentation`
   (`count_up` default, or `timing_accuracy`). Default `count_up` shows the
   setpoint table.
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

Display rows: `display_setpoints` (`second`, `minute`, `hour` lists, all
optional). Deviation = `relative * seconds` (`minute` x 60, `hour` x 3600).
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
