# AI onboarding (one-time skill setup)

Use this runbook on first use, or whenever `user/standards_source.md` is missing
or has `status: draft`. The goal is that later sessions reuse the user's own
configuration without asking the same setup questions again.

Check first:
- Does `user/standards_source.md` exist with `status: configured`? If yes, use
  it and skip this onboarding (continue with the report workflow).
- Does `user/local_naming.txt` exist? If yes, it is loaded automatically by
  `txt_input.py`. The onboarding below can also create or update it.

## Part A — Standards data source (required)

Ask the user, one topic at a time, only what is needed:

1. "Where will standards data come from: manual values, export files (CSV/XLSX/
   JSON), an MCP server, or a database/SQL connection?"
2. Follow the matching branch from `references/standards-sources.md`:
   - **manual**: confirm the fields in `references/standards-data.md` will be
     requested per job; no connection needed.
   - **file**: ask for one sample export or a column description; inspect it;
     map columns to canonical fields; record file paths/patterns and filters.
   - **mcp**: ask for the MCP server name and project/database label (never
     credentials); inspect tools/schema read-only; build read-only queries/tool
     mappings per dataset.
   - **sql**: ask for the read-only connection/CLI name and query capability;
     build read-only query templates per dataset.
3. Walk through the mapping using `references/standards-data.md`: standards and
   environment instruments, correction points, CMC, document revisions, optional
   channel data. Ask the user to confirm anything ambiguous (units, quantity
   filter, exclusions, boundary-pair ordering, which channel applies).
4. Write `user/standards_source.md` following
   `user/standards_source.example.md` with `status: draft`. Do not write
   credentials, tokens, or secrets.
5. Dry run with one job the user knows:
   - fetch the standard data through the configured source,
   - write canonical TXT/JSON,
   - compute and compare a few values with the user's certificate/expected
     numbers.
6. After the user confirms the numbers, update the file to `status: configured`,
   fill `configured_at`, and note the validation sample.

Stop and ask if a dataset cannot be obtained, a query fails, or a mapping is
ambiguous. Never invent standards data.

## Part B — Local naming (optional, recommended)

Ask: "Do you have a sample TXT or list of terms you normally use?"

- If yes: follow `references/writing-local-naming.md` to create or update
  `user/local_naming.txt`, validate with `run.py --convert`, and confirm with
  the user that convert mode reports `ok: true`.
- If no: only canonical English terms are accepted until the user creates
  `user/local_naming.txt`; tell the user they can ask to add aliases later.

Record in the onboarding notes whether `user/local_naming.txt` exists.

## Part C — Template for the general route (required before first report)

No template is shipped with the skill; the general route needs one user template
in `user/templates/<id>/`.

1. Ask the user for a sample certificate layout (`.tex`, DOCX, or PDF/image plus
   its source). For DOCX use `scripts/docx_extract.py` as described in
   `references/writing-template.md`.
2. Create the template with:
   `python scripts/template.py new <id> --profile general --from <sample.tex>`
   (or `--blank`), then write the `.tex` and placeholders following
   `references/writing-template.md` and `references/placeholders.md`.
3. Run `template.py check <id>`, then `template.py preview <id> --force`; stop
   for review by the user / lab's authorized reviewer; only then lock with
   `template.py sync <id> --approver "<user reviewer>"`. This user template lock
   is approved locally, not by the skill maintainer (who only locks core).
4. Explain that each general job selects it with `template: <id>` in the input
   or `--template <id>`; list available templates with `template.py list`.

## Part D — Profiles (only when needed)

If the calculation method or raw data differs from general, create a profile in
`user/profiles/<name>/` following `references/writing-profile.md` (hooks, terms, template inside the
profile folder, tests), run `profile_check.py <name>`, review by the user /
lab's authorized reviewer, then `profile_lock.py <name> --approver "<user
reviewer>"`. Existing user profiles (for example `time`) can be reused or
copied by the user. Core `release.lock.json` is locked only by the skill
maintainer/owner, never by users.

## Part E — Preferences

Ask only if relevant:
- Preferred template for common jobs (recorded in the user's own notes or
  chosen per input; no hidden default).
- Language for conversation replies (the skill content stays English).
- Report date format for certificates and calculation sheets. Ask the user
  for their format and write it to `user/preferences.json`:

  ```json
  {"date_format": "%d-%m-%y"}
  ```

  The value is a Python `strftime` pattern: `%d` day, `%m` month, `%Y`
  4-digit year, `%y` 2-digit year. Examples: `DD-MM-YY` is `"%d-%m-%y"`,
  `DD/MM/YYYY` is `"%d/%m/%Y"`, `YYYY-MM-DD` is `"%Y-%m-%d"`. If the file or
  key is absent, the default `"%d-%m-%y"` is used. This file is user-owned
  configuration (not locked core) and applies to both report PDFs.

## Subsequent sessions

At the start of a report task:
1. Read `user/standards_source.md`; if `status: configured`, use its connection
   and mappings without re-asking.
2. `user/local_naming.txt` is loaded automatically when present; an optional
   `local_naming.txt` beside the input TXT or `--local-naming` overrides it.
3. If the configured source fails or a new dataset/field is needed, ask the
   user and update the file (keeping secrets out).
4. If a needed template or profile does not exist in `user/`, run the relevant
   onboarding/writing runbook before rendering.

`user/` is user-owned: it is not covered by `release.lock.json`,
`profile.lock.json`, `template.lock.json`, and is excluded from package zips.
