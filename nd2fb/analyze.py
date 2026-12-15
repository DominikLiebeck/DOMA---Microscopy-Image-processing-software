"""Analyze mode: masks, ROIs, colocalization, intensity measurements, object counting,
line profiles and batch analysis of all images of a project."""

import csv
import re
import threading
import traceback
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

from . import analysis as A
from . import analysis3d as A3
from . import counting as CNT
from . import analyze_ui as UI
from . import contacts as CT
from . import core as _core
from .core import COLOR_CYCLE, safe_name, save_tiff
from .icons import icon
from .widgets import CompactRow, CompactToolButton, PlaneSpin, PlayButton

ROI_COLORS = {"measure": (255, 214, 0), "background": (255, 150, 40), "line": (255, 110, 210)}
MASK_FILL = (0, 230, 255, 34)
MASK_EDGE = (0, 230, 255, 240)
AUTO_THR = [("costes", "Costes (auto)"), ("otsu", "Otsu per channel"), ("manual", "Manual")]
CT_REGIONS = [("image", "Whole image"), ("rois", "Inside ROIs (together)"),
              ("each_roi", "Each ROI separately")]
REGION_MODES = [("auto", "Automatic"),
                ("image", "Whole image / crop"), ("rois", "All ROIs together"),
                ("each_roi", "Each ROI separately")]
TASKS = [
    ("contacts", "Contact sites", "contacts",
     "Where two channels touch / overlap: area or volume, number of contact sites and % in "
     "contact \u2013 identical to the Fiji contact-site macros"),
    ("coloc", "Colocalization", "analyze",
     "Do two channels overlap? Pearson, Spearman, Manders M1 / M2 (Costes thresholds), overlap"),
    ("objects", "Objects", "objects",
     "Find and count the objects of one channel (like Analyze Particles): number, area, "
     "intensities"),
    ("measure", "Intensity", "measure",
     "Area, mean intensity and integrated density of every channel in the image / ROIs / mask"),
    ("rim", "Rim enrichment", "roi_ellipse",
     "Signal at the border of every object relative to a ring outside (e.g. at a membrane)"),
    ("profile", "Line profile", "roi_line", "Intensity of every channel along a line"),
    ("count", "Counting over time", "count",
     "Objects (e.g. cells) per well and time point – survival over time per sample "
     "and condition, optionally with a dead stain"),
]
CROP_PEN = (240, 240, 240)
TAB_RESULTS, TAB_SCATTER, TAB_PROFILE = 0, 1, 2
BG_MODES = [("none", "No background"), ("roi", "Background ROI"),
            ("percentile", "Lowest 1 % of the image"), ("manual", "Manual value")]
ANALYSIS_DIR = "Analysis"


def key_of(path, p):
    return f"{path}|{int(p)}"


# --------------------------------------------------------------------------
# data loading (background thread)
# --------------------------------------------------------------------------
class DataLoader(QtCore.QObject):
    done = Signal(object)

    def __init__(self, pool):
        super().__init__()
        self.pool = pool
        self._lock = threading.Lock()
        self._cache = OrderedDict()
        self._want = None
        self._busy = False

    def request(self, path, p, source, z, t=0):
        job = (path, p, source, z if source in ("plane",) else None, int(t or 0))
        with self._lock:
            cached = self._cache.get(job)
            self._want = job
            if cached is None and not self._busy:
                self._busy = True
                start = True
            else:
                start = False
        if cached is not None:
            self.done.emit(cached)
            return
        if start:
            threading.Thread(target=self._run, daemon=True, name="analyze-load").start()

    def _run(self):
        while True:
            with self._lock:
                job = self._want
                if job is None or job in self._cache:
                    self._busy = False
                    return
            try:
                res = load_data(self.pool, *job[:4], t=job[4])
            except Exception as e:
                traceback.print_exc()
                res = {"job": job, "error": str(e)}
            with self._lock:
                if "error" not in res:
                    self._cache[job] = res
                    # at most 3 images, and together not more than ~700 MB (large images)
                    while len(self._cache) > 3 or (len(self._cache) > 1 and sum(
                            getattr(v.get("data"), "nbytes", 0) for v in self._cache.values())
                            > 700e6):
                        self._cache.popitem(last=False)
                current = job == self._want
            if current:
                self.done.emit(res)


def load_data(pool, path, p, source, z, cancel=None, t=0):
    """Image data for analysis (time point t of a time-lapse). Returns {"data": (C, Y, X) or
    (C, Z, Y, X), "info", ...}."""
    r = pool.get(path)
    info = r.series(p)
    t = int(np.clip(t or 0, 0, max(1, info.n_t) - 1))
    if source == "plane":
        zz = info.n_z // 2 if z is None else int(np.clip(z, 0, info.n_z - 1))
        data = np.asarray(r.get_plane(p, zz, t))
    elif source == "stack":
        if info.plane_bytes * info.n_z > 3e9:
            raise MemoryError("this Z-stack is too large for a 3D analysis "
                              f"({info.plane_bytes * info.n_z / 1e9:.1f} GB)")
        planes = []
        for zz in range(info.n_z):
            if cancel is not None and cancel.is_set():
                return None
            planes.append(np.asarray(r.get_plane(p, zz, t)))
        data = np.stack(planes, axis=1)                   # (C, Z, Y, X)
    else:
        acc = None
        for zz in range(info.n_z):
            if cancel is not None and cancel.is_set():
                return None
            pl = np.asarray(r.get_plane(p, zz, t))
            if source == "mip":
                acc = pl.copy() if acc is None else np.maximum(acc, pl, out=acc)
            else:
                acc = pl.astype(np.float32) if acc is None else acc + pl
        data = acc / np.float32(max(info.n_z, 1)) if source == "avg" else acc
    return {"job": (path, p, source, z, t), "data": data, "info": info, "stem": r.stem,
            "n_series": r.n_series}


# --------------------------------------------------------------------------
# view
# --------------------------------------------------------------------------
class EllipseROI(pg.EllipseROI):
    """Ellipse without rotation (only scale handles)."""

    def __init__(self, pos, size, **kw):
        super().__init__(pos, size, **kw)
        for h in list(self.getHandles()):
            self.removeHandle(h)
        self.addScaleHandle([1, 1], [0, 0])
        self.addScaleHandle([0, 0], [1, 1])


class RectROI(pg.ROI):
    def __init__(self, pos, size, **kw):
        super().__init__(pos, size, **kw)
        self.addScaleHandle([1, 1], [0, 0])
        self.addScaleHandle([0, 0], [1, 1])


class AnaViewBox(pg.ViewBox):
    """Wheel = Z, Shift+wheel = time point, Ctrl+wheel = zoom, drag with a tool = draw a ROI."""
    sigZ = Signal(int)
    sigT = Signal(int)

    def __init__(self, ctrl):
        super().__init__(enableMenu=False, lockAspect=True, invertY=True)
        self.ctrl = ctrl
        self._acc = 0

    def wheelEvent(self, ev, axis=None):
        if ev.modifiers() & Qt.ControlModifier:
            super().wheelEvent(ev, axis)
            return
        ev.accept()
        self._acc += ev.delta()
        steps = int(self._acc / 120)
        if steps:
            self._acc -= steps * 120
            (self.sigT if ev.modifiers() & Qt.ShiftModifier else self.sigZ).emit(steps)

    def mouseDragEvent(self, ev, axis=None):
        tool = self.ctrl.tool
        if tool == "crop" and ev.button() == Qt.LeftButton:
            # like the Figure mode: drag the square to move it, drag elsewhere to pan
            if ev.isStart():
                p0 = self.mapSceneToView(ev.buttonDownScenePos())
                self._crop_drag = self.ctrl.crop_hit(p0.x(), p0.y())
            if getattr(self, "_crop_drag", False):
                ev.accept()
                self.ctrl.crop_drag(self.mapSceneToView(ev.buttonDownScenePos()),
                                    self.mapSceneToView(ev.scenePos()), ev.isFinish())
                if ev.isFinish():
                    self._crop_drag = False
                return
            super().mouseDragEvent(ev, axis)
            return
        if tool in ("rect", "ellipse", "line") and ev.button() == Qt.LeftButton:
            ev.accept()
            p = self.mapSceneToView(ev.scenePos())
            if ev.isStart():
                self.ctrl.draw_start(tool, self.mapSceneToView(ev.buttonDownScenePos()))
            self.ctrl.draw_move(p)
            if ev.isFinish():
                self.ctrl.draw_finish()
            return
        super().mouseDragEvent(ev, axis)

    def mouseClickEvent(self, ev):
        if ev.button() == Qt.RightButton and self.ctrl.tool != "poly":
            ev.accept()
            self.ctrl.win.copy_menu(ev.screenPos().toPoint())
            return
        if self.ctrl.tool == "crop" and ev.button() == Qt.LeftButton and not ev.double():
            ev.accept()
            self.ctrl.crop_click(self.mapSceneToView(ev.scenePos()))
            return
        if self.ctrl.tool == "poly" and ev.button() == Qt.LeftButton:
            ev.accept()
            self.ctrl.poly_click(self.mapSceneToView(ev.scenePos()), ev.double())
            return
        if ev.button() == Qt.LeftButton and ev.double():
            ev.accept()
            self.ctrl.reset_view()
            return
        super().mouseClickEvent(ev)


class AnalyzeView(QtWidgets.QWidget):
    def __init__(self, ctrl):
        super().__init__()
        self.ctrl = ctrl
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 6)
        lay.setSpacing(4)
        self.lbl_head = QtWidgets.QLabel()
        self.lbl_head.setTextFormat(Qt.RichText)
        self.lbl_head.setMinimumWidth(50)
        self.lbl_head.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        lay.addWidget(self.lbl_head)

        # tools (with names, so that everybody finds them)
        row_w = CompactRow()                    # texts drop on a narrow screen
        row = row_w.row
        row.setSpacing(2)
        self.tool_buttons = {}
        grp = QtWidgets.QButtonGroup(self)
        grp.setExclusive(True)
        for key, ic, text, tip in (
                ("pan", "pan", "Move", "Move / zoom the image (V)\nMouse wheel: Z plane, "
                                       "Ctrl + wheel: zoom, double-click: whole image"),
                ("crop", "crop", "Crop", "Crop (F) \u2013 like in the Figure mode: click the "
                                         "image to set the centre of the square, drag it to "
                                         "move it, + / \u2212 change the size.\nAll analyses "
                                         "then use only this part."),
                ("rect", "roi_rect", "Rectangle", "Rectangle ROI (R): drag on the image"),
                ("ellipse", "roi_ellipse", "Ellipse", "Ellipse ROI (E): drag on the image"),
                ("poly", "roi_poly", "Polygon", "Polygon ROI (G): click the corners, "
                                                "double-click to close"),
                ("line", "roi_line", "Line", "Line for an intensity profile (L)")):
            b = CompactToolButton()             # text drops when the window is narrow
            b.setObjectName("viewtool")
            b.setIcon(icon(ic))
            b.setText(text)
            b.setIconSize(QtCore.QSize(16, 16))
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _=False, k=key: ctrl.set_tool(k))
            grp.addButton(b)
            row.addWidget(b)
            self.tool_buttons[key] = b
        self.tool_buttons["pan"].setChecked(True)
        row.addStretch(1)
        self.tool_row = row
        lay.addWidget(row_w)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(4)
        self.cb_source = QtWidgets.QComboBox()
        for code, lab in A.SOURCES:
            self.cb_source.addItem(lab, code)
        self.cb_source.setToolTip("What is analyzed: one Z plane, a projection of all planes, or "
                                  "the whole Z-stack in 3D")
        self.cb_source.currentIndexChanged.connect(ctrl.on_source)
        row.addWidget(self.cb_source)
        self.z_slider = QtWidgets.QSlider(Qt.Horizontal)
        self.z_slider.setFocusPolicy(Qt.NoFocus)
        self.z_slider.setMinimumWidth(40)
        self.z_slider.valueChanged.connect(lambda v: ctrl.set_z(v - 1))
        self.sp_z = PlaneSpin("Z plane \u2013 type a number and press Enter")
        self.sp_z.valueChanged.connect(lambda v: ctrl.set_z(v - 1))
        self.sp_z.setPrefix("Z ")
        self.sp_z.setMinimumWidth(78)
        self.lbl_z = QtWidgets.QLabel()
        self.lbl_z.setMinimumWidth(30)
        self.play_z = PlayButton(lambda: ctrl.set_z((ctrl.z + 1) % max(1, ctrl.n_z())),
                                 "Play through the Z planes")
        row.addWidget(self.z_slider, 1)
        row.addWidget(self.sp_z)
        row.addWidget(self.lbl_z)
        row.addWidget(self.play_z)
        # time points of a time-lapse: browsed like Z (Shift + wheel, Shift + arrows)
        self.t_slider = QtWidgets.QSlider(Qt.Horizontal)
        self.t_slider.setFocusPolicy(Qt.NoFocus)
        self.t_slider.setMinimumWidth(40)
        self.t_slider.setToolTip("Time point of the time-lapse (Shift + mouse wheel, "
                                 "Shift + \u2190 / \u2192 or , / .) \u2013 every analysis uses "
                                 "the time point shown")
        self.t_slider.valueChanged.connect(lambda v: ctrl.set_time(v - 1))
        self.sp_t = PlaneSpin("Time point \u2013 type a number and press Enter")
        self.sp_t.valueChanged.connect(lambda v: ctrl.set_time(v - 1))
        self.sp_t.setPrefix("T ")
        self.sp_t.setMinimumWidth(78)
        self.lbl_t = QtWidgets.QLabel()
        self.lbl_t.setMinimumWidth(30)
        self.t_slider.setVisible(False)
        self.sp_t.setVisible(False)
        self.lbl_t.setVisible(False)
        self.play_t = PlayButton(lambda: ctrl.set_time((ctrl.t + 1) % max(1, ctrl.n_t())),
                                 "Play the time-lapse")
        self.play_t.setVisible(False)
        row.addWidget(self.t_slider, 1)
        row.addWidget(self.sp_t)
        row.addWidget(self.lbl_t)
        row.addWidget(self.play_t)
        self.lbl_busy = QtWidgets.QLabel("")
        self.lbl_busy.setObjectName("loading")
        row.addWidget(self.lbl_busy)
        self.lbl_legend = QtWidgets.QLabel("")
        self.lbl_legend.setObjectName("hint")
        self.lbl_legend.setTextFormat(Qt.RichText)
        self.lbl_legend.setMinimumWidth(10)
        self.lbl_legend.setToolTip("What the colours on the image mean (switch off with "
                                   "'Overlay')")
        row.addWidget(self.lbl_legend)
        self.ck_overlay = QtWidgets.QCheckBox("Overlay")
        self.ck_overlay.setChecked(True)
        self.ck_overlay.setToolTip("Show the result of the analysis on the image (masks, contact "
                                   "sites, colocalized pixels \u2026)")
        self.ck_overlay.toggled.connect(lambda v: ctrl._set_cfg("show_mask", bool(v),
                                                                  redraw=True))
        self.tool_row.addWidget(self.ck_overlay)
        b_fit = QtWidgets.QToolButton()
        b_fit.setIcon(icon("fit"))
        b_fit.setText("Fit")
        b_fit.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        b_fit.setObjectName("viewtool")
        b_fit.setToolTip("Show the whole image / the whole crop (H, or double-click the image)")
        b_fit.setFocusPolicy(Qt.NoFocus)
        b_fit.clicked.connect(lambda: ctrl.reset_view())
        self.tool_row.addWidget(b_fit)
        lay.addLayout(row)

        self.gview = pg.GraphicsView()
        self.gview.setBackground((18, 18, 20))
        self.vb = AnaViewBox(ctrl)
        self.gview.setCentralItem(self.vb)
        self.vb.disableAutoRange()
        self.img = pg.ImageItem()
        self.img_det = pg.ImageItem()           # full resolution of the visible area
        self.img_det.setZValue(1)
        self.img_det.setVisible(False)
        self.overlay = pg.ImageItem()
        self.ov_det = pg.ImageItem()
        self.ov_det.setZValue(3)
        self.ov_det.setVisible(False)
        self.overlay.setZValue(2)
        self.vb.addItem(self.img)
        self.vb.addItem(self.overlay)
        self.vb.addItem(self.img_det)
        self.vb.addItem(self.ov_det)
        self.poly_preview = pg.PlotCurveItem(pen=pg.mkPen(ROI_COLORS["measure"], width=1.5,
                                                          style=Qt.DashLine))
        self.poly_preview.setZValue(20)
        self.vb.addItem(self.poly_preview)
        # everything outside the crop is darkened
        self.crop_dim = QtWidgets.QGraphicsPathItem()
        self.crop_dim.setBrush(QtGui.QColor(0, 0, 0, 150))
        self.crop_dim.setPen(QtGui.QPen(Qt.NoPen))
        self.crop_dim.setZValue(4)
        self.crop_dim.setVisible(False)
        self.vb.addItem(self.crop_dim)

        # plots below the image
        self.tabs = QtWidgets.QTabWidget()
        # the widest results tab must not make the window wider than the screen
        self.tabs.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Expanding)
        self.tabs.setDocumentMode(True)
        self.scatter = pg.PlotWidget()
        self.scatter.setBackground((22, 22, 26))
        self.scatter_img = pg.ImageItem()
        self.scatter.addItem(self.scatter_img)
        self.scatter_img.setColorMap(pg.colormap.get("inferno"))
        self.thr_a_line = pg.InfiniteLine(angle=90, pen=pg.mkPen((110, 205, 140), width=1.2))
        self.thr_b_line = pg.InfiniteLine(angle=0, pen=pg.mkPen((110, 205, 140), width=1.2))
        self.fit_line = pg.PlotCurveItem(pen=pg.mkPen((255, 255, 255), width=1, style=Qt.DashLine))
        for it in (self.thr_a_line, self.thr_b_line, self.fit_line):
            self.scatter.addItem(it)
            it.setVisible(False)
        self.scatter.setMenuEnabled(False)
        self.profile = pg.PlotWidget()
        self.profile.setBackground((22, 22, 26))
        self.profile.setMenuEnabled(False)
        self.profile.addLegend(offset=(-10, 10))
        self.profile.setLabel("bottom", "Distance", units="µm")
        self.profile.setLabel("left", "Intensity")
        prof_box = QtWidgets.QWidget()
        pl = QtWidgets.QVBoxLayout(prof_box)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(2)
        prow = QtWidgets.QHBoxLayout()
        self.lbl_profile = QtWidgets.QLabel("Choose 'Line profile' and draw a line (L).")
        self.lbl_profile.setObjectName("hint")
        self.sp_width = QtWidgets.QSpinBox()
        self.sp_width.setRange(1, 50)
        self.sp_width.setValue(3)
        self.sp_width.setSuffix(" px wide")
        self.sp_width.setToolTip("The profile is averaged over this width perpendicular to the line")
        self.sp_width.valueChanged.connect(lambda *_: ctrl.update_profile())
        self.ck_norm = QtWidgets.QCheckBox("Normalize")
        self.ck_norm.setToolTip("Scale every channel to 0-1 (compare the shape of the profiles)")
        self.ck_norm.toggled.connect(lambda *_: ctrl.update_profile())
        b_csv = QtWidgets.QPushButton("Save CSV")
        b_csv.clicked.connect(ctrl.save_profile)
        self.b_rm_line = QtWidgets.QPushButton("✕ Remove line")
        self.b_rm_line.setToolTip("Removes the line from the image (Delete). All lines of this "
                                  "image: right-click › Remove all lines")
        self.b_rm_line.clicked.connect(lambda: ctrl.remove_lines(all_=False))
        self.b_rm_line.setContextMenuPolicy(Qt.CustomContextMenu)
        self.b_rm_line.customContextMenuRequested.connect(
            lambda pos: ctrl.remove_lines(all_=True))
        prow.addWidget(self.lbl_profile, 1)
        prow.addWidget(self.sp_width)
        prow.addWidget(self.ck_norm)
        prow.addWidget(b_csv)
        prow.addWidget(self.b_rm_line)
        pl.addLayout(prow)
        pl.addWidget(self.profile, 1)
        self.tabs.addTab(self.scatter, "Scatter plot")
        self.tabs.addTab(prof_box, "Line profile")
        self.split = QtWidgets.QSplitter(Qt.Vertical)
        self.split.addWidget(self.gview)
        self.split.addWidget(self.tabs)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 1)
        self.split.setHandleWidth(7)
        lay.addWidget(self.split, 1)


