# Compact TXT input format `[G]` / `[T]` / `[S]`

`txt_input.py` parses a compact calibration TXT file and translates it into the
existing internal JSON input shape (`references/input-schema.md`). Compute,
preflight, render, and calc stay the single calculation/render path; the TXT
parser never calculates or renders.

```bash
python scripts/txt_input.py input.txt --out-dir work/inputs
python scripts/txt_input.py input.txt --check
python scripts/txt_input.py legacy.txt --upgrade > upgraded.txt
```

One tool block (`[T]`) produces one input JSON = one certificate PDF
(`Laporan_<id>_<YYYYMMDD>.pdf`) plus its calculation PDF. Multiple `[T]`
blocks in one file are processed as separate tools.

## Strict block order

```text
# optional file-level keys (global defaults)
profile: general
result_mode: deviation
unit: deg C

[G Batch-1]                 # optional group; [G] is case-insensitive
[G] keys...                 # [G] scope; a new [G] resets to file scope

[T 919974]                  # one tool = one report PDF
[T] keys...                 # report-level metadata and defaults
[S Temperature]             # one function/range inside the tool
[S] keys...                 # section keys only (override)
sp inst std                 # whitespace-separated table header
0 0.1 0.02                  # one row per setpoint
100 100.2 100.1

[S Humidity]
...
```

1. Global file keys first (before any tag).
2. Optional `[G ...]` group blocks, then `[T ...]` tool blocks, then `[S ...]`
   section blocks inside a tool, then the data table for that section (or for
   the `[T]` when there are no `[S]` blocks).
3. Tags are case-insensitive (`[g]`, `[group]`, `[t]`, `[tool]`, `[s]`,
   `[section]`). Labels are free text and optional. There are no closing tags.
4. A `[S]` must follow a `[T]`. A tool cannot mix a direct `[T]` data table
   with `[S]` sections; put one table under each `[S]`.
5. One data source per scope: either a data table or a `points:` JSON key, not
   both. A table header with no rows is an error. Metadata keys must appear
   above the table in the same scope.

## Scopes and inheritance

Scopes inherit `file -> [G] -> [T] -> [S]`; the nearest value wins. A new `[G]`
starts fresh from file scope (it does not inherit the previous `[G]`).

- Report-level keys are resolved only from file / `[G]` / `[T]` scopes.
- `[S]` accepts only section keys: `id`, `unit`, `quantity`, `input_type`,
  `res`/`resolusi`/`resolution`, `range`, `result_mode`,
  `correction_method`, `conversion`, `components`, `cmc`, `tol`/`conformity`,
  `label`, `footnote`, `std`, `env_alat`, `points`, `presentation`.
  Any other key inside `[S]` (for example `nama`, `tgl`, `profile`) is
  rejected with the source line number; move it to file, `[G]`, or `[T]`.
- Duplicate keys in the same scope are rejected with the source line number.
  Different scopes may repeat a key to override it.
- `std` and `env_alat` are merged per key with nearest-scope-wins: a `[S]`
  `std` overrides only the outer `std`; an untouched `env_alat` still comes
  from the outer scope. `env_alat` is separate from `std` and creates
  standards with `role: "environment"`.

## Lines, comments, numbers, dates

- Blank lines are ignored. `#` starts a comment at line start or after
  whitespace (outside quoted strings); `--` on a line by itself is also
  ignored for legacy compatibility.
- Numbers use a decimal point `.`; no units or text in numeric fields
  (`res`, `env_t`, table cells). Example: `res: 0.1`, not `0.1 deg C`.
- Dates are `YYYY-MM-DD` or day-month-year text such as `16 Des 2026`,
  `16/12/2026`, `16-Dec-2026`; months accept Indonesian and English names.
  Stored as ISO `YYYY-MM-DD`.
- Keys are case-insensitive and separators are normalized: `tgl_kal`,
  `tgl kal`, and `TGL-KAL` all match the alias list.
- Empty values are rejected. Unknown keys are rejected with the source line.

## Metadata keys and aliases

Left side is the TXT key alias (case-insensitive); right side is the canonical
input field. Common examples:

