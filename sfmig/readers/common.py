"""Helpers shared by all readers: safe cell->text conversion, header detection, column naming."""
from __future__ import annotations

import datetime as dt
import math
import re
from decimal import Decimal
from typing import Any, Iterable, List, Optional

import pandas as pd

from ..models import LINEAGE_COLS, SRC_FILE, SRC_ROW, SRC_SHEET

# Excel stores numbers as IEEE doubles -> only 15 significant digits are safe.
EXCEL_SAFE_DIGITS = 15
_ZERO_FMT = re.compile(r"^0+$")


def cell_to_text(v: Any, number_format: Optional[str] = None) -> str:
    """Convert any cell value to text WITHOUT losing information where possible.

    - dates -> ISO (YYYY-MM-DD or YYYY-MM-DD HH:MM:SS)
    - whole floats -> integer text (123.0 -> "123")
    - number formats like "00000" restore leading zeros (123 -> "00123")
    """
    if v is None:
        return ""
    if isinstance(v, float) and math.isnan(v):
        return ""
    if v is pd.NaT:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (pd.Timestamp, dt.datetime)):
        if v.hour == 0 and v.minute == 0 and v.second == 0 and getattr(v, "microsecond", 0) == 0:
            return v.strftime("%Y-%m-%d")
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, dt.date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, dt.time):
        return v.strftime("%H:%M:%S")
    if isinstance(v, (int,)) or (isinstance(v, float) and v.is_integer()):
        iv = int(v)
        s = str(iv)
        if number_format and _ZERO_FMT.match(number_format) and len(s) < len(number_format):
            s = s.zfill(len(number_format))
        return s
    if isinstance(v, float):
        # avoid 0.1+0.2 noise and scientific notation
        s = format(Decimal(repr(v)).normalize(), "f")
        return s
    if isinstance(v, bytes):
        try:
            return v.decode("utf-8")
        except UnicodeDecodeError:
            return v.decode("latin-1")
    return str(v)


def looks_precision_lost(v: Any) -> bool:
    """True when a numeric cell is too long for Excel to have stored it exactly (e.g. 16-digit NIK)."""
    if isinstance(v, bool):
        return False
    if isinstance(v, float) and not math.isnan(v) and v.is_integer():
        return len(str(int(abs(v)))) > EXCEL_SAFE_DIGITS
    if isinstance(v, int):  # openpyxl returns int for whole numbers stored as numbers
        return len(str(abs(v))) > EXCEL_SAFE_DIGITS
    return False


def _is_texty(s: str) -> bool:
    s = s.strip()
    if not s:
        return False
    if re.fullmatch(r"[-+]?[\d.,\s]+", s):
        return False
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", s):
        return False
    return True


def detect_header_row(rows: List[List[str]], scan: int = 30) -> int:
    """Return index of the most likely header row.

    Heuristic: within the first `scan` rows, pick the first row that is
    (a) at least 50% as wide as the widest row, (b) mostly text (not numbers/dates),
    (c) has mostly unique values.
    """
    sample = rows[:scan]
    if not sample:
        return 0
    widths = [sum(1 for c in r if str(c).strip()) for r in sample]
    max_w = max(widths) or 1
    best, best_score = 0, -1.0
    for i, r in enumerate(sample):
        vals = [str(c).strip() for c in r if str(c).strip()]
        if len(vals) < max(1, 0.5 * max_w):
            continue
        text_ratio = sum(_is_texty(v) for v in vals) / len(vals)
        uniq_ratio = len(set(vals)) / len(vals)
        score = text_ratio * 0.7 + uniq_ratio * 0.3
        if score >= 0.85:
            return i
        if score > best_score:
            best, best_score = i, score
    return best


def clean_column_names(names: Iterable[Any]) -> List[str]:
    out: List[str] = []
    seen: dict = {}
    for i, n in enumerate(names):
        s = re.sub(r"\s+", " ", str(n if n is not None else "")).strip()
        if not s or s.lower() in ("nan", "none") or s.startswith("Unnamed:"):
            s = f"Column_{i + 1}"
        base = s
        k = seen.get(base.lower(), 0)
        if k:
            s = f"{base}_{k + 1}"
        seen[base.lower()] = k + 1
        out.append(s)
    return out


