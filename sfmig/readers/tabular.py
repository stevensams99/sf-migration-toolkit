"""Readers for spreadsheet-like and structured data: xlsx/xlsm, xls, ods, csv/tsv/txt, json, xml, parquet."""
from __future__ import annotations

import csv
import io
import json
import os
from typing import List

import pandas as pd

from ..models import SourceTable
from .common import cell_to_text, looks_precision_lost, looks_sf_template, rows_to_frame, sf_template_rows


def _opt(options: dict, path: str, key: str, default=None):
    """Per-file override (options['overrides'][filename][key]) falling back to global option."""
    ov = options.get("overrides", {}).get(os.path.basename(path), {})
    return ov.get(key, options.get(key, default))


# ----------------------------------------------------------------------------- Excel (openpyxl)
def read_xlsx(path: str, options: dict) -> List[SourceTable]:
    import openpyxl

    big = os.path.getsize(path) > 30 * 1024 * 1024
    wb = openpyxl.load_workbook(path, data_only=True, read_only=big)
    wanted = _opt(options, path, "sheets")  # optional list of sheet names
    header_row = _opt(options, path, "header_row")  # 1-based override
    fill_merged = _opt(options, path, "fill_merged", True)
    tables: List[SourceTable] = []
    for ws in wb.worksheets:
        if wanted and ws.title not in wanted:
            continue
        if getattr(ws, "sheet_state", "visible") != "visible" and not _opt(options, path, "include_hidden", False):
            continue
        merged_values = {}
        if fill_merged and not big:
            for rng in ws.merged_cells.ranges:
                tl = ws.cell(rng.min_row, rng.min_col).value
                for r in range(rng.min_row, rng.max_row + 1):
                    for c in range(rng.min_col, rng.max_col + 1):
                        merged_values[(r, c)] = tl
        rows, precision_cells = [], []
        for r_idx, row in enumerate(ws.iter_rows(), start=1):
            out = []
            for c_idx, cell in enumerate(row, start=1):
                v = cell.value
                if v is None and (r_idx, c_idx) in merged_values:
                    v = merged_values[(r_idx, c_idx)]
                if looks_precision_lost(v):
                    precision_cells.append(f"{getattr(cell, 'coordinate', f'R{r_idx}C{c_idx}')}")
                out.append(cell_to_text(v, getattr(cell, "number_format", None)))
            rows.append(out)
        # trim trailing empty rows
        while rows and not any(x.strip() for x in rows[-1]):
            rows.pop()
        if not rows:
            continue
        sf_layout = header_row is None and looks_sf_template(rows)
        if sf_layout:
            rows = sf_template_rows(rows)
        df, meta = rows_to_frame(rows, path, ws.title,
                                 header_row=0 if sf_layout else ((header_row - 1) if header_row else None))
        if sf_layout:
            meta["sf_template"] = True
            meta["warnings"].append("SF template layout: row 1 = field IDs used as column names, row 2 (labels) skipped")
            # rows_to_frame numbers rows from the merged header; real data starts on sheet row 3
            df["_source_row"] = [r + 1 for r in df["_source_row"]]
        if precision_cells:
            meta["warnings"].append(
                f"{len(precision_cells)} numeric cells have >15 digits and were likely truncated by Excel "
                f"(e.g. {', '.join(precision_cells[:5])}). Ask the client for a text-formatted export.")
        tables.append(SourceTable(f"{os.path.basename(path)}::{ws.title}", path, ws.title, "tabular", df, meta))
    wb.close()
    return tables


# ----------------------------------------------------------------------------- Legacy xls / ods / xlsb via pandas
def read_pandas_excel(path: str, options: dict) -> List[SourceTable]:
    engine = {".xls": "xlrd", ".ods": "odf", ".xlsb": "pyxlsb"}.get(os.path.splitext(path)[1].lower())
    sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=object, engine=engine)
    header_row = _opt(options, path, "header_row")
    tables = []
    for name, raw in sheets.items():
        rows = [[cell_to_text(v) for v in r] for r in raw.itertuples(index=False)]
        prec = sum(looks_precision_lost(v) for r in raw.itertuples(index=False) for v in r)
        df, meta = rows_to_frame(rows, path, str(name), header_row=(header_row - 1) if header_row else None)
        if prec:
            meta["warnings"].append(f"{prec} numeric cells have >15 digits and were likely truncated by Excel")
        tables.append(SourceTable(f"{os.path.basename(path)}::{name}", path, str(name), "tabular", df, meta))
    return tables