# --------------------------------------------------------------------------
# controller
# --------------------------------------------------------------------------
class AnalyzeController(QtCore.QObject):
    TASK_LIST = TASKS
    sig_batch_progress = Signal(int, int, str)
    sig_batch_done = Signal(object)
    sig_async = Signal(int, str, object)

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.key = None                 # (path, p)
        self.res = None                 # loaded data
        self.source = "plane"
        self.z = 0
        self.tool = "pan"
        self.rois = {}                  # key string -> [roi dicts]
        self.roi_items = []             # [(dict, pg item)]
        self._draw = None
        self._poly = []
        self.visible = []
        self.ranges = []
        self._last_ranges = []          # survives a new image (excluded channels)
        self.mask = None
        self.mask_thr = None
        self.labels = None
        self.coloc = None
        self.results = []               # rows of the results table
        self.cfg = {"rim_ch": 1, "rim_um": 0.6, "gap_um": 0.3, "ref_um": 1.5,
                    "mask_ch": 0, "method": "otsu", "value": 99.0, "smooth": 1.0,
                    "min_size": 20, "fill": True, "show_mask": True,
                    "ch_a": 0, "ch_b": 1, "thr": "costes", "thr_a": 0.0, "thr_b": 0.0,
                    "coloc_region": "image", "meas_region": "rois", "bg": "none",
                    "bg_value": 0.0, "obj_min": 20, "obj_max": 0, "obj_edges": False,
                    "obj_split": False, "obj_split_um": 1.0, "obj_shape": True,
                    "ct_a": 1, "ct_b": 2, "ct_ma": "Otsu", "ct_mb": "Otsu", "ct_roll": 0.0,
                    "ct_sigma": 1.0, "ct_min": 3, "ct_region": "image", "ct_show": True,
                    "ct_va": 0.0, "ct_vb": 0.0, "region": "auto", "coloc_mask": False,
                    "meas_mask": False, "task": None,
                    "crop_um": float(getattr(win, "side_um", 50.0) or 50.0)}
        self.cfg.update(CNT.DEFAULTS)
        self.t = 0                      # time point shown (time-lapse files)
        self.count_res = None           # live result of 'Counting over time'
        self._count_job = None
        self.loader = DataLoader(win.pool)
        self.loader.done.connect(self._on_loaded)
        self._mask_timer = QtCore.QTimer(self, singleShot=True, interval=150)
        self._mask_timer.timeout.connect(self.update_mask)
        self.sig_batch_progress.connect(self._batch_progress)
        self.sig_async.connect(self._on_async)
        self._gen = {}
        self._busy = {}
        self._after_mask = []
        self.rim = None                 # (rim mask, reference mask) shown after a rim analysis
        self.contacts = None            # {"a", "b", "kept"} masks shown after a contact analysis
        self.steps = {}                 # analysis -> current step of its page
        self.coloc_px = None            # colocalized pixels (shown after a colocalization)
        self.crop_item = None
        self._crop_drag0 = None
        self._crop_timer = QtCore.QTimer(self, singleShot=True, interval=250)
        self._crop_timer.timeout.connect(lambda: self._crop_changed())
        self.mask_editors = []
        self._pv_timer = QtCore.QTimer(self, singleShot=True, interval=300)
        self._pv_timer.timeout.connect(self.preview)
        self._det_timer = QtCore.QTimer(self, singleShot=True, interval=70)
        self._det_timer.timeout.connect(self._update_detail)
        self.sig_batch_done.connect(self._batch_done)
        self._batch = None
        self.view = AnalyzeView(self)
        self.view.vb.sigZ.connect(self.step_z)
        self.view.vb.sigT.connect(self.step_t)
        self.view.vb.sigRangeChanged.connect(lambda *a: self._det_timer.start())
        sc = QtGui.QShortcut(QtGui.QKeySequence(Qt.Key_Escape), self.view)
        sc.setContext(Qt.WidgetWithChildrenShortcut)
        sc.activated.connect(self._escape)
        self._build_settings()
        self._build_results()
        self._build_region()

    # ================================================================ persistence
    def to_dict(self):
        return {"cfg": self.cfg, "source": self.source, "rois": self.rois,
                "key": key_of(*self.key) if self.key else None}

    def from_dict(self, d):
        d = d or {}
        old = dict(d.get("cfg") or {})
        self.cfg.update(old)
        if old and "region" not in old:      # project of DOMA <= 3.8: one region per analysis
            self.cfg["region"] = "auto"
            self.cfg["coloc_mask"] = old.get("coloc_region") in ("mask", "rois_mask")
            self.cfg["meas_mask"] = old.get("meas_region") in ("mask", "rois_mask")
        if self.cfg.get("task") not in [t[0] for t in TASKS]:
            self.cfg["task"] = None
        self.source = d.get("source", "plane")
        self.rois = {k: list(v) for k, v in (d.get("rois") or {}).items()}
        self._resume = d.get("key")
        self.sync_widgets()

    def reset(self):
        self.key, self.res, self.mask, self.labels, self.coloc = None, None, None, None, None
        self.contacts, self.coloc_px, self.rim = None, None, None
        self.rois = {}
        self._clear_roi_items()
        self.view.img.clear()
        self.view.overlay.clear()
        self.view.crop_dim.setVisible(False)
        self.results = []
        self._refresh_table()

    def init_channels(self, names):
        n = len(names)
        self.cfg["mask_ch"] = min(self.cfg["mask_ch"], n - 1)
        self.cfg["ch_a"] = min(self.cfg["ch_a"], n - 1)
        self.cfg["ch_b"] = min(self.cfg["ch_b"], n - 1) if n > 1 else 0
        self.cfg["rim_ch"] = min(self.cfg.get("rim_ch", 1), n - 1)
        self.cfg["cnt_ch"] = min(int(self.cfg.get("cnt_ch", 0)), n - 1)
        self.cfg["cnt_dead_ch"] = min(int(self.cfg.get("cnt_dead_ch", 1)), n - 1)
        if self.cfg["ch_a"] == self.cfg["ch_b"] and n > 1:
            self.cfg["ch_b"] = (self.cfg["ch_a"] + 1) % n
        self.cfg["ct_a"] = min(int(self.cfg.get("ct_a", 1)), n - 1)
        self.cfg["ct_b"] = min(int(self.cfg.get("ct_b", 2)), n - 1)
        if self.cfg["ct_a"] == self.cfg["ct_b"] and n > 1:
            self.cfg["ct_b"] = (self.cfg["ct_a"] + 1) % n
        self.visible = [True] * n
        if self.res is not None and self._nch() != n:
            # another channel set: the loaded image does not fit any more (its analyses
            # would mix the new channel names with the old data) - until the next image
            self._pv_timer.stop()
            self._mask_timer.stop()
            self.res, self.mask, self.labels, self.coloc = None, None, None, None
            self.contacts, self.coloc_px, self.rim = None, None, None
            self.ranges = []
        self.sync_widgets()

    def _consistent(self):
        """The loaded image belongs to the channel set Analyze works on."""
        return self.res is not None and self._nch() == len(self.win.main_names() or
                                                            [None] * self._nch())

    # ================================================================ widgets
    def _build_settings(self):
        """Right panel: display adjustment, the analyses as tiles and the step-by-step page
        of the chosen analysis (Imaris-like guided workflow with live preview)."""
        s = QtWidgets.QWidget()
        s.setObjectName("rightpanel")
        rv = QtWidgets.QVBoxLayout(s)
        rv.setContentsMargins(8, 2, 10, 8)
        rv.setSpacing(4)

        # ---- display
        b_auto = QtWidgets.QToolButton()
        b_auto.setText("Auto")
        b_auto.setToolTip("Auto contrast (A)\nArrow: how much background noise is removed")
        b_auto.setFocusPolicy(Qt.NoFocus)
        b_auto.clicked.connect(lambda: self.auto_contrast())
        if getattr(self.win, "bg_menu", None) is not None:
            b_auto.setMenu(self.win.bg_menu)
            b_auto.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup)
        self.b_noise = QtWidgets.QToolButton()
        self.b_noise.setFocusPolicy(Qt.NoFocus)
        self.b_noise.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        if getattr(self.win, "bg_menu", None) is not None:
            self.b_noise.setMenu(self.win.bg_menu)
        self.update_noise_button()
        rv.addWidget(UI.section("Display", self.b_noise, b_auto))
        self.chan_box = QtWidgets.QWidget()
        self.chan_lay = QtWidgets.QVBoxLayout(self.chan_box)
        self.chan_lay.setContentsMargins(0, 0, 0, 0)
        self.chan_lay.setSpacing(3)
        self.chan_rows = []
        rv.addWidget(self.chan_box)

        # ---- analyses
        rv.addWidget(UI.section("Analysis"))
        self.tiles = UI.TaskTiles(TASKS)
        self.tiles.sigTask.connect(self.set_task)
        rv.addWidget(self.tiles)
        self.lbl_notask = UI.hint("<b>Choose what you want to analyze.</b> Each analysis guides "
                                  "you step by step and shows the result live on the image. "
                                  "<br>Tip: crop the image or draw ROIs first (left) to "
                                  "analyze only a part of it.")
        rv.addWidget(self.lbl_notask)
        self.page = {}
        for key, *_ in TASKS:
            w = getattr(self, f"_page_{key}")()
            w.sigStep.connect(lambda i, k=key: self._on_step(k, i))
            w.setVisible(False)
            self.page[key] = w
            rv.addWidget(w)
        rv.addStretch(1)
        self.settings = s

    # ---------------------------------------------------------------- pages
    def _grid(self):
        w = QtWidgets.QWidget()
        g = QtWidgets.QGridLayout(w)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(6)
        g.setVerticalSpacing(5)
        return w, g

    def _spin(self, key, lo, hi, dec, step, prefix="", suffix="", special=None, tip="",
              integer=False, **kw):
        sp = QtWidgets.QSpinBox() if integer else QtWidgets.QDoubleSpinBox()
        sp.setRange(lo, hi)
        if not integer:
            sp.setDecimals(dec)
            sp.setSingleStep(step)
        sp.setPrefix(prefix)
        sp.setSuffix(suffix)
        if special:
            sp.setSpecialValueText(special)
        sp.setToolTip(tip)
        sp.setKeyboardTracking(False)
        conv = int if integer else float
        sp.valueChanged.connect(lambda v: self._set_cfg(key, conv(v), **kw))
        return sp

    def _combo(self, items, key, tip="", **kw):
        cb = QtWidgets.QComboBox()
        for code, lab in items:
            cb.addItem(lab, code)
        cb.setToolTip(tip)
        cb.currentIndexChanged.connect(lambda *_: self._set_cfg(key, cb.currentData(), **kw))
        return cb

    def _btn(self, text, fn, tip="", primary=False, ic=None):
        b = QtWidgets.QPushButton(text)
        if ic:
            b.setIcon(icon(ic, 16))
        if primary:
            b.setObjectName("btn_pdf_side")
        b.setToolTip(tip)
        b.clicked.connect(fn)
        return b

    def _result_buttons(self, task, extra=()):
        w = QtWidgets.QWidget()
        g = QtWidgets.QGridLayout(w)
        g.setContentsMargins(0, 2, 0, 0)
        g.setSpacing(4)
        add = self._btn("Add to results", lambda: self.run_task(task, step=False),
                        "Write the numbers of this image into the results table below the "
                        "image", primary=True, ic="table")
        add.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        add.setMinimumHeight(30)
        g.addWidget(add, 0, 0, 1, 2)
        items = list(extra) + [self._btn("All images…", lambda: self.batch_dialog(task),
                                         "Run this analysis with these settings on every "
                                         "image of the project and save CSV files (per image "
                                         "and per sample)", ic="analyze")]
        for i, b in enumerate(items):
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            g.addWidget(b, 1 + i // 2, i % 2)
        return w

    def _channel_pair(self, ka, kb, la="A", lb="B"):
        w, g = self._grid()
        ca = UI.channel_combo()
        cb = UI.channel_combo()
        ca.currentIndexChanged.connect(lambda *_: self._set_cfg(ka, ca.currentData()))
        cb.currentIndexChanged.connect(lambda *_: self._set_cfg(kb, cb.currentData()))
        g.addWidget(QtWidgets.QLabel(la), 0, 0)
        g.addWidget(ca, 0, 1)
        g.addWidget(QtWidgets.QLabel(lb), 1, 0)
        g.addWidget(cb, 1, 1)
        g.setColumnStretch(1, 1)
        return w, ca, cb

    def _region_box(self, mask_key, mask_text):
        """'Where' step: the region (from the left panel) + optional mask."""
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(5)
        lbl = UI.hint("")
        v.addWidget(lbl)
        ck = QtWidgets.QCheckBox(mask_text)
        ck.toggled.connect(lambda val: self._set_cfg(mask_key, bool(val)))
        v.addWidget(ck)
        me = UI.MaskEditor(self, A.THRESHOLD_METHODS)
        self.mask_editors.append(me)
        v.addWidget(me)
        return w, lbl, ck, me

    def _page_contacts(self):
        ch, self.cb_ct_a, self.cb_ct_b = self._channel_pair("ct_a", "ct_b")
        pre, g = self._grid()
        self.sp_ct_roll = self._spin("ct_roll", 0, 500, 0, 1, "", " px", "off",
                                     "Removes uneven background (like Fiji's 'Subtract "
                                     "Background…'); radius larger than the structures")
        self.sp_ct_sigma = self._spin("ct_sigma", 0, 20, 1, 0.5, "", " px", "off",
                                      "Gaussian blur against noise (3D: z-sigma = sigma x "
                                      "pixel size / Z step)")
        g.addWidget(QtWidgets.QLabel("Background (rolling ball)"), 0, 0)
        g.addWidget(self.sp_ct_roll, 0, 1)
        g.addWidget(QtWidgets.QLabel("Smoothing (Gaussian σ)"), 1, 0)
        g.addWidget(self.sp_ct_sigma, 1, 1)
        g.setColumnStretch(1, 1)
        methods = CT.IJ_METHODS + [("Manual", "Manual value")]
        thr, g = self._grid()
        self.cb_ct_ma = self._combo(methods, "ct_ma", "Threshold method for channel A "
                                    "(identical to Fiji's setAutoThreshold)")
        self.cb_ct_mb = self._combo(methods, "ct_mb", "Threshold method for channel B")
        self.sp_ct_va = self._spin("ct_va", 0, 1e9, 1, 10, "≥ ", "")
        self.sp_ct_vb = self._spin("ct_vb", 0, 1e9, 1, 10, "≥ ", "")
        self.lbl_ct_a, self.lbl_ct_b = QtWidgets.QLabel("A"), QtWidgets.QLabel("B")
        g.addWidget(self.lbl_ct_a, 0, 0)
        g.addWidget(self.cb_ct_ma, 0, 1)
        g.addWidget(self.sp_ct_va, 0, 2)
        g.addWidget(self.lbl_ct_b, 1, 0)
        g.addWidget(self.cb_ct_mb, 1, 1)
        g.addWidget(self.sp_ct_vb, 1, 2)
        self.lbl_ct_thr = UI.hint("")
        g.addWidget(self.lbl_ct_thr, 2, 0, 1, 3)
        g.setColumnStretch(1, 1)
        size, g = self._grid()
        self.sp_ct_min = self._spin("ct_min", 0, 10 ** 7, 0, 1, "", " px", tip=(
            "Contact sites smaller than this are not counted (pixels in 2D, voxels in 3D; "
            "8- / 26-connected like 'Analyze Particles' / '3D Objects Counter')"), integer=True)
        self.lbl_ct_count = QtWidgets.QLabel("–")
        self.lbl_ct_count.setObjectName("bigvalue")
        g.addWidget(QtWidgets.QLabel("Minimum size"), 0, 0)
        g.addWidget(self.sp_ct_min, 0, 1)
        g.addWidget(QtWidgets.QLabel("Counted"), 1, 0)
        g.addWidget(self.lbl_ct_count, 1, 1)
        g.setColumnStretch(1, 1)
        res = QtWidgets.QWidget()
        rl = QtWidgets.QVBoxLayout(res)
        rl.setContentsMargins(0, 0, 0, 0)
        vg, self.ct_labels = UI.value_grid([
            ("n", "Contact sites", "Number of contact sites (after the minimum size)"),
            ("area", "Contact area", "Area (2D) or volume (3D) where both masks overlap"),
            ("pa", "% of A", "Fraction of channel A (area / volume) that is in contact"),
            ("pb", "% of B", "Fraction of channel B (area / volume) that is in contact")])
        rl.addWidget(vg)
        self.lbl_ct = UI.hint("–")
        self.lbl_ct.setTextInteractionFlags(Qt.TextSelectableByMouse)
        rl.addWidget(self.lbl_ct)
        rl.addWidget(self._result_buttons("contacts", [self._btn(
            "QC images", self.save_contact_qc, "Save <name>_contacts.tif and "
            "<name>_QC_overlay.tif (mask A, mask B, contacts) like the Fiji macro", ic="tiff")]))
        return UI.TaskPage("Contact sites", TASKS[0][3], [
            ("Channels", "<b>Which two channels?</b> E.g. the two organelles / proteins whose "
                         "contacts you want to find.", ch),
            ("Clean-up", "<b>Optional:</b> remove uneven background and noise before "
                         "thresholding. The image updates live.", pre),
            ("Threshold", "Each channel becomes a mask (outline in its colour). Choose the "
                          "method that outlines your structures best – <b>white</b> "
                          "= where both overlap (contacts).", thr),
            ("Size", "Ignore tiny overlaps (noise): <b>white</b> = counted, <b>orange</b> = "
                     "smaller than the minimum.", size),
            ("Results", "The numbers for this image. <b>Add to results</b> writes them into "
                        "the table below the image; <b>All images</b> runs the whole "
                        "project.", res)])

    def _page_coloc(self):
        ch, self.cb_a, self.cb_b = self._channel_pair("ch_a", "ch_b")
        where, self.lbl_where_coloc, self.ck_coloc_mask, self.me_coloc = self._region_box(
            "coloc_mask", "Only inside a mask (e.g. inside the cell)")
        thr, g = self._grid()
        self.cb_thr = self._combo(AUTO_THR, "thr", "Thresholds for Manders' coefficients and "
                                  "the colocalized pixels (Costes: automatic, recommended)")
        self.sp_ta = self._spin("thr_a", -1e9, 1e9, 1, 10, "A > ")
        self.sp_tb = self._spin("thr_b", -1e9, 1e9, 1, 10, "B > ")
        g.addWidget(self.cb_thr, 0, 0, 1, 2)
        g.addWidget(self.sp_ta, 1, 0)
        g.addWidget(self.sp_tb, 1, 1)
        res = QtWidgets.QWidget()
        rl = QtWidgets.QVBoxLayout(res)
        rl.setContentsMargins(0, 0, 0, 0)
        items = [("pearson", "Pearson r", "Correlation of the intensities of all pixels in the "
                  "region (-1 … 1)"),
                 ("manders_m1", "Manders M1", "Fraction of A (above its threshold) that "
                  "overlaps B above its threshold"),
                 ("spearman", "Spearman ρ", "Rank correlation (robust to non-linear "
                  "relations)"),
                 ("manders_m2", "Manders M2", "Fraction of B (above its threshold) that "
                  "overlaps A above its threshold"),
                 ("overlap", "Overlap k", "Manders' overlap coefficient"),
                 ("pearson_above", "r above thr", "Pearson's r of the pixels above both "
                  "thresholds")]
        grid_w, self.coloc_labels = UI.value_grid(items)
        rl.addWidget(grid_w)
        self.lbl_coloc = UI.hint("")
        rl.addWidget(self.lbl_coloc)
        rl.addWidget(self._result_buttons("coloc"))
        return UI.TaskPage("Colocalization", TASKS[1][3], [
            ("Channels", "<b>Which two channels?</b> A and B are compared pixel by pixel.", ch),
            ("Where", "The whole image, a crop or ROIs: chosen on the left under <i>Where "
                      "to analyze</i>. Here, optionally: only pixels inside a mask, e.g. "
                      "inside the cell.", where),
            ("Thresholds", "Pixels above both thresholds (shown <b>white</b> on the image) "
                           "count as colocalized. The <b>scatter plot</b> below the image "
                           "shows all pixels and the thresholds (green lines).", thr),
            ("Results", "Pearson r: does the intensity of A follow B? M1 / M2: which fraction "
                        "of A overlaps B and vice versa.", res)])

    def _page_objects(self):
        self.me_obj = UI.MaskEditor(self, A.THRESHOLD_METHODS, show_min=False)
        self.mask_editors.append(self.me_obj)
        obj, g = self._grid()
        self.sp_obj_min = self._spin("min_size", 0, 10 ** 7, 0, 1, "min ", " px",
                                     tip="Objects smaller than this are ignored (pixels; "
                                         "voxels in a Z-stack)",
                                     integer=True, mask=True)
        self.sp_obj_max = self._spin("obj_max", 0, 10 ** 9, 0, 1, "max ", " px",
                                     special="no max size",
                                     tip="Objects larger than this are ignored (pixels / "
                                         "voxels); 0 = no limit", integer=True)
        self.lbl_obj_count = QtWidgets.QLabel("–")
        self.lbl_obj_count.setObjectName("bigvalue")
        self.ck_obj_edges = QtWidgets.QCheckBox("Exclude objects on the edges")
        self.ck_obj_edges.setToolTip("Objects that touch the image border in X / Y are cut "
                                     "off – leave them out (as in Fiji)")
        self.ck_obj_edges.toggled.connect(lambda v: self._set_cfg("obj_edges", bool(v)))
        self.ck_obj_split = QtWidgets.QCheckBox("Split touching objects")
        self.ck_obj_split.setToolTip("Separates round objects that touch (distance map; in "
                                     "a Z-stack in 3D with the true voxel size)")
        self.ck_obj_split.toggled.connect(lambda v: self._set_cfg("obj_split", bool(v)))
        self.sp_obj_split = self._spin("obj_split_um", 0.1, 500, 2, 0.1, "radius ", " µm",
                                       tip="Typical radius of one object: seeds closer than "
                                           "this are not separated")
        self.ck_obj_shape = QtWidgets.QCheckBox("Shape measurements")
        self.ck_obj_shape.setToolTip("2D: perimeter, circularity, ellipse, Feret, solidity "
                                     "(as Analyze Particles). 3D: surface, sphericity, "
                                     "ellipsoid, Feret, inscribed sphere (as MorphoLibJ)")
        self.ck_obj_shape.toggled.connect(lambda v: self._set_cfg("obj_shape", bool(v)))
        g.addWidget(self.sp_obj_min, 0, 0)
        g.addWidget(self.lbl_obj_count, 0, 1)
        g.addWidget(self.sp_obj_max, 1, 0)
        g.addWidget(self.ck_obj_edges, 2, 0, 1, 2)
        g.addWidget(self.ck_obj_split, 3, 0)
        g.addWidget(self.sp_obj_split, 3, 1)
        g.addWidget(self.ck_obj_shape, 4, 0, 1, 2)
        g.setColumnStretch(1, 1)
        res = QtWidgets.QWidget()
        rl = QtWidgets.QVBoxLayout(res)
        rl.setContentsMargins(0, 0, 0, 0)
        self.lbl_obj = QtWidgets.QLabel("–")
        self.lbl_obj.setWordWrap(True)
        rl.addWidget(self.lbl_obj)
        rl.addWidget(self._result_buttons("objects", [self._btn(
            "Mask TIFF", self.save_mask, "Save the mask as TIFF (0 / 255)", ic="tiff"),
            self._btn("Label TIFF", self.save_labels, "Save the objects map: every object "
                      "with its number as pixel value (like the 3D Objects Counter)",
                      ic="tiff")]))
        return UI.TaskPage("Objects", TASKS[2][3], [
            ("Mask", "<b>Which channel contains the objects?</b> The threshold separates them "
                     "from the background (cyan outline on the image).", self.me_obj),
            ("Objects", "Every coloured patch is one object. Increase <b>min</b> to ignore "
                        "small specks. With <b>Whole Z-stack (3D)</b> above the image, "
                        "objects are found and measured in 3D.", obj),
            ("Results", "<b>Add to results</b> writes one row per object: area or volume, "
                        "shape, intensities of all channels, position, nearest neighbour.",
             res)])

    def _page_measure(self):
        where, self.lbl_where_meas, self.ck_meas_mask, self.me_meas = self._region_box(
            "meas_mask", "Only inside a mask")
        bg, g = self._grid()
        self.cb_bg = self._combo(BG_MODES, "bg", "Background subtracted from every pixel before "
                                 "measuring")
        self.sp_bg = self._spin("bg_value", 0, 1e9, 1, 10, "", "", tip="Manual background value")
        g.addWidget(self.cb_bg, 0, 0)
        g.addWidget(self.sp_bg, 0, 1)
        g.addWidget(UI.hint("Background ROI: draw a ROI in an empty area, then right-click it "
                            "in the ROI list (left) › <i>Use as background</i>."),
                    1, 0, 1, 2)
        g.setColumnStretch(0, 1)
        res = QtWidgets.QWidget()
        rl = QtWidgets.QVBoxLayout(res)
        rl.setContentsMargins(0, 0, 0, 0)
        self.tbl_meas = QtWidgets.QTableWidget()
        self.tbl_meas.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.tbl_meas.verticalHeader().setVisible(False)
        self.tbl_meas.verticalHeader().setDefaultSectionSize(20)
        self.tbl_meas.setMaximumHeight(150)
        rl.addWidget(self.tbl_meas)
        rl.addWidget(self._result_buttons("measure"))
        return UI.TaskPage("Intensity", TASKS[3][3], [
            ("Where", "The whole image, a crop or ROIs: chosen on the left under <i>Where "
                      "to analyze</i>. Here, optionally: only inside a mask.", where),
            ("Background", "Optional: subtract the background (e.g. from an empty "
                           "background ROI).", bg),
            ("Results", "Mean, integrated density (sum) and area per region and channel.", res)])

    def _page_rim(self):
        self.me_rim = UI.MaskEditor(self, A.THRESHOLD_METHODS)
        self.mask_editors.append(self.me_rim)
        rim, g = self._grid()
        self.cb_rim_ch = UI.channel_combo("Signal measured at the border of every object "
                                          "(e.g. a protein at a membrane)")
        self.cb_rim_ch.currentIndexChanged.connect(
            lambda *_: self._set_cfg("rim_ch", self.cb_rim_ch.currentData()))
        self.sp_rim = self._spin("rim_um", 0, 100, 2, 0.1, "", " µm",
                                 tip="Width of the band centred on the object border")
        self.sp_gap = self._spin("gap_um", 0, 100, 2, 0.1, "", " µm",
                                 tip="Distance between the rim and the reference ring")
        self.sp_ref = self._spin("ref_um", 0, 100, 2, 0.1, "", " µm",
                                 tip="Width of the reference ring outside the object")
        for r, (lab, wd) in enumerate((("Signal", self.cb_rim_ch), ("Rim width", self.sp_rim),
                                       ("Gap", self.sp_gap), ("Reference ring", self.sp_ref))):
            g.addWidget(QtWidgets.QLabel(lab), r, 0)
            g.addWidget(wd, r, 1)
        g.setColumnStretch(1, 1)
        res = QtWidgets.QWidget()
        rl = QtWidgets.QVBoxLayout(res)
        rl.setContentsMargins(0, 0, 0, 0)
        self.lbl_rim = QtWidgets.QLabel("–")
        self.lbl_rim.setWordWrap(True)
        rl.addWidget(self.lbl_rim)
        rl.addWidget(self._result_buttons("rim"))
        return UI.TaskPage("Rim enrichment", TASKS[4][3], [
            ("Objects", "<b>Which channel outlines the objects?</b> (e.g. a cell or "
                        "organelle marker; 'Fill holes' for a ring-shaped staining)", self.me_rim),
            ("Rim", "<b>Magenta</b> = rim at the border, <b>cyan</b> = reference ring "
                    "outside. Enrichment = mean in the rim / mean in the reference.", rim),
            ("Results", "One row per object in the results table.", res)])

    def _page_profile(self):
        w = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(self._btn("Draw a line", lambda: self.set_tool("line"),
                              "Then drag on the image (L)", primary=True, ic="roi_line"))
        h.addWidget(self._btn("Save CSV", self.save_profile, "Save the profile as CSV"))
        h.addWidget(self._btn("Remove lines", lambda: self.remove_lines(all_=True),
                              "Removes all lines of this image", ic="trash"))
        h.addStretch(1)
        box = QtWidgets.QWidget()
        bv = QtWidgets.QVBoxLayout(box)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.addWidget(w)
        self.ck_multi_line = QtWidgets.QCheckBox("Keep several lines (a new line does not "
                                                 "replace the old one)")
        self.ck_multi_line.setChecked(bool(self.cfg.get("profile_multi", False)))
        self.ck_multi_line.toggled.connect(lambda v: self._set_cfg("profile_multi", bool(v)))
        bv.addWidget(self.ck_multi_line)
        return UI.TaskPage("Line profile", TASKS[5][3], [
            ("Draw", "Drag a line across the structure. The intensities of all visible "
                     "channels appear below the image (tab <i>Line profile</i>); the width "
                     "averages perpendicular to the line. A new line replaces the old one; "
                     "<b>Delete</b> or <b>✕ Remove line</b> removes it. Lines are only shown "
                     "while this analysis is open.", box)])

    def _page_count(self):
        # step 1: detection
        det, g = self._grid()
        self.cb_cnt_ch = UI.channel_combo("Channel with the objects (e.g. GFP cells)")
        self.cb_cnt_ch.currentIndexChanged.connect(
            lambda *_: self._set_cfg("cnt_ch", self.cb_cnt_ch.currentData()))
        self.cb_cnt_m = self._combo(A.THRESHOLD_METHODS, "cnt_method",
                                    "Threshold: automatic (Otsu, Triangle, Li, Mean), a "
                                    "percentile or a fixed value")
        self.sp_cnt_v = self._spin("cnt_value", 0, 1e9, 2, 1, "", "", tip="Threshold (Manual) "
                                   "or percentile (Percentile)")
        self.sp_cnt_smooth = self._spin("cnt_smooth", 0, 20, 1, 0.5, "", " px", "off",
                                        "Gaussian smoothing before the threshold (against "
                                        "noise)")
        self.sp_cnt_bg = self._spin("cnt_bg_um", 0, 1000, 1, 5, "", " µm", "off",
                                    "Removes uneven background (like a rolling ball): radius "
                                    "larger than the objects")
        self.sp_cnt_min = self._spin("cnt_min_um2", 0, 1e6, 1, 1, "min ", " µm²",
                                     tip="Smaller objects are ignored (debris, noise)")
        self.sp_cnt_max = self._spin("cnt_max_um2", 0, 1e7, 0, 10, "max ", " µm²",
                                     "no max", "Larger objects are ignored (clumps, cells)")
        self.ck_cnt_split = QtWidgets.QCheckBox("Split touching objects")
        self.ck_cnt_split.setToolTip("Separates round objects that touch (watershed on the "
                                     "distance map)")
        self.ck_cnt_split.toggled.connect(lambda v: self._set_cfg("cnt_split", bool(v)))
        rows = (("Channel", self.cb_cnt_ch), ("Threshold", self.cb_cnt_m), ("", self.sp_cnt_v),
                ("Smoothing", self.sp_cnt_smooth), ("Background", self.sp_cnt_bg),
                ("Size", self.sp_cnt_min), ("", self.sp_cnt_max))
        for i, (lab, w) in enumerate(rows):
            g.addWidget(QtWidgets.QLabel(lab), i, 0)
            g.addWidget(w, i, 1)
        g.addWidget(self.ck_cnt_split, len(rows), 0, 1, 2)
        g.setColumnStretch(1, 1)
        self.lbl_cnt = QtWidgets.QLabel("–")
        self.lbl_cnt.setWordWrap(True)
        g.addWidget(self.lbl_cnt, len(rows) + 1, 0, 1, 2)
        self.w_cnt_t = QtWidgets.QWidget()
        th = QtWidgets.QHBoxLayout(self.w_cnt_t)
        th.setContentsMargins(0, 0, 0, 0)
        th.addWidget(QtWidgets.QLabel("Preview time point"))
        self.sp_cnt_t = QtWidgets.QSpinBox()
        self.sp_cnt_t.setRange(1, 1)
        self.sp_cnt_t.setKeyboardTracking(False)
        self.sp_cnt_t.setToolTip("Time-lapse file: which time point is shown and previewed")
        self.sp_cnt_t.valueChanged.connect(lambda v: self.set_time(v - 1))
        th.addWidget(self.sp_cnt_t, 1)
        g.addWidget(self.w_cnt_t, len(rows) + 2, 0, 1, 2)
        # step 2: dead stain
        dead, g2 = self._grid()
        self.ck_cnt_dead = QtWidgets.QCheckBox("Use a dead stain (objects positive in it are "
                                               "dead)")
        self.ck_cnt_dead.toggled.connect(lambda v: self._set_cfg("cnt_dead", bool(v)))
        self.cb_cnt_dch = UI.channel_combo("Channel of the dead stain (e.g. PI, SYTOX)")
        self.cb_cnt_dch.currentIndexChanged.connect(
            lambda *_: self._set_cfg("cnt_dead_ch", self.cb_cnt_dch.currentData()))
        self.cb_cnt_dm = self._combo(A.THRESHOLD_METHODS, "cnt_dead_method",
                                     "An object is dead when its mean intensity in the dead "
                                     "stain is above this threshold")
        self.sp_cnt_dv = self._spin("cnt_dead_value", 0, 1e9, 2, 1, "", "",
                                    tip="Threshold (Manual) or percentile (Percentile)")
        g2.addWidget(self.ck_cnt_dead, 0, 0, 1, 2)
        g2.addWidget(QtWidgets.QLabel("Channel"), 1, 0)
        g2.addWidget(self.cb_cnt_dch, 1, 1)
        g2.addWidget(QtWidgets.QLabel("Threshold"), 2, 0)
        g2.addWidget(self.cb_cnt_dm, 2, 1)
        g2.addWidget(self.sp_cnt_dv, 3, 1)
        g2.setColumnStretch(1, 1)
        # step 3: samples of the wells (what the graphs show)
        self.cnt_samples = CNT.WellSamples(self.win)
        self.cnt_samples.changed.connect(lambda: self.refresh_count_plan(samples=False))
        # step 4: time points and wells
        run = QtWidgets.QWidget()
        rl = QtWidgets.QVBoxLayout(run)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(5)
        self.lbl_cnt_plan = QtWidgets.QLabel("–")
        self.lbl_cnt_plan.setWordWrap(True)
        rl.addWidget(self.lbl_cnt_plan)
        b_meta = self._btn("Samples, wells & times…", lambda: self.win.samples_dialog(),
                           "Which sample / condition is in which well, and the time point of "
                           "every file (if the file names do not contain it)", ic="samples")
        b_check = self._btn("Check", self.refresh_count_plan, "Shows how the images are "
                            "grouped into wells and time points")
        hb = QtWidgets.QHBoxLayout()
        hb.addWidget(b_meta, 1)
        hb.addWidget(b_check)
        rl.addLayout(hb)
        b_run = self._btn("Count all wells over time", self.run_counting,
                          "Counts the objects in every well at every time point (with these "
                          "settings) and shows survival curves per sample / condition",
                          primary=True, ic="count")
        b_run.setMinimumHeight(30)
        rl.addWidget(b_run)
        b_add = self._btn("Add this image to the results", lambda: self.run_task("count",
                                                                                 step=False),
                          "One row for the image that is shown", ic="table")
        rl.addWidget(b_add)
        page = UI.TaskPage("Counting over time", TASKS[6][3], [
            ("Objects", "<b>Which channel shows the objects?</b> Green = counted. Adjust the "
                        "threshold and the size until every object is found once. "
                        "<br>The image source (plane / projection) is chosen above the image.",
             det),
            ("Dead stain", "Optional: objects that are <b>positive in a dead stain</b> count "
                           "as dead (red) – then the survival uses only the living ones.",
             dead),
            ("Samples", "<b>Which sample is in which well?</b> These names (sample · "
                        "condition) label the curves and bars – set them now, or take them "
                        "from the plate plan.", self.cnt_samples),
            ("Time, wells", "Every <b>series / position</b> is one well. Time points come "
                             "from the T axis of time-lapse files or from the file names "
                             "('24h', '48hpi', 'd3' …). Samples and conditions: "
                             "step 3 (or the plate plan).", run)])
        page.sigStep.connect(lambda i: i in (2, 3) and self.cnt_samples.refresh())
        return page

    def set_time(self, t):
        """Time point of a time-lapse file that is shown (preview of the counting)."""
        if not self.key:
            return
        if int(t) != self.t:
            self.t = int(t)
            self._clear_results()
            self._sync_t()
            self._sync_count_time()
            self.load()

    def _sync_count_time(self):
        infos = self.win.ws.series_infos(self.key[0]) if self.key else None
        n_t = infos[self.key[1]].n_t if infos and self.key[1] < len(infos) else 1
        self.w_cnt_t.setVisible(n_t > 1)
        self.sp_cnt_t.blockSignals(True)
        self.sp_cnt_t.setRange(1, max(1, n_t))
        self.sp_cnt_t.setValue(self.t + 1)
        self.sp_cnt_t.blockSignals(False)

    def count_preview(self, add=False):
        if not self.res or not self._consistent():
            return
        data = self.res["data"]
        if data.ndim == 4:                      # a Z-stack: count in its projection
            data = data.max(axis=1)
        info = self.res["info"]
        cfg = {k: v for k, v in self.cfg.items() if k.startswith("cnt_")}
        base = self._row_base("Counting") if add else None
        t = self.t

        def fn():
            return CNT.detect(data, cfg, info.px_um)

        def done(res):
            self.count_res = res
            self.lbl_cnt.setText(CNT.summary_text(res, info.calibrated) +
                                 f" &nbsp;·&nbsp; threshold {res['thr']:.4g}")
            self._draw_overlay()
            if add:
                n = res["n"]
                al = int(res["alive"].sum()) if n else 0
                self.results.append(dict(base, time_point=t + 1, count=n, alive=al,
                                         dead=n - al,
                                         mean_area_um2=float(np.mean(res["area"])) if n else
                                         float("nan"), threshold=res["thr"]))
                self._refresh_table()
                self.view.tabs.setCurrentIndex(TAB_RESULTS)
                self.win.status(f"{n} objects ({al} alive) added to the results", "ok", 6000)
        self._start("count+" if add else "count", fn, done, "counting …")

    def refresh_count_plan(self, samples=True):
        if samples and hasattr(self, "cnt_samples") and self.cnt_samples.isVisible():
            self.cnt_samples.refresh()
        wells, notes = CNT.plan_timecourse(self.win, self.win.items)
        txt = CNT.describe(wells)
        if notes:
            txt += "<br><span style='color:#ffb454'>" + "<br>".join(notes) + "</span>"
        self.lbl_cnt_plan.setText(txt)
        return wells

    def run_counting(self):
        if self._count_job is not None:
            return
        if not self.win.items:
            self.win.status("Open the images first", "warn")
            return
        wells = self.refresh_count_plan()
        if not wells:
            return
        n_pts = max(len(e["points"]) for e in wells)
        if n_pts < 2 and not getattr(self.win, "_testing", False):
            r = QtWidgets.QMessageBox.question(
                self.win, "Counting over time", "Only one time point per well was found.\n\n"
                "Time points come from the T axis of time-lapse files or from the file names "
                "(24h, 48hpi, d3 …) \u2013 or set them in 'Samples, wells & times'.\n\n"
                "Count anyway (one time point)?")
            if r != QtWidgets.QMessageBox.Yes:
                return
        cfg = {k: v for k, v in self.cfg.items() if k.startswith("cnt_")}
        names = self.win.main_names()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = self._analysis_dir()
        qc_dir = out / f"Counting_QC_{stamp}"
        job = CNT.CountJob(self.win, wells, cfg, self.source if self.source != "stack" else "mip",
                           qc_dir=qc_dir)
        self._count_job = job
        desc = (f"Channel {names[cfg['cnt_ch']] if cfg['cnt_ch'] < len(names) else '?'}, "
                f"threshold {dict(A.THRESHOLD_METHODS).get(cfg['cnt_method'], '')}, "
                f"min {cfg['cnt_min_um2']:g} µm²"
                + (f", max {cfg['cnt_max_um2']:g} µm²" if cfg["cnt_max_um2"] else "")
                + (", touching objects split" if cfg["cnt_split"] else "")
                + (f", dead stain: {names[cfg['cnt_dead_ch']] if cfg['cnt_dead_ch'] < len(names) else '?'}"
                   if cfg["cnt_dead"] else "")
                + f", source: {dict(A.SOURCES).get(self.source, self.source)}")

        def finished(res):
            self._count_job = None
            job.dlg.close()
            if "error" in res:
                self.win.status(f"Counting failed: {res['error']}", "err", 0)
                return
            files = []
            try:
                files = CNT.save_results(res, out, stamp)
            except Exception as e:
                traceback.print_exc()
                self.win.status(f"Could not save the results: {e}", "err", 0)
            qc = None
            n_qc = sum(1 for r in res["rows"] if r.get("qc_image"))
            if n_qc:
                pd = QtWidgets.QProgressDialog("Writing the QC report …", None, 0, n_qc, self.win)
                pd.setWindowTitle("Counting over time")
                pd.setMinimumDuration(400)
                pd.setWindowModality(Qt.WindowModal)

                def prog(k, n):
                    pd.setValue(k)
                    QtWidgets.QApplication.processEvents()
                try:
                    title = getattr(self.win.plan, "title", "") or ""
                    qc = CNT.write_qc(res, out, stamp, desc, title, prog)
                    files += list(qc)
                except Exception as e:
                    traceback.print_exc()
                    self.win.status(f"Could not write the QC report: {e}", "err", 0)
                finally:
                    pd.close()
            self.last_count = res
            self.count_window = CNT.CountResultsWindow(self.win, res, files, desc, qc)
            if getattr(self.win, "_testing", False):
                self.count_window.show()
            else:
                self.count_window.show()
                self.count_window.raise_()
            n = len([r for r in res["rows"] if "alive" in r])
            self.win.status(f"Counting done: {n} images – CSV files in "
                            f"{Path(files[0]).parent if files else self._analysis_dir()}",
                            "ok", 10000)
        job.finished.connect(finished)

    def _build_region(self):
        """Left panel (below the Explorer): crop, ROIs and what is analyzed."""
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        b_help = QtWidgets.QToolButton()
        b_help.setText("Which one?")
        b_help.setToolTip("Whole image, crop or ROIs: when to use which")
        b_help.clicked.connect(self.explain_where)
        self.b_where_help = b_help
        v.addWidget(UI.section("Where to analyze", b_help))
        # one clear choice: the whole image, a square crop, or ROIs (never a mix)
        self.rb_where = {}
        self.where_group = QtWidgets.QButtonGroup(w)

        def option(code, title, when, tip):
            rb = QtWidgets.QRadioButton(title)
            rb.setToolTip(tip)
            rb.setStyleSheet("QRadioButton { font-weight: 600; }")
            rb.clicked.connect(lambda _=False, c=code: self.set_where(c))
            self.where_group.addButton(rb)
            self.rb_where[code] = rb
            v.addWidget(rb)
            h = UI.hint(when)
            h.setWordWrap(False)
            h.setToolTip(tip)
            h.setContentsMargins(22, 0, 0, 1)
            v.addWidget(h)
            return h
        option("image", "Whole image", "Everything in the picture.",
               "The whole image is analyzed; a crop and ROIs are not used.\nUse it for "
               "overviews and when every field of view counts as a whole.")
        self.lbl_crop = option(
            "crop", "Crop", "One square, same size in every image.",
            "Only a square of a fixed size (\u00b5m) is analyzed \u2013 like cropping the image "
            "first: automatic thresholds are found inside the square only.\nUse it to compare "
            "the same-sized area between images, or to measure exactly what a figure shows.\n"
            "Click the image to set its centre (F), drag to move, + / \u2212 change the size.")
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(22, 0, 0, 2)
        row.setSpacing(4)
        self.ck_crop = QtWidgets.QCheckBox("Crop", w)       # kept for older code paths (hidden)
        self.ck_crop.setVisible(False)
        self.ck_crop.toggled.connect(self._on_crop_check)
        self.sp_crop = QtWidgets.QDoubleSpinBox()
        self.sp_crop.setRange(1, 100000)
        self.sp_crop.setDecimals(1)
        self.sp_crop.setSuffix(" \u00b5m")
        self.sp_crop.setKeyboardTracking(False)
        self.sp_crop.setToolTip("Edge length of the crop (+ / \u2212 on the keyboard)")
        self.sp_crop.setValue(float(self.cfg.get("crop_um") or 50.0))
        self.sp_crop.valueChanged.connect(self._on_crop_size)
        row.addWidget(self.sp_crop, 1)
        self.b_crop_move = QtWidgets.QToolButton()
        self.b_crop_move.setText("Move")
        self.b_crop_move.setToolTip("Place or move the crop: click the image (F)")
        self.b_crop_move.clicked.connect(lambda: self.set_tool("crop"))
        row.addWidget(self.b_crop_move)
        self.b_crop_fig = QtWidgets.QToolButton()
        self.b_crop_fig.setText("From Figure")
        self.b_crop_fig.setToolTip("Use the crop of the Figure mode (same position and size) "
                                   "\u2013 you measure exactly what the figure shows")
        self.b_crop_fig.clicked.connect(self.crop_from_figure)
        row.addWidget(self.b_crop_fig)
        self.crop_row = QtWidgets.QWidget()
        self.crop_row.setLayout(row)
        v.addWidget(self.crop_row)
        option("rois", "ROIs", "Only inside shapes you draw (cells \u2026).",
               "Only inside the shapes you draw (regions of interest); everything else is "
               "ignored. Thresholds are still found from the whole image, so all ROIs of an "
               "image share them.\nUse it for single cells or nuclei and irregular areas "
               "\u2013 you get a result for every shape.\nDraw with the buttons below or "
               "R / E / G.")
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(22, 0, 0, 2)
        row.setSpacing(2)
        for key, ic, text, tip in (("rect", "roi_rect", "", "Draw a rectangle ROI (R)"),
                                   ("ellipse", "roi_ellipse", "", "Draw an ellipse ROI (E)"),
                                   ("poly", "roi_poly", "", "Draw a polygon ROI (G): click the "
                                                            "corners, double-click closes")):
            b = QtWidgets.QToolButton()
            b.setIcon(icon(ic))
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _=False, k=key: self.set_tool(k))
            row.addWidget(b)
        self.cb_roi_mode = QtWidgets.QComboBox()
        self.cb_roi_mode.addItem("per ROI", "each_roi")
        self.cb_roi_mode.addItem("all together", "rois")
        self.cb_roi_mode.setToolTip("One result per ROI: every shape is its own row (e.g. one "
                                    "per cell).\nAll ROIs together: the shapes are added up to "
                                    "one region with one result.")
        self.cb_roi_mode.currentIndexChanged.connect(
            lambda *_: self.set_roi_mode(self.cb_roi_mode.currentData()))
        row.addWidget(self.cb_roi_mode, 1)
        self.roi_row = QtWidgets.QWidget()
        self.roi_row.setLayout(row)
        v.addWidget(self.roi_row)
        self.cb_region = self._combo(REGION_MODES, "region", "")    # older projects (hidden)
        self.cb_region.setParent(w)
        self.cb_region.setVisible(False)
        self.lbl_region = QtWidgets.QLabel("")
        self.lbl_region.setWordWrap(True)
        self.lbl_region.setObjectName("where_now")
        self.lbl_region.setStyleSheet("QLabel#where_now { background: rgba(120,170,255,28); "
                                      "border-radius: 5px; padding: 4px 7px; }")
        # always as tall as its wrapped text (never cut off)
        self.lbl_region.setSizePolicy(QtWidgets.QSizePolicy.Preferred,
                                      QtWidgets.QSizePolicy.Minimum)
        v.addWidget(self.lbl_region)
        b_copy = QtWidgets.QToolButton()
        b_copy.setText("Copy to all")
        b_copy.setToolTip("Use the crop and the ROIs of this image for every image of the "
                          "project (e.g. for 'All images')")
        b_copy.clicked.connect(self.copy_rois_to_all)
        b_clear = QtWidgets.QToolButton()
        b_clear.setText("Clear")
        b_clear.setToolTip("Delete all ROIs of this image (the crop stays)")
        b_clear.clicked.connect(self.clear_rois)
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 2, 0, 0)
        row.setSpacing(4)
        lab = UI.hint("ROIs here")
        lab.setToolTip("The ROIs of this image (right-click: rename, background, delete)")
        row.addWidget(lab, 1)
        row.addWidget(b_copy)
        row.addWidget(b_clear)
        v.addLayout(row)
        self.list_rois = QtWidgets.QListWidget()
        self.list_rois.setToolTip("Right-click: rename, use as background, delete\n"
                                  "Del: delete the selected ROI")
        self.list_rois.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list_rois.customContextMenuRequested.connect(self._roi_menu)
        self.list_rois.currentRowChanged.connect(self._highlight_roi)
        self.list_rois.setMinimumHeight(44)
        v.addWidget(self.list_rois, 1)
        self.summary = w

    def _build_results(self):
        """Results table: first tab below the image."""
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(3)
        row = QtWidgets.QHBoxLayout()
        self.lbl_results = QtWidgets.QLabel("Every 'Add to results' adds rows here.")
        self.lbl_results.setObjectName("hint")
        row.addWidget(self.lbl_results, 1)
        b_tab = QtWidgets.QToolButton()
        b_tab.setIcon(icon("table", 16))
        b_tab.setToolTip("Open the results in the table viewer (sort, filter, statistics)")
        b_tab.clicked.connect(lambda: self.win.open_tables("live:analyze"))
        row.addWidget(b_tab)
        for text, fn, tip in (("Save CSV", self.save_results, "Save the table as CSV"),
                              ("Copy", self.copy_results, "Copy the table (paste into Excel)"),
                              ("Clear", self.clear_results, "Clear the table")):
            b = QtWidgets.QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            row.addWidget(b)
        v.addLayout(row)
        self.table = QtWidgets.QTableWidget()
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(20)
        self.table.setAlternatingRowColors(True)
        v.addWidget(self.table, 1)
        self.view.tabs.insertTab(TAB_RESULTS, w, "Results")
        self.view.tabs.setCurrentIndex(TAB_RESULTS)

    def sync_widgets(self):
        names = self.win.main_names()
        cols = [self._color(i) for i in range(len(names))]
        cfg = self.cfg
        ws = [self.cb_thr, self.sp_ta, self.sp_tb, self.ck_coloc_mask, self.cb_bg, self.sp_bg,
              self.ck_meas_mask, self.sp_rim, self.sp_gap, self.sp_ref, self.cb_ct_ma,
              self.cb_ct_mb, self.sp_ct_va, self.sp_ct_vb, self.sp_ct_roll, self.sp_ct_sigma,
              self.sp_ct_min, self.sp_obj_min, self.cb_region, self.view.cb_source,
              self.view.ck_overlay, self.cb_cnt_m, self.sp_cnt_v, self.sp_cnt_smooth,
              self.sp_cnt_bg, self.sp_cnt_min, self.sp_cnt_max, self.ck_cnt_split,
              self.ck_cnt_dead, self.cb_cnt_dm, self.sp_cnt_dv, self.cb_cnt_ch, self.cb_cnt_dch]
        for x in ws:
            x.blockSignals(True)
        try:
            for cb, key in ((self.cb_a, "ch_a"), (self.cb_b, "ch_b"), (self.cb_rim_ch, "rim_ch"),
                            (self.cb_ct_a, "ct_a"), (self.cb_ct_b, "ct_b"),
                            (self.cb_cnt_ch, "cnt_ch"), (self.cb_cnt_dch, "cnt_dead_ch")):
                UI.fill_channels(cb, names, cols, cfg.get(key, 0))
            for cb, key in ((self.cb_thr, "thr"), (self.cb_bg, "bg"), (self.cb_ct_ma, "ct_ma"),
                            (self.cb_ct_mb, "ct_mb"), (self.cb_region, "region"),
                            (self.cb_cnt_m, "cnt_method"), (self.cb_cnt_dm, "cnt_dead_method")):
                cb.setCurrentIndex(max(0, cb.findData(cfg.get(key))))
            for sp, key in ((self.sp_ta, "thr_a"), (self.sp_tb, "thr_b"), (self.sp_bg, "bg_value"),
                            (self.sp_rim, "rim_um"), (self.sp_gap, "gap_um"),
                            (self.sp_ref, "ref_um"), (self.sp_ct_va, "ct_va"),
                            (self.sp_ct_vb, "ct_vb"), (self.sp_ct_roll, "ct_roll"),
                            (self.sp_ct_sigma, "ct_sigma"), (self.sp_cnt_v, "cnt_value"),
                            (self.sp_cnt_smooth, "cnt_smooth"), (self.sp_cnt_bg, "cnt_bg_um"),
                            (self.sp_cnt_min, "cnt_min_um2"), (self.sp_cnt_max, "cnt_max_um2"),
                            (self.sp_cnt_dv, "cnt_dead_value")):
                sp.setValue(float(cfg.get(key, 0) or 0))
            self.sp_ct_min.setValue(int(cfg.get("ct_min", 3)))
            self.sp_obj_min.setValue(int(cfg.get("min_size", 0)))
            self.sp_obj_max.setValue(int(cfg.get("obj_max", 0)))
            self.sp_obj_split.setValue(float(cfg.get("obj_split_um", 1.0)))
            self.ck_obj_edges.setChecked(bool(cfg.get("obj_edges")))
            self.ck_obj_split.setChecked(bool(cfg.get("obj_split")))
            self.ck_obj_shape.setChecked(bool(cfg.get("obj_shape", True)))
            self.ck_coloc_mask.setChecked(bool(cfg.get("coloc_mask")))
            self.ck_meas_mask.setChecked(bool(cfg.get("meas_mask")))
            self.ck_cnt_split.setChecked(bool(cfg.get("cnt_split")))
            self.ck_cnt_dead.setChecked(bool(cfg.get("cnt_dead")))
            self.view.cb_source.setCurrentIndex(max(0, self.view.cb_source.findData(self.source)))
            self.view.ck_overlay.setChecked(bool(cfg.get("show_mask", True)))
        finally:
            for x in ws:
                x.blockSignals(False)
        for me in self.mask_editors:
            me.sync(cfg, names, cols)
        self._enable_widgets()
        self._build_channel_rows(names, cols)
        self._show_task(cfg.get("task"))
        self._refresh_region_info()

    def _build_channel_rows(self, names, cols):
        while self.chan_lay.count():
            it = self.chan_lay.takeAt(0)
            if it.widget():
                it.widget().hide()
                it.widget().setParent(None)
        if len(self.visible) != len(names):
            self.visible = [True] * len(names)
        self.chan_rows = []
        for i, nm in enumerate(names):
            r = UI.ChannelRow(i, nm, cols[i], self.visible[i])
            r.sigVisible.connect(self._toggle_channel)
            r.sigRange.connect(self._on_range)
            r.sigAuto.connect(lambda c: self.auto_contrast(channel=c))
            r.sigAutoOn.connect(lambda c, on: self.win.set_auto_skip(c, not on, len(self.chan_rows)))
            r.set_auto_on(not self.win.auto_skipped(i, len(names)))
            self.chan_lay.addWidget(r)
            self.chan_rows.append(r)
        self._update_display_rows()

    def _update_display_rows(self):
        if not self.res or not self.chan_rows:
            return
        img = self.plane2d()
        for c, row in enumerate(self.chan_rows):
            if c >= img.shape[0]:
                continue
            lo, hi = self.ranges[c] if c < len(self.ranges) else (0, 1)
            row.set_values(A._sample(img[c], 200_000), lo, hi)
            info = getattr(self, "auto_info", [])
            d = info[c] if c < len(info) else None
            row.set_auto_info(_core.auto_explain(d, html=True) if d else "",
                              d.get("bg") if d else None)

    def _on_range(self, c, lo, hi, done):
        if c < len(self.ranges):
            self.ranges[c] = (float(lo), float(hi))
            self._last_ranges = list(self.ranges)
            self.redraw()

    def sync_auto_skip(self):
        """The 'A' buttons follow the channels excluded from auto contrast (shared with the
        Figure and Classify mode)."""
        n = len(self.chan_rows)
        for c, row in enumerate(self.chan_rows):
            row.set_auto_on(not self.win.auto_skipped(c, n))

    def _enable_widgets(self):
        cfg = self.cfg
        for me in self.mask_editors:
            m = cfg["method"]
            me.sp_value.setEnabled(m in ("manual", "percentile"))
            me.sp_value.setPrefix("thr " if m == "manual" else "pct " if m == "percentile" else "")
        man = cfg["thr"] == "manual"
        self.sp_ta.setEnabled(man)
        self.sp_tb.setEnabled(man)
        self.sp_bg.setVisible(cfg["bg"] == "manual")
        self.sp_ct_va.setVisible(cfg.get("ct_ma") == "Manual")
        self.sp_ct_vb.setVisible(cfg.get("ct_mb") == "Manual")
        self.me_coloc.setVisible(bool(cfg.get("coloc_mask")))
        self.me_meas.setVisible(bool(cfg.get("meas_mask")))
        unit = " vox" if self.source == "stack" else " px"
        self.sp_ct_min.setSuffix(unit)
        if hasattr(self, "sp_cnt_v"):
            for sp, key in ((self.sp_cnt_v, "cnt_method"), (self.sp_cnt_dv, "cnt_dead_method")):
                m = cfg.get(key)
                sp.setEnabled(m in ("manual", "percentile"))
                sp.setPrefix("thr " if m == "manual" else "pct " if m == "percentile" else "")
            dead = bool(cfg.get("cnt_dead"))
            for w in (self.cb_cnt_dch, self.cb_cnt_dm, self.sp_cnt_dv):
                w.setEnabled(dead)

    def _set_cfg(self, key, val, mask=False, redraw=False, contacts=False):
        if val is None:
            return
        self.cfg[key] = val
        self._enable_widgets()
        if key in ("region",):                  # the combo of older versions
            if val in ("rois", "each_roi"):
                self.cfg["where"], self.cfg["roi_mode"] = "rois", val
            elif val == "image":
                self.cfg["where"] = "crop" if self._crop_entry() is not None else "image"
            else:
                self.cfg.pop("where", None)
            self._show_crop_item()
            self._update_crop_dim()
            self._refresh_region_info()
        if mask:
            self.labels = None
            self.rim = None
            for me in self.mask_editors:          # all copies of the mask settings
                me.sync(self.cfg, self.win.main_names(),
                        [self._color(i) for i in range(len(self.win.main_names()))])
            self._mask_timer.start()
        elif redraw:
            self.redraw()
        else:
            self.schedule_preview()
        self.win._save()

    # ================================================================ analyses (tiles)
    def _show_task(self, task):
        self.lbl_notask.setVisible(task is None)
        for k, w in self.page.items():
            w.setVisible(k == task)
        if getattr(self.win, "mode", None) == "analyze":
            QtCore.QTimer.singleShot(0, self.win._update_right_width)
        if task is not None:
            self.tiles.select(task)
        else:
            b = self.tiles.group.checkedButton()
            if b is not None:
                self.tiles.group.setExclusive(False)
                b.setChecked(False)
                self.tiles.group.setExclusive(True)

    def set_task(self, task):
        """Chooses an analysis: shows its page and its live preview."""
        if task not in self.page:
            return
        self.cfg["task"] = task
        self._show_task(task)
        if task == "profile":
            self.set_tool("line")
            self.view.tabs.setCurrentIndex(TAB_PROFILE)
        elif self.tool == "line":
            self.set_tool("pan")
        self._sync_lines()
        if task == "coloc" and self.page[task].step >= 2:
            self.view.tabs.setCurrentIndex(TAB_SCATTER)
        elif task != "profile" and self.view.tabs.currentIndex() != TAB_RESULTS:
            self.view.tabs.setCurrentIndex(TAB_RESULTS)
        self._draw_overlay()
        self.schedule_preview(now=True)
        self.win._save()

    def _on_step(self, task, i):
        self.steps[task] = i
        if task == "coloc":
            self.view.tabs.setCurrentIndex(TAB_SCATTER if i >= 2 else TAB_RESULTS)
        self._draw_overlay()
        self.schedule_preview(now=True)

    def step_of(self, task=None):
        task = task or self.cfg.get("task")
        return self.page[task].step if task in self.page else 0

    def schedule_preview(self, now=False):
        if self.cfg.get("task"):
            self._pv_timer.start(30 if now else 300)

    def preview(self):
        """Live result of the chosen analysis for the image that is shown (not added to
        the results table)."""
        t = self.cfg.get("task")
        if not self.res or t is None or not self._consistent():
            return
        st = self.step_of(t)
        if t == "contacts":
            if self._ct_check(quiet=True):
                self.compute_contacts(add=False)
        elif t == "coloc":
            if st >= 1 or self.coloc is not None:
                self.compute_coloc(add=False)
        elif t == "objects":
            if st >= 1:
                self.count_objects(add=False)
            elif self.mask is None:
                self.update_mask()
        elif t == "measure":
            self.measure(add=False)
        elif t == "rim":
            if st >= 1:
                self.rim_enrichment(add=False)
            elif self.mask is None:
                self.update_mask()
        elif t == "profile":
            self.update_profile()
        elif t == "count":
            self.count_preview(add=False)

    def run_task(self, task, step=True):
        """Toolbar / keyboard (C, K, Ctrl+M, Ctrl+Shift+M) and 'Add to results': compute the
        analysis for this image and add it to the results table."""
        if task not in self.page:
            return
        if self.res is not None and not self._consistent():
            self.win.status("The image is still loading \u2013 try again in a moment", "warn")
            return
        if self.cfg.get("task") != task:
            self.set_task(task)
        if step:
            self.page[task].set_step(self.page[task].n - 1)
        if task == "contacts":
            self.compute_contacts(add=True)
        elif task == "coloc":
            self.compute_coloc(add=True)
        elif task == "objects":
            self.count_objects(add=True)
        elif task == "measure":
            self.measure(add=True)
        elif task == "rim":
            self.rim_enrichment(add=True)
        elif task == "count":
            self.count_preview(add=True)
        self._pv_timer.stop()           # the added result also updates the display

    # ---------------------------------------------------------------- where to analyze
    def _where(self):
        """'image', 'crop' or 'rois': the one region kind that is analyzed. Projects of older
        versions (no choice stored): ROIs if there are any, else the crop, else the image."""
        w = self.cfg.get("where")
        if w in ("image", "crop", "rois"):
            return w
        kind = self.cfg.get("region", "auto")
        if kind != "image" and self._area_rois():
            return "rois"
        if self._crop_entry() is not None:
            return "crop"
        return "image"

    WHERE_HELP = """
<h3>Where to analyze: whole image, crop or ROIs?</h3>
<p>Exactly <b>one</b> of the three is used at a time. Whatever is not analyzed is shaded on
the image, and the blue line on the left always says what is analyzed right now.</p>
<table cellspacing="0" cellpadding="5" border="1" style="border-color:#555">
<tr><th></th><th>Whole image</th><th>Crop</th><th>ROIs</th></tr>
<tr><td><b>What it is</b></td><td>everything in the picture</td>
<td>one square with a fixed size in \u00b5m, one per image</td>
<td>shapes you draw: rectangles, ellipses, polygons \u2013 as many as you like</td></tr>
<tr><td><b>Use it when</b></td>
<td>the whole field of view is your sample: overviews, many fields per condition</td>
<td>every image should contribute the <b>same-sized area</b> (comparable numbers), or you
want to measure exactly the crop a figure shows (<i>From Figure</i>)</td>
<td>you want numbers for <b>single cells / nuclei</b> or irregular areas, and nothing
around them should count</td></tr>
<tr><td><b>Automatic thresholds<br>and masks</b></td><td>from the whole image</td>
<td>from <b>inside the square only</b> \u2013 as if the image had been cropped first</td>
<td>from the <b>whole image</b>; all ROIs of an image share them</td></tr>
<tr><td><b>Results</b></td><td>one row per image</td><td>one row per image</td>
<td>one row <b>per ROI</b> (or one row for all ROIs together \u2013 your choice)</td></tr>
<tr><td><b>All images\u2026</b></td><td>every image as a whole</td>
<td>every image with its own crop; images without a crop: whole image (noted)</td>
<td>every image with its own ROIs; images without ROIs: whole image (noted)</td></tr>
<tr><td><b>Keys</b></td><td></td><td>F place / move, + \u2212 size, Z zoom</td>
<td>R rectangle, E ellipse, G polygon, Del delete</td></tr>
</table>
<p><b>Rule of thumb:</b> a number <i>per image</i> \u2192 whole image or crop;
a number <i>per cell</i> \u2192 ROIs.</p>
<p>A crop and ROIs can both exist on an image; only the kind you chose is used, the other is
kept and simply ignored. Drawing a ROI switches to ROIs, placing a crop switches to Crop.
Background ROIs (right-click a ROI \u2192 <i>use as background</i>) and line profiles are
separate and work with all three.</p>
<p><i>Only inside a mask</i> (step <i>Where</i> of an analysis) is an extra filter on top: of
the chosen area, only the pixels of the mask are used \u2013 e.g. only the cell.</p>"""

    def explain_where(self):
        dlg = QtWidgets.QDialog(self.win)
        dlg.setWindowTitle("Where to analyze")
        lay = QtWidgets.QVBoxLayout(dlg)
        tb = QtWidgets.QTextBrowser()
        tb.setHtml(self.WHERE_HELP)
        lay.addWidget(tb)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        bb.rejected.connect(dlg.reject)
        bb.accepted.connect(dlg.accept)
        lay.addWidget(bb)
        dlg.resize(820, 600)
        self._where_dlg = dlg
        if getattr(self.win, "_testing", False):
            dlg.show()
        else:
            dlg.exec()

    def _where_text(self):
        w = self._where()
        if w == "crop":
            return "the crop of every image"
        if w == "rois":
            return ("every ROI separately" if self._roi_mode() == "each_roi"
                    else "all ROIs of an image together")
        return "the whole image"

    def _roi_mode(self):
        m = self.cfg.get("roi_mode")
        if m in ("each_roi", "rois"):
            return m
        return "rois" if self.cfg.get("region") == "rois" else "each_roi"

    def set_where(self, where, quiet=False):
        """Chooses what is analyzed. Crop without a crop: the crop tool places one; ROIs
        without a ROI: the rectangle tool is ready."""
        if where not in ("image", "crop", "rois"):
            return
        changed = where != self._where() or self.cfg.get("where") != where
        self.cfg["where"] = where
        self.cfg["region"] = self._roi_mode() if where == "rois" else "image"
        if self.res is not None:
            if where == "crop" and self._crop_entry() is None:
                self.set_tool("crop")               # places a crop in the middle of the view
            elif where == "rois" and not self._area_rois() and self.tool not in ("rect", "ellipse",
                                                                              "poly"):
                self.set_tool("rect")
                if not quiet:
                    self.win.status("Draw the first ROI on the image (rectangle; E: ellipse, "
                                    "G: polygon)", "info", 6000)
            elif where != "crop" and self.tool == "crop":
                self.set_tool("pan")
        self._show_crop_item()
        if changed:
            self._region_changed()
        else:
            self._refresh_region_info()

    def set_roi_mode(self, mode):
        if mode not in ("each_roi", "rois") or mode == self.cfg.get("roi_mode"):
            return
        self.cfg["roi_mode"] = mode
        if self._where() == "rois":
            self.cfg["region"] = mode
            self._region_changed()
        else:
            self.win._save()

    def _region_changed(self):
        self._update_crop_dim()
        self._clear_results()
        self._refresh_region_info()
        if self.res is not None:
            self.update_mask()
            self.schedule_preview()
        self.win._save()

    def _refresh_region_info(self):
        """The choice on the left and the sentence that says what is analyzed right now."""
        where = self._where()
        crop = self._crop_rect()
        info = self.res["info"] if self.res else None
        self._sync_crop_widgets()
        for code, rb in self.rb_where.items():
            rb.blockSignals(True)
            rb.setChecked(code == where)
            rb.blockSignals(False)
        self.cb_roi_mode.blockSignals(True)
        self.cb_roi_mode.setCurrentIndex(max(0, self.cb_roi_mode.findData(self._roi_mode())))
        self.cb_roi_mode.blockSignals(False)
        self.crop_row.setVisible(where == "crop")
        self.roi_row.setVisible(where == "rois")
        n = len(self._area_rois())
        if where == "crop":
            if crop:
                x0, y0, x1, y1 = crop
                if info is not None and info.calibrated:
                    size = f"{((x1 - x0) * info.px_um):.1f} × {((y1 - y0) * info.px_um):.1f} µm"
                else:
                    size = f"{x1 - x0} × {y1 - y0} px"
                if abs((x1 - x0) - (y1 - y0)) <= 1:
                    size = size.split(" × ")[0] + (" px" if size.endswith("px") else " µm") \
                        + " square"
                txt = f"the <b>crop</b> ({size})"
                extra = "Click the image to move it." if self.tool == "crop" else \
                    "F or <i>Move</i>: place it somewhere else."
            else:
                txt = "the <b>whole image</b>"
                extra = "This image has no crop yet – click the image to place it."
        elif where == "rois":
            if n:
                txt = (f"<b>each of the {n} ROIs</b> separately" if self._roi_mode() == "each_roi"
                       else f"the <b>{n} ROIs together</b>") if n > 1 else "the <b>ROI</b>"
                extra = "Everything outside the ROIs is ignored (shaded)."
            else:
                txt = "the <b>whole image</b>"
                extra = "This image has no ROI yet – draw one (R, E or G)."
        else:
            txt = "the <b>whole image</b>"
            unused = []
            if n:
                unused.append(f"{n} ROI{'s' if n != 1 else ''}")
            if self._crop_entry() is not None:
                unused.append("the crop")
            names = " and ".join(unused)
            extra = (names[:1].upper() + names[1:] + " not used \u2013 choose "
                     + ("Crop or ROIs" if len(unused) > 1 else
                        "Crop" if unused[0] == "the crop" else "ROIs")
                     + " above to analyze only that.") if unused else ""
        self.lbl_region.setText(f"Analyzed now: {txt}." + (f"<br><span style='color:#9aa0a6'>"
                                                           f"{extra}</span>" if extra else ""))
        plain = re.sub(r"<[^>]+>", "", txt)
        for lbl in (getattr(self, "lbl_where_coloc", None), getattr(self, "lbl_where_meas", None)):
            if lbl is not None:
                lbl.setText(f"Analyzed: <b>{plain}</b> – change it on the left under "
                            "<i>Where to analyze</i>.")

    def _color(self, c):
        try:
            return self.win.main_colors()[c]
        except Exception:
            return COLOR_CYCLE[c % (len(COLOR_CYCLE) - 1)][1]

    # ================================================================ navigation / data
    def activate(self):
        items = self.win.items
        if not items:
            return
        if self.key in items:
            self.show(*self.key)
            return
        want = getattr(self, "_resume", None)
        for it in items:
            if want and key_of(*it) == want:
                self.show(*it)
                return
        cur = self.win.cur if self.win.cur in items else items[0]
        self.show(*cur)

    def show(self, path, p):
        new = (path, p) != self.key
        self.key = (path, p)
        if new:
            self.mask, self.labels, self.coloc, self.rim = None, None, None, None
            self.contacts, self.coloc_px = None, None
            self.view.overlay.clear()
            self.view.ov_det.setVisible(False)
            self.view.img_det.setVisible(False)
        self.win.explorer.set_current(path, p)
        self.load()

    def show_key(self, path, p):
        self.show(path, p)

    def step(self, d):
        items = self.win.items
        if not items:
            return
        i = items.index(self.key) if self.key in items else 0
        j = int(np.clip(i + d, 0, len(items) - 1))
        if j != i or self.key not in items:
            self.show(*items[j])

    def load(self):
        if not self.key:
            return
        infos = self.win.ws.series_infos(self.key[0]) or []
        n_z = infos[self.key[1]].n_z if self.key[1] < len(infos) else 1
        if self.res is None or self.res["job"][:2] != self.key:
            self.z = n_z // 2
        self.z = int(np.clip(self.z, 0, max(n_z - 1, 0)))
        self.view.lbl_busy.setText("loading …" if self.source == "plane" else
                                   "computing projection …" if self.source != "stack" else
                                   "loading Z-stack …")
        n_t = infos[self.key[1]].n_t if self.key[1] < len(infos) else 1
        self.t = int(np.clip(self.t, 0, max(1, n_t) - 1))
        self.loader.request(self.key[0], self.key[1], self.source,
                            self.z if self.source == "plane" else None, self.t)
        self._update_head()

    def _on_loaded(self, res):
        if res is None or not self.key or tuple(res["job"][:2]) != tuple(self.key):
            return
        self.view.lbl_busy.setText("")
        if "error" in res:
            self.win.status(f"Could not load the image: {res['error']}", "err", 0)
            return
        same_image = self.res is not None and self.res["job"][:2] == res["job"][:2]
        self.res = res
        self._load_rois()
        if not same_image or not self.ranges or len(self.ranges) != self._nch():
            self.auto_contrast(redraw=False)
        self._sync_z()
        self.redraw()
        self._update_display_rows()
        self.update_mask()
        if not same_image:
            self.reset_view()
        self.update_profile()
        self._refresh_region_info()
        self._update_head()
        self._sync_count_time()
        if not same_image:
            self.count_res = None
        self.schedule_preview(now=True)

    def _clear_results(self):
        """Results shown on the image belong to other data (Z plane / source / crop)."""
        self.contacts, self.coloc_px, self.labels, self.rim = None, None, None, None

    def _nch(self):
        return self.res["data"].shape[0] if self.res else 0

    def _sync_z(self):
        info = self.res["info"] if self.res else None
        n_z = info.n_z if info else 1
        sl = self.view.z_slider
        sl.blockSignals(True)
        sl.setRange(1, max(1, n_z))
        sl.setValue(self.z + 1)
        sl.blockSignals(False)
        show = n_z > 1 and self.source in ("plane", "stack")
        sl.setVisible(show)
        self.view.play_z.setVisible(show)
        self.view.sp_z.setVisible(show)
        self.view.sp_z.set_quiet(self.z + 1, n_z)
        self.view.lbl_z.setVisible(show)
        self.view.lbl_z.setText(f"/ {n_z}")
        self._sync_t()

    def _sync_t(self):
        info = self.res["info"] if self.res else None
        n_t = max(1, int(getattr(info, "n_t", 1) or 1)) if info else 1
        sl = self.view.t_slider
        sl.blockSignals(True)
        sl.setRange(1, n_t)
        sl.setValue(self.t + 1)
        sl.blockSignals(False)
        sl.setVisible(n_t > 1)
        self.view.sp_t.setVisible(n_t > 1)
        self.view.play_t.setVisible(n_t > 1)
        self.view.sp_t.set_quiet(self.t + 1, n_t)
        self.view.lbl_t.setVisible(n_t > 1)
        if info is not None and n_t > 1:
            from .core import time_text
            tt, sep = time_text(info, self.t), " \u00b7 "
            self.view.lbl_t.setText(f"/ {n_t}" + ("  " + sep.strip() + " " + tt.split(sep, 1)[1]
                                                  if sep in tt else ""))

    def n_z(self):
        info = self.res["info"] if self.res else None
        return max(1, int(getattr(info, "n_z", 1) or 1)) if info else 1

    def n_t(self):
        info = self.res["info"] if self.res else None
        return max(1, int(getattr(info, "n_t", 1) or 1)) if info else 1

    def step_t(self, d):
        info = self.res["info"] if self.res else None
        n_t = max(1, int(getattr(info, "n_t", 1) or 1)) if info else 1
        if n_t <= 1:
            self.win.status("This image has no time points", "info", 2500)
            return
        self.set_time(int(np.clip(self.t + d, 0, n_t - 1)))

    def set_z(self, z):
        if not self.res:
            return
        n_z = self.res["info"].n_z
        z = int(np.clip(z, 0, n_z - 1))
        if z == self.z:
            return
        self.z = z
        self._sync_z()
        if self.source == "plane":
            self._clear_results()
            self.load()
        else:
            self.redraw()
            self.update_profile()

    def step_z(self, d):
        if self.source in ("mip", "sum", "avg"):
            self.win.status("Z is projected – switch the source to 'Current Z plane' or "
                            "'Whole Z-stack' to browse planes", "info", 4000)
            return
        self.set_z(self.z + d)

    def toggle_mip(self):
        self.set_source("plane" if self.source == "mip" else "mip")

    def on_source(self, *_):
        self.set_source(self.view.cb_source.currentData())

    def set_source(self, src):
        if src == self.source:
            return
        self.source = src
        self.view.cb_source.blockSignals(True)
        self.view.cb_source.setCurrentIndex(max(0, self.view.cb_source.findData(src)))
        self.view.cb_source.blockSignals(False)
        self.mask, self.labels = None, None
        self._clear_results()
        self._enable_widgets()
        self.ranges = []
        self.win._save()
        self.load()

    def _update_head(self):
        if not self.key:
            self.view.lbl_head.setText("<b>Analyze</b>")
            return
        path, p = self.key
        items = self.win.items
        i = items.index(self.key) + 1 if self.key in items else 0
        n_series = len(self.win.ws.series_infos(path) or [1])
        ser = f" &nbsp;·&nbsp; Series {p + 1}" if n_series > 1 else ""
        info = self.res["info"] if self.res else None
        cal = ""
        if info:
            cal = (f" &nbsp;·&nbsp; {info.w}×{info.h} px, {info.px_um:.4f} µm/px"
                   if info.calibrated else
                   " &nbsp;·&nbsp; <span style='color:#ffb454'>not calibrated</span>")
            if info.n_z > 1:
                cal += f", {info.n_z} planes" + (f" à {info.vz:.3g} µm" if info.vz else "")
            if info.n_t > 1:
                th = f" ({info.t_h[self.t]:g} h)" if info.t_h and self.t < len(info.t_h) else ""
                cal += f" &nbsp;·&nbsp; time point {self.t + 1}/{info.n_t}{th}"
        rs = self.rois.get(key_of(path, p), [])
        n_roi = len([r for r in rs if r.get("role") != "crop" and r["type"] != "line"])
        crop = " &nbsp;·&nbsp; cropped" if any(r.get("role") == "crop" for r in rs) else ""
        acq_html, acq_tip = self.win.acq_badge(path, p)
        self.view.lbl_head.setText(
            f"<b>{self.win.cls.group_of(path, p)}</b> &nbsp;·&nbsp; {Path(path).name}{ser}"
            f" &nbsp;·&nbsp; Image {i}/{len(items)}{cal}{acq_html}{crop} &nbsp;·&nbsp; {n_roi} ROI"
            f"{'s' if n_roi != 1 else ''}")
        self.view.lbl_head.setToolTip(acq_tip)

    # ================================================================ display
    def plane2d(self):
        """(C, Y, X) array that is displayed (current plane of a stack)."""
        d = self.res["data"]
        return d[:, self.z] if d.ndim == 4 else d

    def update_noise_button(self):
        b = getattr(self, "b_noise", None)
        if b is None:
            return
        st = _core.AUTO
        b.setText(f"Noise: {_core.auto_short()}")
        how = (f"black = darkest {st['lo_p']:g} % of the pixels" if st["method"] == "percentile"
               else f"black = background level + {st['k']:g} \u00d7 background noise")
        b.setToolTip(f"Auto contrast (all modes): {how}; white = brightest "
                     f"{100 - st['hi_p']:.3g} % saturated.\nClick: presets and 'Auto Contrast "
                     "Settings\u2026' (algorithm, values of this image, adjustable)")

    def auto_samples(self):
        """[(channel name, 2D array)] the auto contrast uses (the crop, if there is one)."""
        if not self.res:
            return []
        img = self.plane2d()
        crop = self._crop_rect()
        if crop:
            x0, y0, x1, y1 = crop
            img = img[:, y0:y1, x0:x1]
        names = self.win.main_names()
        return [(names[c] if c < len(names) else f"C{c + 1}", img[c])
                for c in range(img.shape[0])]

    def auto_contrast(self, redraw=True, channel=None):
        """Auto contrast with background suppression (View › Auto Contrast Settings), from
        the analyzed area (the crop, if there is one)."""
        if not self.res:
            return
        res = [_core.auto_levels(a, info=True) for _, a in self.auto_samples()]
        new = [(lo, hi) for lo, hi, _, _ in res]
        info = [d for *_, d in res]
        if channel is None or len(self.ranges) != len(new):
            # channels excluded from auto contrast keep their range (first image: the range
            # of the Figure mode, if there is one)
            skip = self.win.auto_skip_list(len(new))
            old = self._last_ranges if len(self._last_ranges) == len(new) else []
            fig = list(self.win.disp) if self.win.n_ch == len(new) else []
            for c in range(len(new)):
                if not skip[c]:
                    continue
                keep = old[c] if old else (fig[c] if c < len(fig) and fig[c] else None)
                if keep:
                    new[c] = (float(keep[0]), float(keep[1]))
                    info[c] = None
            self.ranges = new
            self._last_ranges = list(new)
            self.auto_info = info
        else:
            self.ranges[channel] = new[channel]
            self._last_ranges = list(self.ranges)
            if len(getattr(self, "auto_info", [])) == len(info):
                self.auto_info[channel] = info[channel]
            else:
                self.auto_info = info
        if redraw:
            self.redraw()
            self._update_display_rows()

    def _toggle_channel(self, i, v):
        if i < len(self.visible):
            self.visible[i] = bool(v)
            self.redraw()
            self.update_profile()

    BASE_MAX = 2048          # larger images are shown reduced, full resolution when zoomed in

    def _composite(self, img):
        """(C, h, w) -> uint8 RGB with the channel colours (screen blend)."""
        h, w = img.shape[-2:]
        rgb = np.zeros((h, w, 3), np.float32)
        for c in range(img.shape[0]):
            if c < len(self.visible) and not self.visible[c]:
                continue
            lo, hi = self.ranges[c] if c < len(self.ranges) else (0, 1)
            n = np.clip((img[c].astype(np.float32) - lo) / max(hi - lo, 1e-9), 0, 1)
            col = np.asarray(self._color(c), np.float32)
            rgb = 1 - (1 - rgb) * (1 - n[..., None] * col)          # screen blend
        return (rgb * 255).astype(np.uint8)

    # ---------------------------------------------------------------- clipboard (Q)
    def copy_targets(self):
        if not self.res:
            return []
        names = self.win.main_names()
        n = self._nch()
        out = [(names[c] if c < len(names) else f"C{c + 1}", str(c)) for c in range(n)]
        out.append(("Merge (visible channels)", "comp"))
        out.append(("Image as shown (with overlay)", "view"))
        return out

    def copy_image(self, which):
        """Copies what is shown (which='view': visible channels + analysis overlay), one
        channel ('0', '1', ...), the merge ('comp') or every channel + merge ('row') - of the
        crop if there is one, at full resolution."""
        from . import clipboard as CB
        if not self.res:
            self.win.status("Open an image first", "warn")
            return
        img = self.plane2d()
        H, W = img.shape[-2:]
        crop = self._crop_rect()
        x0, y0, x1, y1 = crop if crop else (0, 0, W, H)
        part = img[:, y0:y1, x0:x1]
        names = self.win.main_names()
        info = self.res["info"]
        px = info.px_um if info.calibrated else None
        sb = self.win._sb_target() if self.win.A["copy_sb"].isChecked() and px else None

        def one(c):
            lo, hi = self.ranges[c] if c < len(self.ranges) else (0, 1)
            nrm = np.clip((part[c].astype(np.float32) - lo) / max(hi - lo, 1e-9), 0, 1)
            col = np.asarray(self._color(c), np.float32)
            return (nrm[..., None] * col * 255 + 0.5).astype(np.uint8)
        if which == "row":
            vis = [c for c in range(part.shape[0]) if c >= len(self.visible) or self.visible[c]]
            panels = [one(c) for c in vis] + ([self._composite(part)] if len(vis) > 1 else [])
            out = CB.copy_panels(panels, px, sb, self.win.sb_all)
            what = " | ".join([names[c] if c < len(names) else f"C{c + 1}" for c in vis]
                              + (["Merge"] if len(vis) > 1 else []))
        elif which in ("view", "comp"):
            rgb = self._composite(part)
            what = "Merge"
            if which == "view":
                kind, m = self._overlay_source()
                if kind is not None and self.cfg.get("show_mask"):
                    try:
                        rgb = CB.blend_overlay(rgb, self._overlay_rgba(kind, m, 1,
                                                                       (y0, y1, x0, x1)))
                        what = "image with overlay"
                    except Exception:
                        traceback.print_exc()
            out = CB.copy_panels([rgb], px, sb)
        else:
            c = int(which)
            out = CB.copy_panels([one(c)], px, sb)
            what = names[c] if c < len(names) else f"C{c + 1}"
        self.win._copied(what, out, bool(sb and sb.get("on")),
                         "crop" if crop else "whole image")

    def _base_step(self):
        H, W = self.res["data"].shape[-2:]
        return max(1, int(np.ceil(max(H, W) / self.BASE_MAX)))

    def redraw(self):
        if not self.res:
            return
        img = self.plane2d()
        H, W = img.shape[-2:]
        f = self._base_step()
        self.view.img.setImage(self._composite(img[:, ::f, ::f]), autoLevels=False, levels=(0, 255))
        self.view.img.setRect(QtCore.QRectF(0, 0, W, H))
        self._update_crop_dim()
        self._draw_overlay()
        self._update_detail()

    def _update_crop_dim(self):
        """Shades what is not analyzed: outside the crop, or outside the ROIs."""
        it = self.view.crop_dim
        if not self.res:
            it.setVisible(False)
            return
        H, W = self.res["data"].shape[-2:]
        crop = self._crop_rect()
        rois = self._area_rois() if self._where() == "rois" else []
        if not crop and not rois:
            it.setVisible(False)
            return
        full = QtGui.QPainterPath()
        full.addRect(QtCore.QRectF(0, 0, W, H))
        keep = QtGui.QPainterPath()
        keep.setFillRule(Qt.WindingFill)
        if crop:
            x0, y0, x1, y1 = crop
            keep.addRect(QtCore.QRectF(x0, y0, x1 - x0, y1 - y0))
            it.setBrush(QtGui.QColor(0, 0, 0, 150))
        else:
            for r in rois:
                pts = r.get("pts") or []
                if len(pts) < 2:
                    continue
                if r["type"] in ("rect", "ellipse"):
                    (ax, ay), (bx, by) = pts[0], pts[1]
                    rc = QtCore.QRectF(min(ax, bx), min(ay, by), abs(bx - ax), abs(by - ay))
                    one = QtGui.QPainterPath()
                    one.addRect(rc) if r["type"] == "rect" else one.addEllipse(rc)
                else:
                    one = QtGui.QPainterPath()
                    one.addPolygon(QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in pts]))
                    one.closeSubpath()
                keep = keep.united(one)
            it.setBrush(QtGui.QColor(0, 0, 0, 115))
        it.setPath(full.subtracted(keep))
        it.setVisible(True)

    def _overlay_source(self):
        """What is shown on top of the image: the result of the chosen analysis."""
        if self.res is None:
            return None, None
        t = self.cfg.get("task")
        st = self.step_of(t) if t else 0
        shape = self.res["data"].shape[1:]

        def plane(m):
            if m is None:
                return None
            if m.ndim == 3:
                return m[int(np.clip(self.z, 0, m.shape[0] - 1))]
            return m
        if t == "contacts":
            c = self.contacts
            if c is not None and c["a"].shape == shape:
                area = c.get("area")
                if area is None:
                    area = np.ones(shape[-2:], bool)
                return "contacts", tuple(plane(x) for x in (c["a"], c["b"], c["kept"], area))
            return None, None
        if t == "coloc":
            cp = self.coloc_px if (self.coloc_px is not None
                                   and self.coloc_px.shape == shape) else None
            m = self.mask if self.cfg.get("coloc_mask") else None
            if cp is None and m is None:
                return None, None
            return "coloc", (plane(cp), plane(m))
        if t in ("objects", "rim"):
            if t == "objects" and st >= 1 and self.labels is not None:
                return "labels", plane(self.labels)
            if t == "rim" and st >= 1 and self.rim is not None:
                return "rim", self.rim
            return ("mask", plane(self.mask)) if self.mask is not None else (None, None)
        if t == "measure" and self.cfg.get("meas_mask") and self.mask is not None:
            return "mask", plane(self.mask)
        if t == "count" and self.count_res is not None and \
                self.count_res["labels"].shape == shape[-2:]:
            return "count", self.count_res
        return None, None

    def _overlay_rgba(self, kind, m, step=1, region=None):
        if kind == "count":
            return CNT.overlay_rgba(m, step, region)
        if kind == "coloc":
            from scipy import ndimage as ndi
            cp, mk = m
            ref = cp if cp is not None else mk
            if region is not None:
                y0, y1, x0, x1 = region
                cp = cp[y0:y1, x0:x1] if cp is not None else None
                mk = mk[y0:y1, x0:x1] if mk is not None else None
            cp = cp[::step, ::step] if cp is not None else None
            mk = mk[::step, ::step] if mk is not None else None
            shp = (cp if cp is not None else mk).shape
            rgba = np.zeros(shp + (4,), np.uint8)
            if mk is not None:
                edge = mk & ~ndi.binary_erosion(mk, iterations=max(1, int(max(ref.shape) / 1200)))
                rgba[edge] = MASK_EDGE
            if cp is not None:
                rgba[cp] = (255, 255, 255, 235)
            return rgba
        if kind == "contacts":
            from scipy import ndimage as ndi
            parts = m
            if region is not None:
                y0, y1, x0, x1 = region
                parts = [x[y0:y1, x0:x1] for x in parts]
            a, b, kept, area = (x[::step, ::step] for x in parts)
            rgba = np.zeros(a.shape + (4,), np.uint8)
            it = max(1, int(max(a.shape) / 1200))
            for msk, ch in ((a, self.cfg["ct_a"]), (b, self.cfg["ct_b"])):
                edge = msk & ~ndi.binary_erosion(msk, iterations=it)
                col = [int(255 * v) for v in self._color(ch)]
                rgba[edge] = col + [235]
            ov = a & b
            rgba[ov & ~kept & area] = (255, 150, 0, 230)        # too small (inside the region)
            rgba[kept] = (255, 255, 255, 240)
            return rgba
        if kind == "rim":
            rim, ref = m
            if region is not None:
                y0, y1, x0, x1 = region
                rim, ref = rim[y0:y1, x0:x1], ref[y0:y1, x0:x1]
            rim, ref = rim[::step, ::step], ref[::step, ::step]
            rgba = np.zeros(rim.shape + (4,), np.uint8)
            rgba[ref] = (0, 230, 255, 70)
            rgba[rim] = (255, 60, 220, 170)
            return rgba
        if region is not None:
            y0, y1, x0, x1 = region
            m = m[y0:y1, x0:x1]
        m = m[::step, ::step]
        if kind == "labels":
            rng = np.random.default_rng(7)
            n = int(m.max()) if m.size else 0
            pal = np.zeros((n + 1, 4), np.uint8)
            pal[1:, :3] = rng.integers(60, 255, (n, 3))
            pal[1:, 3] = 130
            return pal[m]
        from scipy import ndimage as ndi
        rgba = np.zeros(m.shape + (4,), np.uint8)
        edge = m & ~ndi.binary_erosion(m, iterations=max(1, int(max(m.shape) / 1200)))
        rgba[m] = MASK_FILL
        rgba[edge] = MASK_EDGE
        return rgba

    def _legend(self, kind):
        def sq(col, text):
            c = "#%02x%02x%02x" % tuple(int(v) for v in col[:3])
            return f"<span style='color:{c}'>\u25a0</span> {text}"
        names = self.win.main_names() if self.res else []

        def nm(c):
            return names[c] if 0 <= c < len(names) else "?"
        if kind == "contacts":
            ca, cb = int(self.cfg["ct_a"]), int(self.cfg["ct_b"])
            return " &nbsp; ".join([
                sq((255, 255, 255), "contact sites"), sq((255, 150, 0), "too small"),
                sq([255 * v for v in self._color(ca)], f"outline {nm(ca)}"),
                sq([255 * v for v in self._color(cb)], f"outline {nm(cb)}")])
        if kind == "coloc":
            parts = [sq((255, 255, 255), "colocalized pixels")]
            if self.cfg.get("coloc_mask"):
                parts.append(sq(MASK_EDGE, "mask"))
            return " &nbsp; ".join(parts)
        if kind == "labels":
            return "coloured = one object each"
        if kind == "rim":
            return " &nbsp; ".join([sq((255, 60, 220), "rim"), sq((0, 230, 255), "reference")])
        if kind == "mask":
            return sq(MASK_EDGE, "mask (threshold)")
        if kind == "count":
            parts = [sq(CNT.COUNT_ALIVE, "counted" if not self.cfg.get("cnt_dead") else "alive")]
            if self.cfg.get("cnt_dead"):
                parts.append(sq(CNT.COUNT_DEAD, "dead"))
            return " &nbsp; ".join(parts)
        return ""

    def _draw_overlay(self):
        ov = self.view.overlay
        kind, m = self._overlay_source()
        self.view.lbl_legend.setText(self._legend(kind) if kind and self.cfg["show_mask"] else "")
        if kind is None or not self.cfg["show_mask"]:
            ov.setVisible(False)
            self.view.ov_det.setVisible(False)
            return
        H, W = self.res["data"].shape[-2:]
        f = self._base_step()
        ov.setImage(self._overlay_rgba(kind, m, f), autoLevels=False, levels=(0, 255))
        ov.setRect(QtCore.QRectF(0, 0, W, H))
        ov.setVisible(True)
        self._update_detail()

    def _update_detail(self):
        """Large images: render the visible area at full resolution when zoomed in."""
        v = self.view
        if not self.res or self._base_step() == 1:
            v.img_det.setVisible(False)
            v.ov_det.setVisible(False)
            return
        (xa, xb), (ya, yb) = v.vb.viewRange()
        dpr = v.gview.devicePixelRatioF()
        scale = v.vb.width() * dpr / max(xb - xa, 1e-9)        # screen px per image px
        f = self._base_step()
        if scale * f < 1.3:
            v.img_det.setVisible(False)
            v.ov_det.setVisible(False)
            return
        H, W = self.res["data"].shape[-2:]
        mx, my = (xb - xa) * 0.15, (yb - ya) * 0.15
        x0, x1 = max(0, int(xa - mx)), min(W, int(np.ceil(xb + mx)))
        y0, y1 = max(0, int(ya - my)), min(H, int(np.ceil(yb + my)))
        if x1 - x0 < 2 or y1 - y0 < 2:
            return
        step = max(1, int(1 / scale))
        img = self.plane2d()[:, y0:y1:step, x0:x1:step]
        rect = QtCore.QRectF(x0, y0, x1 - x0, y1 - y0)
        v.img_det.setImage(self._composite(img), autoLevels=False, levels=(0, 255))
        v.img_det.setRect(rect)
        v.img_det.setVisible(True)
        kind, m = self._overlay_source()
        if kind is not None and self.cfg["show_mask"]:
            v.ov_det.setImage(self._overlay_rgba(kind, m, step, (y0, y1, x0, x1)),
                              autoLevels=False, levels=(0, 255))
            v.ov_det.setRect(rect)
            v.ov_det.setVisible(True)
        else:
            v.ov_det.setVisible(False)

    def reset_view(self):
        if not self.res:
            return
        H, W = self.res["data"].shape[-2:]
        crop = self._crop_rect()
        if crop and self.tool != "crop":
            x0, y0, x1, y1 = crop
            self.view.vb.setRange(QtCore.QRectF(x0, y0, x1 - x0, y1 - y0), padding=0.04)
        else:
            self.view.vb.setRange(QtCore.QRectF(0, 0, W, H), padding=0.01)

    def zoom_crop(self):
        """Z: zoom to the crop (like in the Figure mode)."""
        crop = self._crop_rect() if self.res else None
        if not crop:
            self.win.status("No crop set \u2013 tick 'Crop' (F) and click the image", "warn")
            return
        x0, y0, x1, y1 = crop
        self.view.vb.setRange(QtCore.QRectF(x0, y0, x1 - x0, y1 - y0), padding=0.04)

    @property
    def busy(self):
        return bool(self._busy)

    def _start(self, name, fn, done, text):
        """Runs fn() in a thread; done(result) runs in the main thread if the result is
        still current (same image, no newer request of the same kind)."""
        tok = self._gen.get(name, 0) + 1
        self._gen[name] = tok
        self._busy[name] = text
        self._show_busy()
        res_ref = self.res

        def job():
            try:
                out = fn()
            except Exception as e:
                traceback.print_exc()
                out = e
            self.sig_async.emit(tok, name, (done, out, res_ref))
        threading.Thread(target=job, daemon=True, name=f"analyze-{name}").start()

    def _on_async(self, tok, name, payload):
        if tok != self._gen.get(name):
            return                          # a newer request of the same kind is running
        self._busy.pop(name, None)
        self._show_busy()
        done, out, res_ref = payload
        if res_ref is not self.res:
            return                          # image changed meanwhile
        if isinstance(out, Exception):
            self.win.status(f"{name.rstrip('+').capitalize()} failed: {out}", "err", 0)
            if name == "mask":
                self._after_mask = []
            return
        done(out)
        if name == "mask":
            todo, self._after_mask = self._after_mask, []
            for fn in todo:
                fn()

    def _show_busy(self):
        self.view.lbl_busy.setText(next(iter(self._busy.values()), ""))

    def _needs_mask(self, kind):
        return "mask" in kind

    def _when_mask_ready(self, fn):
        """Runs fn now, or after the mask that is currently computed."""
        if "mask" in self._busy or (self.mask is None and self.res is not None):
            self._after_mask.append(fn)
            if "mask" not in self._busy:
                self.update_mask()
            return False
        fn()
        return True

    # ================================================================ mask
    def update_mask(self):
        if not self.res:
            return
        d = self.res["data"]
        c = int(np.clip(self.cfg["mask_ch"], 0, d.shape[0] - 1))
        cfg = dict(self.cfg)
        img = d[c]
        crop = self._crop_rect()

        def fn():
            reg = None
            if crop:                  # threshold from the crop, mask only inside it
                reg = np.asarray(bcast(crop_mask(img.shape[-2:], crop), img.shape))
            m, t = A.make_mask(img, cfg["method"], cfg["value"], cfg["smooth"], cfg["min_size"],
                               cfg["fill"], region=reg)
            if reg is not None:
                m &= reg
            return m, t

        def done(out):
            self.mask, self.mask_thr = out
            info = self.res["info"]
            area = self.mask.sum() * info.px_um ** 2
            frac = 100 * self.mask.mean()
            unit = "\u00b5m\u00b2" if info.calibrated else "px"
            txt = f"Threshold {self.mask_thr:.1f}  \u00b7  {frac:.1f} % of the image"
            if self.mask.ndim == 2:
                txt += f"  \u00b7  {area:.1f} {unit}"
            for me in self.mask_editors:
                me.lbl.setText(txt)
                if self.cfg["method"] != "manual":
                    me.sp_value.setToolTip(f"Automatic threshold: {self.mask_thr:.1f}")
            self._draw_overlay()
            t = self.cfg.get("task")
            if not self._after_mask and t in ("objects", "rim", "coloc", "measure"):
                self.schedule_preview()
        self._start("mask", fn, done, "computing mask \u2026")

    def save_labels(self):
        """The objects map: every object with its number as pixel value (16 / 32 bit)."""
        if self.labels is None or not self.key:
            self.win.status("No objects yet \u2013 step 2 (Objects) counts them", "warn")
            return
        out = self._analysis_dir() / "Masks"
        out.mkdir(parents=True, exist_ok=True)
        path, p = self.key
        name = f"{Path(path).stem}_S{p + 1:03d}_{self.source}_objects.tif"
        info = self.res["info"]
        lab = self.labels
        lab = lab.astype(np.uint16) if lab.max() < 65536 else lab.astype(np.float32)
        save_tiff(out / name, lab[None] if lab.ndim == 2 else lab[:, None],
                  info.vx if info.calibrated else None, info.vy if info.calibrated else None,
                  info.vz if lab.ndim == 3 else None)
        self.win.status(f"Objects map saved: {name}", "ok", 8000)

    def save_mask(self):
        if self.mask is None or not self.key:
            self.win.status("No mask yet", "warn")
            return
        out = self._analysis_dir() / "Masks"
        out.mkdir(parents=True, exist_ok=True)
        path, p = self.key
        stem = Path(path).stem
        name = f"{stem}_S{p + 1:03d}_{self.source}_mask_{safe_name(self.win.main_names()[self.cfg['mask_ch']], 20)}.tif"
        info = self.res["info"]
        m = (self.mask.astype(np.uint8) * 255)
        save_tiff(out / name, m[None] if m.ndim == 2 else m[:, None],
                  info.vx if info.calibrated else None, info.vy if info.calibrated else None,
                  info.vz if m.ndim == 3 else None)
        self.win.status(f"Mask saved: {name}", "ok", 8000)

    def count_objects(self, add=True):
        if not self.res:
            return
        self._when_mask_ready(lambda: self._count_objects(add))

    def _count_objects(self, add=True):
        if self.mask is None:
            if add:
                self.win.status("No mask yet", "warn")
            return
        parts = self._parts()
        mask = self.mask
        data, info = self.res["data"], self.res["info"]
        names, bg_job = self.win.main_names(), self._bg_job()
        opts = {k: self.cfg.get(k, v) for k, v in A3.OBJECT_DEFAULTS.items()}
        base = self._row_base("Objects")
        three = mask.ndim == 3

        def fn():
            return A3.count_objects(data, mask, parts, info.px_um, info.z_um, names, bg_job(),
                                    opts)

        def done(out):
            lab, rows, summ = out
            n = len(rows)
            self.labels = lab
            self.rim = None
            self.lbl_obj_count.setText(f"{n} objects")
            if three:
                unit = "\u00b5m\u00b3" if info.calibrated else "voxels"
                vols = [r["volume_um3"] for r in rows]
                txt = f"<b>{n} objects (3D)</b>"
                if vols:
                    txt += (f", mean volume {np.mean(vols):.2f} {unit}, total "
                            f"{np.sum(vols):.1f} {unit}")
                    sph = [r["sphericity"] for r in rows if np.isfinite(r.get("sphericity",
                                                                              np.nan))]
                    if sph:
                        txt += f", mean sphericity {np.mean(sph):.2f}"
            else:
                unit = "\u00b5m\u00b2" if info.calibrated else "px"
                areas = [r["area_um2"] for r in rows]
                txt = f"<b>{n} objects</b>" + (
                    f", mean area {np.mean(areas):.2f} {unit}, total {np.sum(areas):.1f} {unit}"
                    if areas else "")
            self.lbl_obj.setText(txt + (f" in {len(parts)} ROIs" if len(parts) > 1 else ""))
            self._draw_overlay()
            if add:
                for r in rows:
                    self.results.append(dict(base, region=r.pop("region"), object=r.pop("id"),
                                             **r))
                self._refresh_table()
                self.view.tabs.setCurrentIndex(TAB_RESULTS)
                self.win.status(f"{n} objects added to the results", "ok", 8000)
        self._start("objects+" if add else "objects", fn, done, "counting objects \u2026")

    def rim_enrichment(self, add=True):
        if not self.res:
            return
        self._when_mask_ready(lambda: self._rim_enrichment(add))

    def _rim_enrichment(self, add=True):
        if self.mask is None:
            if add:
                self.win.status("No mask yet", "warn")
            return
        if self.mask.ndim == 3:
            self.lbl_rim.setText("Rim enrichment works on single planes and projections.")
            if add:
                self.win.status("Rim enrichment works on single planes and projections \u2013 "
                                "choose 'Current Z plane' or a projection", "warn", 8000)
            return
        parts = self._parts()
        mask = self.mask
        data, info = self.res["data"], self.res["info"]
        c = int(np.clip(self.cfg["rim_ch"], 0, data.shape[0] - 1))
        cfg = dict(self.cfg)
        bg_job = self._bg_job()
        names = self.win.main_names()
        base = self._row_base("Rim enrichment")

        def fn():
            bg = bg_job()
            bgc = bg[c] if bg is not None else 0.0
            rows_all, rim_all, ref_all = [], np.zeros(mask.shape, bool), np.zeros(mask.shape, bool)
            for nm, reg in parts:
                m = mask & reg if reg is not None else mask
                lab, n = A.label_objects(m, cfg["min_size"])
                rows, rim, ref = A.rim_enrichment(data[c], lab, info.px_um, cfg["rim_um"],
                                                  cfg["gap_um"], cfg["ref_um"], bgc)
                for r in rows:
                    r["region"] = nm
                rows_all += rows
                rim_all |= rim
                ref_all |= ref
            return rows_all, rim_all, ref_all

        def done(out):
            rows, rim, ref = out
            self.rim = (rim, ref)
            self.labels = None
            e = [r["enrichment (rim/reference)"] for r in rows
                 if np.isfinite(r["enrichment (rim/reference)"])]
            self.lbl_rim.setText(f"<b>{len(rows)} objects</b>" + (
                f": mean enrichment <b>{np.mean(e):.2f}</b> (median {np.median(e):.2f})"
                if e else ""))
            self._draw_overlay()
            if add:
                for r in rows:
                    self.results.append(dict(base, region=r.pop("region"), signal=names[c],
                                             mask=names[self.cfg["mask_ch"]],
                                             rim_um=cfg["rim_um"], gap_um=cfg["gap_um"],
                                             ref_um=cfg["ref_um"], **r))
                self._refresh_table()
                self.view.tabs.setCurrentIndex(TAB_RESULTS)
                self.win.status(f"Rim enrichment of {names[c]}: {len(rows)} objects added", "ok",
                                8000)
        self._start("rim+" if add else "rim", fn, done, "rim enrichment \u2026")

    # ================================================================ ROIs
    def set_tool(self, tool):
        prev, self.tool = self.tool, tool
        b = self.view.tool_buttons.get(tool)
        if b and not b.isChecked():
            b.setChecked(True)
        self._poly = []
        self.view.poly_preview.setData([], [])
        self.view.gview.setCursor(Qt.CrossCursor if tool not in ("pan", "crop") else
                                  Qt.PointingHandCursor if tool == "crop" else Qt.ArrowCursor)
        self._apply_edit_mode()
        self._sync_lines()
        if tool == "crop" and self.res is not None:
            # like the Figure mode: the whole image with the square; a new crop starts in the
            # middle of what is visible
            if self._crop_entry() is None:
                (xa, xb), (ya, yb) = self.view.vb.viewRange()
                self.place_crop((xa + xb) / 2, (ya + yb) / 2)
            elif self._where() != "crop":           # the crop tool = analyzing the crop
                self.cfg["where"], self.cfg["region"] = "crop", "image"
                self._show_crop_item()
                self._region_changed()
            H, W = self.res["data"].shape[-2:]
            self.view.vb.setRange(QtCore.QRectF(0, 0, W, H), padding=0.01)
        elif prev == "crop" and self.res is not None and self._crop_rect():
            self.zoom_crop()            # done with the crop: show it large
        if self.res is not None and hasattr(self, "lbl_crop"):
            self._refresh_region_info()
        tips = {"crop": "Crop: click the image to set the centre of the square, drag it to "
                        "move it, + / \u2212 change the size (size in \u00b5m on the left)",
                "rect": "Rectangle ROI: drag on the image (also inside other ROIs or the crop; "
                        "Move (V) moves existing ROIs)",
                "ellipse": "Ellipse ROI: drag on the image (Move (V) moves existing ROIs)",
                "poly": "Polygon ROI: click the corners, double-click to close",
                "line": "Line profile: drag a line across the structure"}
        if tool in tips and self.win.mode == "analyze":
            self.win.status(tips[tool], "info", 6000)

    def _apply_edit_mode(self, items=None):
        """While a drawing tool is active, a drag inside an existing ROI (or the crop) draws a
        new one instead of moving the old one; the handles still resize. Move tool: ROIs can
        be dragged."""
        movable = self.tool == "pan"
        if items is None:
            items = [it for _, it in getattr(self, "roi_items", [])]
        for it in items:
            try:
                it.translatable = movable
            except RuntimeError:
                pass

    def _roi_pen(self, role, sel=False):
        return pg.mkPen(ROI_COLORS.get(role, ROI_COLORS["measure"]), width=2.4 if sel else 1.5)

    def _make_item(self, r):
        t, pts = r["type"], r["pts"]
        crop = r.get("role") == "crop"
        if crop:
            pen = pg.mkPen(CROP_PEN, width=1.5, style=Qt.DashLine)
        else:
            pen = self._roi_pen("line" if t == "line" else r.get("role", "measure"))
        kw = dict(pen=pen, removable=True)
        if t in ("rect", "ellipse"):
            (x0, y0), (x1, y1) = pts
            pos, size = (min(x0, x1), min(y0, y1)), (max(abs(x1 - x0), 1), max(abs(y1 - y0), 1))
            item = RectROI(pos, size, **kw) if t == "rect" else EllipseROI(pos, size, **kw)
        elif t == "poly":
            item = pg.PolyLineROI([tuple(q) for q in pts], closed=True, **kw)
        else:
            item = pg.LineSegmentROI([tuple(q) for q in pts], **kw)
        item.setZValue(9 if crop else 10)
        item.sigRegionChangeFinished.connect(lambda it=item: self._roi_changed(it))
        if t == "line":
            item.sigRegionChanged.connect(lambda *_: self.update_profile())
        item.sigRemoveRequested.connect(lambda it=item: self.delete_roi(it))
        self._apply_edit_mode([item])
        self.view.vb.addItem(item)
        return item

    @staticmethod
    def _item_pts(t, item):
        if t in ("rect", "ellipse"):
            pos, size = item.pos(), item.size()
            return [(pos.x(), pos.y()), (pos.x() + size.x(), pos.y() + size.y())]
        pts = []
        for h in item.getHandles():
            q = item.mapToParent(h.pos())
            pts.append((q.x(), q.y()))
        return pts

    def _roi_list(self):
        if not self.key:
            return []
        return self.rois.setdefault(key_of(*self.key), [])

    def _clear_roi_items(self):
        for _, it in self.roi_items:
            try:
                self.view.vb.removeItem(it)
            except Exception:
                pass
        self.roi_items = []
        if self.crop_item is not None:
            try:
                self.view.vb.removeItem(self.crop_item)
            except Exception:
                pass
            self.crop_item = None

    def _sync_lines(self):
        """Lines (profiles) are only shown in the Line profile analysis."""
        on = self.cfg.get("task") == "profile" or self.tool == "line"
        for r, it in getattr(self, "roi_items", []):
            if r["type"] == "line":
                try:
                    it.setVisible(on)
                except RuntimeError:
                    pass

    def _load_rois(self):
        self._clear_roi_items()
        for r in self._roi_list():
            if r.get("role") != "crop":
                self.roi_items.append((r, self._make_item(r)))
        self._sync_lines()
        self._show_crop_item()
        self._refresh_roi_list()
        self._update_crop_dim()

    def _refresh_roi_list(self):
        lw = self.list_rois
        lw.blockSignals(True)
        lw.clear()
        info = self.res["info"] if self.res else None
        for r, _ in self.roi_items:
            txt = r["name"]
            if r["type"] != "line" and info is not None:
                a = A.roi_area_px((info.h, info.w), {"type": "polygon" if r["type"] == "poly" else r["type"],
                                                      "pts": r["pts"]})
                txt += f"   {a * info.px_um ** 2:.1f} µm²" if info.calibrated else f"   {a} px"
            if r.get("role") == "background":
                txt += "   (background)"
            it = QtWidgets.QListWidgetItem(txt)
            col = ROI_COLORS["line" if r["type"] == "line" else r.get("role", "measure")]
            it.setForeground(QtGui.QColor(*col))
            lw.addItem(it)
        lw.blockSignals(False)
        self._update_head()
        if self.win.mode == "analyze":
            self.win.explorer.refresh_badges()

    def _next_name(self, t):
        prefix = {"line": "Line", "rect": "ROI", "ellipse": "ROI", "poly": "ROI"}[t]
        used = {r["name"] for r in self._roi_list()}
        k = 1
        while f"{prefix} {k}" in used:
            k += 1
        return f"{prefix} {k}"

    def draw_start(self, tool, p):
        self._draw = {"type": tool, "p0": (p.x(), p.y()), "item": None}

    def draw_move(self, p):
        d = self._draw
        if d is None:
            return
        x0, y0 = d["p0"]
        pts = [(x0, y0), (p.x(), p.y())]
        if d["item"] is not None:
            self.view.vb.removeItem(d["item"])
        crop = d["type"] == "crop"
        tmp = {"type": "rect" if crop else d["type"], "pts": pts,
               "role": "crop" if crop else "measure"}
        if abs(p.x() - x0) + abs(p.y() - y0) < 2:
            d["item"] = None
            return
        d["item"] = self._make_item(tmp)
        d["pts"] = pts

    def draw_finish(self):
        d, self._draw = self._draw, None
        if d is None or d.get("item") is None:
            return
        self.view.vb.removeItem(d["item"])
        if d["type"] == "crop":
            self.set_crop(d["pts"])
        else:
            self._add_roi(d["type"], d["pts"])

    def poly_click(self, p, double):
        if double:
            if len(self._poly) >= 3:
                self._add_roi("poly", list(self._poly))
            self._poly = []
            self.view.poly_preview.setData([], [])
            return
        self._poly.append((p.x(), p.y()))
        xs = [q[0] for q in self._poly] + [self._poly[0][0]]
        ys = [q[1] for q in self._poly] + [self._poly[0][1]]
        self.view.poly_preview.setData(xs, ys)

    def _add_roi(self, t, pts):
        if not self.key:
            return
        if t == "line" and not self.cfg.get("profile_multi", False):
            old = [it for r, it in self.roi_items if r["type"] == "line"]
            for it in old:                      # one line at a time (unless 'keep several')
                self._remove_item(it)
        r = {"type": t, "pts": [tuple(map(float, q)) for q in pts], "name": self._next_name(t),
             "role": "measure"}
        self._roi_list().append(r)
        self.roi_items.append((r, self._make_item(r)))
        self._refresh_roi_list()
        self.list_rois.setCurrentRow(len(self.roi_items) - 1)
        if t == "line":
            if self.cfg.get("task") != "profile":
                self.set_task("profile")
            self.view.tabs.setCurrentIndex(TAB_PROFILE)
            self.update_profile()
        else:
            if self._where() != "rois" or self.cfg.get("where") != "rois":
                was = self._where()
                self.cfg["where"], self.cfg["region"] = "rois", self._roi_mode()
                self._show_crop_item()
                self._region_changed()
                if was != "rois":
                    self.win.status("ROI added \u2013 the analyses now use the ROIs (left: "
                                    "'Where to analyze')", "info", 6000)
            else:
                self._update_crop_dim()
                self._refresh_region_info()
                self.schedule_preview()
        self.win._save()

    # ---------------------------------------------------------------- crop
    def _crop_rect(self):
        """(x0, y0, x1, y1) of the crop that is analyzed, or None (also when 'Whole image' or
        'ROIs' is chosen: the crop is then kept, but not used)."""
        if not self.key or self._where() != "crop":
            return None
        rois = self.rois.get(key_of(*self.key), [])
        if self.res is not None:
            H, W = self.res["data"].shape[-2:]
        else:
            H = W = 10 ** 9
        return crop_of(rois, H, W)

    def _crop_entry(self):
        if not self.key:
            return None
        return next((r for r in self.rois.get(key_of(*self.key), [])
                     if r.get("role") == "crop"), None)

    def _px_um(self):
        info = self.res["info"] if self.res else None
        return float(info.px_um) if info is not None and info.calibrated and info.px_um else 1.0

    def _crop_box(self, cx, cy, side_um=None, entry=None):
        """Square crop of side_um (µm) around (cx, cy), kept inside the image -> pts.
        An old rectangular crop (DOMA 3.9.0, no side_um) keeps its width and height."""
        H, W = self.res["data"].shape[-2:]
        if side_um is None and entry is not None and "side_um" not in entry:
            (a0, b0), (a1, b1) = entry["pts"][0], entry["pts"][-1]
            w, h = min(abs(a1 - a0), W), min(abs(b1 - b0), H)
            x0 = float(np.clip(round(cx - w / 2), 0, W - w))
            y0 = float(np.clip(round(cy - h / 2), 0, H - h))
            return [(x0, y0), (x0 + w, y0 + h)], None
        side = float(side_um if side_um is not None else
                     (entry or {}).get("side_um", self.cfg.get("crop_um", 50.0)))
        x0, x1, y0, y1 = _core.roi_to_box({"cx": cx, "cy": cy, "side_um": side},
                                          self._px_um(), W, H)
        return [(float(x0), float(y0)), (float(x1), float(y1))], side

    def place_crop(self, cx, cy, side_um=None, commit=True):
        """Square crop centred at (cx, cy) (image pixels) - like the crop of the Figure mode.
        commit=False only moves the square on the screen (while dragging)."""
        if not self.key or not self.res:
            return
        old = self._crop_entry()
        if self.cfg.get("where") != "crop":           # placing a crop = analyzing the crop
            self.cfg["where"], self.cfg["region"] = "crop", "image"
        pts, side = self._crop_box(cx, cy, side_um, old)
        (x0, y0), (x1, y1) = pts
        entry = {"type": "rect", "pts": pts, "name": "Crop", "role": "crop",
                 "cx": (x0 + x1) / 2, "cy": (y0 + y1) / 2}
        if side is not None:
            entry["side_um"] = side
        lst = [r for r in self._roi_list() if r.get("role") != "crop"]
        lst.insert(0, entry)
        self.rois[key_of(*self.key)] = lst
        self._show_crop_item()
        self._update_crop_dim()
        if commit:
            self._crop_timer.start()
        elif old is None:
            self._sync_crop_widgets()

    def set_crop(self, pts):
        """Crop from two corners (old API, tests): a square around their centre, with the
        larger side of the rectangle as edge length."""
        if not self.key or not pts or not self.res:
            return
        (x0, y0), (x1, y1) = pts[0], pts[-1]
        side = max(abs(x1 - x0), abs(y1 - y0)) * self._px_um()
        self._set_crop_size(side)
        self.place_crop((x0 + x1) / 2, (y0 + y1) / 2, side)

    def _set_crop_size(self, side):
        self.cfg["crop_um"] = round(float(side), 1)
        self.sp_crop.blockSignals(True)
        self.sp_crop.setValue(self.cfg["crop_um"])
        self.sp_crop.blockSignals(False)

    def crop_hit(self, x, y):
        c = self._crop_rect()
        return bool(c) and c[0] <= x <= c[2] and c[1] <= y <= c[3]

    def crop_click(self, p):
        """Crop tool: a click sets the centre of the crop (creates it if needed)."""
        self.place_crop(p.x(), p.y())
        self._refresh_region_info()

    def crop_drag(self, p0, p, finish):
        """Crop tool: drag the square (it follows the mouse, stays inside the image)."""
        e = self._crop_entry()
        if e is None:
            return
        if self._crop_drag0 is None:
            (x0, y0), (x1, y1) = e["pts"][0], e["pts"][-1]
            self._crop_drag0 = ((x0 + x1) / 2, (y0 + y1) / 2)
        cx, cy = self._crop_drag0
        self.place_crop(cx + p.x() - p0.x(), cy + p.y() - p0.y(), commit=finish)
        if finish:
            self._crop_drag0 = None

    def _on_crop_check(self, on):
        if on and self._crop_entry() is None:
            self.set_tool("crop")
        elif not on and self._crop_entry() is not None:
            self.remove_crop()

    def _on_crop_size(self, v):
        self.cfg["crop_um"] = float(v)
        e = self._crop_entry()
        if e is not None and self.res and self._where() == "crop":
            (x0, y0), (x1, y1) = e["pts"][0], e["pts"][-1]
            self.place_crop((x0 + x1) / 2, (y0 + y1) / 2, float(v))
            self._refresh_region_info()
        self.win._save()

    def change_crop_size(self, factor):
        """+ / - : crop larger / smaller (like in the Figure mode)."""
        self.sp_crop.setValue(max(1.0, round(float(self.cfg.get("crop_um", 50.0)) * factor, 1)))
        if self._crop_entry() is None:
            self.win.status(f"Crop size {self.sp_crop.value():g}{self.sp_crop.suffix()} \u2013 "
                            "click the image with the crop tool (F) to place it", "info", 5000)

    def crop_from_figure(self):
        w = self.win
        if not getattr(w, "roi_on", False):
            self.win.status("The Figure mode has no crop \u2013 set one there first, or choose "
                            "'Crop' and click the image", "warn", 6000)
            return
        if not self.res:
            return
        self._set_crop_size(float(w.side_um))
        self.place_crop(float(w.roi_cx), float(w.roi_cy), float(w.side_um))
        self._refresh_region_info()
        self.win.status(f"Crop of the Figure mode: {w.side_um:g} \u00b5m square", "ok", 5000)

    def _sync_crop_widgets(self):
        on = self._crop_entry() is not None
        self.ck_crop.blockSignals(True)
        self.ck_crop.setChecked(on)
        self.ck_crop.blockSignals(False)
        info = self.res["info"] if self.res else None
        unit = " px" if info is not None and not info.calibrated else " \u00b5m"
        if self.sp_crop.suffix() != unit:
            self.sp_crop.setSuffix(unit)
        e = self._crop_entry()
        val = float(e["side_um"]) if e is not None and "side_um" in e else \
            float(self.cfg.get("crop_um", 50.0))
        if abs(self.sp_crop.value() - val) > 1e-6:
            self.sp_crop.blockSignals(True)
            self.sp_crop.setValue(val)
            self.sp_crop.blockSignals(False)
        self.b_crop_fig.setEnabled(bool(getattr(self.win, "roi_on", False)))

    def _show_crop_item(self):
        """The dashed square of the crop (a plain graphics item: the crop tool moves it)."""
        e = self._crop_entry() if self._where() == "crop" else None
        if e is None:
            if self.crop_item is not None:
                self.view.vb.removeItem(self.crop_item)
                self.crop_item = None
            return
        (x0, y0), (x1, y1) = e["pts"][0], e["pts"][-1]
        if self.crop_item is None:
            it = QtWidgets.QGraphicsRectItem()
            pen = pg.mkPen(CROP_PEN, width=1.6, style=Qt.DashLine)
            pen.setCosmetic(True)
            it.setPen(pen)
            it.setZValue(9)
            self.view.vb.addItem(it)
            self.crop_item = it
        self.crop_item.setRect(QtCore.QRectF(min(x0, x1), min(y0, y1), abs(x1 - x0),
                                             abs(y1 - y0)))

    def remove_crop(self):
        if not self.key:
            return
        self.rois[key_of(*self.key)] = [r for r in self._roi_list() if r.get("role") != "crop"]
        if self.cfg.get("where") == "crop":
            self.cfg["where"], self.cfg["region"] = "image", "image"
        self._crop_timer.stop()
        self._show_crop_item()
        self._crop_changed()
        if self.tool == "crop":
            self.set_tool("pan")
        self.reset_view()

    def _crop_changed(self):
        """The crop of this image was set, moved, resized or removed: new results."""
        self._update_crop_dim()
        self._clear_results()
        self._refresh_region_info()
        self._refresh_roi_list()
        self.update_mask()
        self.schedule_preview()
        self.win._save()

    def _roi_changed(self, item):
        if item is not None and item is self.crop_item:
            for r in self._roi_list():
                if r.get("role") == "crop":
                    r["pts"] = [tuple(map(float, q)) for q in self._item_pts("rect", item)]
            self._update_crop_dim()
            self._clear_results()
            self._refresh_region_info()
            self.update_mask()
            self.schedule_preview()
            self.win._save()
            return
        for r, it in self.roi_items:
            if it is item:
                r["pts"] = [tuple(map(float, q)) for q in self._item_pts(r["type"], item)]
        self._refresh_roi_list()
        self._refresh_region_info()
        self.update_profile()
        self.schedule_preview()
        self.win._save()

    def _remove_item(self, item):
        for k, (r, it) in enumerate(self.roi_items):
            if it is item:
                try:
                    self.view.vb.removeItem(it)
                except Exception:
                    pass
                self.roi_items.pop(k)
                try:
                    self._roi_list().remove(r)
                except ValueError:
                    pass
                return True
        return False

    def _escape(self):
        """Esc: stop drawing (back to Move) – a second Esc leaves the line profile."""
        if self._draw is not None or self._poly:
            self._draw = None
            self._poly = []
            self.view.poly_preview.setData([], [])
        if self.tool not in ("pan", "crop"):
            self.set_tool("pan")
            self.win.status("Move tool (V) – drawing stopped", "info", 2500)
        elif self.cfg.get("task") == "profile":
            self.set_task_none()

    def set_task_none(self):
        self.cfg["task"] = None
        self._show_task(None)
        self._sync_lines()
        self._draw_overlay()

    def remove_lines(self, all_=False):
        """Removes the line of the profile (all lines of this image with all_)."""
        lines = [(r, it) for r, it in self.roi_items if r["type"] == "line"]
        if not lines:
            self.win.status("This image has no line", "info", 3000)
            return
        if not all_:
            cur = self._current_line()
            lines = [cur] if cur else lines[-1:]
        for _r, it in lines:
            self._remove_item(it)
        self._refresh_roi_list()
        self.update_profile()
        self.win._save()
        self.win.status(f"{len(lines)} line{'s' if len(lines) != 1 else ''} removed", "ok",
                        3000)

    def delete_roi(self, item=None):
        if item is not None and item is self.crop_item:
            self.remove_crop()
            return
        if item is None:
            row = self.list_rois.currentRow()
            if not (0 <= row < len(self.roi_items)):
                if not self.roi_items:
                    self.win.status("Nothing to delete – this image has no ROI or line",
                                    "info", 3000)
                    return
                row = len(self.roi_items) - 1         # the last one drawn
            item = self.roi_items[row][1]
        self._remove_item(item)
        self._refresh_roi_list()
        self._refresh_region_info()
        self.update_profile()
        self.schedule_preview()
        self.win._save()

    def clear_rois(self):
        if not self.roi_items or not self.key:
            return
        crop = [r for r in self._roi_list() if r.get("role") == "crop"]
        self.rois[key_of(*self.key)] = crop
        self._load_rois()
        self._refresh_region_info()
        self.update_profile()
        self.schedule_preview()
        self.win._save()

    def copy_rois_to_all(self):
        rois = [dict(r) for r in self._roi_list() if r["type"] != "line"]
        if not rois:
            self.win.status("This image has no crop or ROIs", "warn")
            return
        n = 0
        for it in self.win.items:
            k = key_of(*it)
            if it != self.key:
                self.rois[k] = [dict(r) for r in rois]
                n += 1
        self.win._save()
        self.win.status(f"Crop and ROIs copied to {n} other images (positions in pixels)", "ok")

    def _highlight_roi(self, row):
        for k, (r, it) in enumerate(self.roi_items):
            role = "line" if r["type"] == "line" else r.get("role", "measure")
            it.setPen(self._roi_pen(role, k == row))
        if 0 <= row < len(self.roi_items) and self.roi_items[row][0]["type"] == "line":
            self.update_profile()

    def _roi_menu(self, pos):
        row = self.list_rois.indexAt(pos).row()
        if not (0 <= row < len(self.roi_items)):
            return
        r, it = self.roi_items[row]
        m = QtWidgets.QMenu(self.list_rois)
        m.addAction("Rename…", lambda: self._rename_roi(row))
        if r["type"] != "line":
            if r.get("role") == "background":
                m.addAction("Use for measurements", lambda: self._set_role(row, "measure"))
            else:
                m.addAction("Use as background", lambda: self._set_role(row, "background"))
        m.addSeparator()
        m.addAction(icon("trash", 16), "Delete", lambda: self.delete_roi(it))
        m.exec(self.list_rois.viewport().mapToGlobal(pos))

    def _rename_roi(self, row):
        r = self.roi_items[row][0]
        text, ok = QtWidgets.QInputDialog.getText(self.win, "Rename ROI", "Name:", text=r["name"])
        if ok and text.strip():
            r["name"] = text.strip()
            self._refresh_roi_list()
            self.win._save()

    def _set_role(self, row, role):
        r, it = self.roi_items[row]
        r["role"] = role
        it.setPen(self._roi_pen(role))
        self._refresh_roi_list()
        self.win._save()

    def _area_rois(self, role="measure"):
        return [r for r, _ in self.roi_items if r["type"] != "line" and r.get("role", "measure") == role]

    def _has_rois(self):
        return bool(self._area_rois())

    @staticmethod
    def _as_analysis_roi(r):
        return {"type": "polygon" if r["type"] == "poly" else r["type"], "pts": r["pts"]}

    # ================================================================ regions
    def _region_kind(self):
        if self._where() != "rois" or not self._area_rois():
            return "image"
        return self._roi_mode()

    def _parts(self, with_mask=None):
        """[(name, region)] that are analyzed: crop / ROIs (from the left panel), optionally
        only inside the mask. region is a boolean (H, W) array, or None = everything."""
        rois = [(r["name"], self._as_analysis_roi(r)) for r in self._area_rois()]
        return region_parts(self.res["data"].shape[1:], self._region_kind(), rois,
                            self._crop_rect(), with_mask)

    def _analysis_rois(self, role="measure"):
        return [self._as_analysis_roi(r) for r in self._area_rois(role)]

    def _bg_job(self):
        """Callable that returns the per-channel background (runs in a worker thread)."""
        mode = self.cfg["bg"]
        d = self.res["data"]
        if mode == "roi":
            bg = self._analysis_rois("background")
            if not bg:
                self.win.status("No background ROI \u2013 right-click a ROI in the list "
                                "\u203a 'Use as background'", "warn", 8000)
                return lambda: None

            def job():
                m2 = A.roi_mask(d.shape[-2:], bg)
                reg = np.broadcast_to(m2, d.shape[1:]) if d.ndim == 4 else m2
                return A.background_values(d, "roi", 0, reg)
            return job
        val = self.cfg["bg_value"]
        return lambda: A.background_values(d, mode, val, None)

    def _background(self):
        return self._bg_job()()

    def _row_base(self, what):
        path, p = self.key
        m = image_meta(self.win, path, p)
        info = self.res["info"] if self.res else None
        tp = f" T{self.t + 1}" if info is not None and getattr(info, "n_t", 1) > 1 else ""
        return dict(m, file=Path(path).name, series=p + 1,
                    source=dict(A.SOURCES)[self.source]
                    + (f" Z{self.z + 1}" if self.source == "plane" else "") + tp,
                    analysis=what)

    # ================================================================ colocalization
    def compute_coloc(self, add=True):
        if not self.res:
            return
        d = self.res["data"]
        if d.shape[0] < 2:
            if add:
                self.win.status("Colocalization needs two channels", "warn")
            return
        if int(self.cfg["ch_a"]) == int(self.cfg["ch_b"]):
            if add:
                self.win.status("Choose two different channels for A and B", "warn")
            return
        if self.cfg.get("coloc_mask"):
            self._when_mask_ready(lambda: self._compute_coloc(add))
        else:
            self._compute_coloc(add)

    def _compute_coloc(self, add):
        d = self.res["data"]
        ca, cb = int(self.cfg["ch_a"]), int(self.cfg["ch_b"])
        mask = self.mask if self.cfg.get("coloc_mask") else None
        if self.cfg.get("coloc_mask") and mask is None:
            return
        parts = self._parts(with_mask=mask)
        thr = self.cfg["thr"]
        ta = self.cfg["thr_a"] if thr == "manual" else None
        tb = self.cfg["thr_b"] if thr == "manual" else None
        auto = "otsu" if thr == "otsu" else "costes"
        a_img, b_img = d[ca], d[cb]
        shape = a_img.shape
        names = self.win.main_names()
        base = self._row_base("Colocalization")

        def fn():
            res, regs = [], []
            cpx = np.zeros(shape, bool)
            for nm, reg in parts:
                r = bcast(reg, shape)
                rr = A.colocalization(a_img, b_img, r, ta, tb, auto=auto)
                res.append((nm, rr))
                regs.append(r)
                ta_, tb_ = rr.get("thr_a"), rr.get("thr_b")
                if ta_ is not None and tb_ is not None and np.isfinite(ta_) and np.isfinite(tb_):
                    sel = (a_img > ta_) & (b_img > tb_)
                    if r is not None:
                        sel &= r
                    cpx |= sel
            union = None if any(r is None for r in regs) else np.logical_or.reduce(
                [np.asarray(r) for r in regs])
            return res, A.scatter_hist(a_img, b_img, union, 256), cpx

        def done(out):
            res, hist, cpx = out
            r = res[0][1]
            self.coloc = r
            self.coloc_px = cpx
            for k, lab in self.coloc_labels.items():
                v = r.get(k, np.nan)
                lab.setText("\u2013" if v is None or not np.isfinite(v) else f"{v:.3f}")
            extra = f"  \u00b7  shown: {res[0][0]} (of {len(res)} ROIs)" if len(res) > 1 else ""
            self.lbl_coloc.setText(f"A = {names[ca]}, B = {names[cb]}  \u00b7  thresholds "
                                   f"{r['thr_a']:.1f} / {r['thr_b']:.1f} "
                                   f"({dict(AUTO_THR).get(r['thr_method'], r['thr_method'])})"
                                   f"  \u00b7  {r['n_pixels']:,} px".replace(",", "\u2009") + extra)
            if thr != "manual":
                for sp, v in ((self.sp_ta, r["thr_a"]), (self.sp_tb, r["thr_b"])):
                    sp.blockSignals(True)
                    sp.setValue(v)
                    sp.blockSignals(False)
            self._update_scatter(hist, r)
            self._draw_overlay()
            if add:
                for nm, rr in res:
                    row = dict(base, A=names[ca], B=names[cb], region=nm,
                               in_mask=names[self.cfg["mask_ch"]] if mask is not None else "")
                    for k in ("pearson", "spearman", "manders_m1", "manders_m2", "overlap",
                              "pearson_above", "thr_a", "thr_b", "thr_method", "n_pixels"):
                        row[k] = rr.get(k)
                    self.results.append(row)
                self._refresh_table()
                self.view.tabs.setCurrentIndex(TAB_RESULTS)
                if len(res) == 1:
                    self.win.status(f"Pearson r = {r['pearson']:.3f}, M1 = {r['manders_m1']:.3f}, "
                                    f"M2 = {r['manders_m2']:.3f} \u2013 added to the results",
                                    "ok", 10000)
                else:
                    pv = [x[1]["pearson"] for x in res if np.isfinite(x[1]["pearson"])]
                    self.win.status(f"{len(res)} ROIs added: mean Pearson r = {np.mean(pv):.3f}"
                                    if pv else f"{len(res)} ROIs", "ok", 10000)
        self._start("coloc+" if add else "coloc", fn, done, "colocalization \u2026")

    # ================================================================ contact sites
    def _ct_check(self, quiet=False):
        d = self.res["data"]
        if d.shape[0] < 2:
            if not quiet:
                self.win.status("Contact sites need two channels", "warn")
            return False
        if int(self.cfg["ct_a"]) == int(self.cfg["ct_b"]):
            if not quiet:
                self.win.status("Choose two different channels for A and B", "warn")
            return False
        return True

    def compute_contacts(self, add=True):
        """Contact sites between the channels A and B (Fiji macro equivalent). add=False only
        updates the display (live preview while the settings are changed)."""
        if not self.res or not self._ct_check(quiet=not add):
            return
        d, info = self.res["data"], self.res["info"]
        cfg = dict(self.cfg)
        ca, cb = int(cfg["ct_a"]), int(cfg["ct_b"])
        a_img, b_img = d[ca], d[cb]
        parts = self._parts()
        crop = self._crop_rect()
        voxel = (info.z_um, info.px_um, info.px_um)
        names = self.win.main_names()
        base = self._row_base("Contact sites")
        key = "_ct_cancel_add" if add else "_ct_cancel"
        if getattr(self, key, None) is not None:
            getattr(self, key).set()                # a newer request replaces the running one
        cancel = threading.Event()
        setattr(self, key, cancel)

        def fn():
            res = contacts_in(a_img, b_img, crop, cfg, voxel, cancel)
            if res is None:
                return None
            rows, kept_all, area = [], None, None
            for nm, reg in parts:
                row, kept = CT.quantify(res["mask_a"], res["mask_b"], reg, cfg["ct_min"],
                                        res["unit"])
                rows.append((nm, row))
                kept_all = kept if kept_all is None else (kept_all | kept)
                if reg is not None:
                    r = bcast(reg, kept.shape)
                    area = r if area is None else (area | r)
            if any(reg is None for _, reg in parts):
                area = None
            return res, rows, kept_all, area

        def done(out):
            if out is None:
                return
            res, rows, kept, area = out
            self.contacts = {"a": res["mask_a"], "b": res["mask_b"], "kept": kept, "res": res,
                             "area": area, "cfg": cfg, "key": self.key, "source": self.source}
            self.labels, self.rim = None, None
            sett = CT.settings_row(res, cfg["ct_ma"], cfg["ct_mb"], cfg["ct_roll"],
                                   cfg["ct_sigma"], cfg["ct_min"])
            dims = sett.pop("dims")
            nm0, r0 = rows[0]
            d3 = dims == "3D"
            u = "\u00b5m\u00b3" if d3 else "\u00b5m\u00b2"
            sk = "volume_um3" if d3 else "area_um2"
            if not info.calibrated:
                u = "vox" if d3 else "px"

            def f(v, p=3):
                return "\u2013" if v is None or not np.isfinite(v) else f"{v:.{p}g}"
            self.lbl_ct_thr.setText(f"Thresholds: A \u2265 {f(sett['thr_A'], 6)} ({cfg['ct_ma']}), "
                                    f"B \u2265 {f(sett['thr_B'], 6)} ({cfg['ct_mb']})")
            self.lbl_ct_count.setText(f"{r0['n_contact_sites']} sites")
            L = self.ct_labels
            L["n"].setText(str(r0["n_contact_sites"]))
            L["area"].setText(f"{f(r0['contact_' + sk])} {u}")
            L["pa"].setText(f"{f(r0['pct_A_in_contact'])} %")
            L["pb"].setText(f"{f(r0['pct_B_in_contact'])} %")
            txt = (f"{dims} \u00b7 A = {names[ca]} {f(r0['A_' + sk])} {u} \u00b7 B = {names[cb]} "
                   f"{f(r0['B_' + sk])} {u} \u00b7 sites \u2265 {cfg['ct_min']} "
                   f"{'vox' if d3 else 'px'} \u00b7 thresholds {f(sett['thr_A'], 6)} / "
                   f"{f(sett['thr_B'], 6)} ({cfg['ct_ma']} / {cfg['ct_mb']})")
            if len(rows) > 1:
                txt = f"Shown: <b>{nm0}</b> (all {len(rows)} regions go into the results) " \
                      f"\u00b7 " + txt
            self.lbl_ct.setText(txt)
            self._draw_overlay()
            if add:
                for nm, row in rows:
                    self.results.append(dict(base, A=names[ca], B=names[cb], region=nm,
                                             dims=dims, **row, **sett))
                self._refresh_table()
                self.view.tabs.setCurrentIndex(TAB_RESULTS)
                self.win.status(f"{r0['n_contact_sites']} contact sites, "
                                f"{f(r0['pct_A_in_contact'])} % of {names[ca]} and "
                                f"{f(r0['pct_B_in_contact'])} % of {names[cb]} in contact"
                                + (f" ({len(rows)} ROIs)" if len(rows) > 1 else "")
                                + "  \u00b7  white = counted, orange = too small", "ok", 10000)
        self._start("contacts+" if add else "contacts", fn, done, "contact sites \u2026")

    def save_contact_qc(self):
        c = self.contacts
        if c is None or c.get("key") != self.key:
            self.win.status("Compute the contact sites first (K)", "warn")
            return
        out = self._analysis_dir() / "Contact_sites_QC"
        out.mkdir(parents=True, exist_ok=True)
        path, p = self.key
        info = self.res["info"]
        base = qc_base(path, p, self.res.get("n_series", 1), c["source"],
                       self.z if c["source"] == "plane" else None,
                       self.t if getattr(self.res["info"], "n_t", 1) > 1 else None)
        files = write_qc(out, base, c["a"], c["b"], c["kept"], info)
        self.win.status(f"QC images saved: {', '.join(Path(f).name for f in files)}", "ok", 10000)

    def _update_scatter(self, hist, r):
        h, ra, rb = hist
        v = self.view
        v.scatter_img.setImage(h, autoLevels=True)
        v.scatter_img.setRect(QtCore.QRectF(ra[0], rb[0], ra[1] - ra[0], rb[1] - rb[0]))
        names = self.win.main_names()
        v.scatter.setLabel("bottom", f"A: {names[self.cfg['ch_a']]}")
        v.scatter.setLabel("left", f"B: {names[self.cfg['ch_b']]}")
        v.thr_a_line.setPos(r["thr_a"])
        v.thr_b_line.setPos(r["thr_b"])
        v.thr_a_line.setVisible(True)
        v.thr_b_line.setVisible(True)
        if "slope" in r:
            xs = np.array(ra)
            v.fit_line.setData(xs, r["slope"] * xs + r["intercept"])
            v.fit_line.setVisible(True)
        else:
            v.fit_line.setVisible(False)
        v.scatter.setXRange(*ra, padding=0.02)
        v.scatter.setYRange(*rb, padding=0.02)

    # ================================================================ measure
    def measure(self, add=True):
        if not self.res:
            return
        if self.cfg.get("meas_mask"):
            self._when_mask_ready(lambda: self._measure(add))
        else:
            self._measure(add)

    def _measure(self, add=True):
        d = self.res["data"]
        info = self.res["info"]
        px_area = info.px_um ** 2
        if d.ndim == 4:
            px_area *= info.z_um          # voxel volume (\u00b5m\u00b3)
        mask = self.mask if self.cfg.get("meas_mask") else None
        if self.cfg.get("meas_mask") and mask is None:
            return
        parts = self._parts(with_mask=mask)
        bg_job = self._bg_job()
        names = self.win.main_names()
        shape = d.shape[1:]
        base = self._row_base("Intensity")

        def fn():
            bg = bg_job()
            rows = []
            for name, reg in parts:
                r = np.ones(shape, bool) if reg is None else bcast(reg, shape)
                rows.append((name, A.measure_region(d, r, px_area, names, bg)))
            return rows, bg

        def done(out):
            rows, bg = out
            t = self.tbl_meas
            t.clear()
            unit = "\u00b5m\u00b3" if d.ndim == 4 else "\u00b5m\u00b2"
            t.setColumnCount(5)
            t.setHorizontalHeaderLabels(["Region", f"Size ({unit})", "Channel", "Mean",
                                         "IntDen"])
            t.setRowCount(len(rows) * len(names))
            k = 0
            for name, row in rows:
                for j0, nm in enumerate(names):
                    vals = (name if j0 == 0 else "",
                            _fmt(row.get("area_um2")) if j0 == 0 else "", nm,
                            _fmt(row.get(f"{nm} mean")), _fmt(row.get(f"{nm} intden")))
                    for j, v in enumerate(vals):
                        t.setItem(k, j, QtWidgets.QTableWidgetItem(str(v)))
                    k += 1
            t.resizeColumnsToContents()
            if add:
                for name, row in rows:
                    row.pop("id", None)
                    o = dict(base, region=name, **row)
                    if d.ndim == 4:
                        o["volume_um3"] = o.pop("area_um2")
                    if mask is not None:
                        o["in_mask"] = names[self.cfg["mask_ch"]]
                    if bg is not None:
                        o["background"] = ", ".join(f"{v:.1f}" for v in bg)
                    self.results.append(o)
                self._refresh_table()
                self.view.tabs.setCurrentIndex(TAB_RESULTS)
                self.win.status(f"Measured {len(rows)} region(s) \u2013 added to the results",
                                "ok")
        self._start("measure+" if add else "measure", fn, done, "measuring \u2026")

    # ================================================================ line profile
    def _current_line(self):
        lines = [(k, r, it) for k, (r, it) in enumerate(self.roi_items) if r["type"] == "line"]
        if not lines:
            return None
        row = self.list_rois.currentRow()
        for k, r, it in lines:
            if k == row:
                return r, it
        return lines[-1][1], lines[-1][2]

    def update_profile(self):
        v = self.view
        v.profile.clear()
        if v.profile.plotItem.legend is not None:
            v.profile.plotItem.legend.clear()
        cur = self._current_line()
        if not self.res or cur is None:
            v.lbl_profile.setText("Draw a line (L) to see the intensity profile.")
            self._profile = None
            return
        r, it = cur
        pts = self._item_pts("line", it)
        info = self.res["info"]
        dist, vals = A.line_profile(self.plane2d(), pts[0], pts[1], v.sp_width.value(), info.px_um)
        names = self.win.main_names()
        if v.ck_norm.isChecked():
            mn = vals.min(axis=1, keepdims=True)
            mx = vals.max(axis=1, keepdims=True)
            vals = (vals - mn) / np.maximum(mx - mn, 1e-9)
        for c in range(vals.shape[0]):
            if c < len(self.visible) and not self.visible[c]:
                continue
            col = tuple(int(255 * x) for x in self._color(c))
            if sum(col) < 150:
                col = (200, 200, 200)
            v.profile.plot(dist, vals[c], pen=pg.mkPen(col, width=1.6), name=names[c])
        unit = "µm" if info.calibrated else "px"
        v.lbl_profile.setText(f"{r['name']}: {dist[-1]:.2f} {unit}"
                              + ("" if self.source != "stack" else f", plane Z{self.z + 1}"))
        self._profile = (r["name"], dist, vals, names)

    def save_profile(self):
        if not getattr(self, "_profile", None):
            self.win.status("Draw a line first (L)", "warn")
            return
        name, dist, vals, names = self._profile
        path, p = self.key
        out = self._analysis_dir() / "Profiles"
        out.mkdir(parents=True, exist_ok=True)
        f = out / f"{Path(path).stem}_S{p + 1:03d}_{safe_name(name, 30)}_profile.csv"
        with open(f, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["distance_um"] + list(names))
            for i in range(len(dist)):
                w.writerow([f"{dist[i]:.4f}"] + [f"{vals[c][i]:.4f}" for c in range(vals.shape[0])])
        self.win.status(f"Profile saved: {f.name}", "ok", 8000)

    # ================================================================ results table
    def _refresh_table(self):
        t = self.table
        cols = []
        for r in self.results:
            for k in r:
                if k not in cols:
                    cols.append(k)
        t.clear()
        t.setColumnCount(len(cols))
        t.setRowCount(len(self.results))
        t.setHorizontalHeaderLabels(cols)
        for i, r in enumerate(self.results):
            for j, c in enumerate(cols):
                v = r.get(c, "")
                t.setItem(i, j, QtWidgets.QTableWidgetItem(_fmt(v)))
        t.resizeColumnsToContents()
        if self.results:
            t.scrollToBottom()
        self.lbl_results.setText(f"{len(self.results)} rows" if self.results else
                                 "Every 'Add to results' adds rows here.")
        self.view.tabs.setTabText(TAB_RESULTS, f"Results ({len(self.results)})"
                                  if self.results else "Results")
        self.win.tables_changed()

    def _table_rows(self):
        cols = []
        for r in self.results:
            for k in r:
                if k not in cols:
                    cols.append(k)
        return cols, [[_fmt(r.get(c, "")) for c in cols] for r in self.results]

    def save_results(self):
        if not self.results:
            self.win.status("The results table is empty", "warn")
            return
        d = self._analysis_dir()
        d.mkdir(parents=True, exist_ok=True)
        from datetime import datetime
        default = d / f"Results_{datetime.now():%Y%m%d_%H%M%S}.csv"
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self.win, "Save results", str(default), "CSV (*.csv)")
        if not f:
            return
        cols, rows = self._table_rows()
        with open(f, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(cols)
            w.writerows(rows)
        self.win.status(f"Results saved: {Path(f).name}", "ok", 8000)

    def copy_results(self):
        cols, rows = self._table_rows()
        text = "\n".join("\t".join(r) for r in [cols] + rows)
        QtWidgets.QApplication.clipboard().setText(text)
        self.win.status(f"{len(rows)} rows copied – paste them into Excel", "ok")

    def clear_results(self):
        self.results = []
        self._refresh_table()

    def _analysis_dir(self):
        base = Path(self.win.out_dir) if self.win.out_dir else Path.home()
        return base / ANALYSIS_DIR

    # ================================================================ batch
    def batch_dialog(self, task=None):
        items = list(self.win.items)
        if not items:
            return
        task = task or self.cfg.get("task")
        if task == "count":                 # all wells over time: its own run
            self.run_counting()
            return
        dlg = QtWidgets.QDialog(self.win)
        dlg.setWindowTitle("Batch analysis")
        v = QtWidgets.QVBoxLayout(dlg)
        names = self.win.main_names()
        ck_col = QtWidgets.QCheckBox(f"Colocalization  ({names[self.cfg['ch_a']]} vs "
                                     f"{names[self.cfg['ch_b']]}"
                                     + (", inside the mask" if self.cfg.get("coloc_mask") else "")
                                     + ")")
        ck_col.setEnabled(len(names) > 1)
        ck_meas = QtWidgets.QCheckBox("Intensity (area, mean, integrated density"
                                      + (", inside the mask" if self.cfg.get("meas_mask") else "")
                                      + ")")
        ck_obj = QtWidgets.QCheckBox(f"Object counts  (mask of {names[self.cfg['mask_ch']]})")
        rc = min(self.cfg["rim_ch"], len(names) - 1)
        ck_rim = QtWidgets.QCheckBox(f"Rim enrichment  ({names[rc]} at the border of the "
                                     f"{names[self.cfg['mask_ch']]} objects, rim "
                                     f"{self.cfg['rim_um']:g} \u00b5m, reference "
                                     f"{self.cfg['ref_um']:g} \u00b5m)")
        cta, ctb = (min(int(self.cfg[k]), len(names) - 1) for k in ("ct_a", "ct_b"))
        ck_ct = QtWidgets.QCheckBox(
            f"Contact sites  ({names[cta]} \u2229 {names[ctb]}, {self.cfg['ct_ma']} / "
            f"{self.cfg['ct_mb']}, min {self.cfg['ct_min']})")
        ck_ct.setEnabled(len(names) > 1 and cta != ctb)
        for ck, key in ((ck_col, "coloc"), (ck_meas, "measure"), (ck_obj, "objects"),
                        (ck_rim, "rim"), (ck_ct, "contacts")):
            ck.setChecked(key == task and ck.isEnabled())
        if task not in ("coloc", "measure", "objects", "rim", "contacts"):
            ck_meas.setChecked(True)
        ck_qc = QtWidgets.QCheckBox("Save QC images of the contact sites (TIFF per image)")
        ck_qc.setChecked(True)
        ck_qc.setEnabled(ck_ct.isChecked())
        ck_ct.toggled.connect(ck_qc.setEnabled)
        qc_row = QtWidgets.QHBoxLayout()
        qc_row.setContentsMargins(22, 0, 0, 0)
        qc_row.addWidget(ck_qc)
        rb_all = QtWidgets.QRadioButton(f"All images ({len(items)})")
        sel = self.win._items_of_nodes([n for n in self.win.explorer.tree.selected_data() if n])
        rb_sel = QtWidgets.QRadioButton(f"Selected in the Explorer ({len(sel)})")
        rb_sel.setEnabled(len(sel) > 0)
        rb_all.setChecked(True)
        ck_excl = QtWidgets.QCheckBox("Skip images excluded from the figure / classification")
        ck_excl.setChecked(True)
        src = self.source if self.source != "plane" else "plane"
        note = QtWidgets.QLabel(
            f"Source: <b>{dict(A.SOURCES)[src]}</b>"
            + (" (the middle plane of every image)" if src == "plane" else "")
            + f".<br>Analyzed: <b>{self._where_text()}</b> (left: <i>Where to analyze</i>). "
              + {"image": "Crops and ROIs are not used.",
                 "crop": "Every image uses its own crop ('Copy to all' on the left gives all "
                         "images the same); images without a crop are analyzed as a whole "
                         "(noted in the table).",
                 "rois": "Every image uses its own ROIs ('Copy to all' on the left gives all "
                         "images the same); images without ROIs are analyzed as a whole "
                         "(noted in the table)."}[self._where()]
            + "<br>Results go to <code>Analysis</code> in the output folder: one "
              "row per image plus a summary per sample (mean, SD, SEM, N).")
        note.setWordWrap(True)
        note.setObjectName("hint")
        for w in (ck_col, ck_meas, ck_obj, ck_rim, ck_ct):
            v.addWidget(w)
        v.addLayout(qc_row)
        v.addSpacing(6)
        for w in (rb_all, rb_sel, ck_excl, note):
            v.addWidget(w)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Run")
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        todo = {"coloc": ck_col.isChecked(), "measure": ck_meas.isChecked(),
                "objects": ck_obj.isChecked(), "rim": ck_rim.isChecked(),
                "contacts": ck_ct.isChecked() and ck_ct.isEnabled(),
                "contacts_qc": ck_qc.isChecked() and ck_qc.isEnabled()}
        if not any(todo.values()):
            return
        imgs = sel if rb_sel.isChecked() else items
        if ck_excl.isChecked():
            excl_cls = {k for k, v in self.win.cls.labels.items() if v == "Excluded"}
            imgs = [it for it in imgs if it not in self.win.excluded and key_of(*it) not in excl_cls]
        if not imgs:
            self.win.status("No images to analyze", "warn")
            return
        self.run_batch(imgs, todo)

    def run_batch(self, imgs, todo, wait=False):
        if self._batch is not None:
            return
        cfg = dict(self.cfg)
        cfg["where"] = self._where()                 # the choice on the left, for every image
        cfg["region"] = self._roi_mode() if cfg["where"] == "rois" else "image"
        names = self.win.main_names()
        source = self.source
        rois = {k: [dict(r) for r in v] for k, v in self.rois.items()}
        samples = {key_of(*it): image_meta(self.win, *it) for it in imgs}
        out = self._analysis_dir()
        cancel = threading.Event()
        from .core import ReaderPool
        pool = ReaderPool(max_open=4)
        self._batch = {"cancel": cancel, "pool": pool, "n": len(imgs)}
        dlg = QtWidgets.QProgressDialog("Analyzing …", "Cancel", 0, len(imgs), self.win)
        dlg.setWindowTitle("Batch analysis")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(200)
        dlg.canceled.connect(cancel.set)
        self._batch["dlg"] = dlg

        def job():
            try:
                res = batch_analyze(pool, imgs, todo, cfg, names, source, rois, samples, out,
                                    cancel, lambda k, n, nm: self.sig_batch_progress.emit(k, n, nm))
            except Exception as e:
                traceback.print_exc()
                res = {"error": str(e)}
            self.sig_batch_done.emit(res)
        th = threading.Thread(target=job, daemon=True, name="batch-analysis")
        th.start()
        if wait:
            th.join()

    def _batch_progress(self, k, n, name):
        b = self._batch
        if b and b.get("dlg") is not None:
            b["dlg"].setValue(k)
            b["dlg"].setLabelText(f"Analyzing {min(k + 1, n)}/{n}:  {name}")

    def _batch_done(self, res):
        b, self._batch = self._batch, None
        if b:
            b["dlg"].setValue(b["dlg"].maximum())
            b["dlg"].close()
            b["pool"].close()
        if "error" in res:
            QtWidgets.QMessageBox.warning(self.win, "Batch analysis", res["error"])
            return
        files = res.get("files", [])
        errs = res.get("errors", [])
        msg = f"Batch analysis: {res.get('n_done', 0)} images, {len(files)} CSV files in " \
              f"{Path(files[0]).parent if files else self._analysis_dir()}"
        if res.get("qc_dir"):
            msg += f" + contact-site QC images in {Path(res['qc_dir']).name}"
        if res.get("cancelled"):
            msg = "Batch analysis cancelled – " + msg
        self.win.status(msg, "warn" if errs or res.get("cancelled") else "ok", 0)
        self.last_batch = res
        if errs:
            QtWidgets.QMessageBox.warning(self.win, "Batch analysis",
                                          f"{len(errs)} image(s) could not be analyzed:\n\n"
                                          + "\n".join(errs[:12]))
        if not res.get("cancelled") and files and not getattr(self.win, "_testing", False):
            box = QtWidgets.QMessageBox(self.win)
            box.setWindowTitle("Batch analysis finished")
            box.setText(f"{res.get('n_done', 0)} images analyzed.\n\n"
                        + "\n".join(Path(f).name for f in files)
                        + (f"\n\nQC images: {Path(res['qc_dir']).name}"
                           if res.get("qc_dir") else ""))
            b_tab = box.addButton("Show tables", QtWidgets.QMessageBox.AcceptRole)
            b_open = box.addButton("Open folder", QtWidgets.QMessageBox.ActionRole)
            box.addButton(QtWidgets.QMessageBox.Close)
            box.setDefaultButton(b_tab)
            box.exec()
            if box.clickedButton() is b_tab:
                per_sample = [f for f in files if "_per_sample" in Path(f).name]
                self.win.open_tables((per_sample or files)[0])
            elif box.clickedButton() is b_open:
                from .widgets import open_path
                open_path(Path(files[0]).parent)


# --------------------------------------------------------------------------
# batch (no Qt; runs in a thread)
# --------------------------------------------------------------------------
COLOC_KEYS = ("pearson", "spearman", "manders_m1", "manders_m2", "overlap", "pearson_above")


def batch_analyze(pool, imgs, todo, cfg, names, source, rois, samples, out_dir, cancel=None,
                  progress=None):
    from datetime import datetime
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    rows_c, rows_m, rows_o, rows_os, errors = [], [], [], [], []
    rows_r, rows_ri = [], []
    rows_ct = []
    qc_dir = out_dir / f"Contact_sites_QC_{stamp}"
    n_done = 0
    for k, (path, p) in enumerate(imgs):
        if cancel is not None and cancel.is_set():
            break
        if progress:
            progress(k, len(imgs), Path(path).name)
        try:
            res = load_data(pool, path, p, source, None, cancel)
            if res is None:
                break
            d, info = res["data"], res["info"]
            shape = d.shape[1:]
            H, W = shape[-2:]
            all_rois = rois.get(key_of(path, p), [])
            img_rois = [r for r in all_rois if r["type"] != "line"]
            meas_rois = [r for r in img_rois if r.get("role", "measure") == "measure"]
            bg_rois = [r for r in img_rois if r.get("role") == "background"]
            crop = crop_of(all_rois, H, W)
            where = cfg.get("where")
            if where in ("image", "rois"):           # the crop is kept, but not analyzed
                crop = None
            named = [(r["name"], AnalyzeController._as_analysis_roi(r)) for r in meas_rois]
            kind = cfg.get("region", "auto")
            region_note = "" if (meas_rois or kind in ("auto", "image")) else \
                "no ROIs - whole image"
            if where == "crop" and crop is None:
                region_note = "no crop - whole image"

            def parts_of(mask=None):
                return region_parts(shape, kind, named, crop, mask)

            def roi_reg(rs):
                m2 = A.roi_mask((H, W), [AnalyzeController._as_analysis_roi(r) for r in rs])
                return np.asarray(np.broadcast_to(m2, shape)) if len(shape) == 3 else m2
            need_mask = todo["objects"] or todo.get("rim") or \
                (todo["coloc"] and cfg.get("coloc_mask")) or (todo["measure"] and cfg.get("meas_mask"))
            mask = None
            if need_mask:
                c = min(cfg["mask_ch"], d.shape[0] - 1)
                creg = None if not crop else np.asarray(bcast(crop_mask((H, W), crop), shape))
                mask, thr = A.make_mask(d[c], cfg["method"], cfg["value"], cfg["smooth"],
                                        cfg["min_size"], cfg["fill"], region=creg)
                if creg is not None:
                    mask &= creg
            m = samples.get(key_of(path, p), samples.get(path, ""))
            m = dict(m) if isinstance(m, dict) else {"sample": m}
            base = dict(m, file=Path(path).name, series=p + 1, folder=str(Path(path).parent),
                        source=dict(A.SOURCES)[source])
            if source == "plane":
                base["source"] += f" Z{info.n_z // 2 + 1}"
            if todo["coloc"] and d.shape[0] > 1:
                man = cfg["thr"] == "manual"
                for nm, reg in parts_of(mask if cfg.get("coloc_mask") else None):
                    r = A.colocalization(d[cfg["ch_a"]], d[cfg["ch_b"]], bcast(reg, shape),
                                         cfg["thr_a"] if man else None,
                                         cfg["thr_b"] if man else None,
                                         auto="otsu" if cfg["thr"] == "otsu" else "costes")
                    row = dict(base, A=names[cfg["ch_a"]], B=names[cfg["ch_b"]], region=nm,
                               note=region_note)
                    for kk in COLOC_KEYS + ("thr_a", "thr_b", "thr_method", "n_pixels"):
                        row[kk] = r.get(kk)
                    rows_c.append(row)
            px_area = info.px_um ** 2 * (info.z_um if d.ndim == 4 else 1)
            bg = None
            if cfg["bg"] == "roi" and bg_rois:
                bg = A.background_values(d, "roi", 0, roi_reg(bg_rois))
            elif cfg["bg"] in ("percentile", "manual"):
                bg = A.background_values(d, cfg["bg"], cfg["bg_value"])
            if todo["measure"]:
                for name, reg in parts_of(mask if cfg.get("meas_mask") else None):
                    r = np.ones(shape, bool) if reg is None else bcast(reg, shape)
                    row = A.measure_region(d, r, px_area, names, bg)
                    row.pop("id", None)
                    rows_m.append(dict(base, region=name, note=region_note, **row))
            if todo.get("rim") and mask is not None and mask.ndim == 2:
                rc = min(cfg["rim_ch"], d.shape[0] - 1)
                rrows = []
                for nm, reg in parts_of():
                    m = mask & reg if reg is not None else mask
                    lab, n = A.label_objects(m, cfg["min_size"])
                    rr, _, _ = A.rim_enrichment(d[rc], lab, info.px_um, cfg["rim_um"],
                                                cfg["gap_um"], cfg["ref_um"],
                                                bg[rc] if bg is not None else 0.0)
                    for r in rr:
                        r["region"] = nm
                    rrows += rr
                for r in rrows:
                    rows_r.append(dict(base, signal=names[rc], **r))
                e = [r["enrichment (rim/reference)"] for r in rrows
                     if np.isfinite(r["enrichment (rim/reference)"])]
                rows_ri.append(dict(base, signal=names[rc], n_objects=len(rrows),
                                    **{"mean enrichment": float(np.mean(e)) if e else np.nan,
                                       "median enrichment": float(np.median(e)) if e else np.nan,
                                       "mean rim": _finite_mean([r["rim mean"] for r in rrows]),
                                       "mean reference": _finite_mean([r["reference mean"]
                                                                       for r in rrows])}))
            if todo["objects"] and mask is not None:
                opts = {k: cfg.get(k, v) for k, v in A3.OBJECT_DEFAULTS.items()}
                _lab, objs, summ = A3.count_objects(d, mask, parts_of(), info.px_um, info.z_um,
                                                    names, bg, opts)
                for o in objs:
                    rows_o.append(dict(base, region=o.pop("region"), object=o.pop("id"), **o))
                for sm in summ:
                    rows_os.append(dict(base, region=sm.pop("region"),
                                        n_objects=sm.pop("objects"), **sm))
            if todo.get("contacts") and d.shape[0] > 1:
                ca = min(int(cfg["ct_a"]), d.shape[0] - 1)
                cb = min(int(cfg["ct_b"]), d.shape[0] - 1)
                ctr = contacts_in(d[ca], d[cb], crop, cfg, (info.z_um, info.px_um, info.px_um),
                                  cancel)
                if ctr is None:
                    break
                note = region_note
                parts = parts_of()
                sett = CT.settings_row(ctr, cfg["ct_ma"], cfg["ct_mb"], cfg["ct_roll"],
                                       cfg["ct_sigma"], cfg["ct_min"])
                dims = sett.pop("dims")
                kept_all = None
                for nm, reg in parts:
                    row, kept = CT.quantify(ctr["mask_a"], ctr["mask_b"], reg, cfg["ct_min"],
                                            ctr["unit"])
                    kept_all = kept if kept_all is None else (kept_all | kept)
                    rows_ct.append(dict(base, A=names[ca], B=names[cb], region=nm, dims=dims,
                                        note=note, **row, **sett))
                if todo.get("contacts_qc"):
                    qc_dir.mkdir(parents=True, exist_ok=True)
                    write_qc(qc_dir, qc_base(path, p, res.get("n_series", 1), source,
                                             info.n_z // 2 if source == "plane" else None),
                             ctr["mask_a"], ctr["mask_b"], kept_all, info)
            n_done += 1
        except Exception as e:
            traceback.print_exc()
            errors.append(f"{Path(path).name} (series {p + 1}): {e}")
        finally:
            pool.discard(path)
    files = []

    def write(name, rows):
        if not rows:
            return
        cols = []
        for r in rows:
            for kk in r:
                if kk not in cols:
                    cols.append(kk)
        f = out_dir / f"{name}_{stamp}.csv"
        with open(f, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(cols)
            for r in rows:
                w.writerow([_fmt(r.get(c, "")) for c in cols])
        files.append(str(f))
    write("Colocalization_per_image", rows_c)
    write("Colocalization_per_sample", summarize(rows_c, COLOC_KEYS))
    write("Measurements_per_region", rows_m)
    mkeys = [k for k in (rows_m[0] if rows_m else {}) if k.endswith(" mean") or k == "area_um2"]
    write("Measurements_per_sample", summarize(rows_m, mkeys))
    write("Objects", rows_o)
    write("Objects_per_image", rows_os)
    keys3 = any("mean_volume_um3" in r for r in rows_os)
    write("Objects_per_sample", summarize(
        rows_os, ("n_objects", "mean_volume_um3", "total_volume_um3", "volume_fraction_pct",
                  "objects_per_1000um3", "mean_sphericity") if keys3 else
        ("n_objects", "mean_area_um2", "area_fraction_pct", "objects_per_1000um2")))
    write("Contact_sites_per_image", rows_ct)
    ct_keys = []
    for r in rows_ct:
        for kk in r:
            if kk not in ct_keys and (kk.startswith(("A_", "B_", "contact_", "mean_site_",
                                                       "overlap_", "pct_"))
                                      or kk == "n_contact_sites") and not kk.endswith("_px"):
                ct_keys.append(kk)
    write("Contact_sites_per_sample", summarize(rows_ct, ct_keys))
    write("Rim_enrichment_per_object", rows_r)
    write("Rim_enrichment_per_image", rows_ri)
    write("Rim_enrichment_per_sample", summarize(rows_ri, ("mean enrichment", "median enrichment",
                                                           "mean rim", "mean reference")))
    return {"files": files, "errors": errors, "n_done": n_done,
            "cancelled": bool(cancel is not None and cancel.is_set()),
            "qc_dir": str(qc_dir) if qc_dir.exists() else None}


def crop_of(rois, H, W):
    """(x0, y0, x1, y1) of the crop of an image (ROI with role 'crop'), clipped, or None."""
    for r in rois or []:
        if r.get("role") == "crop" and r.get("pts"):
            xs = [q[0] for q in r["pts"]]
            ys = [q[1] for q in r["pts"]]
            x0, x1 = max(0, int(np.floor(min(xs)))), min(W, int(np.ceil(max(xs))))
            y0, y1 = max(0, int(np.floor(min(ys)))), min(H, int(np.ceil(max(ys))))
            if x1 - x0 >= 2 and y1 - y0 >= 2:
                return x0, y0, x1, y1
    return None


def crop_mask(shape_yx, crop):
    m = np.zeros(shape_yx, bool)
    if crop:
        x0, y0, x1, y1 = crop
        m[y0:y1, x0:x1] = True
    return m


def bcast(reg, shape):
    """2D region -> shape of the data (Z-stacks: the same region in every plane)."""
    if reg is None:
        return None
    shape = tuple(shape)
    return reg if reg.shape == shape else np.broadcast_to(reg, shape)


def region_parts(shape, kind, rois, crop=None, mask=None):
    """What is analyzed: [(name, boolean region or None = everything)].
    kind: 'auto' (each ROI, else everything), 'image', 'rois' (together), 'each_roi';
    rois: [(name, analysis ROI)]; crop: (x0, y0, x1, y1) or None; mask: restrict to it."""
    H, W = shape[-2:]
    if kind == "auto":
        kind = "each_roi" if rois else "image"
    if kind in ("rois", "each_roi") and not rois:
        kind = "image"
    cm = crop_mask((H, W), crop) if crop else None
    if kind == "rois":
        parts = [("ROIs", A.roi_mask((H, W), [r for _, r in rois]))]
    elif kind == "each_roi":
        parts = [(nm, A.roi_mask((H, W), [r])) for nm, r in rois]
    else:
        parts = [("Crop" if cm is not None else "Whole image", None)]
    out = []
    for nm, reg in parts:
        if cm is not None:
            reg = cm if reg is None else (reg & cm)
        if mask is not None:
            reg = mask if reg is None else (np.broadcast_to(reg, mask.shape) & mask)
        out.append((nm, reg))
    return out


def contacts_in(a_img, b_img, crop, cfg, voxel, cancel=None):
    """Contact-site masks of two channels (full image size). With a crop, everything incl.
    the thresholds is computed from the crop only - like cropping the image in Fiji."""
    if crop:
        x0, y0, x1, y1 = crop
        ac, bc = a_img[..., y0:y1, x0:x1], b_img[..., y0:y1, x0:x1]
    else:
        ac, bc = a_img, b_img
    res = CT.analyze(ac, bc, cfg["ct_ma"], cfg["ct_mb"], cfg["ct_roll"], cfg["ct_sigma"], voxel,
                     cancel, cfg.get("ct_va"), cfg.get("ct_vb"))
    if res is None or not crop:
        return res
    for k in ("mask_a", "mask_b"):
        full = np.zeros(a_img.shape, bool)
        full[..., y0:y1, x0:x1] = res[k]
        res[k] = full
    return res


def qc_base(path, p, n_series, source, z=None, t=None):
    """File name base of the QC images, like the macro's <base> (plus series / source)."""
    b = Path(path).stem
    if b.lower().endswith(".ome"):
        b = b[:-4]
    b = safe_name(b, 60)
    if n_series and n_series > 1:
        b += f"_S{p + 1:03d}"
    if source == "plane" and z is not None:
        b += f"_Z{z + 1}"
    if t is not None:
        b += f"_T{t + 1:03d}"
    elif source in ("mip", "sum", "avg"):
        b += f"_{source}"
    return b


def write_qc(out, base, mask_a, mask_b, kept, info):
    """<base>_contacts.tif and <base>_QC_overlay.tif (8-bit, 0 / 255) like the Fiji macros."""
    cont, qc = CT.qc_stacks(mask_a, mask_b, kept)
    vx = info.vx if info.calibrated else None
    vz = info.vz if (info.vz and mask_a.ndim == 3) else None
    f1 = Path(out) / f"{base}_contacts.tif"
    f2 = Path(out) / f"{base}_QC_overlay.tif"
    CT.save_qc(f1, cont if mask_a.ndim == 3 else cont[0], "ZYX" if mask_a.ndim == 3 else "YX",
               vx, vz)
    CT.save_qc(f2, qc if mask_a.ndim == 3 else qc[0], "ZCYX" if mask_a.ndim == 3 else "CYX",
               vx, vz)
    return [str(f1), str(f2)]


def _finite_mean(values):
    v = np.array([x for x in values if x is not None], float)
    v = v[np.isfinite(v)]
    return float(v.mean()) if v.size else float("nan")


def image_meta(win, path, p):
    """{"sample"} plus "condition" / "well" when they are known (Samples & conditions)."""
    if not hasattr(win, "meta"):
        return {"sample": win.cls.sample_of(path)}
    from .samples import resolve
    info = resolve(win, path, p)
    out = {"sample": info["sample"]}
    if info["condition"]:
        out["condition"] = info["condition"]
    if info["well"]:
        out["well"] = info["well"]
    return out


def summarize(rows, keys):
    """Mean, SD, SEM and N of the given columns per sample (and condition, if given)."""
    out = OrderedDict()
    with_cond = any(r.get("condition") for r in rows)
    for r in rows:
        g = (r.get("sample", ""), r.get("condition", "")) if with_cond else r.get("sample", "")
        out.setdefault(g, []).append(r)
    res = []
    for g, rs in out.items():
        row = {"sample": g[0], "condition": g[1], "N": len(rs)} if with_cond else \
            {"sample": g, "N": len(rs)}
        for k in keys:
            v = np.array([x.get(k) for x in rs if x.get(k) is not None], float)
            v = v[np.isfinite(v)]
            row[f"{k} mean"] = float(v.mean()) if v.size else np.nan
            row[f"{k} SD"] = float(v.std(ddof=1)) if v.size > 1 else np.nan
            row[f"{k} SEM"] = float(v.std(ddof=1) / np.sqrt(v.size)) if v.size > 1 else np.nan
        res.append(row)
    return res


def _fmt(v):
    if isinstance(v, float):
        if not np.isfinite(v):
            return ""
        return f"{v:.6g}" if abs(v) < 1e5 else f"{v:.1f}"
    if isinstance(v, (np.floating,)):
        return _fmt(float(v))
    if isinstance(v, (np.integer,)):
        return str(int(v))
    return str(v)


def _swatch(col):
    pm = QtGui.QPixmap(12, 12)
    pm.fill(QtGui.QColor(*[int(255 * x) for x in col]))
    return QtGui.QIcon(pm)
