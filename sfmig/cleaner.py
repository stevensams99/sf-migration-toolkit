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
from . import sap
from .templates import Picklist, SFTemplate, load_template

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
    population: object = None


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


def check_picklist(val: str, pl: Picklist) -> tuple[str, str, str]:
    """Return (value, severity, message). Auto-fixes zero padding ('5' -> '05'), case and label -> code."""
    if val in pl.codes:
        return val, "", ""
    v = val.strip()
    cands = []
    if v.isdigit():
        cands += [c for c in pl.codes if c.isdigit() and c.lstrip("0") == v.lstrip("0")]
    cands += [c for c in pl.codes if c.lower() == v.lower()]
    # lookup sheets (rank 3A -> Permanent_0204) list valid values as labels: an exact, code-like label is valid
    if " " not in v and any(lab == v and c != lab for c, lab in pl.codes.items()) and not cands:
        return val, "", ""
    cands += [c for c, lab in pl.codes.items() if lab and lab.strip().lower() == v.lower()]
    cands = list(dict.fromkeys(cands))
    if len(cands) == 1:
        return cands[0], SEVERITY_INFO, f"'{val}' changed to picklist code '{cands[0]}' ({pl.ref})"
    hint = ""
    try:
        from rapidfuzz import process
        pool = {f"{c} ({lab})" if lab and lab != c else c: c for c, lab in pl.codes.items()}
        best = process.extractOne(v, list(pool), score_cutoff=60)
        if best:
            hint = f" - did you mean {best[0]}?"
    except ImportError:
        pass
    return val, SEVERITY_ERROR, f"'{val}' is not a valid code in picklist '{pl.ref}'{hint}"


def _prepare_source(spec: EntitySpec, cfg: MappingConfig, tables: Dict[str, SourceTable], src: pd.DataFrame,
                    res: "EntityResult", population: Optional["sap.Population"]) -> pd.DataFrame:
    """Population filter, record selection (current/first/latest) and time-slice joins."""
    as_of = sap.as_of_date(cfg.settings)
    key_cols = [sap.find_column(src, k) or k for k in spec.key_columns]
    if spec.key_columns and any(k not in src.columns for k in key_cols):
        res.issues.append(Issue(SEVERITY_ERROR, spec.name, "", f"key_columns {spec.key_columns} not found in source"))
        return src
    if spec.population and population and key_cols:
        keep = population.keys
        before = len(src)
        src = src[src[key_cols[0]].astype(str).str.strip().isin(keep)].reset_index(drop=True)
        if before - len(src):
            res.issues.append(Issue(SEVERITY_INFO, spec.name, "",
                                    f"{before - len(src)} source rows outside the population were skipped"))
    if key_cols:
        start = sap.find_column(src, spec.start_column, sap.START_NAMES)
        end = sap.find_column(src, spec.end_column, sap.END_NAMES)
        src = sap.select_records(src, key_cols, start, end, spec.record_mode, as_of)
        if population:
            src["_status"] = [population.status(str(k).strip()) for k in src[key_cols[0]]]
    else:
        start = None
    for j in cfg.joins.get(spec.name, []):
        jt = match_tables(j.sources, tables)
        if not jt:
            res.issues.append(Issue(SEVERITY_ERROR, spec.name, "", f"Join '{j.alias}': no table matches {j.sources}"))
            continue
        jdf = pd.concat([t.df for t in jt], ignore_index=True, sort=False).fillna("")
        if j.row_filter:
            try:
                jdf = jdf.query(j.row_filter, engine="python")
            except Exception as e:
                res.issues.append(Issue(SEVERITY_ERROR, spec.name, "", f"Join '{j.alias}' row_filter failed: {e}"))
        jkeys = [sap.find_column(jdf, k) or k for k in (j.key_columns or spec.key_columns)]
        if any(k not in jdf.columns for k in jkeys):
            res.issues.append(Issue(SEVERITY_ERROR, spec.name, "", f"Join '{j.alias}': key {jkeys} not in {[t.name for t in jt]}"))
            continue
        idx = sap.JoinIndex(jdf, jkeys, sap.find_column(jdf, j.start_column, sap.START_NAMES),
                            sap.find_column(jdf, j.end_column, sap.END_NAMES))
        date_col = sap.find_column(src, j.as_of) if j.as_of else start
        jcols = [c for c in jdf.columns if not c.startswith("_")]
        add = {f"{j.alias}.{c}": [] for c in jcols}
        hits = 0
        for r in src.to_dict("records"):
            date = sap.iso(r.get(date_col)) if (j.match == "asof" and date_col) else as_of
            rec = idx.get(sap.key_of(r, key_cols), j.match, date)
            hits += rec is not None
            for c in jcols:
                add[f"{j.alias}.{c}"].append("" if rec is None else str(rec.get(c, "")))
        src = pd.concat([src.reset_index(drop=True), pd.DataFrame(add)], axis=1)
        if len(src) and hits < len(src):
            res.issues.append(Issue(SEVERITY_WARNING, spec.name, "",
                                    f"Join '{j.alias}': {len(src) - hits} of {len(src)} rows have no matching record"))
    return src


