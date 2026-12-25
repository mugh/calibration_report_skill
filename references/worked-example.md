# Worked example: user TXT to two PDFs (one job)

Shows where each piece of data comes from and which canonical TXT key receives
it. **All certificate numbers below are sample values** used to test the
pipeline; a real run takes them from the database (step 2) or from the user.

## 1. What the user sends

Field data only (job `902437`, a glass thermometer calibrated against an oil
bath), written in the user's terms:

```text
result_mode: deviation
approver: Rizki Ramadhana
technician: Mughni Yumashar
calibration_location: Lab Temperature
tgl: 16 Des 2026
trm: 16 Des 2026
ref: IK-T002
addref: 10-DP-D704.02-01
baro: N/A
grav: N/A
[T 902437]
id: 902437
quantity: Temperature
res: 1
nama: THERMOMETER
merek: JUMO
range: 0-60 DEG C
sn: 244
tipe: KL.1.5
alamat: NDI
pelanggan: PT Dirgantara Indonesia
sp inst std1 std2 std3
20 20 20.1 20.1 20.1
25 25 25.09 25.08 25.09
30 30 29.82 29.81 29.82
38 38 37.49 37.48 37.49
```

### 1a. Convert user terms first

```bash
python scripts/run.py job.txt --convert --out job.canonical.txt
```

The user's `user/local_naming.txt` file (created during onboarding or kept from earlier use) resolves the user's aliases (`tgl`, `trm`, `res`,
`nama`, `merek`, `sn`, `tipe`, `alamat`, `pelanggan`, `sp`, `inst`, `std`, ...) to
canonical terms (`calibration_date`, `received_date`, `resolution`,
`instrument_name`, `manufacturer`, `serial_number`, `model`, `address`,
`customer`, `setpoint`, `uut`, `standard`, ...). Unknown terms are listed with
line numbers; ask the user, add aliases under the right namespace, and repeat.
The original file is never modified.

## 2. What you add to the canonical TXT (file scope, above the `[T]`)

| Missing piece | Source | TXT key |
|---|---|---|
| Standard 71355 certificate data | configured standards source (`references/standards-data.md`, step 2) | `standards:` JSON |
| Thermohygro 919892 and its resolution/certificate U | configured standards source | `environment_instruments:` JSON, `env_temperature_resolution`, `env_temperature_cert_u`, ... |
| Environment readings | user | `env_temperature:`, `env_humidity:` |
| Uncertainty components | the user's own uncertainty document | `components:` JSON |
| Reference revision | configured document source (rule 21) | `reference: IK-T002 Rev 3` |
| CMC | configured CMC source, only when it exists and no conversion | `cmc:` JSON |

```text
env_temperature: 26.79 28.61 28.97
env_humidity: 61.4 54.8 52.6
env_temperature_resolution: 0.01
env_temperature_cert_u: 1.234
env_temperature_cert_k: 2
env_humidity_resolution: 0.1
env_humidity_cert_u: 3.8
env_humidity_cert_k: 2
tolerance: 10% * setpoint
standards:
  [
    {"asset_id": "71355", "name": "Chill Oil Bath Thamson TV12LT", "role": "standard",
     "unit": "deg C", "due_date": "2027-05-07", "allowed": "Y",
     "certificate_number": "621-001/SAMPLE", "traceability": "KAN",
     "resolution": 0.01, "cert_u": 2.7, "cert_k": 2,
     "drift": 0.01, "uniformity": 0.74, "stability": 0.09,
     "corrections": [{"setpoint": -20, "correction": -0.22},
                     {"setpoint": 30, "correction": 1.0},
                     {"setpoint": 80, "correction": 1.27}]}
  ]
environment_instruments:
  [
    {"asset_id": "919892", "name": "Digital Thermohygro Lab Temp",
     "role": "environment", "due_date": "2027-05-07", "allowed": "Y"}
  ]
components:
  [
    {"name": "Reading Repeatability", "type": "A",
     "value": "stdev(std)", "divisor": "sqrt(n(std))", "c": 1, "dof": "n(std)-1"},
    {"name": "Thermometer Reading Resolution", "type": "B",
     "value": "uut.resolution/2", "divisor": "sqrt(3)", "c": 1, "dof": "inf",
     "domain": "uut"},
    {"name": "Oilbath Certificate", "type": "B",
     "value": "std.cert_u", "divisor": "std.cert_k", "c": 1, "dof": "inf",
     "domain": "std"},
    {"name": "Oilbath Drift", "type": "B",
     "value": "std.drift", "divisor": "sqrt(3)", "c": 1, "dof": "inf",
     "domain": "std"},
    {"name": "Medium Uniformity", "type": "B",
     "value": "std.uniformity", "divisor": "sqrt(3)", "c": 1, "dof": "inf",
     "domain": "std"},
    {"name": "Medium Stability", "type": "B",
     "value": "std.stability", "divisor": "sqrt(3)", "c": 1, "dof": "inf",
     "domain": "std"}
  ]
```

The six components are the user's own rows, written with the canonical fields.
`value`, `divisor`, `c`, and `dof` are copied from the user's document as
numbers or safe expressions; do not replace them with presets. If the document
uses a symbol not available from the data (for example `R`), the script blocks
and names it; ask the user and write the answer directly into the expression.

Standards source row notes (details in `references/standards-data.md` and
`references/standards-sources.md`):

- Correction rows become `corrections` in the standard's unit; convert units
  first if readings use another unit.
- CMC rows may come in boundary pairs (row 1 lower, row 2 upper, same
  uncertainty). Two rows `0 -> 0.37` and `600 -> 0.37` become
  `{"lo": 0, "hi": 600, "u": 0.37}` (illustrative numbers).

## 3. Run

```bash
python scripts/run.py /abs/job.canonical.txt --out-dir /abs/out
```

`run.py` parses, computes, preflights, renders, and builds the calculation sheet
for each `[T]`; JSON stays in `/abs/out/work/`. Or run individually:

```bash
python scripts/txt_input.py /abs/job.canonical.txt --out-dir /abs/work/inputs
python scripts/compute.py /abs/work/inputs/902437.json -o /abs/work/902437.result.json
python scripts/preflight.py --input /abs/work/inputs/902437.json --result /abs/work/902437.result.json
python scripts/render.py --input /abs/work/inputs/902437.json --result /abs/work/902437.result.json \
  --out /abs/work/Laporan_902437_20261216.pdf
python scripts/calc.py --input /abs/work/inputs/902437.json --result /abs/work/902437.result.json \
  --out /abs/work/Laporan_902437_20261216_perhitungan.pdf
```

Expected: `compute` returns `ok: true` with no blockers; `preflight` passes when
the user's template fields are supplied (select one with `template: <id>` or
`--template <id>`; the general route has no built-in base template). `render` JSON shows
`leftover_tokens: []`.
