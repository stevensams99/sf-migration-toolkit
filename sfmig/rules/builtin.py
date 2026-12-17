"""Built-in cleaning rules. Every rule: (value, ctx, *params) -> value."""
from __future__ import annotations

import datetime as dt
import fnmatch
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from ..models import is_blank
from . import rule


def truthy(x: Any) -> bool:
    if isinstance(x, bool):
        return x
    return str(x).strip().lower() in ("true", "yes", "y", "1", "t")

# =============================================================================== text
_HIDDEN = re.compile(r"[ ​‌‍⁠﻿\t\r\n\x00-\x08\x0b\x0c\x0e-\x1f]")


@rule("trim", "Remove leading/trailing spaces")
def trim(v, ctx):
    return v.strip() if isinstance(v, str) else v


@rule("strip_hidden", "Replace non-breaking spaces, tabs, line breaks, zero-width & control characters with a space")
def strip_hidden(v, ctx):
    return _HIDDEN.sub(" ", v) if isinstance(v, str) else v


@rule("collapse_spaces", "Turn multiple spaces into one")
def collapse_spaces(v, ctx):
    return re.sub(r" {2,}", " ", v) if isinstance(v, str) else v


@rule("clean_text", "strip_hidden + collapse_spaces + trim (good default for every text field)")
def clean_text(v, ctx):
    if not isinstance(v, str):
        return v
    return re.sub(r" {2,}", " ", _HIDDEN.sub(" ", v)).strip()


@rule("fix_encoding", "Repair garbled text like 'JosÃ©' -> 'José' (needs ftfy)")
def fix_encoding(v, ctx):
    if not isinstance(v, str) or not v:
        return v
    try:
        import ftfy
        return ftfy.fix_text(v)
    except ImportError:
        try:
            return v.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return v


@rule("ascii", "Remove accents (José -> Jose). Use only if the target field cannot hold Unicode")
def to_ascii(v, ctx):
    if not isinstance(v, str):
        return v
    return unicodedata.normalize("NFKD", v).encode("ascii", "ignore").decode("ascii")


@rule("upper", "UPPER CASE")
def upper(v, ctx):
    return v.upper() if isinstance(v, str) else v


@rule("lower", "lower case")
def lower(v, ctx):
    return v.lower() if isinstance(v, str) else v


_LOWER_WORDS = {"bin", "binti", "van", "von", "de", "der", "da", "di", "la", "le", "al"}


@rule("title", "Proper Case for names; keeps particles (bin, binti, van, de...) lower and handles O'Neil / Smith-Jones")
def title(v, ctx, keep_upper: str = ""):
    if not isinstance(v, str) or not v:
        return v
    keep = {k.strip().upper() for k in str(keep_upper).split(";") if k.strip()}
    words = []
    for i, w in enumerate(v.split(" ")):
        if w.upper() in keep:
            words.append(w.upper())
        elif i > 0 and w.lower() in _LOWER_WORDS:
            words.append(w.lower())
        else:
            words.append(re.sub(r"[A-Za-zÀ-ÿ]+", lambda m: m.group(0).capitalize(), w.lower()))
    return " ".join(words)


@rule("replace", "Regex replace: replace(pattern, replacement)")
def replace(v, ctx, pattern, repl=""):
    return re.sub(str(pattern), str(repl), v) if isinstance(v, str) else v


@rule("remove", "Remove all matches of a regex: remove('[^0-9A-Za-z]')")
def remove(v, ctx, pattern):
    return re.sub(str(pattern), "", v) if isinstance(v, str) else v


@rule("extract", "Keep only the regex match (group 1 if present): extract('(\\d+)')")
def extract(v, ctx, pattern, group=None, flag_if_missing=True):
    if not isinstance(v, str) or not v:
        return v
    m = re.search(str(pattern), v)
    if not m:
        if truthy(flag_if_missing):
            ctx.warn(f"Pattern {pattern} not found in '{v}'")
        return v
    if group is not None:
        return m.group(int(group))
    return m.group(1) if m.groups() else m.group(0)


