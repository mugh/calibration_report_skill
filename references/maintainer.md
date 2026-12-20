# Maintainer notes (not needed to produce a report)

Read this only when building/locking templates, profiles or releases, or changing skill code. Producing a report never requires it.

## Packaging and known issues

- `tests/run_tests.py`, `README.md` and `docs/` are not part of this distribution
  package. Run the tests from the development repository before any
  `release_lock.py` approval (release order below).
- `template.py preview` writes `cache/preview/` on demand; the folder is
  recreated when needed and is not shipped.
- Known issue (XeLaTeX fallback only): `template.py preview` names its temporary
  source `.preview_<pid>_<key>.tex` (leading dot). TeX Live's default
  `openout_any = p` refuses to write the `.aux` file for dot-files, so preview
  fails with `preview_compile_error` ("Not writing to .preview_...aux") when
  Tectonic is not installed. `render.py`, `calc.py` and `template.py check` are
  not affected. Workarounds: use Tectonic for previews, or rename the temporary
  file in `template_registry.py` (a locked core file: re-run tests, get human
  approval, then re-lock with `release_lock.py`).

## Templates and governance (from Requirements 5-6)

5. **Templates**: `assets/base_template.tex` is bundled as a complete LaTeX
   document for `general`. A custom user template must also be a complete LaTeX
   `.tex` file; DOCX templates are rejected. Multi-section and row-block
   templates use the marker syntax in `references/placeholders.md`.
   Production templates live in the registry (`templates/<id>/template.tex`,
   `template.lock.json`) and are managed with
   `scripts/template.py` (`list`, `show`, `new`, `check`, `preview`, `sync`);
   an unregistered, unlocked, or changed template is rejected at render time
   unless `KALIBRASI_TEMPLATE_DEV=1` or `KALIBRASI_DEV=1` (development only).
6. **Release/profile governance**: core `general` runtime files (including TXT
   parser and template registry scripts) are protected by `release.lock.json`;
   run `python scripts/release_lock.py --approver "<name>"` after tests and
   human review. Profiles must be checked, human-reviewed, and locked
   (`profile_lock.py`). Templates have their own separate
   `template.lock.json` per template; approve with
   `python scripts/template.py sync <id> --approver "<name>"` after review.
   `compute.py`/`render.py`/`calc.py` reject unlocked or modified core files
   unless `KALIBRASI_DEV=1` (development only); `compute.py` rejects unlocked
   profiles unless `KALIBRASI_PROFILE_DEV=1`; `render.py`/`preflight.py` reject
   unapproved templates unless `KALIBRASI_TEMPLATE_DEV=1` or `KALIBRASI_DEV=1`
   (development only). Calculation sheet footers print skill version/commit,
   core release lock hash/approver, and profile version/lock stamp.

## Template registry

Production certificate templates are managed by `scripts/template.py`. The
built-in `assets/base_template.tex` is still used at runtime as `base`: it is
the default template for single-section `general` reports and is protected by
`release.lock.json`. Do not remove it when registry templates live under
`templates/`. Registry layout:

```text
templates/<id>/template.tex
templates/<id>/template.lock.json
```

The template header comment `% kalibrasi-template: id=<id> profile=<profile>
variant=<variant>` records ownership fallback; the lock records the profile,
variant, template SHA-256, token list, checker version/`checked_by` tool,
date, and human approver. Template locks are
separate from `profile.lock.json` and `release.lock.json`.

```bash
python scripts/template.py list [--profile <profile>]
python scripts/template.py show <id|path>
python scripts/template.py new <id> --profile <profile> [--variant <variant>] \
  [--from <path>] [--blank] [--force]
python scripts/template.py check <id|path> [--profile <profile>] [--no-compile]
python scripts/template.py preview <id|path> [--profile <profile>] [--force]
python scripts/template.py preview --profile <profile> | --all
python scripts/template.py sync <id> [<id>...] [--profile <profile> | --all] \
  [--approver "<Human Name>"] [--date YYYY-MM-DD] [--note "..."] [--no-compile]
```

