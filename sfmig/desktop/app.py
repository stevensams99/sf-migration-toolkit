"""SF Migration Toolkit - native desktop app (PySide6 / Qt).

    python -m sfmig.desktop

Same engine and the same project folders as the browser UI (workspace/<project>/input|mapping|output).
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import sys
import time
import traceback

from PySide6.QtCore import QObject, QSize, Qt, QThread, QUrl, Signal, Slot
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QFont, QIcon, QPainter, QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QListWidget,
                               QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QStatusBar, QTableWidget,
                               QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from .. import __version__
from ..webapp import server as core  # project folders + task functions shared with the browser UI

ACCENT = "#0b6bcb"
ENTITIES = ["BasicImport", "Biographical", "PersonalInfo", "EmploymentInfo", "JobInfo", "CompInfo",
            "PayComponentRecurring", "Email", "Phone", "NationalID", "Address", "EmergencyContact"]
DEFAULT_ON = {"BasicImport", "Biographical", "PersonalInfo", "EmploymentInfo", "JobInfo", "Email", "Phone",
              "NationalID"}
MEDIA_EXT = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".heic", ".mp4", ".mov",
             ".avi", ".mkv", ".wmv", ".webm", ".mp3", ".wav", ".m4a", ".pdf")

QSS = f"""
* {{ font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial; font-size: 10pt; color: #1d2330; }}
QMainWindow, #page {{ background: #f6f7f9; }}
#header {{ background: #ffffff; border-bottom: 1px solid #e3e6eb; }}
#brandMark {{ background: {ACCENT}; color: white; border-radius: 6px; font-weight: 700; font-size: 9pt; }}
#brand {{ font-weight: 600; font-size: 11pt; }}
#sidebar {{ background: #ffffff; border: none; border-right: 1px solid #e3e6eb; padding: 12px 8px; outline: 0; }}
#sidebar::item {{ padding: 9px 12px; border-radius: 6px; margin: 1px 0; }}
#sidebar::item:hover {{ background: #f1f3f6; }}
#sidebar::item:selected {{ background: #e8f1fb; color: {ACCENT}; font-weight: 600; }}
#title {{ font-size: 15pt; font-weight: 600; }}
#lead {{ color: #5f6b7c; }}
#muted, QLabel[muted="true"] {{ color: #5f6b7c; }}
#card {{ background: #ffffff; border: 1px solid #e3e6eb; border-radius: 8px; }}
#cardTitle {{ font-weight: 600; font-size: 10.5pt; }}
#drop {{ background: #fbfcfd; border: 2px dashed #cfd4dc; border-radius: 8px; }}
#drop[over="true"] {{ background: #e8f1fb; border-color: {ACCENT}; }}
QPushButton {{ background: #ffffff; border: 1px solid #cfd4dc; border-radius: 6px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: #8a94a3; }}
QPushButton:disabled {{ color: #a0a8b4; background: #f6f7f9; }}
QPushButton[primary="true"] {{ background: {ACCENT}; border-color: {ACCENT}; color: white; font-weight: 600; }}
QPushButton[primary="true"]:hover {{ background: #0a5fb4; }}
QPushButton[primary="true"]:disabled {{ background: #8db8e3; border-color: #8db8e3; color: #f0f5fb; }}
QPushButton[danger="true"] {{ color: #b42318; }}
QPushButton[ghost="true"] {{ border-color: transparent; background: transparent; color: #5f6b7c; }}
QPushButton[ghost="true"]:hover {{ background: #f1f3f6; color: #1d2330; }}
QComboBox {{ background: #ffffff; border: 1px solid #cfd4dc; border-radius: 6px; padding: 5px 8px; min-width: 160px; }}
QTableWidget {{ background: #ffffff; border: 1px solid #e3e6eb; border-radius: 6px; gridline-color: #eef0f3;
               selection-background-color: #e8f1fb; selection-color: #1d2330; }}
QHeaderView::section {{ background: #fafbfc; color: #5f6b7c; font-weight: 600; border: none;
                       border-bottom: 1px solid #e3e6eb; padding: 6px 8px; }}
QPlainTextEdit#log {{ background: #0f1622; color: #d7dde7; border-radius: 6px; font-family: Consolas, "Cascadia Mono", monospace; font-size: 9pt; }}
QProgressBar {{ border: none; background: #e3e6eb; border-radius: 2px; max-height: 4px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 2px; }}
#stat {{ background: #ffffff; border: 1px solid #e3e6eb; border-radius: 8px; }}
#statValue {{ font-size: 18pt; font-weight: 600; }}
#alertOk {{ background: #e6f4ec; color: #1a7f4b; border-radius: 6px; padding: 8px 10px; }}
#alertErr {{ background: #fdecea; color: #b42318; border-radius: 6px; padding: 8px 10px; }}
#alertInfo {{ background: #e8f1fb; color: #0a4f96; border-radius: 6px; padding: 8px 10px; }}
QScrollArea {{ border: none; background: transparent; }}
QToolButton#toggle {{ border: none; color: #5f6b7c; }}
"""


# ============================================================================ helpers
def open_path(p: str) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(p))


def fmt_size(n: int) -> str:
    return f"{n} B" if n < 1024 else f"{n / 1024:.1f} KB" if n < 1048576 else f"{n / 1048576:.1f} MB"


def button(text: str, kind: str = "", slot=None, tip: str = "") -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setProperty(kind, True)
    b.setCursor(Qt.PointingHandCursor)
    if tip:
        b.setToolTip(tip)
    if slot:
        b.clicked.connect(slot)
    return b


def label(text: str = "", name: str = "", wrap: bool = True) -> QLabel:
    lb = QLabel(text)
    if name:
        lb.setObjectName(name)
    lb.setWordWrap(wrap)
    lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lb


def card(title: str = "") -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(18, 16, 18, 16)
    lay.setSpacing(10)
    if title:
        lay.addWidget(label(title, "cardTitle"))
    return f, lay


def make_table(headers: list[str], numeric: set = frozenset()) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setAlternatingRowColors(False)
    t.setWordWrap(True)
    t.setShowGrid(False)
    h = t.horizontalHeader()
    h.setSectionResizeMode(QHeaderView.Interactive)
    h.setStretchLastSection(True)
    h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    t._numeric = numeric
    t.setMinimumHeight(160)
    return t


def fill_table(t: QTableWidget, rows: list[list], colors: dict | None = None) -> None:
    """colors: {(row, col): '#hex'}"""
    t.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            it = QTableWidgetItem("" if v is None else str(v))
            if c in t._numeric:
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if colors and (r, c) in colors:
                it.setForeground(QColor(colors[(r, c)]))
                f = it.font()
                f.setBold(True)
                it.setFont(f)
            t.setItem(r, c, it)
    t.resizeColumnsToContents()
    for c in range(t.columnCount()):
        t.setColumnWidth(c, min(t.columnWidth(c) + 16, 380))
    t.resizeRowsToContents()


_PII_FIELD = re.compile(r"nik|national|account|birth|ktp|npwp|phone|iban|passport|document-number", re.I)


def mask(field: str, value, on: bool = True) -> str:
    """Hide personal data on screen (reports keep full values)."""
    v = "" if value is None else str(value)
    if not on or not v:
        return v
    if _PII_FIELD.search(field or "") or re.fullmatch(r"\d{12,}", v.strip()):
        return (v[:2] + "•" * max(3, len(v) - 4) + v[-2:]) if len(v) > 4 else "••••"
    return v


def alert(kind: str, text: str) -> QLabel:
    lb = label(text, {"ok": "alertOk", "err": "alertErr", "info": "alertInfo"}[kind])
    return lb


def app_icon() -> QIcon:
    pm = QPixmap(256, 256)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(ACCENT))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(8, 8, 240, 240, 48, 48)
    p.setPen(QColor("white"))
    f = QFont("Segoe UI", 88)
    f.setBold(True)
    p.setFont(f)
    p.drawText(pm.rect(), Qt.AlignCenter, "SF")
    p.end()
    return QIcon(pm)


# ============================================================================ background tasks
class _LogBridge(logging.Handler):
    def __init__(self, signal):
        super().__init__(logging.INFO)
        self.signal = signal
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record):
        try:
            self.signal.emit(self.format(record))
        except Exception:
            pass


class Worker(QObject):
    log = Signal(str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        h = _LogBridge(self.log)
        root = logging.getLogger()
        root.addHandler(h)
        if root.level in (logging.NOTSET,) or root.level > logging.INFO:
            root.setLevel(logging.INFO)
        try:
            self.done.emit(self.fn())
        except BaseException as e:  # noqa: BLE001
            self.log.emit(traceback.format_exc())
            self.failed.emit(f"{type(e).__name__}: {e}")
        finally:
            root.removeHandler(h)


class Bridge(QObject):
    """Lives in the GUI thread so the worker's results are handled there (queued), never in the worker thread."""

    def __init__(self, parent, on_done, on_fail):
        super().__init__(parent)
        self.on_done, self.on_fail = on_done, on_fail

    @Slot(object)
    def done(self, r):
        self.on_done(r)

    @Slot(str)
    def failed(self, e):
        self.on_fail(e)


class TaskPanel(QWidget):
    """Busy bar + collapsible log, shared by every page that runs a task."""

    def __init__(self, show_log: bool = False):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 0)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.toggle = QToolButton()
        self.toggle.setObjectName("toggle")
        self.toggle.setText("Hide details" if show_log else "Show details")
        self.toggle.setCursor(Qt.PointingHandCursor)
        self.logbox = QPlainTextEdit()
        self.logbox.setObjectName("log")
        self.logbox.setReadOnly(True)
        self.logbox.setFixedHeight(150)
        self.logbox.setVisible(show_log)
        self.toggle.clicked.connect(self._toggle)
        lay.addWidget(self.bar)
        lay.addWidget(self.toggle, alignment=Qt.AlignLeft)
        lay.addWidget(self.logbox)
        self.msg = QVBoxLayout()
        lay.addLayout(self.msg)
        self.bar.hide()

    def _toggle(self):
        v = not self.logbox.isVisible()
        self.logbox.setVisible(v)
        self.toggle.setText("Hide details" if v else "Show details")

    def set_message(self, kind: str = "", text: str = ""):
        while self.msg.count():
            w = self.msg.takeAt(0).widget()
            if w:
                w.deleteLater()
        if text:
            self.msg.addWidget(alert(kind, text))


# ============================================================================ pages
class Page(QScrollArea):
    def __init__(self, win: "MainWindow", title: str, lead: str):
        super().__init__()
        self.win = win
        self.setWidgetResizable(True)
        body = QWidget()
        body.setObjectName("page")
        self.lay = QVBoxLayout(body)
        self.lay.setContentsMargins(32, 26, 32, 40)
        self.lay.setSpacing(14)
        self.lay.addWidget(label(title, "title"))
        ld = label(lead, "lead")
        ld.setMaximumWidth(820)
        self.lay.addWidget(ld)
        self.setWidget(body)

    def finish(self):
        self.lay.addStretch(1)

    def refresh(self):
        pass

    @property
    def pdir(self) -> str:
        return self.win.pdir


class DropArea(QFrame):
    def __init__(self, on_paths):
        super().__init__()
        self.setObjectName("drop")
        self.setAcceptDrops(True)
        self.on_paths = on_paths
        self.setMinimumHeight(150)

    def _set(self, over: bool):
        self.setProperty("over", over)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._set(True)

    def dragLeaveEvent(self, e):
        self._set(False)

    def dropEvent(self, e):
        self._set(False)
        self.on_paths([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])


class FilesPage(Page):
    def __init__(self, win):
        super().__init__(win, "Source files",
                         "Add the client's files: Excel, CSV, JSON, XML, PDF, Word, ZIP, images or videos. They are "
                         "copied into this project's folder and never leave your computer.")
        c, l = card()
        drop = DropArea(self.add_paths)
        dl = QVBoxLayout(drop)
        dl.setAlignment(Qt.AlignCenter)
        t = label("Drop files or folders here", "cardTitle")
        t.setAlignment(Qt.AlignCenter)
        s = label("or choose them from your computer", "muted")
        s.setAlignment(Qt.AlignCenter)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Choose files", "primary", self.pick_files))
        row.addWidget(button("Choose folder", "", self.pick_folder))
        self.demo_btn = button("Load demo data", "ghost", self.load_demo,
                               "Adds messy example HR data and a ready-made mapping")
        self.demo_btn.setVisible(os.path.isdir(os.path.join(core.SAMPLES, "source")))
        row.addWidget(self.demo_btn)
        row.addStretch(1)
        dl.addWidget(t)
        dl.addWidget(s)
        dl.addLayout(row)
        l.addWidget(drop)
        self.lay.addWidget(c)

        c2, l2 = card()
        head = QHBoxLayout()
        self.count = label("Files in this project", "cardTitle", wrap=False)
        head.addWidget(self.count)
        head.addStretch(1)
        head.addWidget(button("Remove selected", "", self.remove_selected))
        head.addWidget(button("Remove all", "danger", self.remove_all))
        head.addWidget(button("Next: SF templates", "primary", lambda: win.go(1)))
        l2.addLayout(head)
        self.table = make_table(["File", "Size", "Added"], numeric={1})
        self.table.setMinimumHeight(280)
        l2.addWidget(self.table)
        self.lay.addWidget(c2)
        self.finish()

    def refresh(self):
        files = core.list_files(os.path.join(self.pdir, "input"))
        self.count.setText(f"Files in this project ({len(files)})")
        fill_table(self.table, [[f["path"], fmt_size(f["size"]), f["modified"]] for f in files])
        self.table.setColumnWidth(0, 420)

    def add_paths(self, paths):
        dest = os.path.join(self.pdir, "input")
        n = 0
        for p in paths:
            if os.path.isdir(p):
                target = os.path.join(dest, os.path.basename(p.rstrip("/\\")))
                shutil.copytree(p, target, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("~$*", ".DS_Store", "Thumbs.db", ".~lock*"))
                n += sum(len(f) for _, _, f in os.walk(target))
            elif os.path.isfile(p) and not os.path.basename(p).startswith("~$"):
                shutil.copy2(p, os.path.join(dest, os.path.basename(p)))
                n += 1
        self.win.toast(f"{n} file(s) added")
        self.win.refresh_all()

    def pick_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Choose source files")
        if paths:
            self.add_paths(paths)

    def pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Choose a folder")
        if d:
            self.add_paths([d])

    def load_demo(self):
        core.load_demo(self.pdir)
        self.win.toast("Demo SAP extracts and SF templates added (made-up people)")
        self.win.refresh_all()

    def remove_selected(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows:
            return
        for r in rows:
            p = core.inside(os.path.join(self.pdir, "input"), self.table.item(r, 0).text())
            os.remove(p) if os.path.isfile(p) else shutil.rmtree(p, ignore_errors=True)
        self.win.refresh_all()

    def remove_all(self):
        n = self.table.rowCount()
        if not n:
            return
        if QMessageBox.question(self, "Remove all files",
                                f"Remove all {n} source files from project \"{self.win.project}\"?") != QMessageBox.Yes:
            return
        shutil.rmtree(os.path.join(self.pdir, "input"), ignore_errors=True)
        os.makedirs(os.path.join(self.pdir, "input"), exist_ok=True)
        self.win.refresh_all()


class AnalysePage(Page):
    def __init__(self, win):
        super().__init__(win, "Analyse data",
                         "Reads every file and sheet, finds the header rows, and checks each column for common "
                         "problems: hidden spaces, mixed date formats, lost leading zeros, damaged long numbers, "
                         "duplicates and garbled characters.")
        c, l = card()
        row = QHBoxLayout()
        self.run_btn = button("Analyse files", "primary", self.run)
        self.ocr = QCheckBox("Read text from images and scanned PDFs (OCR)")
        row.addWidget(self.run_btn)
        row.addWidget(self.ocr)
        row.addStretch(1)
        l.addLayout(row)
        self.task = TaskPanel()
        l.addWidget(self.task)
        self.lay.addWidget(c)

        self.result = QWidget()
        rl = QVBoxLayout(self.result)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(14)
        c1, l1 = card("Reports")
        self.links = QHBoxLayout()
        l1.addLayout(self.links)
        rl.addWidget(c1)
        c2, l2 = card("Tables found")
        self.tables = make_table(["Table", "Type", "Rows", "Columns", "Header row", "Duplicates", "Notes"], {2, 3, 4, 5})
        self.tables.setMinimumHeight(240)
        l2.addWidget(self.tables)
        rl.addWidget(c2)
        c3, l3 = card()
        self.flag_title = label("Columns that need attention", "cardTitle")
        l3.addWidget(self.flag_title)
        self.flags = make_table(["Table", "Column", "Looks like", "Blank %", "What we found", "Examples"], {3})
        self.flags.setMinimumHeight(380)
        l3.addWidget(self.flags)
        rl.addWidget(c3)
        self.result.hide()
        self.lay.addWidget(self.result)
        self.finish()

    def run(self):
        if not core.list_files(os.path.join(self.pdir, "input")):
            self.task.set_message("info", "Add source files in step 1 first.")
            return
        self.win.start(lambda: core.task_profile(self.pdir, {"ocr": self.ocr.isChecked()}), self.task,
                       self.run_btn, self.show_result)

    def show_result(self, r):
        while self.links.count():
            w = self.links.takeAt(0).widget()
            if w:
                w.deleteLater()
        names = {"profile": "Open profile report", "tables": "Open all tables workbook", "media": "Open media (Base64)"}
        for k, rel in r["files"].items():
            p = os.path.join(self.pdir, rel)
            self.links.addWidget(button(names.get(k, k), "", lambda _=False, p=p: open_path(p)))
        first = next(iter(r["files"].values()))
        self.links.addWidget(button("Open folder", "ghost",
                                    lambda: open_path(os.path.dirname(os.path.join(self.pdir, first)))))
        self.links.addStretch(1)
        fill_table(self.tables, [[t["table"], t["kind"], t["rows"], t["columns"], t["header_row"],
                                  t["exact_duplicate_rows"], t["warnings"]] for t in r["tables"]],
                   {(i, 5): "#9a6200" for i, t in enumerate(r["tables"]) if str(t["exact_duplicate_rows"]) not in ("", "0")})
        self.flag_title.setText(f"Columns that need attention ({len(r['flags'])})")
        fill_table(self.flags, [[f["table"], f["column"], f["guessed_type"], f["blank_%"],
                                 f["flags"].replace("; ", "\n"), f["samples"]] for f in r["flags"]])
        if r.get("read_errors"):
            self.task.set_message("err", "Some files could not be read:\n" +
                                  "\n".join(f"• {e['file']}: {e['error']}" for e in r["read_errors"]))
        self.result.show()
        self.win.mark_done(2)


class MappingPage(Page):
    def __init__(self, win):
        super().__init__(win, "Mapping",
                         "The mapping workbook tells the tool which source column goes to which SuccessFactors "
                         "field, how to clean it, and how to translate values into SF codes. You edit it in Excel.")
        c0, l0 = card("Current mapping")
        row0 = QHBoxLayout()
        self.current = label("No mapping yet.", "muted")
        self.open_current = button("Open in Excel", "", self.open_mapping)
        row0.addWidget(self.current, 1)
        row0.addWidget(self.open_current)
        l0.addLayout(row0)
        self.lay.addWidget(c0)

        ct, lt = card("A. Create the mapping from the client's SF templates (recommended)")
        lt.addWidget(label("Builds one entity per template (step 2), with SAP sources joined by personnel number, "
                           "record selection (current / hire), code lists from the templates, org hierarchy and "
                           "manager derivation. Entities still waiting for data are created but switched off.", "muted"))
        rowt = QHBoxLayout()
        self.tpl_btn = button("Create mapping from templates", "primary", self.make_from_templates)
        rowt.addWidget(self.tpl_btn)
        rowt.addStretch(1)
        lt.addLayout(rowt)
        self.tpl_task = TaskPanel()
        self.tpl_task.toggle.hide()
        lt.addWidget(self.tpl_task)
        self.tpl_table = make_table(["Entity", "On", "Type", "Record", "Notes"])
        self.tpl_table.hide()
        lt.addWidget(self.tpl_table)
        self.lay.addWidget(ct)

        c1, l1 = card("C. Generic starter mapping (no client templates)")
        l1.addWidget(label("Source columns are suggested automatically. English and Bahasa Indonesia column names are recognised.", "muted"))
        grid = QGridLayout()
        self.checks = []
        for i, e in enumerate(ENTITIES):
            cb = QCheckBox(e)
            cb.setChecked(e in DEFAULT_ON)
            self.checks.append(cb)
            grid.addWidget(cb, i // 4, i % 4)
        l1.addLayout(grid)
        row = QHBoxLayout()
        self.make_btn = button("Create starter mapping", "primary", self.make)
        self.open_starter = button("Open starter in Excel", "", self.open_starter_file)
        self.use_starter = button("Use as is", "", self.use_as_is)
        self.open_starter.hide()
        self.use_starter.hide()
        row.addWidget(self.make_btn)
        row.addWidget(self.open_starter)
        row.addWidget(self.use_starter)
        row.addStretch(1)
        l1.addLayout(row)
        self.task = TaskPanel()
        self.task.toggle.hide()
        l1.addWidget(self.task)
        self.lay.addWidget(c1)

        c2, l2 = card("B. Use your edited mapping")
        l2.addWidget(label("1. Open the starter in Excel.\n2. Check Entities, FieldMap (source column + rules) and "
                           "ValueMaps (SF codes).\n3. Save it, then choose it here. It is checked right away.", "muted"))
        row2 = QHBoxLayout()
        row2.addWidget(button("Choose mapping workbook", "primary", self.choose))
        row2.addWidget(button("Next: Clean && export", "", lambda: win.go(4)))
        row2.addStretch(1)
        l2.addLayout(row2)
        self.msg_box = QVBoxLayout()
        l2.addLayout(self.msg_box)
        self.lay.addWidget(c2)
        self.finish()

    def refresh(self):
        mp = core.active_mapping(self.pdir)
        self.open_current.setEnabled(bool(mp))
        if mp:
            t = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(mp)))
            self.current.setText(f"✔  {os.path.basename(mp)}  ·  updated {t}")
        else:
            self.current.setText("No mapping yet. Create a starter (A), or choose your own (B).")
        starter = os.path.join(self.pdir, "mapping", "mapping_starter.xlsx")
        self.open_starter.setVisible(os.path.exists(starter))
        self.use_starter.setVisible(os.path.exists(starter))
        self.win.mark_done(3, bool(mp))

    def make_from_templates(self):
        def done(r):
            fill_table(self.tpl_table, [[e["entity"], e["enabled"], e["kind"], e["record_mode"], e["notes"]]
                                        for e in r["entities"]],
                       {(i, 1): "#1a7f4b" if e["enabled"] == "Y" else "#9a6200" for i, e in enumerate(r["entities"])})
            self.tpl_table.show()
            self.tpl_task.set_message("ok", "Mapping created from the templates. Open the starter in Excel to review "
                                            "(FieldMap.notes, Decisions), or click 'Use as is'.")
            self.refresh()
        self.win.start(lambda: core.task_init_templates(self.pdir, {}), self.tpl_task, self.tpl_btn, done)

    def open_mapping(self):
        mp = core.active_mapping(self.pdir)
        if mp:
            open_path(mp)

    def open_starter_file(self):
        open_path(os.path.join(self.pdir, "mapping", "mapping_starter.xlsx"))

    def use_as_is(self):
        shutil.copy2(os.path.join(self.pdir, "mapping", "mapping_starter.xlsx"),
                     os.path.join(self.pdir, "mapping", "mapping.xlsx"))
        self.win.toast("Starter mapping is now active")
        self.refresh()

    def make(self):
        ents = [c.text() for c in self.checks if c.isChecked()]
        if not core.list_files(os.path.join(self.pdir, "input")):
            self.task.set_message("info", "Add source files in step 1 first.")
            return
        if not ents:
            self.task.set_message("info", "Choose at least one SF entity.")
            return

        def done(_):
            self.task.set_message("ok", "Starter mapping created. Open it in Excel, review the suggested columns "
                                        "(match_score), and replace the example codes in ValueMaps with your tenant's codes.")
            self.refresh()
        self.win.start(lambda: core.task_init_mapping(self.pdir, {"entities": ents}), self.task, self.make_btn, done)

    def choose(self):
        p, _ = QFileDialog.getOpenFileName(self, "Choose mapping workbook", "", "Excel (*.xlsx)")
        if not p:
            return
        while self.msg_box.count():
            w = self.msg_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        try:
            from ..mapping import load_mapping
            cfg = load_mapping(p)
        except Exception as e:  # noqa: BLE001
            self.msg_box.addWidget(alert("err", f"This mapping workbook has a problem and was not used:\n{e}"))
            return
        target = os.path.join(self.pdir, "mapping", "mapping.xlsx")
        if os.path.abspath(p) != os.path.abspath(target):
            shutil.copy2(p, target)
        ents = [e.name for e in cfg.entities if e.enabled]
        self.msg_box.addWidget(alert("ok", f"Mapping accepted: {len(ents)} entities, "
                                           f"{sum(len(v) for v in cfg.fields.values())} fields ({', '.join(ents)})."))
        self.refresh()


class RunPage(Page):
    def __init__(self, win):
        super().__init__(win, "Clean & export",
                         "Applies the mapping and cleaning rules, checks the data (required fields, duplicates, "
                         "managers that exist, no circular reporting), then writes the SF import files. Rows with "
                         "errors are held back in a separate REJECTED file together with the reason.")
        c, l = card()
        row = QHBoxLayout()
        self.run_btn = button("Run migration", "primary", self.run)
        self.mapping_lbl = label("", "muted")
        row.addWidget(self.run_btn)
        row.addWidget(self.mapping_lbl, 1)
        l.addLayout(row)
        self.task = TaskPanel(show_log=True)
        l.addWidget(self.task)
        self.lay.addWidget(c)

        self.result = QWidget()
        rl = QVBoxLayout(self.result)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(14)
        self.stats = QHBoxLayout()
        rl.addLayout(self.stats)
        c1, l1 = card()
        h = QHBoxLayout()
        h.addWidget(label("Result per SF file", "cardTitle"))
        h.addStretch(1)
        self._report_path = self._load_dir = ""
        self.open_report = button("Open run report", "primary", lambda: open_path(self._report_path))
        self.open_files = button("Open SF files folder", "", lambda: open_path(self._load_dir))
        h.addWidget(self.open_report)
        h.addWidget(self.open_files)
        l1.addLayout(h)
        self.summary = make_table(["Entity", "Source rows", "Duplicates removed", "Ready to load", "Held back",
                                   "Errors", "Warnings", "Status"], {1, 2, 3, 4, 5, 6})
        self.summary.setMinimumHeight(300)
        sh = self.summary.horizontalHeader()
        sh.setStretchLastSection(False)
        sh.setSectionResizeMode(QHeaderView.ResizeToContents)
        sh.setSectionResizeMode(0, QHeaderView.Stretch)
        l1.addWidget(self.summary)
        rl.addWidget(c1)
        cc, lc = card()
        hc = QHBoxLayout()
        hc.addWidget(label("Coverage: is every employee in every file?", "cardTitle", wrap=False))
        hc.addStretch(1)
        self._pack = ""
        self.open_pack = button("Open load pack (zip)", "", lambda: open_path(self._pack) if self._pack else None)
        hc.addWidget(self.open_pack)
        lc.addLayout(hc)
        self.coverage = make_table(["Entity", "Population", "In output", "Held back", "Missing", "Not in population",
                                    "Coverage %", "Missing (sample)"], {1, 2, 3, 4, 5, 6})
        self.coverage.setMinimumHeight(220)
        lc.addWidget(self.coverage)
        rl.addWidget(cc)
        c2, l2 = card()
        self.issue_title = label("Data issues to resolve", "cardTitle")
        l2.addWidget(self.issue_title)
        l2.addWidget(label("This is the full list in run_report.xlsx → DataIssueLog. It has columns for the client to "
                           "fill in decisions and corrected values.", "muted"))
        self.issues = make_table(["Severity", "Entity", "Field", "Key", "Problem", "Value", "Source"])
        self.issues.setMinimumHeight(320)
        l2.addWidget(self.issues)
        rl.addWidget(c2)
        self.result.hide()
        self.lay.addWidget(self.result)
        self.finish()

    def refresh(self):
        mp = core.active_mapping(self.pdir)
        self.mapping_lbl.setText(f"Uses {os.path.basename(mp)}" if mp else "No mapping yet: go to step 3 first")

    def run(self):
        if not core.list_files(os.path.join(self.pdir, "input")):
            self.task.set_message("info", "Add source files in step 1 first.")
            return
        if not core.active_mapping(self.pdir):
            self.task.set_message("info", "Create or choose a mapping in step 3 first.")
            return
        self.result.hide()
        self.win.start(lambda: core.task_run(self.pdir, {}), self.task, self.run_btn, self.show_result)

    def show_result(self, r):
        S = r["summary"]
        tot = lambda k: sum(int(float(x.get(k) or 0)) for x in S)
        ready = sum(1 for x in S if x.get("ready_to_load") == "YES")
        while self.stats.count():
            w = self.stats.takeAt(0).widget()
            if w:
                w.deleteLater()
        for v, k in [(f"{ready} / {len(S)}", "SF files ready to load"), (f"{tot('rows_written'):,}", "Rows exported"),
                     (f"{tot('rows_rejected'):,}", "Rows held back"), (f"{tot('errors'):,}", "Errors to resolve")]:
            f = QFrame()
            f.setObjectName("stat")
            fl = QVBoxLayout(f)
            fl.setContentsMargins(16, 12, 16, 12)
            fl.addWidget(label(v, "statValue"))
            fl.addWidget(label(k, "muted"))
            self.stats.addWidget(f)
        rows, colors = [], {}
        for i, x in enumerate(S):
            ok = x.get("ready_to_load") == "YES"
            rows.append([x["entity"], x["source_rows"], x["duplicates_removed"], x["rows_written"], x["rows_rejected"],
                         x["errors"], x["warnings"], "Ready" if ok else "Needs fixes"])
            colors[(i, 7)] = "#1a7f4b" if ok else "#b42318"
            if str(x["errors"]) not in ("0", ""):
                colors[(i, 5)] = "#b42318"
            if str(x["warnings"]) not in ("0", ""):
                colors[(i, 6)] = "#9a6200"
        fill_table(self.summary, rows, colors)
        sev_color = {"ERROR": "#b42318", "WARNING": "#9a6200", "INFO": ACCENT}
        iss = r["issues"]
        self.issue_title.setText(f"Data issues to resolve (showing {len(iss)})")
        cov = r.get("coverage") or []
        fill_table(self.coverage, [[c["entity"], c["population"], c["in_output"], c["held_back_with_errors"],
                                    c["missing"], c["not_in_population"], c["coverage_%"], c.get("missing_sample", "")]
                                   for c in cov],
                   {(n, 6): "#1a7f4b" if float(c["coverage_%"] or 0) >= 100 else "#b42318" for n, c in enumerate(cov)})
        self._pack = os.path.join(self.pdir, r["load_pack"]) if r.get("load_pack") else ""
        self.open_pack.setEnabled(bool(self._pack))
        pii = not self.win.show_pii
        fill_table(self.issues, [[i["severity"], i["entity"], i["field"], i["key"], i["message"],
                                  mask(i["field"], i["value"], pii),
                                  f"{os.path.basename(str(i.get('source_file') or ''))}"
                                  f"{' · row ' + str(i['source_row']) if i.get('source_row') else ''}"] for i in iss],
                   {(n, 0): sev_color.get(i["severity"], "#1d2330") for n, i in enumerate(iss)})
        self._report_path = os.path.join(self.pdir, r["report"])
        self._load_dir = os.path.join(self.pdir, r["load_dir"])
        self.result.show()
        self.win.mark_done(4)
        self.win.toast(f"Run finished: {ready} of {len(S)} SF files ready to load")


class TemplatesPage(Page):
    def __init__(self, win):
        super().__init__(win, "SF templates",
                         "Add the client's SuccessFactors import templates (.xlsx): employee templates (Basic Info, "
                         "Job Info…) and filled foundation files (Company, Division, Position…). The output will "
                         "follow their exact columns, and values are checked against their code lists. "
                         "'Done' files (filled by hand) are used for comparison in Reconcile.")
        c, l = card()
        drop = DropArea(self.add_paths)
        dl = QVBoxLayout(drop)
        dl.setAlignment(Qt.AlignCenter)
        t = label("Drop SF template files here", "cardTitle")
        t.setAlignment(Qt.AlignCenter)
        dl.addWidget(t)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Choose template files", "primary", self.pick))
        row.addWidget(button("Remove selected", "", self.remove_selected))
        row.addWidget(button("Open folder", "ghost", lambda: open_path(os.path.join(self.pdir, "templates"))))
        row.addStretch(1)
        dl.addLayout(row)
        l.addWidget(drop)
        self.lay.addWidget(c)
        c2, l2 = card()
        h = QHBoxLayout()
        self.count = label("Templates", "cardTitle", wrap=False)
        h.addWidget(self.count)
        h.addStretch(1)
        h.addWidget(button("Next: Analyse data", "primary", lambda: win.go(2)))
        l2.addLayout(h)
        self.table = make_table(["File", "Recognised as", "Fields", "Repeated IDs", "Helper cols", "Code lists",
                                 "Example rows", "Filled rows"], {2, 3, 4, 5, 6, 7})
        self.table.setMinimumHeight(360)
        l2.addWidget(self.table)
        self.lay.addWidget(c2)
        self.finish()

    def refresh(self):
        ts = core.list_templates(self.pdir)
        self.count.setText(f"Templates ({len(ts)})")
        fill_table(self.table, [[t["file"], ("Done file · " if t.get("done_file") else "") + t["kind"],
                                 t.get("fields", ""), t.get("repeated_ids", ""), t.get("helper_columns", ""),
                                 t.get("picklists", ""), t.get("example_rows", ""), t.get("data_rows", "")] for t in ts],
                   {(i, 1): "#b42318" if t["kind"] in ("other", "unreadable") else "#1d2330" for i, t in enumerate(ts)})
        self.win.mark_done(1, bool(ts))

    def add_paths(self, paths):
        n = 0
        for p in paths:
            files = [os.path.join(r, f) for r, _, fs in os.walk(p) for f in fs] if os.path.isdir(p) else [p]
            for f in files:
                if f.lower().endswith((".xlsx", ".xlsm", ".csv")) and not os.path.basename(f).startswith("~$"):
                    shutil.copy2(f, os.path.join(self.pdir, "templates", os.path.basename(f)))
                    n += 1
        self.win.toast(f"{n} template(s) added")
        self.refresh()

    def pick(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Choose SF template files", "", "Excel / CSV (*.xlsx *.xlsm *.csv)")
        if paths:
            self.add_paths(paths)

    def remove_selected(self):
        for r in sorted({i.row() for i in self.table.selectedIndexes()}):
            p = core.inside(os.path.join(self.pdir, "templates"), self.table.item(r, 0).text())
            if os.path.isfile(p):
                os.remove(p)
        self.refresh()


class ReconcilePage(Page):
    def __init__(self, win):
        super().__init__(win, "Reconcile",
                         "Compare a template your team filled by hand ('Done' file) with the tool's output, cell by "
                         "cell, matched on the employee ID. It shows where the manual work and the tool disagree, so "
                         "you can find errors in either.")
        c, l = card()
        g = QGridLayout()
        g.addWidget(QLabel("Done file"), 0, 0)
        self.done = QComboBox()
        self.done.setMinimumWidth(420)
        g.addWidget(self.done, 0, 1)
        g.addWidget(QLabel("Tool output (latest run)"), 1, 0)
        self.output = QComboBox()
        self.output.setMinimumWidth(420)
        g.addWidget(self.output, 1, 1)
        g.setColumnStretch(1, 1)
        l.addLayout(g)
        row = QHBoxLayout()
        self.btn = button("Compare", "primary", self.run)
        row.addWidget(self.btn)
        self._report = ""
        self.open_btn = button("Open comparison report", "", lambda: open_path(self._report) if self._report else None)
        self.open_btn.setEnabled(False)
        row.addWidget(self.open_btn)
        row.addStretch(1)
        l.addLayout(row)
        self.task = TaskPanel()
        self.task.toggle.hide()
        l.addWidget(self.task)
        self.lay.addWidget(c)
        c2, l2 = card("By field")
        self.by_field = make_table(["Field", "Same", "Different", "Only in Done", "Only in tool", "Match %"], {1, 2, 3, 4, 5})
        self.by_field.setMinimumHeight(260)
        l2.addWidget(self.by_field)
        self.lay.addWidget(c2)
        c3, l3 = card("Differences (first 300)")
        self.diffs = make_table(["Key", "Field", "Done value", "Tool value", "Type"])
        self.diffs.setMinimumHeight(300)
        l3.addWidget(self.diffs)
        self.lay.addWidget(c3)
        self.finish()

    def refresh(self):
        tdir = os.path.join(self.pdir, "templates")
        done = [f"templates/{t['file']}" for t in core.list_templates(self.pdir) if t.get("done_file") or t.get("data_rows")]
        outs = core.last_run_outputs(self.pdir)
        for box, items in ((self.done, done), (self.output, outs)):
            cur = box.currentText()
            box.clear()
            box.addItems(items)
            if cur in items:
                box.setCurrentText(cur)
        # pre-select the output with the same template number as the Done file
        if done and outs:
            num = re.match(r"(?:done[-_ ]*)?(\d+[a-z]?)", os.path.basename(self.done.currentText()), re.I)
            if num:
                hit = next((o for o in outs if os.path.basename(o).startswith(num.group(1))), None)
                if hit:
                    self.output.setCurrentText(hit)

    def run(self):
        if not self.done.currentText() or not self.output.currentText():
            self.task.set_message("info", "Add a Done file in step 2 and run the migration first (step 5).")
            return
        opts = {"done": self.done.currentText(), "output": self.output.currentText()}

        def done(r):
            self._report = os.path.join(self.pdir, r["report"])
            self.open_btn.setEnabled(True)
            self.task.set_message("ok", f"Matched {r['matched_rows']} rows on '{r['key']}'. "
                                        f"{r['only_in_done']} only in the Done file, {r['only_in_tool']} only in the tool "
                                        f"output. {r['fields_with_differences']} fields have differences.")
            bf = [b for b in r["by_field"] if str(b["same"]) != "0" or str(b["different"]) != "0" or str(b["only_in_done"]) != "0"]
            fill_table(self.by_field, [[b["field"], b["same"], b["different"], b["only_in_done"], b["only_in_tool"],
                                        b["match_%"]] for b in bf],
                       {(i, 2): "#b42318" for i, b in enumerate(bf) if str(b["different"]) not in ("0", "")})
            pii = not self.win.show_pii
            fill_table(self.diffs, [[d["key"], d["field"], mask(d["field"], d["done_value"], pii),
                                     mask(d["field"], d["tool_value"], pii), d["type"]] for d in r["differences"]])
        self.win.start(lambda: core.task_compare(self.pdir, opts), self.task, self.btn, done)


class MediaPage(Page):
    def __init__(self, win):
        super().__init__(win, "Media ↔ Base64",
                         "Turns images, videos or any other file into Base64 text inside Excel, so they travel with "
                         "the data. Excel cells hold at most 32,767 characters, so each file is split into numbered "
                         "chunks and gets a SHA-256 fingerprint, so it can be rebuilt exactly.")
        c, l = card("Convert files to Base64 Excel")
        l.addWidget(label("Tick files from this project (add them in step 1). An employee ID at the start of a file "
                          "name (e.g. 10023_photo.jpg) is captured as the key.", "muted"))
        self.table = make_table(["", "File", "Size"], {2})
        self.table.setMinimumHeight(200)
        l.addWidget(self.table)
        row = QHBoxLayout()
        row.addWidget(QLabel("Max size per file"))
        self.max_mb = QComboBox()
        self.max_mb.addItems(["10", "25", "50", "100"])
        self.max_mb.setCurrentText("25")
        self.max_mb.setMinimumWidth(70)
        row.addWidget(self.max_mb)
        row.addWidget(QLabel("MB    Shrink images to"))
        self.px = QComboBox()
        self.px.addItems(["original size", "400", "800", "1200"])
        row.addWidget(self.px)
        self.conv_btn = button("Convert to Base64", "primary", self.convert)
        row.addWidget(self.conv_btn)
        row.addStretch(1)
        l.addLayout(row)
        self.task = TaskPanel()
        self.task.toggle.hide()
        l.addWidget(self.task)
        self.res_table = make_table(["File", "Type", "Size", "Chunks", "Key", "Status"], {2, 3})
        self.res_table.hide()
        l.addWidget(self.res_table)
        self.lay.addWidget(c)

        c2, l2 = card("Restore files from a Base64 Excel")
        self.rest_btn = button("Choose Base64 workbook", "", self.restore)
        r2 = QHBoxLayout()
        r2.addWidget(self.rest_btn)
        r2.addStretch(1)
        l2.addLayout(r2)
        self.task2 = TaskPanel()
        self.task2.toggle.hide()
        l2.addWidget(self.task2)
        self.lay.addWidget(c2)
        self.finish()

    def refresh(self):
        files = core.list_files(os.path.join(self.pdir, "input"))
        self.table.setRowCount(len(files))
        for r, f in enumerate(files):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked if f["path"].lower().endswith(MEDIA_EXT) else Qt.Unchecked)
            self.table.setItem(r, 0, chk)
            self.table.setItem(r, 1, QTableWidgetItem(f["path"]))
            s = QTableWidgetItem(fmt_size(f["size"]))
            s.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(r, 2, s)
        self.table.setColumnWidth(0, 36)
        self.table.setColumnWidth(1, 420)

    def convert(self):
        files = [self.table.item(r, 1).text() for r in range(self.table.rowCount())
                 if self.table.item(r, 0).checkState() == Qt.Checked]
        if not files:
            self.task.set_message("info", "Tick at least one file.")
            return
        px = self.px.currentText()
        opts = {"files": files, "max_media_mb": self.max_mb.currentText(), "image_max_px": None if px.startswith("original") else px}

        def done(r):
            fill_table(self.res_table, [[i["file_name"], i["mime_type"], fmt_size(int(i["size_bytes"])), i["chunks"],
                                         i["key"], i["status"]] for i in r["items"]],
                       {(n, 5): "#1a7f4b" if i["status"] == "OK" else "#9a6200" for n, i in enumerate(r["items"])})
            self.res_table.show()
            wb = os.path.join(self.pdir, r["workbook"])
            self.task.set_message("ok", f"Saved {os.path.basename(wb)}")
            b = button("Open Base64 workbook", "", lambda: open_path(wb))
            self.task.msg.addWidget(b)
        self.win.start(lambda: core.task_media(self.pdir, opts), self.task, self.conv_btn, done)

    def restore(self):
        p, _ = QFileDialog.getOpenFileName(self, "Choose Base64 workbook", "", "Excel (*.xlsx)")
        if not p:
            return
        tmp = os.path.join(self.pdir, "output", "_restore_" + os.path.basename(p))
        shutil.copy2(p, tmp)
        rel = os.path.relpath(tmp, self.pdir)

        def done(r):
            ok = sum(1 for i in r["items"] if i["status"] == "OK")
            folder = os.path.join(self.pdir, r["folder"])
            self.task2.set_message("ok" if ok == len(r["items"]) else "err",
                                   f"{ok} of {len(r['items'])} files restored and verified.")
            self.task2.msg.addWidget(button("Open restored files", "", lambda: open_path(folder)))
        self.win.start(lambda: core.task_restore(self.pdir, {"workbook": rel}), self.task2, self.rest_btn, done)


class HelpPage(Page):
    def __init__(self, win):
        super().__init__(win, "How it works", "Four steps from the client's raw files to SuccessFactors import files.")
        c, l = card()
        l.addWidget(label(
            "1.  Source files: add the client's extracts (SAP ECC infotypes, Excel, CSV…).\n"
            "2.  SF templates: add the client's SF import templates and filled foundation files.\n"
            "3.  Analyse data: review the problems found before writing any rules.\n"
            "4.  Mapping: create it from the templates, review it in Excel, then use it.\n"
            "5.  Clean & export: SF import files, run_report.xlsx (coverage, issues) and a numbered load pack.\n"
            "6.  Reconcile: compare your team's 'Done' files with the tool's output.\n\n"
            "When the client sends corrected files, replace them in step 1 and run again. Every run is kept in "
            "its own dated folder.\n\nTry it first with \"Load demo data\" in step 1."))
        self.lay.addWidget(c)
        cp, lp = card("Privacy on screen")
        self.pii_box = QCheckBox("Show personal data on screen (NIK, birth dates, account numbers…)")
        self.pii_box.toggled.connect(lambda v: setattr(win, "show_pii", v))
        lp.addWidget(self.pii_box)
        lp.addWidget(label("Off by default so screens can be shared in meetings. Reports and output files always "
                           "contain the full values.", "muted"))
        self.lay.addWidget(cp)
        c2, l2 = card("About")
        l2.addWidget(label(f"Version {__version__}\nProject folders: {core.WORK_ROOT}\n"
                           "Runs only on this computer. No data is uploaded anywhere.", "muted"))
        self.lay.addWidget(c2)
        self.finish()


# ============================================================================ main window
class MainWindow(QMainWindow):
    STEPS = ["1   Source files", "2   SF templates", "3   Analyse data", "4   Mapping", "5   Clean & export",
             "6   Reconcile", "⇄   Media ↔ Base64", "?   How it works"]

    def __init__(self):
        super().__init__()
        self.setWindowTitle("SF Migration Toolkit")
        self.setWindowIcon(app_icon())
        self.resize(1280, 820)
        self.setMinimumSize(QSize(980, 640))
        os.makedirs(core.WORK_ROOT, exist_ok=True)
        self.project = self._last_project()
        self._threads = []

        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QFrame()
        header.setObjectName("header")
        header.setFixedHeight(56)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(20, 0, 20, 0)
        mark = QLabel("SF")
        mark.setObjectName("brandMark")
        mark.setFixedSize(28, 28)
        mark.setAlignment(Qt.AlignCenter)
        hl.addWidget(mark)
        hl.addWidget(label("SF Migration Toolkit", "brand", wrap=False))
        hl.addStretch(1)
        hl.addWidget(label("Project", "muted", wrap=False))
        self.project_box = QComboBox()
        self.project_box.currentTextChanged.connect(self.switch_project)
        hl.addWidget(self.project_box)
        hl.addWidget(button("New project", "ghost", self.new_project))
        hl.addWidget(button("Open folder", "ghost", lambda: open_path(self.pdir)))
        outer.addWidget(header)

        body = QHBoxLayout()
        body.setSpacing(0)
        self.nav = QListWidget()
        self.nav.setObjectName("sidebar")
        self.nav.setFixedWidth(230)
        for s in self.STEPS:
            self.nav.addItem(QListWidgetItem(s))
        self.nav.currentRowChanged.connect(self._on_nav)
        body.addWidget(self.nav)
        self.stack = QStackedWidget()
        self.show_pii = False
        self.pages = [FilesPage(self), TemplatesPage(self), AnalysePage(self), MappingPage(self), RunPage(self),
                      ReconcilePage(self), MediaPage(self),
                      HelpPage(self)]
        for p in self.pages:
            self.stack.addWidget(p)
        body.addWidget(self.stack, 1)
        outer.addLayout(body, 1)
        self.setCentralWidget(central)
        self.setStatusBar(QStatusBar())
        self._load_projects()
        self.nav.setCurrentRow(0)
        self.refresh_all()

    # ---- projects
    @property
    def pdir(self) -> str:
        return core.project_dir(self.project)

    def _last_project(self) -> str:
        try:
            with open(os.path.join(core.WORK_ROOT, ".last_project"), encoding="utf-8") as f:
                return f.read().strip() or "default"
        except OSError:
            return "default"

    def _load_projects(self):
        names = sorted({d for d in os.listdir(core.WORK_ROOT) if os.path.isdir(os.path.join(core.WORK_ROOT, d))}
                       | {self.project})
        self.project_box.blockSignals(True)
        self.project_box.clear()
        self.project_box.addItems(names)
        self.project_box.setCurrentText(self.project)
        self.project_box.blockSignals(False)

    def switch_project(self, name: str):
        if not name or name == self.project:
            return
        self.project = name
        with open(os.path.join(core.WORK_ROOT, ".last_project"), "w", encoding="utf-8") as f:
            f.write(name)
        for p in self.pages:
            if hasattr(p, "result"):
                p.result.hide()
        for i in range(6):
            self.mark_done(i, False)
        self.refresh_all()
        self.toast(f"Project: {name}")

    def new_project(self):
        name, ok = QInputDialog.getText(self, "New project", "Name of the new project (e.g. client name):")
        if ok and name.strip():
            name = core._safe_name(name.strip())
            core.project_dir(name)
            self.project = ""
            self._load_projects()
            self.project_box.setCurrentText(name)
            self.switch_project(name)
            self._load_projects()

    # ---- navigation / state
    def go(self, i: int):
        self.nav.setCurrentRow(i)

    def _on_nav(self, i: int):
        self.stack.setCurrentIndex(i)
        self.pages[i].refresh()

    def refresh_all(self):
        for p in self.pages:
            p.refresh()
        files = core.list_files(os.path.join(self.pdir, "input"))
        self.mark_done(0, bool(files))

    def mark_done(self, i: int, done: bool = True):
        it = self.nav.item(i)
        base = self.STEPS[i].split("   ", 1)[1]
        it.setText(("✔   " if done else f"{i + 1}   ") + base)

    def toast(self, msg: str):
        self.statusBar().showMessage(msg, 4000)

    # ---- tasks
    def start(self, fn, panel: TaskPanel, btn: QPushButton, on_done):
        if any(t.isRunning() for t in self._threads):
            panel.set_message("info", "Another task is still running. Please wait for it to finish.")
            return
        panel.set_message()
        panel.logbox.clear()
        panel.bar.show()
        btn.setEnabled(False)
        th = QThread(self)
        wk = Worker(fn)
        wk.moveToThread(th)
        th.started.connect(wk.run)
        wk.log.connect(panel.logbox.appendPlainText)

        def finish():
            panel.bar.hide()
            btn.setEnabled(True)
            th.quit()
            th.wait()
            if th in self._threads:
                self._threads.remove(th)

        def ok(r):
            finish()
            try:
                on_done(r)
            except Exception as e:  # noqa: BLE001
                panel.set_message("err", f"Could not show the result: {e}")

        def fail(e):
            finish()
            panel.set_message("err", e)

        bridge = Bridge(self, ok, fail)
        wk.done.connect(bridge.done)
        wk.failed.connect(bridge.failed)
        th._worker, th._bridge = wk, bridge  # keep references
        self._threads.append(th)
        th.start()

    def closeEvent(self, e):
        if any(t.isRunning() for t in self._threads):
            if QMessageBox.question(self, "Task running", "A task is still running. Quit anyway?") != QMessageBox.Yes:
                e.ignore()
                return
        e.accept()


def main() -> int:
    if hasattr(Qt, "HighDpiScaleFactorRoundingPolicy"):
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("SF Migration Toolkit")
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
    w = MainWindow()
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
