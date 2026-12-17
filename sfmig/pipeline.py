"""High-level operations used by the CLI (and usable from Python / notebooks)."""
from __future__ import annotations

import datetime as dt
import logging
import os
from typing import Dict, List, Optional

import pandas as pd

from . import cleaner, exporter, validator
from .mapping import build_skeleton, load_mapping
from .media import write_media_workbook
from .profiler import profile_tables
from .readers import expand_paths, media_table, read_paths
from .reports import file_manifest, write_profile_report, write_run_report
from .rules import load_custom_rules

log = logging.getLogger("sfmig")


def setup_logging(out_dir: str, verbose: bool = False) -> str:
    os.makedirs(out_dir, exist_ok=True)
    log_path = os.path.join(out_dir, "sfmig.log")
    root = logging.getLogger()
    for h in list(root.handlers):  # only replace handlers we added before (keeps UI log capture)
        if getattr(h, "_sfmig", False):
            root.removeHandler(h)
            h.close()
    root.setLevel(logging.DEBUG)
    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    fh.setLevel(logging.DEBUG)
    sh = logging.StreamHandler()
    sh.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    sh.setLevel(logging.DEBUG if verbose else logging.INFO)
    fh._sfmig = sh._sfmig = True
    root.addHandler(fh)
    root.addHandler(sh)
    return log_path


def run_folder(base: str, prefix: str) -> str:
    d = os.path.join(base, f"{prefix}_{dt.datetime.now():%Y%m%d_%H%M%S}")
    os.makedirs(d, exist_ok=True)
    return d


def load_sources(paths: List[str], options: dict):
    files = expand_paths(paths)
    if not files:
        raise SystemExit("No input files found.")
    log.info("%d file(s) to read", len(files))
    tables, media, errors = read_paths(files, options)
    if media:
        tables.append(media_table(media))
    for e in errors:
        log.error("Could not read %s: %s", e["file"], e["error"])
    return files, tables, media, errors


def profile(paths: List[str], out_dir: str, options: Optional[dict] = None) -> Dict[str, str]:
    options = options or {}
    files, tables, media, errors = load_sources(paths, options)
    overview, cols = profile_tables(tables)
    out = {"profile": write_profile_report(os.path.join(out_dir, "profile_report.xlsx"), overview, cols,
                                           errors, file_manifest(files))}
    if media:
        out["media"] = write_media_workbook(media, os.path.join(out_dir, "media_base64.xlsx"))
    if options.get("dump_tables"):
        out["tables"] = dump_tables(tables, os.path.join(out_dir, "combined_source.xlsx"))
    return out


def dump_tables(tables, path: str) -> str:
    """All source tables in ONE workbook (one sheet per table) - 'read them all' in one place."""
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        index = []
        for i, t in enumerate(tables, start=1):
            sheet = f"T{i:03d}"
            index.append({"sheet": sheet, "table": t.name, "kind": t.kind, "rows": len(t.df)})
            df = t.df
            if len(df) > 1_048_575:
                df = df.head(1_048_575)
            # Excel cell limit protection
            df = df.map(lambda v: v[:32_000] if isinstance(v, str) and len(v) > 32_000 else v)
            df.to_excel(xw, sheet_name=sheet, index=False)
        pd.DataFrame(index).to_excel(xw, sheet_name="INDEX", index=False)
    return path


def init_from_templates(paths: List[str], template_dir: str, out_path: str,
                        template_dir_setting: Optional[str] = None, options: Optional[dict] = None) -> str:
    """Mapping workbook generated from the client's SF templates + SAP ECC sources (preset 'ecc')."""
    from .presets.ecc import build_from_templates
    _, tables, _, _ = load_sources(list(paths) + [template_dir], options or {})
    return build_from_templates(tables, template_dir, out_path, template_dir_setting)


def compare_done(done_path: str, output_path: str, out_xlsx: str, key: Optional[str] = None) -> dict:
    from .compare import write_compare_report
    return write_compare_report(done_path, output_path, out_xlsx, key)


