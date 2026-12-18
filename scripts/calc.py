#!/usr/bin/env python3
"""Build the calculation / traceability PDF.

The PDF is an internal review document, not the calibration certificate.
It contains four sections: instrument information, raw readings, result
calculation, and uncertainty calculation.

Usage:
    python calc.py --input input.json --result result.json \
        --out Laporan_<nomet>_<YYYYMMDD>_perhitungan.pdf
"""

import argparse
import atexit
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

from render import (
    finish_pdf,
    fmt,
    fmt_date,
    fmt_u,
    run,
    unit_text,
)

from compute import load_profile, normalize_sections, require_release_lock, section_view, software_version

HERE = os.path.dirname(os.path.abspath(__file__))

PAGE_WIDTH = "29.7cm"
PAGE_HEIGHT = "21cm"
BORDER = "single;4;000000"
HEADER_FILL = "D9D9D9"


def version_line(result):
    """Footer traceability stamp: software version/commit + profile version."""
    sw = result.get("software") or software_version()
    parts = [
        f"Software: {sw.get('name', 'calibration_report_skill')} "
        f"{sw.get('version', 'unknown')}"
    ]
    if sw.get("commit"):
        parts.append(f"commit {sw['commit']}")
    release = result.get("release_lock")
    if release:
        if release.get("locked"):
            rel_text = f"release sha256 {(release.get('sha256') or '')[:12]}"
            if release.get("approved_by"):
                rel_text += (
                    f", approved by {release['approved_by']} "
                    f"{release.get('approved_at', '')}"
                ).rstrip()
            parts.append(rel_text)
        elif release.get("dev"):
            parts.append("release UNLOCKED (development only)")
    profile = result.get("profile") or "general"
    if profile == "general":
        parts.append("Profile: general (built-in)")
    else:
        pv = result.get("profile_version") or "unknown"
        lock = result.get("profile_lock") or {}
        if lock.get("locked"):
            sha = (lock.get("sha256") or "")[:12]
            lock_text = f"lock sha256 {sha}" if sha else "locked"
            if lock.get("approved_by"):
                lock_text += (
                    f", approved by {lock['approved_by']} "
                    f"{lock.get('approved_at', '')}".rstrip()
                )
        else:
            lock_text = "UNLOCKED (development only)"
        parts.append(f"Profile: {profile} v{pv} ({lock_text})")
    return " | ".join(parts)


# ---------------------------------------------------------------- formatting

def decimals_from_resolution(res):
    if res in (None, "", 0):
        return None
    try:
        value = abs(float(res))
    except (TypeError, ValueError):
        return None
    if value == 0:
        return None
    text = f"{value:.12f}".rstrip("0").rstrip(".")
    if "." not in text:
        return 0
    return len(text.split(".", 1)[1])


def fnum(value, digits=6):
    if value is None:
        return "-"
    try:
        value = float(value)
    except (TypeError, ValueError):
        return str(value)
    if math.isinf(value):
        return "\u221e"
    if value == 0:
        return "0"
    return f"{value:.{digits}g}"


def join_values(values, decimals):
    return ", ".join(fmt(value, decimals) for value in values) if values else "-"


def csv_cell(value):
    text = "" if value is None else str(value)
    if any(char in text for char in ',";\n'):
        return '"' + text.replace('"', '""') + '"'
    return text


def csv_table(rows):
    return ";".join(
        ",".join(csv_cell(cell) for cell in row)
        for row in rows
    )


# ---------------------------------------------------------------- docx build

class Builder:
    def __init__(self):
        self.commands = []
        self.tables = 0

    def para(self, text, **props):
        payload = {"text": str(text)}
        payload.update({key: str(value) for key, value in props.items()})
        self.commands.append({
            "command": "add",
            "parent": "/body",
            "type": "paragraph",
            "props": payload,
        })

    def table(self, rows, widths, bold_cols=(), center_cols=(), header=True):
        self.tables += 1
        index = self.tables
        self.commands.append({
            "command": "add",
            "parent": "/body",
            "type": "table",
            "props": {
                "data": csv_table(rows),
                "colWidths": ",".join(str(int(width)) for width in widths),
                "border.all": BORDER,
                "layout": "fixed",
                "padding": "40",
                "align": "center",
            },
        })
        if header:
            for col in range(1, len(rows[0]) + 1):
                self.commands.append({
                    "command": "set",
                    "path": f"/body/tbl[{index}]/tr[1]/tc[{col}]",
                    "props": {
                        "bold": "true",
                        "fill": HEADER_FILL,
                        "align": "center",
                        "valign": "center",
                    },
                })
        for col in bold_cols:
            for row in range(2, len(rows) + 1):
                self.commands.append({
                    "command": "set",
                    "path": f"/body/tbl[{index}]/tr[{row}]/tc[{col}]",
                    "props": {"bold": "true"},
                })
        for col in center_cols:
            for row in range(2, len(rows) + 1):
                self.commands.append({
                    "command": "set",
                    "path": f"/body/tbl[{index}]/tr[{row}]/tc[{col}]",
                    "props": {"align": "center"},
                })
        return index

    def save(self, path):
        handle, batch_path = tempfile.mkstemp(suffix=".json")
        os.close(handle)
        try:
            with open(batch_path, "w", encoding="utf-8") as stream:
                json.dump(self.commands, stream, ensure_ascii=False)
            run(["batch", path, "--input", batch_path, "--stop-on-error"])
        finally:
            os.remove(batch_path)


def raw_standard_decimals(data):
    decimals = []
    for std in data.get("standards", []) or []:
        if std.get("role", "standard") != "standard":
            continue
        dec = decimals_from_resolution(std.get("resolusi"))
        if dec is not None:
            decimals.append(dec)
    return max(decimals) if decimals else 3


