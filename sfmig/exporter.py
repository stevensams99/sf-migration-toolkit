"""Write SF-ready CSV import files (template header layout) + rejected rows."""
from __future__ import annotations

import csv
import os
import re
from typing import Dict, List, Tuple

import pandas as pd

from .cleaner import ROW_ID, EntityResult
from .mapping import MappingConfig
from .models import LINEAGE_COLS, SEVERITY_ERROR, SEVERITY_WARNING, Issue


def read_template_header(path: str) -> Tuple[List[str], List[str]]:
    """First row = technical field IDs, second row = labels (EC import template layout)."""
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        rows = []
        for i, r in enumerate(csv.reader(f)):
            rows.append(r)
            if i >= 1:
                break
    ids = [c.strip() for c in rows[0]] if rows else []
    labels = rows[1] if len(rows) > 1 else ids
    return ids, labels


def _safe(s: str) -> str:
    return re.sub(r"[^\w.-]+", "_", str(s)).strip("_") or "blank"


def _write_csv(path: str, header_rows: List[List[str]], data: pd.DataFrame, cfg: MappingConfig) -> None:
    enc = cfg.settings.get("csv_encoding", "utf-8")
    delim = cfg.settings.get("csv_delimiter", ",") or ","
    with open(path, "w", encoding=enc, newline="") as f:
        w = csv.writer(f, delimiter=delim, quoting=csv.QUOTE_MINIMAL)
        for h in header_rows:
            w.writerow(h)
        for row in data.itertuples(index=False):
            w.writerow(["" if v is None else str(v) for v in row])


def export_entity(res: EntityResult, cfg: MappingConfig, issues: List[Issue], out_dir: str) -> dict:
    spec = res.entity
    fields = cfg.fields.get(spec.name, [])
    df = res.df.copy()
    info = {"entity": spec.name, "template": "", "output_files": [], "rows_written": 0, "rows_rejected": 0}
    if df.empty:
        return info

    # column layout: client template (.xlsx/.csv: row 1 IDs, row 2 labels, repeated IDs kept) or FieldMap order
    ids = [f.sf_field for f in fields]
    labels = [f.label or f.sf_field for f in fields]
    keys = list(ids)
    if spec.template:
        tpath = spec.template if os.path.isabs(spec.template) else os.path.join(
            cfg.resolve(cfg.settings.get("template_dir", "templates")), spec.template)
        if os.path.exists(tpath):
            from .templates import load_template
            t = load_template(tpath)
            mapped = set(ids)
            for m in [i for i in ids if i not in t.keys]:
                issues.append(Issue(SEVERITY_WARNING, spec.name, m,
                                    f"Field mapped but not in template {os.path.basename(tpath)} - not exported"))
            keys = t.keys
            ids = [c.field_id for c in t.columns]
            labels = [c.label for c in t.columns]
            info["template"] = tpath
            info["unmapped_template_fields"] = [k for k in keys if k not in mapped]
        else:
            issues.append(Issue(SEVERITY_ERROR, spec.name, "", f"Template not found: {tpath} - using FieldMap order"))
    for c in keys:
        if c not in df.columns:
            df[c] = ""

    err_rows: Dict[int, List[str]] = {}
    for i in issues:
        if i.entity == spec.name and i.severity == SEVERITY_ERROR and i.row_id is not None:
            err_rows.setdefault(int(i.row_id), []).append(f"[{i.field}] {i.message}")
    exclude = str(cfg.settings.get("exclude_error_rows", "TRUE")).lower() in ("true", "y", "yes", "1")
    bad_mask = df[ROW_ID].astype(int).isin(err_rows) if exclude else pd.Series(False, index=df.index)
    good, bad = df[~bad_mask], df[bad_mask]

    n_hdr = int(cfg.settings.get("header_rows", "2") or 2)
    header = [ids] + ([labels] if n_hdr >= 2 else [])
    base = os.path.splitext(spec.output_file or f"{spec.name}.csv")[0]
    os.makedirs(out_dir, exist_ok=True)

    groups = [("", good)]
    if spec.split_by and spec.split_by in good.columns:
        groups = [(str(k), g) for k, g in good.groupby(spec.split_by, sort=True)]
    for k, g in groups:
        path = os.path.join(out_dir, f"{base}{'_' + _safe(k) if k else ''}.csv")
        _write_csv(path, header, g[keys], cfg)
        info["output_files"].append(path)
    info["rows_written"] = len(good)

    if not bad.empty:
        rej = bad[keys + LINEAGE_COLS].copy()
        rej.insert(0, "ERRORS", [" | ".join(err_rows[int(r)]) for r in bad[ROW_ID]])
        path = os.path.join(out_dir, f"{base}_REJECTED.csv")
        rej.to_csv(path, index=False, encoding="utf-8-sig")
        info["output_files"].append(path)
        info["rows_rejected"] = len(bad)
    return info
