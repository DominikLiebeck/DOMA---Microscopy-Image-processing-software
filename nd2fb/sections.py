"""Section view (like Imaris 'Section'): the XY plane with the two orthogonal slices XZ
(below) and YZ (right) through a crosshair. Click or drag in any of the three to move the
crosshair; the mouse wheel steps Z; the time point can be typed or played. Distances use the
real voxel size (Z stretched to its µm)."""

import threading

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

from .core import auto_levels, norm_img, screen_blend, to_u8
from .widgets import PlaneSpin, PlayButton

CROSS = (255, 214, 10, 200)


class _Box(pg.ViewBox):
    """Click / drag = move the crosshair; wheel = Z (XY) or zoom (Ctrl)."""
    sigPick = Signal(float, float)
    sigWheel = Signal(int)

    def __init__(self, lock=True):
        super().__init__(lockAspect=lock, invertY=True, enableMenu=False)
        self.setMouseEnabled(False, False)
        self._acc = 0

    def mouseClickEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            p = self.mapSceneToView(ev.scenePos())
            self.sigPick.emit(p.x(), p.y())
            ev.accept()

    def mouseDragEvent(self, ev, axis=None):
        if ev.button() == Qt.LeftButton:
            p = self.mapSceneToView(ev.scenePos())
            self.sigPick.emit(p.x(), p.y())
            ev.accept()
        else:
            ev.ignore()

    def wheelEvent(self, ev, axis=None):
        if ev.modifiers() & Qt.ControlModifier:
            s = 0.87 if ev.delta() > 0 else 1 / 0.87
            c = self.mapSceneToView(ev.scenePos())
            if self.state["aspectLocked"]:
                self.scaleBy((s, s), c)
            else:                               # XZ / YZ: zoom along the linked axis only
                self.scaleBy((s, 1) if self.linkedView(0) else (1, s), c)
            ev.accept()
            return
        self._acc += ev.delta()
        n = int(self._acc / 120)
        if n:
            self._acc -= n * 120
            self.sigWheel.emit(n)
        ev.accept()


