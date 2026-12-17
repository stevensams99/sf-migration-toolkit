"""Column profiling: what does the client data actually look like?"""
from __future__ import annotations

import re
from collections import Counter
from typing import List

import pandas as pd

from .models import LINEAGE_COLS, SourceTable

_DATE_PATTERNS = [
    (r"^\d{4}-\d{1,2}-\d{1,2}", "YYYY-MM-DD"),
    (r"^\d{1,2}/\d{1,2}/\d{4}$", "DD/MM/YYYY or MM/DD/YYYY"),
    (r"^\d{1,2}-\d{1,2}-\d{4}$", "DD-MM-YYYY"),
    (r"^\d{1,2}\.\d{1,2}\.\d{4}$", "DD.MM.YYYY"),
    (r"^\d{1,2}/\d{1,2}/\d{2}$", "2-digit year"),
    (r"^\d{1,2}[ -][A-Za-z]{3,}[ -]\d{2,4}$", "DD Mon YYYY"),
    (r"^[4-5]\d{4}$", "Excel serial?"),
]


def shape(v: str) -> str:
    """'AB-123 x' -> 'AA-999 A' (collapsed). Good for spotting format variants."""
    s = re.sub(r"[A-Za-z]", "A", v)
    s = re.sub(r"\d", "9", s)
    s = re.sub(r"A{2,}", "A+", s)
    return s[:40]


def guess_type(values: pd.Series) -> str:
    v = values[values != ""]
    if v.empty:
        return "empty"
    n = len(v)
    if (v.str.fullmatch(r"[-+]?\d+")).sum() / n > 0.95:
        return "integer/id"
    if (v.str.fullmatch(r"[-+]?[\d.,]+")).sum() / n > 0.95:
        return "number"
    if v.str.contains(r"@").sum() / n > 0.9:
        return "email"
    hits = sum(v.str.match(p).sum() for p, _ in _DATE_PATTERNS)
    if hits / n > 0.8:
        return "date"
    if v.nunique() <= max(20, n * 0.02):
        return "category"
    return "text"


def profile_column(table: SourceTable, col: str) -> dict:
    s = table.df[col].astype(str)
    stripped = s.str.strip()
    n = len(s)
    blank = int((stripped == "").sum())
    nonblank = stripped[stripped != ""]
    flags: List[str] = []
    if (s != stripped).any():
        flags.append(f"{int((s != stripped).sum())} values with leading/trailing spaces")
    if s.str.contains(" |​|\t|\n|\r", regex=True).any():
        flags.append("hidden characters (NBSP/tab/line break)")
    if nonblank.str.fullmatch(r"\d\.\d+E\+\d+", case=False).any():
        flags.append("scientific notation (Excel damaged long numbers)")
    digit_ids = nonblank[nonblank.str.fullmatch(r"\d+")]
    if not digit_ids.empty:
        # Only a real problem when the SAME number appears with and without its zeros ("0123" and "123"),
        # or when zero-padded IDs have different lengths. SAP codes like "05" next to "10" are fine.
        padded = digit_ids[digit_ids.str.startswith("0")]
        clash = set(padded.str.lstrip("0")) & set(digit_ids[~digit_ids.str.startswith("0")])
        if clash or (not padded.empty and padded.str.len().nunique() > 1 and padded.str.len().max() >= 4):
            flags.append("mixed leading zeros (some may have been lost)")
    if not digit_ids.empty and digit_ids.str.len().nunique() > 1 and digit_ids.str.len().max() >= 8:
        flags.append(f"ID length varies {digit_ids.str.len().min()}-{digit_ids.str.len().max()}")
    date_kinds = {label for p, label in _DATE_PATTERNS if nonblank.str.match(p).any()}
    if len(date_kinds) > 1:
        flags.append("mixed date formats: " + ", ".join(sorted(date_kinds)))
    if s.str.contains("Ã|â€|�", regex=True).any():
        flags.append("garbled encoding (mojibake)")
    lower_dupes = nonblank.str.lower().nunique() < nonblank.nunique()
    if lower_dupes:
        flags.append("same value in different upper/lower case")
    dup = int(nonblank.duplicated().sum())
    top = Counter(nonblank).most_common(10)
    shapes = Counter(nonblank.map(shape)).most_common(5)
    return {
        "table": table.name,
        "file": table.path,
        "sheet": table.sheet,
        "column": col,
        "rows": n,
        "blank": blank,
        "blank_%": round(blank / n * 100, 1) if n else 0,
        "distinct": int(nonblank.nunique()),
        "duplicates": dup,
        "guessed_type": guess_type(stripped),
        "min_len": int(nonblank.str.len().min()) if not nonblank.empty else 0,
        "max_len": int(nonblank.str.len().max()) if not nonblank.empty else 0,
        "top_values": " | ".join(f"{k} ({c})" for k, c in top)[:1000],
        "patterns": " | ".join(f"{k} ({c})" for k, c in shapes)[:500],
        "flags": "; ".join(flags),
        "samples": " | ".join(nonblank.drop_duplicates().head(5))[:500],
    }


def profile_tables(tables: List[SourceTable]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Returns (tables_overview, column_profile)."""
    overview, cols = [], []
    for t in tables:
        data_cols = [c for c in t.df.columns if c not in LINEAGE_COLS]
        overview.append({
            "table": t.name, "file": t.path, "sheet": t.sheet, "kind": t.kind,
            "rows": len(t.df), "columns": len(data_cols),
            "header_row": t.meta.get("header_row", ""),
            "encoding": t.meta.get("encoding", ""), "delimiter": t.meta.get("delimiter", ""),
            "exact_duplicate_rows": int(t.df[data_cols].duplicated().sum()) if data_cols else 0,
            "warnings": " | ".join(t.meta.get("warnings", [])),
            "column_names": ", ".join(data_cols)[:2000],
        })
        if t.kind in ("tabular", "media"):
            for c in data_cols:
                cols.append(profile_column(t, c))
    return pd.DataFrame(overview), pd.DataFrame(cols)