| Canonical | Accepted TXT aliases |
|---|---|
| `id` (uut.nomet) | `id`, `nomet`, `asset`, `asset_id` |
| `nama` | `nama`, `name`, `instrument` |
| `merek` | `merek`, `merk`, `manufacture`, `manufacturer` |
| `tipe` | `tipe`, `type`, `model` |
| `sn` | `sn`, `s_n`, `serial`, `serial_number` |
| `range` | `range`, `kapasitas`, `capacity` |
| `res` | `res`, `resolusi`, `resolution` |
| `unit` | `unit`, `satuan` |
| `lokasi` | `lokasi`, `location` |
| `pelanggan` | `pelanggan`, `user`, `customer` |
| `alamat` | `alamat`, `address` |
| `no_cer` | `no_cer`, `uut_no_cer`, `instrument_no_cert` |
| `uut_setpoint` | `uut_setpoint`, `setpoint` |
| `tgl` | `tgl`, `tgl_kal`, `tanggal_kal`, `tanggal_kalibrasi`, `cal_date` |
| `trm` | `trm`, `tgl_terima`, `tanggal_terima`, `received` |
| `tek` | `tek`, `teknisi`, `technician`, `calibrated_by` |
| `app` | `app`, `approver`, `approved_by` |
| `ref` | `ref`, `referensi`, `reference` |
| `add` | `add`, `addref`, `additional_ref`, `additional_reference`, `referensi_tambahan` |
| `prosedur` | `prosedur`, `procedure` |
| `doc_no` | `doc_no`, `document_no` |
| `cert_no` | `cert_no`, `no_sertifikat`, `certificate_no` |
| `baro` | `baro`, `barometer` |
| `grav` | `grav`, `gravitation`, `gravitasi` |
| `footnote` | `footnote`, `catatan` |
| `logo_file` | `logo_file`, `logo` |
| `logo_width` | `logo_width` (LaTeX width for `{{LOGO}}`, default `4.2cm`) |
| `profile` / `template` / `presentation` | `profile`, `template`, `presentation`/`variant` |
| `result_mode` | `result_mode`, `mode` |
| `correction_method` | `correction_method`, `corr_method`, `metode_koreksi` |
| `quantity` | `qty`, `quantity`, `besaran` (fills `{{BESARAN}}` / `{{S#_QUANTITY}}`; no hardcoded default) |
| `input_type` | `input_type`, `input`, `tipe_input` |
| `env_t` | `env_t`, `env_temp`, `suhu`, `temperature`, `suhu_ruang` |
| `env_rh` | `env_rh`, `rh`, `humidity`, `kelembaban`, `kelembapan` |
| `env_t_unit` / `env_rh_unit` | unit keys; `env_t_res`, `env_t_cert_u`, `env_t_cert_k`, `env_rh_res`, `env_rh_cert_u`, `env_rh_cert_k` |
| `std` | `std`, `standar`, `standard`, `standard_used`, `standards_used`, `standards` |
| `env_alat` | `env_alat`, `env_device`, `env_std`, `environment_standard` |
| `components` | `components`, `komponen`, `uncertainty_components` |
| `cmc` | `cmc` |
| `conformity` | `conformity` (JSON object, passed through as-is) |
| `tol` | `tol`, `toleransi`, `tolerance` (fixed number, `% of setpoint`, JSON conformity, or profile tolerance object) |
| `conversion` | `conversion`, `konversi` |
| `lab`, `options`, `label`, `points`, `display_setpoints` | same names |
| `uut` | `uut` (JSON object; scalar `uut.*` keys override it) |

Notes:

- `uut` may be a single JSON object key; scalar keys such as `nama`, `merek`,
  and `id` override it field by field.
- `prosedur:` / `doc_no:` map to `lab.procedure` / `lab.doc_no`; `lab:` JSON
  is also accepted as a whole object. The parser does not add revisions: when
  the user supplies a document code for `ref:` or `prosedur:` without a
  revision, the agent resolves `list_ik.revisi` and writes the resolved text
  into the input (for example `IK-T002` -> `IK-T002 Rev 3`) before parsing.
- Environment readings are space/comma-separated number lists, e.g.
  `suhu: 23.1 23.2 23.1`; optional `suhu_unit`, `suhu_res`, `suhu_cert_u`,
  `suhu_cert_k` (and `rh_*` equivalents) build the environment block.
- `std:` and `env_alat:` accept a space/comma-separated list of nomet IDs
  (parsed as objects with `role`) or a JSON array/object of full standard
  objects (for example with `function`, `corrections`, `due`, `allowed`,
  `resolusi`, `cert_U`, `cert_k`, `drift`, `traceability`). JSON objects get
  `role` defaulted to `standard` / `environment`.
- Structured keys are valid JSON: `std`, `env_alat`, `components`, `cmc`,
  `conversion`, `lab`, `options`, `points`, `display_setpoints`, `uut`,
  `conformity`, and `tol` when JSON. A JSON value may stay on one line or span
  multiple indented lines: write `key:` (or `key: [`) and continue with the
  JSON body;
  the parser joins lines until `{}`/`[]` balance. A tag line (`[T]`, `[S]`,
  `[G]`) stops collection. Blank/comment lines inside the JSON body are
  ignored. JSON errors report the line of the `key:` line. Example:

  ```text
  components:
    [
      {"name": "Resolution UUT", "source": "uut_resolution", "type": "B"},
      {"name": "Certificate standard", "source": "std_cert", "nomet": "SV-1", "type": "B"}
    ]
  std:
    [
      {
        "nomet": "SV-1",
        "nama": "Calibrator V",
        "role": "standard",
        "unit": "V",
        "due": "2027-01-01",
        "allowed": "Y",
        "resolusi": 0.001,
        "cert_U": 0.01,
        "cert_k": 2,
        "corrections": [{"setpoint": 0, "koreksi": 0}, {"setpoint": 100, "koreksi": 0.02}]
      }
    ]
  ```