class SectionWindow(QtWidgets.QWidget):
    sig_loaded = Signal(object)
    sig_progress = Signal(int, int)

    def __init__(self, win, path, p, names, colors, ranges=None, z=0, t=0, region=None):
        super().__init__(None, Qt.Window)
        self.win, self.path, self.p = win, path, p
        self.names, self.colors = list(names), [tuple(c) for c in colors]
        self.ranges_in = ranges
        self.region = region
        self.t = int(t)
        self.vol = None
        self.x = self.y = 0
        self.z = int(z)
        self._cancel = threading.Event()
        self.setWindowTitle("Section View")
        self.resize(1100, 820)
        self._build()
        self.sig_loaded.connect(self._on_loaded)
        self.sig_progress.connect(lambda a, b: self.lbl_info.setText(
            f"Loading plane {a} / {b} …"))
        self._load()

    # ---------------------------------------------------------------- UI
    def _build(self):
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(8, 8, 8, 6)
        self.glw = pg.GraphicsLayoutWidget()
        self.glw.setBackground((14, 14, 16))
        self.glw.ci.setSpacing(6)
        # XZ / YZ follow the XY view (pan and zoom), so the three always line up
        self.vb_xy, self.vb_yz, self.vb_xz = _Box(), _Box(lock=False), _Box(lock=False)
        self.glw.addItem(self.vb_xy, 0, 0)
        self.glw.addItem(self.vb_yz, 0, 1)
        self.glw.addItem(self.vb_xz, 1, 0)
        self.lbl_corner = pg.LabelItem(justify="left", color="#9aa0a6")
        self.glw.addItem(self.lbl_corner, 1, 1)
        self.im = {}
        self.lines = {}
        for key, vb in (("xy", self.vb_xy), ("yz", self.vb_yz), ("xz", self.vb_xz)):
            it = pg.ImageItem(axisOrder="row-major")
            vb.addItem(it)
            self.im[key] = it
            pen = pg.mkPen(CROSS, width=1, style=Qt.DashLine)
            h = pg.InfiniteLine(angle=0, pen=pen, movable=False)
            vv = pg.InfiniteLine(angle=90, pen=pen, movable=False)
            vb.addItem(h)
            vb.addItem(vv)
            self.lines[key] = (h, vv)
        self.vb_xy.sigPick.connect(lambda x, y: self.set_pos(x=x, y=y))
        self.vb_xz.sigPick.connect(lambda x, z: self.set_pos(x=x, z=z / self.zs))
        self.vb_yz.sigPick.connect(lambda z, y: self.set_pos(y=y, z=z / self.zs))
        for vb in (self.vb_xy, self.vb_xz, self.vb_yz):
            vb.sigWheel.connect(lambda n: self.set_pos(z=self.z + n))
        v.addWidget(self.glw, 1)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(6)
        bar.addWidget(QtWidgets.QLabel("Z"))
        self.sp_z = PlaneSpin("Z plane – type a number and press Enter (wheel: step)")
        self.sp_z.valueChanged.connect(lambda val: self.set_pos(z=val - 1))
        bar.addWidget(self.sp_z)
        self.play_z = PlayButton(lambda: self.set_pos(z=(self.z + 1) % max(1, self.n_z())),
                                 "Play through the Z planes")
        bar.addWidget(self.play_z)
        self.t_box = QtWidgets.QWidget()
        tb = QtWidgets.QHBoxLayout(self.t_box)
        tb.setContentsMargins(12, 0, 0, 0)
        tb.addWidget(QtWidgets.QLabel("T"))
        self.sp_t = PlaneSpin("Time point – type a number and press Enter")
        self.sp_t.valueChanged.connect(lambda val: self.set_t(val - 1))
        tb.addWidget(self.sp_t)
        self.t_box.setVisible(False)
        bar.addWidget(self.t_box)
        bar.addSpacing(12)
        self.ck_cross = QtWidgets.QCheckBox("Crosshair")
        self.ck_cross.setChecked(True)
        self.ck_cross.toggled.connect(self._show_lines)
        bar.addWidget(self.ck_cross)
        self.cb_ranges = QtWidgets.QComboBox()
        self.cb_ranges.addItem("Contrast: as in DOMA", "doma")
        self.cb_ranges.addItem("Contrast: auto (whole stack)", "auto")
        self.cb_ranges.setToolTip("Display range of the channels: the one set in the main "
                                  "window, or an auto contrast of the whole stack")
        self.cb_ranges.currentIndexChanged.connect(lambda *_: self._set_ranges())
        bar.addWidget(self.cb_ranges)
        b = QtWidgets.QPushButton("Copy")
        b.setToolTip("Copy the three views as one picture")
        b.clicked.connect(self.copy)
        bar.addWidget(b)
        b = QtWidgets.QPushButton("Reset view")
        b.clicked.connect(self._fit)
        bar.addWidget(b)
        bar.addStretch(1)
        self.lbl_info = QtWidgets.QLabel("")
        self.lbl_info.setObjectName("hint")
        bar.addWidget(self.lbl_info)
        v.addLayout(bar)
        QtGui.QShortcut(QtGui.QKeySequence("Up"), self, lambda: self.set_pos(z=self.z + 1))
        QtGui.QShortcut(QtGui.QKeySequence("Down"), self, lambda: self.set_pos(z=self.z - 1))
        QtGui.QShortcut(QtGui.QKeySequence("Escape"), self, self.close)

    # ---------------------------------------------------------------- data
    def n_z(self):
        return self.vol.shape[1] if self.vol is not None else 1

    def _load(self):
        from .view3d import load_volume
        self._cancel.set()
        self._cancel = threading.Event()
        cancel = self._cancel
        self.lbl_info.setText("Loading …")

        def job():
            try:
                res = load_volume(self.path, self.p, 1400, cancel,
                                  lambda a, b: self.sig_progress.emit(a, b),
                                  region=self.region, t=self.t)
            except Exception as e:                # drive gone, unreadable file …
                res = e
            if not cancel.is_set():
                self.sig_loaded.emit(res)
        threading.Thread(target=job, daemon=True).start()

    def _on_loaded(self, res):
        if isinstance(res, Exception) or res is None:
            self.lbl_info.setText(f"Could not load the stack: {res}")
            return
        vol, info, f, stem, region = res
        first = self.vol is None
        self.vol = vol.astype(np.float32)
        self.info, self.f = info, f
        C, Z, H, W = self.vol.shape
        px = info.px_um * f
        self.zs = max(0.2, min(20.0, info.z_um / px)) if Z > 1 else 1.0   # Z stretch
        self.setWindowTitle(f"Section View – {stem}" + (f" #{self.p + 1}"
                                                              if info.label else ""))
        if first:
            self.x, self.y = W // 2, H // 2
            self.z = int(np.clip(self.z, 0, Z - 1))
        n_t = max(1, int(getattr(info, "n_t", 1) or 1))
        self.t_box.setVisible(n_t > 1)
        self.sp_t.set_quiet(self.t + 1, n_t)
        self._set_ranges(redraw=False)
        self.redraw()
        if first:
            self._fit()

    def _set_ranges(self, redraw=True):
        if self.vol is None:
            return
        C = self.vol.shape[0]
        use = self.cb_ranges.currentData()
        rin = self.ranges_in
        if use == "doma" and rin and len(rin) == C and all(r for r in rin):
            self.ranges = [(float(a), float(b)) for a, b in rin]
        else:
            self.ranges = []
            for c in range(C):
                sub = self.vol[c, ::max(1, self.vol.shape[1] // 8), ::2, ::2]
                lo, hi = auto_levels(sub)[:2]
                self.ranges.append((float(lo), float(hi)))
        if redraw:
            self.redraw()

    def _rgb(self, planes):
        """planes: (C, a, b) -> RGB uint8 with the channel colours."""
        norms = [norm_img(planes[c], *self.ranges[c]) for c in range(planes.shape[0])]
        cols = [self.colors[c] if c < len(self.colors) else (1, 1, 1)
                for c in range(planes.shape[0])]
        return to_u8(screen_blend(norms, cols, [True] * len(norms)))

    def redraw(self):
        if self.vol is None:
            return
        C, Z, H, W = self.vol.shape
        self.x = int(np.clip(self.x, 0, W - 1))
        self.y = int(np.clip(self.y, 0, H - 1))
        self.z = int(np.clip(self.z, 0, Z - 1))
        zs = self.zs
        self.im["xy"].setImage(self._rgb(self.vol[:, self.z]), autoLevels=False,
                               levels=(0, 255))
        xz = self._rgb(self.vol[:, :, self.y, :])               # (Z, W)
        yz = self._rgb(np.transpose(self.vol[:, :, :, self.x], (0, 2, 1)))   # (H, Z)
        self.im["xz"].setImage(xz, autoLevels=False, levels=(0, 255))
        self.im["xz"].setRect(QtCore.QRectF(0, 0, W, Z * zs))
        self.im["yz"].setImage(yz, autoLevels=False, levels=(0, 255))
        self.im["yz"].setRect(QtCore.QRectF(0, 0, Z * zs, H))
        self.im["xy"].setRect(QtCore.QRectF(0, 0, W, H))
        zc = (self.z + 0.5) * zs
        for key, (hy, vx) in self.lines.items():
            if key == "xy":
                hy.setValue(self.y + 0.5)
                vx.setValue(self.x + 0.5)
            elif key == "xz":
                hy.setValue(zc)
                vx.setValue(self.x + 0.5)
            else:
                hy.setValue(self.y + 0.5)
                vx.setValue(zc)
        self.sp_z.set_quiet(self.z + 1, Z)
        px = self.info.px_um * self.f
        cal = self.info.calibrated
        unit = "µm" if cal else "px"
        k = px if cal else self.f
        self.lbl_info.setText(
            f"x {self.x * k:.2f} · y {self.y * k:.2f} · z {self.z * self.info.z_um:.2f}"
            f" {unit}   ·   Z {self.z + 1}/{Z}" + (f" · 1:{self.f} reduced"
                                                       if self.f > 1 else ""))
        self.lbl_corner.setText(
            "<span style='color:#9aa0a6'>XY · top left<br>XZ · below<br>"
            "YZ · right<br><br>click / drag: crosshair<br>wheel: Z · Ctrl+wheel: "
            "zoom</span>")

    def _fit(self):
        if self.vol is None:
            return
        C, Z, H, W = self.vol.shape
        self.vb_xz.setXLink(self.vb_xy)
        self.vb_yz.setYLink(self.vb_xy)
        self.vb_xy.setRange(QtCore.QRectF(0, 0, W, H), padding=0.01)
        self.vb_xz.setYRange(0, Z * self.zs, padding=0.02)
        self.vb_yz.setXRange(0, Z * self.zs, padding=0.02)
        # the orthogonal views get the space their Z extent needs
        lay = self.glw.ci.layout
        side = max(60, Z * self.zs)
        lay.setColumnStretchFactor(0, int(max(W, 1)))
        lay.setColumnStretchFactor(1, int(side))
        lay.setRowStretchFactor(0, int(max(H, 1)))
        lay.setRowStretchFactor(1, int(side))

    def _show_lines(self, on):
        for h, v in self.lines.values():
            h.setVisible(on)
            v.setVisible(on)

    # ---------------------------------------------------------------- navigation
    def set_pos(self, x=None, y=None, z=None):
        if self.vol is None:
            return
        if x is not None:
            self.x = int(x)
        if y is not None:
            self.y = int(y)
        if z is not None:
            self.z = int(round(z)) if not isinstance(z, int) else z
        self.redraw()

    def set_t(self, t):
        n_t = max(1, int(getattr(self.info, "n_t", 1) or 1)) if self.vol is not None else 1
        t = int(np.clip(t, 0, n_t - 1))
        if t != self.t:
            self.t = t
            self._load()

    def copy(self):
        img = self.glw.grab().toImage()
        QtWidgets.QApplication.clipboard().setImage(img)
        self.lbl_info.setText("Copied to the clipboard")

    def closeEvent(self, ev):
        self._cancel.set()
        self.play_z.stop()
        super().closeEvent(ev)