# ----------------------------------------------------------------------------- Delimited text
def detect_encoding(raw: bytes) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    try:
        raw.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        from charset_normalizer import from_bytes
        best = from_bytes(raw[:500_000]).best()
        if best and best.encoding:
            return best.encoding
    except Exception:
        pass
    return "cp1252"


def detect_delimiter(text: str) -> str:
    sample = "\n".join(text.splitlines()[:50])
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        counts = {d: sample.count(d) for d in [",", ";", "\t", "|"]}
        return max(counts, key=counts.get) if max(counts.values()) else ","


def read_delimited(path: str, options: dict) -> List[SourceTable]:
    with open(path, "rb") as f:
        raw = f.read()
    enc = _opt(options, path, "encoding") or detect_encoding(raw)
    text = raw.decode(enc, errors="replace")
    delim = _opt(options, path, "delimiter") or detect_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows = [list(r) for r in reader]
    if rows and max(len(r) for r in rows) <= 1 and os.path.splitext(path)[1].lower() == ".txt":
        # Not a table -> keep it as text
        return [_text_table(path, text, {"encoding": enc})]
    header_row = _opt(options, path, "header_row")
    df, meta = rows_to_frame(rows, path, "", header_row=(header_row - 1) if header_row else None)
    meta.update(encoding=enc, delimiter=delim)
    widths = {len(r) for r in rows if any(x.strip() for x in r)}
    if len(widths) > 1:
        meta["warnings"].append(f"Ragged rows (column counts {sorted(widths)}) - check for unquoted delimiters")
    if "�" in text:
        meta["warnings"].append("Some characters could not be decoded (replaced with �)")
    return [SourceTable(os.path.basename(path), path, "", "tabular", df, meta)]


def _text_table(path: str, text: str, meta: dict) -> SourceTable:
    lines = text.splitlines()
    df = pd.DataFrame({"line_no": [str(i + 1) for i in range(len(lines))], "text": lines})
    df["_source_file"], df["_source_sheet"], df["_source_row"] = path, "", range(1, len(lines) + 1)
    meta = {**meta, "warnings": [], "rows": len(df)}
    return SourceTable(os.path.basename(path), path, "", "text", df, meta)


# ----------------------------------------------------------------------------- JSON / XML / Parquet
def _frame_from_records(path: str, sheet: str, df: pd.DataFrame, kind: str = "tabular") -> SourceTable:
    rows = [[cell_to_text(v) if not isinstance(v, (list, dict)) else json.dumps(v, ensure_ascii=False)
             for v in r] for r in df.itertuples(index=False)]
    out, meta = rows_to_frame([list(df.columns)] + rows, path, sheet, header_row=0)
    return SourceTable(f"{os.path.basename(path)}{'::' + sheet if sheet else ''}", path, sheet, kind, out, meta)


def read_json(path: str, options: dict) -> List[SourceTable]:
    with open(path, "rb") as f:
        raw = f.read()
    text = raw.decode(detect_encoding(raw))
    try:
        data = json.loads(text)
    except json.JSONDecodeError:  # JSON lines
        data = [json.loads(l) for l in text.splitlines() if l.strip()]
    tables = []
    if isinstance(data, dict):
        lists = {k: v for k, v in data.items() if isinstance(v, list)}
        if lists:
            for k, v in lists.items():
                tables.append(_frame_from_records(path, k, pd.json_normalize(v)))
        else:
            tables.append(_frame_from_records(path, "", pd.json_normalize(data)))
    else:
        tables.append(_frame_from_records(path, "", pd.json_normalize(data)))
    return tables


def read_xml(path: str, options: dict) -> List[SourceTable]:
    xpath = _opt(options, path, "xpath")
    df = pd.read_xml(path, xpath=xpath, dtype=str) if xpath else pd.read_xml(path, dtype=str)
    return [_frame_from_records(path, "", df)]


def read_parquet(path: str, options: dict) -> List[SourceTable]:
    return [_frame_from_records(path, "", pd.read_parquet(path))]
