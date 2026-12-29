# AI runbook: create or update a template

This runbook is for the AI assistant when a user asks to build or change a
certificate template. Templates are complete LaTeX `.tex` files; runtime never
renders DOCX. A template must be registered and locked before production use.

## 1. Ask the user

- Which profile is the template for (general by default)? A template id name?
- What layout/content should change compared to an existing template or sample?
- Which placeholders are required on the certificate? Show the user the token
  reference (`references/placeholders.md`) when they ask about fields.
- For a DOCX/PDF sample or image: ask for the source (`.docx`) and, if possible,
  a PDF export for visual reference. Explain that DOCX is only a source for
  writing the `.tex`, not a runtime template.
- Does the user want one certificate (single section) or multi-section
  (`[[SECTION_BEGIN]]`/`[[SECTION_END]]`)?

Ask only for what is missing; do not invent tokens the template did not design,
and do not fill fields the user did not design.

## 2. Create the template

1. Register a starter:

   ```bash
   python scripts/template.py new <id> --profile <name> [--from file.tex | --blank]
   ```

   General templates go to `user/templates/<id>/`; profile templates go to
   `user/profiles/<name>/templates/<id>/`. No base template is shipped, so for
   `general` you must pass `--from <sample.tex>` or `--blank` (or use the
   onboarding flow with a user sample/DOCX).

2. If a DOCX source is supplied, extract its structure with the helper:

   ```bash
   python scripts/docx_extract.py sample.docx --out sample_extract.json
   ```

   It reads page size, margins, fonts, paragraphs, tables (merge/borders),
   images, and header/footer from the DOCX XML using Python's standard library.
   Use the JSON plus the PDF export as the layout reference and write the `.tex`
   yourself. Preview and check it; do not claim pixel-perfect layout from a PDF.

3. Edit the `.tex` using only tokens registered in `terms/core.json` and the
   active profile `terms.tokens` (prefix profile tokens with `<PROFILE>_`).
   Use `{{ISO17025_LOGO}}` for the accreditation logo. Markers:
   - `[[SECTION_BEGIN]]`/`[[SECTION_END]]` to repeat a block per section, or
     `[[SECTION_BEGIN:<profile>]]` for only sections using that profile;
   - `[[ROWS_BEGIN]]`/`[[ROWS_END]]` (or `[[ROWS_BEGIN:<GROUP_>]]`) to repeat a
     table row per point/profile row group;
   - `[[INSTRUMENTS_BEGIN]]`/`[[INSTRUMENTS_END]]` (or
     `[[INSTRUMENTS_BEGIN:standard]]` / `[[INSTRUMENTS_BEGIN:environment]]`) to
     repeat a block per instrument using `{{INST_NAME}}`, `{{INST_ASSET_ID}}`,
     `{{INST_CERTIFICATE}}`, `{{INST_DUE_DATE}}`, `{{INST_TRACEABILITY}}`,
     `{{INST_ROLE}}`.

## 3. Check, preview, stop for review

```bash
python scripts/template.py check <id>
python scripts/template.py preview <id> --force
```

`check` validates tokens/markers, compile, leftover tokens, LaTeX errors,
missing glyphs, overfull boxes, and lock state. `preview` writes a PDF marked
`PREVIEW / DRAFT - NOT A CERTIFICATE`; it is never delivered as a certificate.

Stop and ask the user to review the preview/layout. If tokens are missing from
the sample data, tell the user which fields the template requires; the user
decides whether to add them or remove the token from their template. Do not fill
fields the user did not design.

## 4. Lock after user/lab approval

Ask the user / lab's authorized reviewer for their approver name. This locks a
user-owned template locally; it is not core approval (only the skill maintainer
locks `release.lock.json`). Then run:

```bash
python scripts/template.py sync <id> --approver "<human name>"
```

Never invent or reuse an approver name. A human approves; the lock records the
template hash, token list, checker version, approver, and date. Any later edit
invalidates the lock and needs a new human approval.

## Common issues

- `unknown_token`: the token is not in core or profile registry. Fix the spelling
  or add the token through the profile terms (per contract), never bypass.
- `unknown row suffix` / `unknown profile row group`: use a declared row field
  or row group from the registry/manifest.
- LaTeX missing: install Tectonic (preferred) or XeLaTeX; no PDF is delivered
  without an engine.
- `leftover_tokens`: input data does not fill a token. Ask the user for the
  field or remove the token from the template.