def init_mapping(paths: List[str], out_path: str, options: Optional[dict] = None,
                 entities: Optional[List[str]] = None) -> str:
    _, tables, _, _ = load_sources(paths, options or {})
    return build_skeleton(tables, out_path, entities)


def cascade_rejections(results, issues, parent: str):
    """A user rejected in the parent entity (e.g. BasicImport) would make every other import for that
    user fail in SF - reject those rows too, with a clear reason."""
    from .models import Issue, SEVERITY_ERROR
    from .cleaner import ROW_ID
    p = results.get(parent or "")
    if p is None or not p.entity.key_field or p.df.empty:
        return []
    bad_rids = {int(i.row_id) for i in issues if i.entity == parent and i.severity == SEVERITY_ERROR
                and i.row_id is not None}
    kf = p.entity.key_field
    bad_keys = set(p.df.loc[p.df[ROW_ID].astype(int).isin(bad_rids), kf].astype(str))
    out = []
    for name, r in results.items():
        if name == parent or not r.entity.key_field or r.entity.key_field not in r.df.columns:
            continue
        for row in r.df[r.df[r.entity.key_field].astype(str).isin(bad_keys)].to_dict("records"):
            out.append(Issue(SEVERITY_ERROR, name, r.entity.key_field,
                             f"User rejected in {parent} - row held back to keep imports consistent",
                             value=row[r.entity.key_field], key=row[r.entity.key_field],
                             source_file=row["_source_file"], source_sheet=row["_source_sheet"],
                             source_row=row["_source_row"], rule="cascade", row_id=row[ROW_ID]))
    return out


def coverage_report(results, issues):
    """Per employee entity: who from the population is missing, who is extra, who was held back."""
    from .cleaner import ROW_ID
    from .models import SEVERITY_ERROR
    rows, detail = [], []
    for name, r in results.items():
        pop = getattr(r, "population", None)
        if not pop or not r.entity.population or r.df.empty or r.entity.key_field not in r.df.columns:
            continue
        bad = {int(i.row_id) for i in issues if i.entity == name and i.severity == SEVERITY_ERROR and i.row_id is not None}
        keys = r.df[r.entity.key_field].astype(str).str.strip()
        held = set(keys[r.df[ROW_ID].astype(int).isin(bad)])
        present = set(keys)
        expected = pop.keys
        missing = sorted(expected - present)
        extra = sorted(present - expected)
        rows.append({"entity": name, "population": len(expected), "in_output": len(present & expected),
                     "held_back_with_errors": len(held & expected), "missing": len(missing), "not_in_population": len(extra),
                     "coverage_%": round(100 * len((present & expected) - held) / max(1, len(expected)), 1),
                     "missing_sample": ", ".join(missing[:15])})
        detail += [{"entity": name, "key": k, "status": pop.status(k), "problem": "missing from this entity"} for k in missing]
        detail += [{"entity": name, "key": k, "status": "", "problem": "not in the population"} for k in extra]
    return pd.DataFrame(rows), pd.DataFrame(detail, columns=["entity", "key", "status", "problem"])


def make_load_pack(out_dir, cfg, results, exports, summary, decisions) -> str:
    """One zip with the load files numbered in load order + a pre-load checklist."""
    import zipfile
    order = {e.name: (e.load_order or "Z", i) for i, e in enumerate(cfg.entities)}
    items = []
    for res, ex in zip(results.values(), exports):
        for f in ex.get("output_files", []):
            if not f.endswith("_REJECTED.csv"):
                items.append((order.get(res.entity.name, ("Z", 999)), res.entity.name, f))
    items.sort()
    path = os.path.join(out_dir, "load_pack.zip")
    lines = ["SF MIGRATION LOAD PACK", "=" * 60, "Load the files in this order. Foundation objects (F) before employees (E).", ""]
    by_name = {s["entity"]: s for s in summary}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n, (_, ent, f) in enumerate(items, start=1):
            arc = f"{n:02d}_{os.path.basename(f)}"
            z.write(f, arc)
            s = by_name.get(ent, {})
            lines.append(f"[ ] {arc:60} rows={s.get('rows_written', '')}  held back={s.get('rows_rejected', '')}  "
                         f"errors={s.get('errors', '')}  ready={s.get('ready_to_load', '')}")
        if decisions is not None and not decisions.empty:
            st = next((c for c in decisions.columns if c.lower() == "status"), None)
            open_d = decisions[decisions[st].astype(str).str.upper().str.startswith("PENDING")] if st else decisions
            if len(open_d):
                lines += ["", "OPEN DECISIONS (resolve before the production load):"]
                lines += ["  - " + " | ".join(str(v) for v in r.values() if str(v).strip()) for r in open_d.to_dict("records")]
        lines += ["", "Full details: run_report.xlsx (Summary, Coverage, DataIssueLog)."]
        z.writestr("00_CHECKLIST.txt", "\r\n".join(lines))
    return path


