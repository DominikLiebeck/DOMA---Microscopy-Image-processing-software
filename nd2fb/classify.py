"""Classify mode: label every image (cell) with one keystroke, e.g. positive / negative.
Port of the 'Detached cell classification' script with any number of categories,
samples from folders or files, blind mode, undo and a live per-sample summary."""

import csv
import shutil
import random
import threading
import traceback
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

from .core import COLOR_CYCLE, GRAY_IDX, base_factor, guess_bf, reduce_mean
from .icons import icon
from .sysutil import enough_memory, pt
from .widgets import RangeSlider, swatch_icon

EXCLUDED = "Excluded"
TOTAL_ROW = "All images"         # extra summary row: every image of the project together
GROUP_BY = ("file", "parent", "folder")
DEFAULT_CATEGORIES = ["Positive", "Negative"]
LEGACY_CATEGORIES = ["Intact", "Not intact"]      # projects saved before categories were stored
CAT_COLORS = ["#7bd88f", "#ff7b7b", "#7fb3ff", "#ffc66d", "#d68cff", "#6fe0e0", "#f0f07a",
              "#ff9ecf", "#b0b0b0"]
RESULTS_CSV = "classification_results.csv"
FOLDER_CSV = "classification_summary_per_folder.csv"
FOLDER_MARK = "\U0001F4C1 "    # folder rows in the summary table
SUMMARY_CSV = "classification_summary.csv"
OLD_LABELS = {"intakt": 0, "nicht_intakt": 1, "ausgeschlossen": EXCLUDED}
LABEL_SEP = " + "               # several categories of one image in tables and the report


def label_cats(lab):
    """Categories of a label: [] (none / excluded), [name] or several names (list)."""
    if lab is None or lab == EXCLUDED or lab == "":
        return []
    if isinstance(lab, (list, tuple)):
        return [str(x) for x in lab]
    return [str(lab)]


def label_text(lab):
    """A label as text: 'Positive', 'Positive + Dividing', 'Excluded' or ''."""
    if lab == EXCLUDED:
        return EXCLUDED
    return LABEL_SEP.join(label_cats(lab))


def key_of(path, p):
    return f"{path}|{p}"


def split_key(key):
    path, p = key.rsplit("|", 1)
    return path, int(p)


def cat_keys(i):
    """Keyboard shortcuts of category i."""
    keys = [str(i + 1)] if i < 9 else []
    if i == 0:
        keys = ["Right"] + keys
    elif i == 1:
        keys = ["Left"] + keys
    return keys


def key_label(i):
    k = cat_keys(i)
    names = {"Right": "→", "Left": "←"}
    return " / ".join(names.get(x, x) for x in k)


# --------------------------------------------------------------------------
# Background loading (with prefetching of the next images)
# --------------------------------------------------------------------------
VIEW_MODES = [("color", "Color"), ("gray", "Gray"), ("gray_inv", "Inverted gray"),
              ("color_inv", "Inverted color")]
VIEW_TIPS = {"color": "every channel in its colour on black, merge as overlay",
             "gray": "channels in gray (white signal on black), merge in colour",
             "gray_inv": "channels inverted (dark signal on white), merge inverted",
             "color_inv": "channels in their colour on white, merge inverted"}


def render_panels(srcs, shown, merge, chans, rng, mode="color"):
    """srcs: {channel: 2D array}; rng: {channel: [lo, hi, ...]} -> uint8 RGB per panel
    (shown channels, then the merge). mode: 'color' (channel colours on black, merge as
    screen blend), 'gray' (channels in gray, merge in colour), 'gray_inv' / 'color_inv'
    (dark / coloured signal on white, merge multiplied on white). Used by the view, the
    clipboard and the PDF report, so all look the same."""
    inv = mode in ("gray_inv", "color_inv")
    out, acc = [], None
    for c in shown:
        lo, hi = rng.get(c, [0, 1, 1])[:2]
        n = np.clip((srcs[c].astype(np.float32) - lo) / max(hi - lo, 1e-6), 0, 1)[..., None]
        col = np.asarray(COLOR_CYCLE[int(chans[c].get("color", 0)) % len(COLOR_CYCLE)][1],
                         np.float32)
        if inv:
            ink = np.zeros(3, np.float32) if col.min() >= 0.99 else col   # gray: black ink
            tinted = 1 - n * (1 - ink)                      # the colour on white
            if mode == "gray_inv":
                out.append(np.repeat(1 - n, 3, axis=2))
            else:
                out.append(tinted)
            if merge:
                acc = tinted if acc is None else acc * tinted
        else:
            rgb = n * col
            out.append(np.repeat(n, 3, axis=2) if mode == "gray" else rgb)
            if merge:
                acc = rgb if acc is None else 1 - (1 - acc) * (1 - rgb)
    if merge:
        out.append(acc)
    return [(np.clip(x, 0, 1) * 255 + 0.5).astype(np.uint8) for x in out]


def title_color(chans, c):
    """Colour of a channel name: the channel's display colour (gray: light gray)."""
    if c is None:
        return "#eef0f4"
    col = COLOR_CYCLE[int(chans[c].get("color", 0)) % len(COLOR_CYCLE)][1]
    if min(col) >= 0.99:
        return "#e2e4e8"
    return QtGui.QColor.fromRgbF(*col).name()


def auto_range(a, plane_channel):
    """Display range like the Classify auto contrast (with background suppression)."""
    from .core import auto_levels
    lo_p, hi_p = (1, 99) if plane_channel else (None, None)    # None: the settings
    lo, hi, top = auto_levels(a, brightfield=plane_channel, lo_p=lo_p, hi_p=hi_p)
    return [lo, hi, max(top, hi * 1.2)]


def _entry_bytes(v):
    return sum(int(getattr(v.get(k), "nbytes", 0) or 0) for k in ("mip", "mip_full", "planes"))


