"""SAP / effective-dated helpers: record selection, population, time-slice joins.

SAP HR infotypes keep history as validity periods (Start Date / End Date, 9999-12-31 = open).
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from typing import Dict, Iterable, List, Optional, Set, Tuple

import pandas as pd

from .models import SourceTable
from .rules.builtin import parse_date

log = logging.getLogger("sfmig.sap")

START_NAMES = ["start date", "begda", "valid from", "effective date", "effectivestartdate", "start-date", "start"]
END_NAMES = ["end date", "endda", "valid to", "end-date", "end"]
OPEN_END = "9999-12-31"


def find_column(df: pd.DataFrame, wanted: str, candidates: Iterable[str] = ()) -> Optional[str]:
    """Case/space-insensitive column lookup; `wanted` first, then the candidate names."""
    norm = {re.sub(r"\s+", " ", str(c)).strip().lower(): c for c in df.columns}
    for name in ([wanted] if wanted else []) + list(candidates):
        c = norm.get(re.sub(r"\s+", " ", name).strip().lower())
        if c is not None:
            return c
    return None


def iso(v) -> str:
    """Any date text -> YYYY-MM-DD ('' if not a date)."""
    s = str(v or "").strip()
    if not s:
        return ""
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    d, _ = parse_date(s, True)
    return d.strftime("%Y-%m-%d") if d else ""


def as_of_date(settings: dict) -> str:
    v = iso(settings.get("as_of_date", ""))
    return v or dt.date.today().strftime("%Y-%m-%d")


def key_of(row: dict, cols: List[str]) -> Tuple[str, ...]:
    return tuple(str(row.get(c, "")).strip() for c in cols)


def select_records(df: pd.DataFrame, key_cols: List[str], start_col: Optional[str], end_col: Optional[str],
                   mode: str, as_of: str) -> pd.DataFrame:
    """Pick one record per key.

    current/asof: the record valid on `as_of` (start <= as_of <= end); people with nothing valid (e.g. left
                  before the date) get their latest record so they are not silently dropped.
    first:        earliest start (e.g. the hire action)
    latest:       latest start
    """
    if mode in ("", "all") or df.empty or not key_cols:
        return df
    d = df.copy()
    d["_k"] = [key_of(r, key_cols) for r in d[key_cols].to_dict("records")]
    d["_s"] = d[start_col].map(iso) if start_col else ""
    d["_e"] = d[end_col].map(iso).replace("", OPEN_END) if end_col else OPEN_END
    d["_ord"] = range(len(d))
    d = d.sort_values(["_k", "_s", "_ord"], kind="stable")
    if mode == "first":
        out = d.groupby("_k", sort=False).head(1)
    elif mode == "latest":
        out = d.groupby("_k", sort=False).tail(1)
    elif mode in ("current", "asof"):
        valid = d[(d["_s"] <= as_of) & (d["_e"] >= as_of)]
        cur = valid.groupby("_k", sort=False).tail(1)
        missing = set(d["_k"]) - set(cur["_k"])
        fallback = d[d["_k"].isin(missing) & (d["_s"] <= as_of)].groupby("_k", sort=False).tail(1)
        future = d[d["_k"].isin(missing - set(fallback["_k"]))].groupby("_k", sort=False).head(1)
        out = pd.concat([cur, fallback, future]).sort_values("_ord")
    else:
        raise ValueError(f"Unknown record_mode '{mode}' (use all, current, first, latest, asof)")
    return out.drop(columns=["_k", "_s", "_e", "_ord"]).reset_index(drop=True)


class Population:
    """Who is migrated: active list (+ terminated list when include_terminated)."""

    def __init__(self, active: Set[str], terminated: Set[str], include_terminated: bool):
        self.active = active
        self.terminated = terminated - active
        self.include_terminated = include_terminated

    @property
    def keys(self) -> Set[str]:
        return self.active | (self.terminated if self.include_terminated else set())

    def status(self, key: str) -> str:
        return "active" if key in self.active else "terminated" if key in self.terminated else "unknown"

    def __bool__(self):
        return bool(self.active or self.terminated)


def build_population(settings: dict, tables: Dict[str, SourceTable], match_tables) -> Population:
    def collect(pattern_text):
        keys: Set[str] = set()
        pats = [p.strip() for p in re.split(r"[;\n]", pattern_text or "") if p.strip()]
        if not pats:
            return keys
        col_name = settings.get("population_key", "Personnel number")
        for t in match_tables(pats, tables):
            c = find_column(t.df, col_name)
            if c is None:
                log.warning("Population table %s has no column '%s'", t.name, col_name)
                continue
            keys |= {str(v).strip() for v in t.df[c] if str(v).strip()}
        return keys
    inc = str(settings.get("include_terminated", "")).lower() in ("true", "y", "yes", "1")
    return Population(collect(settings.get("population_table", "")), collect(settings.get("terminated_table", "")), inc)


class JoinIndex:
    """key -> records sorted by start date, for one joined table set."""

    def __init__(self, df: pd.DataFrame, key_cols: List[str], start_col: Optional[str], end_col: Optional[str]):
        self.by_key: Dict[Tuple[str, ...], List[Tuple[str, str, dict]]] = {}
        for r in df.to_dict("records"):
            s = iso(r.get(start_col)) if start_col else ""
            e = (iso(r.get(end_col)) or OPEN_END) if end_col else OPEN_END
            self.by_key.setdefault(key_of(r, key_cols), []).append((s, e, r))
        for v in self.by_key.values():
            v.sort(key=lambda x: x[0])

    def get(self, key: Tuple[str, ...], match: str, date: str) -> Optional[dict]:
        recs = self.by_key.get(key)
        if not recs:
            return None
        if match == "first":
            return recs[0][2]
        if match == "latest":
            return recs[-1][2]
        # current / asof: valid on date, else the last one that started before it, else the first
        valid = [r for s, e, r in recs if s <= date <= e]
        if valid:
            return valid[-1]
        before = [r for s, e, r in recs if s <= date]
        return before[-1] if before else recs[0][2]
