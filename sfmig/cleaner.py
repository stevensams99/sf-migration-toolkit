"""Transform source tables into SF entity tables: group -> map -> clean -> sequence."""
from __future__ import annotations

import datetime as dt
import fnmatch
import logging
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import pandas as pd

from .mapping import EntitySpec, FieldSpec, MappingConfig
from .models import (LINEAGE_COLS, SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING, SRC_FILE, SRC_ROW,
                     SRC_SHEET, Change, Issue, SourceTable, is_blank)
from .rules import RuleContext, apply_chain
from .rules.builtin import parse_date

log = logging.getLogger("sfmig.cleaner")
ROW_ID = "_row_id"
_TEMPLATE_TOKEN = re.compile(r"\{([^{}]+)\}")


@dataclass
class EntityResult:
    entity: EntitySpec
    df: pd.DataFrame
    issues: List[Issue] = field(default_factory=list)
    changes: List[Change] = field(default_factory=list)
    source_rows: int = 0
    duplicates_removed: int = 0
    source_tables: List[str] = field(default_factory=list)


def match_tables(patterns: List[str], tables: Dict[str, SourceTable]) -> List[SourceTable]:
    out = []
    for name, t in tables.items():
        base = name.lower()
        for p in patterns:
            p = p.lower()
            if fnmatch.fnmatch(base, p) or fnmatch.fnmatch(base.split("::")[0], p):
                out.append(t)
                break
    return out


def _col_lookup(df: pd.DataFrame) -> Dict[str, str]:
    """case/space-insensitive column name lookup"""
    return {re.sub(r"\s+", " ", c).strip().lower(): c for c in df.columns}


def _resolve_source(spec: str, src: dict, row: dict, cols: Dict[str, str]) -> str:
    s = str(spec or "").strip()
    if not s:
        return ""
    if s.startswith("="):
        return s[1:]
    if s.startswith("@"):
        return str(row.get(s[1:], ""))
    if "{" in s and "}" in s:
        def rep(m):
            key = re.sub(r"\s+", " ", m.group(1)).strip().lower()
            if key.startswith("@"):
                return str(row.get(m.group(1).strip()[1:], ""))
            c = cols.get(key)
            return "" if c is None else str(src.get(c, ""))
        return re.sub(r" {2,}", " ", _TEMPLATE_TOKEN.sub(rep, s)).strip()
    c = cols.get(re.sub(r"\s+", " ", s).lower())
    return "" if c is None else str(src.get(c, ""))


def _date_sort_key(v):
    d, _ = parse_date(str(v), True)
    return d or dt.datetime.max