def build_docx(data, result, path):
    uut = data.get("uut", {}) or {}
    result_uut = result.get("uut", {}) or {}
    conversion = data.get("conversion", {}) or {}
    result_conversion = result.get("conversion") or {}
    unit = unit_text(
        data.get("unit")
        or conversion.get("to")
        or result_uut.get("unit")
        or "\u00b0C"
    )
    standards = data.get("standards", []) or []
    correction_standards = [
        std for std in standards
        if std.get("role", "standard") == "standard"
    ]
    std_unit = unit_text(
        conversion.get("from")
        or (correction_standards[0].get("unit") if correction_standards else "")
        or unit
    )
    factor = conversion.get("factor")
    if factor is None:
        factor = result_conversion.get("factor")
    try:
        factor = float(factor) if factor not in (None, "") else None
    except (TypeError, ValueError):
        factor = None
    has_conversion = bool(conversion)

    points = result.get("points", [])
    uut_dec = result_uut.get("decimals")
    if uut_dec is None:
        uut_dec = decimals_from_resolution(uut.get("resolusi"))
    raw_std_dec = raw_standard_decimals(data)
    first_dec = points[0].get("decimals", {}) if points else {}
    result_dec = first_dec.get("result")
    if result_dec is None:
        result_dec = uut_dec or raw_std_dec or 2

    result_mode = result.get("result_mode", "deviation")
    result_label = "Koreksi" if result_mode == "correction" else "Deviasi"

    std_cert = ", ".join(
        str(std.get("no_cer"))
        for std in correction_standards
        if std.get("no_cer")
    ) or "-"
    uut_cert = uut.get("no_cer") or uut.get("no_cert") or "-"
    report_cert = (
        data.get("cert_no")
        or data.get("lab", {}).get("cert_no")
        or "-"
    )

    holder = Builder()
    holder.commands.append({
        "command": "set",
        "path": "/",
        "props": {
            "docDefaults.font": "Arial",
            "docDefaults.fontSize": "8.5pt",
        },
    })
    holder.commands.append({
        "command": "set",
        "path": "/section[1]",
        "props": {
            "pageWidth": PAGE_WIDTH,
            "pageHeight": PAGE_HEIGHT,
            "orientation": "landscape",
            "marginTop": "1.5cm",
            "marginBottom": "1.2cm",
            "marginLeft": "1.0cm",
            "marginRight": "1.0cm",
        },
    })

    # ------------------------------------------------------------ title
    holder.para(
        "LEMBAR PERHITUNGAN KALIBRASI",
        bold=True, size="16pt", align="center", spaceAfter="2pt",
    )
    holder.para(
        "Dokumen internal untuk review dan traceability. Bukan sertifikat kalibrasi.",
        italic=True, size="8.5pt", align="center", spaceAfter="8pt",
    )

    # ------------------------------------------------------------ section 1
    holder.para("1. INFORMASI ALAT YANG DIKALIBRASI", bold=True, size="11pt",
                spaceBefore="4pt", spaceAfter="4pt")
    info_rows = [
        ["Nomet", uut.get("nomet", "-"), "Nama", uut.get("nama", "-")],
        ["Merek", uut.get("merek", "-"), "Tipe / Model", uut.get("tipe", "-")],
        ["Serial Number", uut.get("sn", "-"), "Range", uut.get("range", "-")],
        ["Resolution", f'{fmt(uut.get("resolusi"), uut_dec)} {unit}'.strip(),
         "Reference", uut.get("referensi", "-")],
        ["Pelanggan", uut.get("pelanggan", "-"), "Lokasi", uut.get("lokasi", "-")],
        ["Tanggal terima", fmt_date(uut.get("tanggal_terima")),
         "Tanggal kalibrasi", fmt_date(uut.get("tanggal_kalibrasi"))],
        ["Dikalibrasi oleh", uut.get("teknisi", "-"),
         "Disetujui oleh", uut.get("approver", "-")],
        ["No. Sertifikat Laporan", report_cert, "No. Certificate Alat", uut_cert],
        ["No. Certificate Standard", std_cert, "Result", result_label],
        ["Konversi", (
            f"1 {std_unit} = {fnum(factor)} {unit}"
            if has_conversion else "Tidak ada"
        ), "Besaran / Input Type", (
            f"{data.get('quantity', '-')} / {data.get('input_type', '-')}"
        )],
    ]
    holder.table(info_rows, [2700, 5000, 2700, 5000],
                 bold_cols=(1, 3), header=False)

    holder.para("Standard yang digunakan", bold=True, size="10pt",
                spaceBefore="8pt", spaceAfter="3pt")
    std_rows = [[
        "Nomet", "Nama", "No Cert", "Due", "Allowed", "Unit",
        "Resolusi", "Cert U", "k", "Drift", "Traceability",
    ]]
    for std in correction_standards:
        std_rows.append([
            std.get("nomet", "-"),
            std.get("nama", "-"),
            std.get("no_cer", "-"),
            fmt_date(std.get("due")),
            std.get("allowed", "-"),
            std.get("unit", std_unit),
            fnum(std.get("resolusi")),
            fnum(std.get("cert_U")),
            fnum(std.get("cert_k")),
            std.get("drift", "-"),
            std.get("traceable", "-"),
        ])
    if len(std_rows) == 1:
        std_rows.append(["-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-"])
    holder.table(std_rows, [900, 2100, 1300, 1000, 800, 800, 1000, 1000,
                            600, 2600, 2400],
                 center_cols=(1, 4, 6, 7, 8, 9))

    if result.get("warnings"):
        holder.para("Catatan / warning", bold=True, size="9pt",
                    spaceBefore="8pt", spaceAfter="2pt")
        for warning in result.get("warnings", []):
            holder.para("- " + str(warning), size="8pt", spaceAfter="1pt")

    # ------------------------------------------------------------ section 2
    holder.para("2. DATA MENTAH", bold=True, size="11pt",
                spaceBefore="12pt", spaceAfter="3pt")
    holder.para(
        "Nilai standard pada bagian ini ditulis dalam satuan asli standard. "
        "Konversi ke satuan UUT dilakukan pada bagian 3.",
        italic=True, size="8pt", spaceAfter="4pt",
    )
    raw_rows = [[
        "No", f"Set Point ({unit})",
        f"UUT readings ({unit})", f"UUT mean ({unit})",
        f"Standard readings ({std_unit})", f"Std mean ({std_unit})",
        "n UUT", "n Std",
    ]]
    for point in points:
        raw_rows.append([
            point.get("index", "-"),
            fmt(point.get("setpoint"), result_dec),
            join_values(point.get("uut_readings", []), uut_dec),
            fmt(point.get("uut_mean"), uut_dec),
            join_values(point.get("std_readings_raw", []), raw_std_dec),
            fmt(point.get("std_mean_raw"), raw_std_dec),
            len(point.get("uut_readings", [])),
            len(point.get("std_readings", [])),
        ])
    holder.table(raw_rows, [600, 1500, 3400, 1500, 3400, 1500, 900, 900],
                 center_cols=(1, 2, 4, 7, 8))

    # ------------------------------------------------------------ section 3
    holder.para("3. PERHITUNGAN RESULT (KOREKSI / DEVIASI)", bold=True,
                size="11pt", pageBreakBefore="true", spaceBefore="0pt",
                spaceAfter="3pt")
    if has_conversion:
        holder.para(
            f"Konversi: 1 {std_unit} = {fnum(factor)} {unit}. "
            f"Standard + koreksi dihitung dalam {std_unit}, lalu dikonversi "
            f"ke {unit}.",
            size="8.5pt", spaceAfter="4pt",
        )
    else:
        holder.para(
            "Satuan standard dan UUT sama; tidak ada faktor konversi.",
            size="8.5pt", spaceAfter="4pt",
        )

    for point in points:
        number = point.get("index", "-")
        setpoint = fmt(point.get("setpoint"), result_dec)
        holder.para(
            f"3.{number} Titik {number} \u2014 Set point {setpoint} {unit}",
            bold=True, size="10pt", spaceBefore="8pt", spaceAfter="2pt",
        )
        uut_readings = point.get("uut_readings", [])
        std_readings = point.get("std_readings_raw", [])
        holder.para(
            f"Pembacaan UUT: {join_values(uut_readings, uut_dec)} {unit}",
            size="8.5pt", spaceAfter="1pt",
        )
        holder.para(
            f"Pembacaan standard: {join_values(std_readings, raw_std_dec)} "
            f"{std_unit}",
            size="8.5pt", spaceAfter="1pt",
        )

        n_uut = len(uut_readings)
        if n_uut > 1:
            holder.para(
                f"Rata-rata UUT = ({' + '.join(fmt(x, uut_dec) for x in uut_readings)})"
                f" / {n_uut} = {fmt(point.get('uut_mean'), uut_dec)} {unit}",
                size="8.5pt", spaceAfter="1pt",
            )
        else:
            holder.para(
                f"Rata-rata UUT = {fmt(point.get('uut_mean'), uut_dec)} {unit}",
                size="8.5pt", spaceAfter="1pt",
            )

        n_std = len(std_readings)
        if n_std > 1:
            holder.para(
                f"Rata-rata standard = ({' + '.join(fmt(x, raw_std_dec) for x in std_readings)})"
                f" / {n_std} = {fmt(point.get('std_mean_raw'), raw_std_dec)} "
                f"{std_unit}",
                size="8.5pt", spaceAfter="1pt",
            )
        else:
            holder.para(
                f"Rata-rata standard = {fmt(point.get('std_mean_raw'), raw_std_dec)} "
                f"{std_unit}",
                size="8.5pt", spaceAfter="1pt",
            )

        for corr in point.get("corrections", []):
            holder.para(
                f"Koreksi {corr.get('nomet')}: C({fmt(point.get('std_mean_raw'), raw_std_dec)} "
                f"{std_unit}) = {fmt(corr.get('value'), raw_std_dec)} {std_unit} "
                f"[{corr.get('status')}; {corr.get('detail')}]; total = "
                f"{fmt(point.get('std_correction_raw'), raw_std_dec)} {std_unit}",
                size="8pt", spaceAfter="1pt",
            )
        holder.para(
            f"Standard terkoreksi = {fmt(point.get('std_mean_raw'), raw_std_dec)} "
            f"+ {fmt(point.get('std_correction_raw'), raw_std_dec)} = "
            f"{fmt(point.get('std_corrected_raw'), raw_std_dec)} {std_unit}",
            size="8.5pt", spaceAfter="1pt",
        )
        if has_conversion:
            holder.para(
                f"Konversi ke unit UUT = {fmt(point.get('std_corrected_raw'), raw_std_dec)} "
                f"{std_unit} x {fnum(factor)} = "
                f"{fmt(point.get('std_corrected'), first_dec.get('std'))} {unit}",
                size="8.5pt", spaceAfter="1pt",
            )
        else:
            holder.para(
                f"Standard terkoreksi (unit UUT) = "
                f"{fmt(point.get('std_corrected'), first_dec.get('std'))} {unit}",
                size="8.5pt", spaceAfter="1pt",
            )
        holder.para(
            f"Deviasi = UUT mean - standard terkoreksi = "
            f"{fmt(point.get('uut_mean'), uut_dec)} - "
            f"{fmt(point.get('std_corrected'), first_dec.get('std'))} = "
            f"{fmt(point.get('deviation'), result_dec)} {unit}; "
            f"koreksi = -deviasi = {fmt(point.get('correction'), result_dec)} {unit}",
            size="8.5pt", spaceAfter="1pt",
        )
        holder.para(
            f"Result yang dilaporkan ({result_label}) = "
            f"{fmt(point.get('result_value'), result_dec)} {unit}",
            bold=True, size="8.5pt", spaceAfter="2pt",
        )

    holder.para("Ringkasan perhitungan result", bold=True, size="10pt",
                spaceBefore="8pt", spaceAfter="3pt", keepNext="true")
    summary_rows = [[
        "No", f"Set Point ({unit})", f"Std mean ({std_unit})",
        f"Koreksi ({std_unit})", f"Std terkoreksi ({std_unit})",
        "Faktor Konversi", f"Std terkoreksi ({unit})", f"UUT mean ({unit})",
        f"Deviasi ({unit})", f"Koreksi ({unit})", f"Result ({unit})",
    ]]
    for point in points:
        summary_rows.append([
            point.get("index", "-"),
            fmt(point.get("setpoint"), result_dec),
            fmt(point.get("std_mean_raw"), raw_std_dec),
            fmt(point.get("std_correction_raw"), raw_std_dec),
            fmt(point.get("std_corrected_raw"), raw_std_dec),
            fnum(factor) if has_conversion else "-",
            fmt(point.get("std_corrected"), first_dec.get("std")),
            fmt(point.get("uut_mean"), uut_dec),
            fmt(point.get("deviation"), result_dec),
            fmt(point.get("correction"), result_dec),
            fmt(point.get("result_value"), result_dec),
        ])
    holder.table(summary_rows,
                 [500, 1300, 1300, 1300, 1450, 1500, 1450, 1300, 1300,
                  1300, 1300],
                 center_cols=tuple(range(1, 12)))

    # ------------------------------------------------------------ section 4
    holder.para("4. PERHITUNGAN UNCERTAINTY", bold=True, size="11pt",
                pageBreakBefore="true", spaceBefore="0pt", spaceAfter="3pt")
    if has_conversion:
        holder.para(
            f"Komponen standard-domain dihitung dalam {std_unit}. Koefisien "
            f"sensitivitas efektifnya c = c_template x {fnum(factor)} "
            f"({unit}/{std_unit}); komponen UUT tetap memakai c_template. "
            f"CMC tidak berlaku karena konversi satuan.",
            size="8.5pt", spaceAfter="4pt",
        )
    else:
        holder.para(
            "Satuan standard dan UUT sama; c efektif = c_template.",
            size="8.5pt", spaceAfter="4pt",
        )

    for point in points:
        number = point.get("index", "-")
        setpoint = fmt(point.get("setpoint"), result_dec)
        holder.para(
            f"4.{number} Titik {number} \u2014 Set point {setpoint} {unit}",
            bold=True, size="10pt", spaceBefore="8pt", spaceAfter="2pt",
        )
        comp_rows = [[
            "No", "Komponen", "Tipe", "Distribusi", "ui", "Unit ui",
            "c template", "c efektif", f"c x ui ({unit})", "dof",
        ]]
        for idx, comp in enumerate(point.get("components", []), start=1):
            comp_unit = std_unit if comp.get("domain") == "std" else unit
            comp_rows.append([
                idx,
                comp.get("name", "-"),
                comp.get("type", "-"),
                comp.get("distribution", "-"),
                fnum(comp.get("ui")),
                comp_unit,
                fnum(comp.get("c_template")),
                fnum(comp.get("c")),
                fnum((comp.get("c") or 0) * (comp.get("ui") or 0)),
                fnum(comp.get("dof")),
            ])
        holder.table(comp_rows, [500, 2700, 600, 1200, 1400, 1000, 1100,
                                 1100, 1600, 800],
                     center_cols=(1, 3, 5, 7, 8, 9, 10))
        for idx, comp in enumerate(point.get("components", []), start=1):
            if comp.get("note"):
                holder.para(
                    f"({idx}) {comp.get('name')}: {comp.get('note')}",
                    size="7.5pt", spaceAfter="1pt",
                )
        holder.para(
            f"u_c = sqrt(Σ(c_i x u_i)^2) = {fnum(point.get('uc'), 8)} {unit}",
            size="8.5pt", spaceAfter="1pt",
        )
        holder.para(
            f"nu_eff = {fnum(point.get('nu_eff'), 8)}; k = {fnum(point.get('k'), 8)}",
            size="8.5pt", spaceAfter="1pt",
        )
        holder.para(
            f"U = k x u_c = {fnum(point.get('U_computed'), 8)} {unit}; "
            f"U (2 sf) = {fmt_u(point.get('U_computed'))} {unit}",
            size="8.5pt", spaceAfter="1pt",
        )
        if has_conversion:
            holder.para(
                f"CMC tidak diterapkan. U yang dilaporkan = "
                f"{fmt_u(point.get('U_report_2sf'))} {unit}.",
                size="8.5pt", spaceAfter="1pt",
            )
        elif point.get("cmc") is not None:
            holder.para(
                f"CMC = {fnum(point.get('cmc'), 8)} {unit}; "
                f"U report = max(U, CMC) = {fmt_u(point.get('U_report_2sf'))} {unit}"
                + (" (CMC dipakai)" if point.get("cmc_applied") else ""),
                size="8.5pt", spaceAfter="1pt",
            )
        else:
            holder.para(
                f"CMC tidak tersedia; U report = {fmt_u(point.get('U_report_2sf'))} {unit}.",
                size="8.5pt", spaceAfter="1pt",
            )

    holder.para("Ringkasan uncertainty", bold=True, size="10pt",
                spaceBefore="8pt", spaceAfter="3pt", keepNext="true")
    unc_rows = [[
        "No", f"Set Point ({unit})", "u_c", "nu_eff", "k", "U computed",
        "CMC", "U report",
    ]]
    for point in points:
        unc_rows.append([
            point.get("index", "-"),
            fmt(point.get("setpoint"), result_dec),
            fnum(point.get("uc"), 6),
            fnum(point.get("nu_eff"), 4),
            fnum(point.get("k"), 4),
            fmt_u(point.get("U_computed")),
            fnum(point.get("cmc"), 8) if point.get("cmc") is not None else "-",
            fmt_u(point.get("U_report_2sf")),
        ])
    holder.table(unc_rows, [700, 1600, 1700, 1100, 900, 1700, 1400, 1600],
                 center_cols=tuple(range(1, 9)))

    env = result.get("environment", {}) or {}
    if env:
        holder.para("Ketidakpastian lingkungan (terpisah)", bold=True,
                    size="10pt", spaceBefore="8pt", spaceAfter="2pt")
        holder.para(
            "Budget lingkungan tidak ditambahkan ke u_c kalibrasi.",
            italic=True, size="8pt", spaceAfter="3pt",
        )
        env_rows = [["Quantity", "Mean", "U", "Unit", "Keterangan"]]
        for key in ("temperature", "humidity"):
            block = env.get(key)
            if not block:
                continue
            env_rows.append([
                key,
                fmt(block.get("mean"), block.get("decimals")),
                fmt_u(block.get("U_report")),
                unit_text(block.get("unit")),
                "repeatability + certificate + resolution",
            ])
        holder.table(env_rows, [2000, 2000, 1600, 1600, 5000])

    holder.para(
        "Dokumen ini dihasilkan otomatis oleh skill laporan-kalibrasi. "
        "Gunakan bersama sertifikat dan data asli untuk audit traceability.",
        italic=True, size="7.5pt", spaceBefore="10pt",
    )
    holder.para(
        version_line(result),
        size="7pt", spaceBefore="2pt",
    )

    holder.save(path)


