"""3D viewer for Z-stacks: volume rendering (OpenGL), orthogonal views (XY / XZ / YZ),
snapshot and turntable animation (GIF)."""

import threading
import traceback
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

from .core import ReaderPool, reduce_mean, safe_name
from .icons import icon
from .widgets import RangeSlider

QUALITY = [(256, "Fast (256 px)"), (512, "Standard (512 px)"), (1024, "High (1024 px)")]


def clip_region(region, w, h):
    """(x0, y0, x1, y1) inside an image of w x h pixels, at least 2 x 2 (or None)."""
    if not region:
        return None
    x0, y0, x1, y1 = (int(round(v)) for v in region)
    x0, x1 = sorted((int(np.clip(x0, 0, w)), int(np.clip(x1, 0, w))))
    y0, y1 = sorted((int(np.clip(y0, 0, h)), int(np.clip(y1, 0, h))))
    if x1 - x0 < 2 or y1 - y0 < 2 or (x0, y0, x1, y1) == (0, 0, w, h):
        return None
    return x0, y0, x1, y1


def load_volume(path, p, target, cancel=None, progress=None, region=None, t=0):
    """All Z planes of all channels, reduced so that the larger XY side is <= target.
    region: (x0, y0, x1, y1) in image pixels - only this part (e.g. a crop of the Figure or
    Analyze mode; small parts are loaded at full resolution).
    Returns (vol (C, Z, Y, X) float16, info, factor, stem, region)."""
    pool = ReaderPool(max_open=1)
    try:
        r = pool.get(path)
        info = r.series(p)
        region = clip_region(region, info.w, info.h)
        w, h = (region[2] - region[0], region[3] - region[1]) if region else (info.w, info.h)
        f = 1
        while max(h, w) / f > target:
            f += 1
        planes = []
        for z in range(info.n_z):
            if cancel is not None and cancel.is_set():
                return None
            pl = np.asarray(r.get_plane(p, z, t))
            if region:
                pl = pl[:, region[1]:region[3], region[0]:region[2]]
            # float16 is plenty for display and halves the memory of long stacks
            planes.append(np.stack([(reduce_mean(pl[c], f) if f > 1 else pl[c]).astype(np.float16)
                                    for c in range(pl.shape[0])]))
            if progress:
                progress(z + 1, info.n_z)
        vol = np.stack(planes, axis=1)
        return vol, info, f, r.stem, region
    finally:
        pool.close()


TEXTURE_BUDGET = 256e6          # bytes of the RGBA 3D texture sent to the graphics card


def _all_subclasses(cls):
    out, todo = set(), [cls]
    while todo:
        for sub in todo.pop().__subclasses__():
            if sub not in out:
                out.add(sub)
                todo.append(sub)
    return out


def reset_stale_shaders():
    """pyqtgraph keeps compiled shader programs in class attributes. A program belongs to
    the OpenGL context it was made in - in a new 3D window (new context) it is invalid
    and nothing would be drawn. Forget every program that is not valid in the current
    context so that it is compiled again."""
    from OpenGL import GL
    from pyqtgraph.opengl.GLGraphicsItem import GLGraphicsItem
    for cls in _all_subclasses(GLGraphicsItem):
        prog = cls.__dict__.get("_shaderProgram")
        if prog is None:
            continue
        try:
            ok = bool(GL.glIsProgram(prog))
        except Exception:
            ok = False
        if not ok:
            cls._shaderProgram = None
    try:
        from pyqtgraph.opengl import shaders as sh
        progs = getattr(sh, "Shaders", None) or []
        for sp in progs:
            prog = getattr(sp, "prog", None)
            if prog is None or prog == -1:
                continue
            try:
                ok = bool(GL.glIsProgram(prog))
            except Exception:
                ok = False
            if not ok:
                sp.prog = None
                for sh_ in getattr(sp, "shaders", []):
                    sh_.compiled = None
    except Exception:
        pass


def make_gl_view():
    """GLViewWidget that repairs pyqtgraph's shader cache for its own context and
    remembers the largest 3D texture the graphics card accepts."""
    import pyqtgraph.opengl as gl

    class GLView(gl.GLViewWidget):
        max_3d = 2048

        def initializeGL(self):
            super().initializeGL()
            reset_stale_shaders()
            try:
                from OpenGL import GL
                self.max_3d = int(GL.glGetIntegerv(GL.GL_MAX_3D_TEXTURE_SIZE)) or 2048
            except Exception:
                self.max_3d = 2048
            self.gl_info = ""
            try:
                from OpenGL import GL
                self.gl_info = "{} \u00b7 OpenGL {}".format(
                    GL.glGetString(GL.GL_RENDERER).decode(errors="replace"),
                    GL.glGetString(GL.GL_VERSION).decode(errors="replace").split(" ")[0])
            except Exception:
                pass

        def paintGL(self, *a, **k):
            reset_stale_shaders()
            super().paintGL(*a, **k)

    return GLView()


def gl_available():
    try:
        import OpenGL.GL  # noqa: F401
        import pyqtgraph.opengl  # noqa: F401
        return True, ""
    except Exception as e:
        return False, str(e)


class OrthoViewBox(pg.ViewBox):
    """View box of the orthogonal views: the mouse wheel moves through the planes (over XY:
    Z, over YZ: X, over XZ: Y), Ctrl + wheel zooms. Without this the view box used the wheel
    for zooming and the planes could not be scrolled."""
    sigWheel = Signal(int, object)          # steps, position in view coordinates

    def __init__(self):
        super().__init__(lockAspect=True, invertY=True, enableMenu=False)
        self._acc = 0

    def wheelEvent(self, ev, axis=None):
        if ev.modifiers() & Qt.ControlModifier:
            super().wheelEvent(ev, axis)
            return
        ev.accept()
        # accumulate: trackpads (MacBook, precision touchpads) send many small steps
        self._acc += ev.delta()
        steps = int(self._acc / 120)
        if steps:
            self._acc -= steps * 120
            self.sigWheel.emit(steps, self.mapSceneToView(ev.scenePos()))