- `new` copies a profile template from `profiles/<profile>/templates/`
  (matching `--variant` when possible), else the base template for `general`
  or a generated profile starter; `--blank` creates a minimal document;
  `--from` copies an existing `.tex`. It never locks.
- `check` validates tokens and markers against the core + profile registry,
  compiles the sample data, rejects leftover tokens, LaTeX errors, missing
  glyphs, and overfull boxes, and reports hash/token list/checker version/
  approver lock state. Exit code 0 = pass, 1 = fail, 2 = usage/setup error. JSON output is
  always printed.
- `preview` renders the sample data with a visible
  `PREVIEW / DRAFT - NOT A CERTIFICATE` banner into
  `cache/preview/<id>/<template+data hash>/preview.pdf` and `preview.png`
  (plus `preview-N.png` for later pages). Cached results are reused unless
  `--force`; never deliver a preview as a certificate.
- `sync` runs the check and writes `template.lock.json` only when
  `--approver "<human name>"` is supplied. Without an approver it never locks;
  it only warns when a re-lock is needed. **Never invent or reuse an approver
  name**: ask a human to approve, then run sync with their name.
- Runtime gate: `render.py` and `preflight.py` call
  `template_registry.verify_template` for the template and active profile.
  Unregistered, unlocked, changed, or wrong-profile templates are rejected in
  production. Development bypass: `KALIBRASI_TEMPLATE_DEV=1` (or
  `KALIBRASI_DEV=1`), which must not be used to issue reports.
- Template selection when `--template` is omitted: use the input `template:`
  key if set, else the profile manifest `templates.variants[presentation]`
  or `templates.default` (for `general`, default is `base`). Override only
  with a template registered/locked for the active profile.
- Template names change as templates are added or locked. Run
  `python scripts/template.py list` to get the current set (`id`, `profile`,
  `variant`, lock status) and match the user's request against that output
  instead of a remembered list. To inspect a template's tokens or markers, run
  `python scripts/template.py show <id>` instead of opening
  `templates/<id>/template.tex`.
- Release order: bump `VERSION`, run tests, obtain human approval, run
  `python scripts/template.py sync <ids> --approver "<human>"` to re-lock
  templates with the new checker version, lock profiles if changed
  (`profile_lock.py`), then `python scripts/release_lock.py --approver
  "<human>"`.


## Base template contract

`assets/base_template.tex` is a complete neutral LaTeX document: no letterhead,
no logo, two pages. Page 1 = certificate-style results. Page 2 = raw data
record. Its tables use `[[ROWS_BEGIN]] ... [[ROWS_END]]` blocks so the single
`R1` row expands to one row per point (max 10).

Placeholders:

- Scalars: `{{NOMET}}`, `{{NAMA}}`, `{{MEREK}}`, `{{RANGE}}`, `{{SETPOINT}}`,
  `{{SN}}`, `{{TIPE}}`, `{{RESOLUSI}}`, `{{REFERENSI}}`, `{{ALAMAT}}`,
  `{{PELANGGAN}}`, `{{TGL_TERIMA}}`, `{{TGL_KAL}}`, `{{TEKNISI}}`,
  `{{APPROVER}}`, `{{LOKASI}}`, `{{SUHU}}`, `{{RH}}`, `{{BARO}}`, `{{GRAV}}`,
  `{{SUHU_RAW}}`, `{{SUHU_MEAN}}`, `{{SUHU_U}}`, `{{RH_RAW}}`, `{{RH_MEAN}}`,
  `{{RH_U}}`, `{{BESARAN}}`, `{{INPUT_TYPE}}`, `{{UNIT}}`, `{{RESULT_LABEL}}`,
  `{{INSTRUMEN}}` (all standards), `{{INSTRUMEN_KOREKSI}}`,
  `{{INSTRUMEN_ENV}}`, `{{ADDITIONAL_REFERENCE}}`, `{{PROSEDUR}}`,
  `{{TOLERANSI}}`, `{{CONFORMITY}}`,
  `{{RULE}}`, `{{FOOTNOTE}}`, `{{DOC_NO}}`, `{{STD_LIST}}`,
  `{{CERT_NO}}`, `{{NO_CERT}}`, `{{UUT_NO_CERT}}`, `{{STD_NO_CERT}}`.
  `{{CERT_NO}}` (alias `{{NO_CERT}}`) is the report certificate number from
  top-level `cert_no`, supplied by the user and never derived.
  `{{UUT_NO_CERT}}` is the instrument's own certificate, and
  `{{STD_NO_CERT}}` the comma-joined standard certificate numbers. The base
  info table shows `Certificate No.`; `Std. Certificate` stays available for
  custom templates.