## Tolerance (`tol:`)

- Fixed tolerance: `tol: 1.0` (optionally followed by one unit token such as
  `1.0 °C` or `1.0 deg`; the number is used). Stored as
  `conformity = {"enabled": true, "mode": "simple", "tolerance": 1.0}`.
- Percent of setpoint: `tol: 5% of setpoint` (also `5% sp`). Stored as
  `conformity = {"enabled": true, "mode": "simple",
  "tolerance_percent": 5, "tolerance_basis": "setpoint"}`.
- `% of reading` / `% rdg` is **rejected** on purpose: the engine does not
  support that basis. Never silently map it to a fixed number or setpoint.
- JSON conformity: `tol: {"mode": "guardband", "tolerance": 1.0, "guard": 0.2}`.
  The parser adds `enabled: true` and default `mode: "simple"` when missing.
  Valid modes are `simple` and `guardband`; guard band requires numeric
  `guard`. Field names must match exactly (do not write `guard_band`). JSON
  percent of setpoint also works:
  `tol: {"tolerance_percent": 5, "tolerance_basis": "setpoint"}`.
- The `conformity:` key is passed through as a JSON object without adding
  `enabled` or `mode`; use `tol:` for shorthand or supply the full object with
  `conformity:`.
- Profile tolerance object: `tol: {"value": 1, "unit": "s/min"}` (only the
  keys `value` and optional `unit`, with numeric `value`) is routed intact to
  `data["tolerance"]` / `section["tolerance"]` for profile hooks that expect a
  tolerance object. This is not a conformity object.

## Data tables

Tables are whitespace-separated; comma-separated tables are rejected.

```text
sp inst std1 std2 std3
0  0.1  0.02 0.02 0.03
100 100.2 100.1 100.2 100.0
```

- Header columns: `sp` (exactly one), `inst` columns, and `std` columns.
  For repeats use numbered columns `inst1 inst2 ...` and/or
  `std1 std2 ...`, numbered consecutively from 1 up to 10. A single column
  may use bare `inst` / `std`; bare and numbered forms cannot be mixed on the
  same side. Reading counts are independent per side. Use `inst` for one UUT
  reading per setpoint, or `inst1 inst2 ...` for multiple UUT readings per
  setpoint; the same applies to `std`.
- Row values are plain numbers with decimal point `.`; every row must have
  exactly the header's field count. A wrong count reports the source line.
- Each row becomes a point: `{"setpoint": sp, "uut": [...], "std": [...]}`
  where `uut` values follow the `inst` columns and `std` values follow the
  `std` columns. The compute engine averages each side separately.
- The header may appear in each `[S]` block (or once directly under `[T]`
  when there are no sections). Fixed columns/counts per section; a section's
  table is independent of other sections.

For profile inputs that need structured points (for example start/end objects),
use a `points:` JSON key in the same scope instead of a table, or use the
profile's declared row table (`txt_input.table`, see below). Generic example:

```text
points: [{"setpoint":10800,"uut":{"start":0.0,"end":11100.0},"std":{"start":0.0,"end":10800.0}}]
```

## Full example (general, multi-section)

