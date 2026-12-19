# Template placeholders

Every placeholder is written as `{{TOKEN}}` and is case-sensitive: uppercase
letters, digits, and `_` only. The renderer fills the tokens that exist in the
template, leaves everything else untouched, and reports leftover tokens as a
warning. No token is mandatory.

A custom template must be a complete LaTeX `.tex` document (preamble plus
`\begin{document}...\end{document}`). DOCX, PDF, or image templates are
rejected. Placeholders are parsed after LaTeX comments (`%` to end of line) are
stripped, so a placeholder inside a comment is ignored. LaTeX-escaped
placeholder/marker forms such as `\{\{TOKEN\}\}`, `[[SECTION\_BEGIN]]`, and
hidden groups like `{\tiny[[SECTION_BEGIN]]\n}\\` are normalized automatically.

Production templates are registered and human-locked via
`python scripts/template.py` (`new/check/preview/sync`); see the template
registry section in `SKILL.md` and `references/txt-format.md` for the compact
TXT input format. `template.py check` rejects unknown/malformed tokens,
unbalanced markers, leftover tokens, compile errors, missing glyphs, and
overfull boxes, and verifies `template.lock.json`.

### Accreditation logo (`{{LOGO}}`)

Use `{{LOGO}}` where the accreditation logo should appear in the template:

```latex
{{LOGO}}
```

- The renderer resolves the logo from `assets/` (default
  `assets/logo_iso17025.png`; override with `logo_file` or
  `lab.logo_file`). The placeholder expands to
  `\includegraphics[width=<logo_width>]{<asset>}` and the asset is copied
  into the LaTeX compile working directory automatically. Default
  `logo_width` is `4.2cm`; override with the top-level `logo_width` input key
  (for example `logo_width: 3cm` in TXT).
- The placeholder is empty when `result.accreditation.show_logo` is false
  (in-scope points <= 50%), and no `\includegraphics` is emitted. When the
  logo is shown and some points are out of scope, `{{FOOTNOTE}}`,
  `{{SCOPE_NOTE}}`, and `{{R{n}_SP}}`/`{{R{n}_MARK}}` show the scope note and
  `*` markers.
- Templates must use `{{LOGO}}` for the accreditation logo; direct
  `\includegraphics` of a logo file is not auto-hidden. `template.py check`
  validates `{{LOGO}}` against the core registry.

## 1. Scalar tokens