@rule("prefix", "Add text before the value (if not blank and not already there)")
def prefix(v, ctx, text):
    if is_blank(v):
        return v
    return v if str(v).startswith(str(text)) else f"{text}{v}"


@rule("suffix", "Add text after the value (if not blank and not already there)")
def suffix(v, ctx, text):
    if is_blank(v):
        return v
    return v if str(v).endswith(str(text)) else f"{v}{text}"


@rule("truncate", "Cut to n characters (WARNING logged when cut)")
def truncate(v, ctx, n):
    if isinstance(v, str) and len(v) > int(n):
        ctx.warn(f"Truncated from {len(v)} to {n} characters")
        return v[: int(n)]
    return v


@rule("max_length", "Flag (do not cut) values longer than n")
def max_length(v, ctx, n, severity="ERROR"):
    if isinstance(v, str) and len(v) > int(n):
        ctx.flag(severity, f"Length {len(v)} exceeds max {n}")
    return v


# =============================================================================== blanks / defaults / validation
@rule("default", "Use this value when blank")
def default(v, ctx, value):
    return str(value) if is_blank(v) else v


@rule("blank_if", "Make blank when value matches regex, e.g. blank_if('^(-|n/?a|null|0)$')")
def blank_if(v, ctx, pattern="^(-|n/?a|null|none|nil|tidak ada|0)$"):
    if isinstance(v, str) and re.fullmatch(str(pattern), v.strip(), flags=re.I):
        return ""
    return v


@rule("required", "Flag when blank")
def required(v, ctx, severity="ERROR", message="Required value is missing"):
    if is_blank(v):
        ctx.flag(severity, message)
    return v


@rule("regex", "Validate against a regex (full match); flags but does not change")
def regex(v, ctx, pattern, severity="ERROR", message=""):
    if not is_blank(v) and not re.fullmatch(str(pattern), str(v)):
        ctx.flag(severity, message or f"'{v}' does not match {pattern}")
    return v


@rule("one_of", "Validate value is in a ;-separated list: one_of('A;I;T')")
def one_of(v, ctx, values, severity="ERROR", ignore_case=True):
    if is_blank(v):
        return v
    allowed = [x.strip() for x in str(values).split(";")]
    hit = next((a for a in allowed if (a.lower() == str(v).lower() if truthy(ignore_case) else a == v)), None)
    if hit is None:
        ctx.flag(severity, f"'{v}' not in allowed values {allowed}")
        return v
    return hit


@rule("boolean", "Normalise yes/no variants (Y, Ya, True, 1, X...) to given outputs")
def boolean(v, ctx, true="Yes", false="No"):
    if is_blank(v):
        return v
    s = str(v).strip().lower()
    if s in {"y", "yes", "ya", "true", "t", "1", "x", "benar", "aktif", "active", "on"}:
        return str(true)
    if s in {"n", "no", "tidak", "false", "f", "0", "salah", "nonaktif", "inactive", "off"}:
        return str(false)
    ctx.warn(f"Cannot interpret '{v}' as yes/no")
    return v


# =============================================================================== numbers / ids
@rule("digits_only", "Keep only digits 0-9")
def digits_only(v, ctx):
    return re.sub(r"\D", "", v) if isinstance(v, str) else v


@rule("sci_check", "Flag values in scientific notation (e.g. 3.17E+15) - digits were lost in Excel")
def sci_check(v, ctx, severity="ERROR"):
    if isinstance(v, str) and re.fullmatch(r"\s*\d+(\.\d+)?[eE]\+?\d+\s*", v):
        ctx.flag(severity, f"'{v}' is in scientific notation; original digits are lost - request the value again")
    return v


@rule("pad", "Left-pad to a width: pad(8) -> 00001234")
def pad(v, ctx, width, char="0"):
    if is_blank(v):
        return v
    return str(v).rjust(int(width), str(char)[0])


