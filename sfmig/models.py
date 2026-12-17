"""Shared data structures."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Optional

import pandas as pd

# Lineage columns added to every row read from a source.
SRC_FILE = "_source_file"
SRC_SHEET = "_source_sheet"
SRC_ROW = "_source_row"
LINEAGE_COLS = [SRC_FILE, SRC_SHEET, SRC_ROW]

SEVERITY_ERROR = "ERROR"      # blocks the row from being loaded
SEVERITY_WARNING = "WARNING"  # loaded, but someone should look at it
SEVERITY_INFO = "INFO"


@dataclass
class SourceTable:
    """One table read from a source (a sheet, a CSV, a PDF table, a media index...)."""
    name: str                 # unique key, e.g. "employees.xlsx::Sheet1"
    path: str                 # original file path
    sheet: str                # sheet / table name inside the file ("" if none)
    kind: str                 # tabular | document | media | text
    df: pd.DataFrame
    meta: dict = field(default_factory=dict)  # header_row, encoding, delimiter, warnings...


@dataclass
class Issue:
    severity: str
    entity: str
    field: str
    message: str
    value: Any = None
    key: Any = None            # business key of the row (e.g. user id)
    source_file: Any = None
    source_sheet: Any = None
    source_row: Any = None
    rule: str = ""
    row_id: Any = None         # internal row number inside the entity (used to reject rows)

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class Change:
    entity: str
    field: str
    rule: str
    before: Any
    after: Any
    key: Any = None
    source_file: Any = None
    source_sheet: Any = None
    source_row: Any = None

    def as_dict(self) -> dict:
        return asdict(self)


def is_blank(v: Optional[Any]) -> bool:
    if v is None:
        return True
    if isinstance(v, float) and pd.isna(v):
        return True
    if isinstance(v, str) and v.strip() == "":
        return True
    try:
        return bool(pd.isna(v))
    except (TypeError, ValueError):
        return False