| Token | Filled with | Notes |
|---|---|---|
| `{{NOMET}}` | `uut.nomet` | |
| `{{NAMA}}` | `uut.nama` | |
| `{{MEREK}}` | `uut.merek` | |
| `{{RANGE}}` | `uut.range` | |
| `{{SETPOINT}}` | `uut.setpoint`, else the list of computed setpoints | |
| `{{SN}}` | `uut.sn` | |
| `{{TIPE}}` | `uut.tipe` | |
| `{{RESOLUSI}}` | `uut.resolusi` plus the UUT unit | |
| `{{REFERENSI}}` | `uut.referensi` | |
| `{{ADDITIONAL_REFERENCE}}` | `additional_reference` (also `uut.additional_reference`); list values join with `, ` | Report text only; not used in any calculation. `-` when absent |
| `{{REFERENSI_TAMBAHAN}}` | Alias of `{{ADDITIONAL_REFERENCE}}` | |
| `{{ALAMAT}}` | `uut.alamat` | |
| `{{PELANGGAN}}` | `uut.pelanggan` | |
| `{{LOKASI}}` | `uut.lokasi` | Default `On Site` |
| `{{TGL_TERIMA}}` | `uut.tanggal_terima` | `DD-MM-YY` |
| `{{TGL_KAL}}` | `uut.tanggal_kalibrasi` | `DD-MM-YY` |
| `{{TEKNISI}}` | `uut.teknisi` | |
| `{{APPROVER}}` | `uut.approver` | |
| `{{BESARAN}}` | `quantity` (TXT: `besaran`, `qty`, `quantity`) | No hardcoded default; preflight flags it when missing. An explicit `-` or `N/A` passes. Profile default applied when available (e.g. `time` uses `Time`) |
| `{{INPUT_TYPE}}` | `input_type` | e.g. `TC Type J` |
| `{{UNIT}}` | UUT unit | From `unit` or `conversion.to` |
| `{{RESULT_LABEL}}` | `Deviation` or `Correction` | From `result_mode` |
| `{{SUHU}}` | Room temperature as `mean ± U unit` | Empty when not measured |
| `{{RH}}` | Humidity as `mean ± U %RH` | Empty when not measured |
| `{{SUHU_RAW}}` | Raw temperature readings, comma-joined | `N/A` when not measured |
| `{{SUHU_MEAN}}`, `{{SUHU_U}}`, `{{SUHU_UNIT}}`, `{{SUHU_N}}`, `{{SUHU_RES}}` | Temperature mean, reported `U`, unit, reading count, resolution | |
| `{{ENV_TEMP_RAW}}`, `{{ENV_TEMP_MEAN}}`, `{{ENV_TEMP_U}}`, `{{ENV_TEMP_UNIT}}`, `{{ENV_TEMP_N}}`, `{{ENV_TEMP_RES}}` | Aliases of the `SUHU_*` tokens | |
| `{{RH_RAW}}` | Raw humidity readings, comma-joined | `N/A` when not measured |
| `{{RH_MEAN}}`, `{{RH_U}}`, `{{RH_UNIT}}`, `{{RH_N}}`, `{{RH_RES}}` | Humidity mean, reported `U`, unit, reading count, resolution | |
| `{{ENV_RH_RAW}}`, `{{ENV_RH_MEAN}}`, `{{ENV_RH_U}}`, `{{ENV_RH_UNIT}}`, `{{ENV_RH_N}}`, `{{ENV_RH_RES}}` | Aliases of the `RH_*` tokens | |
| `{{BARO}}` | `barometer` | Display only |
| `{{GRAV}}` | `gravitation` | Display only |
| `{{INSTRUMEN}}` | One line per instrument in `standards` (correction and environment): name, nomet, certificate, due date, traceability | Separate lines (`\\` in LaTeX) |
| `{{INSTRUMEN_KOREKSI}}` | Same, correction standards only (`role: "standard"`) | |
| `{{INSTRUMEN_ENV}}` | Same, environment recorders only (`role: "environment"`, e.g. thermohygrometer) | `N/A` when none |
| `{{STD_LIST}}` | Comma-joined standard nomet numbers | |
| `{{PROSEDUR}}` | `lab.procedure` | |
| `{{TOLERANSI}}` | `Acceptable tolerance: ± ...` | Empty when conformity is off |
| `{{CONFORMITY}}` | `PASS [X] FAIL [ ]` and similar | `Conformity assessment not requested.` when off |
| `{{RULE}}` | Decision rule text | Empty when conformity is off |
| `{{FOOTNOTE}}` | `footnote` plus `result.warnings`; adds `* Setpoint not part of accreditation scope` when the logo is shown and some points are out of scope | One paragraph |
| `{{SCOPE_NOTE}}` | `* Setpoint not part of accreditation scope` or empty | When logo is shown and out-of-scope points exist |
| `{{ACCREDITATION_NOTE}}` | Alias of `SCOPE_NOTE` | |
| `{{DOC_NO}}` | `lab.doc_no` | |
| `{{LOGO}}` | Accreditation logo image from `assets/` (`\includegraphics[width=...]{...}`) | Empty when `show_logo` is false; copy the asset into the compile work directory; see logo section above |
| `{{CERT_NO}}` | Report certificate number from `cert_no` (also `lab.cert_no`), supplied by the user | `-` when absent; never derived from the instrument or a standard |
| `{{NO_CERT}}` | Alias of `{{CERT_NO}}` | |
| `{{UUT_NO_CERT}}` | `uut.no_cer` (also accepts `uut.no_cert`): the instrument's own certificate | `-` when absent |
| `{{STD_NO_CERT}}` | Certificate numbers of all correction standards | Comma-joined, `-` when absent |

