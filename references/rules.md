# Hard rules

Numbering is stable: scripts, references and error messages cite these by number.

1. Never extrapolate a correction. A reading outside the certificate range is
   a blocked point. Ask the user: continue without that point, or stop.
2. An expired standard certificate stops the whole report. "Expired" means
   `data_standard.due` is earlier than the calibration date. Also enforce
   `list_standard.allowed = 'Y'`.
3. Uncertainty components come from the user. Do not add a component the user
   did not list. Ask when a value, distribution, or sensitivity coefficient is
   unclear.
4. Report `U` with 2 significant figures. Instrument and standard readings use
   their own resolution. Deviation/correction uses the finer of the two.
5. If the computed `U` is smaller than the CMC for that IK and setpoint, report
   the CMC. If no CMC exists, report the computed `U` and write no CMC note.
   When unit conversion is active, CMC does not apply: the CMC scope is defined
   for the original unit and does not cover the converted quantity. Report the
   computed `U` and add a warning; never apply the CMC floor.
6. Environment temperature and humidity are separate budgets: repeatability,
   certificate, resolution. They are reported as mean ± U and never added to
   the calibration `u_c`.
7. Conformity is optional. Ask first. Without it, the report must not contain
   PASS/FAIL. With simple acceptance, PASS if `|result| <= tolerance`. With a
   guard band (`mode: "guardband"`), PASS if `|result| <= tolerance - w`, FAIL
   if `|result| > tolerance + w`, otherwise INDETERMINATE. `w` must be numeric
   `guard` supplied by the user; a free-text `rule_text` is printed, never
   executed. All points must PASS for an overall PASS. `% of reading` is
   unsupported; ask the user for clarification.
8. Follow the user's template. Fill only the placeholders that exist in it.
   No field is mandatory. A custom template must be a complete LaTeX `.tex`
   document; DOCX, PDF, or image templates are rejected, so ask for a `.tex`
   file. Do not claim pixel-perfect layout from a PDF.
9. Never deliver a report when `result.ok` is false.
10. The certificate report shows the final `U` only, never the component
    budget. The component budget belongs to the separate calculation sheet
    generated in step 7.
11. Unit conversion is explicit, never silent. `conversion` in the input is
    `{"from": "mA", "to": "V", "factor": 500}` for `1 mA = 500 V`, meaning
    `uut_value = std_value * factor`. Standard reading + standard correction
    stay in the standard unit and the corrected total is converted to the UUT
    unit. Standard-domain uncertainty `ui` values stay in the standard unit;
    their effective sensitivity coefficient becomes
    `c = c_template * factor` (for example `1 * 500 = 500 V/mA`). Never scale
    both `ui` and `c` by the factor. A template's `c = 1` is valid only when
    standard and UUT units are the same; with conversion, recompute `c`.
    The report displays every value in the UUT unit. No `conversion` block
    means both sides use the same unit. With conversion, the CMC floor is
    disabled (rule 5).
12. Drift formulas may be evaluated only with these symbols: `RDG` = mean
    standard reading at that setpoint, `Range` = maximum standard setpoint
    used for the calibration (or `standard.range` when supplied), numbers,
    `+ - * / ^`, parentheses, and postfix `%` where `N% = N/100` (so `0.007%`
    is `0.00007`, not `0.07`). Evaluate in the standard unit before conversion.
    Any other symbol or an invalid formula is a blocker; ask the user.
13. Ask the user when an input is anomalous instead of guessing. Examples:
    resolution written as a percentage such as `2%` (not a numeric resolution
    in the UUT unit), unit mismatch without conversion, or missing numeric
    data needed by a listed component. `compute.py` reports these as blockers.
    Ask only for the missing value, not for the component list the user
    already attached. Do not re-ask anything present in the template or the
    database.
14. Result mode defaults to `deviation` when no report example is supplied.
    Follow the example only when one is given. An uncertainty model (for
    example `CIUUT = (Ical + Ccal) - Iuut`) defines the uncertainty budget; it
    does not change the report result column or set `result_mode`.
15. Tolerance can be fixed (`conformity.tolerance`) or per setpoint
    (`conformity.tolerance_percent`, with `tolerance_basis: "setpoint"`).
    Example: `5% of setpoint` gives 0 at 0, ±12.5 at 250, ±25 at 500.
16. Reading counts are independent per side. Either the standard or the UUT
    may have 1, 2, 3, or more readings at a setpoint; neither side is assumed
    to be the repeated one. Average the readings on each side separately.
    The standard mean is corrected in the standard unit and converted to the
    UUT unit; the UUT mean is never corrected. Result = UUT mean - corrected
    standard mean. For a repeatability component, use
    `std_repeatability` when the standard has repeats and the UUT has one
    reading; use `uut_repeatability` when the UUT has repeats and the standard
    has one reading; if both sides have repeats and the template does not say
    which, ask. A source that needs repeatability from a side with only one
    reading is a blocker.
17. A multi-section report is all-or-nothing. If any section is blocked, the
    certificate is blocked. Do not issue a partial certificate with one
    function missing.
18. Accreditation logo rule: a point is in scope when it has CMC coverage
    (`cmc`/cakupan range; conversion active means out of scope). Show the logo
    only when in-scope points are strictly more than 50% of total setpoints
    across the whole report. Templates place the logo with the `{{LOGO}}`
    placeholder; the renderer resolves the file from `assets/`
    (`assets/logo_iso17025.png` by default; override with `logo_file` or
    `lab.logo_file`, width via `logo_width`, default `4.2cm`) and copies it
    into the compile working directory. If <=50%, `{{LOGO}}` expands to empty
    and no rows are marked. If shown and some points are out of scope, prepend
    `* ` to those rows' setpoint values (`* 40` via `R#_SP`, `S#_R#_SP`) and
    add the scope footnote. Templates must use `{{LOGO}}`; direct
    `\includegraphics` of a logo is not auto-hidden. Never modify the user's
    template layout; the template is user input.
19. Compact TXT input is one report PDF per `[T]` block; `[S]` blocks are
    functions/ranges of the same tool and `[G]` blocks are optional batches.
    Follow the strict order and inheritance rules in
    `references/txt-format.md`; unknown keys are rejected with the source line.
    The TXT parser only translates to internal JSON; compute/render stay the
    single path. Never silently map `% of reading` tolerance to a fixed or
    setpoint tolerance — the parser rejects it and asks for clarification.
20. A production template must be registered and locked, and pass
    `template.py check` (tokens/markers, core + profile registry, compile,
    leftover tokens, LaTeX errors, missing glyphs, overfull boxes). `template.py preview` output is a marked `PREVIEW / DRAFT - NOT A
    CERTIFICATE`; never deliver a preview as a certificate.
21. Reference and procedure document codes are resolved to their current
    revision when possible. When the user gives a code such as `IK-T002`
    (`uut.referensi`/`ref:`, or `lab.procedure`/`prosedur:`) without a
    revision, query `list_ik` in step 2 for `no_ik` and `revisi`, then write
    `IK-T002 Rev 3` into the input so every report and calculation output
    shows it. Append only for one unambiguous row with a non-empty `revisi`.
    Keep a user-supplied revision verbatim; if it differs from the database,
    tell the user instead of silently changing it. If the lookup fails or is
    ambiguous, keep the code as given and never invent a revision.