_SF_ID = re.compile(r"^[\[\]A-Za-z_][\w.\-\[\]#]*$")


def looks_sf_template(rows: List[List[str]]) -> bool:
    """Row 1 = SF technical field IDs (user-id, personInfo.person-id-external, USERID, [OPERATOR]...) and
    row 2 = human labels. Then row 2 is not data."""
    if len(rows) < 2:
        return False
    r1 = [str(c).strip() for c in rows[0] if str(c).strip()]
    r2 = [str(c).strip() for c in rows[1] if str(c).strip()]
    if len(r1) < 3 or not r2:
        return False
    idlike = sum(bool(_SF_ID.match(c)) for c in r1) / len(r1)
    techy = sum(bool(re.search(r"[a-z]-[a-z]|\.|^[A-Z_]{4,}$|^\[|[a-z][A-Z]", c)) for c in r1) / len(r1)
    labelish = sum(bool(re.search(r"\s", c)) for c in r2) / len(r2)
    return idlike >= 0.9 and techy >= 0.5 and labelish >= 0.3


def sf_template_rows(rows: List[List[str]]) -> List[List[str]]:
    """Merge row 1 (IDs) and row 2 (labels) into one header: the field ID, or the label for helper columns.
    Template sample rows (000001, 20250001, '(if any)') are dropped."""
    width = max(len(r) for r in rows)
    r1 = list(rows[0]) + [""] * (width - len(rows[0]))
    r2 = list(rows[1]) + [""] * (width - len(rows[1]))
    header = [a.strip() or b.strip() for a, b in zip(r1, r2)]
    ex = re.compile(r"^(0{4,}1|0*2025000[1-9]|5000x+|\(if any\))$", re.I)
    body = [r for r in rows[2:] if not any(ex.match(str(v).strip()) for v in r[:12] if str(v).strip())]
    return [header] + body


def rows_to_frame(rows: List[List[str]], source_path: str, sheet: str,
                  header_row: Optional[int] = None, row_offset: int = 1,
                  no_header: bool = False) -> tuple[pd.DataFrame, dict]:
    """Turn raw rows (already text) into a DataFrame with lineage columns.

    row_offset = the 1-based row number of rows[0] in the original file.
    """
    meta: dict = {"warnings": []}
    # pad ragged rows
    width = max((len(r) for r in rows), default=0)
    rows = [list(r) + [""] * (width - len(r)) for r in rows]
    if not rows or width == 0:
        return pd.DataFrame(columns=LINEAGE_COLS), meta

    if no_header:
        hdr_idx = -1
        cols = [f"Column_{i + 1}" for i in range(width)]
    else:
        hdr_idx = detect_header_row(rows) if header_row is None else header_row
        cols = clean_column_names(rows[hdr_idx])
        if hdr_idx > 0:
            meta["warnings"].append(f"Header detected on row {hdr_idx + row_offset}; rows above it were skipped")
    meta["header_row"] = hdr_idx + row_offset if hdr_idx >= 0 else None

    data, src_rows = [], []
    for i, r in enumerate(rows[hdr_idx + 1:], start=hdr_idx + 1):
        if not any(str(c).strip() for c in r):
            continue  # skip fully blank rows
        data.append(r)
        src_rows.append(i + row_offset)

    df = pd.DataFrame(data, columns=cols, dtype=object) if data else pd.DataFrame(columns=cols, dtype=object)
    # drop columns that are completely blank AND auto-named
    for c in list(df.columns):
        if c.startswith("Column_") and not df[c].astype(str).str.strip().any():
            df = df.drop(columns=c)
    df = df.fillna("").astype(str)
    df[SRC_FILE] = source_path
    df[SRC_SHEET] = sheet
    df[SRC_ROW] = src_rows
    meta["rows"] = len(df)
    meta["columns"] = len(df.columns) - len(LINEAGE_COLS)
    return df, meta