def section_context(common, section, result):
    view = section_view(common, section)
    conversion = view.get("conversion") or {}
    factor = 1.0
    if conversion:
        try:
            factor = float(conversion.get("factor"))
        except (TypeError, ValueError):
            factor = 1.0
    has_conversion = bool(conversion)
    result_uut = result.get("uut", {}) or {}
    unit = unit_text(
        view.get("unit")
        or conversion.get("to")
        or result_uut.get("unit")
        or "\u00b0C"
    )
    standards = view.get("standards", []) or []
    correction_standards = [
        std for std in standards
        if std.get("role", "standard") == "standard"
    ]
    std_unit = unit_text(
        conversion.get("from")
        or (correction_standards[0].get("unit") if correction_standards else "")
        or unit
    )
    points = result.get("points", []) or []
    uut_dec = result_uut.get("decimals")
    raw_std_dec = raw_standard_decimals(view)
    first_dec = points[0].get("decimals", {}) if points else {}
    result_dec = first_dec.get("result")
    if result_dec is None:
        result_dec = uut_dec or raw_std_dec or 2
    result_mode = result.get("result_mode", "deviation")
    return {
        "view": view,
        "section": section,
        "result": result,
        "unit": unit,
        "std_unit": std_unit,
        "factor": factor,
        "has_conversion": has_conversion,
        "points": points,
        "uut_dec": uut_dec,
        "uut_res": result_uut.get("resolusi"),
        "raw_std_dec": raw_std_dec,
        "result_dec": result_dec,
        "result_mode": result_mode,
        "result_label": "Koreksi" if result_mode == "correction" else "Deviasi",
        "correction_standards": correction_standards,
    }