class Volume3DWindow(QtWidgets.QWidget):
    sig_loaded = Signal(object)
    sig_progress = Signal(int, int)

    def __init__(self, win, path, p, names, colors, start_z=0, crops=None, region=None, t=0):
        """crops: {"figure": (x0, y0, x1, y1) | None, "analyze": ...} - crops of the image
        (image pixels) that can be shown in 3D; region: the one to load first."""
        super().__init__(None, Qt.Window)
        self.win, self.path, self.p = win, path, p
        self.t = int(t or 0)                 # time point of a time-lapse
        self.crops = {k: v for k, v in (crops or {}).items() if v}
        self.region = region            # requested region (image pixels) or None
        self.loaded_region = None       # region of the loaded volume (clipped)
        self.start_z = int(start_z or 0)
        self.trim = [[0.0, 1.0], [0.0, 1.0], [0.0, 1.0]]      # x, y, z (fractions)
        self.cut = {"on": False, "tilt": 0.0, "turn": 0.0, "pos": 0.0, "mode": "front",
                    "slab": 2.0, "show": True}
        self.trim_item = None
        self.plane_item = None
        self.names, self.colors = list(names), [tuple(c) for c in colors]
        self.setWindowTitle(f"3D – {Path(path).name}" + (f" (Series {p + 1})" if p else "")
                            + " – DOMA")
        self.setWindowIcon(win.windowIcon())
        self.resize(1200, 800)
        self.vol = None
        self.info = None
        self.factor = 1
        self.ranges = []
        self.visible = [True] * len(names)
        self.pos = None             # (z, y, x) of the orthogonal views (volume pixels)
        self._cancel = threading.Event()
        self.gl = None
        self.vol_item = None
        self.box_item = None
        self.sig_loaded.connect(self._on_loaded)
        self.sig_progress.connect(self._on_progress)
        self._render_timer = QtCore.QTimer(self, singleShot=True, interval=120)
        self._render_timer.timeout.connect(self.render_volume)
        self._cut_timer = QtCore.QTimer(self, singleShot=True, interval=40)
        self._cut_timer.timeout.connect(self._cut_changed_now)
        self._build()
        sc = QtGui.QShortcut(QtGui.QKeySequence("Q"), self)
        sc.activated.connect(self.copy_to_clipboard)
        self.load(512)

    # ------------------------------------------------------------------ UI
    def _build(self):
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setDocumentMode(True)
        ok, err = gl_available()
        self.gl_box = QtWidgets.QStackedWidget()
        self.lbl_gl = QtWidgets.QLabel("Loading …" if ok else
                                       "3D rendering needs OpenGL, which is not available here:\n"
                                       f"{err}\n\nThe orthogonal views work without it.")
        self.lbl_gl.setAlignment(Qt.AlignCenter)
        self.lbl_gl.setWordWrap(True)
        self.gl_box.addWidget(self.lbl_gl)
        self._gl_ok = ok
        self.tabs.addTab(self.gl_box, "3D volume")
        ortho_box = QtWidgets.QWidget()
        ov = QtWidgets.QVBoxLayout(ortho_box)
        ov.setContentsMargins(0, 4, 0, 0)
        ov.setSpacing(4)
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(6, 0, 6, 0)
        self.sl_z = QtWidgets.QSlider(Qt.Horizontal)
        self.sl_z.setRange(1, 1)
        self.sl_z.setToolTip("Z plane of the XY view (mouse wheel over XY, \u2191 / \u2193)")
        self.sl_z.valueChanged.connect(lambda v: self.set_plane(z=v - 1))
        self.lbl_pos = QtWidgets.QLabel()
        self.lbl_pos.setMinimumWidth(180)
        row.addWidget(QtWidgets.QLabel("Z"))
        row.addWidget(self.sl_z, 1)
        row.addWidget(self.lbl_pos)
        ov.addLayout(row)
        self.ortho = pg.GraphicsLayoutWidget()
        self.ortho.setBackground((18, 18, 20))
        self.ovb = OrthoViewBox()
        self.ortho.addItem(self.ovb)
        self.ovb.sigWheel.connect(self._ortho_wheel)
        ov.addWidget(self.ortho, 1)
        self.o_imgs = [pg.ImageItem() for _ in range(3)]       # XY, YZ, XZ
        for it in self.o_imgs:
            self.ovb.addItem(it)
        self.cross = pg.PlotCurveItem(pen=pg.mkPen((255, 214, 0, 170), width=1), connect="pairs")
        self.cross.setZValue(5)
        self.ovb.addItem(self.cross)
        self.o_labels = []
        for t in ("XY", "YZ", "XZ"):
            lab = pg.TextItem(t, color=(200, 210, 225), anchor=(0, 0))
            lab.setZValue(6)
            self.ovb.addItem(lab)
            self.o_labels.append(lab)
        self.cutline = pg.PlotCurveItem(pen=pg.mkPen((255, 80, 220, 220), width=1.5),
                                        connect="pairs")
        self.cutline.setZValue(5)
        self.ovb.addItem(self.cutline)
        self.ortho.scene().sigMouseClicked.connect(self._ortho_click)
        self.tabs.addTab(ortho_box, "Orthogonal views")
        # section: the image in the cut plane (any orientation)
        sec_box = QtWidgets.QWidget()
        sv_ = QtWidgets.QVBoxLayout(sec_box)
        sv_.setContentsMargins(0, 4, 0, 0)
        sv_.setSpacing(4)
        self.lbl_section = QtWidgets.QLabel()
        self.lbl_section.setObjectName("hint")
        self.lbl_section.setWordWrap(True)
        sv_.addWidget(self.lbl_section)
        self.sec_view = pg.GraphicsLayoutWidget()
        self.sec_view.setBackground((18, 18, 20))
        self.svb = OrthoViewBox()
        self.sec_view.addItem(self.svb)
        self.sec_img = pg.ImageItem()
        self.svb.addItem(self.sec_img)
        self.svb.sigWheel.connect(lambda steps, q: self._move_plane(steps))
        sv_.addWidget(self.sec_view, 1)
        self.tabs.addTab(sec_box, "Section (cut plane)")
        self.tabs.currentChanged.connect(lambda *_: self._tab_changed())
        lay.addWidget(self.tabs, 1)

        side = QtWidgets.QWidget()
        sv = QtWidgets.QVBoxLayout(side)
        sv.setContentsMargins(4, 0, 8, 0)
        sv.setSpacing(4)
        side_scroll = QtWidgets.QScrollArea()
        side_scroll.setWidgetResizable(True)
        side_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side_scroll.setFixedWidth(350)
        side_scroll.setWidget(side)

        def head(text):
            lab = QtWidgets.QLabel(text.upper())
            lab.setObjectName("sechead")
            sv.addWidget(lab)
        self.lbl_info = QtWidgets.QLabel()
        self.lbl_info.setObjectName("hint")
        self.lbl_info.setWordWrap(True)
        sv.addWidget(self.lbl_info)
        self.pbar = QtWidgets.QProgressBar()
        self.pbar.setMaximumHeight(14)
        sv.addWidget(self.pbar)
        head("Region")
        self.lbl_region = QtWidgets.QLabel()
        self.lbl_region.setObjectName("hint")
        self.lbl_region.setWordWrap(True)
        sv.addWidget(self.lbl_region)
        row = QtWidgets.QHBoxLayout()
        self.region_buttons = {}
        grp = QtWidgets.QButtonGroup(self)
        for key, text, tip in (("whole", "Whole", "The whole image (reduced to the "
                                                   "quality below)"),
                               ("figure", "Figure crop", "The crop of the Figure mode - small "
                                                         "crops in full resolution"),
                               ("analyze", "Analyze crop", "The crop of this image in the "
                                                           "Analyze mode")):
            b = QtWidgets.QToolButton()
            b.setObjectName("viewtool")
            b.setText(text)
            b.setToolTip(tip)
            b.setCheckable(True)
            b.setEnabled(key == "whole" or key in self.crops)
            b.clicked.connect(lambda _=False, k=key: self.set_region(k))
            grp.addButton(b)
            row.addWidget(b)
            self.region_buttons[key] = b
        sv.addLayout(row)
        head("Quality")
        self.cb_quality = QtWidgets.QComboBox()
        for v, lab in QUALITY:
            self.cb_quality.addItem(lab, v)
        self.cb_quality.setCurrentIndex(1)
        self.cb_quality.setToolTip("XY resolution of the volume (Z is always complete)")
        self.cb_quality.activated.connect(lambda *_: self.load(self.cb_quality.currentData()))
        sv.addWidget(self.cb_quality)
        head("Channels")
        self.chan_box = QtWidgets.QVBoxLayout()
        sv.addLayout(self.chan_box)
        b_auto = QtWidgets.QPushButton("Auto contrast")
        b_auto.clicked.connect(lambda: self.auto_contrast(True))
        sv.addWidget(b_auto)
        head("Rendering")
        g = QtWidgets.QGridLayout()
        self.cb_mode = QtWidgets.QComboBox()
        self.cb_mode.addItem("Additive (glow)", "additive")
        self.cb_mode.addItem("Translucent", "translucent")
        self.cb_mode.currentIndexChanged.connect(lambda *_: self._render_timer.start())
        self.sl_opacity = QtWidgets.QSlider(Qt.Horizontal)
        self.sl_opacity.setRange(1, 100)
        self.sl_opacity.setValue(40)
        self.sl_opacity.valueChanged.connect(lambda *_: self._render_timer.start())
        self.sl_gamma = QtWidgets.QSlider(Qt.Horizontal)
        self.sl_gamma.setRange(30, 300)
        self.sl_gamma.setValue(100)
        self.sl_gamma.setToolTip("Gamma: left = show dim structures, right = only bright ones")
        self.sl_gamma.valueChanged.connect(lambda *_: (self._render_timer.start(), self.update_ortho(),
                                                       self._cut_timer.start()))
        self.sp_zscale = QtWidgets.QDoubleSpinBox()
        self.sp_zscale.setRange(0.1, 20)
        self.sp_zscale.setDecimals(2)
        self.sp_zscale.setSingleStep(0.1)
        self.sp_zscale.setToolTip("Stretch of Z relative to the true voxel size (1 = true scale)")
        self.sp_zscale.setValue(1.0)
        self.sp_zscale.valueChanged.connect(lambda *_: (self.place_volume(), self.update_ortho(),
                                                        self._cut_changed(render=self.cut["on"])))
        self.ck_box = QtWidgets.QCheckBox("Bounding box")
        self.ck_box.setChecked(True)
        self.ck_box.toggled.connect(lambda v: self.box_item is not None and self.box_item.setVisible(v))
        self.cb_bg = QtWidgets.QComboBox()
        self.cb_bg.addItem("Black background", "k")
        self.cb_bg.addItem("White background", "w")
        self.cb_bg.currentIndexChanged.connect(self._set_bg)
        g.addWidget(self.cb_mode, 0, 0, 1, 2)
        g.addWidget(QtWidgets.QLabel("Opacity"), 1, 0)
        g.addWidget(self.sl_opacity, 1, 1)
        g.addWidget(QtWidgets.QLabel("Gamma"), 2, 0)
        g.addWidget(self.sl_gamma, 2, 1)
        g.addWidget(QtWidgets.QLabel("Z stretch"), 3, 0)
        g.addWidget(self.sp_zscale, 3, 1)
        g.addWidget(self.ck_box, 4, 0, 1, 2)
        g.addWidget(self.cb_bg, 5, 0, 1, 2)
        sv.addLayout(g)
        # ---- trim (box crop of the loaded volume)
        head("Trim (cut away the edges)")
        g = QtWidgets.QGridLayout()
        g.setHorizontalSpacing(6)
        self.trim_sliders, self.trim_labels = [], []
        for i, ax in enumerate("XYZ"):
            sl = RangeSlider((0.75, 0.8, 0.9))
            sl.setToolTip(f"Keep only this part of {ax} (drag the ends or the bar)")
            sl.changed.connect(lambda a, b, i=i: self._on_trim(i, a, b))
            lab = QtWidgets.QLabel()
            lab.setObjectName("hint")
            lab.setMinimumWidth(90)
            g.addWidget(QtWidgets.QLabel(ax), i, 0)
            g.addWidget(sl, i, 1)
            g.addWidget(lab, i, 2)
            self.trim_sliders.append(sl)
            self.trim_labels.append(lab)
        b_trim = QtWidgets.QPushButton("Reset trim")
        b_trim.clicked.connect(self.reset_trim)
        g.addWidget(b_trim, 3, 0, 1, 3)
        g.setColumnStretch(1, 1)
        sv.addLayout(g)

        # ---- cut plane (any orientation)
        head("Cut plane")
        self.ck_cut = QtWidgets.QCheckBox("Cut the 3D view along the plane")
        self.ck_cut.setToolTip("Removes the volume on one side of the plane (or keeps only a "
                               "slab around it). The tab 'Section' shows the image in the plane.")
        self.ck_cut.toggled.connect(lambda v: self._set_cut("on", bool(v), render=True))
        sv.addWidget(self.ck_cut)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Orientation"))
        for text, tilt, turn, tip in (("XY", 0, 0, "Horizontal plane (like a Z plane)"),
                                      ("XZ", 90, 90, "Vertical plane along X"),
                                      ("YZ", 90, 0, "Vertical plane along Y")):
            b = QtWidgets.QToolButton()
            b.setObjectName("viewtool")
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, t=tilt, u=turn: self.set_plane_angles(t, u))
            row.addWidget(b)
        row.addStretch(1)
        sv.addLayout(row)
        g = QtWidgets.QGridLayout()
        g.setHorizontalSpacing(6)

        def angle(text, lo, hi, key, tip):
            sl = QtWidgets.QSlider(Qt.Horizontal)
            sl.setRange(lo, hi)
            sp = QtWidgets.QSpinBox()
            sp.setRange(lo, hi)
            sp.setSuffix("\u00b0")
            sp.setToolTip(tip)
            sl.setToolTip(tip)
            sl.valueChanged.connect(sp.setValue)
            sp.valueChanged.connect(sl.setValue)
            sp.valueChanged.connect(lambda v, k=key: self._set_cut(k, float(v)))
            r = g.rowCount()
            g.addWidget(QtWidgets.QLabel(text), r, 0)
            g.addWidget(sl, r, 1)
            g.addWidget(sp, r, 2)
            return sl, sp
        self.sl_tilt, self.sp_tilt = angle("Tilt", 0, 180, "tilt", "Angle of the plane to the "
                                           "XY plane (0\u00b0 = horizontal, 90\u00b0 = vertical)")
        self.sl_turn, self.sp_turn = angle("Turn", 0, 360, "turn", "Rotation of the plane "
                                           "around the Z axis")
        self.sl_pos = QtWidgets.QSlider(Qt.Horizontal)
        self.sl_pos.setRange(-1000, 1000)
        self.sl_pos.setToolTip("Position of the plane through the volume (mouse wheel over the "
                               "'Section' tab)")
        self.sl_pos.valueChanged.connect(lambda v: self._set_cut("pos", v / 1000.0))
        self.lbl_cutpos = QtWidgets.QLabel()
        self.lbl_cutpos.setObjectName("hint")
        self.lbl_cutpos.setMinimumWidth(60)
        r = g.rowCount()
        g.addWidget(QtWidgets.QLabel("Position"), r, 0)
        g.addWidget(self.sl_pos, r, 1)
        g.addWidget(self.lbl_cutpos, r, 2)
        self.cb_cutmode = QtWidgets.QComboBox()
        self.cb_cutmode.addItem("Remove the front side", "front")
        self.cb_cutmode.addItem("Remove the back side", "back")
        self.cb_cutmode.addItem("Keep only a slab", "slab")
        self.cb_cutmode.currentIndexChanged.connect(
            lambda *_: self._set_cut("mode", self.cb_cutmode.currentData(), render=True))
        self.sp_slab = QtWidgets.QDoubleSpinBox()
        self.sp_slab.setRange(0.1, 1000)
        self.sp_slab.setDecimals(1)
        self.sp_slab.setSuffix(" \u00b5m")
        self.sp_slab.setValue(2.0)
        self.sp_slab.setToolTip("Thickness of the slab that is kept")
        self.sp_slab.valueChanged.connect(lambda v: self._set_cut("slab", float(v)))
        r = g.rowCount()
        g.addWidget(self.cb_cutmode, r, 0, 1, 2)
        g.addWidget(self.sp_slab, r, 2)
        self.ck_plane = QtWidgets.QCheckBox("Show the plane in 3D")
        self.ck_plane.setChecked(True)
        self.ck_plane.toggled.connect(lambda v: self._set_cut("show", bool(v)))
        g.addWidget(self.ck_plane, r + 1, 0, 1, 3)
        g.setColumnStretch(1, 1)
        sv.addLayout(g)

        head("View")
        row = QtWidgets.QHBoxLayout()
        for text, az, el in (("Top", 0, 90), ("Front", 270, 0), ("Side", 0, 0), ("3D", 300, 30)):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(lambda _=False, a=az, e=el: self.set_camera(a, e))
            row.addWidget(b)
        sv.addLayout(row)
        head("Export")
        b_png = QtWidgets.QPushButton(icon("export_pdf", 16), " Snapshot (PNG)")
        b_png.clicked.connect(self.snapshot)
        sv.addWidget(b_png)
        row = QtWidgets.QHBoxLayout()
        self.sp_frames = QtWidgets.QSpinBox()
        self.sp_frames.setRange(12, 360)
        self.sp_frames.setValue(72)
        self.sp_frames.setSuffix(" frames")
        b_gif = QtWidgets.QPushButton("Turntable GIF")
        b_gif.setToolTip("One full rotation around the vertical axis as an animated GIF")
        b_gif.clicked.connect(lambda *_: self.turntable())
        row.addWidget(self.sp_frames)
        row.addWidget(b_gif)
        sv.addLayout(row)
        hint = QtWidgets.QLabel("3D: left-drag rotates, right-drag / wheel zooms, "
                                "middle-drag pans.\nOrthogonal views: click to move the cross; "
                                "wheel = scroll through the planes (over XY: Z, over YZ: X, "
                                "over XZ: Y), \u2191 / \u2193 = Z, Ctrl + wheel = zoom, "
                                "double-click = fit.\nSection: wheel moves the cut plane.\n"
                                "Q copies the view to the clipboard.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        sv.addWidget(hint)
        sv.addStretch(1)
        lay.addWidget(side_scroll)

    def _set_bg(self, *_):
        if self.gl is not None:
            self.gl.setBackgroundColor(self.cb_bg.currentData())

    # ------------------------------------------------------------------ loading
    def load(self, target):
        self._cancel.set()
        self._cancel = threading.Event()
        cancel = self._cancel
        self.pbar.setVisible(True)
        self.pbar.setValue(0)
        self.lbl_info.setText("Loading the Z-stack …")

        region = self.region

        def job():
            try:
                res = load_volume(self.path, self.p, target, cancel,
                                  lambda a, b: self.sig_progress.emit(a, b), region=region,
                                  t=self.t)
            except Exception as e:
                traceback.print_exc()
                res = e
            if not cancel.is_set():
                self.sig_loaded.emit(res)
        threading.Thread(target=job, daemon=True, name="3d-load").start()

    def _on_progress(self, a, b):
        self.pbar.setRange(0, b)
        self.pbar.setValue(a)

    def _on_loaded(self, res):
        self.pbar.setVisible(False)
        if isinstance(res, Exception) or res is None:
            self.lbl_info.setText(f"Could not load the stack: {res}")
            return
        self.vol, self.info, self.factor, stem, self.loaded_region = res
        self.stem = stem
        info = self.info
        C, Z, Y, X = self.vol.shape
        dz = info.z_um
        txt = (f"{info.w}×{info.h}×{info.n_z} voxels, shown as {X}×{Y}×{Z}"
               f"<br>XY {info.px_um * self.factor:.3g} µm, Z {dz:.3g} µm")
        self._update_region_ui()
        if not info.vz:
            txt += "<br><span style='color:#ffb454'>Z step unknown – voxels assumed cubic</span>"
        if Z < 2:
            txt += "<br><span style='color:#ffb454'>Only one plane – no 3D data</span>"
        self.lbl_info.setText(txt)
        if not self.ranges or len(self.ranges) != C:
            self.auto_contrast(False)
            self._build_channels()
        if self.pos is None or self.pos[0] >= Z or self.pos[1] >= Y or self.pos[2] >= X:
            z0 = self.start_z if 0 <= self.start_z < Z else Z // 2
            self.pos = [z0, Y // 2, X // 2]
        else:
            self.pos = [min(self.pos[0], Z - 1), min(self.pos[1], Y - 1), min(self.pos[2], X - 1)]
        self._sync_trim_labels()
        self._sync_cut_widgets()
        self.render_volume()
        self.update_ortho(fit=True)
        if self.tabs.currentIndex() == 2:
            self.update_section(fit=True)

    def _build_channels(self):
        while self.chan_box.count():
            w = self.chan_box.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.setParent(None)
        for c, nm in enumerate(self.names):
            w = QtWidgets.QWidget()
            v = QtWidgets.QVBoxLayout(w)
            v.setContentsMargins(0, 0, 0, 2)
            v.setSpacing(1)
            ck = QtWidgets.QCheckBox(nm)
            pm = QtGui.QPixmap(12, 12)
            pm.fill(QtGui.QColor(*[int(255 * x) for x in self.colors[c]]))
            ck.setIcon(QtGui.QIcon(pm))
            ck.setChecked(self.visible[c])
            ck.toggled.connect(lambda val, c=c: self._toggle(c, val))
            sl = RangeSlider()
            sl.set_color(self.colors[c])
            lo, hi, top = self.ranges[c]
            sl.set_values(lo / top, hi / top)
            sl.changed.connect(lambda a, b, c=c: self._on_range(c, a, b))
            v.addWidget(ck)
            v.addWidget(sl)
            self.chan_box.addWidget(w)

    def _toggle(self, c, v):
        self.visible[c] = bool(v)
        self._render_timer.start()
        self.update_ortho()
        self._cut_timer.start()

    def _on_range(self, c, a, b):
        lo, hi, top = self.ranges[c]
        self.ranges[c] = (a * top, max(b * top, a * top + 1e-6), top)
        self._render_timer.start()
        self.update_ortho()
        self._cut_timer.start()

    def auto_contrast(self, redraw=True):
        if self.vol is None:
            return
        self.ranges = []
        rng = np.random.default_rng(0)
        for c in range(self.vol.shape[0]):
            v = self.vol[c].ravel()
            if v.size > 2_000_000:
                v = rng.choice(v, 2_000_000, replace=False)
            v = v.astype(np.float32)
            lo, hi, mx = np.percentile(v, (50, 99.8, 100))
            self.ranges.append((float(lo), float(max(hi, lo + 1)), float(max(mx, hi + 1))))
        if redraw:
            self._build_channels()
            self.render_volume()
            self.update_ortho()
            self._cut_timer.start()

    def _normalized(self, sl=None):
        """List of normalized channels (0..1, gamma applied) of the volume or a slice."""
        g = self.sl_gamma.value() / 100.0
        out = []
        for c in range(self.vol.shape[0]):
            if not self.visible[c]:
                out.append(None)
                continue
            a = (self.vol[c] if sl is None else self.vol[c][sl]).astype(np.float32)
            lo, hi, _ = self.ranges[c]
            n = np.clip((a - lo) / (hi - lo), 0, 1)
            if g != 1:
                n = n ** g
            out.append(n)
        return out

    # ------------------------------------------------------------------ region / trim / cut
    def set_region(self, key):
        """Whole image, or the crop of the Figure / Analyze mode (loaded again: a small
        crop in full resolution)."""
        reg = None if key == "whole" else self.crops.get(key)
        if key != "whole" and reg is None:
            return
        if reg == self.region and self.vol is not None:
            return
        self.region = reg
        self.pos = None                 # other volume: the cross starts in the middle
        self.trim = [[0.0, 1.0], [0.0, 1.0], [0.0, 1.0]]
        for sl in self.trim_sliders:
            sl.set_values(0, 1)
        self.load(self.cb_quality.currentData())

    def _update_region_ui(self):
        reg = self.loaded_region
        key = "whole"
        for k, v in self.crops.items():
            if reg is not None and self.region is not None and tuple(v) == tuple(self.region):
                key = k
        for k, b in self.region_buttons.items():
            b.setChecked(k == key)
        info = self.info
        if reg is None:
            self.lbl_region.setText("The whole image.")
            return
        x0, y0, x1, y1 = reg
        um = (f"{(x1 - x0) * info.px_um:.1f} \u00d7 {(y1 - y0) * info.px_um:.1f} \u00b5m"
              if info.calibrated else f"{x1 - x0} \u00d7 {y1 - y0} px")
        res = "full resolution" if self.factor == 1 else f"reduced {self.factor}\u00d7"
        self.lbl_region.setText(f"<b>{dict(figure='Figure crop', analyze='Analyze crop').get(key, 'Crop')}</b>: "
                                f"{um} (x {x0}\u2013{x1}, y {y0}\u2013{y1}), {res}")

    def _bounds(self):
        """Index bounds of the trimmed volume: x0, x1, y0, y1, z0, z1 (volume pixels)."""
        C, Z, Y, X = self.vol.shape
        out = []
        for (a, b), n in zip(self.trim, (X, Y, Z)):
            i0 = int(np.clip(np.floor(a * n), 0, n - 1))
            i1 = int(np.clip(np.ceil(b * n), i0 + 1, n))
            out += [i0, i1]
        return out

    def _trimmed(self):
        x0, x1, y0, y1, z0, z1 = self._bounds()
        C, Z, Y, X = self.vol.shape
        return (x0, x1, y0, y1, z0, z1) != (0, X, 0, Y, 0, Z)

    def _scales(self):
        """µm per volume pixel in XY and per plane in Z (Z stretch included)."""
        info = self.info
        return info.px_um * self.factor, info.z_um * self.sp_zscale.value()

    def _on_trim(self, i, a, b):
        self.trim[i] = [float(a), float(b)]
        self._sync_trim_labels()
        self._render_timer.start()
        self._cut_timer.start()

    def reset_trim(self):
        self.trim = [[0.0, 1.0], [0.0, 1.0], [0.0, 1.0]]
        for sl in self.trim_sliders:
            sl.set_values(0, 1)
        self._sync_trim_labels()
        self._render_timer.start()
        self._cut_timer.start()

    def _sync_trim_labels(self):
        if self.vol is None:
            return
        x0, x1, y0, y1, z0, z1 = self._bounds()
        sx, sz = self._scales()
        sz_true = self.info.z_um
        for lab, (i0, i1), s_, unit in zip(self.trim_labels, ((x0, x1), (y0, y1), (z0, z1)),
                                           (sx, sx, sz_true), ("", "", "")):
            lab.setText(f"{i0 * s_:.1f}\u2013{i1 * s_:.1f} \u00b5m")
        self.trim_labels[2].setText(f"Z {z0 + 1}\u2013{z1}  ({(z1 - z0) * sz_true:.1f} \u00b5m)")

    def set_plane_angles(self, tilt, turn):
        for sp, v in ((self.sp_tilt, tilt), (self.sp_turn, turn)):
            sp.blockSignals(True)
            sp.setValue(int(v))
            sp.blockSignals(False)
        for sl, v in ((self.sl_tilt, tilt), (self.sl_turn, turn)):
            sl.blockSignals(True)
            sl.setValue(int(v))
            sl.blockSignals(False)
        self.cut["tilt"], self.cut["turn"] = float(tilt), float(turn)
        self.cut["pos"] = 0.0
        self.sl_pos.blockSignals(True)
        self.sl_pos.setValue(0)
        self.sl_pos.blockSignals(False)
        self._cut_changed(render=True)

    def _sync_cut_widgets(self):
        c = self.cut
        ws = (self.ck_cut, self.sl_tilt, self.sp_tilt, self.sl_turn, self.sp_turn, self.sl_pos,
              self.cb_cutmode, self.sp_slab, self.ck_plane)
        for w_ in ws:
            w_.blockSignals(True)
        self.ck_cut.setChecked(c["on"])
        for w_, v in ((self.sl_tilt, c["tilt"]), (self.sp_tilt, c["tilt"]),
                      (self.sl_turn, c["turn"]), (self.sp_turn, c["turn"])):
            w_.setValue(int(round(v)))
        self.sl_pos.setValue(int(round(c["pos"] * 1000)))
        self.cb_cutmode.setCurrentIndex(max(0, self.cb_cutmode.findData(c["mode"])))
        self.sp_slab.setValue(c["slab"])
        self.ck_plane.setChecked(c["show"])
        for w_ in ws:
            w_.blockSignals(False)
        self.sp_slab.setEnabled(c["mode"] == "slab")
        self._update_cutpos_label()

    def _set_cut(self, key, val, render=None):
        self.cut[key] = val
        self.sp_slab.setEnabled(self.cut["mode"] == "slab")
        # the 3D volume only has to be rendered again if the cut is on (or switched)
        self._cut_changed(render=render if render is not None else
                          (self.cut["on"] and key in ("tilt", "turn", "pos", "slab")))

    def _cut_changed(self, render=False):
        self._update_cutpos_label()
        self._cut_timer.start()
        if render:
            self._render_timer.start()

    def _cut_changed_now(self):
        if self.vol is None:
            return
        self._update_plane_item()
        if self.tabs.currentIndex() == 1:
            self.update_ortho()
        elif self.tabs.currentIndex() == 2:
            self.update_section()

    def _move_plane(self, steps):
        """Wheel over the section: the plane moves by one voxel per step."""
        if self.vol is None:
            return
        n, c, d, R = self.plane()
        sx, _ = self._scales()
        pos = float(np.clip(self.cut["pos"] + steps * sx / max(R, 1e-9), -1, 1))
        self.cut["pos"] = pos
        self.sl_pos.blockSignals(True)
        self.sl_pos.setValue(int(round(pos * 1000)))
        self.sl_pos.blockSignals(False)
        self._cut_changed(render=self.cut["on"])

    def plane(self):
        """Cut plane in µm (x, y, z display coordinates): normal n, centre c of the trimmed
        volume, offset d along n, and R = the largest offset that still meets the volume."""
        t, u = np.radians(self.cut["tilt"]), np.radians(self.cut["turn"])
        n = np.array([np.sin(t) * np.cos(u), np.sin(t) * np.sin(u), np.cos(t)])
        x0, x1, y0, y1, z0, z1 = self._bounds()
        sx, sz = self._scales()
        lo = np.array([x0 * sx, y0 * sx, z0 * sz])
        hi = np.array([x1 * sx, y1 * sx, z1 * sz])
        c = (lo + hi) / 2
        R = float(np.abs(n) @ ((hi - lo) / 2))
        return n, c, self.cut["pos"] * R, R

    def _update_cutpos_label(self):
        if self.vol is None:
            self.lbl_cutpos.setText("")
            return
        n, c, d, R = self.plane()
        self.lbl_cutpos.setText(f"{d:+.1f} \u00b5m")

    def _box_corners(self):
        x0, x1, y0, y1, z0, z1 = self._bounds()
        sx, sz = self._scales()
        return np.array([[x, y, z] for x in (x0 * sx, x1 * sx) for y in (y0 * sx, y1 * sx)
                         for z in (z0 * sz, z1 * sz)])

    def plane_polygon(self):
        """Corners of the cut plane inside the trimmed volume (µm), in order."""
        n, c, d, R = self.plane()
        P = self._box_corners()
        f = (P - c) @ n - d
        pts = []
        edges = [(i, j) for i in range(8) for j in range(i + 1, 8)
                 if bin(i ^ j).count("1") == 1]
        for i, j in edges:
            if f[i] == 0:
                pts.append(P[i])
            if (f[i] < 0 < f[j]) or (f[j] < 0 < f[i]):
                pts.append(P[i] + (P[j] - P[i]) * f[i] / (f[i] - f[j]))
        if len(pts) < 3:
            return None
        pts = np.unique(np.round(np.array(pts), 6), axis=0)
        if len(pts) < 3:
            return None
        u, v = self._plane_basis(n)
        m = pts.mean(axis=0)
        ang = np.arctan2((pts - m) @ v, (pts - m) @ u)
        return pts[np.argsort(ang)]

    @staticmethod
    def _plane_basis(n):
        """Two in-plane directions: v 'down' (along Z, or Y for horizontal planes), u to the
        right - so that XY, XZ and YZ sections look like the orthogonal views."""
        ref = np.array([0.0, 1.0, 0.0]) if abs(n[2]) > 0.95 else np.array([0.0, 0.0, 1.0])
        v = ref - (ref @ n) * n
        v /= np.linalg.norm(v)
        u = np.cross(v, n)
        u /= np.linalg.norm(u)
        if u @ np.array([1.0, 0.7, 0.0]) < 0:
            u = -u
        return u, v

    def _to_gl(self, pts):
        """µm (x, y, z display) -> coordinates of the 3D scene."""
        C, Z, Y, X = self.vol.shape
        sx, sz = self._scales()
        an = self._z_aspect()
        p = np.asarray(pts, float)
        return np.column_stack([p[:, 0] / sx - X / 2, Y / 2 - p[:, 1] / sx,
                                p[:, 2] / sx - Z * an / 2])

    def _update_plane_item(self):
        if self.gl is None or self.vol is None:
            return
        import pyqtgraph.opengl as gl
        poly = self.plane_polygon() if (self.cut["show"] and
                                        (self.cut["on"] or self.tabs.currentIndex() == 2)) \
            else None
        if poly is None:
            if self.plane_item is not None:
                self.plane_item.setVisible(False)
            return
        pts = self._to_gl(np.vstack([poly, poly[:1]]))
        if self.plane_item is None:
            self.plane_item = gl.GLLinePlotItem(pos=pts, color=(1.0, 0.3, 0.86, 1.0), width=2,
                                                antialias=True, mode="line_strip")
            self.gl.addItem(self.plane_item)
        else:
            self.plane_item.setData(pos=pts)
        self.plane_item.setVisible(True)

    def _cut_keep(self, xs, ys, zs):
        """Boolean mask (len(zs), len(ys), len(xs)) of the voxels the cut keeps (µm)."""
        n, c, d, R = self.plane()
        dist = (n[0] * (xs - c[0]))[None, None, :] + (n[1] * (ys - c[1]))[None, :, None] + \
            (n[2] * (zs - c[2]))[:, None, None] - d
        mode = self.cut["mode"]
        if mode == "slab":
            return np.abs(dist) <= self.cut["slab"] / 2
        return dist <= 0 if mode == "front" else dist >= 0

    # ------------------------------------------------------------------ section
    def update_section(self, fit=False):
        """Image in the cut plane (any orientation), trilinear interpolation."""
        if self.vol is None:
            return
        n, c, d, R = self.plane()
        u, v = self._plane_basis(n)
        q = c + d * n
        P = self._box_corners() - q
        pu, pv = P @ u, P @ v
        umin, umax, vmin, vmax = pu.min(), pu.max(), pv.min(), pv.max()
        sx, sz = self._scales()
        step = max(sx, (umax - umin) / 1024, (vmax - vmin) / 1024)
        nu = max(2, int(np.ceil((umax - umin) / step)))
        nv = max(2, int(np.ceil((vmax - vmin) / step)))
        a = umin + (np.arange(nu) + 0.5) * step
        b = vmin + (np.arange(nv) + 0.5) * step
        pts = q[None, None, :] + b[:, None, None] * v + a[None, :, None] * u     # (nv, nu, 3)
        zi = pts[..., 2] / sz - 0.5
        yi = pts[..., 1] / sx - 0.5
        xi = pts[..., 0] / sx - 0.5
        x0, x1, y0, y1, z0, z1 = self._bounds()
        inside = (xi >= x0 - 0.5) & (xi <= x1 - 0.5) & (yi >= y0 - 0.5) & (yi <= y1 - 0.5) & \
            (zi >= z0 - 0.5) & (zi <= z1 - 0.5)
        g = self.sl_gamma.value() / 100.0
        norms = []
        for ch in range(self.vol.shape[0]):
            if not self.visible[ch]:
                norms.append(None)
                continue
            val = self._trilinear(self.vol[ch], zi, yi, xi)
            lo, hi, _ = self.ranges[ch]
            nn = np.clip((val - lo) / (hi - lo), 0, 1)
            if g != 1:
                nn = nn ** g
            nn[~inside] = 0
            norms.append(nn)
        rgb = self._composite(norms)
        if rgb is None:
            self.sec_img.clear()
        else:
            # outside the (trimmed) volume: transparent
            rgba = np.dstack([rgb, np.where(inside, 255, 0).astype(np.uint8)])
            self.sec_img.setImage(rgba, autoLevels=False, levels=(0, 255))
            self.sec_img.setRect(QtCore.QRectF(umin, vmin, nu * step, nv * step))
        if fit or not getattr(self, "_sec_fitted", False):
            self.svb.setRange(QtCore.QRectF(umin, vmin, nu * step, nv * step), padding=0.03)
            self._sec_fitted = True
        on = "the 3D view is cut here" if self.cut["on"] else \
            "tick 'Cut the 3D view along the plane' to cut the 3D view here"
        self.lbl_section.setText(
            f"Section through the volume: tilt {self.cut['tilt']:.0f}\u00b0, turn "
            f"{self.cut['turn']:.0f}\u00b0, position {d:+.1f} \u00b5m \u2013 {on}. "
            f"Mouse wheel: move the plane; settings: 'Cut plane' on the right. "
            f"{nu} \u00d7 {nv} px, {step:.3g} \u00b5m/px.")
        self._update_plane_item()

    @staticmethod
    def _trilinear(a, zi, yi, xi):
        """Trilinear interpolation of a (Z, Y, X) array (any dtype) at float indices."""
        Z, Y, X = a.shape
        out = np.zeros(zi.shape, np.float32)
        z0 = np.floor(zi).astype(np.int64)
        y0 = np.floor(yi).astype(np.int64)
        x0 = np.floor(xi).astype(np.int64)
        fz, fy, fx = (zi - z0).astype(np.float32), (yi - y0).astype(np.float32), \
            (xi - x0).astype(np.float32)
        for dz in (0, 1):
            wz = fz if dz else 1 - fz
            zz = np.clip(z0 + dz, 0, Z - 1)
            for dy in (0, 1):
                wy = fy if dy else 1 - fy
                yy = np.clip(y0 + dy, 0, Y - 1)
                for dx in (0, 1):
                    wx = fx if dx else 1 - fx
                    xx = np.clip(x0 + dx, 0, X - 1)
                    out += wz * wy * wx * a[zz, yy, xx].astype(np.float32)
        return out

    def copy_to_clipboard(self):
        """Q: the current view (3D, orthogonal views or section) to the clipboard."""
        if self.vol is None:
            return
        img = self._grab()
        QtWidgets.QApplication.clipboard().setImage(img)
        view = self.tabs.tabText(self.tabs.currentIndex())
        self.win.status(f"Copied to the clipboard: {view} ({img.width()} \u00d7 "
                        f"{img.height()} px)", "ok", 6000)
        self.lbl_info.setToolTip(f"Copied: {view}")

    # ------------------------------------------------------------------ 3D
    def _ensure_gl(self):
        if self.gl is not None or not self._gl_ok:
            return self.gl is not None
        try:
            self.gl = make_gl_view()
            self.gl.setBackgroundColor(self.cb_bg.currentData())
            self.gl_box.addWidget(self.gl)
            self.gl_box.setCurrentWidget(self.gl)
            return True
        except Exception as e:
            traceback.print_exc()
            self._gl_ok = False
            self.lbl_gl.setText(f"3D rendering is not available: {e}")
            return False

    def render_volume(self):
        if self.vol is None or not self._ensure_gl():
            return
        try:
            self._render_volume()
        except Exception as e:
            traceback.print_exc()
            self.lbl_info.setText(self.lbl_info.text().split("<br><span style='color:#ff6b6b'>")[0]
                                  + f"<br><span style='color:#ff6b6b'>3D rendering failed: {e}. "
                                    "Try 'Fast' quality \u2013 the orthogonal views always work."
                                    "</span>")

    def _texture_steps(self, shape=None):
        """Steps in XY and Z so that the texture fits the graphics card and the budget."""
        C, Z, Y, X = shape if shape is not None else self.vol.shape
        mx = getattr(self.gl, "max_3d", 2048) or 2048
        sxy = max(1, int(np.ceil(max(X, Y) / mx)))
        sz = max(1, int(np.ceil(Z / mx)))
        while (X // sxy) * (Y // sxy) * (Z // sz) * 4 > TEXTURE_BUDGET:
            if Z // sz > max(X, Y) // sxy:
                sz += 1
            else:
                sxy += 1
        return sxy, sz

    def _render_volume(self):
        import pyqtgraph.opengl as gl
        bx0, bx1, by0, by1, bz0, bz1 = self._bounds()
        sub = self.vol[:, bz0:bz1, by0:by1, bx0:bx1]          # trimmed part
        sxy, sz = self._texture_steps(sub.shape)
        vol = sub[:, ::sz, ::sxy, ::sxy]
        C, Z, Y, X = vol.shape
        cut = self.cut["on"]
        if cut:
            um_xy, um_z = self._scales()
            xs_um = (bx0 + np.arange(X) * sxy + 0.5) * um_xy
            ys_um = (by0 + np.arange(Y) * sxy + 0.5) * um_xy
            zs_all = (bz0 + np.arange(Z) * sz + 0.5) * um_z
        g = self.sl_gamma.value() / 100.0
        mode = self.cb_mode.currentData()
        op = self.sl_opacity.value() / 100.0
        if mode == "additive":          # every slice adds up -> much lower alpha needed
            op = 0.25 * op ** 2
        data = np.empty((X, Y, Z, 4), np.ubyte)
        step = max(1, int(32e6 // max(Y * X * 4, 1)))       # a few Z planes at a time
        for z0 in range(0, Z, step):
            z1 = min(Z, z0 + step)
            rgb = np.zeros((z1 - z0, Y, X, 3), np.float32)
            alpha = np.zeros((z1 - z0, Y, X), np.float32)
            for c in range(C):
                if not self.visible[c]:
                    continue
                lo, hi, _ = self.ranges[c]
                n = np.clip((vol[c, z0:z1].astype(np.float32) - lo) / (hi - lo), 0, 1)
                if g != 1:
                    n **= g
                rgb += n[..., None] * np.asarray(self.colors[c], np.float32)
                np.maximum(alpha, n, out=alpha)
            np.clip(rgb, 0, 1, out=rgb)
            if cut:                     # cut plane: voxels on the removed side are invisible
                alpha *= self._cut_keep(xs_um, ys_um, zs_all[z0:z1])
            # (Z, Y, X) -> (X, Y, Z); Y flipped so that the top view looks like the image
            data[:, :, z0:z1, :3] = (rgb[:, ::-1].transpose(2, 1, 0, 3) * 255).astype(np.ubyte)
            data[:, :, z0:z1, 3] = (np.clip(alpha * op, 0, 1)[:, ::-1].transpose(2, 1, 0)
                                    * 255).astype(np.ubyte)
        if self.vol_item is not None:
            self.gl.removeItem(self.vol_item)
        self.vol_item = gl.GLVolumeItem(data, sliceDensity=2, smooth=True, glOptions=mode)
        self._tex = (sxy, sz)
        self._sub = (bx0, by0, bz0, by0 + (Y - 1) * sxy)     # last sampled row (Y is flipped)
        self.gl.addItem(self.vol_item)
        if self.box_item is None:
            self.box_item = gl.GLBoxItem(color=(150, 170, 200, 120))
            self.gl.addItem(self.box_item)
            self.box_item.setVisible(self.ck_box.isChecked())
            self.set_camera(300, 30, first=True)
        if self.trim_item is None:
            self.trim_item = gl.GLBoxItem(color=(255, 214, 0, 160))
            self.gl.addItem(self.trim_item)
        self.place_volume()
        self._update_plane_item()

    def _z_aspect(self):
        info = self.info
        return info.z_um / (info.px_um * self.factor) * self.sp_zscale.value()

    def place_volume(self):
        if self.vol_item is None:
            return
        C, Z, Y, X = self.vol.shape
        an = self._z_aspect()
        sxy, sz = getattr(self, "_tex", (1, 1))
        bx0, by0, bz0, by_last = getattr(self, "_sub", (0, 0, 0, Y - 1))
        self.box_item.resetTransform()
        self.box_item.setSize(X, Y, Z * an)
        self.box_item.translate(-X / 2, -Y / 2, -Z * an / 2)
        it = self.vol_item
        it.resetTransform()
        it.scale(sxy, sxy, an * sz)                 # texture voxels -> volume pixels
        # the trimmed part where it lies in the whole volume (Y is flipped)
        it.translate(bx0 - X / 2, Y / 2 - 1 - by_last, bz0 * an - Z * an / 2)
        if self.trim_item is not None:
            x0, x1, y0, y1, z0, z1 = self._bounds()
            self.trim_item.resetTransform()
            self.trim_item.setSize(x1 - x0, y1 - y0, (z1 - z0) * an)
            self.trim_item.translate(x0 - X / 2, Y / 2 - y1, z0 * an - Z * an / 2)
            self.trim_item.setVisible(self._trimmed())
        self._update_plane_item()

    def set_camera(self, az, el, first=False):
        if self.gl is None or self.vol is None:
            return
        C, Z, Y, X = self.vol.shape
        dist = max(X, Y, Z * self._z_aspect()) * 1.9
        self.gl.setCameraPosition(pos=QtGui.QVector3D(0, 0, 0), distance=dist,
                                  elevation=el, azimuth=az)

    # ------------------------------------------------------------------ orthogonal views
    def _tab_changed(self):
        if self.tabs.currentIndex() == 1:
            self.update_ortho()
        elif self.tabs.currentIndex() == 2:
            self.update_section(fit=True)

    def _composite(self, norms):
        rgb = None
        for c, n in enumerate(norms):
            if n is None:
                continue
            if rgb is None:
                rgb = np.zeros(n.shape + (3,), np.float32)
            col = np.asarray(self.colors[c], np.float32)
            rgb = 1 - (1 - rgb) * (1 - n[..., None] * col)
        if rgb is None:
            return None
        return (rgb * 255).astype(np.uint8)

    def update_ortho(self, fit=False):
        if self.vol is None:
            return
        C, Z, Y, X = self.vol.shape
        z, y, x = self.pos
        info = self.info
        sx = info.px_um * self.factor           # µm per volume pixel in XY
        sz = info.z_um * self.sp_zscale.value()
        W, H, D = X * sx, Y * sx, Z * sz
        gap = max(W, H) * 0.02
        xy = self._composite(self._normalized((z, slice(None), slice(None))))     # (Y, X)
        xz = self._composite(self._normalized((slice(None), y, slice(None))))     # (Z, X)
        yz = self._composite(self._normalized((slice(None), slice(None), x)))     # (Z, Y)
        self._geom = (W, H, D, gap, sx, sz)
        self._sync_z_slider()
        if xy is None:
            for it in self.o_imgs:
                it.clear()
            self.cross.setData([], [])
            return
        a, b, c = self.o_imgs
        a.setImage(xy, autoLevels=False, levels=(0, 255))
        a.setRect(QtCore.QRectF(0, 0, W, H))
        b.setImage(np.ascontiguousarray(yz.transpose(1, 0, 2)), autoLevels=False, levels=(0, 255))
        b.setRect(QtCore.QRectF(W + gap, 0, D, H))                               # YZ right
        c.setImage(xz, autoLevels=False, levels=(0, 255))
        c.setRect(QtCore.QRectF(0, H + gap, W, D))                               # XZ below
        px, py, pz = (x + 0.5) * sx, (y + 0.5) * sx, (z + 0.5) * sz
        segs = [(px, 0), (px, H), (0, py), (W, py),                              # XY
                (W + gap, py), (W + gap + D, py), (W + gap + pz, 0), (W + gap + pz, H),   # YZ
                (px, H + gap), (px, H + gap + D), (0, H + gap + pz), (W, H + gap + pz)]   # XZ
        self.cross.setData([s[0] for s in segs], [s[1] for s in segs])
        for lab, (lx, ly) in zip(self.o_labels, ((0, 0), (W + gap, 0), (0, H + gap))):
            lab.setPos(lx, ly)
        self._geom = (W, H, D, gap, sx, sz)
        self._update_cutlines()
        if fit:
            self.ovb.setRange(QtCore.QRectF(0, 0, W + gap + D, H + gap + D), padding=0.03)

    def _update_cutlines(self):
        """Where the cut plane meets the three orthogonal views (magenta lines)."""
        if not (self.cut["on"] or self.tabs.currentIndex() == 2) or not hasattr(self, "_geom"):
            self.cutline.setData([], [])
            return
        W, H, D, gap, sx, sz = self._geom
        n, c, d, R = self.plane()
        z, y, x = self.pos
        pz, py, px = (z + 0.5) * sz, (y + 0.5) * sx, (x + 0.5) * sx
        e = d + n @ c                       # plane: n . p = e

        def seg(a, b, k, w, h):
            """Line a*u + b*v = k inside [0, w] x [0, h] -> two points or None."""
            pts = []
            if abs(b) > 1e-12:
                for u in (0.0, w):
                    v = (k - a * u) / b
                    if 0 <= v <= h:
                        pts.append((u, v))
            if abs(a) > 1e-12:
                for v in (0.0, h):
                    u = (k - b * v) / a
                    if 0 <= u <= w:
                        pts.append((u, v))
            pts = list(dict.fromkeys((round(p[0], 6), round(p[1], 6)) for p in pts))
            return pts[:2] if len(pts) >= 2 else None
        xs, ys = [], []
        s1 = seg(n[0], n[1], e - n[2] * pz, W, H)                 # XY at z
        if s1:
            xs += [s1[0][0], s1[1][0]]
            ys += [s1[0][1], s1[1][1]]
        s2 = seg(n[2], n[1], e - n[0] * px, D, H)                 # YZ at x: u = z, v = y
        if s2:
            xs += [W + gap + s2[0][0], W + gap + s2[1][0]]
            ys += [s2[0][1], s2[1][1]]
        s3 = seg(n[0], n[2], e - n[1] * py, W, D)                 # XZ at y: u = x, v = z
        if s3:
            xs += [s3[0][0], s3[1][0]]
            ys += [H + gap + s3[0][1], H + gap + s3[1][1]]
        self.cutline.setData(xs, ys)

    def _sync_z_slider(self):
        C, Z, Y, X = self.vol.shape
        z, y, x = self.pos
        self.sl_z.blockSignals(True)
        self.sl_z.setRange(1, max(1, Z))
        self.sl_z.setValue(z + 1)
        self.sl_z.blockSignals(False)
        self.sl_z.setEnabled(Z > 1)
        self.lbl_pos.setText(f"Z {z + 1}/{Z}  \u00b7  Y {y + 1}/{Y}  \u00b7  X {x + 1}/{X}")

    def set_plane(self, z=None, y=None, x=None):
        """Moves the cross of the orthogonal views (volume pixels, clipped)."""
        if self.vol is None or self.pos is None:
            return
        C, Z, Y, X = self.vol.shape
        p = list(self.pos)
        for i, (v, n) in enumerate(((z, Z), (y, Y), (x, X))):
            if v is not None:
                p[i] = int(np.clip(v, 0, n - 1))
        if p != self.pos:
            self.pos = p
            self.update_ortho()

    def _ortho_wheel(self, steps, q):
        """Wheel over a view moves through its planes: XY -> Z, YZ -> X, XZ -> Y."""
        if self.vol is None or not hasattr(self, "_geom"):
            return
        W, H, D, gap, sx, sz = self._geom
        z, y, x = self.pos
        qx, qy = q.x(), q.y()
        if qx >= W + gap / 2 and qy <= H:
            self.set_plane(x=x + steps)
        elif qy >= H + gap / 2 and qx <= W:
            self.set_plane(y=y + steps)
        else:
            self.set_plane(z=z + steps)

    def keyPressEvent(self, ev):
        if self.tabs.currentIndex() == 1 and self.vol is not None and self.pos is not None:
            k = ev.key()
            d = {Qt.Key_Up: 1, Qt.Key_PageUp: 1, Qt.Key_Down: -1, Qt.Key_PageDown: -1}.get(k)
            if d is not None:
                self.set_plane(z=self.pos[0] + d)
                ev.accept()
                return
            if k == Qt.Key_Home:
                self.set_plane(z=0)
                return
            if k == Qt.Key_End:
                self.set_plane(z=self.vol.shape[1] - 1)
                return
        super().keyPressEvent(ev)

    def _ortho_click(self, ev):
        if self.vol is None or not hasattr(self, "_geom"):
            return
        if ev.button() == Qt.LeftButton and ev.double():
            W, H, D, gap, sx, sz = self._geom
            self.ovb.setRange(QtCore.QRectF(0, 0, W + gap + D, H + gap + D), padding=0.03)
            return
        if ev.button() != Qt.LeftButton:
            return
        q = self.ovb.mapSceneToView(ev.scenePos())
        W, H, D, gap, sx, sz = self._geom
        C, Z, Y, X = self.vol.shape
        z, y, x = self.pos
        qx, qy = q.x(), q.y()
        if qx <= W and qy <= H:
            x, y = qx / sx, qy / sx
        elif qx >= W + gap and qy <= H:
            z, y = (qx - W - gap) / sz, qy / sx
        elif qx <= W and qy >= H + gap:
            x, z = qx / sx, (qy - H - gap) / sz
        else:
            return
        self.pos = [int(np.clip(z, 0, Z - 1)), int(np.clip(y, 0, Y - 1)), int(np.clip(x, 0, X - 1))]
        self.update_ortho()

    def wheelEvent(self, ev):
        """Wheel over the Z slider row (outside the image): Z plane."""
        if self.tabs.currentIndex() == 1 and self.vol is not None and self.pos is not None \
                and not (ev.modifiers() & Qt.ControlModifier):
            self._wheel_acc = getattr(self, "_wheel_acc", 0) + ev.angleDelta().y()
            d = int(self._wheel_acc / 120)
            if d:
                self._wheel_acc -= d * 120
                self.set_plane(z=self.pos[0] + d)
            ev.accept()
            return
        super().wheelEvent(ev)

    # ------------------------------------------------------------------ export
    def _out_dir(self):
        base = self.win.out_path("exports") if self.win.out_dir else Path(self.path).parent
        d = base / "3D"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _grab(self):
        if self.tabs.currentIndex() == 0 and self.gl is not None:
            return self.gl.grabFramebuffer()
        return self.tabs.currentWidget().grab().toImage()

    def snapshot(self):
        if self.vol is None:
            return
        view = ("3D", "ortho", "section")[min(self.tabs.currentIndex(), 2)]
        f = self._out_dir() / f"{safe_name(self.stem, 60)}_S{self.p + 1:03d}_{view}.png"
        k = 2
        while f.exists():
            f = f.with_name(f"{safe_name(self.stem, 60)}_S{self.p + 1:03d}_{view}_{k}.png")
            k += 1
        self._grab().save(str(f))
        self.win.status(f"Snapshot saved: {f.name}", "ok", 8000)
        self.lbl_info.setToolTip(str(f))
        return f

    def turntable(self, wait_paint=True):
        if self.vol is None or self.gl is None:
            QtWidgets.QMessageBox.information(self, "Turntable", "Needs the 3D volume view (OpenGL).")
            return None
        from PIL import Image
        self.tabs.setCurrentIndex(0)
        n = self.sp_frames.value()
        opts = self.gl.opts
        az0 = opts["azimuth"]
        frames = []
        dlg = QtWidgets.QProgressDialog("Rendering the animation …", "Cancel", 0, n, self)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(300)
        for i in range(n):
            if dlg.wasCanceled():
                break
            self.gl.setCameraPosition(azimuth=az0 + 360.0 * i / n)
            img = self.gl.grabFramebuffer().convertToFormat(QtGui.QImage.Format_RGB888)
            w, h = img.width(), img.height()
            ptr = img.constBits()
            arr = np.frombuffer(ptr, np.uint8, img.bytesPerLine() * h).reshape(h, img.bytesPerLine())
            arr = arr[:, :w * 3].reshape(h, w, 3).copy()
            frames.append(Image.fromarray(arr))
            dlg.setValue(i + 1)
        self.gl.setCameraPosition(azimuth=az0)
        dlg.close()
        if len(frames) < n:
            return None
        f = self._out_dir() / f"{safe_name(self.stem, 60)}_S{self.p + 1:03d}_turntable.gif"
        pal = [fr.convert("P", palette=Image.ADAPTIVE, colors=255) for fr in frames]
        pal[0].save(str(f), save_all=True, append_images=pal[1:], duration=int(4000 / n), loop=0,
                    optimize=False, disposal=2)
        self.win.status(f"Animation saved: {f.name}", "ok", 8000)
        return f

    def closeEvent(self, ev):
        self._cancel.set()
        try:
            self.win._windows_3d.remove(self)
        except Exception:
            pass
        super().closeEvent(ev)
