# Standards source

status: draft
configured_at:
source_type: manual   # manual | file | mcp | sql

## Connection

- For `manual`: the user provides the fields below when asked per job.
- For `file`:
  - path/pattern:
  - sheet/format:
- For `mcp`:
  - server name:
  - project/database label:
  - access: read-only
  - credentials: kept in the user's MCP client configuration (never stored here)
- For `sql`:
  - connection/CLI name:
  - access: read-only

## Datasets and mapping

Map each dataset from your source columns/tools to the canonical fields in
`references/standards-data.md`. Delete or edit the examples below to match your
source.

```yaml
standards:
  source: "query or tool call"
  map:
    nomet: asset_id
    nama: name
    no_cer: certificate_number
    due: due_date
    traceable: traceability
    resolusi: resolution
    cert_U: cert_u
    cert_k: cert_k
  filters: "role = standard or environment; quantity/range filter if any"

corrections:
  source: "query or tool call"
  map:
    setpoin: setpoint
    koreksi: correction
  unit_note: "all standard-domain values in one unit after conversion"

cmc:
  source: "query or tool call"
  map:
    lo: lo
    hi: hi
    u: u
  pairing: "row 1 lower, row 2 upper, same uncertainty"
  scope_filter: "exact IK label matching instrument input type"
  exclusions: "ignore Other rows with zero uncertainty unless user confirms"

documents:
  source: "query or tool call"
  map:
    no_ik: code
    revisi: revision
  rule: "single unambiguous revision; keep user-supplied revision verbatim"

channels:            # optional
  source: "query or tool call"
  map:
    channel: channel
    index: index
    setpoin: setpoint
    koreksi: correction
    unce: uncertainty
    resolusi: resolution
```

## Validation

- dry_run_date:
- sample_asset_ids:
- result: "pending user confirmation"
- notes:
