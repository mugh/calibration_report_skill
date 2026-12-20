# Worked example: user TXT to two PDFs (one job)

Shows where each piece of data comes from and which TXT key receives it.
**All standard-certificate numbers below are sample values** used to test the
pipeline; a real run takes them from the database (step 2) or from the user.

## 1. What the user sends

Field data only (job `902437`, a glass thermometer calibrated against an oil bath):

```text
result_mode: deviation
app: Rizki Ramadhana
tek: Mughni Yumashar
lokasi: Lab Temperature
env_std: 919892
env_t: 26.79 28.61 28.97
env_rh: 61.4 54.8 52.6
baro: N/A
grav: N/A
std: 71355
Tol: 10% of setpoint
tgl: 16 Des 2026
trm: 16 Des 2026
ref: IK-T002
addref: 10-DP-D704.02-01

[t]
id: 902437
besaran: Temperature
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

Parsed as is, `compute.py` returns `ok: false` with blockers: no uncertainty
components, no correction data for 71355, and no resolution or certificate U for
the environment readings. That is the expected starting point, not an error.

## 2. What you add to the TXT (file scope, above the first `[t]`)

| Missing piece | Source | TXT key |
|---|---|---|
| Standard 71355 certificate data | `data_standard`, `list_standard`, `koreksi` (step 2) | `std:` JSON (replaces `std: 71355`) |
| Thermohygro 919892 and its resolution / certificate U | `data_standard`, `list_standard`, `koreksi` | `env_alat:` JSON (replaces `env_std: 919892`), `env_t_res`, `env_t_cert_u`, ... |
| Uncertainty components | the user's own uncertainty document | `components:` JSON |
| Reference revision | `list_ik` (rule 21) | `ref: IK-T002 Rev 3` |
| CMC | `cakupan`, only when it exists and no unit conversion | `cmc:` JSON |

```text
env_t_res: 0.01
env_t_cert_u: 1.234
env_t_cert_k: 2
env_rh_res: 0.1
env_rh_cert_u: 3.8
env_rh_cert_k: 2
std:
  [
    {"nomet": "71355", "nama": "Chill Oil Bath Thamson TV12LT", "role": "standard",
     "due": "2027-05-07", "allowed": "Y", "resolusi": 0.01,
     "cert_U": 2.7, "cert_k": 2, "drift": 0.01, "uniformity": 0.74, "stability": 0.09,
     "corrections": [{"setpoint": -20, "koreksi": -0.22},
                     {"setpoint": 30, "koreksi": 1.0},
                     {"setpoint": 80, "koreksi": 1.27}]}
  ]
env_alat:
  [
    {"nomet": "919892", "nama": "Digital Thermohygro Lab Temp", "role": "environment",
     "due": "2027-05-07", "allowed": "Y"}
  ]
components:
  [
    {"name": "Pengulangan Pembacaan", "type": "A", "distribution": "normal", "source": "std_repeatability", "c": 1},
    {"name": "Kemampuan Baca Thermometer", "type": "B", "distribution": "rectangular", "source": "uut_resolution", "c": 1},
    {"name": "Sertifikat Oilbath", "type": "B", "distribution": "normal", "source": "std_cert", "nomet": "71355", "c": 1},
    {"name": "Drift Oilbath", "type": "B", "distribution": "rectangular", "source": "std_drift", "nomet": "71355", "c": 1},
    {"name": "Keseragaman Media", "type": "B", "distribution": "rectangular", "source": "std_uniformity", "nomet": "71355", "c": 1},
    {"name": "Stability Media", "type": "B", "distribution": "rectangular", "source": "std_stability", "nomet": "71355", "c": 1}
  ]
```

The six components come from the user's table for this setup (their own
document listed repeatability, UUT reading ability, calibrator certificate,
calibrator drift, medium uniformity and medium stability, and noted that the
PRT rows are dropped when an oil bath is the calibrator). They were mapped by
formula using the table in `SKILL.md` step 1. If any row had not mapped
cleanly, the right move is to ask the user.

Database row notes (details in `references/standards-db.md`):

- `koreksi` rows (`setpoin`, `koreksi`) become `corrections` in the standard's
  unit; convert units first if the readings use another unit.
- `cakupan` rows come in boundary pairs (row 1 lower, row 2 upper, same
  `uncer`). Two rows `0 -> 0.37` and `600 -> 0.37` become
  `{"lo": 0, "hi": 600, "u": 0.37}` (illustrative numbers).

## 3. Run

```bash
python scripts/txt_input.py /abs/job.txt --out-dir /abs/work/inputs
python scripts/compute.py /abs/work/inputs/902437.json -o /abs/work/902437.result.json
python scripts/preflight.py --input /abs/work/inputs/902437.json --result /abs/work/902437.result.json
python scripts/render.py --input /abs/work/inputs/902437.json --result /abs/work/902437.result.json \
  --out /abs/work/Laporan_902437_20261216.pdf
python scripts/calc.py --input /abs/work/inputs/902437.json --result /abs/work/902437.result.json \
  --out /abs/work/Laporan_902437_20261216_perhitungan.pdf
```

Expected: `compute` returns `ok: true` with no blockers or warnings.

`preflight` can return exit 2 with `missing[]`. With the base template that
happens until the TXT carries every field the template prints. In the test run
the missing entries were `CERT_NO` (key `cert_no`) and then `PROSEDUR` (key
`prosedur`). Ask the user for the values, add them to the TXT, and re-run
steps 3 to 5. A template that does not contain those tokens does not ask for them.

When preflight passes, `render` and `calc` produce the two PDFs; `render` JSON
shows `leftover_tokens: []`.
