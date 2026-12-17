"""Client SF import templates (.xlsx or .csv) as the single source of truth for output layout.

A template has:
  row 1  technical field IDs  (may repeat: EMAIL, EMAIL;  event-reason x4)
  row 2  labels
  row 3+ example rows (blank templates) or real data ("Done" files)
  other sheets = picklists (code lists) that values must come from

Every column gets a *key*: the field ID, or "ID#2", "ID#3" for repeats. Columns without a field ID
are helper columns and are never exported.
"""
from __future__ import annotations

import csv
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import pandas as pd

from .readers.common import cell_to_text

EXAMPLE_MARKERS = re.compile(r"^(0{4,}1|0*2025000[1-9]|5000x+|\(if any\)|\(.*example.*\)|example .*)$", re.I)
_HEADER_WORDS = re.compile(r"^(code|external ?code|externalcode|name|label|description|desc\.?|value|type)$", re.I)
_SKIP_SHEETS = re.compile(r"(free text|notes?$|readme|instruction)", re.I)


@dataclass
class TemplateColumn:
    index: int          # 0-based column position in the template
    field_id: str       # as written in row 1 (may repeat)
    key: str            # unique key: field_id or field_id#n
    label: str


@dataclass
class Picklist:
    sheet: str
    column: str                                   # header of the code column ("" when the sheet has no header)
    codes: Dict[str, str] = field(default_factory=dict)   # code -> label

    @property
    def ref(self) -> str:
        return f"{self.sheet}!{self.column}" if self.column else self.sheet


@dataclass
class SFTemplate:
    path: str
    name: str                                     # file stem, e.g. "04a._Job_Information_Template_HIRE_DATA"
    sheet: str
    columns: List[TemplateColumn]
    helper_columns: List[int]
    picklists: Dict[str, Picklist]                # ref -> Picklist
    example_rows: int = 0
    data_rows: int = 0

    @property
    def keys(self) -> List[str]:
        return [c.key for c in self.columns]

    def column(self, key: str) -> Optional[TemplateColumn]:
        return next((c for c in self.columns if c.key == key), None)

    def picklist(self, ref: str) -> Optional[Picklist]:
        if not ref:
            return None
        if ref in self.picklists:
            return self.picklists[ref]
        low = ref.lower()
        return next((p for r, p in self.picklists.items() if r.lower() == low or p.sheet.lower() == low), None)


def _txt(v) -> str:
    return cell_to_text(v).strip() if v is not None else ""


def _keys(ids: List[str]) -> List[str]:
    seen: Dict[str, int] = {}
    out = []
    for i in ids:
        n = seen.get(i, 0) + 1
        seen[i] = n
        out.append(i if n == 1 else f"{i}#{n}")
    return out


def _parse_picklists(ws_list) -> Dict[str, Picklist]:
    """Each non-template sheet -> one or more code lists.

    Handles: 'Code | Name' tables, single-column lists ('Title' / 'Mr' / 'Mrs'), header-less two-column
    lists ('FF | Holder'), and several tables side by side (each column whose header says Code)."""
    out: Dict[str, Picklist] = {}
    for ws in ws_list:
        if _SKIP_SHEETS.search(ws.title):
            continue
        rows = [[_txt(v) for v in r] for r in ws.iter_rows(values_only=True)]
        rows = [r for r in rows if any(r)]
        if not rows:
            continue
        # find a header row within the first 3 rows
        hdr_i = None
        for i, r in enumerate(rows[:3]):
            if any(_HEADER_WORDS.match(c) for c in r if c):
                hdr_i = i
                break
        if hdr_i is None:
            first = rows[0]
            filled = [c for c in first if c]
            if len(filled) == 1 and len(rows) > 1:          # single column list with a title row
                pl = Picklist(ws.title, "", {r[0]: r[0] for r in rows[1:] if r and r[0]})
                if pl.codes:
                    out[pl.ref] = pl
                continue
            # header-less code | label table
            pl = Picklist(ws.title, "", {r[0]: (r[1] if len(r) > 1 else r[0]) for r in rows if r and r[0]})
            if pl.codes:
                out[pl.ref] = pl
            continue
        hdr = rows[hdr_i]
        code_cols = [j for j, c in enumerate(hdr) if re.search(r"code", c or "", re.I)] or \
            [j for j, c in enumerate(hdr) if re.search(r"number$", c or "", re.I)] or [0]
        for j in code_cols:
            label_j = next((k for k in range(j + 1, len(hdr)) if hdr[k] and not re.search(r"code", hdr[k], re.I)), None)
            codes = {}
            for r in rows[hdr_i + 1:]:
                if j < len(r) and r[j]:
                    codes[r[j]] = r[label_j] if label_j is not None and label_j < len(r) and r[label_j] else r[j]
            if codes:
                col = hdr[j] or f"col{j + 1}"
                if len(code_cols) == 1:
                    col = hdr[j]
                pl = Picklist(ws.title, col if len(code_cols) > 1 else "", codes)
                out[pl.ref] = pl
    return out


