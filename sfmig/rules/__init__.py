"""Cleaning-rule engine.

A rule is a small function that takes ONE value and returns the cleaned value:

    from sfmig.rules import rule

    @rule("my_rule", help="What it does")
    def my_rule(value, ctx, param1="x"):
        if something_wrong:
            ctx.flag("WARNING", "explain the problem")
        return new_value

Rules are chained in the mapping workbook (FieldMap.rules column) with pipes:

    trim | date(dayfirst=auto) | default(01/01/1900)

Arguments: positional or key=value; quote values that contain , | ( ) e.g. regex("^\\d{3}$").
Drop your own rule files into the custom_rules/ folder - they are loaded automatically.
"""
from __future__ import annotations

import importlib.util
import inspect
import logging
import os
import re
from dataclasses import dataclass, field as dc_field
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..models import SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING

log = logging.getLogger("sfmig.rules")

RuleFn = Callable[..., Any]
_RULES: Dict[str, Tuple[RuleFn, str]] = {}


def rule(name: str, help: str = ""):
    def deco(fn: RuleFn) -> RuleFn:
        _RULES[name.lower()] = (fn, help or (fn.__doc__ or "").strip())
        return fn
    return deco


def get_rule(name: str) -> RuleFn:
    try:
        return _RULES[name.lower()][0]
    except KeyError:
        raise KeyError(f"Unknown rule '{name}'. Available: {', '.join(sorted(_RULES))}") from None


def list_rules() -> List[dict]:
    out = []
    for n, (fn, h) in sorted(_RULES.items()):
        sig = inspect.signature(fn)
        params = [p for p in list(sig.parameters.values())[2:]]
        out.append({"rule": n,
                    "parameters": ", ".join(f"{p.name}={p.default!r}" if p.default is not inspect._empty
                                            else p.name for p in params),
                    "description": h})
    return out


@dataclass
class RuleContext:
    entity: str = ""
    field: str = ""
    source: Dict[str, Any] = dc_field(default_factory=dict)   # the source row
    row: Dict[str, Any] = dc_field(default_factory=dict)      # target values computed so far
    settings: Dict[str, Any] = dc_field(default_factory=dict)
    value_maps: Dict[str, Dict[str, str]] = dc_field(default_factory=dict)
    tables: Dict[str, Any] = dc_field(default_factory=dict)   # all SourceTables by name (for lookup)
    column_values: Any = None                              # all raw values of this field (for column-level inference)
    cache: Dict[Any, Any] = dc_field(default_factory=dict)    # shared per run
    issues: List[Tuple[str, str, str]] = dc_field(default_factory=list)  # (severity, message, rule)
    current_rule: str = ""
    extras: Dict[str, Any] = dc_field(default_factory=dict)  # run-wide helpers: org tree, population...

    def flag(self, severity: str, message: str) -> None:
        self.issues.append((severity.upper(), message, self.current_rule))

    def error(self, message: str) -> None:
        self.flag(SEVERITY_ERROR, message)

    def warn(self, message: str) -> None:
        self.flag(SEVERITY_WARNING, message)

    def info(self, message: str) -> None:
        self.flag(SEVERITY_INFO, message)


# ----------------------------------------------------------------------------- parsing "a | b(x, y=1)"
def _split_top(s: str, sep: str) -> List[str]:
    parts, buf, depth, quote = [], [], 0, None
    i = 0
    while i < len(s):
        ch = s[i]
        if quote:
            if ch == "\\" and i + 1 < len(s):
                buf.append(s[i:i + 2]); i += 2; continue
            if ch == quote:
                quote = None
            buf.append(ch)
        elif ch in "\"'":
            quote = ch; buf.append(ch)
        elif ch == "(":
            depth += 1; buf.append(ch)
        elif ch == ")":
            depth -= 1; buf.append(ch)
        elif ch == sep and depth == 0:
            parts.append("".join(buf)); buf = []
        else:
            buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


def _coerce(v: str) -> Any:
    """Arguments stay TEXT (so default(00123) keeps its zeros). Only quotes are removed and
    none/null become None. Rules convert to int/bool themselves (see builtin.truthy)."""
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1].replace("\\" + v[0], v[0])
    if v.lower() in ("none", "null"):
        return None
    return v


def parse_chain(spec: str) -> List[Tuple[str, list, dict]]:
    """'trim | date(dayfirst=auto, out="%d/%m/%Y")' -> [('trim',[],{}), ('date',[],{...})]"""
    chain = []
    if not spec or not str(spec).strip():
        return chain
    for part in _split_top(str(spec), "|"):
        m = re.fullmatch(r"([A-Za-z_][\w]*)\s*(?:\((.*)\))?", part, flags=re.S)
        if not m:
            raise ValueError(f"Cannot parse rule '{part}'")
        name, argstr = m.group(1), m.group(2)
        args, kwargs = [], {}
        if argstr and argstr.strip():
            for a in _split_top(argstr, ","):
                km = re.match(r"^([A-Za-z_]\w*)\s*=\s*(.*)$", a, flags=re.S)
                if km and not a.lstrip().startswith(("'", '"')):
                    kwargs[km.group(1)] = _coerce(km.group(2))
                else:
                    args.append(_coerce(a))
        get_rule(name)  # validate early
        chain.append((name, args, kwargs))
    return chain


def apply_chain(value: Any, chain, ctx: RuleContext) -> Any:
    for name, args, kwargs in chain:
        ctx.current_rule = name
        try:
            value = get_rule(name)(value, ctx, *args, **kwargs)
        except Exception as e:
            ctx.error(f"Rule '{name}' crashed: {type(e).__name__}: {e}")
    ctx.current_rule = ""
    return value


_LOADED_FILES: set = set()


def load_custom_rules(folder: Optional[str]) -> List[str]:
    loaded = []
    if not folder or not os.path.isdir(folder):
        return loaded
    for f in sorted(os.listdir(folder)):
        if f.endswith(".py") and not f.startswith("_"):
            path = os.path.abspath(os.path.join(folder, f))
            if path in _LOADED_FILES:
                continue
            _LOADED_FILES.add(path)
            spec = importlib.util.spec_from_file_location(f"sfmig_custom_{f[:-3]}", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # type: ignore[union-attr]
            loaded.append(path)
            log.info("Loaded custom rules from %s", path)
    return loaded


# register built-in rules
from . import builtin  # noqa: E402,F401
from . import sap_rules  # noqa: E402,F401
