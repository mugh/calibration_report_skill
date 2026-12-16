# calibration_report_skill

Skill untuk menyusun laporan kalibrasi (sertifikat DOCX/PDF + lembar perhitungan/traceability) dari data alat, data sertifikat standard, pembacaan, komponen uncertainty dari user, kondisi lingkungan, dan template laporan.

Perhitungan tidak dibulatkan manual: semua aritmetika, interpolasi koreksi, GUM uncertainty, CMC floor, konformitas opsional, dan render dokumen dilakukan oleh script Python di repo ini.

## Alur kerja

![Calibration Report Skill workflow](docs/workflow.svg)

Sumber editable draw.io: [`docs/workflow.drawio`](docs/workflow.drawio) — buka di [app.diagrams.net](https://app.diagrams.net/) atau draw.io desktop.

Ringkasnya:

1. **AI Agent** hanya memilah dan mengorganisasi data: membaca data user/database standard, memetakan unit, role standard/environment, components, sections, profile, dan template menjadi input JSON. AI tidak menghitung manual.
2. **`compute.py`** melakukan semua perhitungan: koreksi standard (linear/nearest), konversi, deviasi/koreksi, GUM uncertainty, CMC, conformity, environment. Output: `result.json`. Jika `ok=false`, AI menampilkan `blockers` dan berhenti.
3. **`render.py`** mengisi placeholder template, clone blok multi-section, trim baris, lalu ekspor DOCX + PDF. **`calc.py`** membuat lembar bukti perhitungan (DOCX + PDF), memakai hook `calc` profile bila ada.
4. **AI Agent** melakukan QA: cek leftover token, jumlah halaman, tabel, dan mencocokkan beberapa baris ke `result.json` (bukan menghitung ulang manual), lalu melaporkan path file.

Profile `time` juga Python: logika khususnya ada di `profiles/time/hooks.py`, dipanggil oleh `compute.py`/`calc.py`. AI boleh menulis profile baru sebagai kode, tapi perhitungannya tetap dieksekusi script.

## Fitur

- **Koreksi standard**: interpolasi linear (default) atau titik terdekat (`correction_method: "nearest"`), tanpa ekstrapolasi.
- **Deviasi/koreksi** dengan `result_mode` per section.
- **Konversi satuan eksplisit** (`from`, `to`, `factor`); CMC tidak berlaku saat konversi aktif.
- **GUM uncertainty**: repeatability Type A, komponen Type B dari user, `u_c`, Welch–Satterthwaite, `k`, `U` 2 significant figures, CMC floor.
- **Budget lingkungan terpisah**: suhu dan kelembapan dengan raw reading, mean, `U`.
- **Per-point tolerance** (tetap atau persen setpoint) dan conformity opsional (simple acceptance / guard band).
- **Multi-section**: satu laporan untuk beberapa fungsi/range, tiap section punya unit, standard, komponen, CMC, toleransi, conformity, resolusi, dan result mode sendiri.
- **Flexible readings**: jumlah bacaan UUT dan standard bebas per titik.
- **Placeholder lengkap**: scalar, row, raw eksplisit (`S#`, `U#`), raw gabungan (`STD_RAW`, `UUT_RAW`), generic `RAW*`, `% error`/`% result`, environment, additional reference.
- **Template multi-section**: blok `[[SECTION_BEGIN]] ... [[SECTION_END]]` di-clone otomatis per section; section setelah pertama mulai halaman baru.
- **Auto-trim baris**: baris data hasil/titik (`R#`) dan row group profile (`SEC_`, `MIN_`, `HOUR_`, ...) dihapus otomatis bila melebihi jumlah data.
- **Profile layer**: `general` jadi core; profile lain dapat menambah defaults, hook validasi/hitung, token khas, registry token, template, dan calc sendiri lewat contract di `references/profile-contract.md`.
- **Contoh profile `time`**: kalibrasi stopwatch/timer dari raw start/end time UUT + standard frequency generator dan counter timer, relative accuracy, tampilan `count_up` / `timing_accuracy`.

## Requirements

1. **Python 3.8+** (standard library saja, tanpa `pip install`).
2. **officecli CLI** untuk mengedit/membaca DOCX. Script mencari:
   1. environment variable `OFFICECLI`,
   2. binary `officecli` / `officecli.exe` di `PATH`,
   3. path legacy Windows `C:\Users\MUGHN\.config\opencode\bin\officecli.exe`.
3. **PDF export** memakai:
   - Windows: Microsoft Word + PowerShell COM (`Word.Application`), lalu
   - fallback: LibreOffice headless (`soffice` / `libreoffice`).
   Tanpa keduanya, DOCX tetap terbentuk dan script keluar dengan pesan jelas.
4. **Database standard (opsional)**: workflow agent bisa membaca `supabase-lab` / Recall System. Script Python tidak mengakses database; jika database tidak tersedia, masukkan data standard secara manual.

## Instalasi

Copy folder skill ke direktori skills OpenCode, misalnya:

```text
~/.config/opencode/skills/laporan-kalibrasi/
```

Atau clone repo:

```bash
git clone https://github.com/mugh/calibration_report_skill.git calibration_report_skill
```

Set lokasi officecli bila belum ada di `PATH`:

```powershell
$env:OFFICECLI = "C:\path\to\officecli.exe"
```

```bash
export OFFICECLI=/path/to/officecli
```

Cek profile contoh:

```bash
python scripts/profile_check.py time
```

## Cara pakai

Jalankan dari folder skill (folder yang berisi `SKILL.md`).

### 1. Hitung

```bash
python scripts/compute.py input.json -o result.json
```

Jika `result.ok` false, tampilkan `blockers` ke user dan berhenti.

### 2. Render sertifikat

Base template:

```bash
python scripts/render.py --input input.json --result result.json \
  --out "Laporan_<nomet>_<YYYYMMDD>.docx" --pdf
```

Template custom:

```bash
python scripts/render.py --input input.json --result result.json \
  --template "path/template.docx" \
  --out "Laporan_<nomet>_<YYYYMMDD>.docx" --pdf
```

Multi-section memakai template custom dengan marker:

```text
[[SECTION_BEGIN]]
{{S1_NO}}. {{S1_LABEL}} ({{S1_UNIT}})
{{S1_R1_SP}}  {{S1_R1_UUT}}  {{S1_R1_STD}}  {{S1_R1_RES}}  {{S1_R1_UNC}}
[[SECTION_END]]
```

### 3. Lembar perhitungan/traceability

```bash
python scripts/calc.py --input input.json --result result.json \
  --out "Laporan_<nomet>_<YYYYMMDD>_perhitungan.pdf"
```

Lembar perhitungan adalah bukti hitung internal, bukan sertifikat, dan tidak memuat PASS/FAIL atau kesimpulan conformity. Profile dapat mendefinisikan hook `calc` untuk format fleksibel (misal paragraf naratif tanpa tabel).

### 4. Profile

```bash
python scripts/compute.py profiles/time/tests/input.example.json -o result.json
python scripts/profile_check.py time
```

Detail contract profile: `references/profile-contract.md`.
Contoh implementasi: `profiles/time/`.

## Struktur repo

```text
.
├── SKILL.md
├── README.md
├── assets/
│   └── base_template.docx
├── docs/
│   ├── workflow.drawio
│   └── workflow.svg
├── examples/
│   ├── input.example.json
│   └── input.multisection.json
├── references/
│   ├── input-schema.md
│   ├── placeholders.md
│   └── profile-contract.md
├── scripts/
│   ├── compute.py
│   ├── render.py
│   ├── calc.py
│   ├── make_base.py
│   └── profile_check.py
└── profiles/
    └── time/
        ├── profile.json
        ├── hooks.py
        ├── notes.md
        └── tests/input.example.json
```

## Hard rules

- Tidak ada ekstrapolasi. Bacaan di luar range sertifikat = blocker.
- Sertifikat standard expired menghentikan seluruh laporan.
- Komponen uncertainty wajib dari user; profile tidak boleh menambah komponen yang tidak diberikan user.
- `U` dilaporkan 2 significant figures.
- Budget lingkungan terpisah dari `u_c` kalibrasi.
- Conformity opsional.
- Template custom harus DOCX; template base hanya untuk satu section.
- Laporan multi-section bersifat all-or-nothing: satu section blocked berarti laporan blocked.
- Profile tidak boleh mengubah hard rule core.

## Referensi

- Schema input, aritmetika, dan pesan error: `references/input-schema.md`
- Daftar placeholder template: `references/placeholders.md`
- Contract dan panduan membuat profile: `references/profile-contract.md`
- Catatan profile time: `profiles/time/notes.md`
- Workflow agent lengkap: `SKILL.md`

## Status

Core `general` sudah stabil untuk satu atau multi-section, termasuk konversi, flexible readings, dan environment. Profile `time` adalah referensi implementasi untuk perluasan profile berikutnya.