def _main_sheet(wb):
    """The sheet holding the template: first visible sheet whose row 1 looks like field IDs."""
    for ws in wb.worksheets:
        if getattr(ws, "sheet_state", "visible") != "visible":
            continue
        r1 = [_txt(v) for v in next(ws.iter_rows(max_row=1, values_only=True), ())]
        ids = [c for c in r1 if c]
        if len(ids) >= 2 and sum(bool(re.fullmatch(r"[\[\]\w.\-#]+", c)) for c in ids) >= 0.6 * len(ids):
            return ws
    return wb.worksheets[0]


def load_template(path: str) -> SFTemplate:
    name = os.path.splitext(os.path.basename(path))[0]
    if path.lower().endswith(".csv"):
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        r1, r2 = (rows + [[], []])[:2]
        cols, helpers = _columns(r1, r2)
        return SFTemplate(path, name, "", cols, helpers, {}, data_rows=max(0, len(rows) - 2))
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=False)
    ws = _main_sheet(wb)
    it = ws.iter_rows(values_only=True)
    r1 = [_txt(v) for v in next(it, ())]
    r2 = [_txt(v) for v in next(it, ())]
    cols, helpers = _columns(r1, r2)
    data = [[_txt(v) for v in r] for r in it]
    data = [r for r in data if any(r)]
    examples = sum(1 for r in data if is_example_row(r, cols))
    picks = _parse_picklists([s for s in wb.worksheets if s is not ws])
    wb.close()
    return SFTemplate(path, name, ws.title, cols, helpers, picks, example_rows=examples,
                      data_rows=len(data) - examples)


def _columns(r1: List[str], r2: List[str]) -> Tuple[List[TemplateColumn], List[int]]:
    ids = [c.strip() for c in r1]
    keys = _keys([i for i in ids if i])
    cols, helpers, k = [], [], 0
    for i, fid in enumerate(ids):
        if not fid:
            helpers.append(i)
            continue
        cols.append(TemplateColumn(i, fid, keys[k], r2[i] if i < len(r2) else ""))
        k += 1
    return cols, helpers


def is_example_row(row: List[str], cols: List[TemplateColumn]) -> bool:
    """Template sample rows: IDs like 000001 / 20250001 / 5000XXXX, or '(if any)' placeholders."""
    vals = [row[c.index] for c in cols if c.index < len(row) and row[c.index]]
    return any(EXAMPLE_MARKERS.match(v) for v in vals[:8])


def read_template_data(path: str, drop_examples: bool = True) -> Tuple[SFTemplate, pd.DataFrame]:
    """Data rows of a filled template (e.g. a 'Done' file) with columns = template keys."""
    t = load_template(path)
    if path.lower().endswith(".csv"):
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))[2:]
    else:
        import openpyxl
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
        ws = wb[t.sheet]
        rows = [[_txt(v) for v in r] for r in ws.iter_rows(min_row=3, values_only=True)]
        wb.close()
    rows = [r for r in rows if any(x.strip() for x in r)]
    if drop_examples:
        rows = [r for r in rows if not is_example_row(r, t.columns)]
    df = pd.DataFrame([[r[c.index] if c.index < len(r) else "" for c in t.columns] for r in rows],
                      columns=t.keys, dtype=object).fillna("")
    return t, df


def find_templates(folder: str) -> List[str]:
    if not folder or not os.path.isdir(folder):
        return []
    return sorted(os.path.join(folder, f) for f in os.listdir(folder)
                  if f.lower().endswith((".xlsx", ".xlsm", ".csv")) and not f.startswith(("~$", ".")))


def suggest_picklist(col: TemplateColumn, picks: Dict[str, Picklist]) -> str:
    """Best picklist for a column, by matching its label / field ID against sheet titles and column headers.

    Strict on purpose: a wrong link would reject good values. Dates never get a picklist, and a label only
    matches a longer sheet name when all of the label's words are in it ("Rank" -> "Personal Grade (same as
    Rank)"), never the other way round ("Employee Sub-Group" must not match "Employee Group")."""
    if not picks or re.search(r"date", col.field_id + " " + col.label, re.I):
        return ""
    from rapidfuzz import fuzz

    def norm(s):
        s = re.sub(r"([a-z])([A-Z])", r"\1 \2", s or "")
        return [w for w in re.sub(r"[^a-z0-9 ]", " ", s.lower()).split()
                if w not in ("same", "as", "of", "the", "code", "external", "idn", "e", "g")]

    lab = norm(col.label)
    fid = norm(col.field_id.split(".")[-2] if col.field_id.endswith(".externalCode") and "." in col.field_id
               else col.field_id.split(".")[-1])

    def score(words, target):
        if not words or not target:
            return 0
        a, b = " ".join(words), " ".join(target)
        if len(words) == 1 and len(target) == 1:
            return 100 if a == b else 0          # county != country
        s = fuzz.ratio(a, b)
        if set(words) <= set(target) and len(words) < len(target):
            s = max(s, 90)
        return s

    best, best_s = "", 0
    for ref, p in picks.items():
        if any("free text" in (v or "").lower() for v in list(p.codes)[:3]):
            continue
        for target in (norm(p.column), norm(p.sheet)):
            s = max(score(lab, target), score(fid, target))
            if s > best_s:
                best, best_s = ref, s
    return best if best_s >= 85 else ""