def run(paths: List[str], mapping_path: str, out_base: Optional[str] = None,
        options: Optional[dict] = None) -> Dict[str, str]:
    cfg = load_mapping(mapping_path)
    out_dir = run_folder(out_base or cfg.resolve(cfg.settings.get("output_dir", "output")), "run")
    setup_logging(out_dir)
    log.info("Run folder: %s", out_dir)

    opts = {"overrides": cfg.reader_overrides,
            "max_media_mb": float(cfg.settings.get("max_media_mb", 25) or 25),
            "media_key_regex": cfg.settings.get("media_key_regex") or None,
            "image_max_px": cfg.settings.get("image_max_px") or None,
            "ocr": str(cfg.settings.get("ocr", "")).lower() in ("true", "y", "yes", "1"),
            **(options or {})}
    files, tables, media, read_errors = load_sources(paths, opts)
    table_map = {t.name: t for t in tables}

    results = cleaner.build_all(cfg, table_map)
    issues = [i for r in results.values() for i in r.issues]
    issues += validator.run_checks(results, cfg)

    issues += cascade_rejections(results, issues, cfg.settings.get("cascade_parent", ""))

    load_dir = os.path.join(out_dir, "sf_load_files")
    exports = []
    for res in results.values():
        exports.append(exporter.export_entity(res, cfg, issues, load_dir))

    out = {"run_dir": out_dir}
    if media:
        out["media"] = write_media_workbook(media, os.path.join(out_dir, "media_base64.xlsx"))

    sev = pd.DataFrame([i.as_dict() for i in issues])
    summary = []
    for res, ex in zip(results.values(), exports):
        e_issues = sev[sev["entity"] == res.entity.name] if not sev.empty else sev
        cnt = lambda s: int((e_issues["severity"] == s).sum()) if not e_issues.empty else 0
        summary.append({
            "entity": res.entity.name, "source_tables": ", ".join(res.source_tables),
            "source_rows": res.source_rows, "duplicates_removed": res.duplicates_removed,
            "rows_written": ex["rows_written"], "rows_rejected": ex["rows_rejected"],
            "errors": cnt("ERROR"), "warnings": cnt("WARNING"), "info": cnt("INFO"),
            "template": ex["template"], "files": "\n".join(os.path.basename(f) for f in ex["output_files"]),
            "ready_to_load": "YES" if cnt("ERROR") == 0 and ex["rows_written"] else "NO",
        })
    changes = pd.DataFrame([c.as_dict() for c in (ch for r in results.values() for ch in r.changes)])
    overview, _ = profile_tables(tables)
    coverage, coverage_missing = coverage_report(results, issues)
    decisions = pd.DataFrame(cfg.decisions)
    out["load_pack"] = make_load_pack(out_dir, cfg, results, exports, summary, decisions)
    out["report"] = write_run_report(os.path.join(out_dir, "run_report.xlsx"), pd.DataFrame(summary), sev,
                                     changes, read_errors, file_manifest(files), overview,
                                     int(cfg.settings.get("max_change_rows_in_excel", 200000) or 200000),
                                     coverage, coverage_missing, decisions)
    out["load_dir"] = load_dir
    for s in summary:
        log.info("%-22s written=%-6s rejected=%-6s errors=%-6s warnings=%-6s ready=%s", s["entity"],
                 s["rows_written"], s["rows_rejected"], s["errors"], s["warnings"], s["ready_to_load"])
    return out