Environment standards (`role: "environment"`) are included in `{{INSTRUMEN}}`
and listed separately in `{{INSTRUMEN_ENV}}`. They are excluded from
`{{INSTRUMEN_KOREKSI}}`, `{{STD_LIST}}`, and `{{STD_NO_CERT}}` because they do
not contribute a correction.

## 2. Result row tokens

`{n}` is the point index, `1`..`10`. Row 1 uses `R1_`, row 2 uses `R2_`, and
so on.

| Token | Filled with | Unit |
|---|---|---|
| `{{R{n}_NO}}` | Point number | - |
| `{{R{n}_SP}}` | Setpoint; prefixed with `* ` (e.g. `* 40`) when the logo is shown and the point is out of accreditation scope | UUT |
| `{{R{n}_MARK}}` | `*` for an out-of-scope point when logo shown, else empty | - |
| `{{R{n}_IN_SCOPE}}` | `Y` if CMC/scope covers the setpoint, else `N` | - |
| `{{R{n}_STD}}` | Standard mean | UUT (converted when `conversion` is active) |
| `{{R{n}_UUT}}` | UUT mean | UUT |
| `{{R{n}_CORR}}` | Total standard correction | UUT |
| `{{R{n}_CSTD}}` | Corrected standard mean | UUT |
| `{{R{n}_RES}}` | Deviation or correction, per `result_mode` | UUT |
| `{{R{n}_PCTERR}}` | Deviation as % of corrected standard (true value) | % |
| `{{R{n}_PCTERR_STD}}` | Same as `PCTERR` | % |
| `{{R{n}_PCTERR_SP}}` | Deviation as % of setpoint | % |
| `{{R{n}_PCTERR_UUT}}` | Deviation as % of UUT mean (indicated reading) | % |
| `{{R{n}_PCTRES}}` | Result as % of corrected standard; follows `result_mode` | % |
| `{{R{n}_PCTRES_STD}}` | Same as `PCTRES` | % |
| `{{R{n}_PCTRES_SP}}` | Result as % of setpoint | % |
| `{{R{n}_PCTRES_UUT}}` | Result as % of UUT mean | % |
| `{{R{n}_UNC}}` | Reported `U`, 2 significant figures | UUT |
| `{{R{n}_TOL}}` | Tolerance for that point | UUT |
| `{{R{n}_RESO}}` | UUT resolution | UUT |

`PCTERR` always uses the error sign: `deviation = UUT mean - corrected
standard`. `PCTRES` uses the displayed result, so in `correction` mode its sign
is flipped. Percent tokens use 2 decimals and print `N/A` when the reference is
zero. For multi-section templates prefix the token, for example
`{{S1_R1_PCTERR}}`.

Any template removes unused data rows. A table row whose `R#` tokens all point
past the section point count is deleted (for example `R5`..`R10` when 4 points
are supplied). This applies to base and custom templates, single and
multi-section. If the template has fewer rows than points, the renderer warns
and the extra points are not shown.

## 3. Raw-reading tokens

Each setpoint can have its own number of readings, and the two sides are
independent. Standard 3 + UUT 1 and standard 1 + UUT 3 are both valid.

### Explicit side tokens

| Token | Filled with |
|---|---|
| `{{R{n}_S1}}`..`{{R{n}_S10}}` | Standard readings, one per slot, in the UUT unit after conversion |
| `{{R{n}_U1}}`..`{{R{n}_U10}}` | UUT readings, one per slot |
| `{{R{n}_STD_RAW}}` | All standard readings, comma-joined in one cell |
| `{{R{n}_UUT_RAW}}` | All UUT readings, comma-joined in one cell |

