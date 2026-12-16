#!/usr/bin/env python3
"""Build assets/base_template.docx through one officecli batch.

Dev-time asset builder. Every document mutation goes through officecli.
Run: python make_base.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "assets", "base_template.docx")
OFFICECLI = os.environ.get("OFFICECLI") or (
    shutil.which("officecli")
    or shutil.which("officecli.exe")
    or (
        r"C:\Users\MUGHN\.config\opencode\bin\officecli.exe"
        if os.path.exists(r"C:\Users\MUGHN\.config\opencode\bin\officecli.exe")
        else "officecli"
    )
)

W_INFO = "1814,2948,1814,3288"
W_ENV = "2948,1984,2948,1984"
W_RESULT = "1871,1417,1701,1928,1531,1417"
W_META = "1814,2948,1701,3402"
W_RAW = "510,1134,1134,1134,1985,1985,1985"
W_SIGN = "4932,4932"

MAX_ROWS = 10
HEADER_FILL = "D9D9D9"
BORDER = "single;4;000000"

COMMANDS = []


def run(*args):
    result = subprocess.run(
        [OFFICECLI, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        sys.stderr.write(result.stdout + "\n" + result.stderr + "\n")
        raise SystemExit(1)
    return result.stdout


def para(text, **props):
    payload = {"text": str(text)}
    payload.update({key: str(value) for key, value in props.items()})
    COMMANDS.append({
        "command": "add", "parent": "/body", "type": "paragraph",
        "props": payload,
    })


def table(data, widths):
    COMMANDS.append({
        "command": "add", "parent": "/body", "type": "table",
        "props": {
            "data": data,
            "colWidths": widths,
            "border.all": BORDER,
            "layout": "fixed",
            "padding": "40",
            "align": "center",
        },
    })


def cell(table_index, row, col, **props):
    COMMANDS.append({
        "command": "set",
        "path": f"/body/tbl[{table_index}]/tr[{row}]/tc[{col}]",
        "props": {key: str(value) for key, value in props.items()},
    })


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    if os.path.exists(OUT):
        run("close", OUT)
        os.remove(OUT)
    run("create", OUT)

    COMMANDS.append({
        "command": "set", "path": "/",
        "props": {"docDefaults.font": "Arial",
                  "docDefaults.fontSize": "8.5pt"},
    })
    COMMANDS.append({
        "command": "set", "path": "/section[1]",
        "props": {"pageWidth": "21cm", "pageHeight": "29.7cm",
                  "marginTop": "1.8cm", "marginBottom": "1.5cm",
                  "marginLeft": "1.8cm", "marginRight": "1.8cm"},
    })

    # ------------------------------------------------------------ page 1
    info = (
        "Instrument,{{NAMA}},Resolution,{{RESOLUSI}};"
        "Manufacture,{{MEREK}},Nomet,{{NOMET}};"
        "Range,{{RANGE}},User,{{PELANGGAN}};"
        "Serial Number,{{SN}},Location,{{ALAMAT}};"
        "Type,{{TIPE}},Date Received,{{TGL_TERIMA}};"
        "Cal. Location,{{LOKASI}},Cal. Date,{{TGL_KAL}};"
        "Set Point,{{SETPOINT}},Standard,{{STD_LIST}};"
        "Certificate No.,{{CERT_NO}},Reference,{{REFERENSI}}"
    )
    table(info, W_INFO)
    for row in range(1, 9):
        for col in (1, 3):
            cell(1, row, col, bold=True)

    para(" ", spaceAfter="0pt")
    table(
        "Room Temp.,{{SUHU}},Humidity,{{RH}};"
        "Barometer,{{BARO}},Gravitation,{{GRAV}}",
        W_ENV,
    )
    for row in (1, 2):
        for col in (1, 3):
            cell(2, row, col, bold=True)

    para("Measure {{BESARAN}}   |   Resolution: {{RESOLUSI}}   |   "
         "Input Type: {{INPUT_TYPE}}", align="center", bold=True,
         spaceBefore="6pt", spaceAfter="4pt")

    rows = [
        "STD Reading ({{UNIT}}),Inst ({{UNIT}}),STD Corr Factor ({{UNIT}}),"
        "Corrected STD ({{UNIT}}),{{RESULT_LABEL}} ({{UNIT}}),"
        "Uncer @95% K=2 ({{UNIT}})"
    ]
    for index in range(1, MAX_ROWS + 1):
        rows.append(
            f"{{{{R{index}_STD}}}},{{{{R{index}_UUT}}}},"
            f"{{{{R{index}_CORR}}}},{{{{R{index}_CSTD}}}},"
            f"{{{{R{index}_RES}}}},{{{{R{index}_UNC}}}}"
        )
    table(";".join(rows), W_RESULT)
    for col in range(1, 7):
        cell(3, 1, col, bold=True, align="center", fill=HEADER_FILL,
             valign="center")
    for row in range(2, MAX_ROWS + 2):
        for col in range(1, 7):
            cell(3, row, col, align="center")

    para("{{FOOTNOTE}}", size="7pt", italic=True, spaceBefore="2pt")

    para("Instrument Used For Calibration", bold=True, align="center",
         spaceBefore="8pt", spaceAfter="2pt")
    para("{{INSTRUMEN}}", align="center", spaceAfter="4pt")

    para("Specification Used for Calibration", bold=True, align="center",
         spaceBefore="4pt", spaceAfter="2pt")
    para("{{PROSEDUR}}", align="center")
    para("{{TOLERANSI}}", align="center", spaceAfter="4pt")

    para("{{CONFORMITY}}", bold=True, align="center", spaceBefore="4pt")
    para("{{RULE}}", align="center", size="7pt")

    para(" ", spaceAfter="0pt")
    table("Calibrated & Checked By,Approved By;{{TEKNISI}},{{APPROVER}};x,x",
          W_SIGN)
    for col in (1, 2):
        cell(4, 1, col, bold=True, align="center", fill=HEADER_FILL)
        cell(4, 2, col, align="center")
        cell(4, 3, col, align="center", text=" ")
        for _ in range(2):
            COMMANDS.append({
                "command": "add",
                "parent": f"/body/tbl[4]/tr[3]/tc[{col}]",
                "type": "paragraph",
                "props": {"text": " ", "spaceAfter": "0pt"},
            })

    para("The report shall not be reproduced except in full without approval "
         "of the laboratory can provide assurance that parts of a report are "
         "not taken out of context.", size="7pt", align="center",
         spaceBefore="6pt")
    para("{{DOC_NO}}", size="7pt")

    # ------------------------------------------------------------ page 2
    para("REKAMAN DATA MENTAH KALIBRASI", bold=True, size="11pt",
         align="center", pageBreakBefore="true", spaceAfter="4pt")

    meta = (
        "Tanggal terima,{{TGL_TERIMA}},Pembuat,{{MEREK}};"
        "Nama Perusahaan,{{PELANGGAN}},Type / Model,{{TIPE}};"
        "Alamat,{{ALAMAT}},Nomor Seri,{{SN}};"
        "Nama Alat,{{NAMA}},Kapasitas,{{RANGE}};"
        "Prosedur Kalibrasi,{{PROSEDUR}},Resolusi,{{RESOLUSI}};"
        "Temperatur Ruangan,{{SUHU}},Kelembaban,{{RH}};"
        "Nomor Metrologi,{{NOMET}},Kalibrator,{{STD_LIST}}"
    )
    table(meta, W_META)
    for row in range(1, 8):
        for col in (1, 3):
            cell(5, row, col, bold=True)

    rows = ["No,Set Point,Alat,Resolusi,Standard 1,Standard 2,Standard 3"]
    for index in range(1, MAX_ROWS + 1):
        rows.append(
            f"{{{{R{index}_NO}}}},{{{{R{index}_SP}}}},"
            f"{{{{R{index}_UUT_RAW}}}},{{{{R{index}_RESO}}}},"
            f"{{{{R{index}_S1}}}},{{{{R{index}_S2}}}},{{{{R{index}_S3}}}}"
        )
    table(";".join(rows), W_RAW)
    for col in range(1, 8):
        cell(6, 1, col, bold=True, align="center", fill=HEADER_FILL)
    for row in range(2, MAX_ROWS + 2):
        for col in range(1, 8):
            cell(6, row, col, align="center")

    para("Kalibrator Yang Dipergunakan :", bold=True, spaceBefore="8pt")
    para("{{INSTRUMEN}}", spaceAfter="4pt")
    para("Specification Used for Calibration", bold=True)
    para("{{PROSEDUR}}")

    para(" ", spaceAfter="0pt")
    table("Dikalibrasi Oleh :,;Nama,{{TEKNISI}};Paraf,\u00a0", W_SIGN)
    cell(7, 1, 1, bold=True)
    cell(7, 1, 2, bold=True)
    cell(7, 3, 2, align="center")
    for _ in range(2):
        COMMANDS.append({
            "command": "add",
            "parent": "/body/tbl[7]/tr[3]/tc[2]",
            "type": "paragraph",
            "props": {"text": " ", "spaceAfter": "0pt"},
        })

    handle, batch_path = tempfile.mkstemp(suffix=".json")
    os.close(handle)
    try:
        with open(batch_path, "w", encoding="utf-8") as stream:
            json.dump(COMMANDS, stream, ensure_ascii=False)
        run("batch", OUT, "--input", batch_path, "--stop-on-error")
    finally:
        os.remove(batch_path)

    run("close", OUT)
    print(OUT)


if __name__ == "__main__":
    main()
