"""Main window: Explorer (left), Figure or Classify mode (centre), settings (right)."""

import copy
import json
from html import escape as html_escape
import os
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal
import pyqtgraph as pg

from . import APP_FULL_NAME, APP_NAME, APP_VERSION, ORG_NAME, APP_ID
from .analyze import AnalyzeController
from .classify import (EXCLUDED, CAT_COLORS, ClassifyController, cat_keys, key_of, label_cats,
                       label_text, split_key)
from .classify import LAYOUTS as CLS_LAYOUTS
from .classify import VIEW_MODES as CLS_VIEWS, VIEW_TIPS as CLS_VIEW_TIPS
from .chcolors import auto_colors, legacy_colors
from .core import (ALIGN_MODES, COLOR_CYCLE, GRAY_IDX, PDF_DPI_CHOICES, SB_POS,
                   SESSION_FILE, SINGLE_MODES, ReaderPool, SourceCache, base_factor, build_pdf,
                   cache_budget_mb,
                   column_layout,
                   guess_bf, is_supported, load_session, pdf_out_path, pdf_panel_inches,
                   pixel_repeat_factor, roi_to_box, safe_name, save_session, single_mode_of, time_text, title_colors)
from .explorer import ExplorerPanel, Workspace, norm
from .export_dialog import ExportDialog
from .exporter import BatchExport, ExportSpec
from . import clipboard as CB
from .icons import app_icon, icon
from .sysutil import FILE_MANAGER, IS_MAC, drive_kind, fix_texts, keys, probe_exists, probe_isdir
from .labels import MERGE_KEY, LabelsDialog, channel_keys, pick
from . import annotate as AN
from . import readers
from . import projlib_ui as PLU
from .labstore import LabStore, default_store_path
from .projlib import ProjectLibrary, drive_text
from .plate import PlanModel, PlanPage
from .samples import SampleMeta, SamplesDialog
from .widgets import (ChannelControl, ChannelHeader, NavViewBox, Prefetcher, PreviewWidget,
                      Renderer, WheelGuard, _swatch, form_row, open_path, show_in_explorer,
                      tool_button, CurrentStack, PlaneSpin, PlayButton)

MAX_RECENT = 8
PROJECT_EXT = ".doma"


def is_project_file(path):
    p = Path(str(path))
    return p.name == SESSION_FILE or p.suffix.lower() == PROJECT_EXT


def project_label(path):
    """Display name of a project file in the recent lists."""
    p = Path(path)
    if p.suffix.lower() == PROJECT_EXT:
        return f"{p.stem}  ({p.parent.name})"
    return f"{p.parent.parent.name} / {p.parent.name}"
FIGURE, CLASSIFY, ANALYZE = "figure", "classify", "analyze"
MODE_INDEX = {FIGURE: 0, CLASSIFY: 1, ANALYZE: 2}
# channel label levels (labels.py): the more specific level wins
LEVELS_ABOVE = {"section": (), "file": ("section",), "set": ("section", "file")}
LEVELS_BELOW = {"section": ("file", "set", "orig"), "file": ("set", "orig"), "set": ("orig",)}
LEVEL_NAME = {"section": "section", "file": "file", "set": "channel settings",
              "orig": "image file"}


SB_MODES = [("panel", "Each panel separately"), ("section", "Same for each section"),
            ("all", "Same for all panels")]

def settings():
    return QtCore.QSettings(ORG_NAME, APP_ID)


def load_auto_settings():
    """Auto contrast settings of the user (taking over the preset of DOMA 3.9)."""
    from . import core as _core
    s = settings()
    st = dict(_core.AUTO_DEFAULTS)
    if s.contains("auto/method"):
        try:
            st["method"] = "percentile" if str(s.value("auto/method")) == "percentile" \
                else "noise"
            for k in ("k", "lo_p", "hi_p", "cap"):
                if s.contains(f"auto/{k}"):
                    st[k] = float(s.value(f"auto/{k}"))
        except (TypeError, ValueError):
            st = dict(_core.AUTO_DEFAULTS)
    else:
        old = str(s.value("auto_bg", "") or "")
        # DOMA 3.9 presets were stronger (medium = k 2); they map onto the new, weaker ones
        k = {"low": 0.0, "medium": 1.0, "high": 2.0, "max": 3.0}.get(old)
        if old == "off":
            st["method"] = "percentile"
        elif k is not None:
            st["k"] = k
    st["k"] = float(np.clip(st["k"], 0.0, 20.0))
    st["lo_p"] = float(np.clip(st["lo_p"], 0.0, 50.0))
    st["hi_p"] = float(np.clip(st["hi_p"], 50.0, 100.0))
    st["cap"] = float(np.clip(st["cap"], 0.0, 100.0))
    return st


def save_auto_settings(st):
    s = settings()
    s.setValue("auto/method", st["method"])
    for k in ("k", "lo_p", "hi_p", "cap"):
        s.setValue(f"auto/{k}", float(st[k]))


def default_output_dir(path):
    """Where DOMA up to 3.25 put a project: 'Figure_Output' next to the images (still found
    and opened; new projects live in the DOMA folder, see doma_root)."""
    p = Path(path)
    return (p if p.is_dir() else p.parent) / "Figure_Output"


# sub folders of a project's output folder
OUT_SUB = {"figures": "Figures", "classify": "Classify", "analysis": "Analysis",
           "exports": "Exports"}


def doma_root():
    """The DOMA folder: Projects/ (every project as <name>.doma) and Output/<name>/ (all results
    of a project). Default: next to the lab storage (private OneDrive/DOMA, else Documents/DOMA)."""
    env = os.environ.get("DOMA_ROOT")
    if env:
        return Path(env)
    s = settings().value("doma/root")
    if s:
        return Path(s)
    lab = os.environ.get("DOMA_LABSTORE") or settings().value("labstore/path")
    return Path(lab).parent if lab else default_store_path().parent


class KeyFilter(QtCore.QObject):
    """Keeps single-key shortcuts (A, F, 1, Enter, Delete, arrows ...) from firing while the
    user types in a text or number field of the main window. Enter in such a field commits
    the value and returns the keyboard to the image."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win

    def _is_text(self, w):
        return isinstance(w, (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox,
                              QtWidgets.QComboBox)) and w.window() is self.win

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QtCore.QEvent.ShortcutOverride:
            fw = QtWidgets.QApplication.focusWidget()
            mods = ev.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)
            lb = getattr(self.win, "labbook", None)
            if getattr(self.win, "planning", False) and fw is not None and \
                    (self.win.plan_page.isAncestorOf(fw) or
                     (lb is not None and lb.isAncestorOf(fw))):
                plan_keys = (Qt.Key_Z, Qt.Key_Y, Qt.Key_C, Qt.Key_V, Qt.Key_A, Qt.Key_X)
                if not mods or (ev.modifiers() & Qt.ControlModifier and
                                ev.key() in plan_keys and not ev.modifiers() & Qt.AltModifier):
                    if not (Qt.Key_F1 <= ev.key() <= Qt.Key_F12):
                        ev.accept()     # the plan page uses these keys itself
                        return True
            if not mods and ev.key() != Qt.Key_Escape and not (Qt.Key_F1 <= ev.key() <= Qt.Key_F12):
                if self._is_text(fw):
                    ev.accept()
                    return True
                tree = self.win.explorer.tree
                if fw is tree and ev.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Return, Qt.Key_Enter,
                                               Qt.Key_Delete, Qt.Key_Backspace, Qt.Key_PageUp,
                                               Qt.Key_PageDown, Qt.Key_Home, Qt.Key_End):
                    ev.accept()         # the explorer uses these keys itself
                    return True
                if fw is self.win.cls.list_cats or fw is self.win.list_panels:
                    if ev.key() in (Qt.Key_Up, Qt.Key_Down):
                        ev.accept()
                        return True
        elif t == QtCore.QEvent.KeyPress and ev.key() in (Qt.Key_Return, Qt.Key_Enter,
                                                          Qt.Key_Escape):
            fw = QtWidgets.QApplication.focusWidget()
            if self._is_text(fw) and not isinstance(fw, QtWidgets.QComboBox) and \
                    fw is not self.win.explorer.ed_filter:
                QtCore.QTimer.singleShot(0, self.win.focus_image)
        return False


class PanelTree(QtWidgets.QTreeWidget):
    """Figure list with collapsible sections.
    - collapsed section: dragging it moves the section together with its panels
    - expanded section: dragging moves only the heading, like a divider - the panels
      after the drop position (up to the next heading) then belong to it
    - panel: dropped between panels -> that position; dropped on a heading -> into that section
    The drop itself is done by the main window (move_entry) so the data stays consistent.
    The drop indicator is drawn here, because Qt forbids dropping a heading between its
    own panels (which is exactly how a section is split)."""
    moved = Signal(str, int, object, object, str)   # kind, uid, target kind, target uid, where

    def __init__(self):
        super().__init__()
        self.setHeaderHidden(True)
        self.setColumnCount(1)
        self.setRootIsDecorated(True)
        self.setIndentation(14)
        self.setAnimated(True)
        self.setExpandsOnDoubleClick(False)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.setDragDropMode(QtWidgets.QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setDropIndicatorShown(False)
        self.setUniformRowHeights(True)
        self._indicator = None              # ("line", y, x0) | ("box", QRect)
        self._pending = None                # move requested by a drop
        self._in_drag = False

    def startDrag(self, actions):
        # the list is rebuilt only after the drag has completely finished
        self._in_drag = True
        try:
            super().startDrag(actions)
        finally:
            self._in_drag = False
            self._indicator = None
            self.viewport().update()
        QtCore.QTimer.singleShot(0, self._flush)

    def _flush(self):
        if self._pending is not None and not self._in_drag:
            args, self._pending = self._pending, None
            self.moved.emit(*args)

    def _drag_kind(self):
        src = self.currentItem()
        return src.data(0, Qt.UserRole)[0] if src is not None else None

    def drop_position(self, tgt, pt, kind=None):
        """'above' / 'below' / 'on' (a panel dropped on a section heading) / 'end'."""
        if tgt is None:
            return "end"
        r = self.visualItemRect(tgt)
        y = pt.y()
        tkind = tgt.data(0, Qt.UserRole)[0]
        if (kind or self._drag_kind()) == "pan" and tkind == "sec":
            margin = max(2.0, min(r.height() / 4.0, 12.0))
            if y - r.top() < margin:
                return "above"
            if r.bottom() - y < margin and tgt.isExpanded() and tgt.childCount():
                return "below"
            return "on"
        return "above" if y < r.center().y() else "below"

    def _ours(self, ev):
        """Only internal moves (not files dragged in from the File Explorer)."""
        return ev.source() is self or (ev.source() is None and ev.mimeData().hasFormat(
            "application/x-qabstractitemmodeldatalist"))

    def dragEnterEvent(self, ev):
        if self._ours(ev):
            ev.setDropAction(Qt.MoveAction)
            ev.accept()
        else:
            ev.ignore()

    def dragMoveEvent(self, ev):
        if not self._ours(ev):
            ev.ignore()
            return
        pt = ev.position().toPoint()
        tgt = self.itemAt(pt)
        where = self.drop_position(tgt, pt)
        if tgt is None:
            last = self._last_visible()
            y = self.visualItemRect(last).bottom() + 1 if last is not None else 0
            self._indicator = ("line", y, 0)
        else:
            r = self.visualItemRect(tgt)
            if where == "on":
                self._indicator = ("box", r)
            else:
                y = r.top() if where == "above" else r.bottom() + 1
                self._indicator = ("line", y, r.left())
        self.viewport().update()
        # auto-scroll near the edges
        h = self.viewport().height()
        sb = self.verticalScrollBar()
        if pt.y() < 16:
            sb.setValue(sb.value() - 1)
        elif pt.y() > h - 16:
            sb.setValue(sb.value() + 1)
        ev.setDropAction(Qt.MoveAction)
        ev.accept()

    def dragLeaveEvent(self, ev):
        self._indicator = None
        self.viewport().update()
        super().dragLeaveEvent(ev)

    def _last_visible(self):
        it = self.topLevelItem(self.topLevelItemCount() - 1) if self.topLevelItemCount() else None
        while it is not None and it.isExpanded() and it.childCount():
            it = it.child(it.childCount() - 1)
        return it

    def paintEvent(self, ev):
        super().paintEvent(ev)
        if not self._indicator:
            return
        p = QtGui.QPainter(self.viewport())
        pen = QtGui.QPen(QtGui.QColor(255, 214, 0), 2)
        p.setPen(pen)
        if self._indicator[0] == "line":
            _, y, x0 = self._indicator
            p.drawLine(x0, y, self.viewport().width(), y)
            p.setBrush(QtGui.QColor(255, 214, 0))
            p.drawEllipse(QtCore.QPointF(x0 + 3, y), 3, 3)
        else:
            p.drawRect(self._indicator[1].adjusted(1, 1, -2, -2))
        p.end()

    def dropEvent(self, ev):
        self._indicator = None
        self.viewport().update()
        src = self.currentItem()
        if src is None or not self._ours(ev):
            ev.ignore()
            return
        kind, uid = src.data(0, Qt.UserRole)
        pt = ev.position().toPoint()
        tgt = self.itemAt(pt)
        where = self.drop_position(tgt, pt, kind)
        if tgt is None:
            tkind, tuid, where = None, None, "end"
        else:
            tkind, tuid = tgt.data(0, Qt.UserRole)
        ev.setDropAction(Qt.IgnoreAction)       # the tree is rebuilt from the data
        ev.accept()
        if tgt is src:
            return
        self._pending = (kind, uid, tkind, tuid, where)
        if not self._in_drag:
            QtCore.QTimer.singleShot(0, self._flush)


class EmptyState(QtWidgets.QWidget):
    """Shown while no files are open."""

    def __init__(self, win):
        super().__init__()
        lay = QtWidgets.QVBoxLayout(self)
        lay.addStretch(2)
        logo = QtWidgets.QLabel()
        logo.setPixmap(app_icon().pixmap(96, 96))
        logo.setAlignment(Qt.AlignCenter)
        title = QtWidgets.QLabel(APP_NAME)
        title.setObjectName("emptytitle")
        title.setAlignment(Qt.AlignCenter)
        full = QtWidgets.QLabel(APP_FULL_NAME)
        full.setObjectName("emptysub")
        full.setAlignment(Qt.AlignCenter)
        sub = QtWidgets.QLabel("Open a folder with ND2, LIF, CZI or TIFF files to start.\n"
                               "You can also drag folders and files into this window.")
        sub.setObjectName("hint")
        sub.setAlignment(Qt.AlignCenter)
        b0 = QtWidgets.QPushButton(icon("folder_add"), "  Open Folder…")
        b1 = QtWidgets.QPushButton(icon("open_file"), "  Open Files…")
        b3 = QtWidgets.QPushButton(icon("folder"), "  Open Project…")
        for b in (b0, b1, b3):
            b.setObjectName("bigbtn")
            b.setIconSize(QtCore.QSize(20, 20))
            b.setCursor(Qt.PointingHandCursor)
        b0.clicked.connect(win.open_folder_dialog)
        b1.clicked.connect(win.open_files_dialog)
        b3.clicked.connect(win.open_project_dialog)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        for b in (b0, b1, b3):
            row.addWidget(b)
        row.addStretch(1)
        self.recent = QtWidgets.QLabel()
        self.recent.setObjectName("hint")
        self.recent.setAlignment(Qt.AlignCenter)
        self.recent.setTextFormat(Qt.RichText)
        self.recent.linkActivated.connect(win._open_start_link)
        self.wait = QtWidgets.QLabel("")
        self.wait.setObjectName("hint")
        self.wait.setAlignment(Qt.AlignCenter)
        for w in (logo, title, full, sub):
            lay.addWidget(w)
        lay.addSpacing(14)
        lay.addLayout(row)
        lay.addSpacing(10)
        lay.addWidget(self.wait)
        lay.addSpacing(8)
        lay.addWidget(self.recent)
        lay.addStretch(3)

    def set_recent(self, rows):
        """rows: [(href, name, date, state, state text)] - the newest projects."""
        if not rows:
            self.recent.setText("")
            return
        lines = []
        for href, name, date, state, text in rows[:6]:
            col = PLU.STATE_COLOR.get(state, PLU.STATE_COLOR["ok"]).name()
            dot = PLU.STATE_DOT.get(state, "\u25cf")
            extra = "" if state == "ok" else f" <span style='color:{col}'>\u2013 {text}</span>"
            lines.append(f"<span style='color:{col}'>{dot}</span>&nbsp; "
                         f"<a href='{href}' style='color:#8fb8f0;text-decoration:none'>"
                         f"{html_escape(name)}</a> <span style='color:#7d8087'>{date}</span>"
                         f"{extra}")
        lines.append("<a href='library:' style='color:#9fa4ad'>All projects \u2026</a>")
        self.recent.setText("<b>Recent projects</b><br>" + "<br>".join(lines))


class MainWindow(QtWidgets.QMainWindow):
    sig_update = Signal(object, bool)
    sig_dl = Signal(object, object)          # update download: (done, total) or (folder, error)
    sig_pdf_progress = Signal(int, int)
    sig_pdf_done = Signal(str, str)
    sig_pptx_done = Signal(str, str)
    sig_exp_progress = Signal(int, int, str)
    sig_exp_done = Signal(object)
    sig_error = Signal(str, bool)           # an error somewhere (text, out of memory)
    sig_media = Signal(object)              # result of the background drive check

    def __init__(self, args):
        super().__init__()
        self.args = args
        self.pool = ReaderPool()
        self.cache = SourceCache(cache_budget_mb())
        self.renderer = Renderer(self.pool, self.cache)
        self.renderer.done.connect(self.on_render)
        self.prefetcher = Prefetcher(self.pool, self.cache)
        self.sig_pdf_progress.connect(self._pdf_progress)
        self.sig_update.connect(self._on_update_check)
        self.sig_dl.connect(self._on_update_download)
        self.sig_pdf_done.connect(self._pdf_done)
        self.sig_pptx_done.connect(self._pptx_done)
        self.sig_exp_progress.connect(self._exp_progress)
        self.sig_exp_done.connect(self._exp_done)
        self.sig_error.connect(self._on_error)
        from . import crashlog
        crashlog.set_ui_callback(self.sig_error.emit)
        self._hang_timer = QtCore.QTimer(self, interval=2000)     # notes where DOMA hangs
        self._hang_timer.timeout.connect(crashlog.hang_heartbeat)
        self._hang_timer.start()
        crashlog.hang_heartbeat()
        self._mem_warned = 0.0
        self._mem_timer = QtCore.QTimer(self, interval=4000)
        self._mem_timer.timeout.connect(self._mem_check)
        self._mem_timer.start()

        # ---- project
        self.ws = Workspace(self)
        self.ws.files_changed.connect(self._on_ws_changed)
        self.ws.infos_changed.connect(self._on_ws_changed)
        self.ws.busy_changed.connect(self._on_ws_busy)
        self.mode = FIGURE
        self.out_dir = None
        self.all_items = []             # [(path, series)] every readable image, Explorer order
        self.items = []                 # images of the current mode (Figure: all; Classify /
                                        # Analyze: those with main_n channels)
        self.cur = None                 # (path, series) shown in figure mode
        self.info = None                # SeriesInfo of self.cur
        self.specs, self.sections = [], []
        self.figures = [{"uid": 0, "name": "Figure 1"}]   # layouts; the current one lives in
        self.fig_cur = 0                                    # specs / sections / active_section
        self.excluded = set()
        self.custom_names = {}
        self.file_labels = {}           # file -> {channel key: label}  (see labels.py)
        self.name_scope = "section"     # where channel names typed in the panel are stored
        # Z order (plane 1 at the glass): automatic from the file, overrides per file
        self.z_auto, self.z_upright, self.z_order = True, False, {}
        self._z_told = set()
        self._z_push()
        self.active_section = None
        self._uid = 0

        # ---- per-channel display state. Settings are kept per channel count ("channel
        # set"), so images with different numbers of channels can share one figure; the
        # attributes below always hold the set of the image shown in Figure mode.
        self.profiles = {}              # n_ch -> settings of the other channel sets
        self.main_n = 0                 # channel count Classify / Analyze work on
        self.n_ch = 0
        self.base_names = []
        self.bf = None
        self.color_idx, self.comp, self.show_single = [], [], []
        self.color_manual, self.color_src = [], []      # colour set by hand / where it came from
        self.auto_skip = []                              # channels excluded from auto contrast
        self.disp, self.range_hi = [], []
        self.chan = []

        # ---- general display / PDF settings (kept across projects)
        self.comp_title = ""
        self.single_mode = "color"
        self.title_color = False
        self.nav_mode = "comp"
        self.z_mode, self.z, self.zmin, self.zmax = "plane", 0, 0, 0
        self.t, self.n_t = 0, 1         # time point (time-lapse files)
        self.roi_on, self.roi_cx, self.roi_cy = False, 0.0, 0.0
        self.side_um = 50.0
        self.sb = {"on": True, "um": 10.0, "pos": "lr", "color": "white"}
        self.sb_all = False
        # scale bar of the figure: "panel" (each panel its own), "section" (one per section)
        # or "all" (one for every panel of the figure, stored in sb_fig)
        self.sb_mode = "panel"
        self.sb_fig = dict(self.sb)
        self.caption_override = ""
        self.pdf_opts = {"rows": 0, "landscape": False, "smooth": False, "crops": True,
                         "title": "", "dpi": 600, "section_page": False, "align": "auto"}
        self.export_settings = {}
        self.annots = {}            # figure annotations per image: "file::series" -> [...]
        self.zooms = {}             # zoom panel per image: "file::series" -> {cx, cy, side_um …}
        # project library: a copy of every project in DOMA's own folder (projlib.py)
        try:
            self.library = ProjectLibrary(settings().value("project_library") or None)
        except Exception:
            traceback.print_exc()
            self.library = ProjectLibrary()
        self._move_library_to_root()
        self._lib_timer = QtCore.QTimer(self, singleShot=True, interval=2500)
        self._lib_timer.timeout.connect(self._lib_flush)
        self._reconnect_timer = QtCore.QTimer(self, interval=3000)
        self._reconnect_timer.timeout.connect(self._media_watch)
        self._media_missing = set()       # project folders whose drive is gone right now
        self._media_tick = time.time()
        self._media_busy = False          # a background drive check is still running
        self._media_slept = False
        self._out_ok = {}                 # out_dir -> last answer: could it be written?
        self.sig_media.connect(self._on_media)
        self._reconnect_timer.start()

        # ---- runtime
        self.W = self.H = 1
        self.n_z, self.px_um = 1, 1.0
        self.stats = {}
        self._auto_pending = False
        self._render_scheduled = False
        self._last_pdf = None
        self._pdf_running = False
        self._pdf_crops = None
        self._pdf_skipped = 0
        self._pdf_n = 0
        self._pending_ui = None
        self._pending_last = None
        self._export = None

        self._range_timer = QtCore.QTimer(self, singleShot=True, interval=40)
        self._range_timer.timeout.connect(self.schedule_render)
        self._resize_timer = QtCore.QTimer(self, singleShot=True, interval=120)
        self._resize_timer.timeout.connect(self.schedule_render)

        self.setWindowIcon(app_icon())
        self.setAcceptDrops(True)
        self._build_actions()
        self.meta = SampleMeta()         # sample / condition / well / time of every series
        self.plan = PlanModel()          # plate plan (Plan mode)
        store_path = (os.environ.get("DOMA_LABSTORE") or settings().value("labstore/path")
                      or default_store_path())
        from .labstore import legacy_work_paths, relocate_from_work_cloud
        msgs, all_ok = [], True
        if not os.environ.get("DOMA_LABSTORE") and not settings().value("labstore/path"):
            for old in legacy_work_paths():          # the old default: work OneDrive
                new_path, m, ok = relocate_from_work_cloud(old)
                all_ok &= ok
                if m:
                    msgs.append(m)
                if not ok:
                    store_path = new_path            # keep using it until it can be moved
        store_path, m, ok = relocate_from_work_cloud(store_path)   # never in a work OneDrive
        all_ok &= ok
        if m and m not in msgs:
            msgs.append(m)
        if msgs and all_ok and not os.environ.get("DOMA_LABSTORE"):
            settings().setValue("labstore/path", str(store_path))
        if msgs:
            QtCore.QTimer.singleShot(1800, lambda t=" ".join(msgs), k=("info" if all_ok else "err"):
                                     self.status(t, k, 20000))
        self.labstore = LabStore(store_path)
        self.labstore.load()             # slide storage + library (private OneDrive)
        from .entries import EntryStore
        self.entries = EntryStore(self.labstore.path.parent / "Labbook")
        if self.labstore.error:
            QtCore.QTimer.singleShot(1500, lambda: self.status(self.labstore.error, "err", 0))
        self._migrate_labbook_stainings()
        self.planning = False
        self._plan_locked = set()
        self.cls = ClassifyController(self)
        self.ana = AnalyzeController(self)
        self._windows_3d = []
        self._plato = None              # PLATO window (opened on demand)
        self._build_menus()
        self._build_toolbar()
        self._build_ui()
        self.key_filter = KeyFilter(self)
        QtWidgets.QApplication.instance().installEventFilter(self.key_filter)
        self._restore_window()
        self.sync_controls()
        self.A["open_pdf"].setEnabled(False)
        self.set_mode(FIGURE, initial=True)
        self._show_editor(False)
        fix_texts(self)
        QtCore.QTimer.singleShot(2500, lambda: self.check_updates(manual=False))

    # ================================================================== actions
    def _build_actions(self):
        self.A = {}

        def a(key, text, fn, shortcut=None, icon_name=None, tip=None, checkable=False):
            act = QtGui.QAction(text, self)
            if icon_name:
                act.setIcon(icon(icon_name))
            if shortcut:
                sc = shortcut if isinstance(shortcut, (list, tuple)) else [shortcut]
                act.setShortcuts([QtGui.QKeySequence(s) for s in sc])
                act.setShortcutContext(Qt.WindowShortcut)
            tip = tip or text.replace("&", "").replace("…", "")
            if shortcut:
                first = shortcut[0] if isinstance(shortcut, (list, tuple)) else shortcut
                tip += f"  ({QtGui.QKeySequence(first).toString(QtGui.QKeySequence.NativeText)})"
            act.setToolTip(tip)
            act.setStatusTip(tip)
            act.setCheckable(checkable)
            if checkable:
                act.toggled.connect(fn)
            else:
                act.triggered.connect(lambda checked=False, f=fn: f())
            self.addAction(act)
            self.A[key] = act
            return act

        # modes
        a("mode_fig", "&Figure Builder", lambda v: v and self.switch_mode(FIGURE), "Ctrl+Shift+F",
          "figure", "Figure mode: build figure rows and export a PDF", checkable=True)
        a("mode_cls", "&Classify Cells", lambda v: v and self.switch_mode(CLASSIFY), "Ctrl+Shift+K",
          "classify", "Classify mode: label every image with one key (e.g. positive / negative)",
          checkable=True)
        a("mode_ana", "&Analyze", lambda v: v and self.switch_mode(ANALYZE), "Ctrl+Shift+A",
          "analyze", "Analyze mode: masks, ROIs, colocalization (Pearson, Manders), measurements, "
          "object counts, line profiles", checkable=True)
        a("mode_plan", "&Plates && Slides", lambda v: v and self.set_plan(True), "Ctrl+Shift+W",
          "plate", "Plate plan (samples, conditions, stainings of the wells), slide storage "
          "and staining library", checkable=True)
        a("slides", "Slide &Storage", self.open_slides, None, "slides",
          "Your slide boxes: which coverslip (sample, condition, staining) is on which slide, "
          "and where")
        a("plato", "&PLATO – IN Cell Plate Analysis", lambda: self.open_plato(), None, "chart",
          "PLATO (part of DOMA): IN Cell Developer object exports per well – samples from the "
          "plate plan, statistics, graphs")
        a("mode_plato", "&PLATO", lambda v: v and self.open_plato(), "Ctrl+Alt+P", "chart",
          "PLATO mode (part of DOMA): IN Cell Developer plate exports – objects per well, "
          "statistics and graphs", checkable=True)
        grp = QtGui.QActionGroup(self)
        grp.setExclusive(True)
        grp.addAction(self.A["mode_fig"])
        grp.addAction(self.A["mode_cls"])
        grp.addAction(self.A["mode_ana"])
        grp.addAction(self.A["mode_plan"])
        grp.addAction(self.A["mode_plato"])
        a("samples", "Samples && &Conditions…", lambda: self.samples_dialog(), None, "samples",
          "Sample name, condition (treatment), well and time point of every image – "
          "tables and graphs use them instead of file / series")
        a("tour", "Interactive &Tour", lambda: self.start_tour(), "Shift+F1", "tour",
          "Walks you through the current mode step by step and shows what every part does")
        a("guide", "User &Guide", lambda: self.show_guide(), "Ctrl+F1", "help",
          "Chapters about every mode and workflow (figures, classify, analyze, counting, "
          "plate plans)")
        # File
        a("new", "&New Project", self.new_project, "Ctrl+N", "new")
        a("open_folder", "Open &Folder…", self.open_folder_dialog, ["Ctrl+Shift+O", "Ctrl+K"],
          "folder_add", "Add a folder to the Explorer (all ND2/LIF/CZI/TIFF files in it)")
        a("open_files", "&Open Files…", self.open_files_dialog, "Ctrl+O", "open_file")
        a("open_project", "Open &Project…", self.open_project_dialog, None, "folder",
          "Open a saved project (.doma file or figure_session.json)")
        a("project_library", "Project &Library\u2026", lambda: self.project_library_dialog(),
          "Ctrl+Alt+O", "folder",
          "All projects of this computer in one list (by date and name) \u2013 also when the "
          "drive with the images is not connected")
        a("save_project", "&Save Project", self.save_project, "Ctrl+S", None,
          "Save the project now (it is also saved automatically after every change)")
        a("save_project_as", "Save Project &As\u2026", self.save_project_as, "Ctrl+Shift+S", None,
          "Save the project as its own .doma file (e.g. a version before larger changes); "
          "double-click the file to open it again")
        a("check_updates", "Check for &Updates\u2026", lambda: self.check_updates(manual=True), None,
          "refresh", "Look for a newer version of DOMA and install it")
        a("update_auto", "Look for Updates at &Start",
          lambda v: settings().setValue("updates/online", "true" if v else "false"), None, None,
          "At every start DOMA asks GitHub whether a newer version was published "
          "(only this request leaves the computer)", checkable=True)
        a("update_now", "Update available", lambda: self.check_updates(manual=True), None,
          "refresh", "A newer version of DOMA is available \u2013 click to install it")
        a("remove_files", "&Remove from Project", self.remove_selected, None, "remove",
          "Remove the selected files / folders from the project (Del in the Explorer)")
        a("refresh", "&Refresh Explorer", lambda: self.ws.rescan(), "F5", "refresh",
          "Scan the folders again (new files)")
        a("collapse", "Collapse All", lambda: self.explorer.tree.collapseAll(), None, "collapse")
        a("export", "&Export PDF", self.export_pdf, ["Ctrl+E", "P"], "export_pdf",
          "Export the figure as PDF")
        a("clip", "Make &Clip\u2026", self.open_clip, "Ctrl+Alt+V", None,
          "A short movie of the time series (or a fly-through of the Z stack) as you see the "
          "image: MP4 / GIF / TIFF with time stamp (s, min, h, mm:ss \u2026), scale bar and title")
        a("img_info", "Image &Information && Metadata\u2026", lambda: self.show_image_info(),
          "Ctrl+Alt+I", None, "What the file says about the image: microscope type (confocal, "
          "spinning disk, widefield \u2026), objective, detector, pixel size, Z step, channels "
          "\u2013 and all metadata of the file as a searchable tree")
        a("export_pptx", "Export &PowerPoint\u2026", self.export_pptx, None, "export_pptx",
          "Export the figure as PowerPoint: every panel its own picture, editable titles, "
          "scale bars and annotations")
        a("layout", "Layout &Editor\u2026", self.open_layout, "Ctrl+Alt+L", "layout",
          "Arrange the panels of this figure freely on a page (journal column widths, A4, "
          "slides) and export as PDF, PowerPoint or image")
        a("open_pdf", "Open &Last PDF", self.open_last_pdf, "Ctrl+Shift+E", "open_pdf")
        a("open_out", "Open Output Fol&der", lambda: self._open_output(), None, "explorer")
        a("doma_folder", "DOMA &Folder\u2026", self.doma_folder_dialog, None, "folder",
          "The folder with all projects (Projects) and all results (Output/<project>)")
        a("move_to_doma", "&Move Project into the DOMA Folder\u2026",
          self.move_project_to_root, None, None,
          "Older projects live in 'Figure_Output' next to the images: move this one to "
          "Output/<name> in the DOMA folder")
        a("change_out", "&Change Output Folder…", self.change_output_dialog)
        a("quit", "E&xit", self.close, "Ctrl+Q")
        # Edit (figure)
        a("add", "&Add Panel", lambda: self.add_spec(False), ["Return", "Enter"], "add_panel",
          "Add the current preview as a figure row")
        a("add_next", "Add Panel && &Next Image", lambda: self.add_spec(True),
          ["Shift+Return", "Shift+Enter"], "add_next", "Add the panel and go to the next image")
        a("replace", "&Replace Selected Panel", self.replace_spec, "Ctrl+R", None,
          "Replace the selected panel with the current preview")
        a("delete", "&Delete Selected Panel", self._delete_key, ["Delete", "Backspace"], "trash")
        a("fig_undo", "&Undo", self.undo_figure, "Ctrl+Z", None,
          "Undo the last change of the figure list (add, delete, move, sections ...)")
        a("fig_redo", "&Redo", self.redo_figure, ["Ctrl+Y", "Ctrl+Shift+Z"], None,
          "Redo the last undone change")
        a("fig_new", "New &Figure\u2026", lambda: self.new_figure(), None, "add_panel",
          "Start another figure (PDF layout) in this project; the current one is kept")
        a("fig_dup", "D&uplicate Figure\u2026", lambda: self.new_figure(duplicate=True), None,
          None, "Copy the current figure (panels and sections) as a new figure")
        a("fig_rename", "Rena&me Figure\u2026", self.rename_figure)
        a("fig_clear", "C&lear Figure\u2026", self.clear_figure, None, "trash",
          "Remove all panels of this figure (optionally also the sections); Ctrl+Z restores them")
        a("fig_delete", "Delete Fi&gure\u2026", self.delete_figure)
        a("section", "New &Section…", self.add_section, "Ctrl+Shift+N", "section",
          "New section (condition) - new panels are added to it")
        a("auto", "&Auto Contrast", self.auto_all, "A")
        a("range", "Reset Slider &Range", self.reset_range, "R", None,
          "Fit the slider range to the intensities of this image")
        # View
        a("fit", "&Fit Image", self.reset_view, ["H", "0"], "fit")
        a("zoom_crop", "Zoom to &Crop", self.zoom_roi, "Z", "crop")
        a("actual", "&Actual Pixels (100 %)", self.zoom_100, "1", "actual",
          "Full resolution: 1 image pixel = 1 screen pixel")
        a("zoom_in", "Zoom &In", lambda: self.zoom_by(1.5), ["Ctrl++", "Ctrl+="], "zoom_in")
        a("zoom_out", "Zoom &Out", lambda: self.zoom_by(1 / 1.5), "Ctrl+-", "zoom_out")
        a("show_left", "&Explorer Panel", lambda v: self._toggle_side(0, v), "Ctrl+1",
          "panel_left", "Show / hide the Explorer", checkable=True)
        a("show_right", "&Settings Panel", lambda v: self._toggle_side(2, v), "Ctrl+2",
          "panel_right", "Show / hide the settings panel", checkable=True)
        # Image (figure)
        a("prev", "&Previous Image", lambda: self.step_item(-1), "Left", "prev")
        a("next", "&Next Image", lambda: self.step_item(1), "Right", "next")
        a("z_up", "Z &Up", lambda: self._z_key(1), ["Up"])
        a("z_down", "Z &Down", lambda: self._z_key(-1), ["Down"])
        a("t_next", "Next &Time Point", lambda: self._t_key(1), ["Shift+Right", "."])
        a("t_prev", "Previous T&ime Point", lambda: self._t_key(-1), ["Shift+Left", ","])
        a("mip", "&Maximum Projection", self._mip_key, "M")
        a("zstart", "Set Projection &Start to Current Plane", self.set_zmin, "[")
        a("zend", "Set Projection &End to Current Plane", self.set_zmax, "]")
        a("crop", "&Crop", lambda v: self.ck_roi.setChecked(v), "F", checkable=True)
        a("crop_bigger", "Crop &Larger", lambda: self.change_side(1.1), ["+", "="])
        a("crop_smaller", "Crop &Smaller", lambda: self.change_side(1 / 1.1), "-")
        a("exclude", "E&xclude Image from PDF", self.toggle_exclude, "X", "exclude",
          "Exclude this image (and go to the next) / include it again")
        # Classify
        for i in range(9):
            a(f"cat{i}", f"Category {i + 1}", lambda i=i: self.cls.label(i), cat_keys(i))
        a("cls_excl", "E&xclude Image", lambda: self.cls.label(EXCLUDED), "X", "exclude",
          "Exclude this image (e.g. debris) - not counted in N / %")
        a("cls_undo", "&Undo Last Label", lambda: self.cls.undo(), ["U", "Backspace", "Ctrl+Z"])
        a("cls_back", "&Back", lambda: self.cls.step(-1), "PgUp", "prev",
          "Previous image without labeling")
        a("cls_skip", "&Skip", lambda: self.cls.step(1), "PgDown", "next",
          "Next image without labeling")
        a("cls_next", "&Next Image", lambda: self.cls.next_image(), ["Return", "Enter", "Space"],
          None, "Next image (Enter or Space) – with 'Several categories per image': after "
          "switching the categories of this image on / off")
        a("cls_multi", "Se&veral Categories per Image",
          lambda v: self.cls.ck_multi.setChecked(v), None, None,
          "The category keys switch a category on / off (several per image), Enter or Space "
          "goes to the next image", checkable=True)
        a("cls_merge", "Show &Merge Panel (on Top)", lambda v: self.cls.ck_merge.setChecked(v),
          "Shift+M", None, "Merge of all shown channels as an extra panel above the channels",
          checkable=True)
        self.cls_layout_group = QtGui.QActionGroup(self)
        self.cls_layout_group.setExclusive(True)
        for code, lab in CLS_LAYOUTS:
            act = QtGui.QAction(f"Panels: {lab}", self)
            act.setCheckable(True)
            act.setChecked(code == "auto")
            act.setToolTip("How the channel panels are arranged (the merge is always on top)")
            act.triggered.connect(lambda _=False, c=code: self.cls.set_layout_mode(c))
            self.cls_layout_group.addAction(act)
            self.A[f"cls_layout_{code}"] = act
        a("cls_display", "Switch &Display (Color / Gray / Inverted)", lambda: self.cls.cycle_view(),
          "I", None, "Switches how the panels are shown: color, gray, inverted gray, "
          "inverted color (the arrow chooses directly)")
        self.cls_view_group = QtGui.QActionGroup(self)
        self.cls_view_group.setExclusive(True)
        for code, lab in CLS_VIEWS:
            act = QtGui.QAction(f"Display: {lab}", self)
            act.setCheckable(True)
            act.setChecked(code == "color")
            act.setToolTip(CLS_VIEW_TIPS[code])
            act.triggered.connect(lambda _=False, c=code: self.cls.set_view_mode(c))
            self.cls_view_group.addAction(act)
            self.A[f"cls_view_{code}"] = act
        a("cls_names", "Show / Hide &Names", lambda: self.cls.toggle_names(), "H")
        a("cls_3d", "&3D View of Every Stack", lambda v: self.cls.c3.set_on(v), "D", "cube",
          "Every image as a 3D volume rendered on the graphics card (rotate with the mouse); "
          "the settings and the viewing angle stay for the next images", checkable=True)
        a("cls_report", "PDF &Report (Labels + Comments)\u2026", lambda: self.cls.export_report(),
          "Ctrl+E", "export_pdf", "PDF with every image, its label and comment, and the "
          "summary per sample")
        a("cls_comment", "&Comment on This Image", lambda: self.cls.focus_comment(), "C", None,
          "Write a comment for the current image (Enter saves and returns to labelling)")
        a("cls_import", "&Import Old Results (Ergebnisse.csv)…", lambda: self.cls.import_old())
        a("cls_save", "Save &Summary (CSV)", lambda: self.cls.write_csv(announce=True))
        # Analyze
        for key, text, sc, ic, tool in (("ana_pan", "&Move / Zoom", "V", "pan", "pan"),
                                        ("ana_crop", "&Crop (Analyze Only This Part)", "F",
                                         "crop", "crop"),
                                        ("ana_rect", "&Rectangle ROI", "R", "roi_rect", "rect"),
                                        ("ana_ellipse", "&Ellipse ROI", "E", "roi_ellipse", "ellipse"),
                                        ("ana_poly", "&Polygon ROI", "G", "roi_poly", "poly"),
                                        ("ana_line", "&Line Profile", "L", "roi_line", "line")):
            a(key, text, lambda t=tool: self.ana.set_tool(t), sc, ic)
        a("ana_crop_bigger", "Crop L&arger", lambda: self.ana.change_crop_size(1.1),
          ["+", "="], None, "Make the crop 10 % larger (like in the Figure mode)")
        a("ana_crop_smaller", "Crop S&maller", lambda: self.ana.change_crop_size(1 / 1.1), "-",
          None, "Make the crop 10 % smaller")
        a("ana_zoom_crop", "&Zoom to Crop", lambda: self.ana.zoom_crop(), "Z", "crop",
          "Show the crop large")
        a("ana_uncrop", "&Remove Crop", lambda: self.ana.remove_crop(), None, None,
          "Analyze the whole image again")
        a("ana_del", "&Delete Selected ROI", self._delete_key, ["Delete", "Backspace"], "trash")
        a("ana_clear", "Clear All ROIs", lambda: self.ana.clear_rois())
        a("ana_copy", "Copy ROIs to All Images", lambda: self.ana.copy_rois_to_all())
        a("ana_coloc", "&Colocalization", lambda: self.ana.run_task("coloc"), "C", "analyze",
          "Pearson, Spearman, Manders M1/M2 (Costes thresholds), overlap")
        a("ana_measure", "&Measure Intensity", lambda: self.ana.run_task("measure"), "Ctrl+M",
          "measure",
          "Area, mean, integrated density, min / max of every channel")
        a("ana_objects", "Count &Objects", lambda: self.ana.run_task("objects"), "Ctrl+Shift+M",
          "objects", "Separate the mask into objects and measure them (Analyze Particles)")
        a("ana_contacts", "Contact &Sites", lambda: self.ana.run_task("contacts"), "K",
          "contacts", "Contact sites between two channels (thresholds like Fiji, AND of the "
          "masks, 2D or 3D) – area / volume, number of sites, % in contact")
        a("ana_auto", "&Auto Contrast", lambda: self.ana.auto_contrast(), "A")
        a("ana_fit", "&Fit Image", lambda: self.ana.reset_view(), ["H", "0"], "fit")
        a("ana_rim", "&Rim Enrichment", lambda: self.ana.run_task("rim"), None, "roi_ellipse",
          "Signal at the border of every object relative to a ring outside (e.g. at a membrane)")
        a("ana_profile", "&Line Profile", lambda: self.ana.set_task("profile"), None, "roi_line",
          "Intensity of every channel along a line")
        a("ana_batch", "&Batch Analysis\u2026", lambda: self.ana.batch_dialog(), "Ctrl+Shift+B",
          "analyze", "Run the analysis on every image and save CSV files per image and sample")
        a("ana_save", "&Save Results Table\u2026", lambda: self.ana.save_results())
        a("ana_mask", "Save &Mask as TIFF", lambda: self.ana.save_mask(), None, "mask")
        # 3D / preview
        a("view3d", "&3D View\u2026", self.open_3d, "Ctrl+3", "cube",
          "3D volume rendering and orthogonal views of the current Z-stack")
        a("sections", "&Section View\u2026", self.open_sections, "Ctrl+4", "grid",
          "XY plane with the orthogonal XZ and YZ slices through a crosshair (like Imaris "
          "'Section') \u2013 check where a signal sits in Z")
        a("pdf_preview", "PDF &Layout Preview\u2026", self.pdf_preview, "Ctrl+Shift+L", "preview",
          "Show the PDF pages before exporting")
        a("decon", "&Deconvolution\u2026", lambda: self.open_deconvolution(), None, "decon",
          "Richardson\u2013Lucy deconvolution of Z-stacks with a theoretical (Gibson\u2013Lanni) "
          "or measured PSF; report with methods text")
        a("tables", "&Tables\u2026", lambda: self.open_tables(), "Ctrl+Shift+D", "table",
          "Show result tables (measurements, colocalization, objects, classification) "
          "of this session and of the project folder")
        a("cls_reset", "&Reset All Labels\u2026", lambda: self.cls.reset_labels(), None, "trash",
          "Delete all labels of this project (CSV backup, U = undo)")
        # Tools
        a("exp_plane", "Export Current &Plane as TIFF", lambda: self.quick_export(False),
          "Ctrl+T", "tiff", "Raw TIFF of the current plane (or projection), all channels")
        a("exp_crop", "Export Current &Crop as TIFF", lambda: self.quick_export(True),
          "Ctrl+Shift+T", "crop", "Raw TIFF of the crop area, all channels")
        # clipboard (like Fiji's Edit > Copy to System, which many people put on Q)
        a("copy_view", "&Copy Image to Clipboard", self.copy_view, "Q", "copy",
          "Copies the image as it is shown (contrast, colours) to the clipboard \u2013 the "
          "merge or the channel of the large view, only the crop if it is on. Paste it with "
          "Ctrl+V into PowerPoint, Word, Illustrator, Inkscape \u2026")
        a("copy_row", "Copy All &Panels to Clipboard", self.copy_row, "Shift+Q", "copy",
          "Every channel and the merge side by side, as in the PDF row (white gaps)")
        a("copy_sb", "Copied Images with &Scale Bar", self._on_copy_sb, None, None,
          "Draws the scale bar (Figure settings) into copied images", checkable=True)
        self.m_copy_ch = QtWidgets.QMenu("Copy C&hannel to Clipboard", self)
        self.m_copy_ch.setIcon(icon("copy"))
        self.m_copy_ch.aboutToShow.connect(lambda: self._fill_copy_menu(self.m_copy_ch))
        a("exp_batch", "&Batch Export TIFF…", self.export_tiff_dialog, "Ctrl+B", "tiff",
          "Max projections, single planes or Z-stacks of many images as TIFF")
        # Help
        a("help", "&Keyboard Shortcuts", self.show_help, "F1", "help")
        # auto contrast: background suppression (all modes)
        from . import core as _core
        _core.AUTO.update(load_auto_settings())
        self.bg_group = QtGui.QActionGroup(self)
        self.bg_group.setExclusive(True)
        self.bg_menu = QtWidgets.QMenu("Auto Contrast: &Background Suppression", self)
        self.bg_menu.setToolTipsVisible(True)
        descr = {"off": "Off \u2013 darkest 0.1 % black (classic, background stays grey)",
                 "low": "Low \u2013 black = background level",
                 "medium": "Medium \u2013 black = background + 1 \u00d7 noise (default)",
                 "high": "High \u2013 black = background + 2 \u00d7 noise",
                 "max": "Very high \u2013 black = background + 3 \u00d7 noise"}
        cur = _core.auto_preset()
        for code, label, _k in _core.BG_LEVELS:
            act = QtGui.QAction(descr[code], self)
            act.setCheckable(True)
            act.setChecked(code == cur)
            act.setProperty("palette_title", f"Background Suppression: {label}")
            act.setToolTip("How much background noise the auto contrast removes")
            act.triggered.connect(lambda _=False, c=code: self.set_auto_bg(c))
            self.bg_group.addAction(act)
            self.bg_menu.addAction(act)
            self.A[f"bg_{code}"] = act
        self.act_bg_custom = QtGui.QAction("Custom", self)
        self.act_bg_custom.setCheckable(True)
        self.act_bg_custom.triggered.connect(lambda: self.auto_settings_dialog())
        self.bg_group.addAction(self.act_bg_custom)
        self.bg_menu.addAction(self.act_bg_custom)
        self.bg_menu.addSeparator()
        a("auto_settings", "Auto Contrast &Settings\u2026", lambda: self.auto_settings_dialog(),
          None, None, "How the auto contrast sets black and white (algorithm, values of this "
          "image) \u2013 adjustable: background + k \u00d7 noise, percentiles, saturation")
        self.bg_menu.addAction(self.A["auto_settings"])
        self._sync_bg_actions()
        # scale bar: each panel / each section / all panels (also the combo 'Scale bar for')
        self.sbmode_group = QtGui.QActionGroup(self)
        self.sbmode_group.setExclusive(True)
        for code, lab in SB_MODES:
            act = QtGui.QAction(f"Scale Bar: {lab}", self)
            act.setCheckable(True)
            act.setChecked(code == "panel")
            act.setToolTip("Which panels share the scale bar (length, position, colour)")
            act.triggered.connect(lambda _=False, c=code: self.set_sb_mode(c))
            self.sbmode_group.addAction(act)
            self.A[f"sbmode_{code}"] = act
        a("search", "&Search Functions\u2026", self.open_palette, ["Ctrl+F", "Ctrl+Shift+P"],
          "search", "Find and run any function by name or keyword (English or German), "
          "jump to settings and figures")
        a("about", f"&About {APP_NAME}", self.show_about)
        self.A["update_auto"].blockSignals(True)
        self.A["update_auto"].setChecked(
            str(settings().value("updates/online", "true")).lower() != "false")
        self.A["update_auto"].blockSignals(False)
        for k in ("show_left", "show_right"):
            self.A[k].blockSignals(True)
            self.A[k].setChecked(True)
            self.A[k].blockSignals(False)
        self.A["copy_sb"].blockSignals(True)
        self.A["copy_sb"].setChecked(str(settings().value("copy/scalebar", "true")).lower()
                                     in ("true", "1"))
        self.A["copy_sb"].blockSignals(False)

    FIG_ONLY = ("fig_undo", "fig_redo", "add", "add_next", "replace", "delete", "section", "auto",
                "range", "fit",
                "zoom_crop", "actual", "zoom_in", "zoom_out",
                "crop", "crop_bigger", "crop_smaller", "exclude", "export", "pdf_preview",
                "export_pptx", "layout",
                "sbmode_panel", "sbmode_section", "sbmode_all")
    ANA_ONLY = ("ana_pan", "ana_crop", "ana_crop_bigger", "ana_crop_smaller", "ana_zoom_crop",
                "ana_uncrop", "ana_rect", "ana_ellipse", "ana_poly", "ana_line",
                "ana_del", "ana_clear", "ana_copy", "ana_coloc", "ana_measure", "ana_objects",
                "ana_contacts", "ana_rim", "ana_profile", "ana_auto",
                "ana_fit", "ana_batch", "ana_save", "ana_mask")
    CLS_ONLY = tuple(f"cat{i}" for i in range(9)) + ("cls_excl", "cls_undo", "cls_back",
                                                     "cls_skip", "cls_next", "cls_names",
                                                     "cls_comment", "cls_report", "cls_merge",
                                                     "cls_display", "cls_3d")
    NEEDS_ITEMS = ("remove_files", "z_up", "z_down", "t_next", "t_prev", "mip", "exp_plane", "exp_crop", "exp_batch",
                   "view3d", "sections", "decon", "copy_view", "copy_row")

    def _build_menus(self):
        mb = self.menuBar()
        m = mb.addMenu("&File")
        for k in ("new", "open_folder", "open_files", "open_project", "project_library"):
            m.addAction(self.A[k])
        self.m_recent = m.addMenu("Recent &Projects")
        self.m_recent.aboutToShow.connect(self._fill_recent_menu)
        m.addSeparator()
        m.addAction(self.A["save_project"])
        m.addAction(self.A["save_project_as"])
        m.addSeparator()
        m.addAction(self.A["remove_files"])
        m.addAction(self.A["refresh"])
        m.addSeparator()
        for k in ("export", "export_pptx", "pdf_preview", "layout", "open_pdf", "open_out",
                  "change_out", "doma_folder", "move_to_doma"):
            m.addAction(self.A[k])
        m.addSeparator()
        m.addAction(self.A["quit"])
        m = mb.addMenu("&Edit")
        m.addAction(self.A["fig_undo"])
        m.addAction(self.A["fig_redo"])
        m.addSeparator()
        m.addAction(self.A["copy_view"])
        m.addAction(self.A["copy_row"])
        m.addMenu(self.m_copy_ch)
        m.addAction(self.A["copy_sb"])
        m.addSeparator()
        for k in ("add", "add_next", "replace", "delete"):
            m.addAction(self.A[k])
        m.addSeparator()
        m.addAction(self.A["section"])
        m.addSeparator()
        for k in ("fig_new", "fig_dup", "fig_rename", "fig_clear", "fig_delete"):
            m.addAction(self.A[k])
        m.addSeparator()
        sm = m.addMenu("Scale &Bar For")
        for code, _ in SB_MODES:
            sm.addAction(self.A[f"sbmode_{code}"])
        m.addSeparator()
        m.addAction(self.A["auto"])
        m.addAction(self.A["range"])
        self.m_edit = m
        m = mb.addMenu("&View")
        m.addAction(self.A["mode_fig"])
        m.addAction(self.A["mode_cls"])
        m.addAction(self.A["mode_ana"])
        m.addAction(self.A["mode_plan"])
        m.addAction(self.A["mode_plato"])
        m.addSeparator()
        m.addAction(self.A["view3d"])
        m.addAction(self.A["sections"])
        m.addAction(self.A["tables"])
        m.addAction(self.A["pdf_preview"])
        m.addAction(self.A["layout"])
        m.addSeparator()
        for k in ("fit", "zoom_crop", "actual", "zoom_in", "zoom_out"):
            m.addAction(self.A[k])
        m.addSeparator()
        m.addAction(self.A["show_left"])
        m.addAction(self.A["show_right"])
        m.addSeparator()
        m.addMenu(self.bg_menu)
        m.addAction(self.A["auto_settings"])
        m = mb.addMenu("&Image")
        for k in ("prev", "next"):
            m.addAction(self.A[k])
        m.addSeparator()
        for k in ("z_up", "z_down", "t_next", "t_prev", "mip", "zstart", "zend"):
            m.addAction(self.A[k])
        m.addSeparator()
        for k in ("crop", "crop_bigger", "crop_smaller"):
            m.addAction(self.A[k])
        m.addSeparator()
        mz = m.addMenu("&Z Order")
        mz.setToolTipsVisible(True)
        mz.aboutToShow.connect(lambda mz=mz: self._fill_z_menu(mz))
        self.m_zorder = mz
        act = m.addAction("Channel &Colours from the File", self.reset_channel_colors)
        act.setToolTip("Colours from the channel names (GFP, mCherry, DAPI …), the colours "
                       "stored in the file or the wavelengths – also for colours set by hand")
        m.addSeparator()
        m.addAction(self.A["clip"])
        m.addAction(self.A["img_info"])
        m.addSeparator()
        m.addAction(self.A["exclude"])
        self.m_image = m
        m = mb.addMenu("&Classify")
        self.m_cls_cats = m
        self._cls_menu_static = []
        for k in ("cls_excl", "cls_undo", "cls_back", "cls_skip", "cls_next", "cls_names",
                  "cls_comment", "cls_3d"):
            self._cls_menu_static.append(k)
        self.m_classify = m
        self.update_classify_actions()
        m = mb.addMenu("&Analyze")
        for k in ("ana_pan", "ana_crop", "ana_rect", "ana_ellipse", "ana_poly", "ana_line"):
            m.addAction(self.A[k])
        m.addSeparator()
        for k in ("ana_crop_bigger", "ana_crop_smaller", "ana_zoom_crop", "ana_uncrop"):
            m.addAction(self.A[k])
        m.addSeparator()
        for k in ("ana_del", "ana_clear", "ana_copy"):
            m.addAction(self.A[k])
        m.addSeparator()
        for k in ("ana_contacts", "ana_coloc", "ana_objects", "ana_measure", "ana_rim",
                  "ana_profile", "ana_batch"):
            m.addAction(self.A[k])
        m.addSeparator()
        for k in ("prev", "next", "z_up", "z_down", "t_next", "t_prev", "mip", "ana_auto",
                  "ana_fit"):
            m.addAction(self.A[k])
        m.addSeparator()
        m.addAction(self.A["samples"])
        m.addAction(self.A["ana_save"])
        m.addAction(self.A["tables"])
        m.addAction(self.A["decon"])
        m.addAction(self.A["ana_mask"])
        self.m_analyze = m
        m = mb.addMenu("&Tools")
        m.addAction(self.A["view3d"])
        m.addAction(self.A["sections"])
        m.addAction(self.A["tables"])
        m.addAction(self.A["decon"])
        m.addSeparator()
        for k in ("exp_plane", "exp_crop", "exp_batch"):
            m.addAction(self.A[k])
        m.addAction("Restore Channel Info of TIFF Crops\u2026", self._restore_crop_tags)
        m.addSeparator()
        m.addAction(self.A["plato"])
        m = mb.addMenu("&Plates")
        m.addAction("&New Plate Plan", lambda: self.labbook.new_entry())
        m.addSeparator()
        from .plate import SECTIONS
        for i, (code, text, _ic, _tip) in enumerate(SECTIONS):
            act = m.addAction(text, lambda c=code: self.plan_page.set_section(c))
            act.setShortcut(QtGui.QKeySequence(f"Alt+{i + 1}"))
            act.setShortcutContext(Qt.WidgetShortcut)
        m.addAction(self.A["slides"])
        m.addAction("New &Coverslips\u2026 (Slide Storage)", lambda: self.palette_plan("coverslips"))
        m.addAction("Staining &Library", lambda: self.labbook.show_library())
        m.addAction(self.A["plato"])
        m.addSeparator()
        m.addAction("C&overslips from Selected Wells", lambda: (
            self.plan_page.set_section("plates"), self.plan_page.make_coverslips()))
        m.addSeparator()
        for entry in (("New &Plate…", lambda: self.plan_page.new_plate()),
                      ("&Duplicate Plate", lambda: self.plan_page.duplicate_plate()),
                      ("&Rename Plate…", lambda: self.plan_page.rename_plate()),
                      ("Delete Plate", lambda: self.plan_page.delete_plate()), None,
                      ("&Open Plan File…", lambda: self.plan_page.open_plan()),
                      ("Add Plates from File…", lambda: self.plan_page.load_template()),
                      ("&Save Plan As…", lambda: self.plan_page.save_template()), None,
                      ("Export Plates as &PDF…", lambda: self.plan_page.export_pdf()),
                      ("Export Plates as &CSV…", lambda: self.plan_page.export_csv()),
                      ("Copy Plate as &Picture", lambda: self.plan_page.copy_picture()), None,
                      ("&Link Images to the Plates…", lambda: self.samples_dialog(link=True))):
            if entry is None:
                m.addSeparator()
            else:
                m.addAction(*entry)
        m.menuAction().setVisible(False)
        self.m_plan = m
        # PLATO's menus (one menu bar for the whole window; shown in the PLATO mode)
        self.m_plato = mb.addMenu("&PLATO")
        self.m_plato.menuAction().setVisible(False)
        m = mb.addMenu("&Help")
        m.addAction(self.A["tour"])
        m.addAction(self.A["guide"])
        act = m.addAction("&Explanations on Hover")
        act.setCheckable(True)
        act.setChecked(str(settings().value("help/explain", "true")).lower() != "false")
        act.setToolTip("Rest the mouse on any control to see what it does")
        act.toggled.connect(self._set_explanations)
        self.act_explain = act
        m.addSeparator()
        m.addAction("Error &Log…", self.open_error_log)
        m.addAction(self.A["search"])
        m.addAction(self.A["help"])
        m.addSeparator()
        m.addAction(self.A["check_updates"])
        from . import updater as _upd
        if _upd.github_repo():
            m.addAction(self.A["update_auto"])
        m.addAction(self.A["about"])

    # ================================================================== Z order
    def _z_push(self):
        """Project settings -> the readers (every mode reads planes through them)."""
        from .readers import Z_ORDER, z_key
        Z_ORDER["auto"] = bool(self.z_auto)
        Z_ORDER["upright"] = bool(self.z_upright)
        Z_ORDER["overrides"] = {z_key(k): v for k, v in self.z_order.items()}

    def _z_info(self, path, p):
        infos = self.ws.series_infos(path)
        return infos[p] if infos and p < len(infos) else None

    def _z_flip_of(self, path, p):
        from .readers import z_flipped
        return bool(z_flipped(path, p, self._z_info(path, p)))

    def _all_specs(self):
        out, seen = [], set()
        for s in list(self.specs) + [s for f in self.figures for s in (f.get("specs") or [])]:
            if id(s) not in seen:
                seen.add(id(s))
                out.append(s)
        return out

    def _z_convert_specs(self):
        """Figure rows keep showing the same physical planes when the Z order of their file
        changes (rows of older projects were made in the recorded order)."""
        changed = False
        for sp in self._all_specs():
            try:
                p = int(sp.get("series", 0))
                info = self._z_info(sp["file"], p)
                if info is None or info.n_z < 2:
                    continue
                now = self._z_flip_of(sp["file"], p)
                if bool(sp.get("zflip", False)) == now:
                    continue
                n = info.n_z
                z, z0, z1 = int(sp.get("z", 0)), int(sp.get("zmin", 0)), int(sp.get("zmax", n - 1))
                sp["z"] = n - 1 - z
                sp["zmin"], sp["zmax"] = n - 1 - z1, n - 1 - z0
                sp["zflip"] = now
                changed = True
            except Exception:
                traceback.print_exc()
        if changed:
            self._save()
        return changed

    def _z_change(self, fn):
        """Applies a change of the Z order settings: caches, figure rows and the current view
        follow, so the same physical plane stays on screen."""
        cur = self.cur
        before = self._z_flip_of(*cur) if cur else None
        fn()
        self._z_push()
        self._z_convert_specs()
        self.free_memory(keep_current=False)
        try:
            ld = self.ana.loader
            with ld._lock:
                ld._cache.clear()
        except Exception:
            pass
        if cur:
            after = self._z_flip_of(*cur)
            if before != after and self.n_z > 1:
                n = self.n_z
                self.z = n - 1 - self.z
                self.zmin, self.zmax = n - 1 - self.zmax, n - 1 - self.zmin
                self._sync_z()
            self.update_header()
            self.schedule_render()
            if self.mode == ANALYZE:
                try:
                    self.ana.show(*cur)
                except Exception:
                    pass
            elif self.mode == CLASSIFY:
                try:
                    self.cls.show_current()
                except Exception:
                    pass
        self._save()

    def z_set_auto(self, on):
        self._z_change(lambda: setattr(self, "z_auto", bool(on)))
        self.status("Z order: " + ("plane 1 at the glass, from the file" if on else
                                   "as recorded (automatic correction off)"), "ok", 6000)

    def z_set_upright(self, on):
        self._z_change(lambda: setattr(self, "z_upright", bool(on)))
        self.status("Microscope: " + ("upright – the glass is above the cells" if on else
                                      "inverted – the glass is below the cells"), "ok", 6000)

    def z_flip_files(self, paths, flip=None):
        """Reverses the Z order of these files (flip=None: the opposite of the first one)."""
        from .readers import z_auto_flip
        paths = [str(x) for x in paths]
        if not paths:
            return
        if flip is None:
            flip = not self._z_flip_of(paths[0], 0)

        def apply():
            for f in paths:
                auto = z_auto_flip(self._z_info(f, 0))
                if bool(flip) == bool(auto):
                    self.z_order.pop(f, None)            # = automatic again
                else:
                    self.z_order[f] = "flipped" if flip else "recorded"
        self._z_change(apply)
        what = Path(paths[0]).name if len(paths) == 1 else f"{len(paths)} files"
        self.status(f"Z order of {what}: " + ("reversed" if flip else "as recorded") +
                    " – plane 1 is " + ("the last recorded plane" if flip else
                                        "the first recorded plane"), "ok", 6000)

    def z_reset_files(self, paths):
        self._z_change(lambda: [self.z_order.pop(str(f), None) for f in paths])
        self.status("Z order: automatic again", "ok", 4000)

    def _z_tell(self, path, p, info):
        """Says once per file when DOMA shows a stack in reverse order."""
        if info is None or info.n_z < 2 or path in self._z_told:
            return
        from .readers import z_auto_flip, z_direction_text, z_key
        if z_auto_flip(info) and z_key(path) not in {z_key(k) for k in self.z_order}:
            self._z_told.add(path)
            self.status(f"Z order reversed automatically ({z_direction_text(info)}): plane 1 "
                        "is at the glass. Image › Z Order to change it.", "info", 8000)

    def _fill_z_menu(self, m):
        from .readers import z_direction_text
        m.clear()
        a = m.addAction("Plane 1 at the Glass (Automatic from the File)")
        a.setCheckable(True)
        a.setChecked(self.z_auto)
        a.toggled.connect(self.z_set_auto)
        a = m.addAction("Upright Microscope (Glass Above the Cells)")
        a.setCheckable(True)
        a.setChecked(self.z_upright)
        a.toggled.connect(self.z_set_upright)
        m.addSeparator()
        cur = self.cur
        info = self._z_info(*cur) if cur else None
        a = m.addAction("Reverse Z Order of This File")
        a.setCheckable(True)
        a.setEnabled(bool(info and info.n_z > 1))
        a.setChecked(bool(cur and self._z_flip_of(*cur)))
        a.toggled.connect(lambda on: cur and self.z_flip_files([cur[0]], on))
        a = m.addAction("Automatic for This File")
        a.setEnabled(bool(cur and cur[0] in self.z_order))
        a.triggered.connect(lambda: cur and self.z_reset_files([cur[0]]))
        m.addSeparator()
        if info is not None and info.n_z > 1:
            state = "reversed" if self._z_flip_of(*cur) else "as recorded"
            how = "set by hand" if cur[0] in self.z_order else \
                "automatic" if self.z_auto else "automatic correction off"
            txt = f"This file: {z_direction_text(info)} – shown {state} ({how})"
        else:
            txt = "This image has no Z-stack"
        a = m.addAction(txt)
        a.setEnabled(False)

    def _set_explanations(self, on):
        from . import helptips
        helptips.set_enabled(on)
        settings().setValue("help/explain", "true" if on else "false")
        self.status("Explanations on hover " + ("on – rest the mouse on any control"
                                                if on else "off (the short tips stay)"),
                    "info", 4000)

    def cls_hint(self):
        if self.mode != CLASSIFY:
            return
        if getattr(self.cls, "c3", None) is not None and self.cls.c3.on:
            first = ("→ / ← / 1–9: category on / off  ·  Enter / Space: next" if self.cls.multi
                     else "→ / ← / 1–9: label")
            self.lbl_hint.setText(first + "  ·  X: exclude  ·  U: undo  ·  Drag: rotate  ·  "
                                  "Right drag: move  ·  Wheel: zoom  ·  ↑ / ↓: tilt  ·  "
                                  "M: rendering  ·  D: 2D  ·  Q: copy")
        elif self.cls.multi:
            self.lbl_hint.setText("→ / ← / 1–9: category on / off  ·  Enter / Space: next  ·  "
                                  "X: exclude  ·  U: undo  ·  Wheel: Z  ·  M: projection  ·  "
                                  "I: display  ·  Q: copy")
        else:
            self.lbl_hint.setText("→ / ← / 1–9: label  ·  X: exclude  ·  "
                                  "U: undo  ·  Wheel: Z  ·  M: projection  ·  I: display  ·  "
                                  "H: names  ·  Q: copy")

    def update_classify_actions(self):
        """Category names -> menu entries / enabled shortcuts."""
        cats = self.cls.categories
        m = self.m_classify
        m.clear()
        for i in range(9):
            act = self.A[f"cat{i}"]
            if i < len(cats):
                act.setText(f"{cats[i]}")
                act.setIcon(_dot_icon(CAT_COLORS[i % len(CAT_COLORS)]))
                m.addAction(act)
        m.addSeparator()
        for k in self._cls_menu_static:
            m.addAction(self.A[k])
        m.addSeparator()
        m.addAction(self.A["samples"])
        self.A["cls_multi"].blockSignals(True)
        self.A["cls_multi"].setChecked(self.cls.multi)
        self.A["cls_multi"].blockSignals(False)
        m.addAction(self.A["cls_multi"])
        m.addSeparator()
        m.addAction(self.A["cls_merge"])
        sub = m.addMenu("&Display")
        for code, _ in CLS_VIEWS:
            sub.addAction(self.A[f"cls_view_{code}"])
        sub.addSeparator()
        sub.addAction(self.A["cls_display"])
        sub = m.addMenu("&Panel Layout")
        for code, _ in CLS_LAYOUTS:
            sub.addAction(self.A[f"cls_layout_{code}"])
        self.cls._sync_view_actions()
        m.addAction(self.A["mip"])
        m.addSeparator()
        m.addAction(self.A["cls_report"])
        m.addSeparator()
        m.addAction(self.A["cls_import"])
        m.addAction(self.A["cls_save"])
        m.addAction(self.A["tables"])
        m.addSeparator()
        m.addAction(self.A["cls_reset"])
        self._apply_mode_actions()

    def _build_toolbar(self):
        tb = QtWidgets.QToolBar("Main")
        tb.setObjectName("main_toolbar")
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setIconSize(QtCore.QSize(20, 20))
        self.addToolBar(Qt.TopToolBarArea, tb)
        self._fig_buttons, self._cls_buttons, self._ana_buttons = [], [], []
        self._tb_text = []          # (priority, button): labels hidden first when space is short
        prio = {"exp_batch": 1, "tables": 2, "view3d": 2, "open_folder": 3, "add_next": 4,
                "ana_batch": 4, "cls_undo": 4, "cls_report": 3, "ana_measure": 5, "ana_coloc": 5,
                "add": 6,
                "export": 7}

        def btn(key, text=False, obj=None, menu=None, group=None):
            b = QtWidgets.QToolButton()
            b.setDefaultAction(self.A[key])
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if text else Qt.ToolButtonIconOnly)
            b.setAutoRaise(True)
            b.setFocusPolicy(Qt.NoFocus)
            if obj:
                b.setObjectName(obj)
            if menu is not None:
                b.setMenu(menu)
                b.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup)
            act = tb.addWidget(b)
            if group is not None:
                group.append(act)
            if text and key in prio:
                self._tb_text.append((prio[key], b))
            return b

        self.A["mode_fig"].setIconText("Figure")
        self.A["mode_cls"].setIconText("Classify")
        btn("mode_fig", True, "tb_mode")
        btn("mode_cls", True, "tb_mode")
        self.A["mode_ana"].setIconText("Analyze")
        btn("mode_ana", True, "tb_mode")
        self.A["mode_plan"].setIconText("Plates")
        btn("mode_plan", True, "tb_mode")
        self.A["slides"].setIconText("Slides")
        btn("slides", True)
        self.A["mode_plato"].setIconText("PLATO")
        btn("mode_plato", True, "tb_mode")
        tb.addSeparator()
        open_menu = QtWidgets.QMenu(self)
        for k in ("open_folder", "open_files", "open_project", "project_library"):
            open_menu.addAction(self.A[k])
        open_menu.addSeparator()
        open_menu.addAction(self.A["new"])
        self.A["open_folder"].setIconText("Open")
        btn("open_folder", True, None, open_menu)
        tb.addSeparator()
        fg = self._fig_buttons
        btn("prev", group=fg)
        btn("next", group=fg)
        btn("exclude", group=fg)
        fg.append(tb.addSeparator())
        self.A["add"].setIconText("Add Panel")
        self.A["add_next"].setIconText("Add && Next")
        self.A["export"].setIconText("Export PDF")
        btn("add", True, "tb_add", group=fg)
        btn("add_next", True, "tb_add", group=fg)
        btn("section", group=fg)
        fg.append(tb.addSeparator())
        btn("pdf_preview", group=fg)
        btn("layout", group=fg)
        m_exp = QtWidgets.QMenu(self)
        for k in ("export", "export_pptx", "layout"):
            m_exp.addAction(self.A[k])
        btn("export", True, "tb_export", m_exp, group=fg)
        btn("open_pdf", group=fg)
        cg = self._cls_buttons
        btn("cls_back", group=cg)
        btn("cls_skip", group=cg)
        self.A["cls_undo"].setIconText("Undo")
        btn("cls_undo", True, None, group=cg)
        self.A["cls_report"].setIconText("Report")
        btn("cls_report", True, None, group=cg)
        self.A["cls_merge"].setIconText("Merge")
        btn("cls_merge", True, None, group=cg)
        self.A["cls_display"].setIconText("Display")
        lm = QtWidgets.QMenu(self)
        lm.addSection("Display")
        for code, _ in CLS_VIEWS:
            lm.addAction(self.A[f"cls_view_{code}"])
        lm.addSection("Panel layout")
        for code, _ in CLS_LAYOUTS:
            lm.addAction(self.A[f"cls_layout_{code}"])
        btn("cls_display", True, None, menu=lm, group=cg)
        cg.append(tb.addSeparator())
        ag = self._ana_buttons
        btn("prev", group=ag)
        btn("next", group=ag)
        ag.append(tb.addSeparator())
        self.A["ana_coloc"].setIconText("Colocalization")
        self.A["ana_measure"].setIconText("Measure")
        self.A["ana_batch"].setIconText("Batch")
        btn("ana_coloc", True, None, group=ag)
        btn("ana_measure", True, None, group=ag)
        btn("ana_objects", group=ag)
        btn("ana_contacts", group=ag)
        btn("ana_batch", True, None, group=ag)
        ag.append(tb.addSeparator())
        self.A["view3d"].setIconText("3D")
        btn("view3d", True)
        self.A["sections"].setIconText("Sections")
        btn("sections", True)
        self.A["tables"].setIconText("Tables")
        btn("tables", True)
        self.A["exp_batch"].setIconText("Export TIFF")
        tif_menu = QtWidgets.QMenu(self)
        for k in ("exp_plane", "exp_crop", "exp_batch"):
            tif_menu.addAction(self.A[k])
        btn("exp_batch", True, None, tif_menu)
        btn("open_out")
        spacer = QtWidgets.QWidget()
        spacer.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        tb.addWidget(spacer)
        btn("search")
        btn("show_left")
        btn("show_right")
        btn("help")
        self.toolbar = tb
        self._tb_text.sort(key=lambda t: t[0])
        self._tb_timer = QtCore.QTimer(self, singleShot=True, interval=0)
        self._tb_timer.timeout.connect(self._fit_toolbar)

    def _fit_toolbar(self):
        """Shows the button labels as long as everything fits into the toolbar; otherwise the
        labels of the less important buttons are hidden (icon + tooltip only), so that no
        button disappears into the overflow menu."""
        tb = getattr(self, "toolbar", None)
        if tb is None:
            return
        for _, b in self._tb_text:
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        need = 0
        for act in tb.actions():
            if not act.isVisible():
                continue
            if act.isSeparator():
                need += 9
                continue
            w = tb.widgetForAction(act)
            if w is not None:
                need += max(w.sizeHint().width(), w.minimumSizeHint().width()) + 1
        avail = tb.width() - 24
        for _, b in self._tb_text:
            if need <= avail:
                break
            act = next((a for a in tb.actions() if tb.widgetForAction(a) is b), None)
            if act is None or not act.isVisible():
                continue
            before = b.sizeHint().width()
            b.setToolButtonStyle(Qt.ToolButtonIconOnly)
            need -= before - b.sizeHint().width()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if hasattr(self, "_tb_timer"):
            self._tb_timer.start()

    # ================================================================== layout
    def _build_ui(self):
        # ---- left: Explorer + (figure list | classification summary)
        self.explorer = ExplorerPanel(self.ws, [self.A["open_folder"], self.A["open_files"],
                                                self.A["refresh"], self.A["collapse"]])
        self.explorer.tree.activated.connect(self._on_explorer_open)
        self.explorer.tree.context_requested.connect(self._explorer_menu)
        self.explorer.tree.delete_pressed.connect(self.remove_selected)
        self.explorer.is_compatible = self._is_compatible
        self.explorer.incompatible_text = self._incompatible_text

        self.list_panels = PanelTree()
        self.list_panels.setObjectName("panels")
        self.list_panels.setToolTip("Drag a COLLAPSED section: it moves together with its panels.\n"
                                    "Drag an EXPANDED section heading: it moves alone and splits the "
                                    "panels at the drop position.\n"
                                    "Drag a panel: between other panels, or onto a section heading.\n"
                                    "Double-click a panel: edit  \u00b7  double-click a section: rename")
        self.list_panels.setTextElideMode(Qt.ElideMiddle)
        self.list_panels.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list_panels.setMinimumWidth(60)
        self.list_panels.itemDoubleClicked.connect(lambda it, col=0: self._on_panel_dclick(it))
        self.list_panels.currentItemChanged.connect(self._on_panel_current)
        self.list_panels.moved.connect(self.move_entry)
        self.list_panels.itemCollapsed.connect(lambda it: self._set_collapsed(it, True))
        self.list_panels.itemExpanded.connect(lambda it: self._set_collapsed(it, False))
        self.list_panels.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list_panels.customContextMenuRequested.connect(self._panel_menu)
        self.lbl_panels = QtWidgets.QLabel("FIGURE")
        self.lbl_panels.setObjectName("sechead")
        self.lbl_target = QtWidgets.QLabel()
        self.lbl_target.setObjectName("hint")
        b_sec = tool_button("section", "New section (condition)", self.add_section, "Section")
        b_sec.setObjectName("btn_sec")
        b_load = QtWidgets.QPushButton("Edit")
        b_load.setToolTip("Load the settings of the selected panel (or double-click it)")
        b_load.clicked.connect(lambda: self._on_panel_dclick(self.list_panels.currentItem()))
        b_repl = QtWidgets.QPushButton("Replace")
        b_repl.setToolTip("Replace the selected panel with the current preview (Ctrl+R)")
        b_repl.clicked.connect(self.replace_spec)
        b_del = QtWidgets.QPushButton("Delete")
        b_del.setToolTip("Delete the selected panel (Del). For a section only the heading is "
                         "removed; its panels stay.")
        b_del.clicked.connect(self.delete_spec)
        for b in (b_load, b_repl, b_del):
            b.setMinimumWidth(0)
            b.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        fig_page = QtWidgets.QWidget()
        fl = QtWidgets.QVBoxLayout(fig_page)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(3)
        self.cb_figure = QtWidgets.QComboBox()
        self.cb_figure.setMinimumContentsLength(6)
        self.cb_figure.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cb_figure.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.cb_figure.currentIndexChanged.connect(
            lambda i: self.switch_figure(self.cb_figure.itemData(i)) if i >= 0 else None)
        b_fig = QtWidgets.QToolButton()
        b_fig.setText("\u22ef")
        b_fig.setToolTip("New / duplicate / rename / clear / delete figure")
        b_fig.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        b_fig.setMenu(self._figure_menu())
        b_fig.setAutoRaise(True)
        b_fig.setStyleSheet("QToolButton::menu-indicator { image: none; width: 0px; }")
        self.lbl_panels.setText("FIGURE")
        hrow = form_row(self.lbl_panels, stretch_last=True)
        hrow.layout().addWidget(self.cb_figure, 1)
        hrow.layout().addWidget(b_fig)
        hrow.layout().addWidget(b_sec)
        fl.addWidget(hrow)
        fl.addWidget(self.list_panels, 1)
        fl.addWidget(self.lbl_target)
        fl.addWidget(form_row(b_load, b_repl, b_del, stretch_last=True))
        self.left_bottom = CurrentStack()
        self.left_bottom.addWidget(fig_page)
        self.left_bottom.addWidget(self.cls.summary)
        self.left_bottom.addWidget(self.ana.summary)

        left = QtWidgets.QWidget()
        left.setMinimumWidth(150)
        lv = QtWidgets.QVBoxLayout(left)
        lv.setContentsMargins(6, 4, 0, 6)
        self.split_left = QtWidgets.QSplitter(Qt.Vertical)
        self.split_left.addWidget(self.explorer)
        self.split_left.addWidget(self.left_bottom)
        self.split_left.setStretchFactor(0, 3)
        self.split_left.setStretchFactor(1, 2)
        lv.addWidget(self.split_left)

        # ---- centre (figure editor)
        editor = QtWidgets.QWidget()
        cv = QtWidgets.QVBoxLayout(editor)
        cv.setContentsMargins(6, 4, 6, 6)
        cv.setSpacing(4)
        hrow = QtWidgets.QHBoxLayout()
        self.lbl_header = QtWidgets.QLabel()
        self.lbl_header.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_header.setMinimumWidth(50)
        self.lbl_header.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.lbl_loading = QtWidgets.QLabel("loading …")
        self.lbl_loading.setObjectName("loading")
        self.lbl_loading.setVisible(False)
        hrow.addWidget(self.lbl_header, 1)
        hrow.addWidget(self.lbl_loading)
        cv.addLayout(hrow)
        self.lbl_excl = QtWidgets.QLabel("This image is EXCLUDED and will not appear in the PDF "
                                         "— press X to include it again")
        self.lbl_excl.setObjectName("excl")
        self.lbl_excl.setVisible(False)
        cv.addWidget(self.lbl_excl)

        self.z_slider = QtWidgets.QSlider(Qt.Horizontal)
        self.z_slider.setFocusPolicy(Qt.NoFocus)
        self.z_slider.valueChanged.connect(self._on_z_slider)
        self.sp_z = PlaneSpin("Z plane \u2013 type a number and press Enter")
        self.sp_z.valueChanged.connect(lambda v: self.step_z(int(v) - 1 - self.z)
                                       if self.z_mode == "plane" else None)
        self.lbl_z = QtWidgets.QLabel()
        self.lbl_z.setMinimumWidth(40)
        self.ck_mip = QtWidgets.QCheckBox("Max projection")
        self.ck_mip.setToolTip("Maximum intensity projection over the range (M)")
        self.ck_mip.toggled.connect(self._on_mip)
        self.sp_zmin, self.sp_zmax = QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        for sp in (self.sp_zmin, self.sp_zmax):
            sp.setKeyboardTracking(False)
            sp.valueChanged.connect(self._on_zrange)
        self.sp_zmin.setToolTip("First plane of the projection ([ sets it to the current plane)")
        self.sp_zmax.setToolTip("Last plane of the projection (] sets it to the current plane)")
        self.play_z = PlayButton(lambda: self.step_z(1) if self.z < self.n_z - 1
                                 else self.step_z(-(self.n_z - 1)), "Play through the Z planes")
        self.zbar = form_row("Z", self.z_slider, self.sp_z, self.lbl_z, self.play_z, self.ck_mip,
                             "from", self.sp_zmin,
                             "to", self.sp_zmax, stretch_last=True)
        self.zbar.layout().setStretch(1, 1)
        cv.addWidget(self.zbar)
        # time points of a time-lapse: a second axis, browsed like Z
        self.t_slider = QtWidgets.QSlider(Qt.Horizontal)
        self.t_slider.setFocusPolicy(Qt.NoFocus)
        self.t_slider.setToolTip("Time point of the time-lapse (Shift + mouse wheel, "
                                 "Shift + \u2190 / \u2192 or , / .)")
        self.t_slider.valueChanged.connect(lambda v: self.set_t(int(v) - 1))
        self.sp_t = PlaneSpin("Time point \u2013 type a number and press Enter")
        self.sp_t.valueChanged.connect(lambda v: self.set_t(int(v) - 1))
        self.lbl_t = QtWidgets.QLabel()
        self.lbl_t.setMinimumWidth(40)
        self.play_t = PlayButton(lambda: self.set_t((self.t + 1) % max(1, self.n_t)),
                                 "Play the time-lapse")
        self.tbar = form_row("T", self.t_slider, self.sp_t, self.lbl_t, self.play_t,
                             stretch_last=False)
        self.tbar.layout().setStretch(1, 1)
        self.tbar.setVisible(False)
        cv.addWidget(self.tbar)

        self.cb_nav = QtWidgets.QComboBox()
        self.cb_nav.setToolTip("What the large view shows (or click a preview panel)")
        self.cb_nav.setFocusPolicy(Qt.StrongFocus)
        self.cb_nav.currentIndexChanged.connect(self._on_nav_mode)
        self.lbl_zoom = QtWidgets.QLabel()
        self.lbl_zoom.setMinimumWidth(40)
        self.lbl_zoom.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.lbl_zoom.setToolTip("100 % = one image pixel per screen pixel (full resolution)")
        vrow = QtWidgets.QHBoxLayout()
        vrow.setSpacing(2)
        for k in ("fit", "zoom_crop", "actual", "zoom_out", "zoom_in"):
            b = QtWidgets.QToolButton()
            b.setDefaultAction(self.A[k])
            b.setAutoRaise(True)
            b.setIconSize(QtCore.QSize(18, 18))
            b.setFocusPolicy(Qt.NoFocus)
            vrow.addWidget(b)
        vrow.addSpacing(6)
        vrow.addWidget(self.lbl_zoom)
        vrow.addStretch(1)
        vrow.addWidget(QtWidgets.QLabel("Show"))
        vrow.addWidget(self.cb_nav)
        cv.addLayout(vrow)

        self.gview = pg.GraphicsView()
        self.gview.setBackground((18, 18, 20))
        self.vb = NavViewBox(self._roi_hit)
        self.gview.setCentralItem(self.vb)
        self.vb.setAspectLocked(True)
        self.vb.invertY(True)
        self.vb.disableAutoRange()
        self.img_base = pg.ImageItem()
        self.img_detail = pg.ImageItem()
        self.img_detail.setZValue(1)
        self.img_detail.setVisible(False)
        self.vb.addItem(self.img_base)
        self.vb.addItem(self.img_detail)
        self.roi_item = QtWidgets.QGraphicsRectItem()
        pen = pg.mkPen((255, 214, 0), width=1.6)
        pen.setCosmetic(True)
        self.roi_item.setPen(pen)
        self.roi_item.setZValue(10)
        self.roi_item.setVisible(False)
        self.vb.addItem(self.roi_item)
        self.vb.sigZStep.connect(self.step_z)
        self.vb.sigTStep.connect(self.step_t)
        self.vb.sigRoi.connect(self.set_roi_center)
        self.vb.sigMenu.connect(lambda gp: self.copy_menu(gp))
        self.vb.sigReset.connect(self.reset_view)
        self.vb.sigRangeChanged.connect(self._on_view_range)

        self.preview = PreviewWidget()
        self.preview.installEventFilter(self)
        self.preview.panelClicked.connect(self._on_preview_click)
        self.preview.panelMenu.connect(self._on_preview_menu)
        self.preview.annotsChanged.connect(self._on_annots_changed)
        self.preview.toolChanged.connect(lambda t: self.set_annot_tool(t))
        self.preview.zoomPicked.connect(self._on_zoom_picked)
        prev_box = QtWidgets.QWidget()
        pv = QtWidgets.QVBoxLayout(prev_box)
        pv.setContentsMargins(0, 0, 0, 0)
        pv.setSpacing(0)
        pv.addWidget(self._build_annot_bar())
        pv.addWidget(self.preview, 1)
        self.split_center = QtWidgets.QSplitter(Qt.Vertical)
        self.split_center.addWidget(self.gview)
        self.split_center.addWidget(prev_box)
        self.split_center.setStretchFactor(0, 3)
        self.split_center.setStretchFactor(1, 2)
        cv.addWidget(self.split_center, 1)

        self.empty = EmptyState(self)
        self.center = CurrentStack()
        self.center.currentChanged.connect(lambda *_: self.center.updateGeometry())
        self.center.addWidget(self.empty)            # 0
        self.center.addWidget(editor)                # 1
        self.center.addWidget(self.cls.view)         # 2
        self.center.addWidget(self.ana.view)         # 3

        # ---- right: settings (figure | classify)
        right_inner = self._build_settings()
        right = QtWidgets.QScrollArea()
        right.setWidgetResizable(True)
        right.setFrameShape(QtWidgets.QFrame.NoFrame)
        right.setWidget(right_inner)
        right.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        cls_right = QtWidgets.QScrollArea()
        cls_right.setWidgetResizable(True)
        cls_right.setFrameShape(QtWidgets.QFrame.NoFrame)
        cls_right.setWidget(self.cls.settings)
        cls_right.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.right_inner = right_inner
        self.right_fig = right
        self.right_stack = CurrentStack()
        self.right_stack.addWidget(right)
        self.right_stack.addWidget(cls_right)
        ana_right = QtWidgets.QScrollArea()
        ana_right.setWidgetResizable(True)
        ana_right.setFrameShape(QtWidgets.QFrame.NoFrame)
        ana_right.setWidget(self.ana.settings)
        ana_right.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.right_stack.addWidget(ana_right)
        self.right_panel, self.left_panel = self.right_stack, left
        self.wheel_guard = WheelGuard(right, self)
        self.wheel_guard.protect(right_inner)
        self.wheel_guard_cls = WheelGuard(cls_right, self)
        self.wheel_guard_cls.protect(self.cls.settings)
        self.wheel_guard_ana = WheelGuard(ana_right, self)
        self.wheel_guard_ana.protect(self.ana.settings)
        self._update_right_width()

        self.split_main = QtWidgets.QSplitter(Qt.Horizontal)
        self.split_main.addWidget(left)
        self.split_main.addWidget(self.center)
        self.split_main.addWidget(self.right_stack)
        self.split_main.setStretchFactor(0, 0)
        self.split_main.setStretchFactor(1, 1)
        self.split_main.setStretchFactor(2, 0)
        self.split_main.setSizes([260, 1020, 340])
        self.split_main.setChildrenCollapsible(False)
        for sp in (self.split_main, self.split_center, self.split_left):
            sp.setHandleWidth(7)
        self.plan_page = PlanPage(self, self.plan)
        self.plan_page.sigChanged.connect(self._plan_changed)
        from .lbmode import LabbookPage
        self.labbook = LabbookPage(self, self.plan_page)
        self.central = CurrentStack()        # only the shown page sets the minimum width
        self.central.addWidget(self.split_main)
        self.central.addWidget(self.labbook)
        self.setCentralWidget(self.central)
        self._plan_timer = QtCore.QTimer(self, singleShot=True, interval=700)
        self._plan_timer.timeout.connect(self._plan_autosave)
        self._load_plan_autosave()

        self.pbar = QtWidgets.QProgressBar()
        self.pbar.setMaximumWidth(220)
        self.pbar.setVisible(False)
        self.statusBar().addPermanentWidget(self.pbar)
        self._update_btn = QtWidgets.QToolButton()
        self._update_btn.setObjectName("tb_update")
        self._update_btn.setDefaultAction(self.A["update_now"])
        self._update_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self._update_btn.setIconSize(QtCore.QSize(16, 16))
        self._update_btn.setFocusPolicy(Qt.NoFocus)
        self._update_btn.setVisible(False)
        self.statusBar().addPermanentWidget(self._update_btn)
        self.lbl_hint = QtWidgets.QLabel()
        self.lbl_hint.setObjectName("hint")
        # the shortcut hint may be cut off - it must never make the window wider
        self.lbl_hint.setMinimumWidth(0)
        self.lbl_hint.setSizePolicy(QtWidgets.QSizePolicy.Ignored,
                                    QtWidgets.QSizePolicy.Preferred)
        self.statusBar().addPermanentWidget(self.lbl_hint, 1)

    def _build_settings(self):
        """Right panel (figure mode): PDF -> channels + crop -> scale bar & labels."""
        inner = QtWidgets.QWidget()
        inner.setObjectName("rightpanel")
        rv = QtWidgets.QVBoxLayout(inner)
        rv.setContentsMargins(8, 2, 10, 4)
        rv.setSpacing(3)

        def head(text, *extra):
            w = QtWidgets.QWidget()
            h = QtWidgets.QHBoxLayout(w)
            h.setContentsMargins(0, 5, 0, 0)
            h.setSpacing(4)
            lab = QtWidgets.QLabel(text.upper())
            lab.setObjectName("sechead")
            h.addWidget(lab)
            h.addStretch(1)
            for x in extra:
                h.addWidget(x)
            rv.addWidget(w)
            line = QtWidgets.QFrame()
            line.setObjectName("secline")
            line.setFixedHeight(1)
            rv.addWidget(line)

        def grid():
            w = QtWidgets.QWidget()
            g = QtWidgets.QGridLayout(w)
            g.setContentsMargins(0, 0, 0, 0)
            g.setHorizontalSpacing(6)
            g.setVerticalSpacing(3)
            rv.addWidget(w)
            return g

        def small_btn(text, act_key):
            b = QtWidgets.QToolButton()
            b.setText(text)
            b.setToolTip(self.A[act_key].toolTip())
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(self.A[act_key].trigger)
            return b

        head("PDF")
        self.ed_pdftitle = QtWidgets.QLineEdit()
        self.ed_pdftitle.setClearButtonEnabled(True)
        self.ed_pdftitle.setPlaceholderText("Title / file name (empty = Figure_date)")
        self.ed_pdftitle.setToolTip("Printed at the top of every PDF page and used as the file "
                                    "name.\nEmpty = no title, file 'Figure_<date>_<time>.pdf'.")
        self.ed_pdftitle.textEdited.connect(lambda t: self._set_pdf("title", t.strip()))
        self.ed_pdftitle.editingFinished.connect(self._save)
        self.b_pdf_side = QtWidgets.QPushButton(icon("export_pdf", 16), " Export PDF")
        self.b_pdf_side.setObjectName("btn_pdf_side")
        self.b_pdf_side.setToolTip(self.A["export"].toolTip())
        self.b_pdf_side.clicked.connect(self.export_pdf)
        self.cb_dpi = QtWidgets.QComboBox()
        for v, lab in PDF_DPI_CHOICES:
            self.cb_dpi.addItem(lab, v)
        self.cb_dpi.setToolTip(
            "Images are always embedded losslessly at their original resolution.\n"
            "If a crop has fewer pixels than the chosen dpi requires, every pixel is repeated\n"
            "exactly (no new values, no interpolation), so pixels stay sharp in PDF viewers\n"
            "and for journals instead of looking blurry.")
        self.cb_dpi.currentIndexChanged.connect(self._on_dpi)
        self.sp_rows = QtWidgets.QSpinBox()
        self.sp_rows.setRange(0, 50)
        self.sp_rows.setSpecialValueText("auto")
        self.sp_rows.setToolTip("Max. rows per page (auto = as many as fit)")
        self.sp_rows.valueChanged.connect(lambda v: self._set_pdf("rows", int(v)))
        self.ck_land = QtWidgets.QCheckBox("Landscape")
        self.ck_land.toggled.connect(lambda v: self._set_pdf("landscape", v))
        self.ck_crops = QtWidgets.QCheckBox("Raw TIFF crops")
        self.ck_crops.setToolTip("Also save the raw crops (original bit depth, calibrated) as "
                                 "TIFF files,\nin a folder '<PDF name>_crops'.")
        self.ck_crops.toggled.connect(lambda v: self._set_pdf("crops", v))
        self.ck_smooth = QtWidgets.QCheckBox("Smooth pixels")
        self.ck_smooth.setToolTip("Interpolate images smoothly in the PDF (default: exact pixels)")
        self.ck_smooth.toggled.connect(lambda v: self._set_pdf("smooth", v))
        self.ck_secpage = QtWidgets.QCheckBox("Section = new page")
        self.ck_secpage.setToolTip("Every section (condition) starts on a new page")
        self.ck_secpage.toggled.connect(lambda v: self._set_pdf("section_page", v))
        self.lbl_align = QtWidgets.QLabel("Columns")
        self.cb_align = QtWidgets.QComboBox()
        for v, lab in ALIGN_MODES:
            self.cb_align.addItem(lab, v)
        self.cb_align.setToolTip(
            "How rows of images with different channels are arranged:\n"
            "\u2022 Automatic: same channel name = same column if that needs no extra "
            "columns,\n   otherwise the merge in the last column\n"
            "\u2022 Same channel, same column: e.g. DAPI always below DAPI, merge in the last "
            "column\n"
            "\u2022 Merge in the last column: channels from the left, merges aligned\n"
            "\u2022 Compact: every row from the left")
        self.cb_align.currentIndexChanged.connect(self._on_align)
        self.lbl_dpi = QtWidgets.QLabel()
        self.lbl_dpi.setObjectName("hint")
        self.lbl_dpi.setMinimumWidth(10)
        self.lbl_dpi.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        g = grid()
        g.addWidget(self.ed_pdftitle, 0, 0, 1, 3)
        g.addWidget(self.b_pdf_side, 0, 3)
        g.addWidget(self.cb_dpi, 1, 0, 1, 2)
        g.addWidget(QtWidgets.QLabel("Rows"), 1, 2, Qt.AlignRight)
        g.addWidget(self.sp_rows, 1, 3)
        g.addWidget(self.ck_land, 2, 0, 1, 2)
        g.addWidget(self.ck_crops, 2, 2, 1, 2)
        g.addWidget(self.ck_smooth, 3, 0, 1, 2)
        g.addWidget(self.ck_secpage, 3, 2, 1, 2)
        g.addWidget(self.lbl_align, 4, 0)
        g.addWidget(self.cb_align, 4, 1, 1, 3)
        g.addWidget(self.lbl_dpi, 5, 0, 1, 4)
        self.b_pptx_side = QtWidgets.QPushButton(icon("export_pptx", 16), " PowerPoint\u2026")
        self.b_pptx_side.setToolTip(self.A["export_pptx"].toolTip())
        self.b_pptx_side.clicked.connect(lambda *_: self.export_pptx())
        self.b_layout_side = QtWidgets.QPushButton(icon("layout", 16), " Layout Editor\u2026")
        self.b_layout_side.setToolTip(self.A["layout"].toolTip())
        self.b_layout_side.clicked.connect(self.open_layout)
        g.addWidget(self.b_pptx_side, 6, 0, 1, 2)
        g.addWidget(self.b_layout_side, 6, 2, 1, 2)
        g.setColumnStretch(0, 1)
        g.setColumnStretch(1, 1)

        b_fig_auto = small_btn("Auto", "auto")
        b_fig_auto.setMenu(self.bg_menu)
        b_fig_auto.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup)
        b_fig_auto.setToolTip(b_fig_auto.toolTip() + "\nArrow: how much background noise is "
                              "removed")
        head("Channels", b_fig_auto, small_btn("Range", "range"))
        self.cb_scope = QtWidgets.QComboBox()
        self.cb_scope.setToolTip(
            "Where the channel names typed below are stored:\n"
            "\u2022 Section: every panel of this section (all rows labelled the same)\n"
            "\u2022 This file: all images of this file\n"
            "\u2022 All images with this number of channels\n"
            "The PDF uses the most specific label: section > file > all images.")
        self.cb_scope.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cb_scope.setMinimumContentsLength(12)
        self.cb_scope.currentIndexChanged.connect(self._on_scope)
        self.b_labels = QtWidgets.QToolButton()
        self.b_labels.setText("Table\u2026")
        self.b_labels.setToolTip("All channel labels of this section / file in one table "
                                 "(also channels the current image does not have)")
        self.b_labels.clicked.connect(self._open_label_table)
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 2)
        row.addWidget(QtWidgets.QLabel("Names for"))
        row.addWidget(self.cb_scope, 1)
        row.addWidget(self.b_labels)
        rv.addLayout(row)
        self.chan_box = QtWidgets.QWidget()
        self.chan_lay = QtWidgets.QVBoxLayout(self.chan_box)
        self.chan_lay.setContentsMargins(0, 0, 0, 0)
        self.chan_lay.setSpacing(3)
        rv.addWidget(self.chan_box)
        self.lbl_mixed = QtWidgets.QLabel()
        self.lbl_mixed.setObjectName("hint")
        self.lbl_mixed.setWordWrap(True)
        self.lbl_mixed.setVisible(False)
        rv.addWidget(self.lbl_mixed)
        self.lbl_override = QtWidgets.QLabel()
        self.lbl_override.setObjectName("hint")
        self.lbl_override.setWordWrap(True)
        self.lbl_override.setStyleSheet("color: #ffb454;")
        self.lbl_override.setVisible(False)
        rv.addWidget(self.lbl_override)
        self.ed_comp_title = QtWidgets.QLineEdit()
        self.ed_comp_title.setPlaceholderText("Merge")
        self.ed_comp_title.setToolTip("Title of the merge panel in preview and PDF "
                                      "(applies to all panels)")
        self.ed_comp_title.textEdited.connect(self._on_comp_title)
        self.ed_comp_title.editingFinished.connect(self._labels_changed)
        self.ck_roi = QtWidgets.QCheckBox("Crop")
        self.ck_roi.setToolTip("Square crop (F). Click the image to set its centre, drag the "
                               "square to move it, +/- changes the size.")
        self.ck_roi.toggled.connect(self._on_roi_toggle)
        self.sp_side = QtWidgets.QDoubleSpinBox()
        self.sp_side.setRange(1, 100000)
        self.sp_side.setDecimals(1)
        self.sp_side.setSuffix(" µm")
        self.sp_side.setToolTip("Edge length of the crop")
        self.sp_side.setKeyboardTracking(False)
        self.sp_side.valueChanged.connect(self._on_side)
        g = grid()
        g.setContentsMargins(0, 3, 0, 0)
        g.addWidget(QtWidgets.QLabel("Merge title"), 0, 0)
        g.addWidget(self.ed_comp_title, 0, 1)
        g.addWidget(self.ck_roi, 1, 0)
        g.addWidget(self.sp_side, 1, 1)
        self.ck_zoom = QtWidgets.QCheckBox("Zoom")
        self.ck_zoom.setToolTip("Adds a zoom panel after the merge: an enlarged part of the "
                                "image, framed in the merge in the same colour.\nDrag a "
                                "square on the preview with the zoom tool (or drag the frame "
                                "in the merge to move it).")
        self.ck_zoom.toggled.connect(self._on_zoom_toggle)
        self.sp_zoom = QtWidgets.QDoubleSpinBox()
        self.sp_zoom.setRange(0.1, 100000)
        self.sp_zoom.setDecimals(1)
        self.sp_zoom.setSuffix(" µm")
        self.sp_zoom.setKeyboardTracking(False)
        self.sp_zoom.setToolTip("Edge length of the zoom region")
        self.sp_zoom.valueChanged.connect(lambda v: self._set_zoom("side_um", float(v)))
        self.cb_zoom_col = QtWidgets.QComboBox()
        for name, rgb in AN.COLORS:
            self.cb_zoom_col.addItem(_swatch(rgb), name.capitalize(), name)
        self.cb_zoom_col.setToolTip("Colour of the frame (in the merge and around the zoom "
                                    "panel)")
        self.cb_zoom_col.currentIndexChanged.connect(
            lambda *_: self._set_zoom("color", self.cb_zoom_col.currentData()))
        self.cb_zoom_box = QtWidgets.QComboBox()
        self.cb_zoom_box.addItem("in merge", "merge")
        self.cb_zoom_box.addItem("in all", "all")
        for cb in (self.cb_zoom_col, self.cb_zoom_box):     # never widen the panel
            cb.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(4)
        self.sp_zoom.setMinimumWidth(60)
        self.cb_zoom_box.setToolTip("Where the zoom region is framed: only in the merge, or in "
                                    "every channel panel too")
        self.cb_zoom_box.currentIndexChanged.connect(
            lambda *_: self._set_zoom("box", self.cb_zoom_box.currentData()))
        zrow = QtWidgets.QHBoxLayout()
        zrow.setContentsMargins(0, 0, 0, 0)
        zrow.setSpacing(4)
        zrow.addWidget(self.sp_zoom, 2)
        zrow.addWidget(self.cb_zoom_col, 2)
        zrow.addWidget(self.cb_zoom_box, 2)
        g.addWidget(self.ck_zoom, 2, 0)
        g.addLayout(zrow, 2, 1)
        g.setColumnStretch(1, 1)

        head("Scale bar & labels")
        self.ck_sb = QtWidgets.QCheckBox()
        self.ck_sb.setToolTip("Show scale bar")
        self.ck_sb.toggled.connect(lambda v: self._set_sb("on", v))
        self.sp_sb = QtWidgets.QDoubleSpinBox()
        self.sp_sb.setRange(0.1, 100000)
        self.sp_sb.setDecimals(1)
        self.sp_sb.setSuffix(" µm")
        self.sp_sb.setKeyboardTracking(False)
        self.sp_sb.setToolTip("Scale bar length")
        self.sp_sb.valueChanged.connect(lambda v: self._set_sb("um", float(v)))
        self.cb_sbpos = QtWidgets.QComboBox()
        for code, lab in SB_POS:
            self.cb_sbpos.addItem(lab, code)
        self.cb_sbpos.setToolTip("Scale bar position")
        self.cb_sbpos.currentIndexChanged.connect(
            lambda i: self._set_sb("pos", self.cb_sbpos.itemData(i)))
        self.cb_sbcol = QtWidgets.QComboBox()
        self.cb_sbcol.addItem("white", "white")
        self.cb_sbcol.addItem("black", "black")
        self.cb_sbcol.setToolTip("Scale bar color")
        self.cb_sbcol.currentIndexChanged.connect(
            lambda i: self._set_sb("color", self.cb_sbcol.itemData(i)))
        self.cb_sbmode = QtWidgets.QComboBox()
        for code, lab in SB_MODES:
            self.cb_sbmode.addItem(lab, code)
        self.cb_sbmode.setToolTip(
            "Which panels share the scale bar settings (length, position, colour, on/off):\n"
            "\u2022 Each panel: every panel keeps the scale bar it was added with\n"
            "\u2022 Each section: one scale bar per section (all its rows)\n"
            "\u2022 All panels: the same scale bar for the whole figure \u2013 changes apply to "
            "every panel at once")
        self.cb_sbmode.currentIndexChanged.connect(self._on_sbmode)
        self.lbl_sbinfo = QtWidgets.QLabel()
        self.lbl_sbinfo.setObjectName("hint")
        self.lbl_sbinfo.setWordWrap(True)
        self.ck_sball = QtWidgets.QCheckBox("Scale bar in every panel")
        self.ck_sball.setToolTip("Otherwise only in the merge (or last) panel")
        self.ck_sball.toggled.connect(self._on_sball)
        self.cb_single = QtWidgets.QComboBox()
        for code, lab in SINGLE_MODES:
            self.cb_single.addItem(lab, code)
        self.cb_single.setToolTip("How single channels are shown")
        self.cb_single.currentIndexChanged.connect(self._on_single)
        self.ck_tcol = QtWidgets.QCheckBox("Titles in channel color")
        self.ck_tcol.setToolTip("Panel titles in the channel color (as in the merge); applies to "
                                "the preview and the whole PDF.")
        self.ck_tcol.toggled.connect(self._on_tcol)
        self.ed_cap = QtWidgets.QLineEdit()
        self.ed_cap.setClearButtonEnabled(True)
        self.ed_cap.setPlaceholderText("Row label: automatic")
        self.ed_cap.setToolTip("Label of this PDF row. Empty = automatic (file · series · Z).")
        self.ed_cap.textEdited.connect(self._on_caption)
        g = grid()
        g.addWidget(QtWidgets.QLabel("Scale bar for"), 0, 0, 1, 2)
        g.addWidget(self.cb_sbmode, 0, 2, 1, 2)
        g.addWidget(self.ck_sb, 1, 0)
        g.addWidget(self.sp_sb, 1, 1)
        g.addWidget(self.cb_sbpos, 1, 2)
        g.addWidget(self.cb_sbcol, 1, 3)
        g.addWidget(self.lbl_sbinfo, 2, 0, 1, 4)
        g.addWidget(self.ck_sball, 3, 0, 1, 4)
        g.addWidget(self.cb_single, 4, 0, 1, 2)
        g.addWidget(self.ck_tcol, 4, 2, 1, 2)
        g.addWidget(self.ed_cap, 5, 0, 1, 4)
        g.setColumnStretch(2, 1)
        rv.addStretch(1)
        return inner

    def _update_right_width(self):
        """The settings panel is never narrower than its content (nothing gets cut off)."""
        mode = getattr(self, "mode", FIGURE)
        page = self.cls.settings if mode == CLASSIFY else \
            self.ana.settings if mode == ANALYZE else self.right_inner
        w = page.minimumSizeHint().width()
        self.right_stack.setMinimumWidth(w + self.right_fig.verticalScrollBar().sizeHint().width())

    def _rebuild_channels(self):
        while self.chan_lay.count():
            w = self.chan_lay.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.chan = []
        if self.n_ch:
            self.chan_lay.addWidget(ChannelHeader())
        for c in range(self.n_ch):
            cc = ChannelControl(c, self.base_names[c])
            cc.contrast.connect(self._on_contrast)
            cc.color.connect(self._on_color)
            cc.comp.connect(self._on_comp)
            cc.single.connect(self._on_show_single)
            cc.name.connect(self._on_name)
            cc.auto.connect(lambda ch, on: self.set_auto_skip(ch, not on))
            self.chan.append(cc)
            self.chan_lay.addWidget(cc)
        self.wheel_guard.protect(self.chan_box)
        self._update_color_tips()
        self._update_right_width()
        # new rows become visible only after the event loop ran -> measure again then
        QtCore.QTimer.singleShot(0, self._update_right_width)
        QtCore.QTimer.singleShot(100, self._update_right_width)

    def _restore_window(self):
        st = settings()
        geo = st.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            scr = QtGui.QGuiApplication.primaryScreen().availableGeometry()
            self.resize(int(scr.width() * 0.88), int(scr.height() * 0.88))
        for name in ("split_main", "split_left", "split_center"):
            v = st.value(f"ui3/{name}")
            if v is not None:
                getattr(self, name).restoreState(v)
        # the settings panels (channels, figure arrangement …) are always there at start -
        # hiding them (Ctrl+[ / Ctrl+]) only lasts for the session
        self._toggle_side(0, True)
        self._toggle_side(2, True)
        prefs = st.value("ui2/prefs")
        if prefs:
            try:
                self._apply_general_prefs(json.loads(prefs), project=False)
            except Exception:
                traceback.print_exc()
        self.empty.set_recent(self._start_rows())

    # ================================================================== modes
    def set_mode(self, mode, initial=False):
        if mode == self.mode and not initial:
            return
        prev = self.mode
        self.mode = mode
        if mode != FIGURE and self.n_ch:
            self._ensure_main()
        self.items = self._mode_items()
        if mode != FIGURE and self.main_n and self.n_ch and self.n_ch != self.main_n:
            self._activate_channels(self.main_profile()["base_names"])
        for k, m in (("mode_fig", FIGURE), ("mode_cls", CLASSIFY), ("mode_ana", ANALYZE),
                     ("mode_plan", None), ("mode_plato", None)):
            self.A[k].blockSignals(True)
            self.A[k].setChecked(mode == m and not self.planning)
            self.A[k].blockSignals(False)
        self.left_bottom.setCurrentIndex(MODE_INDEX[mode])
        self.right_stack.setCurrentIndex(MODE_INDEX[mode])
        self._update_right_width()
        self.left_bottom.updateGeometry()
        for a in self._fig_buttons:
            a.setVisible(mode == FIGURE)
        for a in self._cls_buttons:
            a.setVisible(mode == CLASSIFY)
        for a in self._ana_buttons:
            a.setVisible(mode == ANALYZE)
        for a in self._fig_buttons:          # prev / next are shared with Analyze
            if a in self._ana_buttons:
                a.setVisible(mode in (FIGURE, ANALYZE))
        if hasattr(self, "_tb_timer"):
            self._tb_timer.start()
        self.m_edit.menuAction().setVisible(mode == FIGURE)
        self.m_image.menuAction().setVisible(mode == FIGURE)
        self.m_classify.menuAction().setVisible(mode == CLASSIFY)
        self.m_analyze.menuAction().setVisible(mode == ANALYZE)
        self._apply_mode_actions()
        self._set_badges()
        if mode == CLASSIFY:
            self.cls.sync_widgets()
            self.cls_hint()
            if self.items:
                src = self._prev_item(prev)
                if prev != CLASSIFY and src:
                    self.cls.rebuild_order()
                    k = key_of(*src)
                    if k in self.cls.order and not initial:
                        self.cls.pos = self.cls.order.index(k)
                    self.cls.show_current()
                else:
                    self.cls.activate()
        elif mode == ANALYZE:
            self.lbl_hint.setText(keys("F: crop (+ / \u2212 size)  ·  R / E / G: ROIs  ·  "
                                       "L: line profile  ·  V: move  ·  K: contacts  ·  "
                                       "C: coloc  ·  Q: copy  ·  Wheel: Z  ·  "
                                       "Ctrl+Wheel: zoom"))
            self.ana.sync_widgets()
            if self.items:
                src = self._prev_item(prev)
                if src in self.items and not initial:
                    self.ana.show(*src)
                else:
                    self.ana.activate()
        else:
            self.lbl_hint.setText(keys("Click: crop  ·  Wheel: Z  ·  Ctrl+Wheel: zoom  "
                                       "·  Drag: pan  ·  Q: copy to clipboard  ·  "
                                       "F1: shortcuts"))
            src = self._prev_item(prev)
            if prev != FIGURE and src in self.items:
                self.open_item(self.items.index(src))
            elif self.cur in self.items and self._n_of(*self.cur) not in (None, self.n_ch):
                self.open_item(self.items.index(self.cur))     # its own channel set again
        self._show_editor(bool(self.items))
        if not initial:
            self._save()

    # ================================================================== plan mode
    def switch_mode(self, mode):
        """Mode buttons / start screen: leaves the Plan mode if needed."""
        if mode == "plan":
            self.set_plan(True)
            return
        if self.planning:
            self.set_plan(False, mode)
        else:
            self.set_mode(mode)

    def set_plan(self, on, then=None, page="labbook"):
        """Pages without images: Plates & Slides (plate plan, slide storage) or PLATO."""
        on = bool(on)
        if on and self.planning and page != getattr(self, "_side_page", "labbook"):
            self._show_side_page(page)
            return
        if on == self.planning:
            if not on and then and then != self.mode:
                self.set_mode(then)
            return
        self.planning = on
        if on:
            self._show_side_page(page)
            for grp in (self._fig_buttons, self._cls_buttons, self._ana_buttons):
                for a in grp:
                    a.setVisible(False)
            for m in (self.m_edit, self.m_image, self.m_classify, self.m_analyze):
                m.menuAction().setVisible(False)
            self._apply_mode_actions()
        else:
            self._unmask_for_plato()
            self.m_plato.menuAction().setVisible(False)
            self._side_page = "labbook"
            self.central.setCurrentIndex(0)
            self.m_plan.menuAction().setVisible(False)
            for k in list(self._plan_locked):
                if k in self.A:
                    self.A[k].setEnabled(True)
            self._plan_locked.clear()
            target = then or self.mode
            if target != self.mode:
                self.set_mode(target)
            else:
                self.set_mode(self.mode, initial=True)
        self._update_title()

    def _show_side_page(self, page):
        """Plates & Slides or PLATO page (both without images)."""
        self._side_page = page
        plato = page == "plato" and getattr(self, "_plato", None) is not None
        for k in ("mode_fig", "mode_cls", "mode_ana", "mode_plan", "mode_plato"):
            self.A[k].blockSignals(True)
            self.A[k].setChecked(k == ("mode_plato" if plato else "mode_plan"))
            self.A[k].blockSignals(False)
        if plato:
            from .platolink import compact
            compact(self._plato)                 # rows PLATO built since (new data)
            self._merge_plato_menus()
            holder = getattr(self, "_plato_holder", None) or self._plato
            self.central.setCurrentIndex(self.central.indexOf(holder))
            self.m_plan.menuAction().setVisible(False)
            self.lbl_hint.setText(keys("PLATO: Ctrl+I: import IN Cell exports  ·  PLATO › Plate "
                                       "Plan: samples from the plate plan"))
            self._mask_for_plato()
            self._update_title()
            return
        self._unmask_for_plato()
        self.m_plato.menuAction().setVisible(False)
        if self.planning:
            self._lock_for_plan()
        if True:
            self.labbook.ensure_entry()
            self.central.setCurrentIndex(1)
            self.m_plan.menuAction().setVisible(True)
            self.lbl_hint.setText(keys("Alt+1 / Alt+2: plates · staining  ·  Slide storage: "
                                       "+ Coverslips  ·  Ctrl+Z: undo"))
            self.plan_page.refresh()
            if self.labbook.view == "entry":
                self.plan_page.set_section(self.plan_page.section)
            self._update_title()

    def _merge_plato_menus(self):
        """PLATO's File / Edit / View / Lab Book / Help become submenus of one 'PLATO' menu
        in DOMA's menu bar - one menu bar for the window instead of two stacked."""
        pw = self._plato
        mb = pw.menuBar()
        if not self.m_plato.actions():
            for act in mb.actions():
                sub = act.menu()
                if sub is not None:
                    self.m_plato.addMenu(sub)
        mb.setVisible(False)
        self.m_plato.menuAction().setVisible(True)

    def _mask_for_plato(self):
        """PLATO's own shortcuts (Ctrl+I, Ctrl+S …) win while its page is shown: DOMA
        actions with the same keys are switched off meanwhile."""
        pw = getattr(self, "_plato", None)
        if pw is None:
            return
        seqs = set()
        for act in pw.findChildren(QtGui.QAction):
            for sq in act.shortcuts():
                if not sq.isEmpty():
                    seqs.add(sq.toString())
        masked = getattr(self, "_plato_masked", set())
        for k, act in self.A.items():
            if k.startswith("mode_") or not act.isEnabled():
                continue
            if any(sq.toString() in seqs for sq in act.shortcuts()):
                act.setEnabled(False)
                masked.add(k)
        self._plato_masked = masked

    def _unmask_for_plato(self):
        for k in getattr(self, "_plato_masked", set()):
            if k in self.A and k not in self._plan_locked:
                self.A[k].setEnabled(True)
        self._plato_masked = set()

    def _lock_for_plan(self):
        """While planning, the image shortcuts (single keys, Ctrl+Z, …) must not act on the
        hidden image modes."""
        keep = {"mode_fig", "mode_cls", "mode_ana", "mode_plan", "mode_plato", "plato", "new",
                "open_folder",
                "open_files", "open_project", "project_library", "save_project",
                "save_project_as", "quit",
                "help", "search", "about", "check_updates", "samples", "tour", "guide", "slides",
                "show_left", "show_right"}
        for k, act in self.A.items():
            if k in keep or k.startswith(("cls_layout_", "cls_view_", "sbmode_")):
                continue
            if act.isEnabled():
                self._plan_locked.add(k)
                act.setEnabled(False)

    def _plan_changed(self):
        self._plan_timer.start()

    def _plan_file(self):
        base = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.AppDataLocation)
        d = Path(base or Path.home() / ".doma")
        try:
            d.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        return d / "plan_autosave.json"

    def _plan_autosave(self):
        """The plan is saved with the project (if one is open) and always in the user's
        app folder, so it survives a restart also without images. Coverslips taken from
        its wells follow it (slide storage)."""
        try:
            self.labstore.sync_plan(self.plan)
            self.labbook.save_current()
        except Exception:
            traceback.print_exc()
        try:
            self._plan_file().write_text(json.dumps(self.plan.to_dict()), encoding="utf-8")
        except Exception:
            traceback.print_exc()
        if self.out_dir:
            self._save()

    def _load_plan_autosave(self):
        try:
            f = self._plan_file()
            if f.exists():
                d = json.loads(f.read_text(encoding="utf-8"))
                self.plan.from_dict(d)
                if not d.get("uid"):        # plans of DOMA < 3.11: keep the new uid
                    f.write_text(json.dumps(self.plan.to_dict()), encoding="utf-8")
        except Exception:
            traceback.print_exc()

    def samples_dialog(self, keys=None, link=False):
        if not self.all_items:
            self.status("Open the images first (File › Open Folder) – then every "
                        "series can get its sample, condition and well", "warn", 8000)
            return False
        d = SamplesDialog(self, keys)
        if link:
            QtCore.QTimer.singleShot(0, d.link_plate)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return False
        self.samples_changed()
        return True

    def samples_changed(self):
        self.cls.refresh_summary()
        self.cls.write_csv()
        if self.ana.cfg.get("task") == "count":
            self.ana.refresh_count_plan()
        self.cls._update_head()
        self.ana._update_head()
        self.explorer.refresh_badges()
        self._save()
        self.status("Samples & conditions saved – tables, summaries and graphs use them",
                    "ok", 5000)

    def start_tour(self, mode=None):
        from .tour import start_tour
        return start_tour(self, mode)

    def show_guide(self, chapter=None):
        from .guide import show_guide
        return show_guide(self, chapter)

    def _prev_item(self, mode):
        """(path, series) shown in the given mode."""
        if mode == CLASSIFY and self.cls.current_key():
            return split_key(self.cls.current_key())
        if mode == ANALYZE and self.ana.key:
            return tuple(self.ana.key)
        return tuple(self.cur) if self.cur else None

    def _apply_mode_actions(self):
        has = bool(self.items)
        fig, cls, ana = self.mode == FIGURE, self.mode == CLASSIFY, self.mode == ANALYZE
        for k in self.ANA_ONLY:
            self.A[k].setEnabled(ana and has)
        for k in ("prev", "next"):
            self.A[k].setEnabled(has and (fig or ana))
        for k in self.FIG_ONLY:
            self.A[k].setEnabled(fig and has and (k not in ("export", "export_pptx", "layout")
                                                  or bool(self.specs)))
        if fig:
            for k in ("export", "export_pptx", "layout"):
                self.A[k].setEnabled(bool(self.specs))
        n_cat = len(self.cls.categories) if hasattr(self, "cls") else 0
        for k in self.CLS_ONLY:
            ok = cls and has
            if k.startswith("cat"):
                ok = ok and int(k[3:]) < n_cat
            self.A[k].setEnabled(ok)
        for k in self.NEEDS_ITEMS:
            self.A[k].setEnabled(has)
        self.A["exp_crop"].setEnabled(has and fig)
        if getattr(self, "planning", False):
            self._lock_for_plan()

    def _z_key(self, d):
        if self.mode == CLASSIFY:
            self.cls.step_z(d)
        elif self.mode == ANALYZE:
            self.ana.step_z(d)
        else:
            self.step_z(d)

    def _mip_key(self):
        if self.mode == CLASSIFY:
            self.cls.toggle_mip()
        elif self.mode == ANALYZE:
            self.ana.toggle_mip()
        elif self.n_z > 1:
            self.ck_mip.setChecked(not self.ck_mip.isChecked())

    def _set_badges(self):
        if self.mode == FIGURE:
            counts = {}
            for s in self.specs:
                counts[(s["file"], s["series"])] = counts.get((s["file"], s["series"]), 0) + 1
            green, gray = QtGui.QColor(123, 216, 143), QtGui.QColor(130, 130, 130)

            def badge(path, p):
                if (path, p) in self.excluded:
                    return "excluded", gray
                n = counts.get((path, p), 0)
                return (f"● {n}", green) if n else ("", None)

            def file_badge(path):
                n = sum(v for (f, _), v in counts.items() if f == path)
                return (f"● {n}", green) if n else ("", None)
        elif self.mode == ANALYZE:
            amber = QtGui.QColor(255, 214, 0)

            def badge(path, p):
                rs = self.ana.rois.get(key_of(path, p), [])
                n = len([r for r in rs if r["type"] != "line" and r.get("role") != "crop"])
                crop = any(r.get("role") == "crop" for r in rs)
                txt = " + ".join(t for t in ("crop" if crop else "",
                                             f"{n} ROI{'s' if n != 1 else ''}" if n else "") if t)
                return (txt, amber) if txt else ("", None)

            def file_badge(path):
                return "", None
        else:
            cls = self.cls

            def badge(path, p):
                k = key_of(path, p)
                lab, cats = cls.labels.get(k), cls.categories
                mark = "  \u270e" if cls.comments.get(k) else ""
                if not lab:
                    return (mark.strip(), QtGui.QColor(160, 170, 185)) if mark else ("", None)
                if lab == EXCLUDED:
                    return "excluded" + mark, QtGui.QColor(201, 178, 106)
                names = label_cats(lab)
                if not names:
                    return (mark.strip(), QtGui.QColor(160, 170, 185)) if mark else ("", None)
                i = cats.index(names[0]) if names[0] in cats else 0
                return label_text(lab) + mark, QtGui.QColor(CAT_COLORS[i % len(CAT_COLORS)])

            def file_badge(path):
                infos = self.ws.series_infos(path) or []
                n = sum(1 for p in range(len(infos)) if key_of(path, p) in cls.labels)
                return (f"{n}/{len(infos)}", QtGui.QColor(160, 170, 185)) if infos else ("", None)
        self.explorer.badge = badge
        self.explorer.file_badge = file_badge
        self.explorer.refresh_badges()

    # ================================================================== state <-> UI
    def _apply_general_prefs(self, ui, project=True):
        """Settings that do not depend on the number of channels. project=False: global
        preferences only (the PDF title belongs to a project, not to the program)."""
        if not ui:
            return
        try:
            self.comp_title = str(ui.get("comp_title", self.comp_title) or "")
            self.single_mode = ui.get("single_mode", self.single_mode)
            if self.single_mode not in [m for m, _ in SINGLE_MODES]:
                self.single_mode = "color"
            self.title_color = bool(ui.get("title_color", self.title_color))
            self.side_um = float(ui.get("side_um", self.side_um))
            self.sb.update(ui.get("sb", {}))
            self.sb_all = bool(ui.get("sb_all", self.sb_all))
            self.export_settings = dict(ui.get("export", self.export_settings) or {})
            for k_, v in ui.get("pdf", {}).items():
                if k_ in self.pdf_opts:
                    if k_ == "crops" and int(ui.get("ui_version", 1)) < 2:
                        continue        # TIFF export is now on by default
                    if k_ == "title" and not project:
                        continue
                    self.pdf_opts[k_] = v
        except Exception:
            traceback.print_exc()

    def _apply_channel_prefs(self, ui):
        if not ui:
            return
        try:
            n = self.n_ch
            if len(ui.get("color_idx", [])) == n:
                stored = [int(i) % len(COLOR_CYCLE) for i in ui["color_idx"]]
                old = legacy_colors(n, self.bf)
                for c in range(n):          # only colours that were changed by hand count
                    if stored[c] != old[c]:
                        self.color_idx[c] = stored[c]
                        self.color_manual[c] = True
                        self.color_src[c] = "manual"
            if len(ui.get("comp", [])) == n:
                self.comp = [bool(x) for x in ui["comp"]]
            if len(ui.get("show_single", [])) == n:
                self.show_single = [bool(x) for x in ui["show_single"]]
            if len(ui.get("disp", [])) == n and all(ui["disp"]):
                self.disp = [tuple(map(float, d)) for d in ui["disp"]]
                rh = ui.get("range_hi", [d[1] * 1.3 for d in self.disp])
                self.range_hi = [max(float(r), d[1]) for r, d in zip(rh, self.disp)]
            nav = ui.get("nav_mode", "comp")
            self.nav_mode = nav if nav == "comp" or (str(nav).isdigit() and int(nav) < n) else "comp"
        except Exception:
            traceback.print_exc()

    # ---- channel sets ----------------------------------------------------------------
    def _snapshot_profile(self):
        return {"base_names": list(self.base_names), "custom_names": dict(self.custom_names),
                "bf": self.bf, "color_idx": list(self.color_idx),
                "color_manual": list(self.color_manual), "color_src": list(self.color_src),
                "auto_skip": list(self.auto_skip), "comp": list(self.comp),
                "show_single": list(self.show_single), "disp": list(self.disp),
                "range_hi": list(self.range_hi), "nav_mode": self.nav_mode}

    def _profile(self, n):
        """Settings of the channel set with n channels (None if unknown)."""
        if not n:
            return None
        if n == self.n_ch:
            return self._snapshot_profile()
        return self.profiles.get(n)

    def _all_profiles(self):
        out = dict(self.profiles)
        if self.n_ch:
            out[self.n_ch] = self._snapshot_profile()
        return out

    def _load_profile(self, prof):
        n = len(prof["base_names"])
        self.n_ch = n
        self.base_names = list(prof["base_names"])
        self.custom_names = {int(k): v for k, v in prof.get("custom_names", {}).items()
                             if int(k) < n}
        self.bf = prof.get("bf")
        self.color_idx = [int(i) % len(COLOR_CYCLE) for i in prof["color_idx"]]
        man = prof.get("color_manual")
        self.color_manual = [bool(x) for x in man] if man and len(man) == n else [False] * n
        src = prof.get("color_src")
        self.color_src = [str(x) for x in src] if src and len(src) == n else [""] * n
        self.comp = [bool(x) for x in prof["comp"]]
        skip = prof.get("auto_skip")
        self.auto_skip = [bool(x) for x in skip] if skip and len(skip) == n else [False] * n
        self.show_single = [bool(x) for x in prof["show_single"]]
        self.disp = [tuple(map(float, d)) if d else None for d in prof["disp"]]
        self.range_hi = [float(r) for r in prof["range_hi"]]
        nav = str(prof.get("nav_mode", "comp"))
        self.nav_mode = nav if nav == "comp" or (nav.isdigit() and int(nav) < n) else "comp"

    def _new_profile(self, names, meta=None):
        """Default settings for a channel set. The colours come from the file (channel name,
        stored display colour, wavelength – see chcolors). Channels whose name already appears
        in another channel set take over its panel settings and a colour set by hand there
        (labels stay independent)."""
        n = len(names)
        bf = getattr(self.args, "bf_channel", None)
        bf = bf if bf is not None and bf < n else guess_bf(names)
        if meta is None:
            meta = self._meta_for(names)
        auto = auto_colors(names, meta, bf)
        prof = {"base_names": list(names), "custom_names": {}, "bf": bf,
                "color_idx": [i for i, _s in auto], "color_src": [s for _i, s in auto],
                "color_manual": [False] * n, "comp": [True] * n, "show_single": [True] * n,
                "auto_skip": [False] * n, "disp": [None] * n, "range_hi": [1.0] * n, "nav_mode": "comp"}
        known = {}
        for other in self._all_profiles().values():
            for c, nm in enumerate(other["base_names"]):
                known.setdefault(str(nm).strip().lower(), (other, c))
        for c, nm in enumerate(names):
            hit = known.get(str(nm).strip().lower())
            if hit is None:
                continue
            other, oc = hit
            man = other.get("color_manual") or []
            if oc < len(man) and man[oc]:
                prof["color_idx"][c] = other["color_idx"][oc]
                prof["color_manual"][c] = True
                prof["color_src"][c] = "manual"
            prof["comp"][c] = other["comp"][oc]
            prof["show_single"][c] = other["show_single"][oc]
            skip = other.get("auto_skip") or []
            prof["auto_skip"][c] = bool(oc < len(skip) and skip[oc])
        return prof

    def _follow_image_channels(self, info):
        """Images with the same number of channels share one channel set, but the channels
        can be in another order or be other dyes (CZI: DAPI first in one file, last in the
        next). The settings follow the channel, not its position: same channels in another
        order -> colours, contrast, names and panel settings move with them; colours not set
        by hand always come from this image's own metadata (DAPI stays blue)."""
        names = [str(x) for x in info.names]
        n = len(names)
        if n != self.n_ch or not n:
            return
        old = [str(x).strip().lower() for x in self.base_names]
        new = [nm.strip().lower() for nm in names]
        if old != new and len(old) == n and sorted(old) == sorted(new) and len(set(new)) == n:
            perm = [old.index(nm) for nm in new]        # new channel c = old channel perm[c]

            def mv(lst):
                return [lst[k] for k in perm] if lst is not None and len(lst) == n else lst
            for attr in ("color_idx", "color_manual", "color_src", "comp", "show_single",
                         "auto_skip", "disp", "range_hi"):
                if hasattr(self, attr):
                    setattr(self, attr, mv(getattr(self, attr)))
            self.custom_names = {perm.index(int(k)): v for k, v in self.custom_names.items()
                                 if int(k) < n}
            if self.bf is not None and self.bf < n:
                self.bf = perm.index(self.bf)
            if str(self.nav_mode).isdigit() and int(self.nav_mode) < n:
                self.nav_mode = str(perm.index(int(self.nav_mode)))
            moved = True
        else:
            moved = False
        if old != new:
            self.base_names = list(names)
        meta = (info.extra or {}).get("ch_meta")
        auto = auto_colors(names, meta, self.bf)
        changed = moved
        for c in range(n):
            if c < len(self.color_manual) and self.color_manual[c]:
                continue
            if self.color_idx[c] != auto[c][0]:
                self.color_idx[c] = auto[c][0]
                changed = True
            if c < len(self.color_src):
                self.color_src[c] = auto[c][1]
        if changed and hasattr(self, "chan") and len(self.chan) == n:
            try:
                self.sync_controls()
                self._update_color_tips()
            except Exception:
                traceback.print_exc()

    def _meta_for(self, names):
        """Colour hints of the channels (display colour, wavelengths) of the first image with
        these channels."""
        names = list(names)
        for path, p in getattr(self, "all_items", []):
            infos = self.ws.series_infos(path)
            if infos and p < len(infos) and list(infos[p].names) == names:
                m = infos[p].extra.get("ch_meta")
                if m:
                    return m
        return None

    def _refresh_auto_colors(self, prof, meta=None):
        """Channels whose colour was not set by hand get the colour from the file. Profiles of
        older projects (no record of what was set by hand): a colour that differs from the
        old default (red, green, blue … by position) counts as set by hand."""
        names = prof["base_names"]
        n = len(names)
        man = prof.get("color_manual")
        if not man or len(man) != n:
            old = legacy_colors(n, prof.get("bf"))
            man = [int(prof["color_idx"][c]) % len(COLOR_CYCLE) != old[c] for c in range(n)]
            prof["color_manual"] = man
            prof["color_src"] = ["manual" if m else "" for m in man]
        if meta is None:
            meta = self._meta_for(names)
        auto = auto_colors(names, meta, prof.get("bf"))
        src = list(prof.get("color_src") or [""] * n)
        changed = False
        for c in range(n):
            if not man[c]:
                if prof["color_idx"][c] != auto[c][0]:
                    changed = True
                prof["color_idx"][c] = auto[c][0]
                src[c] = auto[c][1]
        prof["color_src"] = src
        return changed

    def reset_channel_colors(self):
        """Colours of all channels from the file again (also those set by hand)."""
        if not self.n_ch:
            return
        prof = self._snapshot_profile()
        prof["color_manual"] = [False] * self.n_ch
        self._refresh_auto_colors(prof)
        self.color_idx = list(prof["color_idx"])
        self.color_manual = [False] * self.n_ch
        self.color_src = list(prof["color_src"])
        self.sync_controls()
        self._update_color_tips()
        self._save()
        self.schedule_render()
        names = ", ".join(f"{self.labels()[c]} {COLOR_CYCLE[i][0].lower()}"
                          for c, i in enumerate(self.color_idx))
        self.status(f"Channel colours from the file: {names}", "ok", 6000)

    def _update_color_tips(self):
        from .chcolors import SOURCES
        for c, cc in enumerate(self.chan):
            src = self.color_src[c] if c < len(self.color_src) else ""
            if src == "manual":
                tip = "Channel colour – set by hand (Image › Channel Colours from the File " \
                      "takes the file's colours again)"
            elif src in SOURCES and src != "order":
                tip = f"Channel colour – automatic, from the {SOURCES[src]}. Choose another " \
                      "one to set it by hand."
            else:
                tip = "Channel colour – the file says nothing about it. Choose one to set it " \
                      "by hand."
            cc.cb_color.setToolTip(tip)

    @staticmethod
    def _profile_to_dict(prof):
        d = {k: v for k, v in prof.items() if not k.startswith("_")}
        d["custom_names"] = {str(k): v for k, v in prof["custom_names"].items()}
        d["disp"] = [list(x) if x else None for x in prof["disp"]]
        return d

    def _n_of(self, path, p):
        infos = self.ws.series_infos(path)
        return infos[p].n_ch if infos and p < len(infos) else None

    def _names_for_n(self, n):
        for path, p in self.all_items:
            infos = self.ws.series_infos(path)
            if infos and p < len(infos) and infos[p].n_ch == n:
                return list(infos[p].names)
        return [f"Channel {c + 1}" for c in range(n)]

    def _ensure_profile(self, n):
        if n and n != self.n_ch and n not in self.profiles:
            self.profiles[n] = self._new_profile(self._names_for_n(n))
        elif n and n != self.n_ch and not self.profiles[n].get("_auto_done"):
            prof = self.profiles[n]                 # stored channel set: colours from the file
            self._refresh_auto_colors(prof)
            prof["_auto_done"] = True

    def channel_counts(self):
        """Sorted channel counts of the images of the project."""
        return sorted({n for n in (self._n_of(*it) for it in self.all_items) if n})

    def _activate_channels(self, names):
        """Makes the channel set of an image with these channels the active one."""
        n = len(names)
        if not n or n == self.n_ch:
            return False
        if self.n_ch:
            self.profiles[self.n_ch] = self._snapshot_profile()
        prof = self.profiles.pop(n, None)
        if prof is not None:
            self._refresh_auto_colors(prof, self._meta_for(names))
        else:
            prof = self._new_profile(names)
        self._load_profile(prof)
        self._rebuild_channels()
        self.sync_controls()
        self._update_mixed_ui()
        return True

    def main_profile(self):
        if not self.main_n:
            return None
        self._ensure_profile(self.main_n)
        return self._profile(self.main_n)

    def main_names(self):
        """Channel names of the channel set Classify and Analyze work on."""
        prof = self.main_profile()
        if prof is None:
            return []
        return [prof["custom_names"].get(c, nm) for c, nm in enumerate(prof["base_names"])]

    def main_colors(self):
        prof = self.main_profile()
        return [COLOR_CYCLE[i][1] for i in prof["color_idx"]] if prof else []

    def main_color_idx(self):
        prof = self.main_profile()
        return list(prof["color_idx"]) if prof else []

    def _set_main(self, n):
        """Classify and Analyze switch to the images with n channels (labels, ROIs and
        results of the other images are kept)."""
        old = self.main_n
        if not n or n == old:
            return
        cache = self.__dict__.setdefault("_main_cache", {})
        if old:
            cache[old] = (copy.deepcopy(self.cls.chans),
                          {k: self.ana.cfg[k] for k in ("mask_ch", "ch_a", "ch_b", "rim_ch")
                           if k in self.ana.cfg})
        self.main_n = n
        self._ensure_profile(n)
        if self.mode != FIGURE and self.n_ch != n:
            prof = self._profile(n)
            self._activate_channels(prof["base_names"])
        names = self.main_names()
        self.cls.chans = []
        self.cls.init_channels(names)
        self.ana.init_channels(names)
        if n in cache:
            chans, cfg = cache[n]
            if len(chans) == n:
                self.cls.chans = copy.deepcopy(chans)
                self.cls.rng = {}
            self.ana.cfg.update(cfg)
            self.cls.sync_widgets()
            self.ana.sync_widgets()
        self.items = self._mode_items()
        self.explorer.refresh_badges()
        if self.mode == CLASSIFY:
            self.cls.rebuild_order()
            if self.cls.order and not self.cls._consistent():
                self.cls.show_current()         # an image of the new channel set

    def _ask_switch_main(self, n):
        what = "Classify" if self.mode == CLASSIFY else "Analyze"
        cnt = sum(1 for it in self.all_items if self._n_of(*it) == n)
        r = QtWidgets.QMessageBox.question(
            self, "Other channel set",
            f"This image has {n} channel{'s' if n != 1 else ''}.\n\n{what} works on the "
            f"images of one channel set at a time \u2013 at the moment on the "
            f"{self.main_n}-channel images.\n\nSwitch Classify and Analyze to the {cnt} "
            f"image{'s' if cnt != 1 else ''} with {n} channel{'s' if n != 1 else ''}?\n"
            "(Labels, ROIs and results of all images are kept.)")
        if r != QtWidgets.QMessageBox.Yes:
            return False
        self._set_main(n)
        return True

    def _mode_items(self):
        if self.mode == FIGURE or not self.main_n:
            return list(self.all_items)
        return [it for it in self.all_items if self._n_of(*it) in (None, self.main_n)]

    def _update_mixed_ui(self):
        """Hints and options that only matter when the project mixes channel counts."""
        counts = self.channel_counts()
        mixed = len(counts) > 1 or len({len(s["names"]) for s in self.specs}) > 1
        self.lbl_align.setVisible(mixed)
        self.cb_align.setVisible(mixed)
        if len(counts) > 1 and self.n_ch:
            others = [str(n) for n in counts if n != self.n_ch]
            others = others[0] if len(others) == 1 else \
                ", ".join(others[:-1]) + " or " + others[-1]
            self.lbl_mixed.setText(
                f"Settings of the {self.n_ch}-channel images. Images with {others} "
                f"channel{'' if others == '1' else 's'} keep their own settings \u2013 all go "
                "into one PDF.")
            self.lbl_mixed.setVisible(True)
        else:
            self.lbl_mixed.setVisible(False)

    def _general_prefs(self):
        return {"comp_title": self.comp_title, "single_mode": self.single_mode,
                "title_color": self.title_color, "side_um": self.side_um, "sb": self.sb,
                "sb_all": self.sb_all, "pdf": self.pdf_opts, "export": self.export_settings,
                "ui_version": 3}

    def _ui_state(self):
        d = self._general_prefs()
        profs = self._all_profiles()
        main = profs.get(self.main_n) or self._snapshot_profile()
        d.update({"color_idx": main["color_idx"], "comp": main["comp"],
                  "show_single": main["show_single"],
                  "disp": [list(x) if x else None for x in main["disp"]],
                  "range_hi": main["range_hi"], "nav_mode": main["nav_mode"],
                  "profiles": {str(n): self._profile_to_dict(p) for n, p in profs.items()},
                  "file_labels": self.file_labels, "name_scope": self.name_scope,
                  "z_auto": self.z_auto, "z_upright": self.z_upright,
                  "z_order": dict(self.z_order),
                  "annots": {k: v for k, v in self.annots.items() if v},
                  "zooms": {k: v for k, v in self.zooms.items() if v},
                  "main_n": self.main_n,
                  "last_item": list(self.cur) if self.cur else None, "mode": self.mode,
                  "out_dir": str(self.out_dir) if self.out_dir else ""})
        pend = self._pending_ui
        if not self.n_ch and pend:
            # images not loaded (yet / drive not connected): keep the stored channel settings
            for k in ("color_idx", "comp", "show_single", "disp", "range_hi", "nav_mode",
                      "profiles", "main_n", "last_item", "custom_names"):
                if k in pend:
                    d[k] = pend[k]
        return d

    def _init_channels(self, names, ui=None):
        """Sets up the channel sets from the first image of a project (and a stored project)."""
        ui = ui or {}
        n = len(names)
        legacy_names = dict(self.custom_names)      # older projects: names of the one set
        self.n_ch, self.profiles = 0, {}
        stored = ui.get("profiles") or {}
        for k, v in stored.items():
            try:
                prof = dict(v)
                prof["custom_names"] = {int(c): nm for c, nm in v.get("custom_names", {}).items()}
                if len(prof["base_names"]) == int(k):
                    self.profiles[int(k)] = prof
            except Exception:
                traceback.print_exc()
        prof = self.profiles.pop(n, None)
        if prof is not None:
            self._refresh_auto_colors(prof, self._meta_for(names))
            self._load_profile(prof)
            if names != prof["base_names"]:
                self.base_names = list(names)
        else:
            self._load_profile(self._new_profile(names))
            if not stored:                          # project of an older version
                self.custom_names = {c: v for c, v in legacy_names.items() if c < n}
                self._apply_channel_prefs(ui)
        main = int(ui.get("main_n") or 0)
        self.main_n = main if main and (main == n or main in self.profiles) else n
        self.stats = {}
        self._rebuild_channels()
        self.sync_controls()
        self.cls.init_channels(self.main_names())
        self.ana.init_channels(self.main_names())
        self._update_mixed_ui()

    @staticmethod
    def _quiet(widgets, fn):
        for w in widgets:
            w.blockSignals(True)
        try:
            fn()
        finally:
            for w in widgets:
                w.blockSignals(False)

    def sync_controls(self):
        """Pushes the whole state into the controls without firing signals."""
        for c, cc in enumerate(self.chan):
            cc.set_color(self.color_idx[c])
            cc.set_comp(self.comp[c])
            cc.set_single(self.show_single[c])
            cc.set_auto(not self.auto_skipped(c))
            if self.disp[c] is not None:
                cc.set_limits(self.range_hi[c])
                cc.set_values(*self.disp[c])
        ws = [self.cb_single, self.cb_nav, self.ck_roi, self.sp_side, self.ck_sb, self.sp_sb,
              self.cb_sbpos, self.cb_sbcol, self.cb_sbmode, self.ck_sball, self.ed_cap,
              self.sp_rows,
              self.ck_land, self.ck_smooth, self.ck_crops, self.ck_mip, self.ck_tcol,
              self.ed_pdftitle, self.cb_dpi, self.ck_secpage, self.ed_comp_title, self.A["crop"],
              self.cb_align]

        def push():
            self.cb_single.setCurrentIndex([m for m, _ in SINGLE_MODES].index(self.single_mode))
            self.cb_nav.clear()
            self.cb_nav.addItem("Merge", "comp")
            for c, nm in enumerate(self.labels()):
                self.cb_nav.addItem(f"Channel: {nm}", str(c))
            self.cb_nav.setCurrentIndex(max(0, self.cb_nav.findData(self.nav_mode)))
            self.ck_roi.setChecked(self.roi_on)
            self.A["crop"].setChecked(self.roi_on)
            self.sp_side.setValue(self.side_um)
            self._push_sb_widgets()
            self.ck_sball.setChecked(self.sb_all)
            if self.ed_cap.text() != self.caption_override:
                self.ed_cap.setText(self.caption_override)
            self.sp_rows.setValue(int(self.pdf_opts["rows"] or 0))
            self.ck_land.setChecked(bool(self.pdf_opts["landscape"]))
            self.ck_smooth.setChecked(bool(self.pdf_opts["smooth"]))
            self.ck_crops.setChecked(bool(self.pdf_opts["crops"]))
            self.ck_secpage.setChecked(bool(self.pdf_opts.get("section_page")))
            self.cb_align.setCurrentIndex(max(0, self.cb_align.findData(
                self.pdf_opts.get("align", "auto"))))
            self.cb_dpi.setCurrentIndex(max(0, self.cb_dpi.findData(int(self.pdf_opts.get("dpi", 600)))))
            if self.ed_pdftitle.text().strip() != self.pdf_opts.get("title", ""):
                self.ed_pdftitle.setText(self.pdf_opts.get("title", ""))
            self.ck_mip.setChecked(self.z_mode == "mip")
            self.ck_tcol.setChecked(self.title_color)
            pass
        self._quiet(ws, push)
        self._sync_names()
        self._sync_z()

    def _sync_z(self):
        ws = [self.z_slider, self.sp_zmin, self.sp_zmax]

        def push():
            nz = max(self.n_z, 1)
            self.z_slider.setRange(1, nz)
            self.z_slider.setValue(self.z + 1)
            for sp in (self.sp_zmin, self.sp_zmax):
                sp.setRange(1, nz)
            self.sp_zmin.setValue(self.zmin + 1)
            self.sp_zmax.setValue(self.zmax + 1)
        self._quiet(ws, push)
        self.zbar.setVisible(self.n_z > 1)
        self.sp_z.set_quiet(self.z + 1, self.n_z)
        self.sp_z.setVisible(self.z_mode == "plane")
        self.lbl_z.setText(f"/ {self.n_z}" if self.z_mode == "plane"
                           else f"MIP {self.zmin + 1}–{self.zmax + 1}")
        self._sync_t()

    def _sync_t(self):
        if not hasattr(self, "t_slider"):
            return
        self._quiet([self.t_slider], lambda: (self.t_slider.setRange(1, max(1, self.n_t)),
                                              self.t_slider.setValue(self.t + 1)))
        self.tbar.setVisible(self.n_t > 1)
        self.sp_t.set_quiet(self.t + 1, self.n_t)
        tt = time_text(self.info, self.t) if self.info is not None else ""
        sep = " \u00b7 "
        self.lbl_t.setText(f"/ {self.n_t}" + ("  \u00b7 " + tt.split(sep, 1)[1]
                                               if sep in tt else ""))

    def set_t(self, t):
        """Time point of a time-lapse file (Figure mode)."""
        if not self.cur or self.n_t <= 1:
            return
        t = int(np.clip(t, 0, self.n_t - 1))
        if t == self.t:
            return
        self.t = t
        self._z_changed()

    def step_t(self, d):
        if self.n_t <= 1:
            self.status("This image has no time points", "info", 2500)
            return
        self.set_t(self.t + d)

    def _t_key(self, d):
        if self.mode == CLASSIFY:
            self.cls.step_t(d)
        elif self.mode == ANALYZE:
            self.ana.step_t(d)
        else:
            self.step_t(d)

    def names(self):
        return [self.custom_names.get(c, self.base_names[c]) for c in range(self.n_ch)]

    def _colors(self):
        return [COLOR_CYCLE[i][1] for i in self.color_idx]

    def status(self, text, kind="ok", ms=6000):
        col = {"ok": "#7bd88f", "warn": "#ffb454", "err": "#ff6b6b", "info": "#bbbbbb"}[kind]
        self.statusBar().setStyleSheet(f"QStatusBar {{ color: {col}; }}")
        self.statusBar().showMessage(keys(text), ms)

    def focus_image(self):
        if self.planning:
            self.plan_page.plateview.setFocus()
            return
        {CLASSIFY: self.cls.view.focus_target(), ANALYZE: self.ana.view.gview}.get(self.mode, self.gview).setFocus()

    def _show_editor(self, on):
        if not on:
            self.center.setCurrentIndex(0)
        else:
            self.center.setCurrentIndex({FIGURE: 1, CLASSIFY: 2, ANALYZE: 3}[self.mode])
        self.right_inner.setEnabled(bool(on))
        self.cls.settings.setEnabled(bool(on) or self.n_ch > 0)
        self.ana.settings.setEnabled(bool(on))
        self._apply_mode_actions()
        self.b_pdf_side.setEnabled(bool(self.specs) and not self._pdf_running)
        self._side_export_buttons()
        if not on:
            self.empty.set_recent(self._start_rows())
            busy = self.explorer._busy
            off = "" if (self.ws.roots or self.ws.loose) else self._offline_text()
            self.empty.wait.setText(busy if (self.ws.roots or self.ws.loose) else
                                    f"<span style='color:#e6a03c'>\u25cb {off}</span>"
                                    if off else "")
            self.preview.clear("")
        self._update_title()

    def _update_title(self):
        if self.planning and getattr(self, "_side_page", "") == "plato":
            self.setWindowTitle(f"PLATO — {APP_NAME}")
        elif self.mode == FIGURE and self.cur and not self.planning:
            path, p = self.cur
            n_series = len(self.ws.series_infos(path) or [1])
            ser = f" (Series {p + 1})" if n_series > 1 else ""
            self.setWindowTitle(f"{Path(path).name}{ser} — {self._project_name()} — {APP_NAME}")
        elif self.out_dir:
            self.setWindowTitle(f"{self._project_name()} — {APP_NAME}")
        else:
            self.setWindowTitle(APP_NAME)

    def _project_name(self):
        if not self.out_dir:
            return "Untitled"
        d = Path(self.out_dir)
        return d.parent.name if d.name.lower() == "figure_output" else d.name

    # ================================================================== workspace / items
    def _is_compatible(self, path, p):
        """Figure mode takes every image; Classify / Analyze the images of the main set."""
        n = self._n_of(path, p)
        return n is None or self.mode == FIGURE or not self.main_n or n == self.main_n

    def _incompatible_text(self, path, p):
        n = self._n_of(path, p)
        return f"{n} channel{'s' if n != 1 else ''}" if n else "incompatible"

    def _on_ws_busy(self, text):
        if not text:                        # all files read: is the main channel set still there?
            QtCore.QTimer.singleShot(0, self._check_main)

    def _check_main(self):
        if not self.n_ch:
            return
        before = self.main_n
        self._ensure_main()
        if self.main_n != before and self.mode != FIGURE:
            self.set_mode(self.mode, initial=True)

    def _ensure_main(self):
        """Classify / Analyze need images: if none with main_n channels is left (files
        removed), switch to the channel count of the first image."""
        if self.explorer._busy or any(self._n_of(*it) is None for it in self.all_items):
            return                      # still reading the files
        counts = self.channel_counts()
        if counts and self.main_n not in counts:
            first = next((self._n_of(*it) for it in self.all_items if self._n_of(*it)), None)
            if first:
                self._set_main(first)

    def _announce_file_warnings(self):
        """Tells once per file about files that could only be opened partly (e.g. an ND2
        file whose acquisition was not finished). The ⚠ in the file list stays."""
        seen = self.__dict__.setdefault("_warned_files", set())
        new = []
        for f in self.ws.files:
            infos = self.ws.series_infos(f)
            if infos and infos[0].warning and f not in seen:
                seen.add(f)
                new.append((f, infos[0].warning))
        if new:
            f, w = new[0]
            more = (f"  (+{len(new) - 1} more file(s) – marked ⚠ in the list)"
                    if len(new) > 1 else "")
            self.status(f"⚠ {Path(f).name}: {w}{more}", "warn", 30000)

    def _on_ws_changed(self):
        # first readable image defines the channels of the project
        if not self.n_ch:
            for f in self.ws.files:
                infos = self.ws.series_infos(f)
                if infos:
                    self._init_channels(infos[0].names, self._pending_ui)
                    break
        items = []
        for f in self.ws.files:
            infos = self.ws.series_infos(f)
            raw = self.ws.infos.get(f)
            if infos:
                items += [(f, p) for p in range(len(infos))]
            elif raw is None or raw == "cloud":
                items.append((f, 0))
        old_cur = self.cur
        self.all_items = items
        self._z_convert_specs()
        if self.n_ch:
            self._ensure_main()
        items = self.items = self._mode_items()
        self._update_mixed_ui()
        self.ws.skip_dirs = {str(self.out_dir)} if self.out_dir else set()
        self.explorer.rebuild()
        self._set_badges()
        self._announce_file_warnings()
        self.refresh_panel_list()
        if self.mode == CLASSIFY:
            self.cls.rebuild_order()
        if items:
            if old_cur in items:
                if self.mode == ANALYZE:
                    if self.ana.key not in items:
                        self.ana.activate()
                    self.explorer.set_current(*self.ana.key)
                    if self.center.currentIndex() != 3:
                        self._show_editor(True)
                else:
                    self.explorer.set_current(*old_cur)
                if self.mode == FIGURE and self.center.currentIndex() != 1:
                    self._show_editor(True)
            else:
                want = tuple(self._pending_last) if self._pending_last else None
                if want in items:
                    self._pending_last = None
                    start = items.index(want)
                elif self._pending_last and self.explorer._busy:
                    return              # wait until the remembered image is known
                else:
                    start = next((k for k, it in enumerate(items) if it not in self.excluded), 0)
                    self._pending_last = None
                if self.mode == FIGURE:
                    self.open_item(start, first=True)
                elif self.mode == ANALYZE:
                    self.open_item(start, first=True, show=False)
                    self.ana.activate()
                else:
                    self.open_item(start, first=True, show=False)
                    self.cls.show_current()
                self._show_editor(True)
        else:
            self.cur = None
            self._show_editor(False)

    def _on_explorer_open(self, path, p):
        raw = self.ws.infos.get(path)
        if raw == "cloud" or raw is None:
            if raw == "cloud":
                self.status(f"Downloading {Path(path).name} from OneDrive …", "info", 0)
            QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                raw = self.ws.probe_now(path)
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
            self.statusBar().clearMessage()
        if isinstance(raw, Exception):
            self.status(f"{Path(path).name} cannot be read: {raw}", "err", 0)
            return
        if not self._is_compatible(path, p):
            if not self._ask_switch_main(self._n_of(path, p)):
                return
        if (path, p) not in self.items:
            self._on_ws_changed()
        if (path, p) not in self.items:
            return
        if self.mode == CLASSIFY:
            self.cls.show_key(path, p)
        elif self.mode == ANALYZE:
            self.ana.show(path, p)
        else:
            self.open_item(self.items.index((path, p)))

    def _explorer_menu(self, nodes, gpos):
        nodes = [n for n in nodes if n]
        if not nodes:
            return
        m = QtWidgets.QMenu(self)
        d = nodes[0]
        kinds = {n["kind"] for n in nodes}
        if d["kind"] == "offline":
            m.addAction("Check again (drive connected?)", self._check_reconnect)
            m.addAction("Remove this folder from the project",
                        lambda: (self.ws.remove_root(d["path"]), self._save()))
            m.exec(gpos)
            return
        if d["kind"] in ("file", "series") and len(nodes) == 1:
            p = d["p"] if d["p"] is not None else 0
            m.addAction(icon("next", 16), "Open", lambda: self._on_explorer_open(d["path"], p))
            if self.mode == FIGURE:
                m.addAction("Channel labels of this file\u2026",
                            lambda: self.edit_file_labels(d["path"]))
            if self.mode == FIGURE and (d["path"], p) in self.items:
                excl = (d["path"], p) in self.excluded
                m.addAction(icon("include" if excl else "exclude", 16),
                            "Include in PDF" if excl else "Exclude from PDF",
                            lambda: self._exclude_series(d["path"], p))
            m.addSeparator()
        sample_paths = [n["path"] for n in nodes if n["kind"] in ("root", "folder", "file")]
        if sample_paths:
            m.addAction("Set sample name…", lambda: self.cls.set_sample_name(sample_paths))
        sel_keys = [key_of(*it) for it in self._items_of_nodes(nodes)]
        if sel_keys:
            m.addAction(icon("samples", 16), f"Samples && conditions…  ({len(sel_keys)})",
                        lambda: self.samples_dialog(sel_keys))
        sel_items = self._items_of_nodes(nodes)
        if self.mode == CLASSIFY:
            keys = [key_of(*it) for it in sel_items if key_of(*it) in self.cls.labels]
            if keys:
                what = Path(d["path"]).name if len(nodes) == 1 else "the selection"
                m.addAction(icon("trash", 16), f"Reset labels  ({len(keys)})",
                            lambda: self.cls.reset_labels(keys, what))
        z_files = []
        for it in sel_items:
            inf = self._z_info(*it)
            if inf is not None and inf.n_z > 1 and it[0] not in z_files:
                z_files.append(it[0])
        if z_files:
            flipped = self._z_flip_of(z_files[0], 0)
            n = len(z_files)
            m.addAction(f"{'Z order as recorded' if flipped else 'Reverse Z order'}  "
                        f"({n} file{'s' if n != 1 else ''})",
                        lambda: self.z_flip_files(z_files, not flipped))
            if any(f in self.z_order for f in z_files):
                m.addAction("Z order automatic again",
                            lambda: self.z_reset_files(z_files))
        if len(sel_items) == 1:
            m.addAction("Image Information && Metadata\u2026",
                        lambda it=sel_items[0]: self.show_image_info(it[0], it[1]))
        if sel_items:
            m.addAction(icon("decon", 16), f"Deconvolve\u2026  ({len(sel_items)} image"
                                           f"{'s' if len(sel_items) != 1 else ''})",
                        lambda: self.open_deconvolution(selection=sel_items))
            m.addAction(icon("tiff", 16), f"Export TIFF…  ({len(sel_items)} image"
                                          f"{'s' if len(sel_items) != 1 else ''})",
                        lambda: self.export_tiff_dialog(selection=sel_items))
        m.addSeparator()
        m.addAction(icon("explorer", 16), f"Reveal in {FILE_MANAGER}",
                    lambda: show_in_explorer(d["path"]))
        m.addAction("Copy path", lambda: QtWidgets.QApplication.clipboard().setText(
            "\n".join(n["path"] for n in nodes if n.get("path"))))
        if d["kind"] == "root":
            n_rem = self.ws.removed_count(d["path"])
            if n_rem:
                m.addAction(f"Show {n_rem} removed file(s) again",
                            lambda: self.ws.restore_removed(d["path"]))
            m.addAction(icon("refresh", 16), "Refresh", self.ws.rescan)
        m.addSeparator()
        if kinds <= {"root"}:
            txt = "Remove folder from project" if len(nodes) == 1 else \
                f"Remove {len(nodes)} folders from project"
        else:
            txt = "Remove from project"
        if "loose_root" not in kinds:
            m.addAction(icon("remove", 16), txt + "  (Del)", lambda: self.remove_nodes(nodes))
        m.exec(gpos)

    def _items_of_nodes(self, nodes):
        out = []
        for n in nodes:
            if n["kind"] == "series" or (n["kind"] == "file" and n.get("p") is not None):
                cand = [(n["path"], n["p"])]
            elif n["kind"] == "file":
                cand = [it for it in self.all_items if it[0] == n["path"]]
            elif n["kind"] in ("root", "folder"):
                pre = norm(n["path"]) + os.sep
                cand = [it for it in self.all_items if norm(it[0]).startswith(pre)]
            else:
                cand = [it for it in self.all_items if self.ws.root_of.get(it[0]) is None]
            for it in cand:
                if it in self.all_items and it not in out:
                    out.append(it)
        return out

    def remove_selected(self):
        nodes = [n for n in self.explorer.tree.selected_data() if n]
        if not nodes and self.cur:
            nodes = [{"kind": "file", "path": self.cur[0], "p": None}]
        if nodes:
            self.remove_nodes(nodes)

    def remove_nodes(self, nodes):
        roots = [n["path"] for n in nodes if n["kind"] == "root"]
        files = set()
        for n in nodes:
            if n["kind"] in ("file", "series"):
                files.add(n["path"])
            elif n["kind"] == "folder":
                pre = norm(n["path"]) + os.sep
                files |= {f for f in self.ws.files if norm(f).startswith(pre)}
        for r in roots:
            pre = norm(r) + os.sep
            files -= {f for f in files if norm(f).startswith(pre)}
        all_files = set(files)
        for r in roots:
            pre = norm(r) + os.sep
            all_files |= {f for f in self.ws.files if norm(f).startswith(pre)}
        if not all_files and not roots:
            return
        self._store_figure()
        affected = [s for f in self.figures for s in (f.get("specs") or [])
                    if s["file"] in all_files]
        n_labels = sum(1 for k in self.cls.labels if split_key(k)[0] in all_files)
        what = []
        if roots:
            what += [f"  • folder {Path(r).name}" for r in roots[:6]]
        what += [f"  • {Path(f).name}" for f in sorted(files)[:8]]
        if len(files) > 8:
            what.append(f"  … and {len(files) - 8} more files")
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Question)
        box.setWindowTitle("Remove from project")
        txt = "Remove from the project?\n\n" + "\n".join(what) + \
              "\n\nNothing is deleted on disk."
        if n_labels:
            txt += f"\n{n_labels} classification label(s) of these images are kept in the results."
        b_keep = None
        if affected:
            txt += f"\n\n{len(affected)} figure panel(s) use these images" + \
                (" (in several figures)." if len(self.figures) > 1 else ".")
            b_all = box.addButton("Remove, including their panels", QtWidgets.QMessageBox.DestructiveRole)
            b_keep = box.addButton("Remove, keep panels", QtWidgets.QMessageBox.AcceptRole)
        else:
            b_all = box.addButton("Remove", QtWidgets.QMessageBox.AcceptRole)
        box.addButton(QtWidgets.QMessageBox.Cancel)
        box.setText(txt)
        box.exec()
        clicked = box.clickedButton()
        if clicked is None or clicked not in (b_all, b_keep):
            return
        self._push_undo("remove files")
        if clicked is b_all and affected:
            self.specs[:] = [s for s in self.specs if s["file"] not in all_files]
            for k, f in enumerate(self.figures):
                if k != self.fig_cur and f.get("specs"):
                    f["specs"][:] = [s for s in f["specs"] if s["file"] not in all_files]
        self.excluded = {e for e in self.excluded if e[0] not in all_files}
        self.prefetcher.cancel()
        for f in all_files:
            self.pool.discard(f)
            self.cache.drop_file(f)
            self.renderer.forget(f)
        for r in roots:
            self.ws.remove_root(r)
        if files:
            self.ws.remove_files(sorted(files))
        self._save()
        self.status(f"Removed {len(roots)} folder(s) and {len(files)} file(s) from the project", "warn")

    def _exclude_series(self, path, p):
        if (path, p) not in self.items:
            return
        i = self.items.index((path, p))
        if self.cur != (path, p):
            self.open_item(i)
        self.toggle_exclude(advance=False)

    # ================================================================== project
    def _recent(self, check=True):
        lst = settings().value("recent_projects", []) or []
        if isinstance(lst, str):
            lst = [lst]
        if not check:
            return list(lst)
        # a project on a drive / share that does not answer right now stays in the list
        return [p for p in lst if probe_exists(p, 0.3) is not False]

    def _remember_project(self, path=None):
        if not self.out_dir:
            return
        sp = str(path or Path(self.out_dir) / SESSION_FILE)
        # no drive checks here: this runs at every save
        lst = [p for p in self._recent(check=False) if os.path.normcase(p) != os.path.normcase(sp)]
        st = settings()
        st.setValue("recent_projects", [sp] + lst[:MAX_RECENT - 1])
        if path is None:
            st.setValue("last_session", sp)

    @staticmethod
    def _recent_label(e, st):
        label = f"{e.get('name', '')}   ({PLU.fmt_date(e.get('created', ''))})"
        if st is None:
            label += "  \u2013 checking \u2026"
        elif st[0] != "ok":
            label += f"  \u2013 {st[1]}"
        return label

    def _lib_checker(self):
        """Checks in the background whether the drives of the projects are connected - a
        drive or network share that does not answer must never freeze the menu."""
        if getattr(self, "_lib_check", None) is None:
            self._lib_check = self.library.status_checker(self)
            self._lib_check.done.connect(self._on_lib_status)
        return self._lib_check

    def _on_lib_status(self, results):
        for f, (act, e) in list(getattr(self, "_recent_acts", {}).items()):
            if f in results:
                try:
                    act.setText(self._recent_label(e, results[f]))
                except RuntimeError:
                    pass                    # the menu was rebuilt meanwhile
        try:
            if self.center.currentIndex() == 0:
                self.empty.set_recent(self._start_rows(check=False))
        except Exception:
            traceback.print_exc()

    def _fill_recent_menu(self):
        self.m_recent.clear()
        entries = self.library.recent(10)
        self._recent_acts = {}
        for e in entries:
            act = self.m_recent.addAction(self._recent_label(e, self.library.cached_status(e)),
                                          lambda e=e: self.open_library_entry(e))
            act.setToolTip(e.get("out_dir", ""))
            self._recent_acts[e.get("file", "")] = (act, e)
        if entries:
            self._lib_checker().check(entries)
        known = {os.path.normcase(str(Path(e.get("out_dir", "")) / SESSION_FILE))
                 for e in self.library.entries}
        lst = [p for p in self._recent() if os.path.normcase(p) not in known]
        if lst:
            self.m_recent.addSeparator()
        for p in lst:
            self.m_recent.addAction(project_label(p),
                                    lambda p=p: self.load_project(p)).setToolTip(p)
        if not entries and not lst:
            a = self.m_recent.addAction("(none)")
            a.setEnabled(False)
        self.m_recent.addSeparator()
        self.m_recent.addAction(self.A["project_library"])
        self.m_recent.addAction("Clear list", lambda: settings().setValue("recent_projects", []))

    def _reset_project(self):
        if self._lib_timer.isActive():
            self._lib_flush()
        self._undo, self._redo = [], []
        self.prefetcher.cancel()
        self.pool.close()
        self.cache = SourceCache(cache_budget_mb())
        self.renderer.cache = self.cache
        self.prefetcher.cache = self.cache
        self.renderer._red.clear()
        self.renderer._crops.clear()
        self.out_dir = None
        self.ws.clear()
        self.items, self.all_items, self.specs, self.sections = [], [], [], []
        self.figures, self.fig_cur = [{"uid": 0, "name": "Figure 1"}], 0
        self.excluded, self.custom_names = set(), {}
        self.z_auto, self.z_upright, self.z_order = True, False, {}
        self._z_push()
        self.annots = {}
        self.zooms = {}
        self.set_annot_tool(None)
        self.preview.set_annots([], None, [], None)
        self.profiles, self.main_n, self.file_labels = {}, 0, {}
        self.active_section, self._uid = None, 0
        self.n_ch, self.base_names, self.chan = 0, [], []
        self.color_idx, self.comp, self.show_single, self.disp, self.range_hi = [], [], [], [], []
        self.color_manual, self.color_src = [], []
        self.stats = {}
        self.cur, self.info = None, None
        self.roi_on, self.roi_cx, self.roi_cy = False, 0.0, 0.0
        self.caption_override = ""
        self.z_mode, self.z, self.zmin, self.zmax = "plane", 0, 0, 0
        self.t, self.n_t = 0, 1         # time point (time-lapse files)
        self.pdf_opts["title"] = ""
        self._pending_ui = None
        self._pending_last = None
        self._last_pdf = None
        self.A["open_pdf"].setEnabled(False)
        self.cls.reset()
        self.ana.reset()
        self.meta.from_dict({})
        for w in list(self._windows_3d):
            w.close()
        self._rebuild_channels()
        self.img_base.clear()
        self.img_detail.clear()
        self.refresh_panel_list()
        self.sync_controls()
        self.explorer.rebuild()
        self._show_editor(False)

    def _adopt_session(self, sess, out_dir):
        """Takes over panels, sections, exclusions, labels and settings of a stored session."""
        self.out_dir = Path(out_dir)
        self.ws.skip_dirs = {str(self.out_dir)}
        self._apply_general_prefs(sess["ui"])
        self.specs = list(sess["specs"])
        self.excluded = {tuple(e) for e in sess["excluded"]}
        self.custom_names = dict(sess["channel_names"])
        self._uid = max([int(s.get("uid", 0)) for s in self.specs] + [0])
        for s in self.specs:
            if "uid" not in s:
                self._uid += 1
                s["uid"] = self._uid
        self.sections = [dict(s) for s in sess["sections"] if "uid" in s]
        self._uid = max([self._uid] + [int(s["uid"]) for s in self.sections])
        sec_ids = {s["uid"] for s in self.sections}
        for s in self.specs:
            if s.get("section") not in sec_ids:
                s["section"] = None
        self.active_section = self.sections[-1]["uid"] if self.sections else None
        self._normalize_specs()
        self._adopt_figures(sess)
        self._pending_ui = sess["ui"]
        self._pending_last = (sess["ui"] or {}).get("last_item")
        ui = sess["ui"] or {}
        self.file_labels = {str(f): {str(k): str(v) for k, v in d.items() if v}
                            for f, d in (ui.get("file_labels") or {}).items() if d}
        if ui.get("name_scope") in ("section", "file", "set"):
            self.name_scope = ui["name_scope"]
        self.z_auto = bool(ui.get("z_auto", True))
        self.z_upright = bool(ui.get("z_upright", False))
        self.z_order = {str(k): v for k, v in (ui.get("z_order") or {}).items()
                        if v in ("flipped", "recorded")}
        self._z_push()
        self.annots = {str(k): [dict(a) for a in v] for k, v in (ui.get("annots") or {}).items()
                       if isinstance(v, list)}
        self.zooms = {str(k): dict(v) for k, v in (ui.get("zooms") or {}).items()
                      if isinstance(v, dict)}
        self.cls.from_dict(sess.get("classify"))
        self.ana.from_dict(sess.get("analyze"))
        self.meta.from_dict(sess.get("meta"))
        sp = sess.get("plan") or {}
        if sp.get("plates") or sp.get("steps") or sp.get("analyses"):
            # the plate plan of the project (the old lab book files are no longer used)
            self.plan.from_dict(sp)
        self.update_classify_actions()

    def load_project(self, session_path):
        """Opens a stored project (figure_session.json): folders, files, panels, labels."""
        session_path = Path(session_path)
        if not session_path.exists():
            self.status(f"Project not found: {session_path}", "err", 0)
            return
        sess = load_session(session_path)
        out_dir = session_path.parent
        snapshot = session_path.suffix.lower() == PROJECT_EXT
        in_lib = os.path.normcase(str(session_path.parent)) == \
            os.path.normcase(str(self.library.folder))
        if snapshot:
            stored = (sess["ui"] or {}).get("out_dir") or ""
            # a library copy always belongs to its output folder, also when the drive with
            # it is not connected right now
            out_dir = Path(stored) if stored and (in_lib or
                                                  probe_exists(Path(stored).parent) is True) \
                else session_path.parent
            self._backup_working_session(out_dir, session_path)
        self._reset_project()
        self._adopt_session(sess, out_dir)
        wsd = sess.get("workspace")
        if wsd:
            self.ws.from_dict(wsd)
        else:                           # older projects: list of files
            self.ws.from_dict({"loose": [f for f in sess["files"] if os.path.exists(f)]})
        missing = [f for f in (wsd or {}).get("loose", sess["files"]) if not os.path.exists(f)]
        self._remember_project()
        if snapshot:
            if not in_lib:
                self._remember_project(session_path)
            self._save()
        mode = (sess["ui"] or {}).get("mode", FIGURE)
        self.set_mode(mode if mode in (CLASSIFY, ANALYZE) else FIGURE)
        msg = (f"Opened '{session_path.name}'" if snapshot and not in_lib else
               f"Opened project '{self._project_name()}'") + f" — {len(self.specs)} panels"
        if self.cls.labels:
            msg += f", {len(self.cls.labels)} labels"
        if self.ws.offline:
            msg += " \u2013 " + self._offline_text()
        elif missing:
            msg += f"; {len(missing)} file(s) not found: " + ", ".join(Path(m).name for m in missing[:3])
        self.status(msg, "warn" if missing or self.ws.offline else "ok", 15000)
        self.refresh_panel_list()
        self._update_title()

    def _session_kwargs(self):
        files = list(dict.fromkeys(p for p, _ in self.all_items))
        self._store_figure()
        figs = [{k: f.get(k) for k in ("uid", "name", "specs", "sections", "active", "title",
                                       "sb_mode", "sb_fig", "layout")}
                for f in self.figures]
        return dict(files=files, specs=self.specs, excluded=self.excluded,
                    channel_names=self.custom_names, ui=self._ui_state(), sections=self.sections,
                    workspace=self.ws.to_dict(), classify=self.cls.to_dict(),
                    analyze=self.ana.to_dict(), figures=figs, figure_current=self.fig_cur,
                    meta=self.meta.to_dict(),
                    plan=self.plan.to_dict() if self.plan.plates else {})

    def _backup_working_session(self, out_dir, source):
        """Opening a saved .doma version replaces the working project of its output folder -
        keep a copy of the working project first."""
        cur = Path(out_dir) / SESSION_FILE
        try:
            if probe_exists(cur) is True and cur.read_bytes() != Path(source).read_bytes():
                bdir = Path(out_dir) / "Project_Backups"
                bdir.mkdir(parents=True, exist_ok=True)
                cur_copy = bdir / f"figure_session_{datetime.now():%Y%m%d_%H%M%S}.json"
                cur_copy.write_bytes(cur.read_bytes())
        except Exception:
            traceback.print_exc()

    # ---- project library (projlib.py)
    def _out_reachable(self):
        """Can the working project be written (the drive with the images is connected)?"""
        if not self.out_dir:
            return False
        out = Path(self.out_dir)
        kind = drive_kind(out)
        if kind == "none":
            return False                     # the drive (letter) is not connected
        if kind == "local":
            return True                      # never wait: a busy SSD is simply slower to save
        key = os.path.normcase(str(out))
        r = probe_exists(out, 0.3)
        if r is not True:
            r2 = probe_exists(out.parent, 0.3)
            r = True if r2 is True else (None if (r is None or r2 is None) else False)
        if r is None:
            # the drive did not answer at once - busy (e.g. a large copy) or a network share
            # that is not reachable: keep the last answer, so a busy drive is still saved to
            # and an unreachable share is not
            return self._out_ok.get(key, False)
        self._out_ok[key] = r
        return r

    def _media_paths(self):
        dirs = list(self.ws.roots) + [r for r in self.ws.offline if r not in self.ws.roots]
        for f in self.ws.loose:
            d = str(Path(f).parent)
            if d not in dirs:
                dirs.append(d)
        return dirs

    def _has_content(self):
        return bool(self.all_items or self.specs or self.ws.roots or self.ws.loose
                    or self.ws.offline or self.cls.labels or any(self.ana.rois.values()))

    def _lib_flush(self):
        self._lib_timer.stop()
        if not self.out_dir or not self._has_content():
            return
        try:
            e = self.library.store(self.out_dir, self._project_name(), self._session_kwargs(),
                                   self._media_paths())
            self._lib_entry = e
        except Exception as ex:
            traceback.print_exc()
            self.status(f"Could not save the copy in the project library: {ex}", "warn")

    def _set_library_folder(self, folder):
        settings().setValue("project_library", str(folder))

    def _start_rows(self, check=True):
        """The newest projects for the start page - at once with the last known state of their
        drives; check=True updates the states in the background (_on_lib_status)."""
        rows = []
        try:
            if not self.library.entries:
                self._import_recent_into_library()
            entries = self.library.recent(6)
            for e in entries:
                st = self.library.cached_status(e)
                state, text = (st[0], st[1]) if st else ("checking", "checking \u2026")
                rows.append((f"lib:{e['file']}", e.get("name", ""),
                             PLU.fmt_date(e.get("created", "")), state, text))
            if check and entries:
                self._lib_checker().check(entries)
        except Exception:
            traceback.print_exc()
        return rows

    def _open_start_link(self, href):
        if href == "library:":
            self.project_library_dialog()
            return
        if href.startswith("lib:"):
            f = href[4:]
            e = next((x for x in self.library.entries if x["file"] == f), None)
            if e is not None:
                self.open_library_entry(e)
                return
            href = f
        self.load_project(href)

    def _import_recent_into_library(self):
        """First start with the library: the projects of the recent list move in."""
        st = settings()
        if st.value("library_imported", "") == "1":
            return
        st.setValue("library_imported", "1")
        for p in reversed(self._recent()):
            try:
                path = Path(p)
                sess = load_session(path)
                ui = sess.get("ui") or {}
                out = ui.get("out_dir") or str(path.parent)
                if self.library.find(out):
                    continue
                kw = dict(files=sess["files"], specs=sess["specs"], excluded=sess["excluded"],
                          channel_names=sess["channel_names"], ui=ui, sections=sess["sections"],
                          workspace=sess.get("workspace"), classify=sess.get("classify"),
                          analyze=sess.get("analyze"), figures=sess.get("figures"),
                          figure_current=sess.get("figure_current", 0), meta=sess.get("meta"),
                          plan=sess.get("plan"))
                outp = Path(out)
                name = outp.parent.name if outp.name.lower() == "figure_output" else outp.name
                if path.suffix.lower() == PROJECT_EXT:
                    name = path.stem
                roots = list((sess.get("workspace") or {}).get("roots") or [])
                e = self.library.store(out, name, kw, roots or [str(outp.parent)])
                when = datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")
                e["created"] = e["saved"] = when
            except Exception:
                traceback.print_exc()
        self.library.save_index()

    def project_library_dialog(self):
        if self._lib_timer.isActive():
            self._lib_flush()
        if not self.library.entries:
            self._import_recent_into_library()
        self.library.refresh(0)
        dlg = PLU.LibraryDialog(self, self.library)
        self._lib_dialog = dlg
        if getattr(self, "_testing", False):
            dlg.show()
            return dlg
        dlg.exec()
        return dlg

    def open_library_entry(self, e):
        """Opens a project of the library - the working project next to the images if it is
        reachable and up to date, else the copy (also without the images)."""
        remapped = False
        while True:
            state, text, fix = self.library.status(e)
            if state == "ok":
                break
            if getattr(self, "_testing", False):
                choice = getattr(self, "_test_offline_choice", "open")
            else:
                choice = PLU.ask_offline(self, e, state, text, fix)
            if choice is None:
                return False
            if choice == "retry":
                continue
            if choice == "remap" and fix:
                self.library.remap_entry(e, *fix)
                remapped = True
                self.status(f"Paths updated: {fix[0]} \u2192 {fix[1]}", "ok", 8000)
                break
            break                                   # open without images
        lib_file = Path(e["file"])
        work = Path(e.get("out_dir") or "") / SESSION_FILE
        use_work = False
        try:
            work_ok = not remapped and probe_exists(work) is True
            if remapped:
                use_work = False            # the working project still has the old paths
            elif work_ok and lib_file.exists():
                use_work = work.stat().st_mtime >= lib_file.stat().st_mtime - 2
            elif work_ok:
                use_work = True
        except OSError:
            use_work = False
        if not lib_file.exists() and not use_work:
            self.status(f"Project file not found: {lib_file}", "err", 0)
            return False
        self.load_project(work if use_work else lib_file)
        return True

    def _offline_text(self):
        if not self.ws.offline:
            return ""
        from .projlib import volume_of
        e = self.library.find(self.out_dir) if self.out_dir else None
        vols = (e or {}).get("media") or []
        names = []
        for r in self.ws.offline:
            v = next((v for v in vols if os.path.normcase(r.replace("\\", "/")).startswith(
                os.path.normcase(str(v.get("root", "")).replace("\\", "/")))), None)
            names.append(drive_text(v) if v else (Path(r).anchor or r))
        names = list(dict.fromkeys(names))
        return (f"images on {', '.join(names)} not connected \u2013 connect the drive, DOMA "
                "opens them automatically")

    def _media_dirs(self):
        dirs = list(self.ws.roots)
        for f in self.ws.loose:
            d = str(Path(f).parent)
            if d not in dirs:
                dirs.append(d)
        return dirs

    def _media_watch(self):
        """Every 3 s: standby / resume and drives that disappear or come back. Open files are
        then dropped (readers.media_changed) and reopened only when the drive is there, so a
        file handle from before is never touched (that would crash DOMA)."""
        now = time.time()
        slept = now - self._media_tick > 20          # the timer did not run: standby
        self._media_tick = now
        self._media_slept = self._media_slept or slept
        if self._media_busy:
            return          # the last check still waits for a drive (busy or not reachable)
        try:
            dirs = self._media_dirs()
        except Exception:
            traceback.print_exc()
            return
        ws = self.ws
        offline = list(ws.offline)
        loose = list(ws.loose) if ws.loose_missing else []
        self._media_busy = True
        sig = self.sig_media

        def run():
            # plain checks, in this thread: a busy or unreachable drive only delays the
            # answer, it never slows down the window - and slow is not 'disconnected'
            res = {"dirs": {}, "offline": {}, "loose": None}
            try:
                for d in dirs:
                    res["dirs"][d] = os.path.isdir(d)
                for r in offline:
                    res["offline"][r] = res["dirs"][r] if r in res["dirs"] else os.path.isdir(r)
                if loose:
                    res["loose"] = ws.missing_loose(plain=True, files=loose)
            except Exception:
                traceback.print_exc()
            try:
                sig.emit(res)
            except RuntimeError:
                pass
        threading.Thread(target=run, daemon=True, name="drive-watch").start()

    def _on_media(self, res):
        self._media_busy = False
        slept, self._media_slept = self._media_slept, False
        missing = {d for d, ok in res["dirs"].items() if not ok}
        gone, back = missing - self._media_missing, self._media_missing - missing
        if slept or gone or back:
            readers.media_changed()
            try:
                self.pool.close()                    # handles from before: never read again
            except Exception:
                traceback.print_exc()
        self._media_missing = missing
        if gone:
            self.status(f"{self._drive_name(sorted(gone)[0])} disconnected \u2013 the images "
                        "return as soon as it is connected again; nothing is lost", "warn", 0)
        if back and not missing:
            self.status(f"{self._drive_name(sorted(back)[0])} connected again \u2013 images "
                        "available", "ok", 8000)
            self._reload_view()
        elif slept and not missing:
            self._reload_view()
        self._check_reconnect(res)

    def _drive_name(self, path):
        e = self.library.find(self.out_dir) if self.out_dir else None
        n = os.path.normcase(str(path).replace("\\", "/"))
        for v in (e or {}).get("media") or []:
            if n.startswith(os.path.normcase(str(v.get("root", "")).replace("\\", "/"))):
                return "Drive " + drive_text(v)
        anchor = Path(path).anchor
        return f"Drive {anchor}" if anchor and anchor not in ("/", "\\") else "The drive"

    def _reload_view(self):
        """Show the current image again (after the drive came back)."""
        try:
            if self.mode == FIGURE and self.cur:
                self.schedule_render()
            elif self.mode == CLASSIFY:
                self.cls.show_current()
            elif self.mode == ANALYZE and getattr(self.ana, "key", None):
                self.ana.load()
        except Exception:
            traceback.print_exc()

    def _check_reconnect(self, found=None):
        """Every few seconds: is the drive with the images of the project back?
        found: the answers of the background drive check (None: check here)."""
        if not (self.ws.offline or self.ws.loose_missing):
            return
        try:
            back = self.ws.reconnect(found)
        except Exception:
            traceback.print_exc()
            return
        if back:
            self.status(f"Drive connected \u2013 {len(back)} folder"
                        f"{'s' if len(back) != 1 else ''} of the project available again",
                        "ok", 10000)
            if self.center.currentIndex() == 0:
                self.empty.wait.setText("Scanning folders \u2026")
            self._save()

    def save_project(self):
        if not self.out_dir or not (self.all_items or self.specs or self.ws.roots or self.ws.loose):
            self.status("Nothing to save yet \u2013 open a folder first", "warn")
            return
        self._save()
        self.status(f"Project saved: {Path(self.out_dir) / SESSION_FILE}  "
                    "(DOMA also saves automatically after every change)", "ok", 8000)

    def save_project_as(self, path=None):
        if not self.out_dir or not (self.all_items or self.specs or self.ws.roots or self.ws.loose):
            self.status("Nothing to save yet \u2013 open a folder first", "warn")
            return None
        if path is None:
            name = safe_name(self.pdf_opts.get("title") or self._project_name(), 60) or "Project"
            default = Path(self.out_dir) / f"{name}_{datetime.now():%Y-%m-%d_%H%M}{PROJECT_EXT}"
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self, "Save project as", str(default), f"DOMA project (*{PROJECT_EXT})")
            if not path:
                return None
        path = Path(path)
        if path.suffix.lower() != PROJECT_EXT:
            path = path.with_suffix(PROJECT_EXT)
        try:
            self._save()
            path.parent.mkdir(parents=True, exist_ok=True)
            save_session(path, **self._session_kwargs())
        except Exception as e:
            self.status(f"Could not save the project: {e}", "err", 0)
            return None
        self._remember_project(path)
        self.status(f"Project saved as {path.name} \u2013 open it again with File \u203a Open "
                    "Project or by double-click", "ok", 10000)
        return path

    # ---------------------------------------------------------------- updates
    def check_updates(self, manual=False):
        """1. the source folder DOMA was installed from (files only), 2. the latest GitHub
        release (only if switched on, or when asked via Help › Check for Updates)."""
        from . import updater
        online = manual or self.A["update_auto"].isChecked()

        def job():
            try:
                res = updater.check()
            except Exception as e:
                res = {"status": "error", "error": str(e)}
            if res.get("status") != "update" and online and updater.github_repo():
                try:
                    res["online"] = updater.check_online()
                except Exception as e:
                    res["online"] = {"status": "error", "error": str(e)}
            self.sig_update.emit(res, manual)
        threading.Thread(target=job, daemon=True, name="update-check").start()

    def _on_update_check(self, res, manual):
        from . import updater
        st = res.get("status")
        on = res.get("online") or {}
        new_online = on.get("status") == "online"
        skipped = str(settings().value("updates/skip", "")) == str(on.get("tag", ""))
        self._update_res = res
        self._update_btn.setVisible(st == "update" or (new_online and (manual or not skipped)))
        if st == "update" and not manual:
            self.status(f"A new version of DOMA is available ({res.get('available', '?')}) "
                        "\u2013 click 'Update available' at the bottom right", "info", 15000)
            return
        if new_online and not manual:
            if not skipped:
                self.status(f"DOMA {on.get('available', '?')} is available \u2013 click "
                            "'Update available' at the bottom right", "info", 15000)
            return
        if not manual:
            return
        if st == "update":
            src = res["source"]
            box = QtWidgets.QMessageBox(self)
            box.setWindowTitle("Update DOMA")
            box.setIcon(QtWidgets.QMessageBox.Information)
            box.setText(f"<b>A new version is available.</b><br><br>"
                        f"Installed: {res.get('installed', '?')}  (built {res.get('built', '?')[:16].replace('T', ' ')})<br>"
                        f"Available: {res.get('available', '?')}<br>"
                        f"From: <code>{res.get('found', src)}</code><br><br>"
                        "DOMA saves your project, closes and installs the new version "
                        "(1\u20133 minutes in a separate window), then starts again.")
            b_now = box.addButton("Update now", QtWidgets.QMessageBox.AcceptRole)
            box.addButton("Later", QtWidgets.QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is b_now:
                self._install_from(src)
            return
        if new_online:
            self._offer_online_update(on)
            return
        inst = "install_mac.command" if IS_MAC else "install_windows.bat"
        if on.get("status") == "current":
            QtWidgets.QMessageBox.information(
                self, "Check for updates",
                f"<b>DOMA {APP_VERSION} is up to date.</b><br><br>Latest published version: "
                f"{on.get('available', '?')}"
                + (f" ({on.get('published')})" if on.get("published") else ""))
            return
        msgs = {
            "current": f"DOMA {res.get('installed', '')} is up to date.<br><br>"
                       f"Source folder: <code>{res.get('source', '')}</code>",
            "source": f"DOMA is running from its source files \u2013 they are always current. "
                      f"Run <code>{inst}</code> to update the installed program.",
            "unknown": f"This installation does not know its source folder yet.<br>Run "
                       f"<code>{inst}</code> in the DOMA folder once; from then on "
                       "updates work from here.",
            "missing": f"The DOMA source folder was not found:<br><code>{res.get('source', '')}</code>"
                       f"<br><br>Run <code>{inst}</code> from the folder you want to "
                       "update from.",
            "error": f"The update check failed: {res.get('error', '')}"}
        text = msgs.get(st, str(res))
        if on.get("status") == "error":
            text += (f"<br><br>Online check ({on.get('repo', 'GitHub')}): "
                     f"{on.get('error', 'not reachable')}")
        QtWidgets.QMessageBox.information(self, "Check for updates", text)

    def _offer_online_update(self, on):
        from . import updater
        frozen = getattr(sys, "frozen", False)
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("Update DOMA")
        box.setIcon(QtWidgets.QMessageBox.Information)
        size = on.get("size") or 0
        box.setText(
            f"<b>DOMA {on.get('available', '?')} is available.</b><br><br>"
            f"Installed: {APP_VERSION}"
            + (f"<br>Published: {on.get('published')}" if on.get("published") else "")
            + "<br><br>"
            + ("DOMA downloads the new version"
               + (f" ({size / 1e6:.1f} MB)" if size else "")
               + ", saves your project, closes and installs it (1\u20133 minutes in a "
               "separate window), then starts again." if frozen else
               "Download the zip from the release page and extract it in place of this "
               "DOMA folder."))
        notes = on.get("notes") or ""
        if notes:
            box.setInformativeText("What's new: see 'Show Details\u2026'")
            box.setDetailedText(notes[:6000])
        b_now = box.addButton("Install Now", QtWidgets.QMessageBox.AcceptRole) if frozen else None
        b_page = box.addButton("Release Page", QtWidgets.QMessageBox.HelpRole)
        b_skip = box.addButton("Skip This Version", QtWidgets.QMessageBox.DestructiveRole)
        box.addButton("Later", QtWidgets.QMessageBox.RejectRole)
        if getattr(self, "_testing", False):
            box.show()
            self._update_box = box
            return
        box.exec()
        c = box.clickedButton()
        if c is b_page:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl(on.get("url", "")))
        elif c is b_skip:
            settings().setValue("updates/skip", on.get("tag", ""))
            self._update_btn.setVisible(False)
        elif b_now is not None and c is b_now:
            self._download_update(on)

    def _download_update(self, on):
        from . import updater
        dlg = QtWidgets.QProgressDialog("Downloading DOMA " + str(on.get("available", "")) + "\u2026",
                                        "Cancel", 0, 0, self)
        dlg.setWindowTitle("Update DOMA")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        cancel = threading.Event()
        dlg.canceled.connect(cancel.set)
        self._dl_dialog = dlg
        dlg.show()

        def job():
            try:
                folder = updater.download_release(
                    on, progress=lambda d, t: self.sig_dl.emit(d, t), cancel=cancel)
                self.sig_dl.emit(str(folder), None)
            except Exception as e:
                self.sig_dl.emit(None, "cancelled" if cancel.is_set() else str(e))
        threading.Thread(target=job, daemon=True, name="update-download").start()

    def _on_update_download(self, a, b):
        dlg = getattr(self, "_dl_dialog", None)
        if isinstance(a, int) and isinstance(b, int):        # progress
            if dlg is not None:
                if b > 0:
                    dlg.setMaximum(b)
                    dlg.setValue(min(a, b))
                dlg.setLabelText(f"Downloading\u2026 {a / 1e6:.1f} MB")
            return
        if dlg is not None:
            dlg.close()
            self._dl_dialog = None
        if b:
            if b != "cancelled":
                QtWidgets.QMessageBox.warning(
                    self, "Update DOMA", f"The download did not work:\n{b}\n\n"
                    "You can download the new version from the release page instead.")
            return
        self._install_from(a)

    def _install_from(self, src):
        from . import updater
        try:
            self._save()
            updater.launch_update(src)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Update DOMA", f"Could not start the update:\n{e}")
            return
        self.close()

    def new_project(self):
        if self.all_items or self.specs or self.cls.labels or any(self.ana.rois.values()):
            r = QtWidgets.QMessageBox.question(
                self, "New project",
                "Start a new, empty project?\n\nThe current project is saved automatically in\n"
                f"{self.out_dir}\nand can be reopened via File › Recent Projects.")
            if r != QtWidgets.QMessageBox.Yes:
                return
            self._save()
        self._reset_project()
        name = self._ask_project_name("")
        if name is None:
            self.status("New project \u2014 open a folder to begin (DOMA asks for its name)",
                        "info")
            return
        if name is False:
            return                              # an existing project was opened instead
        self._start_named_project(name)
        self.status(f"New project '{name}' \u2014 open a folder or files to begin  "
                    f"(results: {self.out_dir})", "ok", 10000)

    def _ensure_output(self, first_path):
        """Chooses the output folder for a new project; offers to continue an existing one.
        Returns False if a stored project was loaded instead (caller adds its paths after)."""
        if self.out_dir is not None:
            return True
        if not getattr(self.args, "out", None):
            return self._ensure_named_project(first_path)
        out = Path(self.args.out)
        sess_path = out / SESSION_FILE
        if sess_path.exists() and not getattr(self.args, "fresh", False):
            sess = load_session(sess_path)
            if sess["specs"] or sess["files"] or sess.get("workspace") or sess.get("classify") \
                    or sess.get("analyze"):
                if getattr(self, "_silent_restore", False):
                    r = QtWidgets.QMessageBox.Yes
                else:
                    r = QtWidgets.QMessageBox.question(
                        self, "Previous project found",
                        f"A project already exists in\n{out}\n\nContinue that project?\n"
                        "(No = start fresh; the old project file is kept as a backup.)")
                if r == QtWidgets.QMessageBox.Yes:
                    self.load_project(sess_path)
                    return False
                bak = out / f"figure_session_backup_{datetime.now():%Y%m%d_%H%M%S}.json"
                try:
                    sess_path.replace(bak)
                except Exception:
                    traceback.print_exc()
        self.out_dir = out
        self.ws.skip_dirs = {str(out)}
        return True

    # ---- the DOMA folder: named projects, one output folder per project
    def _move_library_to_root(self):
        """The project library (every project as <name>.doma) lives in <DOMA folder>/Projects;
        it moves there once from the old place (unless a folder was chosen by hand)."""
        if os.environ.get("DOMA_PROJECTS") or settings().value("doma/library_moved") == "1":
            return
        target = doma_root() / "Projects"
        manual = settings().value("project_library")
        try:
            if not manual and os.path.normcase(str(self.library.folder)) != \
                    os.path.normcase(str(target)):
                self.library.set_folder(target, move=True)
                settings().setValue("project_library", str(target))
            settings().setValue("doma/library_moved", "1")
        except Exception:
            traceback.print_exc()

    def out_path(self, kind, create=True):
        """Sub folder of the project's output folder for a kind of result (OUT_SUB) or None."""
        if not self.out_dir:
            return None
        d = Path(self.out_dir) / OUT_SUB.get(kind, kind)
        if create:
            try:
                d.mkdir(parents=True, exist_ok=True)
            except OSError:
                traceback.print_exc()
        return d

    def _project_dir_for(self, name):
        return doma_root() / "Output" / (safe_name(name, 80) or "Project")

    def _ask_project_name(self, suggest):
        """Name of a new project (required). Returns the name, None (cancelled) or False (an
        existing project of that name was opened instead)."""
        if getattr(self, "_testing", False) or getattr(self, "_silent_restore", False):
            name, k = (suggest or "Project"), 2
            while (self._project_dir_for(name) / SESSION_FILE).exists():
                name, k = f"{suggest or 'Project'} ({k})", k + 1
            return name
        text = suggest or ""
        while True:
            text, ok = QtWidgets.QInputDialog.getText(
                self, "New project",
                "Name of the new project:\n\n"
                f"The project is kept in  {doma_root() / 'Projects'}\n"
                f"and all its results (PDFs, crops, CSV files \u2026) in  "
                f"{doma_root() / 'Output'}\\<name>.", text=text)
            if not ok:
                return None
            text = text.strip()
            if not safe_name(text, 80):
                QtWidgets.QMessageBox.information(self, "New project", "Please enter a name.")
                continue
            sess = self._project_dir_for(text) / SESSION_FILE
            if sess.exists():
                r = QtWidgets.QMessageBox.question(
                    self, "New project",
                    f"A project named '{text}' exists already.\n\nOpen it?  (No = choose "
                    "another name)", QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No |
                    QtWidgets.QMessageBox.Cancel)
                if r == QtWidgets.QMessageBox.Yes:
                    self.load_project(sess)
                    return False
                if r == QtWidgets.QMessageBox.Cancel:
                    return None
                continue
            return text

    def _start_named_project(self, name):
        out = self._project_dir_for(name)          # created with the first save / result
        self.out_dir = out
        self.ws.skip_dirs = {str(out)}
        self._update_title()
        self.cls.sync_widgets()

    def _ensure_named_project(self, first_path):
        """A new project: an older project next to the images is offered first, otherwise
        DOMA asks for the name. True / False (a project was opened) / None (cancelled)."""
        legacy = default_output_dir(first_path) / SESSION_FILE
        if legacy.exists() and not getattr(self.args, "fresh", False):
            try:
                sess = load_session(legacy)
                has = sess["specs"] or sess["files"] or sess.get("workspace") or \
                    sess.get("classify") or sess.get("analyze")
            except Exception:
                has = False
            if has:
                if getattr(self, "_silent_restore", False):
                    r = QtWidgets.QMessageBox.Yes
                else:
                    r = QtWidgets.QMessageBox.question(
                        self, "Previous project found",
                        f"There is an older project next to these images:\n{legacy.parent}\n\n"
                        "Open it?  (You can move it into the DOMA folder with File \u203a Move "
                        "Project into the DOMA Folder.)\n\nNo = start a new project.")
                if r == QtWidgets.QMessageBox.Yes:
                    self.load_project(legacy)
                    return False
        p = Path(first_path)
        name = self._ask_project_name(p.name if p.is_dir() else p.parent.name)
        if name is None or name is False:
            return name
        self._start_named_project(name)
        return True

    def _restore_crop_tags(self):
        from . import croptags
        croptags.dialog(self)

    def doma_folder_dialog(self):
        cur = doma_root()
        d = QtWidgets.QFileDialog.getExistingDirectory(
            self, "DOMA folder (Projects + Output of every project)", str(cur))
        if not d or os.path.normcase(str(Path(d))) == os.path.normcase(str(cur)):
            return
        settings().setValue("doma/root", str(Path(d)))
        try:
            if self._lib_timer.isActive():
                self._lib_flush()
            self.library.set_folder(Path(d) / "Projects", move=True)
            settings().setValue("project_library", str(Path(d) / "Projects"))
        except Exception as e:
            traceback.print_exc()
            self.status(f"Could not move the project list: {e}", "err", 0)
            return
        self.status(f"DOMA folder: {d}  \u2013 the project list moved to Projects; new projects "
                    "put their results into Output/<name> (existing ones stay where they are; "
                    "File \u203a Move Project into the DOMA Folder moves one)", "ok", 15000)

    def move_project_to_root(self):
        if not self.out_dir:
            self.status("No project open", "warn")
            return
        src = Path(self.out_dir)
        root_out = doma_root() / "Output"
        if os.path.normcase(str(src.parent)) == os.path.normcase(str(root_out)):
            self.status(f"This project is in the DOMA folder already: {src}", "info", 6000)
            return
        name = self._project_name()
        name, ok = QtWidgets.QInputDialog.getText(
            self, "Move project into the DOMA folder",
            f"Everything in\n{src}\nmoves to  {root_out}\\<name>.\n\nName of the project:",
            text=name) if not getattr(self, "_testing", False) else (name, True)
        if not ok or not safe_name(name.strip(), 80):
            return
        dst = self._project_dir_for(name.strip())
        if dst.exists() and any(dst.iterdir()):
            QtWidgets.QMessageBox.warning(self, "Move project",
                                          f"{dst}\nexists already and is not empty.")
            return
        self._save()
        if self._lib_timer.isActive():
            self._lib_flush()
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            import shutil
            shutil.move(str(src), str(dst))
        except Exception as e:
            traceback.print_exc()
            QtWidgets.QMessageBox.warning(self, "Move project", f"Could not move the folder:\n{e}")
            return
        e = self.library.find(src)
        self.out_dir = dst
        self.ws.skip_dirs = {str(dst)}
        if e is not None:
            e["out_dir"] = str(dst)
            if e.get("name") != name.strip():
                self.library.rename(e, name.strip())
            self.library.save_index()
        self._save()
        self._lib_flush()
        self._update_title()
        self.cls.sync_widgets()
        self.status(f"Project moved to {dst}", "ok", 10000)

    def add_folder(self, folder):
        folder = str(Path(folder).resolve())
        if self._ensure_output(folder) is None:
            return
        if self.ws.add_folder(folder):
            settings().setValue("last_open_dir", folder)
            self.status(f"Opened folder {Path(folder).name} — scanning …", "info")
        else:
            self.status("This folder is already part of the project", "info")
        self._save()

    def add_files(self, inputs):
        """Adds folders and files (or opens a dropped project file)."""
        inputs = [str(x) for x in inputs]
        for x in inputs:
            if is_project_file(x):
                self.load_project(x)
                return
        folders = [x for x in inputs if os.path.isdir(x)]
        files = [x for x in inputs if os.path.isfile(x) and is_supported(x)]
        if not folders and not files:
            self.status("No ND2 / LIF / CZI / TIFF files found", "warn")
            return
        if self._ensure_output(folders[0] if folders else files[0]) is None:
            return
        for f in folders:
            self.ws.add_folder(f)
        if files:
            self.ws.add_files(files)
        self._save()
        self.status(f"Added {len(folders)} folder(s) and {len(files)} file(s)", "ok")

    def open_files_dialog(self):
        start = settings().value("last_open_dir", str(Path.home()))
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Open image files", str(start),
            "Microscopy images (*.nd2 *.lif *.czi *.tif *.tiff);;All files (*)")
        if files:
            settings().setValue("last_open_dir", str(Path(files[0]).parent))
            self.add_files(files)

    def open_folder_dialog(self):
        start = settings().value("last_open_dir", str(Path.home()))
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Open folder", str(start))
        if d:
            self.add_folder(d)

    def open_project_dialog(self):
        start = str(self.out_dir) if self.out_dir else settings().value("last_open_dir",
                                                                         str(Path.home()))
        f, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Open project", str(start),
            f"DOMA projects (*{PROJECT_EXT} {SESSION_FILE});;All files (*)")
        if f:
            self.load_project(f)

    def change_output_dialog(self):
        start = str(self.out_dir) if self.out_dir else str(Path.home())
        d = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Output folder for PDFs, CSV files and the project file", start)
        if d:
            self.out_dir = Path(d)
            self.ws.skip_dirs = {str(self.out_dir)}
            self._save()
            self._update_title()
            self.cls.sync_widgets()
            self.status(f"Output folder: {self.out_dir}", "ok")

    def _open_output(self):
        if self.out_dir:
            Path(self.out_dir).mkdir(parents=True, exist_ok=True)
            open_path(self.out_dir)
        else:
            self.status("No project yet — open a folder first", "warn")

    def _delete_key(self):
        fw = QtWidgets.QApplication.focusWidget()
        if fw is self.explorer.tree:
            self.remove_selected()
        elif self.mode == ANALYZE:
            self.ana.delete_roi()
        else:
            self.delete_spec()

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        if ev.source() is self.explorer.tree:
            return
        paths = [u.toLocalFile() for u in ev.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.add_files(paths)

    # ================================================================== rendering
    def _src_key(self):
        if not self.cur:
            return None
        path, p = self.cur
        tk = ("t", int(self.t)) if self.t else ()
        if self.z_mode == "mip":
            return (str(path), p, "mip", self.zmin, self.zmax) + tk
        return (str(path), p, "plane", self.z) + tk

    def _nav_region(self):
        (xa, xb), (ya, yb) = self.vb.viewRange()
        dpr = self.gview.devicePixelRatioF()
        wpx, hpx = max(self.vb.width(), 50) * dpr, max(self.vb.height(), 50) * dpr
        f = max(1, int(np.floor(max((xb - xa) / wpx, (yb - ya) / hpx))))
        if f >= base_factor(self.W, self.H):
            return None
        mx, my = (xb - xa) * 0.15, (yb - ya) * 0.15
        x0 = max(0, int(np.floor((xa - mx) / f)) * f)
        y0 = max(0, int(np.floor((ya - my) / f)) * f)
        x1 = min(self.W, int(np.ceil((xb + mx) / f)) * f)
        y1 = min(self.H, int(np.ceil((yb + my) / f)) * f)
        if x1 - x0 < 2 * f or y1 - y0 < 2 * f:
            return None
        return (x0, x1, y0, y1, f)

    def schedule_render(self):
        """Several changes in the same moment result in exactly one render job."""
        if not self._render_scheduled:
            self._render_scheduled = True
            QtCore.QTimer.singleShot(0, self._request_render)

    def _request_render(self):
        self._render_scheduled = False
        if not self.cur or not self.n_ch or self.mode != FIGURE:
            return
        path, p = self.cur
        key = self._src_key()
        self.preview.n_expected = max(1, sum(self.show_single) + (1 if any(self.comp) else 0)
                                      + (1 if self.zooms.get(self._akey(path, p)) else 0))
        snap = {"item": (path, p), "key": key, "path": path, "series": p,
                "z_mode": self.z_mode, "z": self.z, "zmin": self.zmin, "zmax": self.zmax,
                "t": int(self.t), "spec": self.current_spec(), "need_stats": key not in self.stats,
                "nav_mode": self.nav_mode, "region": self._nav_region(),
                "preview_px": self.preview.panel_px(), "bf": self.bf}
        if not self.cache.has(key):
            self.lbl_loading.setText("computing projection …" if self.z_mode == "mip"
                                     else "loading …")
            self.lbl_loading.setVisible(True)
        self.renderer.request(snap)

    def on_render(self, res):
        if not self.cur:
            return
        if tuple(res.get("item", ())) != tuple(self.cur):
            return
        if res.get("error"):
            self.lbl_loading.setVisible(False)
            if "not reachable" in res["error"]:
                self.status("The drive with this image is not connected \u2013 it appears as "
                            "soon as the drive is back", "warn", 0)
            else:
                self.status(f"Could not read the image: {res['error']}", "err", 0)
            return
        key = res["key"]
        if res["stats"] is not None:
            self.stats[key] = res["stats"]
            self._apply_stats(key)
        if key == self._src_key():
            self.lbl_loading.setVisible(False)
        rgb, rect = res["base"]
        self.img_base.setImage(rgb, autoLevels=False, levels=(0, 255))
        self.img_base.setRect(QtCore.QRectF(*rect))
        if res["detail"] is not None:
            rgb, rect = res["detail"]
            self.img_detail.setImage(rgb, autoLevels=False, levels=(0, 255))
            self.img_detail.setRect(QtCore.QRectF(*rect))
            self.img_detail.setVisible(True)
        else:
            self.img_detail.setVisible(False)
        spec = res["spec"]
        self._update_dpi_label()
        self.preview.set_data(res["panels"], res["px_eff"], spec["scalebar"], self.sb_all,
                              spec["caption"], title_colors(spec), zoom=res.get("zoom"))
        zp = res.get("zoom")
        self.preview.set_zoom_extra(AN.with_zoom([], spec, zp[3] if zp else None))
        self._sync_zoom_widgets()
        same = getattr(self, "_annot_shown", None) == self._akey(*self.cur)
        self._annot_shown = self._akey(*self.cur)
        self.preview.set_annots(self.annots.get(self._annot_shown, []), res.get("box"),
                                AN.panel_kinds(spec), spec.get("roi"), keep_selection=same)
        self._update_annot_info()
        if self.z_mode == "plane" and self.n_z > 1:
            i = self.items.index(self.cur) if self.cur in self.items else -1
            nxt = self.items[i + 1] if 0 <= i < len(self.items) - 1 else None
            self.prefetcher.schedule(str(self.cur[0]), self.cur[1], self.z, nxt, self.t)

    def _apply_stats(self, key):
        st = self.stats[key]
        changed = False
        for c, (lo, hi, robust) in enumerate(st[:self.n_ch]):
            if self.disp[c] is None:
                self.disp[c] = (lo, hi)
                self.range_hi[c] = max(robust, hi * 1.3, 2.0)
                changed = True
            elif robust > self.range_hi[c]:
                self.range_hi[c] = robust
                changed = True
        if self._auto_pending and key == self._src_key():
            self._auto_pending = False
            self.auto_all()
            return
        if changed:
            for c, cc in enumerate(self.chan):
                cc.set_limits(self.range_hi[c])
                cc.set_values(*self.disp[c])

    # ================================================================== images (figure mode)
    def open_item(self, idx, first=False, show=True):
        if not self.items:
            return
        idx = int(np.clip(idx, 0, len(self.items) - 1))
        path, p = self.items[idx]
        QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            r = self.pool.get(path)
        except Exception as e:
            QtWidgets.QApplication.restoreOverrideCursor()
            self.status(f"{Path(path).name} cannot be opened: {e}", "err", 0)
            return
        QtWidgets.QApplication.restoreOverrideCursor()
        if p >= r.n_series:
            p = 0
        info = r.series(p)
        if not self.n_ch:
            self._init_channels(info.names, self._pending_ui)
        elif info.n_ch != self.n_ch:
            self._activate_channels(info.names)
        self.cur, self.info = (path, p), info
        self.n_z, self.px_um, self.W, self.H = info.n_z, info.px_um, info.w, info.h
        self.n_t = max(1, int(getattr(info, "n_t", 1) or 1))
        self.t = int(np.clip(self.t, 0, self.n_t - 1))
        self._follow_image_channels(info)
        self.z = info.n_z // 2 if first else int(np.clip(self.z, 0, info.n_z - 1))
        self.zmin, self.zmax = 0, info.n_z - 1
        if self.z_mode == "mip" and info.n_z <= 1:
            self.z_mode = "plane"
            self._quiet([self.ck_mip], lambda: self.ck_mip.setChecked(False))
        if self.roi_on:
            self.roi_cx = float(np.clip(self.roi_cx, 0, self.W))
            self.roi_cy = float(np.clip(self.roi_cy, 0, self.H))
        self._sync_z()
        self._z_tell(path, p, info)
        self.img_detail.setVisible(False)
        self.reset_view()
        self.explorer.set_current(path, p)
        self.update_roi_item()
        self.update_header()
        if show:
            self.schedule_render()

    def step_item(self, step):
        if not self.items:
            return
        if self.mode == ANALYZE:
            self.ana.step(step)
            return
        i = self.items.index(self.cur) if self.cur in self.items else 0
        new = int(np.clip(i + step, 0, len(self.items) - 1))
        if new != i or self.cur not in self.items:
            self.open_item(new)

    def _migrate_labbook_stainings(self):
        """DOMA 3.23 removed the lab book. Once, the stainings of its entries (read only,
        the files stay untouched) are added to the staining library, so antibodies, hosts,
        dilutions and fluorophores are still at hand for coverslips."""
        st = self.labstore
        if st.blocked or st.settings.get("labbook_stainings_taken"):
            return 0
        n = 0
        try:
            lib = st.library["stainings"]
            have = {str(e.get("name", "")).strip().lower() for e in lib}
            folder = self.entries.folder
            files = sorted(folder.glob("*.json")) if folder.is_dir() else []
            for f in files:
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                except Exception:
                    continue
                for e in d.get("stainings") or []:
                    name = str(e.get("name", "")).strip()
                    if not name or name.lower() in have or not e.get("items"):
                        continue
                    lib.append({"name": name, "color": e.get("color") or "#888888",
                                "items": [dict(i) for i in e.get("items") or []]})
                    have.add(name.lower())
                    n += 1
            st.settings["labbook_stainings_taken"] = True
            st.changed.emit()
        except Exception:
            traceback.print_exc()
        return n

    def clip_settings(self, opts=None):
        """Last clip options (QSettings) - read without argument, store with."""
        if opts is None:
            try:
                return json.loads(settings().value("clip/options", "") or "{}")
            except Exception:
                return {}
        keep = {k: v for k, v in opts.items() if k not in ("start", "end", "step", "axis",
                                                          "title", "interval_s", "offset_s")}
        settings().setValue("clip/options", json.dumps(keep))

    def open_clip(self, axis=None):
        """'Make Clip…' for the image of the Figure mode (as it is shown there)."""
        if self.mode != FIGURE:
            self.set_mode(FIGURE) if hasattr(self, "set_mode") else None
        if not self.cur or self.info is None:
            self.status("Open an image first", "err")
            return None
        if any(d is None for d in self.disp):
            self.status("The image is still loading \u2026", "warn")
            return None
        if self.info.n_t <= 1 and self.info.n_z <= 1:
            self.status("This image has neither time points nor Z planes \u2013 nothing to "
                        "animate", "err", 6000)
            return None
        from .clips import ClipDialog
        path, p = self.cur
        dlg = ClipDialog(self, path, p, self.current_spec(), axis=axis)
        if getattr(self, "_testing", False):
            dlg.show()
        else:
            dlg.exec()
        return dlg

    def acquisition_of(self, path, p):
        """Technique / optics of an image from its metadata (readers.acquisition), cached."""
        cache = getattr(self, "_acq_cache", None)
        if cache is None:
            cache = self._acq_cache = {}
        key = (str(path), int(p))
        if key not in cache:
            try:
                cache[key] = self.pool.get(path).acquisition(p)
            except Exception:
                cache[key] = {"technique": None, "label": "Not stored in the file",
                              "known": False, "details": []}
        return cache[key]

    def acq_badge(self, path, p):
        """(' · Spinning-disk confocal' as HTML, tooltip with the details) for headers."""
        a = self.acquisition_of(path, p)
        if not a.get("known"):
            return "", "Microscope type: not stored in the file  (Image \u203a Image Information\u2026)"
        col = {"widefield": "#9ec5ff", "brightfield": "#c8c8c8", "phase": "#c8c8c8",
               "dic": "#c8c8c8"}.get(a.get("technique"), "#7fd1b9")
        html = f" &nbsp;·&nbsp; <span style='color:{col}'>{a['label']}</span>"
        tip = "Microscope: " + a["label"]
        for k, v in a.get("details", [])[:6]:
            tip += f"\n{k}: {v}"
        tip += "\n(all details: Image \u203a Image Information\u2026, Ctrl+Alt+I)"
        return html, tip

    def show_image_info(self, path=None, p=None):
        """Image information (microscope type, objective, calibration, channels) and all
        metadata of the file as a searchable tree (metaview)."""
        if path is None:
            if self.mode == ANALYZE and getattr(self.ana, "key", None):
                path, p = self.ana.key
            elif self.mode == CLASSIFY and self.cls.current_key():
                from .classify import split_key
                path, p = split_key(self.cls.current_key())
            elif self.cur:
                path, p = self.cur
        if path is None:
            self.status("Open an image first", "err")
            return None
        from .metaview import ImageInfoDialog
        try:
            dlg = ImageInfoDialog(self, path, int(p or 0))
        except Exception as e:
            traceback.print_exc()
            self.status(f"{Path(path).name}: no information ({e})", "err", 0)
            return None
        if getattr(self, "_testing", False):
            dlg.show()
        else:
            dlg.exec()
        return dlg

    def update_header(self):
        if not self.cur or self.info is None:
            return
        path, p = self.cur
        info = self.info
        n_here = sum(1 for s in self.specs if s["file"] == str(path) and s["series"] == p)
        cal = (f"{info.px_um:.4f} µm/px" if info.calibrated else
               "<span style='color:#ffb454'>not calibrated (µm = px)</span>")
        n_series = len(self.ws.series_infos(path) or [1])
        ser = f" &nbsp;·&nbsp; Series {p + 1}/{n_series}" if n_series > 1 else ""
        i = self.items.index(self.cur) + 1 if self.cur in self.items else 0
        warn = (" &nbsp;·&nbsp; <span style='color:#ffb454'>⚠ incomplete file</span>"
                if info.warning else "")
        acq_html, acq_tip = self.acq_badge(path, p)
        self.lbl_header.setText(
            f"<b>{Path(path).name}</b>{ser} &nbsp;·&nbsp; "
            f"Image {i}/{len(self.items)} &nbsp;·&nbsp; {self._zdesc()} "
            f"&nbsp;·&nbsp; {info.w}×{info.h} px, {cal}{acq_html} &nbsp;·&nbsp; "
            f"Panels from this image: <b>{n_here}</b>{warn}")
        self.lbl_header.setToolTip("\n\n".join(x for x in (acq_tip, info.warning) if x))
        excl = (str(path), p) in self.excluded
        self.lbl_excl.setVisible(excl)
        self.A["exclude"].setIcon(icon("include" if excl else "exclude"))
        self.A["exclude"].setText("Include Image in PDF" if excl else "E&xclude Image from PDF")
        self._update_title()

    # ================================================================== sections / panels list
    def _sec_by_uid(self, uid):
        return next((s for s in self.sections if s["uid"] == uid), None)

    def _display_order(self):
        """[("pan", spec) | ("sec", section)] in list and PDF order:
        panels without a section first, then each section with its panels."""
        out = [("pan", s) for s in self.specs if s.get("section") is None]
        for sec in self.sections:
            out.append(("sec", sec))
            out += [("pan", s) for s in self.specs if s.get("section") == sec["uid"]]
        return out

    def _normalize_specs(self):
        self.specs[:] = [s for k, s in self._display_order() if k == "pan"]

    def _selected(self):
        """("pan", spec index) | ("sec", section) | (None, None)"""
        it = self.list_panels.currentItem()
        if it is None:
            return None, None
        kind, uid = it.data(0, Qt.UserRole)
        if kind == "sec":
            return "sec", self._sec_by_uid(uid)
        idx = next((i for i, s in enumerate(self.specs) if s["uid"] == uid), None)
        return ("pan", idx) if idx is not None else (None, None)

    def refresh_panel_list(self, select_uid=None):
        lw = self.list_panels
        if select_uid is None and lw.currentItem() is not None:
            select_uid = tuple(lw.currentItem().data(0, Qt.UserRole))
        scroll = lw.verticalScrollBar().value()
        lw.blockSignals(True)
        lw.clear()
        n = 0
        bold = QtGui.QFont(lw.font())
        bold.setBold(True)
        in_project = set(self.ws.files)
        parent, select_item, collapsed = None, None, []
        conflicts = self._label_conflicts()
        for kind, obj in self._display_order():
            if kind == "sec":
                cnt = sum(1 for s in self.specs if s.get("section") == obj["uid"])
                active = obj["uid"] == self.active_section
                bad = conflicts.get(obj["uid"])
                it = QtWidgets.QTreeWidgetItem([f"{obj['title']}  ({cnt})"
                                                + ("  \u26a0 labels differ" if bad else "")])
                it.setData(0, Qt.UserRole, ("sec", obj["uid"]))
                it.setFont(0, bold)
                it.setBackground(0, QtGui.QColor(48, 60, 78))
                it.setForeground(0, QtGui.QColor(255, 180, 84) if bad else
                                 QtGui.QColor(255, 215, 94) if active else QtGui.QColor(200, 215, 235))
                it.setToolTip(0, f"Section '{obj['title']}'" + (" — new panels go here" if active else "")
                              + ("\nCollapsed: drag moves the section with its panels" if obj.get("collapsed") else
                                 "\nDrag the heading between panels to split them  ·  "
                                 "collapse (arrow) to move the whole section")
                              + "\nDouble-click: rename  ·  Del: remove heading"
                              + ("\n\nLabels differ in this section \u2013 " + "; ".join(bad)
                                 + "\nRight-click \u203a Channel labels\u2026 sets one label "
                                   "per channel" if bad else ""))
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled |
                            Qt.ItemIsDropEnabled)
                lw.addTopLevelItem(it)
                parent = it
                if obj.get("collapsed"):
                    collapsed.append(it)
            else:
                s = obj
                n += 1
                ex = (s["file"], s["series"]) in self.excluded
                gone = s["file"] not in in_project
                suffix = "  (excluded)" if ex else (
                    ("  (drive not connected)" if self.ws.offline and not
                     os.path.exists(s["file"]) else "  (file not in project)") if gone else "")
                it = QtWidgets.QTreeWidgetItem([f"{n}.  {s['caption']}{suffix}"])
                it.setData(0, Qt.UserRole, ("pan", s["uid"]))
                roi = f"crop {s['roi']['side_um']:g} µm" if s.get("roi") else "whole image"
                it.setToolTip(0, f"{s['file']}\nSeries {s['series'] + 1}, {roi}\nDouble-click: edit")
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled)
                if ex or gone:
                    it.setForeground(0, QtGui.QColor(130, 130, 130))
                if s.get("section") is not None and parent is not None:
                    parent.addChild(it)
                else:
                    lw.addTopLevelItem(it)
            if select_uid is not None and tuple(it.data(0, Qt.UserRole)) == tuple(select_uid):
                select_item = it
        lw.expandAll()
        for it in collapsed:
            it.setExpanded(False)
        if select_item is not None:
            lw.setCurrentItem(select_item)
        lw.verticalScrollBar().setValue(scroll)
        lw.blockSignals(False)
        self._refresh_figure_combo()
        labs = (tuple(self.labels()), self._merge_label()) if self.cur and self.n_ch else None
        self._sync_names()
        if labs != getattr(self, "_shown_labels", None):     # section changed -> labels
            self._shown_labels = labs
            if labs is not None and self.mode == FIGURE:
                self.schedule_render()
        sec = self._sec_by_uid(self.active_section)
        self.lbl_target.setText(f"New panels → {sec['title']}" if sec else
                                ("New panels → no section" if self.sections else
                                 "Tip: 'Section' groups panels by condition"))
        self._apply_mode_actions()
        self.b_pdf_side.setEnabled(bool(self.specs) and not self._pdf_running)
        self._side_export_buttons()
        if self.mode == FIGURE:
            self._set_badges()

    # ---- several figures (layouts) per project
    def _adopt_figures(self, sess):
        """Figures of a stored project; older projects have exactly one (the top-level
        specs / sections)."""
        figs = [dict(f) for f in sess.get("figures") or [] if isinstance(f, dict)]
        cur = int(sess.get("figure_current") or 0)
        title = (sess.get("ui") or {}).get("pdf", {}).get("title", "")
        if not figs:
            self.figures = [{"uid": 0, "name": "Figure 1", "specs": self.specs,
                             "sections": self.sections, "active": self.active_section,
                             "title": title, "sb_mode": "panel", "sb_fig": dict(self.sb)}]
            self.fig_cur = 0
            return
        for k, f in enumerate(figs):
            f.setdefault("uid", k)
            f.setdefault("name", f"Figure {k + 1}")
            f["specs"] = list(f.get("specs") or [])
            f["sections"] = [dict(x) for x in f.get("sections") or [] if "uid" in x]
            for x in f["specs"] + f["sections"]:
                self._uid = max(self._uid, int(x.get("uid", 0)))
        for f in figs:                              # panels without uid (old files)
            for x in f["specs"]:
                if "uid" not in x:
                    self._uid += 1
                    x["uid"] = self._uid
        self.figures = figs
        self.fig_cur = int(np.clip(cur, 0, len(figs) - 1))
        self._load_figure(self.fig_cur, refresh=False)

    def _store_figure(self):
        if not self.figures:
            self.figures = [{"uid": 0, "name": "Figure 1"}]
            self.fig_cur = 0
        f = self.figures[self.fig_cur]
        f.update(specs=self.specs, sections=self.sections, active=self.active_section,
                 title=self.pdf_opts.get("title", ""), sb_mode=self.sb_mode,
                 sb_fig=dict(self.sb_fig),
                 undo=getattr(self, "_undo", []), redo=getattr(self, "_redo", []))

    def _load_figure(self, i, refresh=True):
        f = self.figures[i]
        self.fig_cur = i
        self.specs = f.setdefault("specs", [])
        self.sections = f.setdefault("sections", [])
        ids = {x["uid"] for x in self.sections}
        act = f.get("active")
        self.active_section = act if act in ids else (self.sections[-1]["uid"]
                                                       if self.sections else None)
        self.pdf_opts["title"] = f.get("title") or ""
        self.sb_mode = f.get("sb_mode") if f.get("sb_mode") in ("panel", "section", "all") \
            else "panel"
        self.sb_fig = dict(f.get("sb_fig") or self.sb)
        self._undo, self._redo = f.get("undo") or [], f.get("redo") or []
        self._normalize_specs()
        if refresh:
            self.sync_controls()
            self.refresh_panel_list()
            self._set_badges()
            if self.cur:
                self.update_header()

    def _figure_name(self):
        return self.figures[self.fig_cur].get("name") or f"Figure {self.fig_cur + 1}"

    def _refresh_figure_combo(self):
        cb = getattr(self, "cb_figure", None)
        if cb is None:
            return
        cb.blockSignals(True)
        cb.clear()
        for k, f in enumerate(self.figures):
            n = len(self.specs) if k == self.fig_cur else len(f.get("specs") or [])
            cb.addItem(f"{f.get('name') or f'Figure {k + 1}'}  ({n})", k)
        cb.setCurrentIndex(self.fig_cur)
        cb.setToolTip(f"Figure layouts of this project ({len(self.figures)}). Every figure has "
                      "its own panels, sections and PDF title.")
        cb.blockSignals(False)

    def switch_figure(self, i):
        if i == self.fig_cur or not (0 <= i < len(self.figures)):
            return
        self._store_figure()
        self._load_figure(i)
        self._save()
        self.status(f"Figure '{self._figure_name()}' \u2013 {len(self.specs)} panels", "info")

    def _ask_name(self, title, label, text):
        t, ok = QtWidgets.QInputDialog.getText(self, title, label, text=text)
        return t.strip() if ok and t.strip() else None

    def new_figure(self, duplicate=False):
        import copy
        names = {f.get("name") for f in self.figures}
        k = len(self.figures) + 1
        while f"Figure {k}" in names:
            k += 1
        base = f"{self._figure_name()} (copy)" if duplicate else f"Figure {k}"
        name = self._ask_name("Duplicate figure" if duplicate else "New figure",
                              "Name of the figure:", base)
        if not name:
            return
        self._store_figure()
        uid = max(int(f.get("uid", 0)) for f in self.figures) + 1
        f = {"uid": uid, "name": name, "specs": [], "sections": [], "active": None, "title": "",
             "sb_mode": self.sb_mode, "sb_fig": dict(self.sb_fig)}
        if duplicate:
            f.update(specs=copy.deepcopy(self.specs), sections=copy.deepcopy(self.sections),
                     active=self.active_section)
        self.figures.append(f)
        self._load_figure(len(self.figures) - 1)
        self._save()
        self.status(f"Figure '{name}' created" + (" as a copy" if duplicate else
                                                   " \u2013 add panels with Enter"), "ok")

    def rename_figure(self):
        name = self._ask_name("Rename figure", "Name of the figure:", self._figure_name())
        if name:
            self.figures[self.fig_cur]["name"] = name
            self._refresh_figure_combo()
            self._save()

    def delete_figure(self):
        if len(self.figures) <= 1:
            self.clear_figure()
            return
        n = len(self.specs)
        r = QtWidgets.QMessageBox.question(
            self, "Delete figure",
            f"Delete the figure '{self._figure_name()}' with its {n} panel"
            f"{'s' if n != 1 else ''} and {len(self.sections)} section"
            f"{'s' if len(self.sections) != 1 else ''}?\n\nThe images and PDFs already "
            "exported are not touched.")
        if r != QtWidgets.QMessageBox.Yes:
            return
        name = self._figure_name()
        self.figures.pop(self.fig_cur)
        self._load_figure(max(0, self.fig_cur - 1))
        self._save()
        self.status(f"Figure '{name}' deleted", "warn")

    def clear_figure(self):
        """Removes all panels of the current figure (optionally also the section headings)."""
        if not self.specs and not self.sections:
            self.status("The figure is already empty", "info")
            return
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("Clear figure")
        box.setIcon(QtWidgets.QMessageBox.Question)
        n = len(self.specs)
        box.setText(keys(f"Remove all {n} panel{'s' if n != 1 else ''} of '{self._figure_name()}'"
                         + (f" (in all {len(self.sections)} sections)" if self.sections else "")
                         + "?\n\nCtrl+Z brings them back. To keep this layout and start another "
                           "PDF, use 'New figure' instead."))
        ck = None
        if self.sections:
            ck = QtWidgets.QCheckBox("Also remove the section headings")
            box.setCheckBox(ck)
        b_ok = box.addButton("Clear", QtWidgets.QMessageBox.DestructiveRole)
        box.addButton(QtWidgets.QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() is not b_ok:
            return
        self._push_undo("clear figure")
        self.specs.clear()
        if ck is not None and ck.isChecked():
            self.sections.clear()
            self.active_section = None
        self._save()
        self.refresh_panel_list()
        self._set_badges()
        if self.cur:
            self.update_header()
        self.status(f"Figure '{self._figure_name()}' cleared \u2013 Ctrl+Z restores it", "warn")

    def _figure_menu(self):
        m = QtWidgets.QMenu(self)
        for k in ("fig_new", "fig_dup", "fig_rename"):
            m.addAction(self.A[k])
        m.addSeparator()
        m.addAction(self.A["fig_clear"])
        m.addAction(self.A["fig_delete"])
        return m

    # ---- undo / redo of the figure list
    def _fig_state(self):
        import copy
        return copy.deepcopy({"specs": self.specs, "sections": self.sections,
                              "active": self.active_section, "excluded": sorted(self.excluded),
                              "uid": self._uid, "annots": self.annots, "zooms": self.zooms})

    def _push_undo(self, what):
        stack = self.__dict__.setdefault("_undo", [])
        stack.append((what, self._fig_state()))
        del stack[:-60]
        self._redo = []

    def _restore_fig(self, st):
        self.specs[:] = st["specs"]
        self.sections[:] = st["sections"]
        self.active_section = st["active"]
        self.excluded = {tuple(e) for e in st["excluded"]}
        self._uid = max(self._uid, st["uid"])
        if "annots" in st:
            self.annots = st["annots"]
            self._refresh_annots()
        if "zooms" in st:
            self.zooms = st["zooms"]
            self.schedule_render()
        self._normalize_specs()
        self._save()
        self.refresh_panel_list()
        if self.cur:
            self.update_header()

    def undo_figure(self):
        stack = getattr(self, "_undo", [])
        if not stack:
            self.status("Nothing to undo", "warn")
            return
        what, st = stack.pop()
        self.__dict__.setdefault("_redo", []).append((what, self._fig_state()))
        self._restore_fig(st)
        self.status(f"Undone: {what}  (Ctrl+Y: redo)", "info")

    def redo_figure(self):
        stack = getattr(self, "_redo", [])
        if not stack:
            self.status("Nothing to redo", "warn")
            return
        what, st = stack.pop()
        self.__dict__.setdefault("_undo", []).append((what, self._fig_state()))
        self._restore_fig(st)
        self.status(f"Redone: {what}", "info")

    def _set_collapsed(self, it, collapsed):
        kind, uid = it.data(0, Qt.UserRole)
        sec = self._sec_by_uid(uid) if kind == "sec" else None
        if sec is not None and bool(sec.get("collapsed")) != collapsed:
            sec["collapsed"] = collapsed
            self._save()

    def set_all_sections_collapsed(self, collapsed):
        for sec in self.sections:
            sec["collapsed"] = collapsed
        self._save()
        self.refresh_panel_list()

    def move_entry(self, kind, uid, tkind, tuid, where):
        """Drag & drop in the figure list. A section moves with all its panels; a panel
        moves to the position / section it was dropped on."""
        self._push_undo("move")
        by_uid = {s["uid"]: s for s in self.specs}
        if kind == "sec":
            sec = self._sec_by_uid(uid)
            if sec is None:
                return
            if not sec.get("collapsed"):
                self._move_heading(sec, tkind, tuid, where)
                return
            if tkind == "pan":              # dropped on a panel -> relative to its section
                tsec = by_uid.get(tuid, {}).get("section")
                if tsec is None:
                    tkind, tuid, where = None, None, "top"
                else:
                    tkind, tuid, where = "sec", tsec, "below"
            others = [x for x in self.sections if x["uid"] != uid]
            if tkind == "sec" and tuid != uid:
                k = next((i for i, x in enumerate(others) if x["uid"] == tuid), len(others))
                k = k if where == "above" else k + 1
            elif where == "top":
                k = 0
            elif tkind == "sec":            # dropped on itself
                return
            else:
                k = len(others)
            others.insert(k, sec)
            self.sections[:] = others
            select = ("sec", uid)
        else:
            sp = by_uid.get(uid)
            if sp is None:
                return
            order = [x for x in self.specs if x["uid"] != uid]
            if tkind == "pan" and tuid in by_uid:
                q = by_uid[tuid]
                sp["section"] = q.get("section")
                k = order.index(q) + (0 if where == "above" else 1)
            elif tkind == "sec":
                secs = [x["uid"] for x in self.sections]
                i = secs.index(tuid) if tuid in secs else len(secs) - 1
                tsec = self._sec_by_uid(tuid)
                if where == "above":        # end of the section before (or no section)
                    sp["section"] = secs[i - 1] if i > 0 else None
                    members = [j for j, x in enumerate(order) if x.get("section") == sp["section"]]
                    k = members[-1] + 1 if members else len(order)
                else:                       # into this section: 'below' = at its top
                    sp["section"] = tuid
                    members = [j for j, x in enumerate(order) if x.get("section") == tuid]
                    if where == "below" and not (tsec and tsec.get("collapsed")):
                        k = members[0] if members else len(order)
                    else:
                        k = members[-1] + 1 if members else len(order)
            else:                           # empty area: end of the last section
                sp["section"] = self.sections[-1]["uid"] if self.sections else None
                k = len(order)
            order.insert(k, sp)
            self.specs[:] = order
            select = ("pan", uid)
        self._normalize_specs()
        self._save()
        self.refresh_panel_list(select)

    def _move_heading(self, sec, tkind, tuid, where):
        """Expanded section: only the heading moves (like a divider in a flat list); every
        panel belongs to the heading above it afterwards."""
        flat = []                               # ("sec", sec) / ("pan", spec), list order
        for k, o in self._display_order():
            flat.append((k, o))
        src = next(i for i, (k, o) in enumerate(flat) if k == "sec" and o is sec)
        flat.pop(src)
        idx = None
        for i, (k, o) in enumerate(flat):
            if tkind is not None and k == tkind and o["uid"] == tuid:
                idx = i
                break
        if idx is None:
            pos = len(flat)
        elif where == "above":
            pos = idx
        elif tkind == "sec" and o.get("collapsed"):     # below a collapsed section: after its block
            pos = idx + 1
            while pos < len(flat) and flat[pos][0] == "pan" and flat[pos][1].get("section") == tuid:
                pos += 1
        else:
            pos = idx + 1
        flat.insert(pos, ("sec", sec))
        cur, secs, specs = None, [], []
        for k, o in flat:
            if k == "sec":
                cur = o["uid"]
                secs.append(o)
            else:
                o["section"] = cur
                specs.append(o)
        self.sections[:] = secs
        self.specs[:] = specs
        self._normalize_specs()
        self._save()
        self.refresh_panel_list(("sec", sec["uid"]))

    def _on_panel_current(self, it, prev=None):
        """The selected entry decides which section new panels are added to."""
        if it is None:
            return
        kind, uid = it.data(0, Qt.UserRole)
        if kind == "sec":
            new = uid
        else:
            sp = next((s for s in self.specs if s["uid"] == uid), None)
            new = sp.get("section") if sp else self.active_section
        if new != self.active_section:
            self.active_section = new
            QtCore.QTimer.singleShot(0, self.refresh_panel_list)

    def _on_panel_dclick(self, it):
        if it is None:
            return
        kind, uid = it.data(0, Qt.UserRole)
        if kind == "sec":
            self.rename_section(uid)
        else:
            idx = next((i for i, s in enumerate(self.specs) if s["uid"] == uid), None)
            if idx is not None:
                self.load_spec(idx)

    def _panel_menu(self, pos):
        it = self.list_panels.itemAt(pos)
        m = QtWidgets.QMenu(self)
        if it is not None:
            self.list_panels.setCurrentItem(it)
            kind, uid = it.data(0, Qt.UserRole)
            if kind == "sec":
                m.addAction("Rename section…", lambda: self.rename_section(uid))
                m.addAction("Channel labels\u2026", lambda: self.edit_section_labels(uid))
                m.addAction(icon("trash", 16), "Remove heading (keep panels)", self.delete_spec)
            else:
                m.addAction("Edit panel", lambda: self._on_panel_dclick(it))
                sp = next((s for s in self.specs if s["uid"] == uid), None)
                if sp is not None:
                    m.addAction(f"Channel labels of {Path(sp['file']).name}\u2026",
                                lambda f=sp["file"]: self.edit_file_labels(f))
                m.addAction("Replace with current preview", self.replace_spec)
                m.addAction(icon("trash", 16), "Delete panel", self.delete_spec)
            m.addSeparator()
        m.addAction(icon("section", 16), "New section…", self.add_section)
        m.addSeparator()
        m.addAction(self.A["fig_new"])
        m.addAction(self.A["fig_clear"])
        if self.sections:
            m.addSeparator()
            m.addAction("Collapse all sections", lambda: self.set_all_sections_collapsed(True))
            m.addAction("Expand all sections", lambda: self.set_all_sections_collapsed(False))
        m.exec(self.list_panels.viewport().mapToGlobal(pos))

    def add_section(self):
        n = len(self.sections) + 1
        text, ok = QtWidgets.QInputDialog.getText(
            self, "New section", "Name of the condition (e.g. Control, Treated):",
            text=f"Condition {n}")
        if not ok or not text.strip():
            return
        self._push_undo("new section")
        self._uid += 1
        sec = {"uid": self._uid, "title": text.strip()}
        self.sections.append(sec)
        self.active_section = sec["uid"]
        self._save()
        self.refresh_panel_list(("sec", sec["uid"]))
        self.status(f"Section '{sec['title']}' created — new panels are added to it", "ok")

    def rename_section(self, uid):
        sec = self._sec_by_uid(uid)
        if not sec:
            return
        text, ok = QtWidgets.QInputDialog.getText(self, "Rename section", "Name:",
                                                  text=sec["title"])
        if ok and text.strip():
            self._push_undo("rename section")
            sec["title"] = text.strip()
            self._save()
            self.refresh_panel_list(("sec", uid))

    def delete_section(self, sec):
        """Removes only the heading; its panels then belong to the section above."""
        i = self.sections.index(sec)
        prev = self.sections[i - 1]["uid"] if i > 0 else None
        for s in self.specs:
            if s.get("section") == sec["uid"]:
                s["section"] = prev
        self.sections.pop(i)
        if self.active_section == sec["uid"]:
            self.active_section = prev
        self._normalize_specs()
        self._save()
        self.refresh_panel_list()
        self.status(f"Section '{sec['title']}' removed (its panels were kept)", "warn")

    # ================================================================== Z
    def _zdesc(self):
        tt = f"  ·  {time_text(self.info, self.t)}" if self.n_t > 1 and self.info is not None \
            else ""
        if self.z_mode == "mip":
            return f"MIP Z {self.zmin + 1}–{self.zmax + 1}/{self.n_z}" + tt
        return f"Z {self.z + 1}/{self.n_z}" + tt

    def _z_changed(self):
        self._sync_z()
        self.update_header()
        self.schedule_render()

    def step_z(self, step):
        if self.n_z <= 1 or not self.cur:
            return
        new = int(np.clip(self.z + step, 0, self.n_z - 1))
        if new == self.z and self.z_mode == "plane":
            return
        self.z = new
        if self.z_mode != "plane":
            self.z_mode = "plane"
            self._quiet([self.ck_mip], lambda: self.ck_mip.setChecked(False))
        self._z_changed()

    def _on_z_slider(self, v):
        self.step_z(int(v) - 1 - self.z)

    def _on_mip(self, on):
        self.z_mode = "mip" if (on and self.n_z > 1) else "plane"
        self._z_changed()

    def _on_zrange(self, *a):
        self.zmin, self.zmax = self.sp_zmin.value() - 1, self.sp_zmax.value() - 1
        if self.zmin > self.zmax:
            self.zmin, self.zmax = self.zmax, self.zmin
        self._z_changed()

    def set_zmin(self):
        if self.mode == CLASSIFY:
            self.cls.set_zrange_start()
            return
        if self.mode != FIGURE:
            return
        self.zmin = self.z
        self.zmax = max(self.zmax, self.zmin)
        self._z_changed()
        self.status(f"Projection range: Z {self.zmin + 1}–{self.zmax + 1}", "info")

    def set_zmax(self):
        if self.mode == CLASSIFY:
            self.cls.set_zrange_end()
            return
        if self.mode != FIGURE:
            return
        self.zmax = self.z
        self.zmin = min(self.zmin, self.zmax)
        self._z_changed()
        self.status(f"Projection range: Z {self.zmin + 1}–{self.zmax + 1}", "info")

    # ================================================================== view / crop
    def reset_view(self):
        self.vb.setRange(QtCore.QRectF(0, 0, self.W, self.H), padding=0.01)

    def _roi_box(self):
        roi = {"cx": self.roi_cx, "cy": self.roi_cy, "side_um": self.side_um}
        return roi_to_box(roi, self.px_um, self.W, self.H)

    def _roi_hit(self, x, y):
        if not self.roi_on:
            return False
        x0, x1, y0, y1 = self._roi_box()
        return x0 <= x <= x1 and y0 <= y <= y1

    def update_roi_item(self):
        self.roi_item.setVisible(self.roi_on)
        if self.roi_on:
            x0, x1, y0, y1 = self._roi_box()
            self.roi_item.setRect(QtCore.QRectF(x0, y0, x1 - x0, y1 - y0))

    def set_roi_center(self, x, y):
        if not self.cur:
            return
        self.roi_cx = float(np.clip(x, 0, self.W))
        self.roi_cy = float(np.clip(y, 0, self.H))
        if not self.roi_on:
            self.roi_on = True
            self._quiet([self.ck_roi, self.A["crop"]],
                        lambda: (self.ck_roi.setChecked(True), self.A["crop"].setChecked(True)))
        self.update_roi_item()
        self.schedule_render()

    def _on_roi_toggle(self, on):
        self.roi_on = bool(on)
        self._quiet([self.A["crop"]], lambda: self.A["crop"].setChecked(self.roi_on))
        if self.roi_on and self.roi_cx == 0 and self.roi_cy == 0:
            self.roi_cx, self.roi_cy = self.W / 2, self.H / 2
        self.update_roi_item()
        self.schedule_render()

    def _on_side(self, v):
        self.side_um = float(v)
        self.update_roi_item()
        self.schedule_render()

    def change_side(self, factor):
        self.sp_side.setValue(max(1.0, round(self.side_um * factor, 1)))

    def _toggle_side(self, idx, visible):
        w = self.left_panel if idx == 0 else self.right_panel
        w.setVisible(bool(visible))
        a = self.A["show_left" if idx == 0 else "show_right"]
        self._quiet([a], lambda: a.setChecked(bool(visible)))

    def _view_scale(self):
        """Screen pixels per image pixel (1.0 = 100 %)."""
        (xa, xb), _ = self.vb.viewRange()
        return self.vb.width() * self.gview.devicePixelRatioF() / max(xb - xa, 1e-9)

    def _on_view_range(self, *a):
        s = self._view_scale()
        self.gview.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, s < 0.999)
        self.lbl_zoom.setText(f"Zoom {s * 100:.0f} %" + ("  · full resolution" if s >= 0.999 else ""))
        self._range_timer.start()

    def _zoom_to(self, cx, cy, scale):
        dpr = self.gview.devicePixelRatioF()
        w = self.vb.width() * dpr / scale
        h = self.vb.height() * dpr / scale
        self.vb.setRange(QtCore.QRectF(cx - w / 2, cy - h / 2, w, h), padding=0)

    def _view_center(self):
        (xa, xb), (ya, yb) = self.vb.viewRange()
        return (xa + xb) / 2, (ya + yb) / 2

    def zoom_100(self):
        cx, cy = (self.roi_cx, self.roi_cy) if self.roi_on else self._view_center()
        self._zoom_to(cx, cy, 1.0)

    def zoom_by(self, factor):
        self._zoom_to(*self._view_center(), self._view_scale() * factor)

    def zoom_roi(self):
        if not self.roi_on:
            self.status("No crop set — click the image to set one", "warn")
            return
        x0, x1, y0, y1 = self._roi_box()
        self.vb.setRange(QtCore.QRectF(x0, y0, x1 - x0, y1 - y0), padding=0.04)

    # ================================================================== clipboard
    def _on_copy_sb(self, v):
        settings().setValue("copy/scalebar", bool(v))
        self.status("Copied images " + ("with" if v else "without") + " scale bar", "info", 3000)

    def copy_view(self):
        """Q: the image as it is shown (Figure: merge / channel of the large view, the crop if
        it is on; Analyze: the visible channels with the overlay; Classify: the panels)."""
        if self.mode == ANALYZE:
            self.ana.copy_image("view")
        elif self.mode == CLASSIFY:
            self.cls.copy_image("view")
        else:
            self._fig_copy(self.nav_mode)

    def copy_row(self):
        """Shift+Q: every channel and the merge side by side."""
        if self.mode == ANALYZE:
            self.ana.copy_image("row")
        elif self.mode == CLASSIFY:
            self.cls.copy_image("row")
        else:
            self._fig_copy("row")

    def copy_channel(self, which):
        if self.mode == ANALYZE:
            self.ana.copy_image(which)
        elif self.mode == CLASSIFY:
            self.cls.copy_image(which)
        else:
            self._fig_copy(which)

    def copy_targets(self):
        """[(title, which)] that 'Copy channel' offers in the current mode."""
        if self.mode == ANALYZE:
            return self.ana.copy_targets()
        if self.mode == CLASSIFY:
            return self.cls.copy_targets()
        if not self.cur or not self.n_ch:
            return []
        out = [(nm, str(c)) for c, nm in enumerate(self.labels()[:self.n_ch])]
        if any(self.comp):
            out.append((self._merge_label(), "comp"))
        return out

    def _fill_copy_menu(self, m):
        m.clear()
        targets = self.copy_targets()
        if not targets:
            act = m.addAction("Open an image first")
            act.setEnabled(False)
            return
        for title, which in targets:
            act = m.addAction(icon("copy"), title)
            act.triggered.connect(lambda _=False, w=which: self.copy_channel(w))
        m.addSeparator()
        m.addAction(self.A["copy_row"])

    def copy_menu(self, gpos, panel=None):
        """Right-click on the image or a preview panel: what to copy."""
        m = QtWidgets.QMenu(self)
        if panel is not None:
            title, which = panel
            act = m.addAction(icon("copy"), f"Copy '{title}' to Clipboard")
            act.triggered.connect(lambda: self.copy_channel(which))
        else:
            m.addAction(self.A["copy_view"])
        m.addAction(self.A["copy_row"])
        sub = m.addMenu(icon("copy"), "Copy Channel")
        self._fill_copy_menu(sub)
        m.addSeparator()
        m.addAction(self.A["copy_sb"])
        m.exec(gpos)

    def _on_preview_menu(self, k, gpos):
        spec_shown = [c for c in range(self.n_ch) if self.show_single[c]]
        labs = self.labels()
        if k < len(spec_shown):
            c = spec_shown[k]
            panel = (labs[c] if c < len(labs) else f"C{c + 1}", str(c))
        else:
            panel = (self._merge_label(), "comp")
        self.copy_menu(gpos, panel)

    def _fig_copy(self, which):
        """Figure mode: copies a channel, the merge or the whole row of the current image -
        exactly as preview and PDF show it, at full resolution."""
        from .core import load_source, panels_from_crop, norm_img, channel_rgb, screen_blend, \
            to_u8
        if not self.cur or not self.n_ch:
            self.status("Open an image first", "warn")
            return
        spec = self.current_spec()
        if any(r is None for r in spec["ranges"]):
            self.status("The image is still loading \u2013 press Q again in a moment", "warn")
            return
        src = self.cache.get(self._src_key())
        if src is None:
            path, p = self.cur
            try:
                src = load_source(self.pool.get(path), p, self.z_mode, self.z, self.zmin,
                                  self.zmax, cache=self.cache, t=self.t)
            except Exception as e:
                traceback.print_exc()
                self.status(f"Could not copy: {e}", "err", 0)
                return
        C, H, W = src.shape
        x0, x1, y0, y1 = roi_to_box(spec["roi"], spec["px_um"], W, H)
        raw = src[:, y0:y1, x0:x1]
        sb = spec["scalebar"] if self.A["copy_sb"].isChecked() else None
        ann = self.annots.get(self._akey(*self.cur), [])
        box = (x0, x1, y0, y1)
        if which == "row":
            panels = panels_from_crop(raw, spec)
            if not panels:
                self.status("No panels to copy (no channel and no merge selected)", "warn")
                return
            from .core import zoom_panel
            zp = zoom_panel(src, spec)
            rgbs = [rgb for _, rgb in panels]
            if zp is not None:
                # same size as the other panels (pixels repeated, no blur)
                f = max(1, int(round(max(rgbs[0].shape[:2]) / max(zp[1].shape[:2]))))
                rgbs.append(np.repeat(np.repeat(zp[1], f, axis=0), f, axis=1))
                panels = panels + [(zp[0], rgbs[-1])]
            img = CB.copy_panels(rgbs, spec["px_um"], sb, self.sb_all,
                                 annots=(AN.with_zoom(ann, spec, zp[3] if zp else None), box,
                                         AN.panel_kinds(spec), spec["roi"]),
                                 zoom=(zp[3], (zp[3][1] - zp[3][0]) * spec["px_um"])
                                 if zp else None)
            what = " | ".join(t for t, _ in panels)
        else:
            colors = [tuple(c) for c in spec["colors"]]
            if which == "comp":
                flags = spec["comp"]
                if not any(flags):
                    self.status("No channel is in the merge \u2013 tick 'Merge' of a channel",
                                "warn")
                    return
                norms = [norm_img(raw[c], *spec["ranges"][c]) if flags[c] else None
                         for c in range(C)]
                rgb = to_u8(screen_blend(norms, colors, flags))
                what = spec.get("comp_title") or "Merge"
            else:
                c = int(which)
                rgb = channel_rgb(norm_img(raw[c], *spec["ranges"][c]), colors[c],
                                  single_mode_of(spec))
                what = spec["names"][c] if c < len(spec["names"]) else f"C{c + 1}"
            kind = "comp" if which == "comp" else int(which)
            img = CB.copy_panels([rgb], spec["px_um"], sb,
                                 annots=(ann, box, [kind], spec["roi"]))
        self._copied(what, img, sb is not None and sb.get("on"),
                     "crop" if spec["roi"] else "whole image")

    def _copied(self, what, img, with_sb, part=""):
        extra = ", with scale bar" if with_sb else ""
        part = f", {part}" if part else ""
        self.status(f"Copied to the clipboard: {what} ({img.width()} \u00d7 {img.height()} px"
                    f"{part}{extra}) \u2013 paste with {keys('Ctrl+V')}", "ok", 8000)

    def _on_preview_click(self, k):
        """Click on a preview panel: show that channel large, zoomed to the crop."""
        shown = [c for c in range(self.n_ch) if self.show_single[c]]
        mode = str(shown[k]) if k < len(shown) else "comp"
        self.cb_nav.setCurrentIndex(max(0, self.cb_nav.findData(mode)))
        if self.roi_on:
            self.zoom_roi()
        nm = self.labels()[int(mode)] if mode != "comp" else self._merge_label()
        self.status(f"Large view shows: {nm}  (1 = full resolution, H = whole image)", "info")

    # ================================================================== contrast / colors
    def _on_contrast(self, c):
        cc = self.chan[c]
        self.disp[c] = (cc.lo, cc.hi)
        self.range_hi[c] = cc.lim
        self.schedule_render()

    def _on_color(self, c, idx):
        self.color_idx[c] = idx
        if c < len(self.color_manual):
            self.color_manual[c] = True         # set by hand: stays, also for new images
            self.color_src[c] = "manual"
        self.chan[c].set_color(idx)
        self._update_color_tips()
        self._save()
        self.schedule_render()

    def _on_show_single(self, c, on):
        self.show_single[c] = bool(on)
        self._save()
        self.schedule_render()

    def _on_comp_title(self, text):
        scope = self._scope()
        if scope == "set":
            self.comp_title = text.strip()
        else:
            self._store_label(scope, MERGE_KEY, text.strip())
        self.schedule_render()

    def _on_comp(self, c, on):
        self.comp[c] = bool(on)
        self.schedule_render()

    def _on_name(self, c, text):
        text = text.strip()
        scope = self._scope()
        if scope == "set":
            if not text or text == self.base_names[c]:
                self.custom_names.pop(c, None)
            else:
                self.custom_names[c] = text
            self.cls.sync_widgets()
        else:
            self._store_label(scope, channel_keys(self.base_names)[c], text)
        self._labels_changed()

    def _store_label(self, scope, key, text):
        """Stores a section or file label of the current image (empty text removes it)."""
        if scope == "section":
            sec = self._sec_by_uid(self._name_section())
            if sec is None:
                return
            d = sec.setdefault("labels", {})
        else:
            if not self.cur:
                return
            d = self.file_labels.setdefault(str(self.cur[0]), {})
        if text:
            d[key] = text
        else:
            d.pop(key, None)
        if scope == "file" and not d:
            self.file_labels.pop(str(self.cur[0]), None)

    def _labels_changed(self):
        """After a label change: name fields, overview menu, panel list, preview, project."""
        i = self.cb_nav.currentIndex()
        self._quiet([self.cb_nav], lambda: [self.cb_nav.setItemText(k + 1, f"Channel: {nm}")
                                            for k, nm in enumerate(self.labels())])
        self.cb_nav.setCurrentIndex(i)
        self._sync_names()
        self._save()
        self.refresh_panel_list()
        self.schedule_render()

    # ---- labels ------------------------------------------------------------------------
    def _name_section(self):
        """Section whose labels the current image shows (the one new panels go to)."""
        return self.active_section if self._sec_by_uid(self.active_section) else None

    def _scope(self):
        sc = self.name_scope
        if sc == "section" and self._name_section() is None:
            sc = "file"
        if sc == "file" and not self.cur:
            sc = "set"
        return sc

    def _base_names_of(self, sp):
        """Channel names stored in the image file of a panel."""
        if sp.get("base_names") and len(sp["base_names"]) == len(sp["names"]):
            return list(sp["base_names"])
        infos = self.ws.series_infos(sp["file"]) or []
        if sp["series"] < len(infos) and infos[sp["series"]].n_ch == len(sp["names"]):
            return list(infos[sp["series"]].names)
        return list(sp["names"])

    def _label_chain(self, file, base_names, sec_uid):
        """Per channel {section, file, set, orig} labels, and the same for the merge."""
        keys = channel_keys(base_names)
        prof = self._profile(len(base_names))
        sec = self._sec_by_uid(sec_uid)
        sl = (sec or {}).get("labels") or {}
        fl = self.file_labels.get(str(file)) or {}
        chans = [{"section": sl.get(k) or None, "file": fl.get(k) or None,
                  "set": (prof["custom_names"].get(c) if prof else None) or None, "orig": orig}
                 for c, (k, orig) in enumerate(zip(keys, base_names))]
        merge = {"section": sl.get(MERGE_KEY) or None, "file": fl.get(MERGE_KEY) or None,
                 "set": self.comp_title or None, "orig": "Merge"}
        return chans, merge

    def labels_of(self, file, base_names, sec_uid):
        chans, merge = self._label_chain(file, base_names, sec_uid)
        return [pick(ch) for ch in chans], pick(merge)

    def labels(self):
        """Channel labels of the current image as preview and PDF show them."""
        if not self.cur or not self.n_ch:
            return self.names()
        return self.labels_of(self.cur[0], self.base_names, self._name_section())[0]

    def _merge_label(self):
        if not self.cur:
            return self.comp_title
        return self.labels_of(self.cur[0], self.base_names, self._name_section())[1]

    def _sync_names(self):
        """Name fields of the channel panel: the label of the chosen level, the inherited
        label in gray, and a note if a more specific level overrides it."""
        if not hasattr(self, "cb_scope"):
            return
        self._sync_sb_controls()
        self._update_scope_combo()
        scope = self._scope()
        if not self.n_ch or len(self.chan) != self.n_ch:
            return
        file = self.cur[0] if self.cur else ""
        chans, merge = self._label_chain(file, self.base_names, self._name_section())
        above = LEVELS_ABOVE[scope]
        over = []
        for c, cc in enumerate(self.chan):
            ch = chans[c]
            text = ch[scope] or ("" if scope != "set" else self.custom_names.get(c, ""))
            hi = next((lv for lv in above if ch.get(lv)), None)
            tip = (f"Label of channel '{self.base_names[c]}' for "
                   f"{self._scope_text(scope)}.\nEmpty = gray label "
                   f"(from {LEVEL_NAME[next(lv for lv in LEVELS_BELOW[scope] if ch.get(lv))]}).")
            if hi:
                over.append(f"{ch[hi]} ({LEVEL_NAME[hi]})")
                tip += f"\nShown in the PDF: '{ch[hi]}' \u2013 set for the {LEVEL_NAME[hi]}."
            cc.set_name(text, pick(ch, below=scope), tip)
        mtext = merge[scope] or ""
        self._quiet([self.ed_comp_title], lambda: (
            self.ed_comp_title.setText(mtext),
            self.ed_comp_title.setPlaceholderText(pick(merge, below=scope))))
        self.ed_comp_title.setToolTip(f"Title of the merge panel for {self._scope_text(scope)}")
        if over:
            self.lbl_override.setText("More specific labels are used in the PDF: "
                                      + ", ".join(over))
        self.lbl_override.setVisible(bool(over))

    def _scope_text(self, scope):
        if scope == "section":
            sec = self._sec_by_uid(self._name_section())
            return f"section '{sec['title']}'" if sec else "the section"
        if scope == "file":
            return f"file {Path(self.cur[0]).name}" if self.cur else "this file"
        return f"all images with {self.n_ch} channel{'s' if self.n_ch != 1 else ''}"

    def _update_scope_combo(self):
        cb = self.cb_scope
        items = []
        sec = self._sec_by_uid(self._name_section())
        if sec:
            items.append(("section", f"Section: {sec['title']}"))
        if self.cur:
            items.append(("file", f"This file: {Path(self.cur[0]).name}"))
        items.append(("set", f"All {self.n_ch}-channel images" if self.n_ch else "All images"))
        cur = self._scope()
        self._quiet([cb], lambda: (cb.clear(), [cb.addItem(t, d) for d, t in items],
                                   cb.setCurrentIndex(max(0, cb.findData(cur)))))
        self.b_labels.setEnabled(cur != "set")

    def _on_scope(self, i):
        sc = self.cb_scope.itemData(i)
        if sc:
            self.name_scope = sc
            self._sync_names()
            self._save()

    def _open_label_table(self):
        sc = self._scope()
        if sc == "section":
            self.edit_section_labels(self._name_section())
        elif sc == "file" and self.cur:
            self.edit_file_labels(self.cur[0])

    def edit_section_labels(self, uid):
        """Dialog: one label per channel for every panel of a section."""
        sec = self._sec_by_uid(uid)
        if sec is None:
            return
        specs = [sp for sp in self.specs if sp.get("section") == uid]
        rows, order = {}, []
        merges = set()
        for sp in specs:
            base = self._base_names_of(sp)
            chans, merge = self._label_chain(sp["file"], base, None)    # without section
            merges.add(pick(merge))
            for k, orig, ch in zip(channel_keys(base), base, chans):
                if k not in rows:
                    rows[k] = {"key": k, "channel": orig, "files": set(), "inh": []}
                    order.append(k)
                rows[k]["files"].add(Path(sp["file"]).name)
                lab = pick(ch)
                if lab not in rows[k]["inh"]:
                    rows[k]["inh"].append(lab)
        if self.cur and self._name_section() == uid:        # channels of the current image
            for k, orig in zip(channel_keys(self.base_names), self.base_names):
                if k not in rows:
                    chans, _ = self._label_chain(self.cur[0], self.base_names, None)
                    lab = pick(chans[channel_keys(self.base_names).index(k)])
                    rows[k] = {"key": k, "channel": orig, "files": {Path(self.cur[0]).name},
                               "inh": [lab]}
                    order.append(k)
        if not rows:
            self.status("This section has no panels yet", "warn")
            return
        cur = sec.get("labels") or {}
        out = []
        for k in order:
            r = rows[k]
            n = len(r["files"])
            out.append({"key": k, "channel": r["channel"], "label": cur.get(k, ""),
                        "inherited": " / ".join(r["inh"]),
                        "info": f"{n} file{'s' if n != 1 else ''}: "
                                + ", ".join(sorted(r["files"])[:4]) + (" \u2026" if n > 4 else ""),
                        "warn": "different labels in this section \u2013 set one here"
                        if len(r["inh"]) > 1 else ""})
        merge = {"key": MERGE_KEY, "channel": "Merge panel", "label": cur.get(MERGE_KEY, ""),
                 "inherited": " / ".join(sorted(merges)) or (self.comp_title or "Merge"),
                 "info": "", "warn": "different titles in this section" if len(merges) > 1 else ""}
        dlg = LabelsDialog(
            self, f"Channel labels \u2013 section '{sec['title']}'",
            f"Labels for <b>every panel of section '{sec['title']}'</b>. They take precedence "
            "over file labels, so all rows of the section are labelled the same way. "
            "Empty = the gray label (from the file or the channel settings).", out, merge)
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        self._push_undo("channel labels")
        labels = dlg.result_labels()
        if labels:
            sec["labels"] = labels
        else:
            sec.pop("labels", None)
        self._labels_changed()
        self.status(f"Labels of section '{sec['title']}' saved", "ok")

    def edit_file_labels(self, path):
        """Dialog: labels for all images of one file (all series, every section)."""
        path = str(path)
        infos = self.ws.series_infos(path) or []
        if not infos:
            self.status(f"{Path(path).name} has not been read yet", "warn")
            return
        cur = self.file_labels.get(path, {})
        rows, order = {}, []
        for si in infos:
            prof = self._profile(si.n_ch)
            for c, (k, orig) in enumerate(zip(channel_keys(si.names), si.names)):
                if k in rows:
                    continue
                inh = (prof["custom_names"].get(c) if prof else None) or orig
                rows[k] = {"key": k, "channel": orig, "label": cur.get(k, ""), "inherited": inh,
                           "info": f"channel {c + 1}"}
                order.append(k)
        merge = {"key": MERGE_KEY, "channel": "Merge panel", "label": cur.get(MERGE_KEY, ""),
                 "inherited": self.comp_title or "Merge", "info": ""}
        secs = sorted({(self._sec_by_uid(sp.get("section")) or {}).get("title", "")
                       for sp in self.specs if sp["file"] == path} - {""})
        note = (f"<br>Section labels take precedence (sections with this file: "
                f"{', '.join(secs)})." if secs else "")
        dlg = LabelsDialog(
            self, f"Channel labels \u2013 {Path(path).name}",
            f"Labels for <b>all images of {Path(path).name}</b>. Empty = the gray label."
            + note, [rows[k] for k in order], merge)
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        labels = dlg.result_labels()
        if labels:
            self.file_labels[path] = labels
        else:
            self.file_labels.pop(path, None)
        self._labels_changed()
        self.status(f"Labels of {Path(path).name} saved", "ok")

    def _label_conflicts(self):
        """{section uid: ["DAPI: Hoechst / DAPI", ...]} - channels that would be labelled
        differently in different rows of the same section."""
        out = {}
        for sp in self.specs:
            uid = sp.get("section")
            if uid is None or (sp["file"], sp["series"]) in self.excluded:
                continue
            base = self._base_names_of(sp)
            names, merge = self.labels_of(sp["file"], base, uid)
            prof = self._profile(len(base))
            single = prof["show_single"] if prof else (sp.get("single") or [True] * len(base))
            d = out.setdefault(uid, {})
            for c, (k, orig) in enumerate(zip(channel_keys(base), base)):
                if c < len(single) and single[c]:
                    d.setdefault((k, orig), []).append(names[c])
            if any(sp.get("comp") or []):
                d.setdefault((MERGE_KEY, "Merge"), []).append(merge)
        res = {}
        for uid, d in out.items():
            msgs = []
            for (k, orig), labs in d.items():
                uniq = list(dict.fromkeys(labs))
                if len(uniq) > 1:
                    msgs.append(f"{orig}: " + " / ".join(uniq))
            if msgs:
                res[uid] = msgs
        return res

    def auto_all(self):
        key = self._src_key()
        if key is None:
            return
        st = self.stats.get(key)
        if st is None:
            self._auto_pending = True
            return
        kept = []
        for c, (lo, hi, robust) in enumerate(st[:self.n_ch]):
            if self.auto_skipped(c) and self.disp[c] is not None:
                kept.append(c)                  # excluded: the range set by hand stays
                continue
            self.disp[c] = (lo, hi)
            self.range_hi[c] = max(self.range_hi[c], hi * 1.1)
            self.chan[c].set_limits(self.range_hi[c])
            self.chan[c].set_values(lo, hi)
        self.schedule_render()
        from . import core as _core
        names = self.main_names()
        note = (" \u2013 unchanged (excluded): " + ", ".join(
            names[c] if c < len(names) else f"C{c + 1}" for c in kept)) if kept else ""
        self.status(f"Auto contrast applied \u2013 background suppression {_core.auto_short()} "
                    f"(View \u203a Auto Contrast Settings\u2026){note}", "info",
                    6000 if kept else 3500)

    # ---- channels excluded from auto contrast (Figure, Classify and Analyze) --------------
    def auto_skip_list(self, n=None):
        """[bool] per channel of the channel set with n channels (default: the current one)."""
        n = self.n_ch if n is None else int(n)
        if n == self.n_ch:
            skip = self.auto_skip
        else:
            skip = (self.profiles.get(n) or {}).get("auto_skip") or []
        return [bool(skip[c]) if c < len(skip) else False for c in range(n)]

    def auto_skipped(self, c, n=None):
        skip = self.auto_skip_list(n)
        return bool(c < len(skip) and skip[c])

    def set_auto_skip(self, c, on, n=None):
        """Excludes a channel from the auto contrast (or includes it again): its display range
        stays as it is, whatever Auto does - in all three modes."""
        n = self.n_ch if n is None else int(n)
        skip = self.auto_skip_list(n)
        if not 0 <= c < n or skip[c] == bool(on):
            return
        skip[c] = bool(on)
        if n == self.n_ch:
            self.auto_skip = skip
            if c < len(self.chan):
                self.chan[c].set_auto(not on)
        elif n in self.profiles:
            self.profiles[n]["auto_skip"] = skip
        for ctl in (getattr(self, "ana", None), getattr(self, "cls", None)):
            if ctl is not None and hasattr(ctl, "sync_auto_skip"):
                try:
                    ctl.sync_auto_skip()
                except Exception:
                    traceback.print_exc()
        self._save()
        names = self.main_names() if n == self.n_ch else []
        nm = names[c] if c < len(names) else f"Channel {c + 1}"
        self.status(f"{nm}: excluded from auto contrast \u2013 its range stays as you set it"
                    if on else f"{nm}: auto contrast is used again", "info", 4500)

    def set_auto_bg(self, code):
        """Preset of the background suppression of the auto contrast (all modes)."""
        from . import core as _core
        k = dict((c, f) for c, _, f in _core.BG_LEVELS).get(code)
        self.set_auto_settings({"method": "percentile"} if k is None else
                               {"method": "noise", "k": k})

    def set_auto_settings(self, new, apply=True):
        """Auto contrast settings (stored for all projects); applies them to the image that
        is shown (Figure, Classify and Analyze)."""
        from . import core as _core
        _core.AUTO.update(new)
        save_auto_settings(_core.AUTO)
        self._sync_bg_actions()
        self.stats.clear()              # Figure: auto ranges are computed again
        if apply:
            if self.mode == FIGURE and self.cur:
                self.auto_all()
            elif self.mode == CLASSIFY:
                self.cls._apply_auto(force=True)
            elif self.mode == ANALYZE:
                self.ana.auto_contrast()
        dlg = getattr(self, "_auto_dlg", None)
        if dlg is not None and dlg.isVisible():
            dlg.sync_from_settings()
        st = _core.AUTO
        how = ("darkest {:g} % black".format(st["lo_p"]) if st["method"] == "percentile" else
               "black = background + {:g} \u00d7 noise".format(st["k"]))
        self.status(f"Auto contrast: {how}, brightest {100 - st['hi_p']:.3g} % white", "info",
                    5000)

    def _sync_bg_actions(self):
        from . import core as _core
        code = _core.auto_preset()
        for c, act in self.bg_actions_items():
            act.blockSignals(True)
            act.setChecked(c == code)
            act.blockSignals(False)
        cust = getattr(self, "act_bg_custom", None)
        if cust is not None:
            cust.blockSignals(True)
            cust.setChecked(code == "custom")
            cust.setVisible(code == "custom")
            cust.setText(f"Custom \u2013 black = background + {_core.AUTO['k']:g} \u00d7 noise")
            cust.blockSignals(False)
        ana = getattr(self, "ana", None)
        if ana is not None and hasattr(ana, "update_noise_button"):
            ana.update_noise_button()

    def auto_settings_dialog(self):
        from .autocontrast import AutoContrastDialog
        dlg = getattr(self, "_auto_dlg", None)
        if dlg is None:
            dlg = self._auto_dlg = AutoContrastDialog(self)
        dlg.sync_from_settings()
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def auto_contrast_samples(self):
        """The channels of the image that is shown, as the auto contrast of the current mode
        sees them: [(name, array, brightfield, lo_p, hi_p, colour)] (lo_p / hi_p None: the
        settings)."""
        from . import core as _core
        out = []
        try:
            if self.mode == FIGURE and self.cur:
                src = self.cache.get(self._src_key())
                if src is not None:
                    names = self.labels()
                    for c in range(min(src.shape[0], self.n_ch)):
                        bf = c == self.bf
                        lp, hp = _core.AUTO_PCT_BF if bf else (None, None)
                        try:
                            col = COLOR_CYCLE[self.color_idx[c]][1]
                        except Exception:
                            col = (1, 1, 1)
                        out.append((names[c] if c < len(names) else f"C{c + 1}",
                                    src[c][::2, ::2], bf, lp, hp, col))
            elif self.mode == CLASSIFY:
                cls = self.cls
                d = cls.data
                if d is not None:
                    names, cols = self.main_names(), self.main_colors()
                    plane = cls._plane_reduced(cls.z) if cls._needs_plane() else None
                    for c in range(len(cls.chans)):
                        pl = bool(cls.chans[c].get("plane"))
                        a = plane[c] if (cls._uses_plane(c) and plane is not None) else \
                            d["mip"][c]
                        out.append((names[c] if c < len(names) else f"C{c + 1}", a, pl,
                                    1 if pl else None, 99 if pl else None,
                                    cols[c] if c < len(cols) else (1, 1, 1)))
            elif self.mode == ANALYZE and self.ana.res is not None:
                cols = self.main_colors()
                for c, (nm, a) in enumerate(self.ana.auto_samples()):
                    out.append((nm, a, False, None, None,
                                cols[c] if c < len(cols) else (1, 1, 1)))
        except Exception:
            traceback.print_exc()
        return out

    def bg_actions_items(self):
        return [(k[3:], a) for k, a in self.A.items() if k.startswith("bg_")]

    def reset_range(self):
        st = self.stats.get(self._src_key()) if self.cur else None
        if st is None:
            return
        for c, (lo, hi, robust) in enumerate(st[:self.n_ch]):
            d = self.disp[c] or (lo, hi)
            self.range_hi[c] = max(robust, d[1] * 1.1, 2.0)
            self.chan[c].set_limits(self.range_hi[c])
            self.chan[c].set_values(*d)

    def _on_single(self, i):
        self.single_mode = self.cb_single.itemData(i)
        self.schedule_render()

    def _on_tcol(self, v):
        self.title_color = bool(v)
        self._save()
        self.schedule_render()

    def _on_nav_mode(self, i):
        if i >= 0:
            self.nav_mode = self.cb_nav.itemData(i)
            self.schedule_render()

    # ---- scale bar ---------------------------------------------------------------------
    def _sb_target(self):
        """The scale bar settings the controls edit: this panel / the section / the figure."""
        if self.sb_mode == "all":
            return self.sb_fig
        if self.sb_mode == "section":
            sec = self._sec_by_uid(self._name_section())
            if sec is not None:
                if not sec.get("scalebar"):
                    sec["scalebar"] = dict(self.sb_fig)
                return sec["scalebar"]
            return self.sb_fig
        return self.sb

    def sb_of(self, spec):
        """Scale bar a panel shows in the preview and the PDF (depends on 'Scale bar for')."""
        if self.sb_mode == "all":
            return dict(self.sb_fig)
        if self.sb_mode == "section":
            sec = self._sec_by_uid(spec.get("section"))
            if sec is not None and sec.get("scalebar"):
                return dict(sec["scalebar"])
            return dict(self.sb_fig)
        return dict(spec.get("scalebar") or self.sb)

    def _set_sb(self, key, val):
        t = self._sb_target()
        t[key] = val
        if t is not self.sb:
            self.sb[key] = val          # new panels and 'each panel' keep it as well
        self._sync_sb_info()
        if self.sb_mode != "panel":
            self._save()
        self.schedule_render()

    def _push_sb_widgets(self):
        """Scale bar controls <- the settings they edit (without signals)."""
        t = self._sb_target()
        ws = [self.ck_sb, self.sp_sb, self.cb_sbpos, self.cb_sbcol, self.cb_sbmode]
        self._quiet(ws, lambda: (
            self.ck_sb.setChecked(bool(t.get("on", True))),
            self.sp_sb.setValue(float(t.get("um", 10.0))),
            self.cb_sbpos.setCurrentIndex(max(0, self.cb_sbpos.findData(t.get("pos", "lr")))),
            self.cb_sbcol.setCurrentIndex(max(0, self.cb_sbcol.findData(t.get("color",
                                                                              "white")))),
            self.cb_sbmode.setCurrentIndex(max(0, self.cb_sbmode.findData(self.sb_mode)))))
        act = self.A.get(f"sbmode_{self.sb_mode}")
        if act is not None and not act.isChecked():
            self._quiet([act], lambda: act.setChecked(True))
        self._sync_sb_info()

    def _sync_sb_controls(self):
        """After a section change: show the scale bar of the active section (section mode)."""
        if not hasattr(self, "cb_sbmode"):
            return
        self._push_sb_widgets()
        eff = dict(self._sb_target())
        if eff != getattr(self, "_shown_sb", None):
            self._shown_sb = eff
            if self.mode == FIGURE and self.cur:
                self.schedule_render()

    @staticmethod
    def _sb_text(sb):
        if not sb.get("on", True):
            return "off"
        pos = dict(SB_POS).get(sb.get("pos", "lr"), "").split(" ", 1)[-1]
        return f"{float(sb.get('um', 10)):g} \u00b5m, {pos}, {sb.get('color', 'white')}"

    def _sync_sb_info(self):
        lbl = getattr(self, "lbl_sbinfo", None)
        if lbl is None:
            return
        n = len(self.specs)
        if self.sb_mode == "all":
            txt = (f"All {n} panel{'s' if n != 1 else ''} of this figure and new panels: "
                   f"{self._sb_text(self.sb_fig)}")
        elif self.sb_mode == "section":
            sec = self._sec_by_uid(self._name_section())
            where = f"section '{sec['title']}'" if sec else "panels without a section"
            k = len([sp for sp in self.specs if sp.get("section") == (sec["uid"] if sec
                                                                     else None)])
            txt = f"Editing the scale bar of {where} ({k} panel{'s' if k != 1 else ''})"
        else:
            kinds = {}
            for sp in self.specs:
                t = self._sb_text(self.sb_of(sp))
                kinds[t] = kinds.get(t, 0) + 1
            txt = ("Settings for this image (new panels / Replace)" if len(kinds) <= 1 else
                   "\u26a0 The panels have different scale bars: "
                   + "; ".join(f"{t} ({c}\u00d7)" for t, c in kinds.items())
                   + " \u2013 'All panels' makes them identical")
        lbl.setText(txt)

    def set_sb_mode(self, code):
        i = self.cb_sbmode.findData(code)
        if i >= 0:
            if self.cb_sbmode.currentIndex() == i:
                self._on_sbmode(i)
            else:
                self.cb_sbmode.setCurrentIndex(i)

    def _on_sbmode(self, i):
        new = self.cb_sbmode.itemData(i)
        old = self.sb_mode
        if not new or new == old:
            return
        cur = dict(self._sb_target())           # what the current image shows now
        if new == "panel":
            # every panel keeps what it showed so far (nothing changes in the PDF)
            self._push_undo("Scale bar per panel")
            for sp in self.specs:
                sp["scalebar"] = self.sb_of(sp)
            self.sb = dict(cur)
        elif new == "all":
            self.sb_fig = dict(cur)
        else:
            for sec in self.sections:
                if not sec.get("scalebar"):
                    sec["scalebar"] = dict(cur)
            self.sb_fig = dict(cur)
        self.sb_mode = new
        self._push_sb_widgets()
        self._save()
        self.schedule_render()
        msg = {"panel": "Scale bar: each panel keeps its own (Replace changes one panel)",
               "section": "Scale bar: one per section \u2013 changes apply to every panel of "
                          "the active section",
               "all": f"Scale bar: the same for all {len(self.specs)} panels \u2013 "
                      f"{self._sb_text(self.sb_fig)}"}[new]
        self.status(msg, "ok", 7000)

    def _on_sball(self, v):
        self.sb_all = bool(v)
        self.schedule_render()

    def _on_caption(self, text):
        self.caption_override = text.strip()
        self.schedule_render()

    def _set_pdf(self, key, val):
        self.pdf_opts[key] = val
        if key in ("landscape", "smooth"):
            self._update_dpi_label()

    def _on_align(self, i):
        self.pdf_opts["align"] = self.cb_align.itemData(i) or "auto"
        self._update_dpi_label()
        self._save()

    def _on_dpi(self, i):
        self.pdf_opts["dpi"] = int(self.cb_dpi.itemData(i))
        self._update_dpi_label()

    def _layout_spec(self, sp):
        """names / shown channels / merge of a panel as the PDF will show them."""
        n = len(sp["names"])
        prof = self._profile(n)
        names, merge = self.labels_of(sp["file"], self._base_names_of(sp), sp.get("section"))
        out = {"names": names, "comp_title": merge, "section": sp.get("section"),
               "comp": list(sp.get("comp") or [True] * n),
               "single": list(sp.get("single") or [True] * n)}
        if prof is not None:
            out["single"] = list(prof["show_single"])
        return out

    def _pdf_columns(self):
        """Number of panel columns of the PDF (all panels plus the current image)."""
        specs = [self._layout_spec(sp) for sp in self.specs
                 if (sp["file"], sp["series"]) not in self.excluded]
        if self.n_ch:
            specs.append({"names": self.labels(), "comp": list(self.comp),
                          "single": list(self.show_single)})
        if not specs:
            return 1
        return column_layout(specs, self.pdf_opts.get("align", "auto"))[0]

    def _update_dpi_label(self):
        """Shows with how many pixels / dpi the current crop ends up in the PDF."""
        if not self.cur:
            self.lbl_dpi.setText("")
            return
        x0, x1, y0, y1 = (self._roi_box() if self.roi_on else (0, self.W, 0, self.H))
        n_px = max(x1 - x0, y1 - y0)
        n_pan = self._pdf_columns()
        side = pdf_panel_inches(n_pan, bool(self.pdf_opts["landscape"]))
        native = n_px / side
        txt = f"{n_px} px ≈ {native:.0f} dpi"
        if self.pdf_opts["smooth"]:
            txt += " → smoothed to 600 dpi"
        else:
            f = pixel_repeat_factor((n_px,), side, int(self.pdf_opts.get("dpi", 0) or 0))
            if f > 1:
                txt += f" → {f}× = {native * f:.0f} dpi"
        self.lbl_dpi.setText(txt + "  ·  lossless")
        self.lbl_dpi.setToolTip("Images are always embedded losslessly (no compression) at "
                                "their original resolution.")

    # ================================================================== panels
    def current_spec(self):
        path, p = self.cur
        r = self.pool.get(path)
        n_series = len(self.ws.series_infos(path) or [1])
        ser = f"  ·  Series {p + 1}" if n_series > 1 else ""
        auto_cap = f"{r.stem}{ser}  ·  {self._zdesc()}"
        return {
            "file": str(path), "series": int(p), "zflip": self._z_flip_of(path, p),
            "z_mode": self.z_mode, "z": int(self.z), "zmin": int(self.zmin), "zmax": int(self.zmax),
            "t": int(self.t),
            "ranges": [[float(d[0]), float(d[1])] if d is not None else None for d in self.disp],
            "colors": [list(c) for c in self._colors()],
            "comp": [bool(x) for x in self.comp],
            "single": [bool(x) for x in self.show_single],
            "comp_title": self._merge_label(),
            "names": self.labels(),
            "base_names": list(self.base_names),
            "roi": {"cx": float(self.roi_cx), "cy": float(self.roi_cy),
                    "side_um": float(self.side_um)} if self.roi_on else None,
            "scalebar": dict(self._sb_target()),
            "zoom": dict(self.zooms[self._akey(path, p)]) if self.zooms.get(self._akey(path, p))
            else None,
            "caption": self.caption_override or auto_cap,
            "caption_override": self.caption_override,
            "single_mode": self.single_mode,
            "single_gray": self.single_mode != "color",
            "title_color": bool(self.title_color),
            "px_um": float(self.px_um),
        }

    def _save(self):
        try:
            settings().setValue("ui2/prefs", json.dumps(self._general_prefs()))
        except Exception:
            pass
        if not self.out_dir or not self._has_content():
            return
        try:
            if self._out_reachable():
                Path(self.out_dir).mkdir(parents=True, exist_ok=True)
                save_session(Path(self.out_dir) / SESSION_FILE, **self._session_kwargs())
                self._remember_project()
        except Exception as e:
            self.status(f"Could not save the project: {e}", "err")
        self._lib_timer.start()          # the copy in the project library follows

    def _check_addable(self):
        if not self.cur:
            return False
        path, p = self.cur
        if (str(path), p) in self.excluded:
            self.status("This image is excluded — press X to include it first", "err")
            return False
        if any(d is None for d in self.disp):
            self.status("The image is still loading …", "warn")
            return False
        return True

    def add_spec(self, advance=False):
        if not self._check_addable():
            return
        self._push_undo("add panel")
        spec = self.current_spec()
        self._uid += 1
        spec["uid"] = self._uid
        spec["section"] = self.active_section if self._sec_by_uid(self.active_section) else None
        self.specs.append(spec)
        self._normalize_specs()
        self._save()
        self.refresh_panel_list(("pan", spec["uid"]))
        sec = self._sec_by_uid(spec["section"])
        self.status("Panel added" + (f" to '{sec['title']}'" if sec else "")
                    + f"  ({len(self.specs)} in total)", "ok")
        if advance:
            self.step_item(1)
        else:
            self.update_header()

    def replace_spec(self):
        kind, i = self._selected()
        if kind != "pan":
            self.status("Select a panel in the figure list first", "warn")
            return
        if not self._check_addable():
            return
        self._push_undo("replace panel")
        spec = self.current_spec()
        spec["uid"] = self.specs[i]["uid"]
        spec["section"] = self.specs[i].get("section")
        self.specs[i] = spec
        self._save()
        self.refresh_panel_list(("pan", spec["uid"]))
        self.update_header()
        self.status(f"Panel #{i + 1} replaced", "ok")

    def delete_spec(self):
        kind, obj = self._selected()
        if kind is not None or self.specs:
            self._push_undo("delete")
        if kind == "sec":
            self.delete_section(obj)
            return
        if not self.specs:
            return
        i = obj if kind == "pan" else len(self.specs) - 1
        self.specs.pop(i)
        self._save()
        nxt = self.specs[min(i, len(self.specs) - 1)]["uid"] if self.specs else None
        self.refresh_panel_list(("pan", nxt) if nxt is not None else None)
        self.update_header()
        self.status(f"Panel #{i + 1} deleted ({len(self.specs)} left)", "warn")

    def load_spec(self, i):
        if not (0 <= i < len(self.specs)):
            return
        sp = self.specs[i]
        key = (sp["file"], sp["series"])
        if key not in self.items:
            self.status("The image of this panel is not part of the project", "err")
            return
        self.open_item(self.items.index(key))
        info = self.info
        self.z_mode = sp["z_mode"] if info.n_z > 1 else "plane"
        self.z = int(np.clip(sp["z"], 0, info.n_z - 1))
        self.t = int(np.clip(sp.get("t", 0) or 0, 0, max(1, info.n_t) - 1))
        self.zmin = int(np.clip(sp["zmin"], 0, info.n_z - 1))
        self.zmax = int(np.clip(sp["zmax"], self.zmin, info.n_z - 1))
        if sp.get("ranges") and all(sp["ranges"]) and len(sp["ranges"]) == self.n_ch:
            self.disp = [tuple(map(float, d)) for d in sp["ranges"]]
            self.range_hi = [max(rh, d[1] * 1.1) for rh, d in zip(self.range_hi, self.disp)]
        for c, col in enumerate(sp.get("colors", [])[:self.n_ch]):
            for j, (_, cc) in enumerate(COLOR_CYCLE):
                if np.allclose(cc, col):
                    self.color_idx[c] = j
        comp = [bool(x) for x in sp.get("comp", self.comp)]
        if len(comp) == self.n_ch:
            self.comp = comp
        if sp.get("roi"):
            self.roi_on = True
            self.roi_cx, self.roi_cy = sp["roi"]["cx"], sp["roi"]["cy"]
            self.side_um = sp["roi"]["side_um"]
        else:
            self.roi_on = False
        self.sb = dict(sp.get("scalebar", self.sb))
        self.single_mode = single_mode_of(sp)
        self.caption_override = sp.get("caption_override", "")
        self.sync_controls()
        self.update_roi_item()
        self.update_header()
        self.schedule_render()
        self.refresh_panel_list(("pan", sp["uid"]))
        self.status(f"Panel #{i + 1} loaded — change it and click 'Replace' to update it",
                    "info", 8000)

    def toggle_exclude(self, advance=True):
        if not self.cur:
            return
        self._push_undo("exclude / include")
        path, p = self.cur
        key = (str(path), p)
        if key in self.excluded:
            self.excluded.discard(key)
            self._save()
            self.status("Image included again", "ok")
        else:
            self.excluded.add(key)
            self._save()
            n_p = sum(1 for s in self.specs if (s["file"], s["series"]) == key)
            msg = "Image excluded"
            if n_p:
                msg += f" ({n_p} of its panels will be skipped in the PDF)"
            self.status(msg, "warn")
            if advance:
                self.step_item(1)
        self.refresh_panel_list()
        self.update_header()

    # ================================================================== annotations
    def _akey(self, path, p):
        return f"{path}::{int(p)}"

    def _build_annot_bar(self):
        """Row above the preview: tools to annotate the panels (arrows, boxes, text …)."""
        # a tool bar: on a narrow screen the controls that do not fit move into its »
        # menu instead of making the window wider than the screen
        bar = QtWidgets.QToolBar()
        bar.setObjectName("annot_bar")
        bar.setMovable(False)
        bar.setFloatable(False)
        bar.setIconSize(QtCore.QSize(18, 18))
        bar.setStyleSheet("QToolBar#annot_bar { border: none; padding: 1px 4px; spacing: 2px; }")

        class _Row:
            """addWidget / addSpacing like a layout, into the tool bar"""
            def addWidget(self, wdg, stretch=0):
                if stretch:
                    wdg.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                                      QtWidgets.QSizePolicy.Preferred)
                bar.addWidget(wdg)

            def addSpacing(self, n):
                sp = QtWidgets.QWidget()
                sp.setFixedWidth(n)
                bar.addWidget(sp)
        h = _Row()
        self.annot_buttons = {}
        tips = {"arrow": "Arrow: drag from the tail to the tip (a click makes a short arrow)",
                "head": "Arrowhead: drag towards the structure – the tip ends where you release "
                        "(a click places one pointing at the spot)",
                "line": "Line: drag from start to end",
                "rect": "Box: drag over the area",
                "ellipse": "Ellipse / circle: drag over the area",
                "text": "Text: click where it should be centred (e.g. *, #, a label)"}
        for t, name in AN.TYPES:
            b = QtWidgets.QToolButton()
            b.setIcon(icon(f"an_{t}", 18))
            b.setIconSize(QtCore.QSize(18, 18))
            b.setCheckable(True)
            b.setAutoRaise(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setToolTip(f"Annotate \u2013 {tips[t]}\nEsc: stop drawing")
            b.setFixedWidth(28)
            b.clicked.connect(lambda on, t=t: self.set_annot_tool(t if on else None))
            self.annot_buttons[t] = b
            h.addWidget(b)
        b = QtWidgets.QToolButton()
        b.setIcon(icon("zoom_in", 18))
        b.setIconSize(QtCore.QSize(18, 18))
        b.setCheckable(True)
        b.setAutoRaise(True)
        b.setFocusPolicy(Qt.NoFocus)
        b.setToolTip("Zoom panel: drag a square on the channel panels or the merge \u2013 that "
                     "region is shown enlarged as an extra panel after the merge and framed in "
                     "the merge (a click moves an existing zoom there).\nEsc: stop")
        b.setFixedWidth(28)
        b.clicked.connect(lambda on: self.set_annot_tool("zoom" if on else None))
        self.annot_buttons["zoom"] = b
        h.addSpacing(4)
        h.addWidget(b)
        h.addSpacing(8)
        self.cb_annot_color = QtWidgets.QComboBox()
        for name, rgb in AN.COLORS:
            self.cb_annot_color.addItem(_swatch(rgb), name.capitalize(), name)
        self.cb_annot_color.setToolTip("Colour of new annotations (right-click an annotation "
                                       "to change it)")
        self.cb_annot_color.currentIndexChanged.connect(
            lambda *_: self._annot_style("color", self.cb_annot_color.currentData()))
        h.addWidget(self.cb_annot_color)
        self.cb_annot_size = QtWidgets.QComboBox()
        for name, f in AN.SIZES:
            self.cb_annot_size.addItem(name, f)
        self.cb_annot_size.setCurrentIndex(1)
        self.cb_annot_size.setToolTip("Size of new annotations – relative to the panel, like "
                                      "the scale bar")
        self.cb_annot_size.currentIndexChanged.connect(
            lambda *_: self._annot_style("size", self.cb_annot_size.currentData()))
        h.addWidget(self.cb_annot_size)
        self.cb_annot_on = QtWidgets.QComboBox()
        for label, val in (("all panels", "all"), ("merge only", "merge"),
                           ("clicked panel", "panel")):
            self.cb_annot_on.addItem(label, val)
        self.cb_annot_on.setToolTip("Where new annotations appear: in every panel of the row "
                                    "(same position in each channel), only in the merge, or "
                                    "only in the panel you draw on")
        self.cb_annot_on.currentIndexChanged.connect(
            lambda *_: self._annot_style("on", self.cb_annot_on.currentData()))
        h.addWidget(self.cb_annot_on)
        h.addSpacing(6)
        self.lbl_annot = QtWidgets.QLabel("")
        self.lbl_annot.setObjectName("hint")
        self.lbl_annot.setSizePolicy(QtWidgets.QSizePolicy.Ignored,
                                     QtWidgets.QSizePolicy.Preferred)
        # (kept for the explanations; the hint goes to the tooltips - the row stays short)
        self.b_annot_del = QtWidgets.QToolButton()
        self.b_annot_del.setIcon(icon("remove", 16))
        self.b_annot_del.setFixedWidth(28)
        self.b_annot_del.setAutoRaise(True)
        self.b_annot_del.setFocusPolicy(Qt.NoFocus)
        self.b_annot_del.setToolTip("Delete the selected annotation (Del)")
        self.b_annot_del.clicked.connect(self.preview.delete_selected)
        h.addWidget(self.b_annot_del)
        self.b_annot_clear = QtWidgets.QToolButton()
        self.b_annot_clear.setIcon(icon("trash", 16))
        self.b_annot_clear.setFixedWidth(28)
        self.b_annot_clear.setAutoRaise(True)
        self.b_annot_clear.setFocusPolicy(Qt.NoFocus)
        self.b_annot_clear.setToolTip("Delete all annotations of this image (Ctrl+Z restores "
                                      "them)")
        self.b_annot_clear.clicked.connect(self.clear_annots)
        h.addWidget(self.b_annot_clear)
        self.annot_bar = bar
        return bar

    def _annot_style(self, key, val):
        if val is not None:
            self.preview.style[key] = val

    def set_annot_tool(self, tool):
        """Annotation tool for the preview row (None = select / move / click for large view)."""
        if not hasattr(self, "annot_buttons"):
            return
        for t, b in self.annot_buttons.items():
            b.setChecked(t == tool)
        self.preview.set_tool(tool)
        if tool == "zoom":
            self.preview.setFocus()
            self.status("Zoom: drag a square on a panel of the preview below (a click moves the "
                        "zoom there) \u2013 Esc stops", "info", 6000)
        elif tool:
            self.preview.setFocus()
            self.status(f"{AN.TYPE_NAME[tool]}: draw on a panel of the preview below \u2013 "
                        "Esc stops", "info", 6000)
        self._update_annot_info()

    def _update_annot_info(self):
        if not hasattr(self, "lbl_annot"):
            return
        n = len(self.annots.get(self._akey(*self.cur), [])) if self.cur else 0
        if self.preview.tool:
            txt = "drawing \u2013 Esc: stop"
        elif n:
            txt = (f"{n} on this image \u2013 click to select, drag to move, "
                   "right-click: colour / size, Del: delete")
        else:
            txt = "pick a tool, then draw on a panel below"
        self.lbl_annot.setText(txt)
        self.b_annot_clear.setEnabled(n > 0)
        self.b_annot_del.setEnabled(self.preview.selected is not None)

    def _on_annots_changed(self, lst, what):
        if not self.cur:
            return
        key = self._akey(*self.cur)
        self._push_undo(what)
        if lst:
            self.annots[key] = [dict(a) for a in lst]
        else:
            self.annots.pop(key, None)
        if what.startswith("add") and self.preview.tool == "text":
            pass
        self._save()
        self._update_annot_info()
        n_p = sum(1 for sp in self.specs if self._akey(sp["file"], sp["series"]) == key)
        if what.startswith("add") and n_p == 0:
            self.status("Annotation added \u2013 it is part of the image: add the panel to the "
                        "figure as usual", "ok", 6000)
        elif what.startswith("add"):
            self.status(f"Annotation added \u2013 shown in the {n_p} panel"
                        f"{'s' if n_p != 1 else ''} of this image in the figure", "ok", 6000)

    # ---- zoom panel
    def _zoom_default(self):
        if self.roi_on:
            cx, cy, side = self.roi_cx, self.roi_cy, self.side_um / 4
        else:
            cx, cy = self.W / 2, self.H / 2
            side = min(self.W, self.H) * self.px_um / 4
        return {"cx": float(cx), "cy": float(cy), "side_um": float(max(side, self.px_um * 4)),
                "color": self.cb_zoom_col.currentData() or "white",
                "box": self.cb_zoom_box.currentData() or "merge", "size": 1.0}

    def _zoom_changed(self, what):
        self._save()
        self._sync_zoom_widgets()
        self.schedule_render()
        self.refresh_panel_list()

    def _on_zoom_picked(self, cx, cy, side_px):
        if not self.cur:
            return
        key = self._akey(*self.cur)
        self._push_undo("zoom")
        z = dict(self.zooms.get(key) or self._zoom_default())
        z["cx"], z["cy"] = float(cx), float(cy)
        if side_px:
            z["side_um"] = max(float(side_px) * self.px_um, self.px_um * 4)
        self.zooms[key] = z
        self._zoom_changed("pick")
        self.status("Zoom panel set \u2013 framed in the merge; drag the frame to move it, the "
                    "size is on the right (Zoom)", "ok", 6000)

    def _on_zoom_toggle(self, on):
        if not self.cur or getattr(self, "_zoom_sync", False):
            return
        key = self._akey(*self.cur)
        if bool(on) == bool(self.zooms.get(key)):
            return
        self._push_undo("zoom on" if on else "zoom off")
        if on:
            self.zooms[key] = self._zoom_default()
        else:
            self.zooms.pop(key, None)
        self._zoom_changed("toggle")

    def _set_zoom(self, k, v):
        if not self.cur or getattr(self, "_zoom_sync", False) or v is None:
            return
        key = self._akey(*self.cur)
        z = self.zooms.get(key)
        if not z or z.get(k) == v:
            return
        self._push_undo("zoom")
        self.zooms[key] = dict(z, **{k: v})
        self._zoom_changed(k)

    def _sync_zoom_widgets(self):
        if not hasattr(self, "ck_zoom"):
            return
        z = self.zooms.get(self._akey(*self.cur)) if self.cur else None
        self._zoom_sync = True
        try:
            self.ck_zoom.setChecked(bool(z))
            for w in (self.sp_zoom, self.cb_zoom_col, self.cb_zoom_box):
                w.setEnabled(bool(z))
            if z:
                self.sp_zoom.setValue(float(z.get("side_um", 1)))
                self.cb_zoom_col.setCurrentIndex(max(0, self.cb_zoom_col.findData(
                    z.get("color", "white"))))
                self.cb_zoom_box.setCurrentIndex(max(0, self.cb_zoom_box.findData(
                    z.get("box", "merge"))))
        finally:
            self._zoom_sync = False

    def clear_annots(self):
        if not self.cur:
            return
        key = self._akey(*self.cur)
        if not self.annots.get(key):
            return
        self._push_undo("clear annotations")
        n = len(self.annots.pop(key))
        self._save()
        self._refresh_annots()
        self.status(f"{n} annotation{'s' if n != 1 else ''} deleted \u2013 Ctrl+Z restores "
                    "them", "warn", 6000)

    def _refresh_annots(self):
        if self.cur:
            self.preview.set_annots(self.annots.get(self._akey(*self.cur), []),
                                    keep_selection=False, roi=self.preview.roi)
        self._update_annot_info()

    # ================================================================== PDF
    def _pdf_entries(self):
        """PDF entries (panels with section headings in between) and the number of
        skipped panels (excluded / missing images)."""
        entries, pending, n_skipped = [], None, 0
        for kind, obj in self._display_order():
            if kind == "sec":
                pending = obj["title"]
                continue
            if (obj["file"], obj["series"]) in self.excluded or not os.path.exists(obj["file"]):
                n_skipped += 1
                continue
            if pending is not None:
                entries.append({"_section": pending})
                pending = None
            sp = dict(obj, title_color=self.title_color)
            sp["scalebar"] = self.sb_of(obj)              # 'Scale bar for' each / section / all
            sp["annots"] = [dict(a) for a in self.annots.get(self._akey(obj["file"],
                                                                         obj["series"]), [])]
            z = self.zooms.get(self._akey(obj["file"], obj["series"]))
            sp["zoom"] = dict(z) if z else None
            prof = self._profile(len(sp["names"]))       # its channel set: shown panels
            if prof is not None:
                sp["single"] = list(prof["show_single"])
            sp["names"], sp["comp_title"] = self.labels_of(sp["file"], self._base_names_of(sp),
                                                           sp.get("section"))
            sec = self._sec_by_uid(obj.get("section"))
            sp["_section_title"] = sec["title"] if sec else ""
            entries.append(sp)
        return entries, n_skipped

    def pdf_preview(self):
        entries, _ = self._pdf_entries()
        if not any("_section" not in e for e in entries):
            self.status("No panels yet \u2014 press Enter to add the current image", "err")
            return
        from .preview import LayoutPreview
        o = self.pdf_opts
        dlg = LayoutPreview(self, entries, o, (o.get("title") or "").strip(), self.sb_all, self.cache)
        dlg.show()
        self._preview_dlg = dlg

    # ================================================================== deconvolution
    def open_deconvolution(self, selection=None):
        from . import deconv as D
        from .decon_dialog import SETTINGS_KEY, DeconDialog, DeconRunner
        if getattr(self, "_decon_runner", None) is not None:
            self.status("A deconvolution is already running", "warn")
            return
        v = self._current_view()
        if selection:
            cur = tuple(selection[0])
        elif v is not None:
            cur = (v[0], v[1])
        else:
            self.status("Open an image first", "warn")
            return
        n = self._n_of(*cur)
        if not n:
            self.status("The image has not been read yet", "warn")
            return
        if D.is_deconvolved(cur[0]):
            self.status(f"{Path(cur[0]).name} is already a deconvolution result", "warn", 8000)
            return
        same = [it for it in self.all_items if self._n_of(*it) == n
                and not D.is_deconvolved(it[0])]
        if selection is None:
            selection = self._items_of_nodes([d for d in self.explorer.tree.selected_data() if d])
        selected = [it for it in selection if self._n_of(*it) == n and it in same]
        names = None
        if self.mode == FIGURE and self.cur == cur:
            names = self.labels()
        elif self.mode != FIGURE and n == self.main_n:
            names = self.main_names()
        try:
            stored = json.loads(settings().value(SETTINGS_KEY, "") or "{}")
        except Exception:
            stored = {}
        dlg = DeconDialog(self, cur, selected, same, stored, names)
        ok = dlg.exec() == QtWidgets.QDialog.Accepted
        settings().setValue(SETTINGS_KEY, json.dumps(dlg.settings_dict()))
        if not ok:
            return
        items = [tuple(it) for it in dlg.selection()]
        if not items:
            return
        out_root = Path(dlg.ed_out.text().strip() or dlg.default_out())
        prm = dlg.params()
        tag = f"_decon_{prm.algorithm.upper()}{prm.iterations}"
        jobs = []
        for path, p in items:
            root = self.ws.root_of.get(path)
            sub = Path()
            if root:
                try:
                    sub = Path(path).parent.relative_to(root)
                except ValueError:
                    sub = Path()
            stem = Path(path).stem
            stem = stem[:-4] if stem.lower().endswith(".ome") else stem
            n_ser = len(self.ws.series_infos(path) or [1])
            name = f"{stem}{f'_S{p + 1:03d}' if n_ser > 1 else ''}{tag}.ome.tif"
            jobs.append((path, p, str(out_root / sub / name)))
        job = D.DeconJob(jobs, dlg.optics(), prm, dlg.table(), dlg.ck_meta.isChecked(),
                         str(out_root), APP_VERSION)
        job.add_to_project = dlg.ck_add.isChecked()
        self._decon_runner = DeconRunner(self, job, self._decon_done)
        self._decon_runner.start()

    def _decon_done(self, job):
        self._decon_runner = None
        out_root = Path(job.out_dir)
        report = None
        if job.results:
            out_root.mkdir(parents=True, exist_ok=True)
            report = out_root / f"Deconvolution_report_{datetime.now():%Y%m%d_%H%M%S}.txt"
            try:
                job.report(str(report))
            except Exception as e:
                traceback.print_exc()
                self.status(f"Could not write the report: {e}", "err", 0)
        outs = [rec["output"] for rec in job.results]
        if outs and getattr(job, "add_to_project", True):
            for rec in job.results:
                src = rec["file"]
                self.cls.samples[str(Path(rec["output"]).resolve())] = self.cls.sample_of(src)
            self.ws.add_files(outs)
            self._save()
        n_ok, n_err = len(job.results), len(job.errors)
        cancelled = job.cancel.is_set()
        msg = (f"Deconvolution {'cancelled' if cancelled else 'finished'}: {n_ok} image"
               f"{'s' if n_ok != 1 else ''}" + (f", {n_err} not processed" if n_err else ""))
        self.status(msg, "warn" if (n_err or cancelled) else "ok", 0)
        if getattr(self, "_testing", False):
            return
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("Deconvolution")
        box.setIcon(QtWidgets.QMessageBox.Warning if n_err else QtWidgets.QMessageBox.Information)
        text = msg + "."
        if report is not None:
            text += (f"\n\nResults, PSFs and a report with all parameters and a methods text "
                     f"for publications are in\n{out_root}")
        if job.errors:
            text += "\n\n" + "\n".join(job.errors[:10])
        box.setText(text)
        b_rep = box.addButton("Open report", QtWidgets.QMessageBox.AcceptRole) if report else None
        b_dir = box.addButton("Open folder", QtWidgets.QMessageBox.ActionRole) if report else None
        box.addButton(QtWidgets.QMessageBox.Close)
        box.exec()
        if b_rep is not None and box.clickedButton() is b_rep:
            open_path(report)
        elif b_dir is not None and box.clickedButton() is b_dir:
            open_path(out_root)

    def open_tables(self, source=None):
        """Table viewer (one window). source: 'live:analyze', 'live:cls_images',
        'live:cls_summary' or a CSV path."""
        from .tables import TableViewer
        if source and not source.startswith("live:"):
            source = str(Path(source))
        tv = getattr(self, "_tables", None)
        if tv is None:
            tv = self._tables = TableViewer(self, source)
        else:
            tv.refresh_sources(source)
        if tv.isMinimized():
            tv.showNormal()
        tv.show()
        tv.raise_()
        tv.activateWindow()
        return tv

    def tables_changed(self):
        tv = getattr(self, "_tables", None)
        if tv is not None:
            tv.live_changed()

    def open_3d(self):
        v = self._current_view()
        if v is None:
            return
        path, p = v[0], v[1]
        infos = self.ws.series_infos(path) or []
        if p < len(infos) and infos[p].n_z < 2:
            self.status("This image has only one Z plane \u2013 the 3D view needs a Z-stack",
                        "warn", 8000)
        from .view3d import Volume3DWindow
        if self.mode == FIGURE:
            names, colors = self.names(), self._colors()
        else:
            names, colors = self.main_names(), self.main_colors()
        crops = self._crops_for_3d(path, p)
        region = crops.get("figure") if self.mode == FIGURE else \
            crops.get("analyze") if self.mode == ANALYZE else None
        t = self.t if self.mode == FIGURE else getattr(self.ana, "t", 0) if self.mode == ANALYZE \
            else getattr(self.cls, "t", 0)
        w = Volume3DWindow(self, path, p, names, colors, v[2], crops=crops, region=region,
                           t=t)
        self._windows_3d.append(w)
        w.show()
        return w

    def open_sections(self):
        """Section view: XY with orthogonal XZ / YZ slices (sections.py)."""
        v = self._current_view()
        if v is None:
            return None
        path, p = v[0], v[1]
        infos = self.ws.series_infos(path) or []
        if p < len(infos) and infos[p].n_z < 2:
            self.status("This image has only one Z plane \u2013 the section view needs a "
                        "Z-stack", "warn", 8000)
            return None
        from .sections import SectionWindow
        if self.mode == FIGURE:
            names, colors = self.names(), self._colors()
            ranges = list(self.disp) if self.disp and all(self.disp) else None
            t = self.t
        else:
            names, colors = self.main_names(), self.main_colors()
            ctl = self.ana if self.mode == ANALYZE else self.cls
            ranges = None
            if self.mode == ANALYZE and getattr(self.ana, "ranges", None):
                ranges = [tuple(r[:2]) for r in self.ana.ranges]
            t = getattr(ctl, "t", 0)
        crops = self._crops_for_3d(path, p)
        region = crops.get("figure") if self.mode == FIGURE else \
            crops.get("analyze") if self.mode == ANALYZE else None
        w = SectionWindow(self, path, p, names, colors, ranges, z=v[2], t=t, region=region)
        self._windows_3d.append(w)
        w.show()
        return w

    def _crops_for_3d(self, path, p):
        """Crops of an image that the 3D view can show: {'figure': (x0, y0, x1, y1),
        'analyze': ...} in image pixels."""
        from .analyze import crop_of
        out = {}
        infos = self.ws.series_infos(path) or []
        info = infos[p] if p < len(infos) else None
        if info is None:
            return out
        if self.roi_on:
            px = info.px_um if info.calibrated else self.px_um
            x0, x1, y0, y1 = roi_to_box({"cx": self.roi_cx, "cy": self.roi_cy,
                                         "side_um": self.side_um}, px, info.w, info.h)
            if x1 - x0 >= 2 and y1 - y0 >= 2:
                out["figure"] = (x0, y0, x1, y1)
        try:
            rois = self.ana.rois.get(key_of(path, p), [])
            c = crop_of(rois, info.h, info.w)
            if c:
                out["analyze"] = c
        except Exception:
            traceback.print_exc()
        return out

    def export_pdf(self):
        if self._pdf_running:
            return
        entries, n_skipped = self._pdf_entries()
        specs = [e for e in entries if "_section" not in e]
        if not specs:
            self.status("No panels yet — press Enter to add the current image", "err")
            return
        conflicts = self._label_conflicts()
        if conflicts and not getattr(self, "_testing", False):
            first = next(iter(conflicts))
            lines = [f"\u2022 {self._sec_by_uid(u)['title']}: " + "; ".join(m)
                     for u, m in conflicts.items()]
            box = QtWidgets.QMessageBox(self)
            box.setIcon(QtWidgets.QMessageBox.Warning)
            box.setWindowTitle("Export PDF")
            box.setText("Within these sections, rows would be labelled differently:\n\n"
                        + "\n".join(lines[:8]))
            b_fix = box.addButton("Set section labels\u2026", QtWidgets.QMessageBox.AcceptRole)
            b_go = box.addButton("Export anyway", QtWidgets.QMessageBox.DestructiveRole)
            box.addButton(QtWidgets.QMessageBox.Cancel)
            box.setDefaultButton(b_fix)
            box.exec()
            if box.clickedButton() is b_fix:
                self.edit_section_labels(first)
                return
            if box.clickedButton() is not b_go:
                return
        if not self.out_dir and not self._ensure_output(specs[0]["file"]):
            return
        o = self.pdf_opts
        title = (o.get("title") or "").strip()
        out = pdf_out_path(self.out_path("figures"), title or (
            self._figure_name() if len(self.figures) > 1 else ""))
        self._pdf_running = True
        self._pdf_skipped = n_skipped
        self._pdf_n = len(specs)
        self.A["export"].setEnabled(False)
        self.b_pdf_side.setEnabled(False)
        self.pbar.setRange(0, 0)
        self.pbar.setVisible(True)
        self.status(f"Exporting PDF with {len(specs)} panels …", "info", 0)
        sb_all = self.sb_all
        crops = out.parent / f"{out.stem}_crops" if o["crops"] else None
        self._pdf_crops = crops
        workers = getattr(self.args, "workers", 2) or 2

        def job():
            try:
                build_pdf(entries, self.pool, out, rows_per_page=int(o["rows"] or 0),
                          landscape=bool(o["landscape"]), smooth=bool(o["smooth"]),
                          sb_all=sb_all, workers=workers, crops_dir=crops,
                          progress=lambda a, b: self.sig_pdf_progress.emit(a, b),
                          cache=self.cache, title=title, min_dpi=int(o.get("dpi", 0) or 0),
                          section_new_page=bool(o.get("section_page")),
                          align=o.get("align", "auto"))
                self.sig_pdf_done.emit(str(out), "")
            except Exception as e:
                traceback.print_exc()
                self.sig_pdf_done.emit("", str(e))
        threading.Thread(target=job, daemon=True, name="pdf").start()

    def _pdf_progress(self, page, total):
        self.pbar.setRange(0, total)
        self.pbar.setValue(page)
        self.pbar.setFormat(f"PDF page {page}/{total}")

    def _pdf_done(self, out, err):
        self._pdf_running = False
        self._apply_mode_actions()
        self.b_pdf_side.setEnabled(bool(self.specs))
        self.pbar.setVisible(False)
        if err:
            self.status(f"PDF export failed: {err}", "err", 0)
            QtWidgets.QMessageBox.warning(self, "PDF export failed", str(err))
            return
        self._last_pdf = Path(out)
        self.A["open_pdf"].setEnabled(True)
        extra = f", {self._pdf_skipped} panel(s) of excluded/missing images skipped" \
            if self._pdf_skipped else ""
        if self._pdf_crops and Path(self._pdf_crops).exists():
            extra += f"; TIFFs in '{Path(self._pdf_crops).name}'"
        self.status(f"PDF saved: {self._last_pdf.name}  ({self._pdf_n} panels{extra})", "ok", 0)

    def _side_export_buttons(self):
        on = bool(self.specs)
        for b in (getattr(self, "b_pptx_side", None), getattr(self, "b_layout_side", None)):
            if b is not None:
                b.setEnabled(on)

    def export_pptx(self, path=None, opts=None):
        """The figure as PowerPoint (same layout as the PDF; pptx_export). path / opts are
        given by tests; otherwise an options dialog and a 'Save as' dialog ask."""
        if self._pdf_running:
            return
        entries, n_skipped = self._pdf_entries()
        specs = [e for e in entries if "_section" not in e]
        if not specs:
            self.status("No panels yet \u2014 press Enter to add the current image", "err")
            return
        try:
            stored = json.loads(settings().value("pptx/options", "") or "{}")
        except Exception:
            stored = {}
        if opts is None:
            from .layout import pptx_options_dialog
            opts = pptx_options_dialog(self, stored=stored)
            if opts is None:
                return
            settings().setValue("pptx/options", json.dumps(opts))
        o = self.pdf_opts
        title = (o.get("title") or "").strip()
        if path is None:
            if not self.out_dir and not self._ensure_output(specs[0]["file"]):
                return
            sug = pdf_out_path(self.out_path("figures"), title or (self._figure_name()
                                                       if len(self.figures) > 1 else ""))
            path, _f = QtWidgets.QFileDialog.getSaveFileName(
                self, "Export PowerPoint", str(sug.with_suffix(".pptx")),
                "PowerPoint (*.pptx)")
            if not path:
                return
        if not str(path).lower().endswith(".pptx"):
            path = str(path) + ".pptx"
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        self._pdf_running = True
        self._pdf_skipped = n_skipped
        self._pdf_n = len(specs)
        self.A["export"].setEnabled(False)
        self.A["export_pptx"].setEnabled(False)
        self.b_pdf_side.setEnabled(False)
        self.pbar.setRange(0, 0)
        self.pbar.setVisible(True)
        self.status(f"Exporting PowerPoint with {len(specs)} rows \u2026", "info", 0)
        sb_all = self.sb_all

        def job():
            from .pptx_export import build_pptx
            try:
                build_pptx(entries, self.pool, out, slide_format=opts.get("slide_format", "16:9"),
                           per_panel=bool(opts.get("per_panel")), burn=bool(opts.get("burn")),
                           notes=bool(opts.get("notes", True)),
                           progress=lambda a, b: self.sig_pdf_progress.emit(a, b),
                           rows_per_page=int(o["rows"] or 0), landscape=bool(o["landscape"]),
                           smooth=bool(o["smooth"]), sb_all=sb_all, workers=2,
                           cache=self.cache, title=title,
                           section_new_page=bool(o.get("section_page")),
                           align=o.get("align", "auto"))
                self.sig_pptx_done.emit(str(out), "")
            except Exception as e:
                traceback.print_exc()
                self.sig_pptx_done.emit("", str(e))
        if getattr(self, "_testing", False) and opts.get("sync"):
            job()
        else:
            threading.Thread(target=job, daemon=True, name="pptx").start()

    def _pptx_done(self, out, err):
        self._pdf_running = False
        self._apply_mode_actions()
        self.b_pdf_side.setEnabled(bool(self.specs))
        self.pbar.setVisible(False)
        if err:
            self.status(f"PowerPoint export failed: {err}", "err", 0)
            if not getattr(self, "_testing", False):
                QtWidgets.QMessageBox.warning(self, "PowerPoint export failed", str(err))
            return
        self._last_pptx = Path(out)
        extra = f", {self._pdf_skipped} panel(s) of excluded/missing images skipped" \
            if self._pdf_skipped else ""
        self.status(f"PowerPoint saved: {Path(out).name}  ({self._pdf_n} rows{extra})", "ok", 0)

    def open_layout(self):
        """Layout editor of the current figure (one window per figure)."""
        if not self.specs:
            self.status("No panels yet \u2014 press Enter to add the current image", "err")
            return None
        from .layout import LayoutEditor
        self._store_figure()
        uid = self.figures[self.fig_cur].get("uid")
        eds = getattr(self, "_layout_eds", None)
        if eds is None:
            eds = self._layout_eds = {}
        ed = eds.get(uid)
        try:
            if ed is not None and ed.isVisible():
                ed.reload_panels()
                ed.raise_()
                ed.activateWindow()
                return ed
        except RuntimeError:        # window was deleted
            pass
        ed = LayoutEditor(self, uid)
        ed.setWindowTitle(f"Layout Editor \u2013 {self._figure_name()}")
        eds[uid] = ed
        ed.show()
        return ed

    def open_last_pdf(self):
        if self._last_pdf and self._last_pdf.exists():
            open_path(self._last_pdf)
        else:
            self.status("No PDF exported in this session yet", "warn")

    # ================================================================== TIFF export
    def _current_view(self):
        """(path, series, z, mip, zmin, zmax) of the image shown in the current mode."""
        if self.mode == CLASSIFY:
            k = self.cls.current_key()
            if not k:
                return None
            path, p = split_key(k)
            d = self.cls.data
            n_z = d["n_z"] if d else 1
            z = self.cls.z if self.cls.z is not None else n_z // 2
            return path, p, z, bool(self.cls.mip and n_z > 1), 0, n_z - 1
        if self.mode == ANALYZE and self.ana.key:
            path, p = self.ana.key
            res = self.ana.res
            n_z = res["info"].n_z if res else 1
            return path, p, self.ana.z, self.ana.source == "mip" and n_z > 1, 0, n_z - 1
        if not self.cur:
            return None
        return (self.cur[0], self.cur[1], self.z, self.z_mode == "mip", self.zmin, self.zmax)

    def _export_dir(self, dest, path, custom):
        if dest == "source":
            p = Path(path)
            stem = p.stem[:-4] if p.stem.lower().endswith(".ome") else p.stem
            return p.parent / f"{stem}_Export"
        if dest == "custom" and custom:
            return Path(custom)
        base = self.out_path("exports") or default_output_dir(path)
        return base / "TIFF_Export"

    def _display_tuple(self, n=None):
        """(contrast ranges, colors) of the channel set with n channels (default: active)."""
        prof = self._profile(n or self.n_ch)
        if not prof or any(d is None for d in prof["disp"]):
            return None
        return (list(prof["disp"]), [COLOR_CYCLE[i][1] for i in prof["color_idx"]])

    def quick_export(self, crop):
        v = self._current_view()
        if v is None:
            return
        path, p, z, mip, zmin, zmax = v
        if crop and not self.roi_on:
            self.status("No crop set — click the image (Figure mode) to set one", "warn")
            return
        spec = ExportSpec("mip" if mip else "plane", z=z, zmin=zmin, zmax=zmax,
                          roi={"cx": self.roi_cx, "cy": self.roi_cy, "side_um": self.side_um}
                          if crop else None,
                          display=self._display_tuple(self._n_of(path, p))
                          if self.export_settings.get("display") else None,
                          t=int(self.t) if (path, p) == tuple(self.cur or ()) else 0)
        out = self._export_dir(self.export_settings.get("dest", "project"), path,
                               self.export_settings.get("custom_dir"))
        self._run_export([(path, p, spec, out)])

    def export_tiff_dialog(self, selection=None):
        if not self.items:
            return
        if selection is None:
            selection = self._items_of_nodes([n for n in self.explorer.tree.selected_data() if n])
        v = self._current_view()
        crop_text = (f"{self.side_um:g} µm square at the same position in every image"
                     if self.roi_on else "")
        dlg = ExportDialog(self, 1 if v else 0, len(selection), len(self.all_items), self.roi_on,
                           crop_text, self.out_path("exports", create=False),
                           self.export_settings)
        if selection and len(selection) > 1:
            dlg.rb_sel.setChecked(True)
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        st = dlg.result_settings()
        self.export_settings = st
        self._save()
        if st["source"] == "current" and v:
            images = [(v[0], v[1])]
        elif st["source"] == "selected":
            images = selection
        else:
            images = list(self.all_items)
        if st["skip_excluded"]:
            images = [it for it in images if it not in self.excluded]
        if not images:
            self.status("No images to export", "warn")
            return
        cur_z = v[2] if v else 0
        jobs = []
        for path, p in images:
            mode = st["mode"]
            if mode == "plane":
                z = cur_z if st["plane"] == "current" else -1 if st["plane"] == "middle" \
                    else st["pnum"] - 1
                spec = ExportSpec("plane", z=z)
            else:
                zmin, zmax = (st["z0"] - 1, st["z1"] - 1) if st["zsub"] else (0, -1)
                spec = ExportSpec(mode, zmin=zmin, zmax=zmax)
            if st["crop"] and self.roi_on:
                spec.roi = {"cx": self.roi_cx, "cy": self.roi_cy, "side_um": self.side_um}
            if st["display"]:
                spec.display = self._display_tuple(self._n_of(path, p))
            jobs.append((path, p, spec, self._export_dir(st["dest"], path, st["custom_dir"])))
        self._run_export(jobs)

    def _run_export(self, jobs):
        if self._export is not None:
            self.status("An export is already running", "warn")
            return
        pool = ReaderPool(max_open=4)          # separate readers: no interference with viewing
        self._export_pool = pool
        self._export = BatchExport(pool.get, jobs,
                                   on_progress=lambda a, b, n: self.sig_exp_progress.emit(a, b, n),
                                   on_done=lambda be: self.sig_exp_done.emit(be))
        self._exp_dlg = None
        if len(jobs) > 1:
            dlg = QtWidgets.QProgressDialog("Exporting TIFF files …", "Cancel", 0, len(jobs), self)
            dlg.setWindowTitle("Export TIFF")
            dlg.setWindowModality(Qt.WindowModal)
            dlg.setMinimumDuration(300)
            dlg.canceled.connect(self._export.cancel.set)
            self._exp_dlg = dlg
        self.status(f"Exporting {len(jobs)} image(s) …", "info", 0)
        self._export.start()

    def _exp_progress(self, k, n, name):
        if self._exp_dlg is not None:
            self._exp_dlg.setValue(k)
            if name:
                self._exp_dlg.setLabelText(f"Exporting {k + 1}/{n}:  {name}")

    def _exp_done(self, be):
        if self._exp_dlg is not None:
            self._exp_dlg.setValue(self._exp_dlg.maximum())
            self._exp_dlg.close()
        self._export = None
        self._export_pool.close()
        files = be.written
        folder = Path(files[0]).parent if files else None
        if be.errors:
            QtWidgets.QMessageBox.warning(self, "Export TIFF",
                                          f"{len(files)} file(s) written, {len(be.errors)} error(s):\n\n"
                                          + "\n".join(be.errors[:12]))
        if files:
            what = files[0].name if len(files) == 1 else f"{len(files)} TIFF files"
            self.status(f"Exported {what} → {folder}", "ok", 0)
            self._last_export_dir = folder
        elif not be.errors:
            self.status("Export cancelled", "warn")

    # ================================================================== function search
    def open_palette(self):
        from .palette import CommandPalette
        if getattr(self, "_palette", None) is None:
            self._palette = CommandPalette(self)
        self._palette.open()

    def settings_value(self, key, default=None):
        return settings().value(key, default)

    def set_settings_value(self, key, value):
        settings().setValue(key, value)

    def palette_panels(self):
        return [(m, self.right_stack.widget(MODE_INDEX[m])) for m in (FIGURE, CLASSIFY, ANALYZE)]

    def _palette_mode(self, mode):
        if mode is not None and (mode != self.mode or self.planning):
            self.switch_mode(mode)

    def palette_run(self, act, mode, _tries=0):
        """Runs an action from the function search, switching to its mode first (Analyze
        actions wait until the image is loaded)."""
        self._palette_mode(mode)
        if self.planning and not act.isEnabled():      # an image function: leave the plan
            key = next((k for k, a in self.A.items() if a is act), None)
            if key in self._plan_locked:
                self.set_plan(False)
        if mode == ANALYZE and self.items and _tries < 150:
            a = self.ana
            if a.res is None or tuple(a.res["job"][:2]) != tuple(a.key or ()):
                QtCore.QTimer.singleShot(100, lambda: self.palette_run(act, mode, _tries + 1))
                return
        if not act.isEnabled():
            name = act.text().replace("&", "").replace("\u2026", "")
            why = "open images first" if not self.items else \
                "add panels first" if act is self.A.get("export") else "not possible right now"
            self.status(f"'{name}' is not available \u2013 {why}", "warn", 6000)
            return
        act.trigger()

    def palette_task(self, task, _tries=0):
        """Function search: opens the guided page of an analysis (Analyze mode)."""
        self._palette_mode(ANALYZE)
        if not self.right_stack.isVisible() and self.A["show_right"].isCheckable():
            self.A["show_right"].setChecked(True)
        self.ana.set_task(task)

    # ================================================================== memory / errors
    def free_memory(self, keep_current=True):
        """Drops cached image data (planes, reductions, loaded analysis images)."""
        import gc
        keep = self._src_key() if keep_current and self.cur else None
        self.cache.clear(keep)
        self.prefetcher.cancel()
        for d in (self.renderer._red, self.renderer._crops):
            d.clear()
        try:
            ld = self.ana.loader
            with ld._lock:
                cur = ld._want
                for k in [k for k in ld._cache if k != cur]:
                    ld._cache.pop(k, None)
        except Exception:
            pass
        try:
            self.cls.free_memory()
        except Exception:
            pass
        gc.collect()

    def _mem_check(self):
        """Watchdog: frees the caches before the computer runs out of memory (very large
        images) and notes it in the crash log."""
        import time as _t
        from . import crashlog
        from .sysutil import fmt_gb, mem_info, process_rss
        tot, av = mem_info()
        if not tot or av is None:
            return
        if av < max(0.9e9, 0.08 * tot):
            self.free_memory()
            tot2, av2 = mem_info()
            crashlog.note(f"low memory: free {fmt_gb(av)} -> {fmt_gb(av2)} after freeing caches, "
                          f"DOMA uses {fmt_gb(process_rss())}")
            if _t.time() - self._mem_warned > 60:
                self._mem_warned = _t.time()
                self.status(f"Memory is getting low ({fmt_gb(av2)} free) – DOMA freed its image "
                            "caches. With very large images: work on a crop, close other "
                            "programs.", "warn", 15000)

    def _on_error(self, text, memory):
        if memory:
            self.free_memory()
            self.status("Not enough memory for this step – DOMA freed its caches and keeps "
                        "running. Use a crop (F) for very large images or close other "
                        "programs.", "err", 0)
        else:
            self.status(f"Something went wrong ({text[:160]}) – DOMA keeps running; details "
                        "in Help › Error Log.", "err", 12000)

    def show_crash_notice(self, info):
        from . import crashlog
        rep = crashlog.previous_report()
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Warning)
        box.setWindowTitle("DOMA was closed unexpectedly")
        box.setText("DOMA was closed unexpectedly last time. Your project is saved "
                    "automatically, so nothing should be lost.<br><br>A report was written "
                    "(memory use and where it happened). If it happens again, please send it.")
        if rep:
            box.setDetailedText(rep)
        b_open = box.addButton("Open log folder", QtWidgets.QMessageBox.ActionRole)
        b_copy = box.addButton("Copy report", QtWidgets.QMessageBox.ActionRole)
        box.addButton(QtWidgets.QMessageBox.Close)
        box.exec()
        if box.clickedButton() is b_open:
            from .sysutil import open_path
            open_path(crashlog.log_dir())
        elif box.clickedButton() is b_copy:
            QtWidgets.QApplication.clipboard().setText(rep or info)

    def open_error_log(self):
        from . import crashlog
        from .sysutil import open_path
        d = crashlog.log_dir()
        d.mkdir(parents=True, exist_ok=True)
        open_path(d)

    def open_plato(self, files=None):
        """PLATO (IN Cell plate analysis), linked with the plate plan."""
        from .platolink import open_plato
        return open_plato(self, files)

    def open_slides(self):
        """Toolbar 'Slides': the global slide storage (Plates & Slides)."""
        self.set_plan(True)
        self.labbook.show_slides()

    def palette_plan(self, code):
        """Function search / menu: a page of 'Plates & Slides'."""
        self.set_plan(True)
        if code == "library":
            self.labbook.show_library()
        elif code == "new":
            self.labbook.new_entry()
        elif code in ("slides", "coverslips"):
            self.labbook.show_slides()
            if code == "coverslips":
                self.labbook.slides.new_coverslips()
        else:
            self.labbook.show_entry()
            self.plan_page.set_section(code)

    def palette_figure(self, i):
        self._palette_mode(FIGURE)
        self.switch_figure(i)

    def palette_section(self, mode, scroll, label):
        """Shows a settings section of the side panel and highlights its heading."""
        self._palette_mode(mode)
        if not self.right_stack.isVisible() and self.A["show_right"].isCheckable():
            self.A["show_right"].setChecked(True)

        def go():
            inner = scroll.widget()
            if inner is None:
                return
            y = label.mapTo(inner, QtCore.QPoint(0, 0)).y()
            scroll.verticalScrollBar().setValue(max(0, y - 8))
            old = label.styleSheet()
            label.setStyleSheet("background: rgba(255, 170, 70, 110); border-radius: 3px;")
            QtCore.QTimer.singleShot(1600, lambda: label.setStyleSheet(old))
        QtCore.QTimer.singleShot(60, go)

    # ================================================================== help
    def show_help(self):
        groups = [
            ("Explorer", [("Ctrl+Shift+O  /  Ctrl+O", "open folder / open files"),
                          ("Click a file or series", "open it"),
                          ("Del  (in the Explorer)", "remove the selection from the project"),
                          ("Right-click", "sample name, TIFF export, reveal in "
                                          + FILE_MANAGER),
                          ("F5", "scan the folders again")]),
            ("Figure mode", [("Click the image  /  drag the crop", "set / move the crop"),
                             ("Mouse wheel  /  ↑ ↓", "Z plane"),
                             ("Ctrl + mouse wheel", "zoom"),
                             ("1  /  Z  /  H or 0", "100 %  /  zoom to crop  /  whole image"),
                             ("←  /  →", "previous / next image"),
                             ("M  /  [  /  ]", "max projection / projection start / end"),
                             ("F  /  +  /  −", "crop on/off, larger, smaller"),
                             ("A  /  R", "auto contrast  /  reset slider range"),
                             ("X", "exclude image / include again"),
                             ("Enter  /  Shift+Enter", "add panel  /  add panel and next image"),
                             ("Ctrl+R  /  Del", "replace / delete the selected panel"),
                             ("Ctrl+Z  /  Ctrl+Y", "undo / redo changes of the figure list"),
                             ("Drag a section", "collapsed: moves with its panels; expanded: "
                                                "the heading splits the panels"),
                             ("Ctrl+E  or  P", "export PDF"),
                             ("Ctrl+Alt+L", "layout editor: arrange the panels freely, "
                                            "export PDF / PowerPoint / image"),
                             ("Q  /  Shift+Q", "copy the image (merge / channel of the large "
                                               "view, the crop) / all panels of the row to "
                                               "the clipboard; right-click: one channel"),
                             ("Scale bar for", "each panel / same for each section / same "
                                               "for all panels (one setting for the figure)"),
                             ("Figure \u22ef", "several figures (PDFs) per project: new, "
                                               "duplicate, rename, clear (all panels, "
                                               "optionally the sections), delete"),
                             ("Channel names", "'Names for' decides where a name is "
                                               "stored: section (all its rows), file, or all "
                                               "images; right-click a section or file \u203a "
                                               "Channel labels\u2026 for a table"),
                             ("Different channel counts", "images with 1, 2, 3 \u2026 channels "
                                                          "go into the same PDF; each channel set "
                                                          "keeps its own settings, PDF \u203a "
                                                          "Columns arranges the rows")]),
            ("Classify mode", [("→  or 1", "first category (e.g. positive)"),
                               ("←  or 2", "second category (e.g. negative)"),
                               ("3 … 9", "further categories"),
                               ("X  /  U", "exclude image  /  undo last label"),
                               ("PgUp  /  PgDown", "back / skip without labeling"),
                               ("Enter  /  Space", "next image – with 'Several categories "
                                                   "per image' the keys switch categories on "
                                                   "/ off, Enter goes on"),
                               ("Mouse wheel  /  ↑ ↓", "Z plane (signal switches to planes)"),
                               ("M  /  H", "max projection  /  show or hide names"),
                               ("Shift+M", "merge panel on / off (centred above the "
                                           "channels); Settings › Panels: automatic "
                                           "arrangement, one row or a 2- / 3-column grid"),
                               ("I", "display: color → gray → inverted gray "
                                     "→ inverted color (also Settings › Display "
                                     "and the arrow next to Display)"),
                               ("C  /  Enter  /  Esc", "write a comment  /  save it and go on "
                                                       "labelling  /  back to the image"),
                               ("Ctrl+E", "PDF report: images with label and comment, "
                                          "summary per sample"),
                               ("Settings \u203a Channels", "choose which channels are shown, "
                                                            "their colour, 'Plane' for brightfield, "
                                                            "and the merge panel")]),
            ("Analyze mode", [("1. Where to analyze (left)",
                               "choose one: Whole image, Crop (one square, F) or ROIs (shapes "
                               "you draw, R / E / G); a number per image \u2192 image or crop, "
                               "per cell \u2192 ROIs"),
                              ("Crop (F)", "like in Figure: click = centre of the square, drag "
                                           "it to move;  + / \u2212 size;  Z zoom to the crop"),
                              ("2. Analysis (right)", "click a tile, follow the numbered steps "
                                                      "(\u2039 Back / Next \u203a); the image "
                                                      "shows the result live"),
                              ("3. Results (below the image)", "'Add to results' writes a row; "
                                                               "'All images\u2026' runs the "
                                                               "whole project"),
                              ("K  /  C", "contact sites  /  colocalization of this image"),
                              ("Ctrl+M  /  Ctrl+Shift+M", "intensity  /  count objects"),
                              ("L  /  V", "line profile  /  move & zoom"),
                              ("Display", "drag the black / white lines in the histograms; "
                                          "double-click = auto for one channel; 'Noise:' = how "
                                          "much background the auto contrast removes "
                                          "(Auto Contrast Settings\u2026: algorithm and values)"),
                              ("V (Move)", "drag ROIs / the crop to move them; with a drawing "
                                           "tool you can draw inside other ROIs"),
                              ("Q  /  Shift+Q", "copy the image as shown (with overlay) / "
                                                "all channels + merge to the clipboard"),
                              ("Del  /  Esc", "delete the selected ROI or line (none selected: the "
                                              "last one)  /  stop drawing"),
                              ("\u2190  /  \u2192  /  wheel", "previous / next image  /  Z plane"),
                              ("M  /  A  /  H", "max projection  /  auto contrast  /  whole image")]),
            ("Plates & Slides", [("Ctrl+Shift+W", "plate plan, slide storage, staining library "
                                                  "– Ctrl+Shift+F / K / A: the image modes"),
                          ("Alt+1  /  Alt+2", "plates  /  stainings of the plate plan"),
                           ("Drag  /  row letter  /  column number", "select wells (Ctrl adds, "
                                                                     "Shift extends)"),
                           ("type + Enter  /  1–9", "assign a name / the n-th entry"),
                           ("Tab", "samples ↔ conditions"),
                           ("Del  /  X", "remove from the wells  /  exclude wells"),
                           ("Ctrl+C  /  Ctrl+V  /  Ctrl+Z", "copy / paste a block  /  undo")]),
            ("Help", [("Shift+F1", "interactive tour of the current mode"),
                      ("Ctrl+F1", "user guide (all modes, counting over time, plate plans)")]),
            ("Search", [("Ctrl+F  /  Ctrl+Shift+P", "search all functions, settings and "
                                                    "figures by name or keyword (also "
                                                    "German), Enter runs it")]),
            ("Project", [("Ctrl+S  /  Ctrl+Shift+S", "save  /  save as a .doma version"),
                         ("Help \u203a Check for Updates", "install a newer version")]),
            ("3D, tables and layout", [
                ("Ctrl+3", "3D view of the Z-stack (volume, orthogonal views, cut plane "
                           "in any orientation + section, crops, GIF)"),
                ("Ctrl+Shift+D", "tables: results, batch CSVs, classification – sort, "
                                 "filter, statistics, double-click opens the image"),
                ("Ctrl+Shift+L", "PDF layout preview")]),
            ("Deconvolution", [("Tools \u203a Deconvolution\u2026", "Richardson\u2013Lucy (+ total "
                                                                 "variation) with a Gibson\u2013Lanni "
                                                                 "or measured PSF; report with methods "
                                                                 "text"),
                               ("Right-click images", "Deconvolve\u2026 the selection")]),
            ("Export", [("Ctrl+T  /  Ctrl+Shift+T", "current plane / crop as raw TIFF"),
                        ("Ctrl+B", "batch export: projections, planes, stacks")])]
        html = ""
        for title, rows in groups:
            html += f"<h4 style='margin:8px 0 2px 0'>{title}</h4><table cellspacing=3>"
            html += "".join(f"<tr><td><b>{a}</b></td><td>&nbsp;&nbsp;{b}</td></tr>" for a, b in rows)
            html += "</table>"
        out = str(self.out_dir) if self.out_dir else "—"
        html += ("<p>Projects are saved automatically (figure_session.json in the output "
                 f"folder).<br>Output folder: <code>{out}</code></p>")
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("Keyboard shortcuts")
        box.setTextFormat(Qt.RichText)
        box.setText(keys(html))
        box.exec()

    def show_about(self):
        import matplotlib
        import PySide6
        versions = []
        for mod in ("nd2", "readlif", "czifile", "tifffile"):
            try:
                versions.append(f"{mod} {__import__(mod).__version__}")
            except Exception:
                pass
        from . import legal, updater
        repo = updater.github_repo()
        link = (f"<p>Source code and new versions: <a href='https://github.com/{repo}'>"
                f"github.com/{repo}</a></p>" if repo else "")
        return legal.show_about(
            self,
            f"<h2 style='margin-bottom:0'>{APP_NAME} {APP_VERSION}</h2><p><b>{APP_FULL_NAME}</b>"
            "</p><p>Publication-ready figure PDFs, cell classification, colocalization, "
            "intensity and object analysis, 3D views, the PLATO plate analysis, plate plans and a slide "
            "storage for Nikon ND2, Leica LIF, Zeiss CZI and TIFF microscopy files.</p>"
            "<p>Created by <b>Dominik Liebeck</b> \u00b7 free research software, provided "
            "without warranty (terms below). Licence: GNU GPL v3 or later.</p>"
            + link + f"<p style='color:gray'>Python {sys.version.split()[0]} · Qt {PySide6.__version__} "
            f"· matplotlib {matplotlib.__version__}<br>{' · '.join(versions)}</p>")

    # ================================================================== misc
    def eventFilter(self, obj, ev):
        if obj is self.preview and ev.type() == QtCore.QEvent.Resize:
            self._resize_timer.start()
        return super().eventFilter(obj, ev)

    def closeEvent(self, ev):
        pw = getattr(self, "_plato", None)
        if pw is not None:
            try:
                if not pw.maybe_save():
                    ev.ignore()            # PLATO: "save changes?" – cancelled
                    return
                pw.qs.setValue("autosave_clean", True)
            except (RuntimeError, AttributeError):
                pass
        self._save()
        self._lib_flush()
        try:
            self.labstore.sync_plan(self.plan)
            self.labstore.flush()
        except Exception:
            traceback.print_exc()
        st = settings()
        st.setValue("geometry", self.saveGeometry())
        for name in ("split_main", "split_left", "split_center"):
            st.setValue(f"ui3/{name}", getattr(self, name).saveState())
        # isHidden, not isVisible: in the lab book / PLATO the image page is not shown,
        # isVisible() is False there although the panels are switched on
        st.setValue("ui3/show_left", "false" if self.left_panel.isHidden() else "true")
        st.setValue("ui3/show_right", "false" if self.right_panel.isHidden() else "true")
        QtWidgets.QApplication.instance().removeEventFilter(self.key_filter)
        for w in list(self._windows_3d):
            w.close()
        if self._export is not None:
            self._export.cancel.set()
        self.prefetcher.shutdown()
        self.renderer.shutdown()
        self.pool.close()
        super().closeEvent(ev)


def _dot_icon(color):
    pm = QtGui.QPixmap(14, 14)
    pm.fill(Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setBrush(QtGui.QColor(color))
    p.setPen(Qt.NoPen)
    p.drawEllipse(3, 3, 8, 8)
    p.end()
    return QtGui.QIcon(pm)