class StackLoader(QtCore.QObject):
    """Loads one image for classification: the maximum projection of every channel
    (reduced to display size, plus full resolution for zooming) and - if it fits into
    memory - all Z planes at display size, so that scrolling through Z is instant."""
    done = Signal(object)
    PLANES_MAX_BYTES = 350e6
    CACHE_BYTES = 900e6             # all cached images together (large images: fewer)

    def __init__(self, pool, target_px=1600):
        super().__init__()
        self.pool = pool
        self.target_px = target_px
        self._lock = threading.Lock()
        self._cache = OrderedDict()
        self._want = None
        self._prefetch = []
        self._busy = False

    def request(self, path, p, prefetch=(), t=0):
        key = (path, p, int(t or 0))            # the time point of a time-lapse belongs to it
        with self._lock:
            self._want = key
            self._prefetch = [(a, b, int(t or 0)) for a, b in prefetch]
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
        if cached is not None:
            self.done.emit(cached)
        self._kick()

    def get(self, key):
        with self._lock:
            return self._cache.get(key)

    def _kick(self):
        with self._lock:
            if self._busy:
                return
            self._busy = True
        threading.Thread(target=self._run, daemon=True, name="classify-load").start()

    def _next_job(self):
        with self._lock:
            if self._want is not None and self._want not in self._cache:
                return self._want
            big = any(_entry_bytes(v) > 150e6 for v in self._cache.values())
            if not big and enough_memory(600e6, reserve=1.5e9):
                for k in self._prefetch:        # neighbours - not for very large images
                    if k not in self._cache:
                        return k
            self._busy = False
            return None

    def _run(self):
        while True:
            job = self._next_job()
            if job is None:
                return
            try:
                res = self._load(*job)
            except Exception as e:
                traceback.print_exc()
                res = {"key": job, "error": str(e)}
            with self._lock:
                if "error" not in res:
                    self._cache[job] = res
                    while len(self._cache) > 4 or (len(self._cache) > 1 and sum(
                            _entry_bytes(v) for v in self._cache.values()) > self.CACHE_BYTES):
                        k0 = next(iter(self._cache))
                        if k0 == self._want and len(self._cache) > 1:
                            self._cache.move_to_end(k0)
                            k0 = next(iter(self._cache))
                        self._cache.pop(k0)
                is_wanted = job == self._want
            if is_wanted:
                self.done.emit(res)

    def _load(self, path, p, t=0):
        r = self.pool.get(path)
        info = r.series(p)
        t = int(np.clip(t, 0, max(1, info.n_t) - 1))
        f = base_factor(info.w, info.h) if max(info.w, info.h) > self.target_px else 1
        C = info.n_ch
        h, w = -(-info.h // f), -(-info.w // f)
        keep = C * info.n_z * h * w * 4 <= self.PLANES_MAX_BYTES
        planes, mip_full = [], None
        for z in range(info.n_z):
            pl = np.asarray(r.get_plane(p, z, t))
            mip_full = pl.copy() if mip_full is None else np.maximum(mip_full, pl, out=mip_full)
            if keep:
                planes.append(np.stack([reduce_mean(pl[c], f) for c in range(C)]))
        mip = np.stack([reduce_mean(mip_full[c], f) for c in range(C)]) if f > 1 \
            else mip_full.astype(np.float32)
        return {"key": (path, p, t), "mip": mip, "mip_full": mip_full if f > 1 else None,
                "planes": np.stack(planes) if keep else None, "factor": f,
                "shape": (info.h, info.w), "n_z": info.n_z, "names": list(info.names),
                "n_t": max(1, int(info.n_t or 1)), "t": t, "info": info}


class RangeMip(QtCore.QObject):
    """Maximum projection over a part of the Z stack (planes z0..z1), computed in the
    background from the full-resolution planes (display size + full size for zooming)."""
    done = Signal(object)

    def __init__(self, pool):
        super().__init__()
        self.pool = pool
        self._want = None
        self._lock = threading.Lock()

    def request(self, ident, path, p, t, z0, z1, factor):
        with self._lock:
            self._want = ident

        def run():
            try:
                r = self.pool.get(path)
                mf = None
                for z in range(z0, z1 + 1):
                    with self._lock:
                        if self._want != ident:
                            return              # another range / image was asked for
                    pl = np.asarray(r.get_plane(p, z, t))
                    mf = pl.copy() if mf is None else np.maximum(mf, pl, out=mf)
                red = np.stack([reduce_mean(mf[c], factor) for c in range(mf.shape[0])]) \
                    if factor > 1 else mf.astype(np.float32)
                res = {"id": ident, "mip": red, "mip_full": mf if factor > 1 else None}
            except Exception as e:
                traceback.print_exc()
                res = {"id": ident, "error": str(e)}
            try:
                self.done.emit(res)
            except RuntimeError:
                pass

        threading.Thread(target=run, daemon=True, name="classify-zrange").start()


class PlaneLoader(QtCore.QObject):
    """Full-resolution Z planes (all channels) on demand: for zoomed views and for
    images whose planes were too large to keep."""
    done = Signal(object)

    def __init__(self, pool):
        super().__init__()
        self.pool = pool
        self._lock = threading.Lock()
        self._cache = OrderedDict()
        self._queue = []
        self._busy = False

    def get(self, key):
        with self._lock:
            v = self._cache.get(key)
            if v is not None:
                self._cache.move_to_end(key)
            return v

    def request(self, keys):
        """keys = [(path, p, z), ...] - the first one is the most urgent."""
        with self._lock:
            self._queue = [k for k in keys if k not in self._cache]
            if not self._queue or self._busy:
                return
            self._busy = True
        threading.Thread(target=self._run, daemon=True, name="classify-planes").start()

    def _run(self):
        while True:
            with self._lock:
                if not self._queue:
                    self._busy = False
                    return
                job = self._queue.pop(0)
                if job in self._cache:
                    continue
            path, p, z = job[:3]
            t = job[3] if len(job) > 3 else 0
            try:
                pl = np.asarray(self.pool.get(path).get_plane(p, z, t))
                res = {"key": job, "plane": pl}
            except Exception as e:
                traceback.print_exc()
                res = {"key": job, "error": str(e)}
            with self._lock:
                if "error" not in res:
                    self._cache[job] = res["plane"]
                    while len(self._cache) > 6 or (len(self._cache) > 1 and sum(
                            v.nbytes for v in self._cache.values()) > 700e6):
                        self._cache.popitem(last=False)
            self.done.emit(res)

    def clear(self):
        with self._lock:
            self._cache.clear()


# --------------------------------------------------------------------------
# View: one panel per shown channel (+ merge)
# --------------------------------------------------------------------------
class _ViewBox(pg.ViewBox):
    sigZ = Signal(int)
    sigT = Signal(int)                      # Shift + wheel: time point
    sigReset = Signal()

    def __init__(self):
        super().__init__(enableMenu=False, lockAspect=True, invertY=True)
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

    def mouseClickEvent(self, ev):
        if ev.double():
            ev.accept()
            self.sigReset.emit()
        else:
            ev.ignore()


TITLE_COLOR = "#b58cff"          # default colour of a panel title
PANEL_GAP = 6                     # pixels between panels
LAYOUTS = [("auto", "Automatic (best fit)"), ("row", "One row"),
           ("2", "Grid, 2 columns (2 \u00d7 2)"), ("3", "Grid, 3 columns")]


def panel_layout(n, merge, W, H, aspect=1.0, mode="auto", gap=PANEL_GAP, margin=2):
    """Arrangement of n channel panels (+ the merge on top, centred) in W x H pixels for
    images with width / height = aspect. Returns (cols, panel_w, panel_h, rects) - rects
    are (x, y, w, h), the channels first and the merge last. 'auto' tries every number of
    columns and takes the one with the largest panels (ties: fewer empty places)."""
    n = max(1, int(n))
    aspect = aspect if aspect and aspect > 0 else 1.0
    if mode == "row":
        cands = [n]
    elif mode in ("2", "3"):
        cands = [min(int(mode), n)]
    else:
        cands = list(range(1, n + 1))
    best = None
    for c in cands:
        r_ch = -(-n // c)
        r = r_ch + (1 if merge else 0)
        cw = (W - 2 * margin - (c - 1) * gap) / c
        ch = (H - 2 * margin - (r - 1) * gap) / r
        ph = max(1.0, min(cw / aspect, ch))
        empty = r_ch * c - n
        if best is None or ph > best[0] * 1.03 or \
                (ph >= best[0] / 1.03 and empty < best[1]):
            best = (ph, empty, c, r_ch)
    ph, _, c, r_ch = best
    pw = ph * aspect
    rows = r_ch + (1 if merge else 0)
    gw, gh = c * pw + (c - 1) * gap, rows * ph + (rows - 1) * gap
    ox, oy = (W - gw) / 2, (H - gh) / 2
    rects, row0 = [], (1 if merge else 0)
    for k in range(n):
        r, i = divmod(k, c)
        m = min(c, n - r * c)                   # panels in this row (last row centred)
        x0 = ox + (gw - (m * pw + (m - 1) * gap)) / 2
        rects.append((x0 + i * (pw + gap), oy + (row0 + r) * (ph + gap), pw, ph))
    if merge:
        rects.append((ox + (gw - pw) / 2, oy, pw, ph))
    return c, pw, ph, rects


class _PanelTitle(QtWidgets.QGraphicsObject):
    """Small channel name (in the channel's colour) at the top centre inside a panel. It
    keeps its screen size and position when the image is zoomed or moved."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.text = ""
        self._name, self._sub = "", ""
        self._show_name, self._show_sub = "", ""
        self._avail = 200.0
        self._rect = QtCore.QRectF()
        self.setZValue(1e6)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.f_name = QtGui.QFont()
        self.f_name.setPointSizeF(pt(8.5))
        self.f_name.setBold(True)
        self.f_sub = QtGui.QFont()
        self.f_sub.setPointSizeF(pt(7.5))
        self.color = QtGui.QColor(TITLE_COLOR)

    def setText(self, name, sub="", color=None):
        if color:
            self.color = QtGui.QColor(color)
        self._name, self._sub = str(name or ""), str(sub or "")
        self.text = self._name + (f"  \u00b7  {self._sub}" if self._sub else "")
        self._layout()

    def set_width(self, w):
        self._avail = max(10.0, float(w))
        self._layout()

    def _layout(self):
        self.prepareGeometryChange()
        fm1, fm2 = QtGui.QFontMetricsF(self.f_name), QtGui.QFontMetricsF(self.f_sub)
        pad, room = 6.0, self._avail - 12.0
        name, sub = self._name, self._sub
        w1 = fm1.horizontalAdvance(name)
        w2 = fm2.horizontalAdvance(sub) + 6 if sub else 0
        if w1 + w2 + 2 * pad > room:
            sub, w2 = "", 0                     # narrow panel: the name only
        if w1 + 2 * pad > room:
            name = fm1.elidedText(name, Qt.ElideRight, max(8.0, room - 2 * pad))
            w1 = fm1.horizontalAdvance(name)
        self._show_name, self._show_sub = name, sub
        h = max(fm1.height(), fm2.height()) + 2
        self._w1 = w1
        self._rect = QtCore.QRectF(0, 0, (w1 + w2 + 2 * pad) if name else 0, h)
        self.setPos(max(0.0, (self._avail - self._rect.width()) / 2), 4)
        self.update()

    def boundingRect(self):
        return self._rect

    def paint(self, p, *args):
        if not self._show_name:
            return
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QtGui.QColor(14, 15, 18, 215))      # readable on black and on white
        r = self._rect
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setFont(self.f_name)
        p.setPen(self.color)
        x = 6.0
        p.drawText(QtCore.QRectF(x, 0, self._w1 + 1, r.height()), Qt.AlignVCenter | Qt.AlignLeft,
                   self._show_name)
        if self._show_sub:
            p.setFont(self.f_sub)
            p.setPen(QtGui.QColor(160, 165, 178))
            p.drawText(QtCore.QRectF(x + self._w1 + 6, 0, r.width(), r.height()),
                       Qt.AlignVCenter | Qt.AlignLeft, self._show_sub)


class ClassifyView(QtWidgets.QWidget):
    panelsChanged = Signal()
    label_clicked = Signal(object)          # category index or EXCLUDED
    undo_clicked = Signal()
    nav_clicked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 6)
        lay.setSpacing(4)
        self.lbl_head = QtWidgets.QLabel()
        self.lbl_head.setObjectName("classhead")
        self.lbl_head.setTextFormat(Qt.RichText)
        self.lbl_head.setMinimumWidth(50)
        self.lbl_head.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        lay.addWidget(self.lbl_head)
        # time points of a time-lapse (browsed like Z: Shift + wheel, Shift + arrows)
        self.t_row = QtWidgets.QWidget()
        tl = QtWidgets.QHBoxLayout(self.t_row)
        tl.setContentsMargins(0, 0, 0, 0)
        from .widgets import PlaneSpin
        # Z plane to type (the mouse wheel scrolls Z as before)
        self.z_box = QtWidgets.QWidget()
        zl = QtWidgets.QHBoxLayout(self.z_box)
        zl.setContentsMargins(0, 0, 0, 0)
        self.sp_z = PlaneSpin("Z plane \u2013 type a number and press Enter (the merge then "
                              "shows this plane instead of the projection)")
        self.sp_z.setPrefix("Z ")
        self.sp_z.setMinimumWidth(78)
        self.lbl_z = QtWidgets.QLabel()
        zl.addWidget(self.sp_z)
        zl.addWidget(self.lbl_z)
        lab = QtWidgets.QLabel("   MIP Z")
        lab.setToolTip("Range of the maximum projection (like in the Figure Builder)")
        zl.addWidget(lab)
        self.sp_z0 = PlaneSpin("First plane of the maximum projection ([ sets it to the current "
                               "plane) - type a number and press Enter")
        self.sp_z1 = PlaneSpin("Last plane of the maximum projection (] sets it to the current "
                               "plane) - type a number and press Enter")
        for sp in (self.sp_z0, self.sp_z1):
            sp.setMinimumWidth(52)
        zl.addWidget(self.sp_z0)
        zl.addWidget(QtWidgets.QLabel("\u2013"))
        zl.addWidget(self.sp_z1)
        self.b_zall = QtWidgets.QToolButton()
        self.b_zall.setText("All")
        self.b_zall.setAutoRaise(True)
        self.b_zall.setFocusPolicy(Qt.NoFocus)
        self.b_zall.setToolTip("Projection over all planes again")
        zl.addWidget(self.b_zall)
        self.ck_zall = QtWidgets.QCheckBox("same for all images")
        self.ck_zall.setFocusPolicy(Qt.NoFocus)
        self.ck_zall.setToolTip(
            "On: one projection range for every image (cut to the planes an image has).\n"
            "Off: every image keeps its own range (new images start with all planes).")
        zl.addWidget(self.ck_zall)
        tl.addWidget(self.z_box)
        self.t_box = QtWidgets.QWidget()
        tb = QtWidgets.QHBoxLayout(self.t_box)
        tb.setContentsMargins(12, 0, 0, 0)
        tb.addWidget(QtWidgets.QLabel("T"))
        self.t_slider = QtWidgets.QSlider(Qt.Horizontal)
        self.t_slider.setFocusPolicy(Qt.NoFocus)
        self.t_slider.setToolTip("Time point of the time-lapse (Shift + mouse wheel, "
                                 "Shift + \u2190 / \u2192 or , / .)")
        tb.addWidget(self.t_slider, 1)
        self.sp_t = PlaneSpin("Time point \u2013 type a number and press Enter")
        self.sp_t.setPrefix("T ")
        self.sp_t.setMinimumWidth(78)
        tb.addWidget(self.sp_t)
        self.lbl_t = QtWidgets.QLabel()
        self.lbl_t.setMinimumWidth(30)
        tb.addWidget(self.lbl_t)
        from .widgets import PlayButton
        self.play_t = PlayButton(lambda: self.t_slider.setValue(
            self.t_slider.value() % self.t_slider.maximum() + 1), "Play the time-lapse")
        tb.addWidget(self.play_t)
        tl.addWidget(self.t_box, 1)
        tl.addStretch(0)
        self.t_row.setVisible(False)
        lay.addWidget(self.t_row)
        self.glw = pg.GraphicsLayoutWidget()
        self.glw.setBackground((18, 18, 20))
        self.vbs, self.imgs, self.titles, self.dimgs = [], [], [], []
        self._n, self._merge, self._aspect = 1, False, 1.0
        self._syncing = False
        self.layout_mode, self.cols = "auto", 1
        self.set_panels(2)
        self._fit_rect = None
        self._fit_timer = QtCore.QTimer(self, singleShot=True, interval=30)
        self._fit_timer.timeout.connect(self.fit)
        self.glw.installEventFilter(self)
        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(self.glw)             # 0: 2D panels
        self.vol3d = None                          # 1: 3D volume (created when needed)
        lay.addWidget(self.stack, 1)
        self.msg = QtWidgets.QLabel()
        self.msg.setAlignment(Qt.AlignCenter)
        self.msg.setObjectName("classmsg")
        self.msg.setVisible(False)
        lay.addWidget(self.msg)
        self.ed_comment = QtWidgets.QLineEdit()
        self.ed_comment.setObjectName("comment")
        self.ed_comment.setPlaceholderText("Comment on this image \u2026   (C to write, Enter to "
                                           "save and continue labelling)")
        self.ed_comment.setToolTip("Free-text comment for this image. It is saved in the "
                                   "project, in classification_results.csv and in the PDF report.")
        self.ed_comment.setClearButtonEnabled(True)
        lay.addWidget(self.ed_comment)
        esc = QtGui.QShortcut(QtGui.QKeySequence("Escape"), self.ed_comment)
        esc.setContext(Qt.WidgetShortcut)
        esc.activated.connect(lambda: self.glw.setFocus())
        self.bar = QtWidgets.QHBoxLayout()
        self.bar.setSpacing(6)
        lay.addLayout(self.bar)
        self.buttons = []

    def set_categories(self, cats, multi=False):
        self.multi = bool(multi)
        self.cat_buttons = {}
        while self.bar.count():
            w = self.bar.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.buttons = []

        def mk(texts, tip, color, cb, obj="catbtn"):
            b = QtWidgets.QPushButton(texts[0])
            b.setProperty("texts", texts)       # long, short, tiny (chosen by width)
            b.setObjectName(obj)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.setMinimumHeight(40)
            b.setMinimumWidth(36)           # may shrink: the side panels stay resizable
            b.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
            if color:
                c = QtGui.QColor(color)
                b.setStyleSheet(
                    f"QPushButton#catbtn {{ background: {c.darker(260).name()}; color: {c.lighter(115).name()};"
                    f" border: 1px solid {c.darker(150).name()}; font-weight: 600; font-size: {pt(11):g}pt; }}"
                    f"QPushButton#catbtn:hover {{ background: {c.darker(200).name()}; }}"
                    f"QPushButton#catbtn:checked {{ background: {c.darker(115).name()}; color: white;"
                    f" border: 2px solid {c.lighter(150).name()}; }}")
            b.clicked.connect(cb)
            self.bar.addWidget(b, 2 if color else 1)
            self.buttons.append(b)
            return b
        mk(("‹ Back", "‹", "‹"), "Previous image (PgUp)", None,
           lambda: self.nav_clicked.emit(-1), "navbtn")
        order = list(range(len(cats)))
        if len(cats) >= 2:            # second category (←) left, first (→) right
            order = [1] + [i for i in range(2, len(cats))] + [0]
        for i in order:
            k = key_label(i)
            b = mk((f"{cats[i]}   ({k})", cats[i], k.split(" / ")[0]),
                   (f"Category '{cats[i]}' on / off for this image  ({k}); Enter / Space: next "
                    "image") if multi else f"Label as '{cats[i]}'  ({k})",
                   CAT_COLORS[i % len(CAT_COLORS)], lambda _=False, i=i: self.label_clicked.emit(i))
            b.setCheckable(multi)
            self.cat_buttons[i] = b
        b = mk(("Exclude  (X)", "Exclude", "X"), "Exclude this image (e.g. debris) – not counted in N / %",
               "#9a8f6a", lambda: self.label_clicked.emit(EXCLUDED))
        b.setCheckable(multi)
        self.cat_buttons[EXCLUDED] = b
        mk(("Undo  (U)", "Undo", "U"), "Undo the last label (U or Backspace)", None,
           lambda: self.undo_clicked.emit(), "navbtn")
        if multi:
            mk(("Next ›  (Enter)", "Next ›", "›"), "Next image (Enter or Space)", None,
               lambda: self.nav_clicked.emit(1), "navbtn")
        else:
            mk(("Skip ›", "›", "›"), "Next image without labeling (PgDown)", None,
               lambda: self.nav_clicked.emit(1), "navbtn")

        self._fit_labels()

    def set_checked(self, lab, cats):
        """Multi mode: the category buttons of the current image are pressed."""
        names = label_cats(lab)
        for i, b in getattr(self, "cat_buttons", {}).items():
            on = (lab == EXCLUDED) if i == EXCLUDED else (i < len(cats) and cats[i] in names)
            if b.isCheckable() and b.isChecked() != on:
                b.blockSignals(True)
                b.setChecked(on)
                b.blockSignals(False)

    def _fit_labels(self):
        """Uses shorter button texts when the centre is narrow (nothing gets cut off)."""
        if not self.buttons:
            return
        avail = self.width() - 12 - self.bar.spacing() * (len(self.buttons) - 1)
        stretch = [self.bar.stretch(self.bar.indexOf(b)) or 1 for b in self.buttons]
        total = max(1, sum(stretch))
        for b, st in zip(self.buttons, stretch):
            share = avail * st / total          # the width this button gets (stretch)
            f = QtGui.QFont(b.font())
            if b.objectName() == "catbtn":
                f.setPointSizeF(pt(11))
                f.setBold(True)
            fm = QtGui.QFontMetrics(f)
            texts = b.property("texts")
            t = next((x for x in texts if fm.horizontalAdvance(x) + 26 <= share), texts[-1])
            if b.text() != t:
                b.setText(t)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._fit_labels()

    sigZ = Signal(int)
    sigT = Signal(int)
    sigReset = Signal()

    def set_3d_widget(self, w):
        if self.vol3d is None:
            self.vol3d = w
            self.stack.addWidget(w)

    def show_3d(self, on):
        on = bool(on) and self.vol3d is not None
        self.stack.setCurrentWidget(self.vol3d if on else self.glw)
        self.sp_z.setVisible(not on)
        self.lbl_z.setVisible(not on)

    def focus_target(self):
        return self.vol3d if self.stack.currentIndex() == 1 and self.vol3d is not None \
            else self.glw

    def set_panels(self, n, merge=False, aspect=None):
        """n linked image panels for the shown channels and, with merge, the merge as one
        more panel (the last one in vbs / imgs / titles; drawn on top). The panels are
        arranged automatically (see panel_layout) and keep the same size, so the linked
        views always show the same part of the image."""
        n = max(1, int(n))
        merge = bool(merge)
        if aspect:
            self._aspect = float(aspect)
        total = n + (1 if merge else 0)
        if total != len(self.vbs):
            old = self.vbs[0].viewRange() if self.vbs else None
            for vb in self.vbs:
                vb.setParentItem(None)
                if vb.scene() is not None:
                    vb.scene().removeItem(vb)
            self.vbs, self.imgs, self.titles, self.dimgs = [], [], [], []
            for k in range(total):
                vb = _ViewBox()
                vb.setParentItem(self.glw.ci)
                vb.setBorder(pg.mkPen(48, 51, 58))
                img = pg.ImageItem()
                vb.addItem(img)
                det = pg.ImageItem()            # full-resolution detail of the visible area
                det.setZValue(1)
                det.setVisible(False)
                vb.addItem(det)
                t = _PanelTitle(vb)
                # own linking: pyqtgraph's X/Y link lines views up by their screen position
                # (meant for stacked plots) - wrong for panels in a grid
                vb.sigRangeChanged.connect(lambda *a, v=vb: self._on_range(v))
                vb.sigZ.connect(self.sigZ)
                vb.sigT.connect(self.sigT)
                vb.sigReset.connect(self.sigReset)
                self.vbs.append(vb)
                self.imgs.append(img)
                self.titles.append(t)
                self.dimgs.append(det)
            self._n, self._merge = n, merge
            self.arrange()
            if old is not None:
                (xa, xb), (ya, yb) = old
                self.vbs[0].setRange(QtCore.QRectF(xa, ya, xb - xa, yb - ya), padding=0)
            if hasattr(self, "_fit_timer"):
                self._fit_timer.start()
            self.panelsChanged.emit()
        elif (n, merge) != (self._n, self._merge) or aspect:
            self._n, self._merge = n, merge
            self.arrange()

    def set_layout_mode(self, mode):
        self.layout_mode = mode if mode in dict(LAYOUTS) else "auto"
        self.arrange()
        self._fit_timer.start()

    def arrange(self, size=None):
        """Places the panels (channels in a grid, the merge centred on top)."""
        if not self.vbs:
            return
        if size is None:
            size = self.glw.viewport().size()
        W, H = size.width(), size.height()
        if W < 20 or H < 20:
            return
        cols, pw, ph, rects = panel_layout(self._n, self._merge, W, H, self._aspect,
                                           self.layout_mode)
        self.cols = cols
        changed = False
        for vb, t, (x, y, w, h) in zip(self.vbs, self.titles, rects):
            g = QtCore.QRectF(x, y, w, h)
            if vb.geometry() != g:
                vb.setGeometry(g)
                changed = True
            t.set_width(w)
        if changed:
            self._sync_ranges()

    def eventFilter(self, obj, ev):
        # the views only know their real size once they are shown -> fit again then
        if obj is self.glw and ev.type() == QtCore.QEvent.Resize:
            self.arrange(ev.size())
            self._fit_timer.start()
        elif obj is self.glw and ev.type() == QtCore.QEvent.Show:
            self._fit_timer.start()
        return super().eventFilter(obj, ev)

    def fit(self, rect=None):
        if rect is not None:
            self._fit_rect = rect
        self.arrange()
        if self._fit_rect is not None:
            self.vbs[0].setRange(self._fit_rect, padding=0.01)
            self._sync_ranges()             # every panel: same size -> same visible area

    def _on_range(self, vb):
        """Zooming / moving one panel shows the same area in all the others."""
        if self._syncing or vb not in self.vbs:
            return
        self._syncing = True
        try:
            r = vb.viewRect()
            for o in self.vbs:
                if o is not vb and o.viewRect() != r:
                    o.setRange(r, padding=0)
        finally:
            self._syncing = False

    def _sync_ranges(self):
        """After a new arrangement the other panels take the area of the first one."""
        if self.vbs:
            self._on_range(self.vbs[0])

    def reset_view(self):
        self.fit()


# --------------------------------------------------------------------------
# Controller
# --------------------------------------------------------------------------
class ClassifyController(QtCore.QObject):
    """Owns the classify state and widgets. The main window provides:
       win.items, win.ws (workspace), win.pool, win.out_dir, win.main_names(), win.main_n,
       win._save(), win.explorer, win.status()."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.categories = list(DEFAULT_CATEGORIES)
        self.labels = {}            # key -> category name, [names] (multi) or EXCLUDED
        self.multi = False          # several categories per image (keys toggle, Enter: next)
        self._toggle_undo = []      # multi mode: (key, label before) of every change
        self.comments = {}          # key -> free-text comment
        self.report_opts = {}       # settings of the PDF report
        self.history = []           # keys in labeling order (for undo)
        self.samples = {}           # path (file or folder) -> sample name override
        self.blind = False
        self.group_by = "file"      # default sample: "file" (each image file) or "folder"
        self.start_mip = True
        self.auto_contrast = True
        self.chans = []             # per channel: {"show", "color", "plane"}
        self.show_merge = True
        self.layout_mode = "auto"   # panel arrangement: auto / row / 2 / 3 (columns)
        self.view_mode = "color"    # display: color / gray / gray_inv / color_inv
        self.rng = {}               # channel -> [lo, hi, top]
        self.order = []             # keys in classification order
        self.pos = 0
        self.z, self.mip = 0, True
        self.seen = {}              # key -> how the image looked when it was labeled (report)
        self.zranges = {}           # key -> [z0, z1] (0-based) projection range of one image
        self.zrange_all = None      # [z0, z1] for every image ('same for all images')
        self._rmip = None           # projection over the range of the current image
        self.hide_names = False
        self.data = None
        self._reset_undo = None
        self.loader = StackLoader(win.pool)
        self.loader.done.connect(self._on_loaded)
        self.rmip = RangeMip(win.pool)
        self.rmip.done.connect(self._on_rmip)
        self.planes = PlaneLoader(win.pool)
        self.planes.done.connect(self._on_plane)
        self._red = OrderedDict()   # reduced planes loaded on demand
        self._det_region = None
        self._det_timer = QtCore.QTimer(self, singleShot=True, interval=60)
        self._det_timer.timeout.connect(self._update_detail)
        self._build_widgets()
        self.view.panelsChanged.connect(self._connect_range)
        self._connect_range()

    # ---- persistence

    def free_memory(self):
        """Low memory: keep only the image shown."""
        ld = self.loader
        with ld._lock:
            for key in [k for k in ld._cache if k != ld._want]:
                ld._cache.pop(key, None)
        self.planes.clear()
        self.c3.free_memory()
    def to_dict(self):
        return {"categories": self.categories, "labels": self.labels, "history": self.history,
                "comments": self.comments, "report": getattr(self, "report_opts", {}),
                "samples": self.samples, "blind": self.blind, "start_mip": self.start_mip,
                "group_by": self.group_by,
                "auto_contrast": self.auto_contrast, "channels": self.chans,
                "merge": self.show_merge, "pos_key": self.current_key(), "multi": self.multi,
                "layout": self.layout_mode, "view": self.view_mode,
                "ranges": {str(c): [float(x) for x in r] for c, r in self.rng.items()},
                "zranges": self.zranges, "zrange_all": self.zrange_all, "seen": self.seen,
                "view3d": self.c3.to_dict()}

    def from_dict(self, d):
        d = d or {}
        self.categories = list(d.get("categories") or
                               (LEGACY_CATEGORIES if d.get("labels") else DEFAULT_CATEGORIES))
        self.labels = {k: (list(v) if isinstance(v, (list, tuple)) else v)
                       for k, v in (d.get("labels") or {}).items() if v}
        self.multi = bool(d.get("multi", False))
        self._toggle_undo = []
        self.comments = {k: str(v) for k, v in (d.get("comments") or {}).items() if str(v).strip()}
        self.report_opts = dict(d.get("report") or {})
        self.history = [k for k in d.get("history", []) if k in self.labels]
        self.samples = dict(d.get("samples", {}))
        self.blind = bool(d.get("blind", False))
        self.group_by = d.get("group_by") if d.get("group_by") in GROUP_BY else "file"
        self.start_mip = bool(d.get("start_mip", True))
        self.auto_contrast = bool(d.get("auto_contrast", True))
        self.chans = [dict(c) for c in d.get("channels") or []]
        self.show_merge = bool(d.get("merge", True))
        self.layout_mode = d.get("layout", "auto") if d.get("layout") in dict(LAYOUTS) \
            else "auto"
        self.view_mode = d.get("view") if d.get("view") in dict(VIEW_MODES) else "color"
        if not self.chans and "signal" in d:          # projects of version 3.0
            self._old = (int(d.get("signal") or 0), d.get("bf"), int(d.get("color") or 0))
        self.rng = {}
        for c, r in (d.get("ranges") or {}).items():    # ranges set by hand stay
            try:
                if len(r) == 3 and float(r[2]) > 0:
                    self.rng[int(c)] = [float(x) for x in r]
            except (TypeError, ValueError):
                pass
        self.seen = {str(k): v for k, v in (d.get("seen") or {}).items() if isinstance(v, dict)}
        self.zranges = {}
        for k, zr in (d.get("zranges") or {}).items():
            try:
                self.zranges[str(k)] = [int(zr[0]), int(zr[1])]
            except (TypeError, ValueError, IndexError):
                pass
        za = d.get("zrange_all")
        self.zrange_all = [int(za[0]), int(za[1])] if isinstance(za, (list, tuple)) and \
            len(za) == 2 else None
        self._rmip = None
        self._resume_key = d.get("pos_key")
        self.sync_widgets()
        self.c3.from_dict(d.get("view3d"))

    def reset(self):
        self.from_dict({})
        self.order, self.pos, self.data = [], 0, None

    def init_channels(self, names):
        """Called when a project gets its first file: every channel is shown, the
        brightfield channel (if any) in gray as the current plane."""
        n = len(names)
        if len(self.chans) == n:
            self._follow_figure_colors(names)
            self.sync_widgets()
            return
        bf = guess_bf(names)
        old = getattr(self, "_old", None)
        try:
            fig_cols = self.win.main_color_idx()
        except Exception:
            fig_cols = []
        chans = []
        for c in range(n):
            col = fig_cols[c] if c < len(fig_cols) else c % GRAY_IDX
            chans.append({"show": True, "color": GRAY_IDX if c == bf else col, "plane": c == bf,
                          "manual": False})
        if old is not None:                           # take over a 3.0 project's choice
            sig, obf, color = old
            for c, ch in enumerate(chans):
                ch["show"] = c == sig or c == obf
                ch["plane"] = c == obf
                ch["color"] = GRAY_IDX if c == obf else (color if c == sig else ch["color"])
            self._old = None
        self.chans = chans
        self.rng = {}
        self.sync_widgets()

    def channel_titles(self, path=None, names=None):
        """Channel titles of one image, as the Figure mode shows them: the label given to
        this file, else the name given to the channel in DOMA, else the channel name stored
        in the file (e.g. 'AF488', 'SD_GFP'). Matched by channel name, not by position."""
        d = self.data
        if names is None:
            names = list(d["names"]) if d else []
        if path is None and d is not None:
            path = d["key"][0]
        names = [str(x) for x in names]
        win = self.win
        out = list(names)
        try:
            from .labels import channel_keys
            prof = win._profile(len(names)) or {}
            given = {}
            for i, bn in enumerate(prof.get("base_names") or []):
                cn = (prof.get("custom_names") or {}).get(i) or \
                    (prof.get("custom_names") or {}).get(str(i))
                if cn:
                    given[str(bn).strip().lower()] = cn
            fl = (getattr(win, "file_labels", {}) or {}).get(str(path)) or {} if path else {}
            for c, (k, nm) in enumerate(zip(channel_keys(names), names)):
                out[c] = fl.get(k) or given.get(nm.strip().lower()) or nm
        except Exception:
            traceback.print_exc()
        return [t if str(t).strip() else f"C{c + 1}" for c, t in enumerate(out)]

    def image_colors(self, info):
        """Channels whose colour was not chosen here by hand take the colour this image's own
        metadata gives them (channel order / dyes can differ between files: DAPI stays blue)."""
        if info is None or len(self.chans) != info.n_ch:
            return
        titles = self.channel_titles(None, list(info.names))     # channel list on the right
        for c, row in enumerate(self.chan_rows[:len(titles)]):
            ck = row.get("show")
            if ck is not None and ck.text() != titles[c]:
                ck.setText(titles[c])
        from .chcolors import auto_colors
        bf = guess_bf(info.names)
        auto = auto_colors(list(info.names), (info.extra or {}).get("ch_meta"), bf)
        hand = {}                           # colours chosen by hand in the Figure mode (by name)
        try:
            prof = self.win._profile(info.n_ch) or {}
            for nm, idx, man in zip(prof.get("base_names", []), prof.get("color_idx", []),
                                    prof.get("color_manual", [])):
                if man:
                    hand[str(nm).strip().lower()] = int(idx)
        except Exception:
            pass
        auto = [(hand.get(str(nm).strip().lower(), a[0]), a[1])
                for nm, a in zip(info.names, auto)]
        for c, ch in enumerate(self.chans):
            if ch.get("manual") or ch.get("plane"):
                continue
            if int(ch.get("color", 0)) != auto[c][0]:
                ch["color"] = auto[c][0]
                if c < len(self.chan_rows):
                    row = self.chan_rows[c]
                    for key in ("color", "cb_color", "combo"):
                        w = row.get(key)
                        if isinstance(w, QtWidgets.QComboBox):
                            w.blockSignals(True)
                            w.setCurrentIndex(auto[c][0])
                            w.blockSignals(False)
                    try:
                        row["slider"].set_color(COLOR_CYCLE[auto[c][0]][1])
                    except Exception:
                        pass

    def _follow_figure_colors(self, names=None):
        """Channels whose colour was not chosen here by hand show the Figure mode's colour
        (which comes from the file). Older projects: a colour different from the old default
        (red, green, blue … by position) counts as chosen by hand."""
        try:
            fig = self.win.main_color_idx()
        except Exception:
            return
        if len(fig) != len(self.chans):
            return
        names = names if names is not None else self.win.main_names()
        bf = guess_bf(names)
        changed = False
        for c, ch in enumerate(self.chans):
            if "manual" not in ch:
                old = GRAY_IDX if c == bf else c % GRAY_IDX
                ch["manual"] = int(ch.get("color", 0)) != old and not ch.get("plane")
            if not ch["manual"] and not (ch.get("plane") and c == bf):
                if int(ch.get("color", 0)) != int(fig[c]):
                    ch["color"] = int(fig[c])
                    changed = True
        return changed

    # ---- widgets
    def _build_widgets(self):
        self.view = ClassifyView()
        self.view.label_clicked.connect(self.label)
        self.view.undo_clicked.connect(self.undo)
        self.view.nav_clicked.connect(self.step)
        self.view.sigZ.connect(self.step_z)
        self.view.sigT.connect(self.step_t)
        self.view.t_slider.valueChanged.connect(lambda v: self.set_t(int(v) - 1))
        self.view.sp_t.valueChanged.connect(lambda v: self.set_t(int(v) - 1))
        self.view.sp_z.valueChanged.connect(
            lambda v: self.step_z(int(v) - 1 - (self.z if self.z is not None else 0))
            if self.data is not None else None)
        self.view.sp_z0.valueChanged.connect(lambda v: self._on_zrange_spin())
        self.view.sp_z1.valueChanged.connect(lambda v: self._on_zrange_spin())
        self.view.b_zall.clicked.connect(lambda: self.set_zrange(None))
        self.view.ck_zall.toggled.connect(self._on_zrange_all)
        self.t = 0                              # time point (time-lapse files)
        self.view.sigReset.connect(self.view.reset_view)
        self.view.set_categories(self.categories, self.multi)
        self.view.ed_comment.textEdited.connect(self._on_comment)
        self.view.ed_comment.returnPressed.connect(self._comment_done)
        self.view.ed_comment.editingFinished.connect(self._comment_saved)

        # ---- settings (right panel)
        s = QtWidgets.QWidget()
        rv = QtWidgets.QVBoxLayout(s)
        rv.setContentsMargins(8, 2, 10, 4)
        rv.setSpacing(4)

        def head(text, *extra):
            w = QtWidgets.QWidget()
            h = QtWidgets.QHBoxLayout(w)
            h.setContentsMargins(0, 6, 0, 0)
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

        b_auto = QtWidgets.QToolButton()
        b_auto.setText("Auto")
        b_auto.setToolTip("Auto contrast for this image")
        b_auto.setFocusPolicy(Qt.NoFocus)
        b_auto.clicked.connect(lambda: self._apply_auto(force=True))
        if getattr(self.win, "bg_menu", None) is not None:
            b_auto.setMenu(self.win.bg_menu)
            b_auto.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup)
            b_auto.setToolTip("Auto contrast for this image\nArrow: how much background noise "
                              "is removed")
        head("Channels", b_auto)
        hint = QtWidgets.QLabel("Tick the channels to show. 'Plane' = always the current Z "
                                "plane (brightfield / DIC); the others follow M (projection).")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        rv.addWidget(hint)
        self.chan_box = QtWidgets.QWidget()
        self.chan_grid = QtWidgets.QGridLayout(self.chan_box)
        self.chan_grid.setContentsMargins(0, 0, 0, 0)
        self.chan_grid.setHorizontalSpacing(6)
        self.chan_grid.setVerticalSpacing(1)
        rv.addWidget(self.chan_box)
        self.chan_rows = []
        self.ck_merge = QtWidgets.QCheckBox("Merge panel on top (all shown channels)")
        self.ck_merge.setToolTip("Shows the merge of all shown channels as an extra panel "
                                 "above the channels (Shift+M)")
        self.ck_merge.toggled.connect(self._on_merge)
        rv.addWidget(self.ck_merge)
        grid = QtWidgets.QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.addWidget(QtWidgets.QLabel("Display"), 0, 0)
        self.cb_view = QtWidgets.QComboBox()
        for code, text in VIEW_MODES:
            self.cb_view.addItem(text, code)
            self.cb_view.setItemData(self.cb_view.count() - 1, VIEW_TIPS[code],
                                     Qt.ToolTipRole)
        self.cb_view.setToolTip(
            "How the panels are shown (I switches): Color \u2013 every channel in its colour "
            "on black; Gray \u2013 channels in gray, merge in colour; Inverted gray \u2013 "
            "dark signal on white; Inverted color \u2013 the channel colour on white. Only "
            "the display changes; the PDF report and copies (Q) look the same.")
        self.cb_view.currentIndexChanged.connect(
            lambda i: self.set_view_mode(self.cb_view.itemData(i)))
        grid.addWidget(self.cb_view, 0, 1)
        grid.addWidget(QtWidgets.QLabel("Panels"), 1, 0)
        self.cb_layout = QtWidgets.QComboBox()
        for code, text in LAYOUTS:
            self.cb_layout.addItem(text, code)
        self.cb_layout.setToolTip(
            "How the channel panels are arranged. Automatic: the arrangement with the largest "
            "panels for this window (e.g. 2 \u00d7 2 for four channels, one row in a wide "
            "window). The merge is always centred above the channels.")
        self.cb_layout.currentIndexChanged.connect(
            lambda i: self.set_layout_mode(self.cb_layout.itemData(i)))
        grid.addWidget(self.cb_layout, 1, 1)
        grid.setColumnStretch(1, 1)
        rv.addLayout(grid)
        self.ck_auto = QtWidgets.QCheckBox("Auto contrast for every image")
        self.ck_auto.setToolTip("Off = keep the same display range for all images (better for "
                                "comparing intensities)")
        self.ck_auto.toggled.connect(self._on_auto)
        rv.addWidget(self.ck_auto)
        self.ck_mip = QtWidgets.QCheckBox("Start each image as maximum projection (M)")
        self.ck_mip.toggled.connect(self._on_start_mip)
        rv.addWidget(self.ck_mip)

        from .classify3d import Classify3D
        self.c3 = Classify3D(self)
        self.c3.build_settings(rv, head)

        b_add = QtWidgets.QToolButton()
        b_add.setText("+")
        b_add.setToolTip("Add a category")
        b_add.clicked.connect(self._add_cat)
        b_del = QtWidgets.QToolButton()
        b_del.setText("−")
        b_del.setToolTip("Remove the selected category")
        b_del.clicked.connect(self._del_cat)
        for b in (b_add, b_del):
            b.setFocusPolicy(Qt.NoFocus)
        head("Categories", b_add, b_del)
        self.list_cats = QtWidgets.QListWidget()
        self.list_cats.setToolTip("Double-click to rename. Keys: 1st category → or 1, "
                                  "2nd ← or 2, others 3–9. X excludes an image. With 'Several "
                                  "categories per image' the keys switch on / off and Enter or "
                                  "Space goes to the next image.")
        self.list_cats.setMaximumHeight(120)
        self.list_cats.itemChanged.connect(self._rename_cat)
        rv.addWidget(self.list_cats)
        self.ck_multi = QtWidgets.QCheckBox("Several categories per image")
        self.ck_multi.setToolTip(
            "On: the category keys switch a category on / off for the image (several are "
            "possible), Enter or Space goes to the next image.\n"
            "Off: one category per image, the key labels and goes on at once.\n"
            "The summary counts every category (the % can add up to more than 100 %); "
            "classification_results.csv gets one 0/1 column per category.")
        self.ck_multi.toggled.connect(self._on_multi)
        rv.addWidget(self.ck_multi)

        head("Options")
        self.ck_blind = QtWidgets.QCheckBox("Blind mode: shuffled order, names hidden")
        self.ck_blind.setToolTip("Random but reproducible order; sample and file names are "
                                 "hidden (H shows them)")
        self.ck_blind.toggled.connect(self._on_blind)
        rv.addWidget(self.ck_blind)
        grow = QtWidgets.QHBoxLayout()
        grow.addWidget(QtWidgets.QLabel("Samples"))
        self.cb_group_by = QtWidgets.QComboBox()
        self.cb_group_by.addItem("One per image file", "file")
        self.cb_group_by.addItem("One per image folder", "parent")
        self.cb_group_by.addItem("One per top sub folder", "folder")
        self.cb_group_by.setToolTip(
            "How images are grouped into samples in the summary, the CSV files and the report "
            "(unless a sample name was set by hand or by a plate plan).\n"
            "One per image file: every file (e.g. each .nd2 with all its series) is its own "
            "sample.\nOne per image folder: all files in the same folder form one sample (e.g. "
            "'Date/Condition' when every image is its own file).\nOne per top sub folder: all files below the first sub folder of the "
            "workspace folder are pooled into one sample.")
        self.cb_group_by.currentIndexChanged.connect(
            lambda i: self._on_group_by(self.cb_group_by.itemData(i)))
        grow.addWidget(self.cb_group_by, 1)
        rv.addLayout(grow)

        head("Results")
        self.lbl_out = QtWidgets.QLabel()
        self.lbl_out.setObjectName("hint")
        self.lbl_out.setWordWrap(True)
        rv.addWidget(self.lbl_out)
        row = QtWidgets.QHBoxLayout()
        b_rep = QtWidgets.QPushButton(icon("export_pdf", 16), " PDF report\u2026")
        b_rep.setObjectName("btn_pdf_side")
        b_rep.setToolTip("Every image as shown here, with its label and comment, grouped by "
                         "sample or label; summary per sample on the first page (Ctrl+E)")
        b_rep.clicked.connect(self.export_report)
        rv.addWidget(b_rep)
        for text, tip, fn in (("Open folder", "Open the folder with the CSV files", self._open_out),
                              ("Import…", "Import results of the old classification script "
                                               "(Ergebnisse.csv)", self.import_old),
                              ("Reset…", "Delete all labels of this project (backup + undo)",
                               self._reset_labels)):
            b = QtWidgets.QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            row.addWidget(b)
        rv.addLayout(row)
        rv.addStretch(1)
        self.settings = s

        # ---- summary (left bottom)
        sw = QtWidgets.QWidget()
        sv = QtWidgets.QVBoxLayout(sw)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(3)
        hl = QtWidgets.QHBoxLayout()
        self.lbl_sum = QtWidgets.QLabel("SUMMARY")
        self.lbl_sum.setObjectName("sechead")
        hl.addWidget(self.lbl_sum)
        hl.addStretch(1)
        b_exp = QtWidgets.QToolButton()
        b_exp.setIcon(icon("export_pdf", 16))
        b_exp.setToolTip("PDF report: every image with its label and comment, summary per "
                         "sample (Ctrl+E)")
        b_exp.setAutoRaise(True)
        b_exp.clicked.connect(self.export_report)
        hl.addWidget(b_exp)
        b_tab = QtWidgets.QToolButton()
        b_tab.setIcon(icon("table", 16))
        b_tab.setToolTip("Show the classification tables in the table viewer")
        b_tab.setAutoRaise(True)
        b_tab.clicked.connect(lambda: self.win.open_tables("live:cls_summary"))
        hl.addWidget(b_tab)
        sv.addLayout(hl)
        self.progress = QtWidgets.QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.setMaximumHeight(16)
        sv.addWidget(self.progress)
        self.table = QtWidgets.QTableWidget()
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setToolTip("N = labeled images (excluded ones not counted)")
        sv.addWidget(self.table, 1)
        self.summary = sw
        self.sync_widgets()

    def sync_widgets(self):
        win = self.win
        names = win.main_names()
        ws = [self.ck_auto, self.ck_mip, self.ck_blind, self.cb_group_by, self.list_cats,
              self.ck_merge,
              self.ck_multi, self.cb_layout, self.cb_view]
        for w in ws:
            w.blockSignals(True)
        try:
            self.ck_multi.setChecked(self.multi)
            self.cb_layout.setCurrentIndex(max(0, self.cb_layout.findData(self.layout_mode)))
            self.cb_view.setCurrentIndex(max(0, self.cb_view.findData(self.view_mode)))
            self.view.layout_mode = self.layout_mode
            self.view.arrange()
            self.ck_merge.setChecked(self.show_merge)
            self.ck_auto.setChecked(self.auto_contrast)
            self.ck_mip.setChecked(self.start_mip)
            self.ck_blind.setChecked(self.blind)
            self.cb_group_by.setCurrentIndex(max(0, self.cb_group_by.findData(self.group_by)))
            self.list_cats.clear()
            for i, c in enumerate(self.categories):
                it = QtWidgets.QListWidgetItem(c)
                it.setFlags(it.flags() | Qt.ItemIsEditable)
                it.setForeground(QtGui.QColor(CAT_COLORS[i % len(CAT_COLORS)]))
                it.setToolTip(f"Key: {key_label(i)}")
                self.list_cats.addItem(it)
        finally:
            for w in ws:
                w.blockSignals(False)
        self._sync_multi_action()
        self._build_channel_rows(names)
        self.view.set_categories(self.categories, self.multi)
        self.view.set_checked(self.labels.get(self.current_key()), self.categories)
        out = self.out_folder(create=False)
        self.lbl_out.setText(f"CSV files are saved after every label in:\n{out}" if out else
                             "CSV files are saved in the project output folder.")
        self.refresh_summary()

    # ---- samples
    def sample_of(self, path, p=None):
        """Sample name of an image: with the series p everything of 'Samples & conditions'
        (own name, plate plan), otherwise the name of the file / folder."""
        if p is not None and hasattr(self.win, "meta"):
            from .samples import resolve
            return resolve(self.win, path, p)["sample"]
        return self.path_sample(path)

    def group_of(self, path, p):
        """'Sample' or 'Sample · Condition' - the groups of the summary."""
        if not hasattr(self.win, "meta"):
            return self.path_sample(path)
        from .samples import group_label, resolve
        return group_label(resolve(self.win, path, p))

    def path_sample(self, path):
        if path in self.samples:
            return self.samples[path]
        best = None
        for folder, name in self.samples.items():
            if path.startswith(folder.rstrip("\\/") + ("\\" if "\\" in folder else "/")):
                if best is None or len(folder) > len(best[0]):
                    best = (folder, name)
        if best:
            return best[1]
        if getattr(self, "group_by", "file") == "folder":
            return self.win.ws.sample_default(path)
        if getattr(self, "group_by", "file") == "parent":
            return self.parent_sample(path)
        return self.file_sample(path)

    def parent_sample(self, path):
        """Sample = the folder the image file is in (path below the workspace folder, e.g.
        '2026-12-01/Control'); files directly in the workspace folder: its name."""
        root = self.win.ws.root_of.get(path)
        try:
            rel = Path(path).relative_to(root) if root else None
        except ValueError:
            rel = None
        if rel is not None and len(rel.parts) > 1:
            return "/".join(rel.parts[:-1])
        return Path(root).name if root else Path(path).parent.name

    def file_sample(self, path):
        """Sample name of one image file: its name without extension; if several files in
        the workspace share that name, the path below the workspace folder is used instead
        (e.g. 'MSP 60h/Pos1') so they are never pooled by accident."""
        stem = self._stem(path)
        items = getattr(self.win, "all_items", None) or self.win.items
        sig = (id(items), len(items))
        if getattr(self, "_stem_sig", None) != sig:     # cache: stem -> number of files
            counts = {}
            for q in {q for q, _ in items}:
                counts[self._stem(q)] = counts.get(self._stem(q), 0) + 1
            self._stem_sig, self._stem_counts = sig, counts
        if self._stem_counts.get(stem, 0) > 1:
            root = self.win.ws.root_of.get(path)
            try:
                rel = Path(path).relative_to(root) if root else None
            except ValueError:
                rel = None
            if rel is not None and len(rel.parts) > 1:
                return "/".join(rel.parts[:-1] + (stem,))
            return f"{Path(path).parent.name}/{stem}"     # files added one by one
        return stem

    @staticmethod
    def _stem(path):
        stem = Path(path).stem
        return stem[:-4] if stem.lower().endswith(".ome") else stem

    def set_sample_name(self, paths):
        cur = self.sample_of(paths[0]) if paths else ""
        text, ok = QtWidgets.QInputDialog.getText(
            self.win, "Sample name", f"Sample name for {len(paths)} selected item(s):", text=cur)
        if not ok:
            return
        for p in paths:
            if text.strip():
                self.samples[p] = text.strip()
            else:
                self.samples.pop(p, None)
        self.after_change()

    # ---- order / navigation
    def rebuild_order(self):
        keys = [key_of(p, s) for p, s in self.win.items]
        if self.blind:
            random.Random(0).shuffle(keys)
        cur = self.current_key()
        self.order = keys
        if cur in keys:
            self.pos = keys.index(cur)
        else:
            resume = getattr(self, "_resume_key", None)
            if resume in keys:
                self.pos = keys.index(resume)
            else:
                nxt = self._next_unlabeled(0, wrap=False)
                self.pos = nxt if nxt is not None else 0
            self._resume_key = None
        self.refresh_summary()

    def current_key(self):
        return self.order[self.pos] if self.order and 0 <= self.pos < len(self.order) else None

    def _next_unlabeled(self, start, wrap=True):
        n = len(self.order)
        rng = list(range(start, n)) + (list(range(0, start)) if wrap else [])
        for i in rng:
            if self.order[i] not in self.labels:
                return i
        return None

    def activate(self):
        """Entering classify mode."""
        if self._follow_figure_colors():
            self.sync_widgets()
        self.rebuild_order()
        self.show_current()

    def show_key(self, path, p):
        k = key_of(path, p)
        if k in self.order:
            self.pos = self.order.index(k)
            self.show_current()

    def show_current(self):
        key = self.current_key()
        if key is None:
            self._show_message("No images in this project yet \u2013 open a folder or files.")
            return
        path, p = split_key(key)
        self.view.msg.setVisible(False)
        self._hide_detail()
        self.z, self.mip = None, self.start_mip
        prefetch = []
        i = self.pos
        for _ in range(2):
            j = self._next_unlabeled(i + 1, wrap=False) if i + 1 < len(self.order) else None
            if j is None:
                break
            prefetch.append(split_key(self.order[j]))
            i = j
        self._update_head(loading=True)
        self._show_comment()
        if self.c3.on:
            self.c3.show_current()
        else:
            self.loader.request(path, p, prefetch, self.t)
        self.win.explorer.set_current(path, p)

    # ---- comments
    def _show_comment(self):
        ed = self.view.ed_comment
        key = self.current_key()
        ed.setEnabled(key is not None)
        text = self.comments.get(key, "") if key else ""
        if ed.text() != text:
            ed.setText(text)
            ed.setCursorPosition(0)

    def _on_comment(self, text):
        key = self.current_key()
        if key is None:
            return
        text = text.strip()
        if text:
            self.comments[key] = text
        else:
            self.comments.pop(key, None)
        self._comment_dirty = True

    def _comment_saved(self):
        if getattr(self, "_comment_dirty", False):
            self._comment_dirty = False
            self.after_change()
            self._update_head()

    def _comment_done(self):
        self._comment_saved()
        self.view.glw.setFocus()

    def focus_comment(self):
        ed = self.view.ed_comment
        if ed.isEnabled():
            ed.setFocus()
            ed.selectAll()

    def _show_message(self, text):
        self.data = None
        if self.c3.view is not None:
            self.c3.view.clear()
        self._hide_detail()
        for img in self.view.imgs:
            img.clear()
        for t in self.view.titles:
            t.setText("")
        self.view.msg.setText(text)
        self.view.msg.setVisible(True)
        self._update_head()

    def _on_loaded(self, res):
        if self.c3.on:
            return                              # a 2D image from before switching to 3D
        key = self.current_key()
        rk = tuple(res.get("key", (None, None)))
        if key is None or rk[:2] != tuple(split_key(key)):
            return
        if len(rk) > 2 and "error" not in res and \
                rk[2] != min(self.t, max(1, int(res.get("n_t", 1))) - 1):
            return                              # another time point (stale)
        if "error" in res:
            self._show_message(f"Could not read this image: {res['error']}")
            return
        self.data = res
        self.t = int(res.get("t", 0))
        self._sync_t()
        n_z = res["n_z"]
        if self.z is None:
            self.z = n_z // 2
        self.z = min(self.z, n_z - 1)
        if len(self.chans) != res["mip"].shape[0]:
            self.init_channels(res["names"])
        self.image_colors(res.get("info"))
        self._update_rmip()
        self._sync_t()
        if self.auto_contrast or len(self.rng) < len(self.chans):
            self._apply_auto()
        h, w = res["shape"]
        self.redraw()
        self.view.fit(QtCore.QRectF(0, 0, w, h))
        self.view._fit_timer.start()

    # ---- what is shown
    def _consistent(self):
        """The loaded image has as many channels as the channel settings (False for a moment
        after switching to another channel set, until the new image has arrived)."""
        d = self.data
        return d is not None and d["mip"].shape[0] == len(self.chans)

    def shown(self):
        return [c for c, ch in enumerate(self.chans) if ch.get("show")]

    def _uses_plane(self, c):
        """True if channel c currently shows a single Z plane (not the projection)."""
        if self.c3.on:
            return False                        # 3D: contrast from the projection
        return (not self.mip) or self.chans[c].get("plane") or self.data["n_z"] <= 1

    def _plane_reduced(self, z):
        """All channels of plane z at display size, or None while it is loading."""
        d = self.data
        if d["planes"] is not None:
            return d["planes"][z]
        key = (d["key"][0], d["key"][1], z, d.get("t", 0))
        red = self._red.get(key)
        if red is not None:
            return red
        full = self.planes.get(key)
        if full is None:
            n_z = d["n_z"]
            near = [z] + [k for k in (z + 1, z - 1, z + 2, z - 2) if 0 <= k < n_z]
            self.planes.request([(key[0], key[1], k, key[3]) for k in near])
            return None
        f = d["factor"]
        red = np.stack([reduce_mean(full[c], f) for c in range(full.shape[0])]) if f > 1 \
            else full.astype(np.float32)
        self._red[key] = red
        while len(self._red) > 12:
            self._red.popitem(last=False)
        return red

    def _source(self, c, plane):
        return plane[c] if self._uses_plane(c) else self._mip()[c]

    # ---- projection range (Z from .. to ..)
    def zrange_of(self, key, n_z):
        """(z0, z1) 0-based projection range of an image with n_z planes."""
        zr = self.zrange_all if self.zrange_all is not None else self.zranges.get(key)
        if not zr or n_z <= 1:
            return 0, max(0, n_z - 1)
        z0 = int(np.clip(zr[0], 0, n_z - 1))
        z1 = int(np.clip(zr[1], z0, n_z - 1))
        return z0, z1

    def _cur_zrange(self):
        d = self.data
        return self.zrange_of(self.current_key(), d["n_z"]) if d is not None else (0, 0)

    def _partial(self):
        d = self.data
        if d is None or d["n_z"] <= 1:
            return False
        z0, z1 = self._cur_zrange()
        return (z0, z1) != (0, d["n_z"] - 1)

    def _rmip_id(self):
        d = self.data
        return (d["key"][0], d["key"][1], d.get("t", 0)) + self._cur_zrange()

    def _mip(self, full=False):
        """Projection shown for the current image: over all planes, or over the range."""
        d = self.data
        if self._partial():
            r = self._rmip
            if r is not None and r.get("id") == self._rmip_id():
                if full:
                    return r["mip_full"] if r.get("mip_full") is not None else d["mip_full"]
                return r["mip"]
        return d["mip_full"] if full else d["mip"]

    def _update_rmip(self):
        """Starts the projection over the range of the current image (if it is not all)."""
        d = self.data
        if d is None or not self._partial() or self.c3.on:
            return
        ident = self._rmip_id()
        if self._rmip is not None and self._rmip.get("id") == ident:
            return
        z0, z1 = self._cur_zrange()
        quick = None
        if d["planes"] is not None:          # at display size at once from the loaded planes
            quick = {"id": ident, "mip": d["planes"][z0:z1 + 1].max(axis=0),
                     "mip_full": None, "quick": d["factor"] > 1}
            self._rmip = quick
        if quick is None or quick["quick"]:
            self.rmip.request(ident, d["key"][0], d["key"][1], d.get("t", 0), z0, z1,
                              d["factor"])

    def _on_rmip(self, res):
        if self.data is None or res.get("id") != self._rmip_id():
            return
        if "error" in res:
            self.win.status(f"Could not compute the projection range: {res['error']}", "err")
            return
        self._rmip = res
        if self.auto_contrast and self.mip:
            self._apply_auto()
        self._det_region = None
        self.redraw()

    def set_zrange(self, zr):
        """zr = (z0, z1) 0-based, or None = all planes."""
        d = self.data
        if d is None or d["n_z"] <= 1:
            return
        n_z = d["n_z"]
        if zr is not None:
            z0, z1 = sorted((int(np.clip(zr[0], 0, n_z - 1)), int(np.clip(zr[1], 0, n_z - 1))))
            zr = None if (z0, z1) == (0, n_z - 1) else [z0, z1]
        key = self.current_key()
        if self.zrange_all is not None:
            self.zrange_all = zr if zr is not None else [0, 10 ** 6]
        elif zr is None:
            self.zranges.pop(key, None)
        else:
            self.zranges[key] = zr
        self.mip = True                     # show the projection that was just set
        self._update_rmip()
        if self.auto_contrast:
            self._apply_auto()
        self._det_region = None
        self._sync_t()
        self.redraw()
        self.win._save()
        z0, z1 = self._cur_zrange()
        self.win.status(f"Projection range: Z {z0 + 1}\u2013{z1 + 1} of {n_z}", "info", 3000)

    def set_zrange_start(self):
        if self.data is not None and self.z is not None:
            z0, z1 = self._cur_zrange()
            self.set_zrange((self.z, max(z1, self.z)))

    def set_zrange_end(self):
        if self.data is not None and self.z is not None:
            z0, z1 = self._cur_zrange()
            self.set_zrange((min(z0, self.z), self.z))

    def _on_zrange_spin(self):
        v = self.view
        self.set_zrange((v.sp_z0.value() - 1, v.sp_z1.value() - 1))

    def _on_zrange_all(self, on):
        if on:
            d = self.data
            cur = list(self._cur_zrange()) if d is not None else None
            self.zrange_all = cur if (d is not None and self._partial()) else [0, 10 ** 6]
        else:
            self.zrange_all = None
        self._update_rmip()
        if self.auto_contrast and self.data is not None:
            self._apply_auto()
        self._det_region = None
        self._sync_t()
        if self.data is not None:
            self.redraw()
        self.win._save()

    def _on_plane(self, res):
        d = self.data
        if d is None or "error" in res or not self._consistent():
            return
        path, p, z = res["key"][:3]
        t = res["key"][3] if len(res["key"]) > 3 else 0
        if (path, p) == tuple(d["key"][:2]) and z == self.z and t == d.get("t", 0):
            if d["planes"] is None and self._needs_plane():
                self.redraw()
            else:
                self._det_region = None
                self._update_detail()

    def _needs_plane(self):
        return any(self._uses_plane(c) for c in self.shown())

    # ---- contrast
    def _apply_auto(self, force=False):
        d = self.data
        if d is None or not self._consistent():
            return
        plane = self._plane_reduced(self.z) if self._needs_plane() else None
        for c in range(len(self.chans)):
            if self._uses_plane(c):
                if plane is None:
                    continue
                a = plane[c]
            else:
                a = self._mip()[c]
            if c in self.rng and self.win.auto_skipped(c, len(self.chans)):
                continue                        # excluded: the range set by hand stays
            self.rng[c] = auto_range(a, bool(self.chans[c].get("plane")))
        self._sync_sliders()
        if force:
            self.redraw()

    def sync_auto_skip(self):
        for c, row in enumerate(self.chan_rows):
            au = row.get("auto")
            if au is not None:
                au.blockSignals(True)
                au.setChecked(not self.win.auto_skipped(c, len(self.chans)))
                au.blockSignals(False)

    def _sync_sliders(self):
        for c, row in enumerate(self.chan_rows):
            r = self.rng.get(c)
            if r:
                row["slider"].set_values(r[0] / r[2], r[1] / r[2])
                self._sync_spins(c)

    def _sync_spins(self, c):
        row, r = self.chan_rows[c] if c < len(self.chan_rows) else None, self.rng.get(c)
        if not row or not r or "lo" not in row:
            return
        dec = 0 if r[2] >= 100 else 3
        for key, v in (("lo", r[0]), ("hi", r[1])):
            sp = row[key]
            sp.blockSignals(True)
            sp.setDecimals(dec)
            sp.setValue(float(v))
            sp.blockSignals(False)

    def _on_slider(self, c, a, b):
        r = self.rng.get(c)
        if not r:
            return
        r[0], r[1] = a * r[2], max(b * r[2], a * r[2] + 1e-6)
        self._sync_spins(c)
        self.redraw()

    def _on_spin(self, c, key, v):
        """Min / max typed as numbers (like in the Figure Builder). The channel is then
        taken out of auto contrast, so the typed range stays for every following image."""
        r = self.rng.get(c)
        if not r:
            r = self.rng[c] = [0.0, max(float(v), 1.0), max(float(v), 1.0) * 1.2]
        eps = max(r[2] * 1e-4, 1e-6)
        if key == "lo":
            r[0] = min(float(v), r[1] - eps)
        else:
            r[1] = max(float(v), r[0] + eps)
        if r[1] > r[2]:
            r[2] = r[1] * 1.1
        if not self.win.auto_skipped(c, len(self.chans)):
            self.win.set_auto_skip(c, True, len(self.chans))
            self.sync_auto_skip()
            self.win.status(f"{self._chan_name(c)}: range set by hand - excluded from auto "
                            "contrast, stays for every image (tick 'Auto' to undo)", "info", 6000)
        row = self.chan_rows[c]
        row["slider"].set_values(r[0] / r[2], r[1] / r[2])
        self._sync_spins(c)
        self.win._save()
        self.redraw()

    def _chan_name(self, c):
        try:
            return self.chan_rows[c]["show"].text()
        except Exception:
            return f"Channel {c + 1}"

    # ---- channel settings
    def _build_channel_rows(self, names):
        g = self.chan_grid
        while g.count():
            w = g.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.setParent(None)
        self.chan_rows = []
        for c, nm in enumerate(names):
            if c >= len(self.chans):
                break
            ch = self.chans[c]
            ck = QtWidgets.QCheckBox(nm)
            ck.setChecked(bool(ch.get("show")))
            ck.setToolTip("Show this channel as its own image")
            ck.toggled.connect(lambda v, c=c: self._on_show(c, v))
            cb = QtWidgets.QComboBox()
            for cname, col in COLOR_CYCLE:
                cb.addItem(swatch_icon(col, 12), cname)
            cb.setCurrentIndex(int(ch.get("color", 0)) % len(COLOR_CYCLE))
            cb.setToolTip("Display colour")
            cb.currentIndexChanged.connect(lambda i, c=c: self._on_color(c, i))
            pl = QtWidgets.QCheckBox("Plane")
            pl.setChecked(bool(ch.get("plane")))
            pl.setToolTip("Always show the current Z plane (e.g. brightfield / DIC), "
                          "never the maximum projection")
            pl.toggled.connect(lambda v, c=c: self._on_plane_flag(c, v))
            sl = RangeSlider()
            sl.set_color(COLOR_CYCLE[int(ch.get("color", 0)) % len(COLOR_CYCLE)][1])
            sl.changed.connect(lambda a, b, c=c: self._on_slider(c, a, b))
            spins = {}
            for key, tip in (("lo", "Minimum (black) - type a value and press Enter"),
                             ("hi", "Maximum (full colour) - type a value and press Enter")):
                sp = QtWidgets.QDoubleSpinBox()
                sp.setRange(0, 1e9)
                sp.setDecimals(0)
                sp.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
                sp.setKeyboardTracking(False)
                sp.setFixedWidth(56)
                sp.setAlignment(Qt.AlignRight)
                sp.setToolTip(tip)
                sp.valueChanged.connect(lambda v, c=c, k=key: self._on_spin(c, k, v))
                spins[key] = sp
            au = QtWidgets.QCheckBox("Auto")
            au.setChecked(not self.win.auto_skipped(c, len(self.chans)))
            au.setToolTip("Auto contrast may change this channel.\nOff = excluded from auto "
                          "contrast: the range you set with the slider stays for every image")
            au.toggled.connect(lambda v, c=c: self.win.set_auto_skip(c, not v, len(self.chans)))
            g.addWidget(ck, 2 * c, 0)
            g.addWidget(cb, 2 * c, 1)
            g.addWidget(pl, 2 * c, 2)
            g.addWidget(au, 2 * c, 3)
            g.addWidget(sl, 2 * c + 1, 0, 1, 2)
            g.addWidget(spins["lo"], 2 * c + 1, 2)
            g.addWidget(spins["hi"], 2 * c + 1, 3)
            self.chan_rows.append({"show": ck, "color": cb, "plane": pl, "slider": sl,
                                   "auto": au, "lo": spins["lo"], "hi": spins["hi"]})
        g.setColumnStretch(0, 1)
        if hasattr(self.win, "wheel_guard_cls"):
            self.win.wheel_guard_cls.protect(self.chan_box)
        self._sync_sliders()

    def _on_show(self, c, v):
        self.chans[c]["show"] = bool(v)
        if not self.shown():
            self.chans[c]["show"] = True
            self.chan_rows[c]["show"].blockSignals(True)
            self.chan_rows[c]["show"].setChecked(True)
            self.chan_rows[c]["show"].blockSignals(False)
            self.win.status("At least one channel has to be shown", "warn")
            return
        self.win._save()
        self.redraw()

    def _on_color(self, c, i):
        self.chans[c]["color"] = int(i)
        self.chans[c]["manual"] = True
        self.chan_rows[c]["slider"].set_color(COLOR_CYCLE[i][1])
        self.win._save()
        self.redraw()

    def _on_plane_flag(self, c, v):
        self.chans[c]["plane"] = bool(v)
        self.win._save()
        if self.data is not None and self.auto_contrast:
            self._apply_auto()
        self.redraw()

    def _on_merge(self, v):
        self.show_merge = bool(v)
        self._sync_view_actions()
        self.win._save()
        self.redraw()

    def toggle_merge(self):
        self.ck_merge.setChecked(not self.show_merge)

    def set_layout_mode(self, mode):
        mode = mode if mode in dict(LAYOUTS) else "auto"
        self.layout_mode = mode
        if self.cb_layout.currentIndex() != self.cb_layout.findData(mode):
            self.cb_layout.blockSignals(True)
            self.cb_layout.setCurrentIndex(max(0, self.cb_layout.findData(mode)))
            self.cb_layout.blockSignals(False)
        self.view.set_layout_mode(mode)
        self._sync_view_actions()
        self.win._save()

    def set_view_mode(self, mode):
        mode = mode if mode in dict(VIEW_MODES) else "color"
        self.view_mode = mode
        if self.cb_view.currentIndex() != self.cb_view.findData(mode):
            self.cb_view.blockSignals(True)
            self.cb_view.setCurrentIndex(max(0, self.cb_view.findData(mode)))
            self.cb_view.blockSignals(False)
        self._sync_view_actions()
        self.win._save()
        self._det_region = None
        self.redraw()
        self.win.status(f"Display: {dict(VIEW_MODES)[mode]} \u2013 {VIEW_TIPS[mode]}", "info",
                        4000)

    def cycle_view(self):
        codes = [c for c, _ in VIEW_MODES]
        self.set_view_mode(codes[(codes.index(self.view_mode) + 1) % len(codes)])

    def _sync_view_actions(self):
        A = getattr(self.win, "A", {})
        for key, on in [("cls_merge", self.show_merge)] + \
                [(f"cls_layout_{c}", c == self.layout_mode) for c, _ in LAYOUTS] + \
                [(f"cls_view_{c}", c == self.view_mode) for c, _ in VIEW_MODES]:
            act = A.get(key)
            if act is not None and act.isChecked() != on:
                act.blockSignals(True)
                act.setChecked(on)
                act.blockSignals(False)

    # ---- drawing
    def _panels(self):
        shown = self.shown()
        merge = self.show_merge and len(shown) > 1
        return shown, merge

    # ---- clipboard (Q)
    def copy_targets(self):
        d = self.data
        if d is None or not self._consistent():
            return []
        names = self.channel_titles()
        shown, merge = self._panels()
        out = [(names[c] if c < len(names) else f"C{c + 1}", str(c)) for c in shown]
        if merge:
            out.append(("Merge", "comp"))
        return out

    def copy_image(self, which):
        """Copies the panels as shown ('view' / 'row': all of them side by side), one channel
        or the merge (display resolution of Classify)."""
        from . import clipboard as CB
        if self.c3.on:
            self.c3.copy()
            return
        d = self.data
        if d is None or not self._consistent():
            self.win.status("Open an image first", "warn")
            return
        shown, merge = self._panels()
        plane = self._plane_reduced(self.z) if self._needs_plane() else None
        if plane is None and self._needs_plane():
            self.win.status("The image is still loading \u2013 try again in a moment", "warn")
            return
        if which == "view" and len(shown) + (1 if merge else 0) > 1:
            imgs = self._render({c: self._source(c, plane) for c in shown}, shown, merge)
            out = CB.compose_grid([CB.to_qimage(i) for i in imgs], self.view.cols, merge)
            QtWidgets.QApplication.clipboard().setImage(out)
            self.win._copied("all panels (as arranged)", out, False)
            return
        if which in ("view", "row"):
            imgs = self._render({c: self._source(c, plane) for c in shown}, shown, merge)
            what = "all panels"
        elif which == "comp":
            imgs = self._render({c: self._source(c, plane) for c in shown}, shown, True)[-1:]
            what = "Merge"
        else:
            c = int(which)
            imgs = self._render({c: self._source(c, plane)}, [c], False)
            names = self.channel_titles()
            what = names[c] if c < len(names) else f"C{c + 1}"
        out = CB.copy_panels(imgs)
        self.win._copied(what, out, False)

    def _render(self, srcs, shown, merge):
        """srcs: {channel: 2D array} -> list of uint8 RGB images (one per panel)."""
        return render_panels(srcs, shown, merge, self.chans, self.rng, self.view_mode)

    def redraw(self):
        if self.c3.on:
            self.c3.redraw()
            return
        d = self.data
        if d is None or not self._consistent():
            return
        self._sync_t()
        shown, merge = self._panels()
        H, W = d["shape"]
        self.view.set_panels(len(shown), merge, aspect=W / max(H, 1))
        plane = self._plane_reduced(self.z) if self._needs_plane() else None
        if plane is None and self._needs_plane():
            self._update_head(loading=True)
            return                                  # drawn when the plane arrives
        if any(c not in self.rng for c in shown):   # e.g. right after loading a project
            self._apply_auto()
        imgs = self._render({c: self._source(c, plane) for c in shown}, shown, merge)
        names = self.channel_titles()               # as in the Figure mode, per image
        titles = []
        for c in shown:
            what = (f"Z {self.z + 1}/{d['n_z']}" if self._uses_plane(c) else "max projection") \
                if d["n_z"] > 1 else ""
            titles.append((names[c] if c < len(names) else f"C{c + 1}", what,
                           title_color(self.chans, c)))
        if merge:
            titles.append(("Merge", "", title_color(self.chans, None)))
        for k, img in enumerate(imgs):
            self.view.imgs[k].setImage(img, autoLevels=False, levels=(0, 255))
            # after setImage: a reduced image is stretched over the full image coordinates
            self.view.imgs[k].setRect(QtCore.QRectF(0, 0, W, H))
            self.view.titles[k].setText(*titles[k])
        self._update_head()
        self._det_region = None
        self._update_detail()

    # ---- full resolution when zoomed in
    def _connect_range(self):
        self.view.vbs[0].sigRangeChanged.connect(lambda *a: self._det_timer.start())

    def _zoomed_region(self):
        """Visible area (x0, x1, y0, y1) in image pixels if the reduced image would look
        coarser than the screen, else None."""
        d = self.data
        if d is None or d["factor"] <= 1:
            return None
        vb = self.view.vbs[0]
        (xa, xb), (ya, yb) = vb.viewRange()
        dpr = self.view.glw.devicePixelRatioF()
        scale = vb.width() * dpr / max(xb - xa, 1e-9)       # screen px per image px
        if scale * d["factor"] < 1.3:
            return None
        H, W = d["shape"]
        mx, my = (xb - xa) * 0.25, (yb - ya) * 0.25
        x0, x1 = max(0, int(xa - mx)), min(W, int(np.ceil(xb + mx)))
        y0, y1 = max(0, int(ya - my)), min(H, int(np.ceil(yb + my)))
        if x1 - x0 < 2 or y1 - y0 < 2:
            return None
        return x0, x1, y0, y1

    def _hide_detail(self):
        for di in self.view.dimgs:
            di.setVisible(False)
        self._det_region = None

    def _update_detail(self):
        d = self.data
        if not self._consistent():
            self._hide_detail()
            return
        reg = self._zoomed_region()
        if reg is None:
            self._hide_detail()
            return
        if self._det_region is not None:      # still inside the rendered area?
            (xa, xb), (ya, yb) = self.view.vbs[0].viewRange()
            x0, x1, y0, y1 = self._det_region
            H, W = d["shape"]
            if (x0 <= max(xa, 0) and x1 >= min(xb, W) and y0 <= max(ya, 0) and
                    y1 >= min(yb, H)):
                return
        shown, merge = self._panels()
        full = None
        if self._needs_plane():
            key = (d["key"][0], d["key"][1], self.z, d.get("t", 0))
            full = self.planes.get(key)
            if full is None:
                self.planes.request([key])
                return                      # shown when it arrives (_on_plane)
        x0, x1, y0, y1 = reg
        mfull = self._mip(full=True)
        srcs = {c: (full[c] if self._uses_plane(c) else mfull[c])[y0:y1, x0:x1]
                for c in shown}
        imgs = self._render(srcs, shown, merge)
        rect = QtCore.QRectF(x0, y0, x1 - x0, y1 - y0)
        for k, di in enumerate(self.view.dimgs):
            if k < len(imgs):
                di.setImage(imgs[k], autoLevels=False, levels=(0, 255))
                di.setRect(rect)
                di.setVisible(True)
            else:
                di.setVisible(False)
        self._det_region = reg

    def _update_head(self, loading=False):
        key = self.current_key()
        n = len(self.order)
        done = sum(1 for k in self.order if k in self.labels)
        if key is None:
            self.view.lbl_head.setText(f"<b>Classify</b> &nbsp;·&nbsp; {done}/{n} labeled")
            return
        path, p = split_key(key)
        lab = self.labels.get(key)
        if self.names_hidden():
            who = "<i>names hidden (H shows them)</i>"
        else:
            sample = self.group_of(path, p)
            n_series = len(self.win.ws.series_infos(path) or [1])
            ser = f" &nbsp;·&nbsp; Series {p + 1}" if n_series > 1 else ""
            who = f"<b>{sample}</b> &nbsp;·&nbsp; {Path(path).name}{ser}"
        self.view.set_checked(lab, self.categories)
        lab_html = ""
        if lab == EXCLUDED:
            lab_html = f" &nbsp;·&nbsp; current label: <b style='color:#c9b26a'>{EXCLUDED}</b>"
        elif label_cats(lab):
            parts = []
            for nm in label_cats(lab):
                col = CAT_COLORS[self.categories.index(nm) % len(CAT_COLORS)] \
                    if nm in self.categories else "#aaa"
                parts.append(f"<b style='color:{col}'>{nm}</b>")
            what = "categories" if len(parts) > 1 else "label"
            lab_html = f" &nbsp;·&nbsp; current {what}: " + " + ".join(parts)
        if self.multi:
            lab_html += " &nbsp;·&nbsp; <span style='color:#8a93a3'>Enter / Space: next</span>"
        ld = (" &nbsp;·&nbsp; <span style='color:#ffb454'>"
              + (self.c3.loading_text() if self.c3.on else "loading …") + "</span>") \
            if loading else ""
        if self.c3.on:
            ld = " &nbsp;·&nbsp; <span style='color:#7fb3ff'>3D</span>" + ld
        if self.comments.get(key):
            ld = " &nbsp;·&nbsp; \u270e" + ld
        self.view.lbl_head.setText(
            f"{who} &nbsp;·&nbsp; Image {self.pos + 1}/{n} &nbsp;·&nbsp; "
            f"{done} labeled{lab_html}{ld}")

    def names_hidden(self):
        """Blind mode hides names; H toggles (shows them in blind mode, hides them otherwise)."""
        return self.blind != self.hide_names

    # ---- what was seen (the PDF report shows the image exactly like this)
    def _snapshot(self, key):
        """Stores the display of the current image when it is labeled: display range of
        every channel, projection or plane, Z plane, projection range, time point."""
        d = self.data
        if key is None or key != self.current_key() or d is None or not self._consistent():
            return
        z0, z1 = self._cur_zrange()
        self.seen[key] = {
            "rng": {str(c): [float(x) for x in r] for c, r in self.rng.items()
                    if c < len(self.chans)},
            "mip": bool(self.mip), "z": int(self.z if self.z is not None else d["n_z"] // 2),
            "zr": [int(z0), int(z1)], "t": int(d.get("t", 0)),
            "plane": [bool(ch.get("plane")) for ch in self.chans],
            "view": self.view_mode}
        if self.c3.on:
            self.seen[key]["3d"] = self.c3.snapshot()

    # ---- actions
    def label(self, cat):
        if self.multi:
            self.toggle(cat)
            return
        key = self.current_key()
        if key is None:
            return
        if cat != EXCLUDED:
            if not (0 <= cat < len(self.categories)):
                return
            cat = self.categories[cat]
        self.labels[key] = cat
        self._snapshot(key)
        self._reset_undo = None
        if key in self.history:
            self.history.remove(key)
        self.history.append(key)
        self.after_change()
        nxt = self._next_unlabeled(self.pos + 1)
        if nxt is None:
            self._update_head()
            self.win.status(f"All {len(self.order)} images are labeled – see the summary.", "ok", 0)
            self._show_message("✔  All images are labeled. Results: "
                               f"{(self.out_folder(create=False) or Path('')) / RESULTS_CSV}")
            return
        self.pos = nxt
        self.show_current()

    def toggle(self, cat):
        """Multi mode: switches a category (or 'excluded') on / off for the current image
        and stays on it (Enter / Space: next image)."""
        key = self.current_key()
        if key is None:
            return
        prev = self.labels.get(key)
        if cat == EXCLUDED:
            new = None if prev == EXCLUDED else EXCLUDED
        else:
            if not (0 <= cat < len(self.categories)):
                return
            name = self.categories[cat]
            cur = label_cats(prev)
            if name in cur:
                cur.remove(name)
            else:
                cur.append(name)
            order = {c: i for i, c in enumerate(self.categories)}
            cur.sort(key=lambda c: order.get(c, len(order)))
            new = cur or None
        self._toggle_undo.append((key, prev))
        del self._toggle_undo[:-500]
        self._reset_undo = None
        self._set_label(key, new)
        self._update_head()
        self.view.set_checked(new, self.categories)
        if new is None:
            self.win.status("No category for this image", "info", 2500)
        else:
            self.win.status(f"{label_text(new)}  \u2013  Enter / Space: next image", "ok", 4000)

    def _set_label(self, key, lab):
        self.history = [k for k in self.history if k != key]
        if lab is None or lab == []:
            self.labels.pop(key, None)
        else:
            self.labels[key] = list(lab) if isinstance(lab, (list, tuple)) else lab
            self.history.append(key)
            self._snapshot(key)
        self.after_change()

    def next_image(self):
        """Enter / Space: the next image (multi mode: after choosing the categories)."""
        if not self.order:
            return
        if self.pos >= len(self.order) - 1:
            done = sum(1 for k in self.order if k in self.labels)
            self.win.status(f"Last image \u2013 {done}/{len(self.order)} labeled", "info", 5000)
            return
        self.step(1)

    def undo(self):
        if self.multi and self._toggle_undo and self._reset_undo is None:
            key, prev = self._toggle_undo.pop()
            self._set_label(key, prev)
            if key == self.current_key():
                self._update_head()
            elif key in self.order:
                self.pos = self.order.index(key)
                self.show_current()
            self.win.status(f"Undone \u2013 {label_text(prev) or 'no category'}", "ok", 3000)
            return
        if self._reset_undo is not None:
            labels, history = self._reset_undo
            self._reset_undo = None
            self.labels.update(labels)
            self.history = [k for k in history if k in self.labels]
            self.after_change()
            self.win.status(f"Reset undone \u2013 {len(labels)} label(s) restored", "ok")
            self.show_current()
            return
        if not self.history:
            self.win.status("Nothing to undo", "warn")
            return
        key = self.history.pop()
        self.labels.pop(key, None)
        self.after_change()
        if key in self.order:
            self.pos = self.order.index(key)
            self.show_current()

    def step(self, d):
        if not self.order:
            return
        self.pos = int(np.clip(self.pos + d, 0, len(self.order) - 1))
        self.show_current()

    def step_z(self, d):
        if self.c3.on:
            self.c3.tilt(d)
            return
        if self.data is None or self.data["n_z"] <= 1:
            return
        self.z = int(np.clip(self.z + d, 0, self.data["n_z"] - 1))
        if self.mip:
            self.mip = False        # scrolling switches the channels to single planes
            if self.auto_contrast:
                self._apply_auto()
        self.redraw()

    def set_t(self, t):
        """Time point of a time-lapse file (the label still belongs to the whole image)."""
        d = self.data
        n_t = int(d.get("n_t", 1)) if d else 1
        t = int(np.clip(t, 0, max(1, n_t) - 1))
        if d is None or t == self.t:
            return
        self.t = t
        key = self.current_key()
        if key is not None:
            path, p = split_key(key)
            self._update_head(loading=True)
            if self.c3.on:
                self.c3.show_current()
            else:
                self.loader.request(path, p, (), self.t)

    def step_t(self, d):
        n_t = int(self.data.get("n_t", 1)) if self.data else 1
        if n_t <= 1:
            self.win.status("This image has no time points", "info", 2500)
            return
        self.set_t(self.t + d)

    def _sync_t(self):
        """The row with the Z field and the time points (shown for stacks / time-lapses)."""
        d = self.data
        n_t = int(d.get("n_t", 1)) if d else 1
        n_z = int(d.get("n_z", 1)) if d else 1
        v = self.view
        sl = v.t_slider
        sl.blockSignals(True)
        sl.setRange(1, max(1, n_t))
        sl.setValue(self.t + 1)
        sl.blockSignals(False)
        v.sp_t.set_quiet(self.t + 1, n_t)
        v.t_box.setVisible(n_t > 1)
        v.z_box.setVisible(n_z > 1)
        z = self.z if self.z is not None else 0
        v.sp_z.set_quiet(z + 1, n_z)
        if d is not None and n_z > 1:
            z0, z1 = self._cur_zrange()
            part = (z0, z1) != (0, n_z - 1)
            v.lbl_z.setText(f"/ {n_z}" + (f"  (merge: MIP {z0 + 1}\u2013{z1 + 1})" if part
                                          else "  (merge: MIP)") if self.mip else f"/ {n_z}")
            v.sp_z0.set_quiet(z0 + 1, n_z)
            v.sp_z1.set_quiet(z1 + 1, n_z)
        else:
            v.lbl_z.setText(f"/ {n_z}" + ("  (merge: MIP)" if self.mip else ""))
        v.ck_zall.blockSignals(True)
        v.ck_zall.setChecked(self.zrange_all is not None)
        v.ck_zall.blockSignals(False)
        v.t_row.setVisible(n_t > 1 or n_z > 1)
        if n_t > 1:
            from .core import time_text
            tt, sep = time_text(d["info"], self.t), " \u00b7 "
            v.lbl_t.setText(f"/ {n_t}" + ("  " + sep.strip() + " " + tt.split(sep, 1)[1]
                                          if sep in tt else ""))

    def toggle_mip(self):
        if self.c3.on:
            self.c3.cycle_mode()
            return
        self.mip = not self.mip
        if self.auto_contrast:
            self._apply_auto()
        self.redraw()

    def toggle_names(self):
        self.hide_names = not self.hide_names
        self._update_head()

    def after_change(self):
        self.write_csv()
        self.win._save()
        self.win.explorer.refresh_badges()
        self.refresh_summary()

    # ---- settings handlers
    def _sync_multi_action(self):
        self._sync_view_actions()
        act = getattr(self.win, "A", {}).get("cls_multi")
        if act is not None and act.isChecked() != self.multi:
            act.blockSignals(True)
            act.setChecked(self.multi)
            act.blockSignals(False)
        if hasattr(self.win, "lbl_hint") and hasattr(self.win, "cls_hint"):
            self.win.cls_hint()

    def _on_multi(self, v):
        self.multi = bool(v)
        self._toggle_undo = []
        self._sync_multi_action()
        self.view.set_categories(self.categories, self.multi)
        self.view.set_checked(self.labels.get(self.current_key()), self.categories)
        self._update_head()
        self.refresh_summary()
        self.write_csv()
        self.win._save()
        self.win.status("Several categories per image: the keys switch categories on / off, "
                        "Enter or Space goes to the next image" if self.multi else
                        "One category per image: a key labels and goes on", "info", 8000)

    def _on_auto(self, v):
        self.auto_contrast = bool(v)
        self.win._save()

    def _on_start_mip(self, v):
        self.start_mip = bool(v)
        self.win._save()

    def _on_group_by(self, v):
        if v not in GROUP_BY or v == self.group_by:
            return
        self.group_by = v
        self.after_change()
        if self.win.mode == "classify":
            self._update_head()

    def _on_blind(self, v):
        self.blind = bool(v)
        self.hide_names = False
        self.rebuild_order()
        self.win._save()
        if self.win.mode == "classify":
            self.show_current()

    def _add_cat(self):
        text, ok = QtWidgets.QInputDialog.getText(self.win, "New category", "Name:",
                                                  text=f"Category {len(self.categories) + 1}")
        if ok and text.strip() and text.strip() not in self.categories and text.strip() != EXCLUDED:
            self.categories.append(text.strip())
            self.sync_widgets()
            self.win.update_classify_actions()
            self.win._save()

    def _del_cat(self):
        i = self.list_cats.currentRow()
        if i < 0 or len(self.categories) <= 1:
            return
        name = self.categories[i]
        n = sum(1 for v in self.labels.values() if name in label_cats(v))
        if n:
            r = QtWidgets.QMessageBox.question(
                self.win, "Remove category",
                f"{n} image(s) are labeled '{name}'. Remove the category and these labels?")
            if r != QtWidgets.QMessageBox.Yes:
                return
            for k in [k for k, v in self.labels.items() if name in label_cats(v)]:
                rest = [c for c in label_cats(self.labels[k]) if c != name]
                if isinstance(self.labels[k], list) and rest:
                    self.labels[k] = rest
                    continue
                self.labels.pop(k)
                if k in self.history:
                    self.history.remove(k)
        self.categories.pop(i)
        self.sync_widgets()
        self.win.update_classify_actions()
        self.after_change()

    def _rename_cat(self, it):
        i = self.list_cats.row(it)
        new, old = it.text().strip(), self.categories[i]
        if not new or new == old or new in self.categories or new == EXCLUDED:
            self.sync_widgets()
            return
        for k, v in self.labels.items():
            if v == old:
                self.labels[k] = new
            elif isinstance(v, list) and old in v:
                self.labels[k] = [new if c == old else c for c in v]
        self.categories[i] = new
        self.sync_widgets()
        self.after_change()

    def _reset_labels(self):
        self.reset_labels()

    def reset_labels(self, keys=None, what=None):
        """Deletes all labels (keys=None) or the labels of the given images. The CSV files
        are backed up first; U / Undo restores the labels."""
        targets = [k for k in (self.labels if keys is None else keys) if k in self.labels]
        if not targets:
            self.win.status("There are no labels to reset" + (f" in {what}" if what else ""),
                            "warn")
            return False
        n = len(targets)
        scope = "ALL labels of this project" if keys is None else \
            f"the labels of {what or 'the selection'}"
        box = QtWidgets.QMessageBox(self.win)
        box.setIcon(QtWidgets.QMessageBox.Warning)
        box.setWindowTitle("Reset labels")
        box.setText(f"Reset {scope}?\n\n{n} label{'s' if n != 1 else ''} will be deleted and "
                    "the CSV files updated.\nA backup of the current CSV files is saved in "
                    "'Label_Backups', and Undo (U) brings the labels back.")
        b_ok = box.addButton(f"Reset {n} label{'s' if n != 1 else ''}",
                             QtWidgets.QMessageBox.DestructiveRole)
        box.addButton(QtWidgets.QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() is not b_ok:
            return False
        self._backup_csv()
        removed = {k: self.labels.pop(k) for k in targets}
        self._reset_undo = (removed, list(self.history))
        self._toggle_undo = []
        self.history = [k for k in self.history if k in self.labels]
        self.after_change()
        first = next((i for i, k in enumerate(self.order) if k in removed), 0)
        self.pos = first if keys is not None else 0
        if self.win.mode == "classify":
            self.show_current()
        self.win.status(f"{n} label{'s' if n != 1 else ''} reset \u2013 press U to undo", "warn", 0)
        return True

    def out_folder(self, create=True):
        """Classify/ in the project's output folder. CSV files of older versions (directly in
        the output folder) move into it the first time."""
        win = self.win
        if not win.out_dir:
            return None
        d = win.out_path("classify", create=create) if hasattr(win, "out_path") \
            else Path(win.out_dir)
        if create:
            for name in (RESULTS_CSV, SUMMARY_CSV):
                old = Path(win.out_dir) / name
                try:
                    if old.exists() and not (d / name).exists():
                        shutil.move(str(old), str(d / name))
                except OSError:
                    pass
        return d

    def _backup_csv(self):
        out = self.out_folder()
        if not out:
            return
        files = [Path(out) / f for f in (RESULTS_CSV, SUMMARY_CSV) if (Path(out) / f).exists()]
        if not files:
            return
        bdir = Path(out) / "Label_Backups"
        try:
            bdir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            for f in files:
                shutil.copy2(f, bdir / f"{f.stem}_{stamp}{f.suffix}")
        except Exception as e:
            self.win.status(f"Could not back up the CSV files: {e}", "err")

    def _open_out(self):
        d = self.out_folder()
        if d is None:
            self.win._open_output()
            return
        from .sysutil import open_path
        open_path(d)

    # ---- PDF report
    def export_report(self):
        from .classify_report import ReportDialog, ReportRunner, make_job
        if getattr(self, "_report_runner", None) is not None:
            self.win.status("A report is already being created", "warn")
            return
        if not self.order:
            self.win.status("No images to report yet", "warn")
            return
        self._comment_saved()
        dlg = ReportDialog(self.win, self, self.report_opts)
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        self.report_opts = dlg.options()
        self.win._save()
        job, n = make_job(self.win, self, self.report_opts)
        if not n:
            self.win.status("No images match these settings (e.g. nothing labeled yet)", "warn")
            return
        self._report_runner = ReportRunner(self.win, job, self._report_done)
        self._report_runner.start()

    def _report_done(self, res):
        self._report_runner = None
        if res.get("cancelled"):
            self.win.status("Report cancelled", "warn")
            return
        if res.get("error"):
            QtWidgets.QMessageBox.warning(self.win, "Classification report",
                                          f"The report could not be created:\n{res['error']}")
            return
        f = res["file"]
        msg = (f"Report saved: {Path(f).name}  ({res['images']} images, {res['pages']} page"
               f"{'s' if res['pages'] != 1 else ''})")
        if res.get("failed"):
            msg += f" \u2013 {res['failed']} image(s) could not be read"
        self.win.status(msg, "warn" if res.get("failed") else "ok", 0)
        self.last_report = f
        if getattr(self.win, "_testing", False):
            return
        box = QtWidgets.QMessageBox(self.win)
        box.setWindowTitle("Classification report")
        box.setText(msg + f"\n\n{f}")
        b_open = box.addButton("Open PDF", QtWidgets.QMessageBox.AcceptRole)
        b_dir = box.addButton("Open folder", QtWidgets.QMessageBox.ActionRole)
        box.addButton(QtWidgets.QMessageBox.Close)
        box.exec()
        from .widgets import open_path
        if box.clickedButton() is b_open:
            open_path(f)
        elif box.clickedButton() is b_dir:
            open_path(Path(f).parent)

    # ---- summary / CSV
    def stats(self, by=None):
        """Counts per sample (by=None) or per group by(path, p) - e.g. folder_of."""
        out = OrderedDict()
        for key in self.order:
            path, p = split_key(key)
            grp = by(path, p) if by is not None else self.group_of(path, p)
            s = out.setdefault(grp, {"n": 0, "excl": 0, "total": 0,
                                     **{c: 0 for c in self.categories}})
            s["total"] += 1
            lab = self.labels.get(key)
            if lab is None:
                continue
            if lab == EXCLUDED:
                s["excl"] += 1
                continue
            hit = [c for c in label_cats(lab) if c in s]
            if hit:                 # several categories: each one is counted (multi mode)
                s["n"] += 1
                for c in hit:
                    s[c] += 1
        return out

    def folder_of(self, path, p=None):
        """The folder an image file is in, below the workspace folder (e.g. 'GFP pooled')."""
        return self.parent_sample(path)

    def folder_stats(self):
        """Counts per image folder - None when that says nothing new (one folder, or the
        samples are the folders already)."""
        fs = self.stats(self.folder_of)
        if len(fs) < 1:
            return None
        st = self.stats()
        if list(fs) == list(st):
            return None
        return fs

    @staticmethod
    def total_of(st):
        """All samples together (the 'All images' row)."""
        tot = None
        for s in st.values():
            if tot is None:
                tot = {k: 0 for k in s}
            for k, v in s.items():
                tot[k] = tot.get(k, 0) + v
        return tot

    def refresh_summary(self):
        samples = self.stats()
        st = samples
        fs = self.folder_stats()
        if len(samples) > 1 or fs:
            head = [(TOTAL_ROW, self.total_of(samples))]
            if fs and len(fs) > 0:
                head += [(FOLDER_MARK + k, v) for k, v in fs.items()]
            st = OrderedDict(head + list(samples.items()))
        cats = self.categories
        cols = ["Sample", "N"] + cats + [f"% {cats[0]}" if cats else "%", "Excl.", "Open"]
        t = self.table
        t.setColumnCount(len(cols))
        t.setHorizontalHeaderLabels(cols)
        t.setRowCount(len(st))
        for r, (sample, s) in enumerate(st.items()):
            pct = f"{100 * s[cats[0]] / s['n']:.1f}" if cats and s["n"] else "–"
            open_n = s["total"] - s["n"] - s["excl"]
            vals = [sample, s["n"]] + [s[c] for c in cats] + [pct, s["excl"], open_n]
            for c, v in enumerate(vals):
                it = QtWidgets.QTableWidgetItem(str(v))
                if sample == TOTAL_ROW and r == 0:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                    it.setToolTip("Every image of the project together (all samples)")
                elif sample.startswith(FOLDER_MARK):
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                    it.setToolTip("Every image in this folder together "
                                  f"({FOLDER_CSV})")
                if c > 0:
                    it.setTextAlignment(Qt.AlignCenter)
                if 2 <= c < 2 + len(cats):
                    it.setForeground(QtGui.QColor(CAT_COLORS[(c - 2) % len(CAT_COLORS)]))
                t.setItem(r, c, it)
        t.resizeColumnsToContents()
        n = len(self.order)
        done = sum(1 for k in self.order if k in self.labels)
        self.progress.setRange(0, max(n, 1))
        self.progress.setValue(done)
        self.progress.setFormat(f"{done} / {n} labeled")
        n_s = len(samples)
        self.lbl_sum.setText(f"SUMMARY  ({n_s} sample{'s' if n_s != 1 else ''})")
        self.win.tables_changed()

    def results_table(self):
        """(columns, rows) of classification_results.csv: one row per labeled image."""
        rows = []
        keys = self.history + [k for k in self.labels if k not in self.history]
        keys += [k for k in self.comments if k not in self.labels]
        keys = list(dict.fromkeys(keys))           # history may contain a key twice
        for key in keys:
            if key not in self.labels and key not in self.comments:
                continue
            path, p = split_key(key)
            root = self.win.ws.root_of.get(path)
            try:
                rel = str(Path(path).relative_to(root)) if root else path
            except ValueError:
                rel = path
            lab = self.labels.get(key, "")
            info = self._meta_info(path, p)
            row = [info["sample"], rel, p + 1, label_text(lab), self.comments.get(key, "")]
            if self._has_meta():
                row[1:1] = [info["condition"], info["well"]]
            if self.multi:          # one 0/1 column per category (easy to sum in Excel / R)
                names = label_cats(lab)
                row += [int(c in names) for c in self.categories]
            rows.append(row)
        uniq = rows
        cols = ["Sample", "File", "Series", "Label", "Comment"]
        if self._has_meta():
            cols[1:1] = ["Condition", "Well"]
        if self.multi:
            cols += list(self.categories)
        return cols, uniq

    def _meta_info(self, path, p):
        if not hasattr(self.win, "meta"):
            return {"sample": self.path_sample(path), "condition": "", "well": ""}
        from .samples import resolve
        return resolve(self.win, path, p)

    def _has_meta(self):
        """Conditions / wells were given for any image (extra columns in the CSV)."""
        meta = getattr(self.win, "meta", None)
        if meta is None:
            return False
        return any(e.get("condition") or e.get("well") for e in meta.d.values())

    def summary_table(self):
        """(columns, rows) of classification_summary.csv: counts and % per sample."""
        st = self.stats()
        cats = self.categories
        cols = ["Sample", "N"] + cats + [f"% {c}" for c in cats] + ["Excluded", "Not labeled"]
        rows = []
        items = list(st.items())
        if len(st) > 1:                     # all images together as the last row
            items.append((TOTAL_ROW, self.total_of(st)))
        for sample, s in items:
            pcts = [f"{100 * s[c] / s['n']:.1f}" if s["n"] else "" for c in cats]
            rows.append([sample, s["n"]] + [s[c] for c in cats] + pcts +
                        [s["excl"], s["total"] - s["n"] - s["excl"]])
        return cols, rows

    def folder_table(self):
        """(columns, rows) of classification_summary_per_folder.csv (None: nothing to add)."""
        fs = self.folder_stats()
        if not fs:
            return None
        cats = self.categories
        cols = ["Folder", "N"] + cats + [f"% {c}" for c in cats] + ["Excluded", "Not labeled"]
        rows = []
        for name, s in list(fs.items()) + ([(TOTAL_ROW, self.total_of(fs))] if len(fs) > 1
                                           else []):
            pcts = [f"{100 * s[c] / s['n']:.1f}" if s["n"] else "" for c in cats]
            rows.append([name, s["n"]] + [s[c] for c in cats] + pcts +
                        [s["excl"], s["total"] - s["n"] - s["excl"]])
        return cols, rows

    def write_csv(self, announce=False):
        out = self.out_folder(create=bool(self.labels or self.comments or announce))
        if not out:
            if announce:
                self.win.status("Nothing to save yet", "warn")
            return
        out = Path(out)
        if not self.labels and not self.comments and not announce and \
                not (out / RESULTS_CSV).exists():
            return              # nothing labeled yet: do not create empty files
        try:
            out.mkdir(parents=True, exist_ok=True)
            cols, rows = self.results_table()
            with open(out / RESULTS_CSV, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(cols)
                w.writerows(rows)
            cols, rows = self.summary_table()
            with open(out / SUMMARY_CSV, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(cols)
                w.writerows(rows)
            ft = self.folder_table()
            if ft is not None:
                with open(out / FOLDER_CSV, "w", newline="", encoding="utf-8-sig") as f:
                    w = csv.writer(f)
                    w.writerow(ft[0])
                    w.writerows(ft[1])
            if announce:
                self.win.status(f"Saved {RESULTS_CSV} and {SUMMARY_CSV} in {out}", "ok", 10000)
        except PermissionError:
            self.win.status(f"Could not write the CSV files – is one of them open in Excel?",
                            "err", 0)
        except Exception as e:
            self.win.status(f"Could not write the CSV files: {e}", "err", 0)

    def import_old(self):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(
            self.win, "Import results of the classification script", str(self.win.out_dir or ""),
            "Results (Ergebnisse.csv *.csv)")
        if not f:
            return
        base = Path(f).parent
        n, missing = 0, 0
        with open(f, newline="", encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh))
        if rows and "Datei" in rows[0] and not any(base == Path(r) or str(base).startswith(r)
                                                    for r in self.win.ws.roots):
            r = QtWidgets.QMessageBox.question(
                self.win, "Import", f"Add the folder of this file to the project?\n{base}")
            if r == QtWidgets.QMessageBox.Yes:
                self.win.ws.add_folder(str(base))
        for row in rows:
            try:
                rel = row.get("Datei") or row.get("File")
                pos = int(row.get("Position") if row.get("Position") is not None else
                          int(row.get("Series", 1)) - 1)
                lab = row.get("Label", "")
                path = str((base / rel).resolve()) if not Path(rel).is_absolute() else rel
            except Exception:
                continue
            if lab in OLD_LABELS:
                m = OLD_LABELS[lab]
                lab = EXCLUDED if m == EXCLUDED else self.categories[m] if m < len(self.categories) else None
            if not lab:
                continue
            if lab != EXCLUDED and LABEL_SEP in lab:      # several categories ("A + B")
                lab = [c.strip() for c in lab.split(LABEL_SEP) if c.strip()]
                self.multi = True
            for c in label_cats(lab):
                if c not in self.categories:
                    self.categories.append(c)
            k = key_of(path, pos)
            if not Path(path).exists():
                missing += 1
            self.labels[k] = lab
            if k not in self.history:
                self.history.append(k)
            n += 1
        sample_col = rows[0].get("Probe") if rows else None
        self.sync_widgets()
        self.win.update_classify_actions()
        self.after_change()
        msg = f"Imported {n} labels"
        if missing:
            msg += f" ({missing} refer to files that were not found)"
        self.win.status(msg, "warn" if missing else "ok", 12000)
        if self.win.mode == "classify":
            self.rebuild_order()
            self.show_current()
