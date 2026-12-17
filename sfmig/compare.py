"""Compare a manually filled SF template ('Done' file) with the tool's output, cell by cell."""
from __future__ import annotations

import csv
import os
import re
from typing import Optional, Tuple

import pandas as pd

from .sap import iso
from .templates import TemplateColumn, _keys, read_template_data


def _norm(v, date_format: str = "") -> str:
    s = str(v if v is not None else "").strip()
    if not s:
        return ""
    d = ""
    if date_format and re.match(r"^\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}$", s):
        import datetime as _dt
        try:
            d = _dt.datetime.strptime(s, date_format).strftime("%Y-%m-%d")
        except ValueError:
            d = ""
    d = d or (iso(s) if re.match(r"^\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}", s) else "")
    if d:
        return d
    if re.fullmatch(r"-?\d+\.0+", s):
        s = s.split(".")[0]
    return s.lower()


def read_output_csv(path: str) -> pd.DataFrame:
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    if not rows:
        return pd.DataFrame()
    keys = _keys([c.strip() for c in rows[0]])
    data = rows[2:] if len(rows) > 1 else []
    return pd.DataFrame([r + [""] * (len(keys) - len(r)) for r in data], columns=keys, dtype=object).fillna("")


def compare(done_path: str, output_path: str, key: Optional[str] = None,
            tool_date_format: str = "%m/%d/%Y") -> Tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Returns (per-column summary, differences, totals). Rows are matched on `key` (default: first ID column)."""
    _, done = read_template_data(done_path)
    ours = read_output_csv(output_path) if output_path.lower().endswith(".csv") else read_template_data(output_path)[1]
    key = key or next((k for k in ("user-id", "USERID", "personInfo.person-id-external", "person-id-external",
                                   "worker", "externalCode", "code") if k in done.columns and k in ours.columns), None)
    if key is None:
        raise ValueError("No common key column found; pass key=...")
    done = done[done[key].astype(str).str.strip() != ""].drop_duplicates(subset=[key], keep="last")
    ours = ours[ours[key].astype(str).str.strip() != ""].drop_duplicates(subset=[key], keep="last")
    d = done.set_index(done[key].astype(str).str.strip())
    o = ours.set_index(ours[key].astype(str).str.strip())
    both = sorted(set(d.index) & set(o.index))
    cols = [c for c in d.columns if c in o.columns and c != key]
    diffs, summary = [], []
    for c in cols:
        same = diff = only_done = only_ours = 0
        for k in both:
            a, b = _norm(d.at[k, c]), _norm(o.at[k, c], tool_date_format)
            if a == b:
                same += a != ""
            elif a and not b:
                only_done += 1
                diffs.append({"key": k, "field": c, "done_value": d.at[k, c], "tool_value": "", "type": "missing in tool output"})
            elif b and not a:
                only_ours += 1
            else:
                diff += 1
                diffs.append({"key": k, "field": c, "done_value": d.at[k, c], "tool_value": o.at[k, c], "type": "different"})
        summary.append({"field": c, "same": same, "different": diff, "only_in_done": only_done,
                        "only_in_tool": only_ours,
                        "match_%": round(100 * same / max(1, same + diff + only_done), 1)})
    totals = {"key": key, "done_rows": len(d), "tool_rows": len(o), "matched_rows": len(both),
              "only_in_done": len(set(d.index) - set(o.index)), "only_in_tool": len(set(o.index) - set(d.index)),
              "done_file": os.path.basename(done_path), "tool_file": os.path.basename(output_path)}
    return pd.DataFrame(summary).sort_values(["different", "only_in_done"], ascending=False), pd.DataFrame(
        diffs, columns=["key", "field", "done_value", "tool_value", "type"]), totals


def write_compare_report(done_path: str, output_path: str, out_xlsx: str, key: Optional[str] = None,
                         tool_date_format: str = "%m/%d/%Y") -> dict:
    from .reports import _style_all
    summary, diffs, totals = compare(done_path, output_path, key, tool_date_format)
    diffs = diffs.fillna("")
    _, done = read_template_data(done_path)
    k = totals["key"]
    ours = read_output_csv(output_path) if output_path.lower().endswith(".csv") else read_template_data(output_path)[1]
    only_done = sorted(set(done[k].astype(str).str.strip()) - set(ours[k].astype(str).str.strip()) - {""})
    with pd.ExcelWriter(out_xlsx, engine="openpyxl") as xw:
        pd.DataFrame([totals]).T.reset_index().rename(columns={"index": "item", 0: "value"}).to_excel(
            xw, sheet_name="Summary", index=False)
        summary.to_excel(xw, sheet_name="ByField", index=False)
        diffs.head(200_000).to_excel(xw, sheet_name="Differences", index=False)
        pd.DataFrame({"key_only_in_done_file": only_done}).to_excel(xw, sheet_name="OnlyInDone", index=False)
        _style_all(xw)
    return {**totals, "report": out_xlsx, "fields_with_differences": int((summary["different"] > 0).sum())}