```text
# Compact general input with two tools and two sections on the second tool
profile: general
result_mode: deviation
unit: deg C
quantity: Temperature
input_type: TC Type J
nama: THERMOMETER
merek: WIKA
tipe: EN13190
sn: 1915301952
range: 0 - 160 deg C
lokasi: On Site
pelanggan: PT Dirgantara Indonesia
alamat: DM-ST
trm: 2026-11-20
tgl: 2026-11-20
tek: Wahyu Nanda Winasis
app: Rizki Ramadhana
prosedur: IK-T006
tol: 1.0
suhu: 23.1 23.2 23.1
suhu_res: 0.01
suhu_cert_u: 1.234
suhu_cert_k: 2
rh: 55 56 55
rh_res: 0.1
rh_cert_u: 3.8
rh_cert_k: 2
std:
  [
    {
      "nomet": "71355",
      "nama": "Chill Oil Bath",
      "role": "standard",
      "due": "2027-05-07",
      "allowed": "Y",
      "resolusi": 0.01,
      "cert_U": 2.7,
      "cert_k": 2,
      "drift": 0.01,
      "corrections": [
        {"setpoint": -20, "koreksi": -0.22},
        {"setpoint": 30, "koreksi": 1.0},
        {"setpoint": 80, "koreksi": 1.27},
        {"setpoint": 120, "koreksi": 1.5}
      ]
    }
  ]
components:
  [
    {"name": "Resolution UUT", "type": "B", "distribution": "rectangular", "source": "uut_resolution", "c": 1}
  ]
cmc: [{"lo": 0, "hi": 600, "u": 0.37}]

[T 919974]
id: 919974

[S Temperature]
res: 0.1
sp inst std1 std2 std3
10 10.0 6.59 6.6 6.8
100 100.2 100.1 100.3 100.2

[G Batch-2]
[T MM-1]
id: MM-1
nama: Digital Multimeter
merek: Fluke
tipe: 8846A
sn: 123
range: Multi
tgl: 2026-12-16
tek: Teknisi
app: Approver
cert_no: KAL-2026-001

[S DC Voltage]
res: 0.001
unit: V
quantity: Voltage
sp inst std
0 0.001 0.000
10 10.002 10.001

[S DC Current]
res: 0.0001
unit: A
quantity: Current
sp inst std
0 0.0001 0.0000
1 1.0002 1.0001
```

Values shown here are illustrative; supply real certificate data and
user-approved uncertainty components.

## Profile-specific TXT extensions

Profiles can declare their own metadata keys and a row-labelled table in
`profiles/<name>/profile.json` under `txt_input`. The core parser owns only the
generic mechanism; profile-specific key names, table layout, and value meaning
live in that profile's `notes.md`.

Manifest declaration shape:

```json
"txt_input": {
  "keys": {
    "mykey": {"type": "number", "aliases": ["alias1"]},
    "mylist": {"type": "number_list"}
  },
  "table": {"label_column": "type"}
}
```

- `keys`: alias -> canonical profile key. Supported value types are `text`,
  `number`, and `number_list`. Profile keys may appear at file, `[G]`, or `[T]`
  scope (nearest wins); they are rejected inside `[S]`. Values are placed in
  internal JSON under `profile_txt.keys`.
- `table`: when the first table header token matches `label_column`, the table
  is a profile row table: first column is a row label, remaining columns are
  named cells kept as raw strings. Rows are placed in internal JSON under
  `profile_txt.tables`; the profile hook validates and interprets them. Profile
  tables are accepted directly under `[T]` or inside an `[S]` section (one
  table per scope, and not mixed with a direct `[T]` table or `points:`).
- `presentation` may be set at file/`[G]`/`[T]` scope or inside `[S]`, so one
  tool can hold sections with different presentation variants.
- A profile-specific TXT example belongs in `profiles/<name>/notes.md`.

## Provenance and preflight hints

When parsed from TXT, the parser adds a `_txt` key to the internal input JSON
(compute/render ignore it; it is not written into result calculations):

- `source`, `line`, `label`
- `keys`: canonical key -> `{key, canonical, line, scope, scope_label}`
- `key_uses`: list of all key uses in resolution order
- `tables`: `scope`, `label`, `line`, `header`, `inst_columns`, `std_columns`, `rows`
- `columns`: `sp` (bool), `inst` (max count), `std` (max count), `headers`

`preflight.py` uses `_txt` to make missing-data reports actionable: each
missing token gets a `txt_hint` naming the TXT key (e.g. add `cert_no:`) or
the data-table column (e.g. add `std` columns / more rows). When compute is
blocked, the preflight blocked payload also includes `hints[]` with a
`txt_hint` per blocker. If the input has no `_txt` block, preflight behaves as
before (JSON hints only).

## Legacy TXT upgrade

`txt_input.py` recognizes an old flat/TXT sample (no `[G]/[T]/[S]` tags, with
`nomet: ...` tool lines and/or comma-separated `sp,...` tables) and can upgrade
it:

```bash
python scripts/txt_input.py legacy.txt --upgrade > upgraded.txt
python scripts/txt_input.py upgraded.txt --check
```

`--upgrade` emits strict G/T/S text and preserves source line numbers for
error messages. The parser never silently changes a legacy `% of reading`
tolerance; it errors and asks for clarification.

## Errors

All parse errors carry the source line number:

```text
line 12: duplicate key 'presentation' in the same scope
line 34: report-level key 'tgl' is not allowed inside [S]; move it to file, [G], or [T] scope
line 41: table row has 3 fields, header has 4; use whitespace between values and no commas
line 52: unknown key 'foo' (normalized 'foo'); see references/txt-format.md
line 60: tol '...% of reading' is not supported by the engine; use a fixed tolerance ('1.0') or percent of setpoint ('5% of setpoint'), or JSON conformity
```

The parser accepts a UTF-8 BOM at the start of the file and normalizes CRLF
line endings.
