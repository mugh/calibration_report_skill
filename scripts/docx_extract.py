#!/usr/bin/env python3
"""Extract layout structure from a DOCX file using only the standard library.

DOCX is a ZIP of XML parts. This helper reads page size/margins, styles,
paragraph runs, tables (including merge and borders), images metadata, and
headers/footers so an AI can write a LaTeX .tex template from it. It never
renders DOCX and never replaces the runtime LaTeX engine.

Usage:
    python scripts/docx_extract.py sample.docx --out extract.json
"""

import argparse
import json
import os
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _text_of(element):
    return "".join(node.text or "" for node in element.iter(W + "t"))


def _attr(element, name, default=None):
    if element is None:
        return default
    return element.get(W + name, default)


def parse_styles(xml_bytes):
    styles = {}
    if not xml_bytes:
        return styles
    root = ET.fromstring(xml_bytes)
    for style in root.findall(W + "style"):
        style_id = _attr(style, "styleId")
        name_el = style.find(W + "name")
        rpr = style.find(W + "rPr")
        ppr = style.find(W + "pPr")
        info = {"name": _attr(name_el, "val") if name_el is not None else None}
        if rpr is not None:
            fonts = rpr.find(W + "rFonts")
            if fonts is not None:
                info["font_ascii"] = _attr(fonts, "ascii")
                info["font_east_asia"] = _attr(fonts, "eastAsia")
            sz = rpr.find(W + "sz")
            if sz is not None:
                info["size_pt"] = float(_attr(sz, "val", "0")) / 2.0
            if rpr.find(W + "b") is not None:
                info["bold"] = True
            if rpr.find(W + "i") is not None:
                info["italic"] = True
        if ppr is not None:
            jc = ppr.find(W + "jc")
            if jc is not None:
                info["align"] = _attr(jc, "val")
        if style_id:
            styles[style_id] = info
    return styles


def parse_run(run, styles):
    rpr = run.find(W + "rPr")
    info = {"text": _text_of(run)}
    if rpr is not None:
        if rpr.find(W + "b") is not None:
            info["bold"] = True
        if rpr.find(W + "i") is not None:
            info["italic"] = True
        if rpr.find(W + "u") is not None:
            info["underline"] = True
        sz = rpr.find(W + "sz")
        if sz is not None:
            info["size_pt"] = float(_attr(sz, "val", "0")) / 2.0
        fonts = rpr.find(W + "rFonts")
        if fonts is not None:
            info["font"] = _attr(fonts, "ascii") or _attr(fonts, "eastAsia")
        color = rpr.find(W + "color")
        if color is not None:
            info["color"] = _attr(color, "val")
        style = rpr.find(W + "rStyle")
        if style is not None:
            info["style"] = _attr(style, "val")
    return info


def parse_paragraph(para, styles):
    ppr = para.find(W + "pPr")
    info = {"type": "paragraph", "runs": [], "text": _text_of(para)}
    if ppr is not None:
        style = ppr.find(W + "pStyle")
        if style is not None:
            info["style"] = _attr(style, "val")
            style_info = styles.get(info["style"])
            if style_info:
                info["style_name"] = style_info.get("name")
        jc = ppr.find(W + "jc")
        if jc is not None:
            info["align"] = _attr(jc, "val")
        spacing = ppr.find(W + "spacing")
        if spacing is not None:
            for key in ("before", "after", "line"):
                value = _attr(spacing, key)
                if value is not None:
                    info[f"spacing_{key}"] = int(value)
        ind = ppr.find(W + "ind")
        if ind is not None:
            for key in ("left", "right", "firstLine", "hanging"):
                value = _attr(ind, key)
                if value is not None:
                    info[f"indent_{key}"] = int(value)
        if ppr.find(W + "pageBreakBefore") is not None:
            info["page_break_before"] = True
        numpr = ppr.find(W + "numPr")
        if numpr is not None:
            info["numbered"] = True
    for child in para:
        if child.tag == W + "r":
            run_info = parse_run(child, styles)
            if run_info.get("text"):
                info["runs"].append(run_info)
        elif child.tag == W + "hyperlink":
            for run in child.findall(W + "r"):
                run_info = parse_run(run, styles)
                if run_info.get("text"):
                    info["runs"].append(run_info)
        elif child.tag == W + "drawing":
            info.setdefault("drawings", []).append(extract_drawing(child))
    return info


def extract_drawing(drawing):
    info = {}
    for prop in drawing.iter():
        if prop.tag == W + "extent":
            info["width_emu"] = prop.get("cx")
            info["height_emu"] = prop.get("cy")
        if prop.tag == A + "blip":
            info["embed_rel_id"] = prop.get(R + "embed")
        if prop.tag == "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr":
            info["name"] = prop.get("name")
            info["description"] = prop.get("descr")
    return info


def parse_borders(parent):
    if parent is None:
        return {}
    result = {}
    for child in parent:
        tag = child.tag.replace(W, "")
        result[tag] = {
            key: _attr(child, key)
            for key in ("val", "sz", "color", "space")
            if _attr(child, key) is not None
        }
    return result


