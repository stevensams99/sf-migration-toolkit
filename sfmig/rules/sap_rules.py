"""Rules for SAP ECC → SuccessFactors work (v0.3)."""
from __future__ import annotations

import datetime as dt
import re
import string

from ..models import is_blank
from . import rule
from .builtin import parse_date, truthy

_ISO2_FALLBACK = {"ID": "IDN", "MY": "MYS", "SG": "SGP", "JP": "JPN", "CN": "CHN", "US": "USA", "GB": "GBR",
                  "IN": "IND", "PH": "PHL", "TH": "THA", "VN": "VNM", "KR": "KOR", "AU": "AUS", "DE": "DEU",
                  "NL": "NLD", "FR": "FRA", "TW": "TWN", "HK": "HKG", "IS": "ISL"}


@rule("country_iso3", "Country code or name -> ISO 3166 alpha-3 (ID -> IDN, Indonesia -> IDN)")
def country_iso3(v, ctx, severity="WARNING"):
    if is_blank(v):
        return v
    s = str(v).strip()
    try:
        import pycountry
        c = None
        if len(s) == 2:
            c = pycountry.countries.get(alpha_2=s.upper())
        elif len(s) == 3:
            c = pycountry.countries.get(alpha_3=s.upper())
        if c is None:
            try:
                c = pycountry.countries.lookup(s)
            except LookupError:
                c = None
        if c is not None:
            return c.alpha_3
    except ImportError:
        if s.upper() in _ISO2_FALLBACK:
            return _ISO2_FALLBACK[s.upper()]
        if len(s) == 3:
            return s.upper()
    ctx.flag(severity, f"Unknown country '{v}'")
    return v


@rule("email_type", "Business if the e-mail domain is a company domain (Settings.company_email_domains "
                    "or domains=a.com;b.co.id), else Personal")
def email_type(v, ctx, domains="", business="Business", personal="Personal"):
    if is_blank(v):
        return v
    doms = [d.strip().lower().lstrip("@") for d in re.split(r"[;,\s]+", str(domains or ctx.settings.get(
        "company_email_domains", ""))) if d.strip()]
    dom = str(v).split("@")[-1].lower().strip()
    return business if any(dom == d or dom.endswith("." + d) for d in doms) else personal


@rule("dependent_id", "Person ID + running letter per person: 10800040 -> 10800040A, 10800040B ... "
                      "(style=letter|number; in source order, so sort the source first)")
def dependent_id(v, ctx, style="letter"):
    if is_blank(v):
        return v
    key = ("dependent_id", ctx.entity, ctx.field, str(v))
    n = ctx.cache.get(key, 0)
    ctx.cache[key] = n + 1
    if style == "number":
        return f"{v}{n + 1:02d}"
    letters = string.ascii_uppercase
    suffix = letters[n] if n < 26 else letters[n // 26 - 1] + letters[n % 26]
    return f"{v}{suffix}"


@rule("years_since", "Whole years (decimals=1 for one decimal) from a date to as_of (default Settings.as_of_date/today)")
def years_since(v, ctx, as_of="", decimals=0):
    if is_blank(v):
        return v
    d, _ = parse_date(str(v), True)
    if d is None:
        ctx.error(f"Cannot read date '{v}'")
        return v
    ref, _ = parse_date(str(as_of or ctx.settings.get("as_of_date", "") or dt.date.today().isoformat()), True)
    yrs = (ref - d).days / 365.25
    return f"{yrs:.{int(decimals)}f}" if int(decimals) else str(int(yrs))


@rule("org_level", "Org unit code -> its ancestor at a level (directorate|division|department|section) using the "
                   "OrgLevels sheet. If the unit is above that level the result is blank")
def org_level(v, ctx, level, missing="WARNING"):
    if is_blank(v):
        return v
    tree = ctx.extras.get("org_tree")
    if tree is None or not tree.nodes:
        ctx.flag(missing, "No org hierarchy loaded (fill the OrgLevels sheet)")
        return ""
    code = str(v).strip()
    if code not in tree:
        key = ("org_missing", code)
        if key not in ctx.cache:
            ctx.cache[key] = True
        ctx.flag(missing, f"Org unit {code} is not in the org hierarchy (missing section/department file?)")
        return ""
    return tree.level_of(code, str(level).lower()) or ""


@rule("position_manager", "Manager = the person holding the nearest filled parent position. "
                          "positions=<table with code+parent>, incumbents=<table with position+person>")
def position_manager(v, ctx, positions="*Position*", code="code", parent="parentPosition.code",
                     incumbents="", inc_position="Position", inc_key="Personnel number", inc_end="End Date",
                     fallback="NO_MANAGER", missing="WARNING"):
    if is_blank(v):
        return fallback
    import fnmatch
    from ..sap import find_column, iso, OPEN_END
    ck = ("position_manager", positions, incumbents)
    if ck not in ctx.cache:
        parents, holders = {}, {}
        for name, t in ctx.tables.items():
            low = name.lower()
            if fnmatch.fnmatch(low, positions.lower()) or fnmatch.fnmatch(low.split("::")[0], positions.lower()):
                c, p = find_column(t.df, code), find_column(t.df, parent)
                if c and p:
                    for a, b in zip(t.df[c], t.df[p]):
                        if str(a).strip():
                            parents[str(a).strip()] = str(b).strip()
            if incumbents and (fnmatch.fnmatch(low, incumbents.lower()) or fnmatch.fnmatch(low.split("::")[0], incumbents.lower())):
                pc, kc, ec = find_column(t.df, inc_position), find_column(t.df, inc_key), find_column(t.df, inc_end)
                if pc and kc:
                    for r in t.df.to_dict("records"):
                        if ec and (iso(r.get(ec)) or OPEN_END) < OPEN_END:
                            continue  # only current assignments
                        holders.setdefault(str(r[pc]).strip(), set()).add(str(r[kc]).strip())
        ctx.cache[ck] = (parents, holders)
    parents, holders = ctx.cache[ck]
    me = str(ctx.source.get(find_column_name(ctx.source, inc_key), "")).strip()
    pos, seen = str(v).strip(), set()
    if pos not in parents:
        ctx.flag(missing, f"Position {pos} is not in the position hierarchy - manager set to {fallback}")
        return fallback
    while pos in parents and pos not in seen:
        seen.add(pos)
        pos = parents[pos]
        if not pos:
            break
        people = sorted(holders.get(pos, set()) - {me})
        if people:
            if len(people) > 1:
                ctx.info(f"Parent position {pos} has {len(people)} holders; picked {people[0]}")
            return people[0]
    return fallback


def find_column_name(row: dict, wanted: str) -> str:
    w = re.sub(r"\s+", " ", wanted).strip().lower()
    return next((k for k in row if re.sub(r"\s+", " ", str(k)).strip().lower() == w), wanted)


@rule("first_word_upper", "Upper-case the first letter of each word only (keeps the rest): for usernames, codes")
def first_word_upper(v, ctx):
    return v if is_blank(v) else " ".join(w[:1].upper() + w[1:] for w in str(v).split(" "))


@rule("username", "Build a username from a full name: 'Heri Suwartono' -> 'heri.suwartono' (sep='.')")
def username(v, ctx, sep="."):
    if is_blank(v):
        return v
    words = [re.sub(r"[^a-z0-9]", "", w) for w in str(v).lower().split()]
    words = [w for w in words if w]
    return sep.join([words[0], words[-1]] if len(words) > 1 else words)