@rule("strip_leading_zeros", "Remove leading zeros (00123 -> 123)")
def strip_leading_zeros(v, ctx):
    if not isinstance(v, str) or not v:
        return v
    s = v.lstrip("0")
    return s or "0"


def _parse_number(s: str, decimal: str = "auto") -> Optional[Decimal]:
    s = s.strip()
    neg = s.startswith("(") and s.endswith(")")
    s = re.sub(r"(?i)(rp\.?|idr|usd|sgd|eur|\$|€|£|¥)", "", s)
    s = re.sub(r"[^\d,.\-]", "", s)
    if not s or s in "-.,":
        return None
    if decimal == "auto":
        last_dot, last_comma = s.rfind("."), s.rfind(",")
        if last_dot >= 0 and last_comma >= 0:
            decimal = "." if last_dot > last_comma else ","
        elif last_comma >= 0:
            # 1,5  -> decimal ; 1,000 / 10,000,000 -> thousands
            decimal = "," if not re.fullmatch(r"-?\d{1,3}(,\d{3})+", s) else "."
        elif last_dot >= 0:
            decimal = "." if not re.fullmatch(r"-?\d{1,3}(\.\d{3})+", s) else ","
        else:
            decimal = "."
    thousands = "," if decimal == "." else "."
    s = s.replace(thousands, "").replace(decimal, ".")
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if neg else d


@rule("number", "Parse numbers like 'Rp 10.000.000', '1,234.50', '1.234,50'. decimal=auto|.|, ; decimals=n to round")
def number(v, ctx, decimal="auto", decimals=None, min=None, max=None):
    if is_blank(v):
        return v
    d = _parse_number(str(v), str(decimal))
    if d is None:
        ctx.error(f"'{v}' is not a number")
        return v
    if min is not None and d < Decimal(str(min)):
        ctx.warn(f"{d} is below minimum {min}")
    if max is not None and d > Decimal(str(max)):
        ctx.warn(f"{d} is above maximum {max}")
    if decimals is not None:
        d = round(d, int(decimals))
        return f"{d:.{int(decimals)}f}"
    s = format(d.normalize(), "f")
    return s


# =============================================================================== dates
_ID_MONTHS = {
    "januari": "january", "februari": "february", "pebruari": "february", "maret": "march", "mei": "may",
    "juni": "june", "juli": "july", "agustus": "august", "oktober": "october", "nopember": "november",
    "desember": "december", "agu": "aug", "agt": "aug", "ags": "aug", "okt": "oct", "des": "dec", "peb": "feb",
}
_NUMERIC_DMY = re.compile(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2}|\d{4})$")


def _translate_months(s: str) -> str:
    return re.sub(r"[A-Za-z]+", lambda m: _ID_MONTHS.get(m.group(0).lower(), m.group(0)), s)


def _infer_dayfirst(ctx) -> Optional[bool]:
    """Look at the whole column once: if any value has first part > 12 it is day-first, etc."""
    key = ("dayfirst", ctx.entity, ctx.field)
    if key in ctx.cache:
        return ctx.cache[key]
    first_big = second_big = False
    if ctx.column_values is not None:
        for raw in ctx.column_values:
            m = _NUMERIC_DMY.match(str(raw).strip())
            if m:
                a, b = int(m.group(1)), int(m.group(2))
                first_big |= a > 12
                second_big |= b > 12
    if first_big and not second_big:
        res = True
    elif second_big and not first_big:
        res = False
    elif first_big and second_big:
        res = None  # column is mixed -> per-value
        ctx.warn("Column mixes DD/MM and MM/DD dates - ambiguous values are read as DD/MM")
    else:
        res = None
    ctx.cache[key] = res
    return res