- Rows 1..10: `{{R1_NO}}`, `{{R1_SP}}`, `{{R1_STD}}`, `{{R1_UUT}}`,
  `{{R1_CORR}}`, `{{R1_CSTD}}`, `{{R1_RES}}`, `{{R1_UNC}}`,
  `{{R1_RESO}}`, then R2..R10.
  Optional per-row tolerance token: `{{R1_TOL}}` .. `{{R10_TOL}}`.
- Raw readings, rows 1..10, slots 1..10: `{{R1_S1}}`..`{{R1_S10}}` are
  standard readings (displayed in the UUT unit); `{{R1_U1}}`..`{{R1_U10}}`
  are UUT readings. `{{R1_STD_RAW}}` and `{{R1_UUT_RAW}}` are comma-joined
  lists for a single cell. Slots beyond the number of readings render `-`.
  The base raw-data table uses `{{R1_UUT_RAW}}` for the `Alat` column and
  `{{R1_S1}}`..`{{R1_S3}}` for the standard columns. More than 3 standard
  readings are truncated in the base layout; the renderer warns and points to
  `{{R1_STD_RAW}}` or extra `S` slots.
- Flexible raw tokens, rows 1..10: `{{R1_RAW1}}`..`{{R1_RAW10}}`,
  `{{R1_RAW_SIDE}}`, `{{R1_RAW_COUNT}}`, `{{R1_RAW_MEAN}}`, `{{R1_RAW_UNIT}}`.
  They follow the side that repeats that job: UUT when the UUT has repeats,
  standard when the standard has repeats, UUT when both repeat (with a
  warning). Values are displayed in the UUT unit. Use these when a template has
  one "Readings" column and the repeated side changes between jobs.
  If a template has raw tokens but no UUT raw token for a row with multiple
  UUT readings (or no standard raw token for multiple standard readings), the
  renderer reports a warning that those repeat readings are only shown as a
  mean; ask the user to add the missing token/column or accept the mean.
  When the slot count is smaller than the reading count, the extra readings
  are not shown and the renderer warns.
- Full token reference with examples: `references/placeholders.md`.

No placeholder is mandatory. The renderer fills whatever tokens the user's
`.tex` contains and leaves the rest of the LaTeX layout untouched. Fields absent
from the template stay absent; do not add rows, columns, or sections the user
did not design. A token the skill cannot fill is left in the PDF as literal
text (`\texttt`-escaped) and reported as a warning; ask the user for the value
or tell them to remove the token. Unused data rows are removed automatically:
a table row whose `R#` tokens all point past the section's point count is
deleted, so a 10-row table works for fewer points. Row blocks
(`[[ROWS_BEGIN]] ... [[ROWS_END]]`) generate exactly the needed rows and are
more reliable for multi-line LaTeX tables. If the template has fewer row
placeholders than points, the renderer warns instead of adding rows. A `.tex`
with no placeholders is compiled as-is (comments are stripped by the renderer
before parsing); say so instead of inventing fields.

