"""Reader registry.

Add a new format later with:

    from sfmig.readers import register_reader
    @register_reader(".abc")
    def read_abc(path, options) -> list[SourceTable]: ...

Anything without a registered reader is treated as a binary media file (Base64 text).
"""
from __future__ import annotations

import fnmatch
import logging
import os
import shutil
import tempfile
import zipfile
from typing import Callable, Dict, Iterable, List, Tuple

import pandas as pd

from ..media import encode_file
from ..models import SourceTable

log = logging.getLogger("sfmig.readers")

Reader = Callable[[str, dict], List[SourceTable]]
_REGISTRY: Dict[str, Reader] = {}

MEDIA_TABLE = "__media__"
SKIP_PATTERNS = ["~$*", ".~lock*", ".DS_Store", "Thumbs.db", "desktop.ini", "._*"]


def register_reader(*exts: str):
    def deco(fn: Reader) -> Reader:
        for e in exts:
            _REGISTRY[e.lower()] = fn
        return fn
    return deco


def supported_extensions() -> List[str]:
    return sorted(_REGISTRY)


def _register_builtins() -> None:
    from . import documents, tabular
    register_reader(".xlsx", ".xlsm")(tabular.read_xlsx)
    register_reader(".xls", ".ods", ".xlsb")(tabular.read_pandas_excel)
    register_reader(".csv", ".tsv", ".txt", ".dat", ".psv")(tabular.read_delimited)
    register_reader(".json", ".jsonl")(tabular.read_json)
    register_reader(".xml")(tabular.read_xml)
    register_reader(".parquet")(tabular.read_parquet)
    register_reader(".pdf")(documents.read_pdf)
    register_reader(".docx")(documents.read_docx)


_register_builtins()


def expand_paths(paths: Iterable[str], recursive: bool = True) -> List[str]:
    """Files and folders -> flat list of files (skips Office lock files and OS junk)."""
    out: List[str] = []
    for p in paths:
        p = os.path.abspath(os.path.expanduser(p))
        if os.path.isdir(p):
            for root, dirs, files in os.walk(p):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for f in sorted(files):
                    if not any(fnmatch.fnmatch(f, s) for s in SKIP_PATTERNS):
                        out.append(os.path.join(root, f))
                if not recursive:
                    break
        elif os.path.isfile(p):
            if not any(fnmatch.fnmatch(os.path.basename(p), s) for s in SKIP_PATTERNS):
                out.append(p)
        else:
            log.warning("Path not found: %s", p)
    return out


def _safe_extract(zpath: str, dest: str) -> None:
    with zipfile.ZipFile(zpath) as z:
        for m in z.infolist():
            target = os.path.realpath(os.path.join(dest, m.filename))
            if not target.startswith(os.path.realpath(dest) + os.sep) and target != os.path.realpath(dest):
                raise ValueError(f"Unsafe path in zip: {m.filename}")  # zip-slip protection
        z.extractall(dest)


def read_file(path: str, options: dict) -> Tuple[List[SourceTable], List[dict], List[dict]]:
    """Read one file. Returns (tables, media_records, errors)."""
    ext = os.path.splitext(path)[1].lower()
    tables, media, errors = [], [], []
    try:
        if ext == ".zip":
            tmp = tempfile.mkdtemp(prefix="sfmig_zip_")
            try:
                _safe_extract(path, tmp)
                t, m, e = read_paths(expand_paths([tmp]), options)
                prefix = os.path.basename(path)
                for tb in t:  # keep zip name in lineage
                    rel = os.path.relpath(tb.path, tmp)
                    tb.name = f"{prefix}/{tb.name}"
                    tb.df["_source_file"] = f"{path}!{rel}"
                    tb.path = f"{path}!{rel}"
                for r in m:
                    r["relative_path"] = f"{path}!{os.path.relpath(r['relative_path'], tmp)}"
                tables, media, errors = t, m, e
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        elif ext in _REGISTRY:
            tables = _REGISTRY[ext](path, options)
        else:
            media.append(encode_file(path, options))
    except Exception as exc:  # never stop the whole batch because of one bad file
        log.exception("Failed reading %s", path)
        errors.append({"file": path, "error": f"{type(exc).__name__}: {exc}"})
    return tables, media, errors


def read_paths(paths: List[str], options: dict | None = None):
    """Read many files. Returns (tables, media_records, errors)."""
    options = options or {}
    all_t, all_m, all_e = [], [], []
    for p in paths:
        log.info("Reading %s", p)
        t, m, e = read_file(p, options)
        all_t += t
        all_m += m
        all_e += e
    # make table names unique
    seen: Dict[str, int] = {}
    for t in all_t:
        n = seen.get(t.name, 0)
        if n:
            t.name = f"{t.name}#{n + 1}"
        seen[t.name.split('#')[0]] = n + 1
    return all_t, all_m, all_e


def media_table(records: List[dict]) -> SourceTable:
    """All media files as one table (without the heavy base64 column) so they can be profiled/mapped."""
    cols = [k for k in (records[0].keys() if records else []) if k != "base64"]
    df = pd.DataFrame([{k: str(r.get(k, "")) for k in cols} for r in records], dtype=str)
    if not df.empty:
        df["_source_file"] = df["relative_path"]
        df["_source_sheet"] = ""
        df["_source_row"] = 1
    return SourceTable(MEDIA_TABLE, "", "", "media", df, {"warnings": [], "rows": len(df)})