def parse_table(tbl, styles):
    rows = []
    tbl_pr = tbl.find(W + "tblPr")
    info = {
        "type": "table",
        "borders": parse_borders(tbl_pr.find(W + "tblBorders") if tbl_pr is not None else None),
        "width": _attr(tbl_pr.find(W + "tblW"), "w") if tbl_pr is not None and tbl_pr.find(W + "tblW") is not None else None,
        "layout": _attr(tbl_pr.find(W + "tblLayout"), "type") if tbl_pr is not None and tbl_pr.find(W + "tblLayout") is not None else None,
        "rows": rows,
    }
    grid = tbl.find(W + "tblGrid")
    if grid is not None:
        info["grid_columns"] = [
            _attr(col, "w") for col in grid.findall(W + "gridCol")
        ]
    for tr in tbl.findall(W + "tr"):
        cells = []
        tr_pr = tr.find(W + "trPr")
        row_info = {"cells": cells}
        if tr_pr is not None:
            height = tr_pr.find(W + "trHeight")
            if height is not None:
                row_info["height"] = _attr(height, "val")
            if tr_pr.find(W + "tblHeader") is not None:
                row_info["header"] = True
        for tc in tr.findall(W + "tc"):
            tc_pr = tc.find(W + "tcPr")
            cell = {
                "paragraphs": [
                    parse_paragraph(p, styles) for p in tc.findall(W + "p")
                ],
                "tables": [parse_table(t, styles) for t in tc.findall(W + "tbl")],
            }
            if tc_pr is not None:
                span = tc_pr.find(W + "gridSpan")
                if span is not None:
                    cell["grid_span"] = int(_attr(span, "val", "1"))
                vmerge = tc_pr.find(W + "vMerge")
                if vmerge is not None:
                    cell["v_merge"] = _attr(vmerge, "val") or "continue"
                width = tc_pr.find(W + "tcW")
                if width is not None:
                    cell["width"] = _attr(width, "w")
                    cell["width_type"] = _attr(width, "type")
                shading = tc_pr.find(W + "shd")
                if shading is not None:
                    cell["shading"] = _attr(shading, "fill")
                cell["borders"] = parse_borders(tc_pr.find(W + "tcBorders"))
                valign = tc_pr.find(W + "vAlign")
                if valign is not None:
                    cell["v_align"] = _attr(valign, "val")
            cell["text"] = "\n".join(
                p.get("text", "") for p in cell["paragraphs"]
            )
            cells.append(cell)
        rows.append(row_info)
    return info


def parse_body(root, styles):
    body = root.find(W + "body")
    blocks = []
    if body is None:
        return blocks
    for child in body:
        if child.tag == W + "p":
            blocks.append(parse_paragraph(child, styles))
        elif child.tag == W + "tbl":
            blocks.append(parse_table(child, styles))
    return blocks


def parse_section(root):
    body = root.find(W + "body")
    sect = body.find(W + "sectPr") if body is not None else None
    if sect is None:
        return {}
    info = {}
    pg_sz = sect.find(W + "pgSz")
    if pg_sz is not None:
        info["page_width_twips"] = _attr(pg_sz, "w")
        info["page_height_twips"] = _attr(pg_sz, "h")
        info["orientation"] = _attr(pg_sz, "orient") or "portrait"
    pg_mar = sect.find(W + "pgMar")
    if pg_mar is not None:
        for key in ("top", "right", "bottom", "left", "header", "footer", "gutter"):
            value = _attr(pg_mar, key)
            if value is not None:
                info[f"margin_{key}_twips"] = value
    for ref in sect.findall(W + "headerReference"):
        info.setdefault("header_refs", []).append({
            "type": _attr(ref, "type"),
            "rel_id": ref.get(R + "id"),
        })
    for ref in sect.findall(W + "footerReference"):
        info.setdefault("footer_refs", []).append({
            "type": _attr(ref, "type"),
            "rel_id": ref.get(R + "id"),
        })
    cols = sect.find(W + "cols")
    if cols is not None:
        info["columns"] = _attr(cols, "num")
    return info


def parse_part(zf, name, styles):
    if name not in zf.namelist():
        return []
    root = ET.fromstring(zf.read(name))
    return parse_body(root, styles)


def extract(path):
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        document_xml = zf.read("word/document.xml")
        root = ET.fromstring(document_xml)
        styles_xml = zf.read("word/styles.xml") if "word/styles.xml" in names else None
        styles = parse_styles(styles_xml)
        media = []
        for name in sorted(names):
            if name.startswith("word/media/"):
                info = zf.getinfo(name)
                media.append({"path": name, "bytes": info.file_size})
        rels = {}
        if "word/_rels/document.xml.rels" in names:
            rel_root = ET.fromstring(zf.read("word/_rels/document.xml.rels"))
            for rel in rel_root:
                rels[rel.get("Id")] = {
                    "target": rel.get("Target"),
                    "type": rel.get("Type"),
                }
        for item in media:
            target = os.path.basename(item["path"])
            item["referenced_by"] = [
                rel_id for rel_id, rel in rels.items()
                if rel.get("target", "").endswith(target)
            ]
        headers = {}
        footers = {}
        for name in names:
            if re.fullmatch(r"word/header\d+\.xml", name):
                headers[name] = parse_part(zf, name, styles)
            elif re.fullmatch(r"word/footer\d+\.xml", name):
                footers[name] = parse_part(zf, name, styles)
        return {
            "source": os.path.abspath(path),
            "page": parse_section(root),
            "styles": styles,
            "media": media,
            "relationships": rels,
            "headers": headers,
            "footers": footers,
            "body": parse_body(root, styles),
        }


def main():
    parser = argparse.ArgumentParser(
        description="Extract layout structure from a DOCX file (standard library only)."
    )
    parser.add_argument("docx", help="Input .docx file")
    parser.add_argument("--out", default=None, help="Output JSON path (default stdout)")
    args = parser.parse_args()
    try:
        data = extract(args.docx)
    except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError) as exc:
        print(f"ERROR: cannot read DOCX {args.docx}: {exc}", file=sys.stderr)
        raise SystemExit(2)
    text = json.dumps(data, indent=2, ensure_ascii=False)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