def parse_date(raw: str, dayfirst: Any = True, pivot: int = 30) -> tuple[Optional[dt.datetime], str]:
    """Return (datetime|None, note). note='ambiguous' when day/month could be swapped."""
    s = str(raw).strip()
    if not s:
        return None, ""
    # Excel serial number (e.g. 44927)
    if re.fullmatch(r"\d{5}(\.\d+)?", s):
        n = float(s)
        if 10000 < n < 80000:
            return dt.datetime(1899, 12, 30) + dt.timedelta(days=n), "excel serial"
    # YYYYMMDD
    if re.fullmatch(r"(19|20)\d{6}", s):
        try:
            return dt.datetime.strptime(s, "%Y%m%d"), ""
        except ValueError:
            pass
    # ISO / Y-first
    m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?", s)
    if m:
        try:
            return dt.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))), ""
        except ValueError:
            return None, "invalid"
    # numeric D/M/Y or M/D/Y
    m = _NUMERIC_DMY.match(s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000 if y <= pivot else 1900
        note = ""
        if a > 12 and b <= 12:
            d, mo = a, b
        elif b > 12 and a <= 12:
            d, mo = b, a
        else:
            df_ = True if dayfirst in (True, "auto", None) else bool(dayfirst)
            d, mo = (a, b) if df_ else (b, a)
            if a != b and a <= 12 and b <= 12:
                note = "ambiguous"
        try:
            return dt.datetime(y, mo, d), note
        except ValueError:
            return None, "invalid"
    # text months: 1 Januari 2023 / 01-Jan-23 / January 1, 2023 / Jan 2023
    t = _translate_months(s).replace(",", " ")
    t = re.sub(r"\s+", " ", t).strip()
    for fmt in ("%d %B %Y", "%d %b %Y", "%d-%b-%Y", "%d-%b-%y", "%d %b %y", "%B %d %Y", "%b %d %Y",
                "%d-%B-%Y", "%d/%b/%Y", "%d.%b.%Y"):
        try:
            return dt.datetime.strptime(t, fmt), ""
        except ValueError:
            continue
    return None, "unparsed"


@rule("date", "Parse many date formats (ISO, DD/MM/YYYY, Excel serial, '1 Januari 2023', 2-digit years) "
              "and output in out= (default Settings.date_format). dayfirst=auto|true|false")
def date(v, ctx, out=None, dayfirst="auto", pivot=30, min="1900-01-01", max="2100-12-31"):
    if is_blank(v):
        return v
    df_ = _infer_dayfirst(ctx) if str(dayfirst).lower() == "auto" else truthy(dayfirst)
    if df_ is None:
        df_ = True  # Indonesian default
    d, note = parse_date(str(v), df_, int(pivot))
    if d is None:
        ctx.error(f"Cannot read date '{v}'")
        return v
    if note == "ambiguous" and str(dayfirst).lower() == "auto" and _infer_dayfirst(ctx) is None:
        ctx.info(f"'{v}' is ambiguous (day/month); read as {'DD/MM' if df_ else 'MM/DD'}")
    lo, hi = dt.datetime.fromisoformat(str(min)), dt.datetime.fromisoformat(str(max))
    if not lo <= d <= hi:
        ctx.error(f"Date {d.date()} outside allowed range {min}..{max}")
    fmt = out or ctx.settings.get("date_format", "%m/%d/%Y")
    return d.strftime(str(fmt))


# =============================================================================== contact data
@rule("phone", "Normalise phone numbers. country=62; format=e164 (+628123...), plus (+62 812...), local (0812...), digits")
def phone(v, ctx, country=None, format="e164", min_digits=8, max_digits=15):
    if is_blank(v):
        return v
    cc = str(country or ctx.settings.get("country_code", "62")).lstrip("+")
    s = str(v).strip()
    s = re.split(r"(?i)\s*(ext|x|ext\.)\s*\d+$", s)[0]  # drop extensions
    plus = s.startswith("+")
    d = re.sub(r"\D", "", s)
    if not d:
        ctx.error(f"'{v}' has no digits")
        return v
    if d.startswith("00"):
        d = d[2:]
    elif plus:
        pass
    elif d.startswith(cc):
        pass
    elif d.startswith("0"):
        d = cc + d[1:]
    elif cc == "62" and d.startswith("8"):  # Indonesian mobile without the 0
        d = cc + d
    else:
        d = cc + d
    if not (int(min_digits) <= len(d) <= int(max_digits)):
        ctx.warn(f"Phone '{v}' has an unusual length ({len(d)} digits)")
    local = d[len(cc):] if d.startswith(cc) else d
    return {"e164": f"+{d}", "plus": f"+{cc} {local}", "local": f"0{local}", "digits": d}.get(str(format), f"+{d}")


_EMAIL = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


@rule("email", "Lower-case, remove spaces/mailto:, validate format")
def email(v, ctx, severity="ERROR"):
    if is_blank(v):
        return v
    s = re.sub(r"(?i)^mailto:", "", str(v)).strip().lower().replace(" ", "")
    s = s.rstrip(".;,")
    if not _EMAIL.match(s) or ".." in s:
        ctx.flag(severity, f"Invalid email '{v}'")
    return s


# =============================================================================== Indonesian IDs
@rule("nik", "Validate Indonesian NIK (16 digits). Optional cross-check with birth date and gender fields")
def nik(v, ctx, dob_field=None, gender_field=None, female_value="F", severity="ERROR"):
    if is_blank(v):
        return v
    s = str(v).strip()
    if re.fullmatch(r"\d+(\.\d+)?[eE]\+?\d+", s):
        ctx.flag(severity, f"NIK '{s}' is in scientific notation - digits were lost in Excel")
        return s
    s = re.sub(r"\D", "", s)
    if len(s) != 16:
        ctx.flag(severity, f"NIK must be 16 digits, got {len(s)}")
        return s
    dd, mm, yy = int(s[6:8]), int(s[8:10]), s[10:12]
    female = dd > 40
    if female:
        dd -= 40
    if not (1 <= dd <= 31 and 1 <= mm <= 12):
        ctx.warn("NIK birth-date part (digits 7-12) is not a valid date")
    if dob_field and ctx.row.get(dob_field):
        d, _ = parse_date(ctx.row[dob_field], True)
        if d and (d.day, d.month, d.strftime("%y")) != (dd, mm, yy):
            ctx.warn(f"NIK birth date {dd:02d}{mm:02d}{yy} does not match {dob_field}={ctx.row[dob_field]}")
    if gender_field and ctx.row.get(gender_field):
        is_f = str(ctx.row[gender_field]).upper() == str(female_value).upper()
        if is_f != female:
            ctx.warn(f"NIK gender digit does not match {gender_field}={ctx.row[gender_field]}")
    return s


@rule("npwp", "Validate Indonesian tax number NPWP (15 digits old / 16 digits new). format=digits|dotted")
def npwp(v, ctx, format="digits", severity="WARNING"):
    if is_blank(v):
        return v
    s = re.sub(r"\D", "", str(v))
    if len(s) not in (15, 16):
        ctx.flag(severity, f"NPWP should be 15 or 16 digits, got {len(s)}")
        return s
    if format == "dotted" and len(s) == 15:
        return f"{s[0:2]}.{s[2:5]}.{s[5:8]}.{s[8]}-{s[9:12]}.{s[12:15]}"
    return s


# =============================================================================== names
_PREFIX_TITLES = {"dr", "drs", "dra", "ir", "h", "hj", "prof", "mr", "mrs", "ms", "miss", "bapak", "bpk",
                  "ibu", "sdr", "sdri", "kh", "tn", "ny", "nn"}


@rule("strip_titles", "Remove name titles: 'Dr. Ir. H. Budi Santoso, S.E., M.M.' -> 'Budi Santoso'")
def strip_titles(v, ctx):
    if not isinstance(v, str) or not v:
        return v
    s = v.split(",")[0]  # Indonesian academic titles come after a comma
    words = s.split()
    while words and words[0].lower().rstrip(".") in _PREFIX_TITLES:
        words.pop(0)
    return " ".join(words) if words else v


@rule("name_part", "Split full name: part=first|middle|last|first_and_middle. "
                   "mononym=duplicate|blank|<text> controls single-word names (common in Indonesia)")
def name_part(v, ctx, part="first", mononym="duplicate"):
    if is_blank(v):
        return v
    words = strip_titles(str(v), ctx).split()
    if len(words) == 1:
        if part == "first" or part == "first_and_middle":
            return words[0]
        if part == "middle":
            return ""
        if part == "last":
            ctx.info(f"Single-word name '{words[0]}' - last name set by mononym={mononym}")
            if mononym == "duplicate":
                return words[0]
            if mononym == "blank":
                return ""
            return str(mononym)
    if part == "first":
        return words[0]
    if part == "last":
        return words[-1]
    if part == "middle":
        return " ".join(words[1:-1])
    if part == "first_and_middle":
        return " ".join(words[:-1])
    raise ValueError(f"part must be first|middle|last|first_and_middle, got {part}")


# =============================================================================== value mapping & lookup
def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s)).strip().lower()


