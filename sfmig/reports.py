"""Excel reports: profile report and run report (summary, client issue log, change log, manifest)."""
from __future__ import annotations

import datetime as dt
import hashlib
import os
from typing import Dict, List

import pandas as pd

EXCEL_MAX_ROWS = 1_048_575


def file_manifest(paths: List[str]) -> pd.DataFrame:
    rows = []
    for p in paths:
        try:
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            st = os.stat(p)
            rows.append({"file": p, "size_bytes": st.st_size,
                         "modified": dt.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                         "sha256": h.hexdigest()})
        except OSError as e:
            rows.append({"file": p, "error": str(e)})
    return pd.DataFrame(rows)


def style_sheet(ws) -> None:
    """Header colour, freeze panes, filter, widths, severity colours - applied while writing (no reload)."""
    from openpyxl.styles import Alignment, Font, PatternFill

    if ws.max_row == 0:
        return
    head = PatternFill("solid", fgColor="1F4E78")
    sev_fill = {"ERROR": PatternFill("solid", fgColor="F8CBAD"), "WARNING": PatternFill("solid", fgColor="FFE699"),
                "INFO": PatternFill("solid", fgColor="DDEBF7")}
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head
        c.alignment = Alignment(wrap_text=True, vertical="center")
    ws.freeze_panes = "A2"
    for col in ws.iter_cols(min_row=1, max_row=min(ws.max_row, 300)):
        w = max((len(str(c.value)) for c in col if c.value is not None), default=8)
        ws.column_dimensions[col[0].column_letter].width = min(max(10, w + 2), 60)
    if ws.max_row > 1:
        ws.auto_filter.ref = ws.dimensions
    hdr = [c.value for c in ws[1]]
    if "severity" in hdr and ws.max_row < 50_000:
        si = hdr.index("severity") + 1
        for row in ws.iter_rows(min_row=2, min_col=si, max_col=si):
            f = sev_fill.get(str(row[0].value))
            if f:
                row[0].fill = f


def style_workbook(path: str) -> None:
    """Style an already-saved workbook (small files only)."""
    from openpyxl import load_workbook
    wb = load_workbook(path)
    for ws in wb.worksheets:
        style_sheet(ws)
    wb.save(path)


def _style_all(xw) -> None:
    for ws in xw.sheets.values():
        style_sheet(ws)


def _safe_to_excel(xw, df: pd.DataFrame, sheet: str, out_dir: str, limit: int = EXCEL_MAX_ROWS) -> None:
    if len(df) > limit:
        csv_path = os.path.join(out_dir, f"{sheet}.csv")
        df.to_csv(csv_path, index=False, encoding="utf-8-sig")
        pd.DataFrame({"info": [f"{len(df):,} rows - too many for this sheet, written to {csv_path}"]}).to_excel(
            xw, sheet_name=sheet, index=False)
    else:
        df.to_excel(xw, sheet_name=sheet, index=False)


def write_profile_report(path: str, overview: pd.DataFrame, columns: pd.DataFrame,
                         read_errors: List[dict], manifest: pd.DataFrame) -> str:
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        overview.to_excel(xw, sheet_name="Tables", index=False)
        columns.to_excel(xw, sheet_name="Columns", index=False)
        flagged = columns[columns["flags"].astype(str) != ""] if not columns.empty else columns
        flagged.to_excel(xw, sheet_name="Flags", index=False)
        pd.DataFrame(read_errors, columns=["file", "error"]).to_excel(xw, sheet_name="ReadErrors", index=False)
        manifest.to_excel(xw, sheet_name="Manifest", index=False)
        _style_all(xw)
    return path


def write_run_report(path: str, summary: pd.DataFrame, issues: pd.DataFrame, changes: pd.DataFrame,
                     read_errors: List[dict], manifest: pd.DataFrame, overview: pd.DataFrame,
                     max_change_rows: int = 200_000, coverage: pd.DataFrame = None,
                     coverage_missing: pd.DataFrame = None, decisions: pd.DataFrame = None) -> str:
    out_dir = os.path.dirname(path)
    issue_cols = ["severity", "entity", "field", "key", "message", "value", "rule",
                  "source_file", "source_sheet", "source_row"]
    issues = issues.reindex(columns=issue_cols) if not issues.empty else pd.DataFrame(columns=issue_cols)
    # Client-facing log: things someone must decide/fix
    client = issues[issues["severity"].isin(["ERROR", "WARNING"])].copy()
    client["client_decision"] = ""
    client["corrected_value"] = ""
    client["status"] = "OPEN"
    by_type = (issues.assign(n=1).groupby(["entity", "field", "severity", "rule"], dropna=False)["n"].sum()
               .reset_index().sort_values("n", ascending=False)) if not issues.empty else pd.DataFrame()
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        summary.to_excel(xw, sheet_name="Summary", index=False)
        if coverage is not None and not coverage.empty:
            coverage.to_excel(xw, sheet_name="Coverage", index=False)
            if coverage_missing is not None and not coverage_missing.empty:
                _safe_to_excel(xw, coverage_missing, "CoverageDetail", out_dir)
        by_type.to_excel(xw, sheet_name="IssueCounts", index=False)
        if decisions is not None and not decisions.empty:
            decisions.to_excel(xw, sheet_name="Decisions", index=False)
        _safe_to_excel(xw, client, "DataIssueLog", out_dir)
        _safe_to_excel(xw, issues, "AllIssues", out_dir)
        _safe_to_excel(xw, changes, "ChangeLog", out_dir, limit=max_change_rows)
        overview.to_excel(xw, sheet_name="SourceTables", index=False)
        pd.DataFrame(read_errors, columns=["file", "error"]).to_excel(xw, sheet_name="ReadErrors", index=False)
        manifest.to_excel(xw, sheet_name="Manifest", index=False)
        _style_all(xw)
    return path