Slots beyond the number of readings render as `-`.

Use explicit tokens when both sides can have repeats and the report must show
both sets.

### Generic side tokens

Use these when the repeated side changes from job to job and one column should
follow whichever side repeats. No template change is needed per job.

| Token | Filled with |
|---|---|
| `{{R{n}_RAW1}}`..`{{R{n}_RAW10}}` | Readings of the selected side, displayed in the UUT unit (standard readings are converted); `-` beyond count |
| `{{R{n}_RAW_SIDE}}` | `UUT` or `Standard` |
| `{{R{n}_RAW_COUNT}}` | Number of readings shown |
| `{{R{n}_RAW_MEAN}}` | Mean of the selected side, in the UUT unit |
| `{{R{n}_RAW_UNIT}}` | Display unit (the UUT unit) |

Side selection order:

1. A component with `source: "uut_repeatability"` and more than one UUT reading
   selects the UUT.
2. A component with `source: "std_repeatability"` and more than one standard
   reading selects the standard.
3. Otherwise the side that actually repeats is selected.
4. When both sides repeat, the UUT is selected, and the renderer warns that
   generic tokens show only one side; use explicit tokens to show both.

Example: a raw table with one "Readings" column uses `{{R1_RAW1}}`,
`{{R1_RAW2}}`, `{{R1_RAW3}}`, and `{{R1_RAW_SIDE}}` in the header. It works
whether the repeated side is the standard or the UUT.

### Warning for hidden repeats

If a row has multiple readings on a side but the template has no token for
that side, the report still renders the mean, and the renderer adds a warning:

```
Row 1: 3 UUT readings were averaged, but the template has no UUT
raw-reading placeholder ({{R1_U1}}... or {{R1_UUT_RAW}}).
```

If the template has slots but fewer than the number of readings, the extra
readings are dropped from the report and the renderer warns:

```
Row 1: the template has 3 standard raw slots but 4 readings were supplied;
only the first 3 are shown. Add slots or {{R1_STD_RAW}}.
```

Add the missing token, add more slots, or accept the warning when the mean is
enough. A joined token such as `{{R1_STD_RAW}}` never truncates.

## 4. Fill behaviour

- Only tokens present in the template are filled.
- A token with no value is left in the PDF as literal `\texttt`-escaped text,
  listed in `leftover_tokens`, and accompanied by a warning. Ask the user for
  the value or tell them to remove the token.
- No row, column, or section is added to a custom template. Fields the user did
  not design stay absent.
- A `.tex` with no placeholders is compiled as-is (LaTeX comments are stripped
  before parsing).
- The base template fits 10 points and 3 standard raw slots per row. A custom
  template can use more slots: `S1`..`S10`, `U1`..`U10`, `RAW1`..`RAW10`.
- Fixed table rows are auto-trimmed when each row is on its own source line: a
  line whose `R#` (or profile group) placeholders all point past their count is
  dropped. For multi-line LaTeX tables or generated rows, use a row block.

### Repeating table rows

Wrap one table row in `[[ROWS_BEGIN]]` / `[[ROWS_END]]` and write it with `R1_`
tokens:

```latex
[[ROWS_BEGIN]]
{{R1_NO}} & {{R1_SP}} & {{R1_UUT}} & {{R1_RES}} \\
\hline
[[ROWS_END]]
```

The renderer copies the enclosed block once per point in the current section,
rewriting `R1_` to `R2_`, `R3_`, etc., so the block generates exactly the needed
rows. For a profile row group, name the group in the marker with its trailing
underscore, for example `[[ROWS_BEGIN:SEC_]]` with `{{SEC_1_SP}}` and
`{{SEC_1_DEV}}`; the row count comes from `result.profile_row_groups`. If the
count is zero, the block is removed. Put each marker on its own line, outside
LaTeX comments. The base template uses row blocks on both pages.

## 5. Multi-section tokens