@rule("map", "Translate using a ValueMaps table: map(gender). strict=true flags unmapped values; "
             "'*' as source_value is a catch-all")
def map_(v, ctx, name, strict=True, keep_unmapped=True):
    if is_blank(v):
        return v
    table = ctx.value_maps.get(str(name).lower())
    if table is None:
        ctx.error(f"Value map '{name}' does not exist in ValueMaps sheet")
        return v
    key = _norm(v)
    if key in table:
        return table[key]
    if key.isdigit():  # SAP codes: '5' and '05' are the same code
        for k, target in table.items():
            if k.isdigit() and k.lstrip("0") == key.lstrip("0"):
                return target
    for pattern, target in table.items():  # wildcard support e.g. 'staff*'
        if any(ch in pattern for ch in "*?[") and pattern != "*" and fnmatch.fnmatch(key, pattern):
            return target
    if "*" in table:
        return table["*"]
    if truthy(strict):
        hint = ""
        try:
            from rapidfuzz import process
            best = process.extractOne(key, list(table.keys()))
            if best and best[1] >= 75:
                hint = f" (did you mean '{best[0]}'?)"
        except ImportError:
            pass
        ctx.error(f"'{v}' has no mapping in value map '{name}'{hint}")
    return v if truthy(keep_unmapped) else ""