def build_entity(spec: EntitySpec, fields: List[FieldSpec], cfg: MappingConfig,
                 tables: Dict[str, SourceTable], cache: dict, population=None,
                 template: Optional[SFTemplate] = None, extras: Optional[dict] = None) -> EntityResult:
    srcs = match_tables(spec.sources, tables)
    res = EntityResult(entity=spec, df=pd.DataFrame(), source_tables=[t.name for t in srcs])
    if not srcs:
        res.issues.append(Issue(SEVERITY_ERROR, spec.name, "", f"No source table matches {spec.sources}"))
        return res
    src = pd.concat([t.df for t in srcs], ignore_index=True, sort=False).fillna("")
    res.source_rows = len(src)


    if spec.dedupe:
        data_cols = [c for c in src.columns if c not in LINEAGE_COLS]
        dup_mask = src.duplicated(subset=data_cols, keep="first")
        for _, r in src[dup_mask].iterrows():
            res.issues.append(Issue(SEVERITY_INFO, spec.name, "", "Exact duplicate source row removed",
                                    source_file=r[SRC_FILE], source_sheet=r[SRC_SHEET], source_row=r[SRC_ROW]))
        res.duplicates_removed = int(dup_mask.sum())
        src = src[~dup_mask].reset_index(drop=True)

    src = _prepare_source(spec, cfg, tables, src, res, population)
    if spec.row_filter.strip():  # after joins, so filters can use joined columns (alias.Column)
        try:
            src = src.query(spec.row_filter, engine="python").reset_index(drop=True)
        except Exception as e:
            res.issues.append(Issue(SEVERITY_ERROR, spec.name, "", f"row_filter failed: {e}"))
    validate = str(cfg.settings.get("validate_picklists", "TRUE")).lower() in ("true", "y", "yes", "1")
    picks = {}
    if template is not None and validate:
        for f in fields:
            if f.picklist and f.picklist != "-":
                pl = template.picklist(f.picklist)
                if pl is None:
                    res.issues.append(Issue(SEVERITY_WARNING, spec.name, f.sf_field,
                                            f"Picklist '{f.picklist}' not found in template {template.name}"))
                else:
                    picks[f.sf_field] = pl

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
                      tables=tables, cache=cache, extras=extras or {})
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
            if val and f.sf_field in picks:
                val, sev, msg = check_picklist(val, picks[f.sf_field])
                if sev:
                    ctx.issues.append((sev, msg, "picklist"))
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


def entity_template(spec: EntitySpec, cfg: MappingConfig, cache: dict) -> Optional[SFTemplate]:
    if not spec.template or not spec.template.lower().endswith((".xlsx", ".xlsm", ".csv")):
        return None
    import os
    path = spec.template if os.path.isabs(spec.template) else os.path.join(
        cfg.resolve(cfg.settings.get("template_dir", "templates")), spec.template)
    if not os.path.exists(path):
        return None
    if path not in cache:
        cache[path] = load_template(path)
    return cache[path]


def build_all(cfg: MappingConfig, tables: Dict[str, SourceTable]) -> Dict[str, EntityResult]:
    cache: dict = {}
    results = {}
    population = sap.build_population(cfg.settings, tables, match_tables)
    if population:
        log.info("Population: %d active, %d terminated (include_terminated=%s)", len(population.active),
                 len(population.terminated), population.include_terminated)
    tcache: dict = {}
    from .orgtree import build_org_tree
    tree = build_org_tree(cfg.org_levels, tables, match_tables)
    extras = {"org_tree": tree, "population": population}
    if cfg.org_levels:
        log.info("Org hierarchy: %d units", len(tree.nodes))
    for spec in cfg.entities:
        if not spec.enabled:
            continue
        fields = cfg.fields.get(spec.name, [])
        if not fields:
            log.warning("Entity %s has no FieldMap rows - skipped", spec.name)
            continue
        log.info("Building %s", spec.name)
        results[spec.name] = build_entity(spec, fields, cfg, tables, cache, population,
                                          entity_template(spec, cfg, tcache), extras)
        results[spec.name].population = population
    problems = tree.problems()
    if problems:
        org = EntityResult(entity=EntitySpec(name="OrgHierarchy", sources=[]), df=pd.DataFrame())
        org.issues = [Issue(SEVERITY_ERROR, "OrgHierarchy", "", p) for p in problems]
        results["OrgHierarchy"] = org
    return results