A multi-section input fills a section-prefixed copy of every token. The prefix
is `S<n>_`, where `n` is the section order in the input, starting at 1.

| Token | Filled with |
|---|---|
| `{{S1_ID}}` | Section id |
| `{{S1_LABEL}}` | Section label |
| `{{S1_QUANTITY}}` | Quantity of the section |
| `{{S1_UNIT}}` | UUT unit of the section |
| `{{S1_STD_UNIT}}` | Standard unit of the section |
| `{{S1_NO}}` | Section number |
| `{{S1_COUNT}}` | Number of points in the section |
| `{{S1_RESULT_MODE}}` | `deviation` or `correction` |
| `{{S1_R1_SP}}` ... | Any row token from section 1, with the `S1_` prefix |
| `{{S1_CONFORMITY}}`, `{{S1_TOLERANSI}}`, `{{S1_RULE}}` | Any scalar or result token, with the prefix |

Example block for the first section:

```text
{{S1_LABEL}} ({{S1_QUANTITY}}) - {{S1_UNIT}}
{{S1_R1_SP}}  {{S1_R1_UUT}}  {{S1_R1_STD}}  {{S1_R1_RES}}  {{S1_R1_UNC}}
{{S1_CONFORMITY}}
```

Common metadata (`{{CERT_NO}}`, `{{NAMA}}`, `{{NOMET}}`, environment) stays
unprefixed. Unprefixed result tokens still point at section 1 for backward
compatibility, but a multi-section template should always use the prefix.

### Repeating one block

A plain LaTeX document has no template loop, so without markers the template
needs one block per section. Wrap one block in markers and the renderer repeats
it for the number of sections in the input. A template may contain several
marker-delimited blocks (for example one on the certificate page and one on the
raw-data page); each block is repeated for every section.

```text
[[SECTION_BEGIN]]
{{S1_NO}}. {{S1_LABEL}} - {{S1_QUANTITY}} ({{S1_UNIT}})
{{S1_R1_SP}}  {{S1_R1_UUT}}  {{S1_R1_STD}}  {{S1_R1_RES}}  {{S1_R1_UNC}}
{{S1_CONFORMITY}}
[[SECTION_END]]
```

- Put each marker on its own line in the body, outside LaTeX comments. Every
  `[[SECTION_BEGIN]]` needs a matching `[[SECTION_END]]`.
- Write every block with `S1_` tokens only. The renderer copies each block for
  sections 2..N and rewrites the prefix. Bare row tokens such as
  `{{R1_PCTERR}}` inside a block are treated as section-local and get the same
  `S1_`, `S2_`, ... prefix.
- Clones after section 1 are preceded by `\clearpage`, so each section starts
  on a new page.
- Markers are removed from the output.
- Rows with `S#_R#` tokens beyond that section's point count are removed, so
  one 10-row table works for any number of points.
- Without markers, manual blocks are still filled as written. A section with no
  block leaves `S#_` tokens behind.

The base template holds one section. For multiple sections, use a custom
LaTeX `.tex` template with markers (or manual blocks), or render a single
section with `--section <id>`.

## 6. Minimal recipes

Certificate page, standard repeated, UUT single:

```
Standard 1 {{R1_S1}}  Standard 2 {{R1_S2}}  Standard 3 {{R1_S3}}
UUT {{R1_UUT}}
```

Certificate page, UUT repeated, standard single:

```
Standard {{R1_STD}}   UUT 1 {{R1_U1}}  UUT 2 {{R1_U2}}  UUT 3 {{R1_U3}}
```

One flexible raw column:

```
{{R1_RAW_SIDE}} readings: {{R1_RAW1}}, {{R1_RAW2}}, {{R1_RAW3}}
mean {{R1_RAW_MEAN}} {{R1_RAW_UNIT}} (n = {{R1_RAW_COUNT}})
```

Both sides repeated, both shown:

```
Standard: {{R1_STD_RAW}}      UUT: {{R1_UUT_RAW}}
```