def build_docx_multi(data, result, path):
    common, sections = normalize_sections(data)
    section_results = result.get("sections") or []
    if len(section_results) != len(sections):
        raise SystemExit("Result JSON is older than the input; recompute first.")

    contexts = [
        section_context(common, section, section_result)
        for section, section_result in zip(sections, section_results)
    ]
    uut = common.get("uut", {}) or {}
    report_cert = (
        common.get("cert_no")
        or common.get("lab", {}).get("cert_no")
        or "-"
    )
    uut_cert = uut.get("no_cer") or uut.get("no_cert") or "-"

    all_standards = {}
    for ctx in contexts:
        for std in ctx["view"].get("standards", []) or []:
            key = (str(std.get("nomet")), str(std.get("unit")))
            all_standards[key] = std
    correction_standards = [
        std for std in all_standards.values()
        if std.get("role", "standard") == "standard"
    ]
    std_cert = ", ".join(
        str(std.get("no_cer")) for std in correction_standards if std.get("no_cer")
    ) or "-"

    resolutions = {ctx["uut_res"] for ctx in contexts}
    if len(resolutions) == 1:
        resolution = f'{fmt(resolutions.pop(), contexts[0]["uut_dec"])} {contexts[0]["unit"]}'.strip()
    else:
        resolution = "Per bagian"

    holder = Builder()
    holder.commands.append({
        "command": "set",
        "path": "/",
        "props": {
            "docDefaults.font": "Arial",
            "docDefaults.fontSize": "8.5pt",
        },
    })
    holder.commands.append({
        "command": "set",
        "path": "/section[1]",
        "props": {
            "pageWidth": PAGE_WIDTH,
            "pageHeight": PAGE_HEIGHT,
            "orientation": "landscape",
            "marginTop": "1.5cm",
            "marginBottom": "1.2cm",
            "marginLeft": "1.0cm",
            "marginRight": "1.0cm",
        },
    })

    holder.para(
        "LEMBAR PERHITUNGAN KALIBRASI",
        bold=True, size="16pt", align="center", spaceAfter="2pt",
    )
    holder.para(
        "Dokumen internal untuk review dan traceability. Bukan sertifikat kalibrasi.",
        italic=True, size="8.5pt", align="center", spaceAfter="8pt",
    )
    holder.para(
        "1. INFORMASI ALAT YANG DIKALIBRASI",
        bold=True, size="11pt", spaceBefore="4pt", spaceAfter="4pt",
    )
    info_rows = [
        ["Nomet", uut.get("nomet", "-"), "Nama", uut.get("nama", "-")],
        ["Merek", uut.get("merek", "-"), "Tipe / Model", uut.get("tipe", "-")],
        ["Serial Number", uut.get("sn", "-"), "Range", uut.get("range", "-")],
        ["Resolution", resolution, "Reference", uut.get("referensi", "-")],
        ["Pelanggan", uut.get("pelanggan", "-"), "Lokasi", uut.get("lokasi", "-")],
        ["Tanggal terima", fmt_date(uut.get("tanggal_terima")),
         "Tanggal kalibrasi", fmt_date(uut.get("tanggal_kalibrasi"))],
        ["Dikalibrasi oleh", uut.get("teknisi", "-"),
         "Disetujui oleh", uut.get("approver", "-")],
        ["No. Sertifikat Laporan", report_cert, "No. Certificate Alat", uut_cert],
        ["No. Certificate Standard", std_cert, "Jumlah bagian", str(len(contexts))],
        ["Bagian", ", ".join(
            f"{ctx['section'].get('label')} ({ctx['unit']})" for ctx in contexts
        ), "Result", "Deviasi / koreksi per bagian"],
    ]
    holder.table(info_rows, [2700, 5000, 2700, 5000],
                 bold_cols=(1, 3), header=False)

    holder.para("Standard yang digunakan", bold=True, size="10pt",
                spaceBefore="8pt", spaceAfter="3pt")
    std_rows = [[
        "Nomet", "Nama", "No Cert", "Due", "Allowed", "Unit",
        "Resolusi", "Cert U", "k", "Drift", "Traceability",
    ]]
    for std in correction_standards:
        std_rows.append([
            std.get("nomet", "-"),
            std.get("nama", "-"),
            std.get("no_cer", "-"),
            fmt_date(std.get("due")),
            std.get("allowed", "-"),
            std.get("unit") or "-",
            fnum(std.get("resolusi")),
            fnum(std.get("cert_U")),
            fnum(std.get("cert_k")),
            std.get("drift", "-"),
            std.get("traceable", "-"),
        ])
    if len(std_rows) == 1:
        std_rows.append(["-"] * 11)
    holder.table(std_rows, [900, 2100, 1300, 1000, 800, 800, 1000, 1000,
                            600, 2600, 2400],
                 center_cols=(1, 4, 6, 7, 8, 9))

    for number, ctx in enumerate(contexts, start=1):
        unit = ctx["unit"]
        std_unit = ctx["std_unit"]
        factor = ctx["factor"]
        has_conversion = ctx["has_conversion"]
        points = ctx["points"]
        uut_dec = ctx["uut_dec"]
        raw_std_dec = ctx["raw_std_dec"]
        result_dec = ctx["result_dec"]
        result_label = ctx["result_label"]

        holder.para(
            f"BAGIAN {number} \u2014 {ctx['section'].get('label')}",
            bold=True, size="13pt", pageBreakBefore="true",
            spaceBefore="0pt", spaceAfter="3pt",
        )
        holder.para(
            f"Besaran: {ctx['section'].get('quantity') or '-'}   |   "
            f"Satuan: {unit}   |   Result: {result_label}   |   "
            f"{len(points)} titik",
            size="8.5pt", italic=True, spaceAfter="4pt",
        )

        holder.para("2. DATA MENTAH", bold=True, size="10pt",
                    spaceBefore="6pt", spaceAfter="3pt")
        holder.para(
            "Nilai standard ditulis dalam satuan asli standard. Konversi ke "
            "satuan UUT dilakukan pada bagian 3.",
            italic=True, size="8pt", spaceAfter="4pt",
        )
        raw_rows = [[
            "No", f"Set Point ({unit})",
            f"UUT readings ({unit})", f"UUT mean ({unit})",
            f"Standard readings ({std_unit})", f"Std mean ({std_unit})",
            "n UUT", "n Std",
        ]]
        for point in points:
            raw_rows.append([
                point.get("index", "-"),
                fmt(point.get("setpoint"), result_dec),
                join_values(point.get("uut_readings", []), uut_dec),
                fmt(point.get("uut_mean"), uut_dec),
                join_values(point.get("std_readings_raw", []), raw_std_dec),
                fmt(point.get("std_mean_raw"), raw_std_dec),
                len(point.get("uut_readings", [])),
                len(point.get("std_readings", [])),
            ])
        holder.table(raw_rows, [600, 1500, 3400, 1500, 3400, 1500, 900, 900],
                     center_cols=(1, 2, 4, 7, 8))

        holder.para("3. PERHITUNGAN RESULT (KOREKSI / DEVIASI)", bold=True,
                    size="10pt", spaceBefore="10pt",
                    spaceAfter="3pt")
        if has_conversion:
            holder.para(
                f"Konversi: 1 {std_unit} = {fnum(factor)} {unit}. Standard + "
                f"koreksi dihitung dalam {std_unit}, lalu dikonversi ke {unit}.",
                size="8.5pt", spaceAfter="4pt",
            )
        else:
            holder.para(
                "Satuan standard dan UUT sama; tidak ada faktor konversi.",
                size="8.5pt", spaceAfter="4pt",
            )
        for point in points:
            if has_conversion:
                formula = (
                    f"Titik {point.get('index')}: standard "
                    f"{fmt(point.get('std_mean_raw'), raw_std_dec)} {std_unit} "
                    f"+ koreksi {fmt(point.get('std_correction_raw'), raw_std_dec)} "
                    f"= {fmt(point.get('std_corrected_raw'), raw_std_dec)} "
                    f"{std_unit}; x {fnum(factor)} = "
                    f"{fmt(point.get('std_corrected'), ctx['raw_std_dec'])} {unit}. "
                    f"UUT {fmt(point.get('uut_mean'), uut_dec)} - "
                    f"{fmt(point.get('std_corrected'), ctx['raw_std_dec'])} = "
                    f"{fmt(point.get('deviation'), result_dec)} {unit}."
                )
            else:
                formula = (
                    f"Titik {point.get('index')}: standard "
                    f"{fmt(point.get('std_mean_raw'), raw_std_dec)} {std_unit} "
                    f"+ koreksi {fmt(point.get('std_correction_raw'), raw_std_dec)} "
                    f"= {fmt(point.get('std_corrected'), ctx['raw_std_dec'])} "
                    f"{unit}. UUT {fmt(point.get('uut_mean'), uut_dec)} - "
                    f"{fmt(point.get('std_corrected'), ctx['raw_std_dec'])} = "
                    f"{fmt(point.get('deviation'), result_dec)} {unit}."
                )
            holder.para(formula, size="8pt", spaceAfter="1pt")

        summary_rows = [[
            "No", f"Set Point ({unit})", f"Std mean ({std_unit})",
            f"Koreksi ({std_unit})", f"Std terkoreksi ({std_unit})",
            "Faktor Konversi", f"Std terkoreksi ({unit})", f"UUT mean ({unit})",
            f"Deviasi ({unit})", f"Koreksi ({unit})", f"Result ({unit})",
        ]]
        for point in points:
            summary_rows.append([
                point.get("index", "-"),
                fmt(point.get("setpoint"), result_dec),
                fmt(point.get("std_mean_raw"), raw_std_dec),
                fmt(point.get("std_correction_raw"), raw_std_dec),
                fmt(point.get("std_corrected_raw"), raw_std_dec),
                fnum(factor) if has_conversion else "-",
                fmt(point.get("std_corrected"), ctx["raw_std_dec"]),
                fmt(point.get("uut_mean"), uut_dec),
                fmt(point.get("deviation"), result_dec),
                fmt(point.get("correction"), result_dec),
                fmt(point.get("result_value"), result_dec),
            ])
        holder.table(summary_rows,
                     [500, 1300, 1300, 1300, 1450, 1500, 1450, 1300, 1300,
                      1300, 1300],
                     center_cols=tuple(range(1, 12)))

        holder.para("4. PERHITUNGAN UNCERTAINTY", bold=True, size="10pt",
                    spaceBefore="10pt", spaceAfter="3pt")
        if has_conversion:
            holder.para(
                f"Komponen standard-domain dihitung dalam {std_unit}. "
                f"Koefisien sensitivitas efektif c = c_template x "
                f"{fnum(factor)} ({unit}/{std_unit}); komponen UUT tetap "
                f"memakai c_template. CMC tidak berlaku karena konversi satuan.",
                size="8.5pt", spaceAfter="4pt",
            )
        else:
            holder.para(
                "Satuan standard dan UUT sama; c efektif = c_template.",
                size="8.5pt", spaceAfter="4pt",
            )
        unc_rows = [[
            "No", f"Set Point ({unit})", "u_c", "nu_eff", "k",
            "U computed", "CMC", "U report",
        ]]
        for point in points:
            unc_rows.append([
                point.get("index", "-"),
                fmt(point.get("setpoint"), result_dec),
                fnum(point.get("uc"), 6),
                fnum(point.get("nu_eff"), 4),
                fnum(point.get("k"), 4),
                fmt_u(point.get("U_computed")),
                fnum(point.get("cmc"), 8) if point.get("cmc") is not None else "-",
                fmt_u(point.get("U_report_2sf")),
            ])
        holder.table(unc_rows, [700, 1600, 1700, 1100, 900, 1700, 1400, 1600],
                     center_cols=tuple(range(1, 9)))

        comp_rows = [[
            "Titik", "Komponen", "Tipe", "Distribusi", "ui", "Unit ui",
            "c template", "c efektif", f"c x ui ({unit})", "dof",
        ]]
        for point in points:
            for idx, comp in enumerate(point.get("components", []), start=1):
                comp_unit = std_unit if comp.get("domain") == "std" else unit
                comp_rows.append([
                    point.get("index", "-"),
                    f"{idx}. {comp.get('name', '-')}",
                    comp.get("type", "-"),
                    comp.get("distribution", "-"),
                    fnum(comp.get("ui")),
                    comp_unit,
                    fnum(comp.get("c_template")),
                    fnum(comp.get("c")),
                    fnum((comp.get("c") or 0) * (comp.get("ui") or 0)),
                    fnum(comp.get("dof")),
                ])
        holder.table(comp_rows, [700, 3000, 700, 1400, 1400, 1000, 1100,
                                 1100, 1600, 800],
                     center_cols=(1, 3, 5, 7, 8, 9, 10))
        for point in points:
            holder.para(
                f"Titik {point.get('index')}: u_c = "
                f"{fnum(point.get('uc'), 8)} {unit}; nu_eff = "
                f"{fnum(point.get('nu_eff'), 4)}; k = "
                f"{fnum(point.get('k'), 4)}; U = "
                f"{fnum(point.get('U_computed'), 8)} {unit}; U report = "
                f"{fmt_u(point.get('U_report_2sf'))} {unit}"
                + (" (CMC dipakai)" if point.get("cmc_applied") else ""),
                size="7.5pt", spaceAfter="1pt",
            )


    env = result.get("environment", {}) or {}
    if env:
        holder.para("KETIDAKPASTIAN LINGKUNGAN (TERPISAH)", bold=True,
                    size="10pt", pageBreakBefore="true", spaceBefore="0pt",
                    spaceAfter="2pt")
        holder.para(
            "Budget lingkungan tidak ditambahkan ke u_c kalibrasi.",
            italic=True, size="8pt", spaceAfter="3pt",
        )
        env_rows = [["Quantity", "Mean", "U", "Unit", "Keterangan"]]
        for key in ("temperature", "humidity"):
            block = env.get(key)
            if not block:
                continue
            env_rows.append([
                key,
                fmt(block.get("mean"), block.get("decimals")),
                fmt_u(block.get("U_report")),
                unit_text(block.get("unit")),
                "repeatability + certificate + resolution",
            ])
        holder.table(env_rows, [2000, 2000, 1600, 1600, 5000])

    holder.para(
        "Dokumen ini dihasilkan otomatis oleh skill laporan-kalibrasi. "
        "Gunakan bersama sertifikat dan data asli untuk audit traceability.",
        italic=True, size="7.5pt", spaceBefore="10pt",
    )
    holder.para(
        version_line(result),
        size="7pt", spaceBefore="2pt",
    )
    holder.save(path)


