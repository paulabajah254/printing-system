"""Build filled register .docx files and convert them to PDF with Word."""
from __future__ import annotations

import copy
import os
import re
from datetime import date
from pathlib import Path

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.shared import Inches, Mm, Twips
from docx.text.paragraph import Paragraph


def ordinal(day: int) -> str:
    if 10 <= day % 100 <= 20:
        suffix = "TH"
    else:
        suffix = {1: "ST", 2: "ND", 3: "RD"}.get(day % 10, "TH")
    return f"{day}{suffix}"


def format_register_date(value: date) -> str:
    return f"{ordinal(value.day)} {value.strftime('%B').upper()} {value.year}."


def slugify(text: str, limit: int = 60) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return (slug[:limit] or "register").upper()


def _set_paragraph_text(paragraph, text: str) -> None:
    """Replace a paragraph's text while keeping the first run's formatting."""
    if paragraph.runs:
        paragraph.runs[0].text = text
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.add_run(text)


def _set_cell_text(cell, text: str) -> None:
    paragraph = cell.paragraphs[0]
    _set_paragraph_text(paragraph, text)
    for extra in cell.paragraphs[1:]:
        for run in extra.runs:
            run.text = ""


def build_title(company: str, suffix: str, upper: bool) -> str:
    base = company.strip()
    if upper:
        base = base.upper()
    tail = suffix.strip()
    if tail and base.upper().endswith(tail.upper()):
        return base
    return f"{base}{suffix}"


def build_register_docx(
    template: str,
    out_path: str,
    title: str,
    date_text: str,
    venue_line: str,
    rows: int,
    orientation: str = "landscape",
) -> None:
    orientation = str(orientation).strip().lower()
    if orientation not in ("landscape", "portrait"):
        raise ValueError("Orientation must be landscape or portrait.")
    if rows < 0:
        raise ValueError("Rows must be non-negative.")
    rows_to_render = 10 + 15 * max(0, (rows - 10 + 14) // 15)
    doc = Document(template)
    if orientation == "landscape":
        page_width, page_height = Mm(297), Mm(210)
    else:
        page_width, page_height = Mm(210), Mm(297)
    for section in doc.sections:
        section.orientation = (
            WD_ORIENT.LANDSCAPE if orientation == "landscape" else WD_ORIENT.PORTRAIT
        )
        section.page_width = page_width
        section.page_height = page_height
        if orientation == "portrait":
            section.left_margin = Inches(0.5)
            section.right_margin = Inches(0.5)

    # Header paragraphs (title / date / venue) are the first three non-empty
    # paragraphs before the table.
    filled = [p for p in doc.paragraphs if p.text.strip()]
    if len(filled) < 3:
        raise RuntimeError("Template does not have the expected 3 header paragraphs.")
    _set_paragraph_text(filled[0], title)
    _set_paragraph_text(filled[1], date_text)
    _set_paragraph_text(filled[2], venue_line)

    if not doc.tables:
        raise RuntimeError("Template has no register table.")
    table = doc.tables[0]

    # Repeat the column header row on every page so continuation pages are
    # still labelled NAME / TELEPHONE / SIGNATURE.
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt

    if orientation == "portrait":
        grid_columns = table._tbl.tblGrid.gridCol_lst
        original_widths = [int(column.get(qn("w:w"))) for column in grid_columns]
        original_total = sum(original_widths)
        section = doc.sections[0]
        target_width = (
            page_width.twips - section.left_margin.twips - section.right_margin.twips
        )
        column_widths = [
            round(width * target_width / original_total) for width in original_widths
        ]
        column_widths[-1] += target_width - sum(column_widths)
        table.autofit = False
        for column, width in zip(table.columns, column_widths):
            column.width = Twips(width)
        for row in table.rows:
            for cell, width in zip(row.cells, column_widths):
                cell.width = Twips(width)
        table_width = table._tbl.tblPr.find(qn("w:tblW"))
        if table_width is None:
            table_width = OxmlElement("w:tblW")
            table._tbl.tblPr.append(table_width)
        table_width.set(qn("w:w"), str(target_width))
        table_width.set(qn("w:type"), "dxa")

    header_tr = table.rows[0]._tr
    header_trPr = header_tr.get_or_add_trPr()
    if header_trPr.find(qn("w:tblHeader")) is None:
        tbl_header = OxmlElement("w:tblHeader")
        tbl_header.set(qn("w:val"), "true")
        header_trPr.append(tbl_header)

    # Keep the table header row out of the row trimming below.
    total_rows = len(table.rows)
    for index in range(total_rows - 1, rows_to_render, -1):
        tr = table.rows[index]._tr
        tr.getparent().remove(tr)

    # Grow the table if the pax count exceeds the template capacity.
    import docx.oxml.ns  # noqa: F401  (ensures namespace helpers are loaded)
    while len(table.rows) - 1 < rows_to_render:
        source_tr = table.rows[-1]._tr
        table._tbl.append(copy.deepcopy(source_tr))

    for number in range(1, rows_to_render + 1):
        cells = table.rows[number].cells
        _set_cell_text(cells[0], str(number))
        for cell in cells[1:4]:
            _set_cell_text(cell, "")
        if number >= 11 and (number - 11) % 15 == 0:
            cells[0].paragraphs[0].paragraph_format.page_break_before = True

    # Slightly tighter data rows (540 twips = 0.375") so a normal meeting fits
    # on fewer sheets while leaving comfortable room to sign.
    for row in table.rows[1:]:
        trPr = row._tr.get_or_add_trPr()
        height = trPr.find(qn("w:trHeight"))
        if height is None:
            height = OxmlElement("w:trHeight")
            trPr.append(height)
        height.set(qn("w:val"), "510")
        height.set(qn("w:hRule"), "atLeast")

    # Collapse empty paragraphs immediately before/after the table so they
    # cannot push rows onto an extra page or spill a blank trailing page.
    children = list(doc.element.body.iterchildren())
    table_index = children.index(table._tbl)
    neighbours = []
    if table_index > 0:
        neighbours.append(children[table_index - 1])
    if table_index + 1 < len(children):
        neighbours.append(children[table_index + 1])

    for child in neighbours:
        if child.tag != qn("w:p"):
            continue
        p = Paragraph(child, doc)
        if p.text.strip():
            continue
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.line_spacing = Pt(1)
        pPr = child.get_or_add_pPr()
        rPr = pPr.find(qn("w:rPr"))
        if rPr is None:
            rPr = OxmlElement("w:rPr")
            pPr.append(rPr)
        sz = OxmlElement("w:sz")
        sz.set(qn("w:val"), "2")
        rPr.append(sz)

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    doc.save(out_path)


def word_to_pdf(in_dir: str, out_dir: str, timeout: int = 240) -> dict:
    """Convert every .docx in in_dir to PDF in out_dir (isolated process)."""
    from . import converter

    return converter.convert(in_dir, out_dir, timeout=timeout)


def pdf_page_count(path: str) -> int:
    try:
        from pypdf import PdfReader

        return len(PdfReader(path).pages)
    except Exception:
        return 0


def open_folder(path: str) -> None:
    os.startfile(path)  # noqa: S606 - intentional Explorer launch
