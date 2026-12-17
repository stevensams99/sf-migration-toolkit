"""Local web UI for sfmig.

Runs a small web server on this computer only (127.0.0.1) and opens the browser.
No data leaves the computer. Standard library only - nothing extra to install.

    python -m sfmig.webapp          (or double-click "Start SF Migration.bat")
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid
import webbrowser
import zipfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, Optional
from urllib.parse import parse_qs, quote, urlparse

from .. import __version__

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
APP_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if getattr(sys, "frozen", False):  # PyInstaller exe
    APP_ROOT = os.path.dirname(sys.executable)
    STATIC = os.path.join(getattr(sys, "_MEIPASS", APP_ROOT), "sfmig", "webapp", "static")
WORK_ROOT = os.environ.get("SFMIG_HOME") or os.path.join(APP_ROOT, "workspace")
SAMPLES = os.path.join(APP_ROOT, "samples")

log = logging.getLogger("sfmig.web")
_SAFE = re.compile(r"[^\w .()\-]+")


# ----------------------------------------------------------------------------- projects / paths
def _safe_name(s: str) -> str:
    s = _SAFE.sub("_", s or "").strip(" .")
    return s[:80] or "project"


def project_dir(name: str) -> str:
    d = os.path.join(WORK_ROOT, _safe_name(name))
    for sub in ("input", "templates", "mapping", "output"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    return d


def inside(base: str, rel: str) -> str:
    """Join and refuse anything that escapes `base` (path traversal protection)."""
    p = os.path.realpath(os.path.join(base, rel))
    if p != os.path.realpath(base) and not p.startswith(os.path.realpath(base) + os.sep):
        raise PermissionError("Path outside project")
    return p


def _clean_rel(rel: str) -> str:
    parts = [p for p in re.split(r"[\\/]+", rel or "") if p not in ("", ".", "..")]
    return os.path.join(*[_SAFE.sub("_", p) for p in parts]) if parts else "file"


def list_files(base: str) -> list:
    out = []
    for root, _, files in os.walk(base):
        for f in sorted(files):
            p = os.path.join(root, f)
            out.append({"path": os.path.relpath(p, base).replace("\\", "/"), "size": os.path.getsize(p),
                        "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(p)))})
    return sorted(out, key=lambda x: x["path"].lower())


def active_mapping(pdir: str) -> Optional[str]:
    mdir = os.path.join(pdir, "mapping")
    for name in ("mapping.xlsx", "mapping_starter.xlsx"):
        if os.path.exists(os.path.join(mdir, name)):
            return os.path.join(mdir, name)
    return None


# ----------------------------------------------------------------------------- background jobs
class _Capture(logging.Handler):
    def __init__(self, job):
        super().__init__(logging.INFO)
        self.job = job
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record):
        try:
            self.job["log"].append(self.format(record))
        except Exception:
            pass


JOBS: Dict[str, dict] = {}
_JOB_LOCK = threading.Lock()


def start_job(kind: str, fn) -> dict:
    if not _JOB_LOCK.acquire(blocking=False):
        raise RuntimeError("Another task is still running - please wait for it to finish")
    job = {"id": uuid.uuid4().hex[:10], "kind": kind, "status": "running", "log": [], "result": None,
           "error": None, "started": time.time()}
    JOBS[job["id"]] = job

    def worker():
        h = _Capture(job)
        root = logging.getLogger()
        root.addHandler(h)
        if root.level > logging.INFO or root.level == logging.NOTSET:
            root.setLevel(logging.INFO)
        try:
            job["result"] = fn()
            job["status"] = "done"
        except BaseException as e:  # noqa: BLE001 - report everything to the UI
            job["status"] = "error"
            job["error"] = f"{type(e).__name__}: {e}"
            job["log"].append(traceback.format_exc())
        finally:
            root.removeHandler(h)
            job["seconds"] = round(time.time() - job["started"], 1)
            _JOB_LOCK.release()

    threading.Thread(target=worker, daemon=True).start()
    return job


# ----------------------------------------------------------------------------- task implementations
def _rel(pdir: str, p: str) -> str:
    return os.path.relpath(p, pdir).replace("\\", "/")


def task_profile(pdir: str, opts: dict) -> dict:
    import pandas as pd
    from ..pipeline import profile, run_folder
    out = run_folder(os.path.join(pdir, "output"), "profile")
    res = profile([os.path.join(pdir, "input")], out,
                  {"dump_tables": True, "media_key_regex": r"^(\d+)", "ocr": bool(opts.get("ocr")),
                   "max_media_mb": float(opts.get("max_media_mb") or 25)})
    x = pd.read_excel(res["profile"], sheet_name=None, dtype=str, keep_default_na=False)
    tables = x["Tables"][["table", "kind", "rows", "columns", "header_row", "exact_duplicate_rows",
                          "warnings"]].to_dict("records")
    flags = x["Flags"][["table", "column", "guessed_type", "blank_%", "flags", "samples"]].to_dict("records") \
        if not x["Flags"].empty else []
    return {"files": {k: _rel(pdir, v) for k, v in res.items()}, "tables": tables, "flags": flags,
            "read_errors": x["ReadErrors"].to_dict("records")}


def task_init_mapping(pdir: str, opts: dict) -> dict:
    from ..pipeline import init_mapping
    ents = opts.get("entities") or None
    target = os.path.join(pdir, "mapping", "mapping_starter.xlsx")
    init_mapping([os.path.join(pdir, "input")], target, entities=ents)
    return {"mapping": _rel(pdir, target)}


def task_run(pdir: str, opts: dict) -> dict:
    import pandas as pd
    from ..pipeline import run
    mp = active_mapping(pdir)
    if not mp:
        raise FileNotFoundError("No mapping workbook yet - create or upload one in step 3")
    res = run([os.path.join(pdir, "input"), os.path.join(pdir, "templates")], mp, os.path.join(pdir, "output"))
    x = pd.read_excel(res["report"], sheet_name=None, dtype=str, keep_default_na=False)
    summary = x["Summary"].to_dict("records")
    counts = x["IssueCounts"].head(15).to_dict("records") if "IssueCounts" in x and not x["IssueCounts"].empty else []
    issues = x["DataIssueLog"].head(200).to_dict("records") if "DataIssueLog" in x else []
    load_files = [_rel(pdir, os.path.join(res["load_dir"], f)) for f in sorted(os.listdir(res["load_dir"]))] \
        if os.path.isdir(res["load_dir"]) else []
    cov = x["Coverage"].to_dict("records") if "Coverage" in x else []
    return {"coverage": cov, "load_pack": _rel(pdir, res["load_pack"]) if res.get("load_pack") else None,
            "run_dir": _rel(pdir, res["run_dir"]), "report": _rel(pdir, res["report"]),
            "media": _rel(pdir, res["media"]) if res.get("media") else None,
            "load_dir": _rel(pdir, res["load_dir"]), "load_files": load_files, "summary": summary,
            "issue_counts": counts, "issues": issues, "mapping_used": os.path.basename(mp)}


def list_templates(pdir: str) -> list:
    from ..presets.ecc import classify_template
    from ..templates import find_templates, load_template
    out = []
    for p in find_templates(os.path.join(pdir, "templates")):
        try:
            t = load_template(p)
            out.append({"file": os.path.basename(p), "kind": classify_template(t), "fields": len(t.columns),
                        "repeated_ids": sum("#" in c.key for c in t.columns), "helper_columns": len(t.helper_columns),
                        "picklists": len(t.picklists), "example_rows": t.example_rows, "data_rows": t.data_rows,
                        "done_file": os.path.basename(p).lower().startswith("done")})
        except Exception as e:  # noqa: BLE001
            out.append({"file": os.path.basename(p), "kind": "unreadable", "error": str(e)})
    return out


def task_init_templates(pdir: str, opts: dict) -> dict:
    from ..pipeline import init_from_templates
    tdir = os.path.join(pdir, "templates")
    if not list_templates(pdir):
        raise FileNotFoundError("Add the client's SF templates first (step 2)")
    target = os.path.join(pdir, "mapping", "mapping_starter.xlsx")
    init_from_templates([os.path.join(pdir, "input")], tdir, target, "../templates")
    import pandas as pd
    ents = pd.read_excel(target, sheet_name="Entities", dtype=str, keep_default_na=False)
    return {"mapping": _rel(pdir, target),
            "entities": ents[["entity", "enabled", "kind", "record_mode", "notes"]].to_dict("records")}


def last_run_outputs(pdir: str) -> list:
    out = os.path.join(pdir, "output")
    runs = sorted(d for d in os.listdir(out) if d.startswith("run_")) if os.path.isdir(out) else []
    if not runs:
        return []
    ld = os.path.join(out, runs[-1], "sf_load_files")
    return [_rel(pdir, os.path.join(ld, f)) for f in sorted(os.listdir(ld)) if f.endswith(".csv")
            and not f.endswith("_REJECTED.csv")] if os.path.isdir(ld) else []


def task_compare(pdir: str, opts: dict) -> dict:
    from ..compare import write_compare_report
    from ..pipeline import run_folder
    done = inside(pdir, opts["done"])
    tool = inside(pdir, opts["output"])
    fmt = "%m/%d/%Y"
    mp = active_mapping(pdir)
    if mp:
        try:
            from ..mapping import load_settings
            fmt = load_settings(mp).get("date_format", fmt) or fmt
        except Exception:  # noqa: BLE001
            pass
    out = run_folder(os.path.join(pdir, "output"), "compare")
    r = write_compare_report(done, tool, os.path.join(out, "compare_report.xlsx"), opts.get("key") or None, fmt)
    import pandas as pd
    x = pd.read_excel(r["report"], sheet_name=None, dtype=str, keep_default_na=False)
    return {**{k: v for k, v in r.items() if k != "report"}, "report": _rel(pdir, r["report"]),
            "by_field": x["ByField"].to_dict("records"), "differences": x["Differences"].head(300).to_dict("records")}


def task_media(pdir: str, opts: dict) -> dict:
    from ..media import encode_file, write_media_workbook
    from ..pipeline import run_folder
    from ..readers import expand_paths
    files = expand_paths([os.path.join(pdir, "input")])
    only = set(opts.get("files") or [])
    if only:
        files = [f for f in files if _rel(os.path.join(pdir, "input"), f) in only]
    if not files:
        raise FileNotFoundError("No files selected")
    out = run_folder(os.path.join(pdir, "output"), "media")
    recs = []
    for f in files:
        logging.getLogger("sfmig.media").info("Encoding %s", os.path.basename(f))
        recs.append(encode_file(f, {"max_media_mb": float(opts.get("max_media_mb") or 25),
                                    "media_key_regex": r"^(\d+)",
                                    "image_max_px": opts.get("image_max_px") or None}))
    wb = write_media_workbook(recs, os.path.join(out, "media_base64.xlsx"))
    return {"workbook": _rel(pdir, wb),
            "items": [{k: r[k] for k in ("file_name", "mime_type", "size_bytes", "chunks", "status", "key", "note")}
                      for r in recs]}


def task_restore(pdir: str, opts: dict) -> dict:
    from ..media import restore_media
    from ..pipeline import run_folder
    wb = inside(pdir, opts["workbook"])
    out = run_folder(os.path.join(pdir, "output"), "restored")
    res = restore_media(wb, out)
    return {"folder": _rel(pdir, out), "items": res and [{**r, "path": _rel(pdir, r["path"]) if r.get("path") else ""}
                                                        for r in res]}


TASKS = {"profile": task_profile, "init-mapping": task_init_mapping, "run": task_run,
         "init-templates": task_init_templates, "compare": task_compare,
         "media": task_media, "restore": task_restore}


# ----------------------------------------------------------------------------- HTTP handler
class Handler(BaseHTTPRequestHandler):
    server_version = f"sfmig/{__version__}"

    def log_message(self, fmt, *args):  # keep console quiet
        pass

    # helpers
    def _json(self, obj, code=200):
        body = json.dumps(obj, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _err(self, msg, code=400):
        self._json({"error": msg}, code)

    def _q(self) -> dict:
        return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}

    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def _send_file(self, path, download_name=None, inline=False):
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css",
                 ".svg": "image/svg+xml", ".csv": "text/csv; charset=utf-8", ".png": "image/png",
                 ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                 ".zip": "application/zip", ".log": "text/plain; charset=utf-8"}.get(
            os.path.splitext(path)[1].lower(), "application/octet-stream")
        size = os.path.getsize(path)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        if not inline:
            name = download_name or os.path.basename(path)
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(name)}")
        self.end_headers()
        with open(path, "rb") as f:
            shutil.copyfileobj(f, self.wfile)

    # routes
    def do_GET(self):
        try:
            u = urlparse(self.path)
            q = self._q()
            if u.path in ("/", "/index.html"):
                return self._send_file(os.path.join(STATIC, "index.html"), inline=True)
            if u.path.startswith("/static/"):
                return self._send_file(inside(STATIC, u.path[len("/static/"):]), inline=True)
            if u.path == "/api/info":
                return self._json({"version": __version__, "work_root": WORK_ROOT,
                                   "has_samples": os.path.isdir(os.path.join(SAMPLES, "sap", "source"))
                                   or os.path.isdir(os.path.join(SAMPLES, "source")),
                                   "projects": sorted(d for d in os.listdir(WORK_ROOT)
                                                      if os.path.isdir(os.path.join(WORK_ROOT, d)))})
            if u.path == "/api/state":
                pdir = project_dir(q.get("project", "default"))
                mp = active_mapping(pdir)
                return self._json({"project": os.path.basename(pdir), "folder": pdir,
                                   "files": list_files(os.path.join(pdir, "input")),
                                   "templates": list_templates(pdir), "outputs": last_run_outputs(pdir),
                                   "mapping": {"name": os.path.basename(mp), "path": _rel(pdir, mp),
                                               "modified": time.strftime("%Y-%m-%d %H:%M",
                                                                         time.localtime(os.path.getmtime(mp)))}
                                   if mp else None})
            if u.path == "/api/job":
                job = JOBS.get(q.get("id", ""))
                if not job:
                    return self._err("Unknown job", 404)
                since = int(q.get("since", 0))
                return self._json({**{k: v for k, v in job.items() if k != "log"},
                                   "log": job["log"][since:], "log_len": len(job["log"])})
            if u.path == "/api/download":
                pdir = project_dir(q.get("project", "default"))
                p = inside(pdir, q["path"])
                if os.path.isdir(p):
                    buf = io.BytesIO()
                    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                        for root, _, files in os.walk(p):
                            for f in files:
                                fp = os.path.join(root, f)
                                z.write(fp, os.path.relpath(fp, p))
                    data = buf.getvalue()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Content-Disposition",
                                     f"attachment; filename*=UTF-8''{quote(os.path.basename(p) + '.zip')}")
                    self.end_headers()
                    return self.wfile.write(data)
                return self._send_file(p)
            return self._err("Not found", 404)
        except PermissionError as e:
            return self._err(str(e), 403)
        except (KeyError, FileNotFoundError) as e:
            return self._err(f"Not found: {e}", 404)
        except Exception as e:  # noqa: BLE001
            log.exception("GET failed")
            return self._err(f"{type(e).__name__}: {e}", 500)

    def do_PUT(self):
        """Upload one file: PUT /api/upload?project=&path=relative/name.xlsx  (or /api/mapping, /api/restore-upload)"""
        try:
            u = urlparse(self.path)
            q = self._q()
            pdir = project_dir(q.get("project", "default"))
            data = self._body()
            if u.path == "/api/upload":
                area = "templates" if q.get("area") == "templates" else "input"
                target = inside(os.path.join(pdir, area), _clean_rel(q.get("path", "file")))
            elif u.path == "/api/mapping":
                target = os.path.join(pdir, "mapping", "mapping.xlsx")
            elif u.path == "/api/restore-upload":
                target = os.path.join(pdir, "output", "_restore_" + _clean_rel(os.path.basename(q.get("path", "media.xlsx"))))
            else:
                return self._err("Not found", 404)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as f:
                f.write(data)
            res = {"ok": True, "path": _rel(pdir, target), "size": len(data)}
            if u.path == "/api/mapping":  # validate straight away so the user sees problems early
                try:
                    from ..mapping import load_mapping
                    cfg = load_mapping(target)
                    res["entities"] = [e.name for e in cfg.entities if e.enabled]
                    res["fields"] = sum(len(v) for v in cfg.fields.values())
                except Exception as e:  # noqa: BLE001
                    os.remove(target)
                    return self._err(f"This mapping workbook has a problem and was not saved:\n{e}", 422)
            return self._json(res)
        except PermissionError as e:
            return self._err(str(e), 403)
        except Exception as e:  # noqa: BLE001
            log.exception("PUT failed")
            return self._err(f"{type(e).__name__}: {e}", 500)

    def do_POST(self):
        try:
            u = urlparse(self.path)
            body = json.loads(self._body() or b"{}")
            pdir = project_dir(body.get("project", "default"))
            if u.path.startswith("/api/task/"):
                kind = u.path.rsplit("/", 1)[-1]
                fn = TASKS.get(kind)
                if not fn:
                    return self._err("Unknown task", 404)
                job = start_job(kind, lambda: fn(pdir, body))
                return self._json({"job": job["id"]})
            if u.path == "/api/delete":
                area = "templates" if body.get("area") == "templates" else "input"
                p = inside(os.path.join(pdir, area), body["path"])
                if os.path.isdir(p):
                    shutil.rmtree(p)
                elif os.path.exists(p):
                    os.remove(p)
                return self._json({"ok": True})
            if u.path == "/api/clear":
                what = body.get("what", "input")
                if what not in ("input", "templates", "output", "mapping"):
                    return self._err("Bad target")
                shutil.rmtree(os.path.join(pdir, what), ignore_errors=True)
                os.makedirs(os.path.join(pdir, what), exist_ok=True)
                return self._json({"ok": True})
            if u.path == "/api/use-starter":
                src = os.path.join(pdir, "mapping", "mapping_starter.xlsx")
                if not os.path.exists(src):
                    return self._err("Create a starter mapping first")
                shutil.copy2(src, os.path.join(pdir, "mapping", "mapping.xlsx"))
                return self._json({"ok": True})
            if u.path == "/api/samples":
                load_demo(pdir)
                return self._json({"ok": True})
            if u.path == "/api/open":
                p = inside(pdir, body.get("path", "")) if body.get("path") else pdir
                if not os.path.isdir(p):
                    p = os.path.dirname(p)
                _open_folder(p)
                return self._json({"ok": True})
            if u.path == "/api/quit":
                self._json({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return None
            return self._err("Not found", 404)
        except RuntimeError as e:
            return self._err(str(e), 409)
        except PermissionError as e:
            return self._err(str(e), 403)
        except Exception as e:  # noqa: BLE001
            log.exception("POST failed")
            return self._err(f"{type(e).__name__}: {e}", 500)


def load_demo(pdir: str) -> None:
    """Demo = synthetic SAP ECC extracts + SF templates (made-up people). Falls back to the old CSV demo."""
    sap_src, sap_tpl = os.path.join(SAMPLES, "sap", "source"), os.path.join(SAMPLES, "sap", "templates")
    if os.path.isdir(sap_src) and os.path.isdir(sap_tpl):
        shutil.copytree(sap_src, os.path.join(pdir, "input"), dirs_exist_ok=True)
        shutil.copytree(sap_tpl, os.path.join(pdir, "templates"), dirs_exist_ok=True)
        return
    src = os.path.join(SAMPLES, "source")
    if not os.path.isdir(src):
        raise FileNotFoundError("Demo data not found in this installation")
    shutil.copytree(src, os.path.join(pdir, "input"), dirs_exist_ok=True)
    demo_map = os.path.join(SAMPLES, "mapping_demo.xlsx")
    if os.path.exists(demo_map):
        _install_demo_mapping(demo_map, os.path.join(pdir, "mapping", "mapping.xlsx"))


def _install_demo_mapping(src: str, dst: str) -> None:
    """Copy the demo mapping and point custom rules / templates at this installation."""
    import pandas as pd
    x = pd.read_excel(src, sheet_name=None, dtype=str, keep_default_na=False)
    st = x["Settings"]
    st.loc[st.key == "custom_rules_dir", "value"] = os.path.join(APP_ROOT, "custom_rules")
    st.loc[st.key == "template_dir", "value"] = os.path.join(APP_ROOT, "templates")
    st.loc[st.key == "output_dir", "value"] = "../output"
    with pd.ExcelWriter(dst, engine="openpyxl") as xw:
        for name, df in x.items():
            df.to_excel(xw, sheet_name=name, index=False)
    from ..mapping import _beautify
    _beautify(dst, n_src_cols=len(x.get("SourceColumns", [])))


def _open_folder(p: str) -> None:
    if sys.platform.startswith("win"):
        os.startfile(p)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])
    else:
        subprocess.Popen(["xdg-open", p], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _free_port(start: int = 8765) -> int:
    for port in range(start, start + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("No free port found")


def main(open_browser: bool = True, port: Optional[int] = None) -> None:
    os.makedirs(WORK_ROOT, exist_ok=True)
    port = port or _free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print("=" * 60)
    print(f"  SF Migration Toolkit {__version__}")
    print(f"  Open in your browser:  {url}")
    print(f"  Project files:         {WORK_ROOT}")
    print("  Keep this window open while you work. Close it to stop.")
    print("=" * 60)
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
