"""Readers for documents: PDF and DOCX.

Each table found becomes its own SourceTable; the running text becomes a 'text' table
(one row per page / paragraph) so it can be searched, mapped or exported like any data.
"""
from __future__ import annotations

import os
from typing import List

import pandas as pd

from ..models import SourceTable
from .common import rows_to_frame


def _text_rows(path: str, sheet: str, items: List[tuple]) -> SourceTable:
    """items = [(location, text)]"""
    df = pd.DataFrame(items, columns=["location", "text"], dtype=str)
    df["_source_file"], df["_source_sheet"] = path, sheet
    df["_source_row"] = range(1, len(df) + 1)
    return SourceTable(f"{os.path.basename(path)}::{sheet}", path, sheet, "text", df,
                       {"warnings": [], "rows": len(df)})


def read_pdf(path: str, options: dict) -> List[SourceTable]:
    import pdfplumber

    tables: List[SourceTable] = []
    texts = []
    ocr = options.get("ocr", True)
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, start=1):
            for tno, tbl in enumerate(page.extract_tables() or [], start=1):
                rows = [[(c or "").strip() for c in r] for r in tbl]
                df, meta = rows_to_frame(rows, path, f"page{pno}_table{tno}")
                tables.append(SourceTable(f"{os.path.basename(path)}::page{pno}_table{tno}", path,
                                          f"page{pno}_table{tno}", "tabular", df, meta))
            txt = page.extract_text() or ""
            if not txt.strip() and ocr:
                txt = _ocr_pdf_page(page)
            texts.append((f"page {pno}", txt))
    tables.append(_text_rows(path, "text", texts))
    return tables


def _ocr_pdf_page(page) -> str:
    try:
        import pytesseract
        img = page.to_image(resolution=200).original
        return pytesseract.image_to_string(img, lang="eng+ind" if _has_ind() else "eng")
    except Exception:
        return ""


def _has_ind() -> bool:
    try:
        import pytesseract
        return "ind" in pytesseract.get_languages(config="")
    except Exception:
        return False


def read_docx(path: str, options: dict) -> List[SourceTable]:
    import docx

    d = docx.Document(path)
    tables: List[SourceTable] = []
    for tno, t in enumerate(d.tables, start=1):
        rows = [[c.text.strip() for c in r.cells] for r in t.rows]
        df, meta = rows_to_frame(rows, path, f"table{tno}")
        tables.append(SourceTable(f"{os.path.basename(path)}::table{tno}", path, f"table{tno}", "tabular", df, meta))
    paras = [(f"paragraph {i}", p.text) for i, p in enumerate(d.paragraphs, start=1) if p.text.strip()]
    if paras:
        tables.append(_text_rows(path, "text", paras))
    return tables
