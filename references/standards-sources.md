# Standards sources: choosing and configuring where data comes from

The skill is database-agnostic. The user's source is recorded in
`user/standards_source.md` (a user-owned file inside the skill folder; see
`user/README.md`). The AI reads that file at the start of step 2. If the file is
missing or still `status: draft`, run the onboarding flow in
`references/onboarding.md`.

## Supported source types

| `source_type` | When it fits | How the AI gets data |
|---|---|---|
| `manual` | No database/file; user provides values when asked | Ask for the fields in `references/standards-data.md`; write them into canonical TXT/JSON. |
| `file` | User has CSV/XLSX/JSON exports | Read the file(s), map columns, validate, write canonical TXT/JSON. |
| `mcp` | User has an MCP server for their database | Use the MCP tools read-only, map results, write canonical TXT/JSON. |
| `sql` | User has a read-only DB connection/CLI | Run read-only queries agreed in `user/standards_source.md`, map results. |

No MCP or database is required by the skill. `manual` and `file` work in any
chat; `mcp`/`sql` need the user's own environment and credentials.

## What goes in `user/standards_source.md`

Use Markdown for human/AI readability. Keep connection names and read-only
query templates/mappings, never secrets. Template:
`user/standards_source.example.md`.

Sections:

- `status`: `draft` while onboarding; `configured` after the user confirms a
  dry run. `configured_at`, `source_type`.
- Connection:
  - `manual`: note that the user provides data on request.
  - `file`: paths/patterns of export files and sheet names.
  - `mcp`: MCP server name and project/database label only; credentials stay in
    the user's MCP client configuration.
  - `sql`: read-only connection/CLI name and how to call it; never a password.
- Datasets: one entry per dataset (`standards`, `corrections`, `cmc`,
  `documents`, optional `channels`) with:
  - the read-only query or MCP tool + arguments,
  - the column -> canonical field mapping,
  - unit/channel/scope filters and exclusions (e.g. ignore `Other` rows),
  - pairing rules for boundary-pair CMC or correction groups.
- Validation note: date of the test, sample asset ids used, and confirmation
  that numbers matched the user's certificate data.

## Mapping rules

- Map only names/columns; canonical fields and gates remain as defined in
  `references/standards-data.md`.
- If a required field is missing from the source, tell the user which field is
  missing and ask whether it exists elsewhere or should be supplied manually.
- If a table holds multiple quantities/ranges/channels, filter by the
  calibration's quantity/input type/unit; ask when ambiguous.
- Normalize dates to ISO `YYYY-MM-DD`, `allowed` to `Y`/`N`, numbers to plain
  numeric values, and units consistently.
- Never write to the user's database; read-only access only (SELECT / read
  tools). Never print or store credentials/tokens in `standards_source.md` or
  in replies.

## Helping a user set up a source

### Manual

No setup needed. Explain which fields you will ask for each job (from
`references/standards-data.md`) and record `source_type: manual`.

### File

1. Ask for a sample export (CSV/XLSX/JSON), or a description of its columns.
2. Inspect the sample, map columns to the canonical fields, note sheet names and
   filters.
3. Record paths and mapping in `user/standards_source.md`.
4. Validate with one sample job and the user's expected certificate values.

### MCP

1. Ask which MCP server they have configured and which project/database it
   points to. Do not ask them to paste credentials.
2. Inspect the available MCP tools and schema read-only; ask for a sample of
   rows if needed.
3. Write read-only query/tool templates and column mappings into
   `user/standards_source.md`.
4. Test each dataset query, then a dry run of one job; user confirms numbers.

If the user has no MCP server yet, you may explain options for connecting their
database or files (their database provider's read-only MCP, a local SQLite file,
or file export) and help them configure their client. The skill package must
never contain project IDs, API keys, or one lab's specific SQL as a requirement.

### SQL / database

Same as MCP, using a read-only CLI/connection the user already has. Store only
the command pattern and query templates in `user/standards_source.md`, never
credentials.

## When the source fails

If a query/tool fails, credentials expire, or data is missing: show the error
or missing field to the user and stop. Do not search for an alternative source
silently and do not invent data.