@rule("lookup", "Find a value in another source table: lookup('*salary*', 'NIP', 'Gaji Pokok'). "
                "The current value is the key")
def lookup(v, ctx, table, match_column, return_column, not_found="ERROR"):
    if is_blank(v):
        return v
    ck = ("lookup", table, match_column, return_column)
    if ck not in ctx.cache:
        idx = {}
        for name, t in ctx.tables.items():
            if fnmatch.fnmatch(name.lower(), str(table).lower()):
                cols = {c.lower(): c for c in t.df.columns}
                mc, rc = cols.get(str(match_column).lower()), cols.get(str(return_column).lower())
                if mc and rc:
                    for k, val in zip(t.df[mc], t.df[rc]):
                        idx.setdefault(_norm(k), val)
        ctx.cache[ck] = idx
    idx = ctx.cache[ck]
    k = _norm(v)
    if k not in idx:
        if not_found:
            ctx.flag(str(not_found), f"'{v}' not found in {table}.{match_column}")
        return ""
    return idx[k]


@rule("upper_code", "Make a code: trim, upper case, spaces -> _, drop other symbols")
def upper_code(v, ctx, sep="_"):
    if is_blank(v):
        return v
    s = re.sub(r"\s+", str(sep), str(v).strip().upper())
    return re.sub(rf"[^A-Z0-9{re.escape(str(sep))}\-]", "", s)