def build_docx_profile(data, result, path, manifest, hooks):
    """Render a profile-specific calculation sheet from hook blocks.

    Hook ``calc(data, result, manifest)`` returns ``{"blocks": [...]}``.
    Supported blocks: heading, para, table.
    """
    content = hooks.calc(data, result, manifest) or {}
    blocks = content.get("blocks") or []

    holder = Builder()
    holder.commands.append({
        "command": "set", "path": "/",
        "props": {
            "docDefaults.font": "Arial",
            "docDefaults.fontSize": "8.5pt",
        },
    })
    holder.commands.append({
        "command": "set", "path": "/section[1]",
        "props": {
            "pageWidth": PAGE_WIDTH,
            "pageHeight": PAGE_HEIGHT,
            "orientation": "landscape",
            "marginTop": "1.5cm",
            "marginBottom": "1.2cm",
            "marginLeft": "1.0cm",
            "marginRight": "1.0cm",
        },
    })
    holder.para(
        "LEMBAR PERHITUNGAN KALIBRASI",
        bold=True, size="16pt", align="center", spaceAfter="2pt",
    )
    holder.para(
        "Dokumen internal untuk review dan traceability. Bukan sertifikat kalibrasi.",
        italic=True, size="8.5pt", align="center", spaceAfter="8pt",
    )
    for block in blocks:
        kind = block.get("type", "para")
        if kind == "table":
            rows = block.get("rows") or []
            if rows:
                holder.table(
                    rows,
                    block.get("widths") or [1500] * len(rows[0]),
                    center_cols=tuple(block.get("center_cols") or ()),
                )
            continue
        text = block.get("text", "")
        if kind == "heading":
            holder.para(
                text, bold=True, size=block.get("size", "11pt"),
                spaceBefore=block.get("spaceBefore", "8pt"),
                spaceAfter=block.get("spaceAfter", "3pt"),
            )
        else:
            holder.para(
                text,
                bold=block.get("bold", False),
                italic=block.get("italic", False),
                size=block.get("size", "8.5pt"),
                spaceBefore=block.get("spaceBefore", "0pt"),
                spaceAfter=block.get("spaceAfter", "2pt"),
            )
    holder.para(
        "Dokumen ini dihasilkan otomatis oleh skill laporan-kalibrasi. "
        "Gunakan bersama sertifikat dan data asli untuk audit traceability.",
        italic=True, size="7.5pt", spaceBefore="10pt",
    )
    holder.para(
        version_line(result),
        size="7pt", spaceBefore="2pt",
    )
    holder.save(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--out", required=True, help="Output PDF path")
    args = parser.parse_args()
    require_release_lock()

    with open(args.input, encoding="utf-8-sig") as handle:
        data = json.load(handle)
    with open(args.result, encoding="utf-8-sig") as handle:
        result = json.load(handle)

    if not result.get("ok"):
        sys.stderr.write("Calculation sheet blocked: result.ok is false.\n")
        for item in result.get("blockers", []):
            sys.stderr.write("  - " + item + "\n")
        raise SystemExit(2)

    out_pdf = os.path.abspath(args.out)
    if not out_pdf.lower().endswith(".pdf"):
        raise SystemExit("--out must be a .pdf path")
    os.makedirs(os.path.dirname(out_pdf), exist_ok=True)
    temp_dir = tempfile.mkdtemp(prefix="kalibrasi-calc-")
    atexit.register(shutil.rmtree, temp_dir, ignore_errors=True)
    out_docx = os.path.join(temp_dir, "perhitungan.docx")

    run(["close", out_docx], check=False)
    profile_hooks = None
    profile_name = data.get("profile") or "general"
    if profile_name != "general":
        manifest, hooks, folder = load_profile(profile_name)
        if hooks is not None and hasattr(hooks, "calc"):
            profile_hooks = (manifest, hooks)
    run(["create", out_docx])
    common, sections = normalize_sections(data)
    if profile_hooks is not None:
        build_docx_profile(
            data, result, out_docx, profile_hooks[0], profile_hooks[1]
        )
    elif len(sections) > 1:
        build_docx_multi(data, result, out_docx)
    else:
        build_docx(data, result, out_docx)
    run(["close", out_docx])
    finish_pdf(out_docx, out_pdf, temp_dir)

    print(json.dumps({
        "pdf": out_pdf,
        "sections": len(sections),
        "points": (
            sum(len(item.get("points", [])) for item in result.get("sections", []))
            if len(sections) > 1 else len(result.get("points", []))
        ),
    }, indent=2))


if __name__ == "__main__":
    main()
