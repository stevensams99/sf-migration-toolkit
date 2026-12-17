"""Entity-level and cross-entity validation (after cleaning)."""
from __future__ import annotations

import re
from typing import Dict, List

import pandas as pd

from .cleaner import ROW_ID, EntityResult
from .mapping import MappingConfig
from .models import SEVERITY_ERROR, SRC_FILE, SRC_ROW, SRC_SHEET, Issue
from .rules.builtin import parse_date


def _issue(res: EntityResult, row, field: str, msg: str, sev: str, check: str, value=None) -> Issue:
    key = row.get(res.entity.key_field) if res.entity.key_field else None
    return Issue(sev, res.entity.name, field, msg, value=value, key=key, source_file=row.get(SRC_FILE),
                 source_sheet=row.get(SRC_SHEET), source_row=row.get(SRC_ROW), rule=check, row_id=row.get(ROW_ID))


def _params(s: str) -> Dict[str, str]:
    out = {}
    for part in str(s or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def field_checks(res: EntityResult, cfg: MappingConfig) -> List[Issue]:
    issues: List[Issue] = []
    df = res.df
    if df.empty:
        return issues
    for f in cfg.fields.get(res.entity.name, []):
        if f.sf_field not in df.columns:
            continue
        col = df[f.sf_field].astype(str)
        if f.required:
            for r in df[col.str.strip() == ""].to_dict("records"):
                issues.append(_issue(res, r, f.sf_field, "Required field is blank", SEVERITY_ERROR, "required"))
        if f.unique:
            nb = col.str.strip() != ""
            dup = df[nb & col.duplicated(keep=False)]
            for r in dup.to_dict("records"):
                issues.append(_issue(res, r, f.sf_field, f"Duplicate value '{r[f.sf_field]}'", SEVERITY_ERROR,
                                     "unique", r[f.sf_field]))
        if f.max_length:
            for _, r in df[col.str.len() > f.max_length].iterrows():
                issues.append(_issue(res, r, f.sf_field, f"Longer than {f.max_length} characters",
                                     SEVERITY_ERROR, "max_length", r[f.sf_field]))
    return issues


def _values(results: Dict[str, EntityResult], entity: str, field: str) -> set:
    r = results.get(entity)
    if r is None or field not in r.df.columns:
        return set()
    return set(r.df[field].astype(str).str.strip())


def run_checks(results: Dict[str, EntityResult], cfg: MappingConfig) -> List[Issue]:
    issues: List[Issue] = []
    for res in results.values():
        issues += field_checks(res, cfg)

    for chk in cfg.checks:
        kind = chk.get("check", "").strip().lower()
        ent, fld = chk.get("entity", "").strip(), chk.get("field", "").strip()
        sev = (chk.get("severity") or SEVERITY_ERROR).strip().upper()
        ref_ent, ref_fld = chk.get("ref_entity", "").strip(), chk.get("ref_field", "").strip()
        p = _params(chk.get("params", ""))
        res = results.get(ent)
        if res is None or res.df.empty:
            continue
        df = res.df
        desc = chk.get("description") or kind

        if kind == "exists_in":
            if fld not in df.columns:
                continue
            ref = _values(results, ref_ent or ent, ref_fld)
            allow = {a.strip() for a in p.get("allow", "").split(",") if a.strip()}
            vals = df[fld].astype(str).str.strip()
            bad = df[(vals != "") & ~vals.isin(ref) & ~vals.isin(allow)]
            for r in bad.to_dict("records"):
                v = str(r[fld]).strip()
                issues.append(_issue(res, r, fld, f"'{v}' not found in {ref_ent or ent}.{ref_fld} ({desc})",
                                     sev, kind, v))

        elif kind == "unique_combo":
            fl = [x.strip() for x in fld.split(",") if x.strip() in df.columns]
            if fl:
                for _, r in df[df.duplicated(subset=fl, keep=False)].iterrows():
                    issues.append(_issue(res, r, ",".join(fl), f"Duplicate combination {[r[x] for x in fl]}",
                                         sev, kind))

        elif kind == "regex":
            pat = p.get("pattern", "")
            if fld in df.columns and pat:
                for _, r in df.iterrows():
                    v = str(r[fld])
                    if v and not re.fullmatch(pat, v):
                        issues.append(_issue(res, r, fld, f"'{v}' does not match {pat}", sev, kind, v))

        elif kind == "date_order":
            # fld (earlier) <= ref_fld (later); same entity, or another entity joined by params join=<field>
            min_years = float(p.get("min_years", 0) or 0)
            if ref_ent and ref_ent != ent:
                other = results.get(ref_ent)
                join = p.get("join", res.entity.key_field)
                if other is None or join not in df.columns or join not in other.df.columns:
                    continue
                later = dict(zip(other.df[join].astype(str), other.df[ref_fld].astype(str)))
            else:
                later = None
            for _, r in df.iterrows():
                a = parse_date(r.get(fld, ""), True)[0]
                b_raw = later.get(str(r[p.get("join", res.entity.key_field)]), "") if later is not None else r.get(ref_fld, "")
                b = parse_date(b_raw, True)[0]
                if a and b:
                    years = (b - a).days / 365.25
                    if years < min_years:
                        issues.append(_issue(res, r, fld,
                                             f"{fld}={r.get(fld)} must be {min_years:g}+ years before {ref_fld}={b_raw} ({desc})",
                                             sev, kind))

        elif kind == "no_cycle":
            # fld = id field, ref_fld = manager field (same entity)
            if fld not in df.columns or ref_fld not in df.columns:
                continue
            mgr = dict(zip(df[fld].astype(str), df[ref_fld].astype(str)))
            state: Dict[str, int] = {}  # 0 = in progress, 1 = done (linear time, safe for long chains)
            for start in mgr:
                if start in state:
                    continue
                path, pos, cur = [], {}, start
                while cur in mgr and cur not in state:
                    state[cur] = 0
                    pos[cur] = len(path)
                    path.append(cur)
                    cur = mgr[cur]
                if cur in pos:  # walked back into the current path -> cycle
                    cyc = path[pos[cur]:]
                    r = df[df[fld].astype(str) == cur].iloc[0]
                    issues.append(_issue(res, r, ref_fld,
                                         f"Circular reporting line: {' -> '.join(cyc + [cur])}", sev, kind))
                for n in path:
                    state[n] = 1

        elif kind == "row_count_match":
            a, b = _values(results, ent, fld), _values(results, ref_ent, ref_fld)
            for v in sorted(a - b):
                r = df[df[fld].astype(str).str.strip() == v].iloc[0]
                issues.append(_issue(res, r, fld, f"'{v}' exists in {ent} but not in {ref_ent}.{ref_fld}", sev, kind, v))
            other = results.get(ref_ent)
            if other is not None:
                for v in sorted(b - a):
                    r = other.df[other.df[ref_fld].astype(str).str.strip() == v].iloc[0]
                    issues.append(_issue(other, r, ref_fld, f"'{v}' exists in {ref_ent} but not in {ent}.{fld}",
                                         sev, kind, v))
        else:
            issues.append(Issue(SEVERITY_ERROR, ent, fld, f"Unknown check type '{kind}' in Checks sheet"))
    return issues