def build_entity(spec: EntitySpec, fields: List[FieldSpec], cfg: MappingConfig,
                 tables: Dict[str, SourceTable], cache: dict) -> EntityResult:
    srcs = match_tables(spec.sources, tables)
    res = EntityResult(entity=spec, df=pd.DataFrame(), source_tables=[t.name for t in srcs])
    if not srcs:
        res.issues.append(Issue(SEVERITY_ERROR, spec.name, "", f"No source table matches {spec.sources}"))
        return res
    src = pd.concat([t.df for t in srcs], ignore_index=True, sort=False).fillna("")
    res.source_rows = len(src)

    if spec.row_filter.strip():
        try:
            src = src.query(spec.row_filter, engine="python").reset_index(drop=True)
        except Exception as e:
            res.issues.append(Issue(SEVERITY_ERROR, spec.name, "", f"row_filter failed: {e}"))

    if spec.dedupe:
        data_cols = [c for c in src.columns if c not in LINEAGE_COLS]
        dup_mask = src.duplicated(subset=data_cols, keep="first")
        for _, r in src[dup_mask].iterrows():
            res.issues.append(Issue(SEVERITY_INFO, spec.name, "", "Exact duplicate source row removed",
                                    source_file=r[SRC_FILE], source_sheet=r[SRC_SHEET], source_row=r[SRC_ROW]))
        res.duplicates_removed = int(dup_mask.sum())
        src = src[~dup_mask].reset_index(drop=True)

    cols = _col_lookup(src)
    for f in fields:  # warn about missing source columns once
        s = f.source.strip()
        if s and not s.startswith(("=", "@")) and "{" not in s and re.sub(r"\s+", " ", s).lower() not in cols:
            res.issues.append(Issue(SEVERITY_ERROR, spec.name, f.sf_field,
                                    f"Source column '{s}' not found in {res.source_tables}"))

    # raw column values per field (for column-level inference like date day/month order)
    column_values = {}
    for f in fields:
        c = cols.get(re.sub(r"\s+", " ", f.source.strip()).lower())
        column_values[f.sf_field] = src[c].tolist() if c else None

    ctx = RuleContext(entity=spec.name, settings=cfg.settings, value_maps=cfg.value_maps,
                      tables=tables, cache=cache)
    out_rows = []
    records = src.to_dict("records")
    for rid, srow in enumerate(records):
        row: Dict[str, str] = {}
        ctx.source, ctx.row = srow, row
        for f in fields:
            ctx.field = f.sf_field
            ctx.column_values = column_values[f.sf_field]
            ctx.issues = []
            raw = _resolve_source(f.source, srow, row, cols)
            val = apply_chain(raw, f.chain, ctx) if f.chain else raw
            if is_blank(val) and f.default != "":
                val = f.default
            val = "" if val is None else str(val)
            row[f.sf_field] = val
            if val != raw:
                res.changes.append(Change(spec.name, f.sf_field, f.rules or "default", raw, val,
                                          source_file=srow[SRC_FILE], source_sheet=srow[SRC_SHEET],
                                          source_row=srow[SRC_ROW]))
            for sev, msg, rname in ctx.issues:
                res.issues.append(Issue(sev, spec.name, f.sf_field, msg, value=raw,
                                        source_file=srow[SRC_FILE], source_sheet=srow[SRC_SHEET],
                                        source_row=srow[SRC_ROW], rule=rname, row_id=rid))
        row[SRC_FILE], row[SRC_SHEET], row[SRC_ROW], row[ROW_ID] = srow[SRC_FILE], srow[SRC_SHEET], srow[SRC_ROW], rid
        out_rows.append(row)

    df = pd.DataFrame(out_rows, columns=[f.sf_field for f in fields] + LINEAGE_COLS + [ROW_ID])

    # sort (dates aware) and assign sequence numbers for effective-dated entities
    sort_cols = [c for c in spec.sort_by if c in df.columns]
    key_first = [spec.key_field] if spec.key_field in df.columns and spec.key_field not in sort_cols else []
    if sort_cols or key_first:
        tmp = df.copy()
        for c in sort_cols:
            tmp[c] = tmp[c].map(_date_sort_key) if "date" in c.lower() else tmp[c]
        order = tmp.sort_values(key_first + sort_cols, kind="stable").index
        df = df.loc[order].reset_index(drop=True)
    if spec.seq_field and spec.seq_field in df.columns and spec.seq_by:
        by = [c for c in spec.seq_by if c in df.columns]
        if by:
            df[spec.seq_field] = (df.groupby(by, sort=False).cumcount() + 1).astype(str)

    # attach business key to issues
    if spec.key_field in df.columns:
        key_by_rid = dict(zip(df[ROW_ID], df[spec.key_field]))
        for i in res.issues:
            if i.row_id is not None:
                i.key = key_by_rid.get(i.row_id)
    res.df = df
    return res


def build_all(cfg: MappingConfig, tables: Dict[str, SourceTable]) -> Dict[str, EntityResult]:
    cache: dict = {}
    results = {}
    for spec in cfg.entities:
        if not spec.enabled:
            continue
        fields = cfg.fields.get(spec.name, [])
        if not fields:
            log.warning("Entity %s has no FieldMap rows - skipped", spec.name)
            continue
        log.info("Building %s", spec.name)
        results[spec.name] = build_entity(spec, fields, cfg, tables, cache)
    return results
