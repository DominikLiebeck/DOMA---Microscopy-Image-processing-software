"""Qt widgets and background workers."""

import math
import os
import threading
import traceback
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal
import pyqtgraph as pg

from .core import (COLOR_CYCLE, PREFETCH_MAX, PREVIEW_MAX_PX, base_factor, block_mean,
                   compute_stats, get_plane_cached, load_source, nav_rgb, panels_from_crop,
                   reduce_mean, roi_to_box, scalebar_geom)
from . import annotate as AN
from .icons import icon
from .sysutil import FILE_MANAGER, enough_memory


# --------------------------------------------------------------------------
# Background work
# --------------------------------------------------------------------------
def _lru(d, key, make, cap):
    if key in d:
        d.move_to_end(key)
        return d[key]
    v = make()
    d[key] = v
    while len(d) > cap:
        d.popitem(last=False)
    return v


class Renderer(QtCore.QObject):
    """Computes overview + preview in the background. At most one job runs at a time;
    requests arriving meanwhile are collapsed so only the newest one is computed."""
    done = Signal(object)

    def __init__(self, pool, cache):
        super().__init__()
        self.pool, self.cache = pool, cache
        self._ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="render")
        self._lock = threading.Lock()
        self._busy, self._pending = False, None
        self._red, self._crops = OrderedDict(), OrderedDict()

    def request(self, snap):
        with self._lock:
            if self._busy:
                self._pending = snap
                return
            self._busy = True
        try:
            self._ex.submit(self._run, snap)
        except RuntimeError:            # window closed (executor shut down)
            with self._lock:
                self._busy = False

    def forget(self, path):
        """Drop cached reductions of a file (after it was removed)."""
        path = str(path)
        for d in (self._red, self._crops):
            for k in [k for k in list(d) if k[0][0] == path]:
                d.pop(k, None)

    def _run(self, snap):
        while snap is not None:
            try:
                res = self._compute(snap)
            except Exception as e:
                traceback.print_exc()
                res = {"error": str(e), "item": snap["item"], "key": snap["key"]}
            self.done.emit(res)
            with self._lock:
                snap, self._pending = self._pending, None
                if snap is None:
                    self._busy = False

    def _compute(self, s):
        key = s["key"]
        reader = self.pool.get(s["path"])
        src = self.cache.get(key)
        if src is None:
            src = load_source(reader, s["series"], s["z_mode"], s["z"], s["zmin"], s["zmax"],
                              cache=self.cache, t=int(s.get("t", 0) or 0))
            self.cache.put(key, src)
        C, H, W = src.shape
        spec = dict(s["spec"])
        stats = None
        if s["need_stats"] or any(r is None for r in spec["ranges"]):
            stats = compute_stats(src, s["bf"])
            spec["ranges"] = [r if r is not None else stats[c][:2]
                              for c, r in enumerate(spec["ranges"])]
        res = {"item": s["item"], "key": key, "shape": (H, W), "stats": stats}

        # overview: base view (whole image) + optional detail (visible region)
        fb = base_factor(W, H)
        red = _lru(self._red, (key, "b", fb),
                   lambda: [reduce_mean(src[c], fb) for c in range(C)], 6)
        ny, nx = red[0].shape
        res["base"] = (nav_rgb(red, spec, s["nav_mode"]), (0, 0, nx * fb, ny * fb))
        res["detail"] = None
        reg = s["region"]
        if reg is not None and reg[4] < fb:
            x0, x1, y0, y1, f = reg
            x1, y1 = min(x1, W), min(y1, H)
            if x1 - x0 >= 2 * f and y1 - y0 >= 2 * f:
                rd = _lru(self._red, (key, "d", x0, x1, y0, y1, f),
                          lambda: [reduce_mean(src[c, y0:y1, x0:x1], f) for c in range(C)], 6)
                dy, dx = rd[0].shape
                res["detail"] = (nav_rgb(rd, spec, s["nav_mode"]), (x0, y0, dx * f, dy * f))

        # preview (= PDF row) at screen resolution
        x0, x1, y0, y1 = roi_to_box(spec["roi"], spec["px_um"], W, H)
        side, mp = max(x1 - x0, y1 - y0), max(32, s["preview_px"])
        f = max(1, side // mp)      # round down: never smaller than on screen (no upscaling blur)
        crop = _lru(self._crops, (key, x0, x1, y0, y1, f),
                    lambda: block_mean(src[:, y0:y1, x0:x1], f), 4)
        res["panels"] = panels_from_crop(crop, spec)
        res["box"] = (x0, x1, y0, y1)
        from .core import zoom_panel
        res["zoom"] = zoom_panel(src, spec, max_px=mp)
        res["px_eff"] = spec["px_um"] * f
        res["spec"] = spec
        return res

    def shutdown(self):
        self._ex.shutdown(wait=False, cancel_futures=True)


class Prefetcher:
    """Loads Z planes around the current one (nearest first), then the next image."""

    def __init__(self, pool, cache):
        self.pool, self.cache = pool, cache
        self._ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="prefetch")
        self.gen = 0
        self.last = None

    def cancel(self):
        self.gen += 1
        self.last = None

    def schedule(self, path, p, z, nxt, t=0):
        if (path, p, z, nxt, t) == self.last:
            return
        self.last = (path, p, z, nxt, t)
        self.gen += 1
        gen = self.gen

        def job():
            try:
                r = self.pool.get(path)
                info = r.series(p)
                if info.plane_bytes > 120e6 or not enough_memory(4 * info.plane_bytes, 1.5e9):
                    return          # very large planes / little memory: no prefetching
                budget = int(0.7 * self.cache.max_bytes // max(info.plane_bytes, 1))
                n = max(0, min(budget - 1, PREFETCH_MAX, info.n_z))
                for zz in sorted(range(info.n_z), key=lambda q: (abs(q - z), q))[:n]:
                    if gen != self.gen:
                        return
                    get_plane_cached(self.cache, r, path, p, zz, t)
                if info.n_t > 1:                    # the neighbouring time points
                    for tt in (t + 1, t - 1):
                        if gen == self.gen and 0 <= tt < info.n_t:
                            get_plane_cached(self.cache, r, path, p, z, tt)
                if nxt is not None and gen == self.gen:
                    r2 = self.pool.get(nxt[0])
                    i2 = r2.series(nxt[1])
                    get_plane_cached(self.cache, r2, nxt[0], nxt[1], min(z, i2.n_z - 1),
                                     min(t, max(1, i2.n_t) - 1))
            except Exception:
                pass        # prefetching is best effort (file may have been removed)

        self._ex.submit(job)

    def shutdown(self):
        self.gen += 1
        self._ex.shutdown(wait=False, cancel_futures=True)


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------
def qcolor(col):
    return QtGui.QColor(*(int(round(v * 255)) for v in col))


def swatch_icon(col, size=14):
    pm = QtGui.QPixmap(size, size)
    pm.fill(qcolor(col))
    return QtGui.QIcon(pm)


class PlaneSpin(QtWidgets.QSpinBox):
    """Field to type a Z plane or time point (1-based). The value is taken with Enter (or when
    leaving the field), the arrow buttons / Up / Down step; the window's one-key shortcuts
    (digits, arrows, Delete …) do not fire while you type here."""
    TYPING = {Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End,
              Qt.Key_Backspace, Qt.Key_Delete, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Minus,
              Qt.Key_PageUp, Qt.Key_PageDown}

    def __init__(self, tip="", parent=None):
        super().__init__(parent)
        self.setKeyboardTracking(False)
        self.setRange(1, 1)
        self.setAccelerated(True)
        self.setAlignment(Qt.AlignRight)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumWidth(62)
        self.setToolTip(tip)

    def validate(self, text, pos):
        """Any number is fine while typing - a too large one becomes the last plane."""
        t = text[len(self.prefix()):] if text.startswith(self.prefix()) else text
        t = t.strip()
        if t == "":
            return QtGui.QValidator.Intermediate, text, pos
        if t.isdigit():
            return QtGui.QValidator.Acceptable, text, pos
        return QtGui.QValidator.Invalid, text, pos

    def valueFromText(self, text):
        t = text[len(self.prefix()):] if text.startswith(self.prefix()) else text
        try:
            v = int(t.strip())
        except ValueError:
            return self.value()
        return max(self.minimum(), min(self.maximum(), v))

    def event(self, ev):
        if ev.type() == QtCore.QEvent.ShortcutOverride and (
                ev.key() in self.TYPING or Qt.Key_0 <= ev.key() <= Qt.Key_9):
            if not (ev.modifiers() & (Qt.ControlModifier | Qt.AltModifier)):
                ev.accept()
                return True
        return super().event(ev)

    def focusInEvent(self, ev):
        super().focusInEvent(ev)
        QtCore.QTimer.singleShot(0, self.selectAll)      # typing replaces the number

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Escape:
            self.clearFocus()
            return
        super().keyPressEvent(ev)
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.selectAll()

    def wheelEvent(self, ev):
        if self.hasFocus():
            super().wheelEvent(ev)
        else:
            ev.ignore()                                 # no accidental changes when scrolling

    def set_quiet(self, value, maximum):
        self.blockSignals(True)
        self.setRange(1, max(1, int(maximum)))
        if not self.hasFocus() or self.value() != int(value):
            self.setValue(int(value))
        self.blockSignals(False)


class PlayButton(QtWidgets.QToolButton):
    """Play / pause through time points or Z planes (like the time bar of Imaris).
    step(): called for every frame; it loops at the end itself. Right-click: speed."""
    SPEEDS = (1, 2, 4, 8, 15)

    def __init__(self, step, tip="Play", parent=None, fps=4):
        super().__init__(parent)
        self.step = step
        self.fps = fps
        self.setCheckable(True)
        self.setAutoRaise(True)
        self.setFocusPolicy(Qt.NoFocus)
        self._tip = tip
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.toggled.connect(self._toggled)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self._look()

    def _look(self):
        on = self.isChecked()
        self.setText("\u23f8" if on else "\u25b6")
        self.setToolTip(f"{self._tip} \u2013 {self.fps} frames per second "
                        f"({'click to pause' if on else 'click to play'}; right-click: speed)")

    def _toggled(self, on):
        if on:
            self.timer.start(int(1000 / max(1, self.fps)))
        else:
            self.timer.stop()
        self._look()

    def _tick(self):
        if not self.isVisible():                # mode / image changed: stop playing
            self.stop()
            return
        try:
            self.step()
        except Exception:
            self.stop()

    def stop(self):
        if self.isChecked():
            self.setChecked(False)

    def _menu(self, pos):
        m = QtWidgets.QMenu(self)
        for f in self.SPEEDS:
            a = m.addAction(f"{f} frames per second")
            a.setCheckable(True)
            a.setChecked(f == self.fps)
            a.triggered.connect(lambda _=False, f=f: self.set_fps(f))
        m.exec(self.mapToGlobal(pos))

    def set_fps(self, f):
        self.fps = int(f)
        if self.isChecked():
            self.timer.start(int(1000 / self.fps))
        self._look()


def form_row(*widgets, stretch_last=False):
    w = QtWidgets.QWidget()
    h = QtWidgets.QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(6)
    for x in widgets:
        if isinstance(x, str):
            x = QtWidgets.QLabel(x)
        h.addWidget(x)
    if not stretch_last:
        h.addStretch(1)
    return w


def tool_button(icon_name, tip, fn, text=None, checkable=False):
    b = QtWidgets.QToolButton()
    b.setIcon(icon(icon_name))
    b.setIconSize(QtCore.QSize(18, 18))
    if text:
        b.setText(text)
        b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    b.setToolTip(tip)
    b.setAutoRaise(True)
    b.setFocusPolicy(Qt.NoFocus)
    b.setCheckable(checkable)
    if fn:
        b.clicked.connect(fn)
    return b


def show_in_explorer(path):
    """Shows the file selected in File Explorer (Windows) / Finder (macOS)."""
    from .sysutil import reveal
    reveal(path)


def open_path(path):
    from . import sysutil
    sysutil.open_path(path)


# --------------------------------------------------------------------------
# Image view
# --------------------------------------------------------------------------
class NavViewBox(pg.ViewBox):
    """Overview: click = set crop centre, drag inside the crop = move it, otherwise drag =
    pan, mouse wheel = Z, Ctrl + wheel = zoom."""
    sigZStep = Signal(int)
    sigTStep = Signal(int)                  # Shift + wheel: time point
    sigRoi = Signal(float, float)
    sigReset = Signal()
    sigMenu = Signal(QtCore.QPoint)         # right-click (global position): copy menu

    def __init__(self, roi_hit):
        super().__init__(enableMenu=False)
        self.roi_hit = roi_hit
        self._drag = None
        self._wheel_acc = 0

    def wheelEvent(self, ev, axis=None):
        if ev.modifiers() & Qt.ControlModifier:
            super().wheelEvent(ev, axis)
            return
        ev.accept()
        self._wheel_acc += ev.delta()
        steps = int(self._wheel_acc / 120)
        if steps:
            self._wheel_acc -= steps * 120
            if ev.modifiers() & Qt.ShiftModifier:
                self.sigTStep.emit(steps)
            else:
                self.sigZStep.emit(steps)

    def mouseClickEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            ev.accept()
            if ev.double():
                self.sigReset.emit()
                return
            p = self.mapSceneToView(ev.scenePos())
            self.sigRoi.emit(p.x(), p.y())
        elif ev.button() == Qt.RightButton:
            ev.accept()
            self.sigMenu.emit(ev.screenPos().toPoint())
        else:
            ev.ignore()

    def mouseDragEvent(self, ev, axis=None):
        b = ev.button()
        if b not in (Qt.LeftButton, Qt.RightButton, Qt.MiddleButton):
            ev.ignore()
            return
        ev.accept()
        if ev.isStart():
            p = self.mapSceneToView(ev.buttonDownScenePos())
            self._drag = "roi" if (b == Qt.LeftButton and self.roi_hit(p.x(), p.y())) else "pan"
        if self._drag == "roi":
            p = self.mapSceneToView(ev.scenePos())
            self.sigRoi.emit(p.x(), p.y())
        else:
            dif = (ev.pos() - ev.lastPos()) * -1
            tr = pg.functions.invertQTransform(self.childGroup.transform())
            d = tr.map(dif) - tr.map(QtCore.QPointF(0, 0))
            if hasattr(self, "_resetTarget"):
                self._resetTarget()
            self.translateBy(x=d.x(), y=d.y())
            self.sigRangeChangedManually.emit(self.state["mouseEnabled"])
        if ev.isFinish():
            self._drag = None


class PreviewWidget(QtWidgets.QWidget):
    """Shows the PDF row exactly as it will appear in the PDF (white background).
    Clicking a panel emits panelClicked(k). With an annotation tool, drawing on a panel adds
    an annotation (arrow, box, text ...) to the image; without a tool, annotations can be
    selected, moved (drag), changed (right-click) and deleted (Del)."""
    panelClicked = Signal(int)
    panelMenu = Signal(int, QtCore.QPoint)      # right-click on a panel (global position)
    annotsChanged = Signal(object, str)         # new list, what was done (for undo)
    zoomPicked = Signal(float, float, object)   # zoom region: centre (image px), side px|None
    toolChanged = Signal(object)                # tool switched off here (Esc / after Text)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rects = []
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self.setToolTip("Click a panel to show it large at full resolution\n"
                        "Right-click: copy the panel (or the whole row) to the clipboard")
        self.setMinimumHeight(140)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self.panels, self.imgs, self.tcols = [], [], []
        self.px_eff, self.sb, self.sb_all, self.caption = 1.0, {}, False, ""
        self.n_expected = 1
        self.placeholder = "Rendering preview …"
        # annotations of the shown image (image pixel coordinates, see annotate.py)
        self.annots, self.box, self.kinds, self.roi = [], None, [], None
        self.tool = None                        # None or an annotation type
        self.style = {"color": "white", "size": 1.0, "on": "all", "dash": False}
        self.selected = None
        self._draft = None                      # annotation being drawn
        self._move = None                       # (index, start image point, original)
        # zoom panel (last panel): its region in image pixels and the frames it draws
        self.n_main, self.zbox, self.zpx, self.zoom_extra = 0, None, None, []
        self._zmove = None

    def _box(self, k):
        return self.zbox if (k is not None and k >= self.n_main and self.zbox) else self.box

    def set_zoom_extra(self, extra):
        self.zoom_extra = list(extra or [])
        self.update()

    def clear(self, text="Rendering preview …"):
        self.panels, self.imgs, self.tcols, self._rects = [], [], [], []
        self.placeholder = text
        self.update()

    # ---- annotations
    def set_annots(self, annots, box=None, kinds=None, roi=None, keep_selection=False):
        self.annots = [dict(a) for a in (annots or [])]
        if box is not None:
            self.box = tuple(box)
        if kinds is not None:
            self.kinds = list(kinds)
        self.roi = roi
        if not keep_selection or self.selected is not None and self.selected >= len(self.annots):
            self.selected = None
        self._draft = self._move = None
        self.update()

    def set_tool(self, tool):
        self.tool = tool
        self._draft = None
        if tool:
            self.selected = None
        self.setCursor(Qt.CrossCursor if tool else Qt.ArrowCursor)
        self.update()

    def _panel_geom(self, k):
        """(ox, oy, s, iw, ih) of panel k on the widget."""
        r = self._rects[k]
        ih, iw = self.panels[k][1].shape[:2]
        s = r.width() / max(ih, iw)
        return r.x() + (r.width() - iw * s) / 2, r.y() + (r.height() - ih * s) / 2, s, iw, ih

    def _at(self, pos):
        """(panel index, point in panel pixels, point in image pixels) at a widget position."""
        for k, r in enumerate(self._rects):
            if r.contains(pos) and k < len(self.panels):
                ox, oy, s, iw, ih = self._panel_geom(k)
                pp = ((pos.x() - ox) / s, (pos.y() - oy) / s)
                ip = AN.to_image(pp, self._box(k), iw, ih) if self.box else None
                return k, pp, ip
        return None, None, None

    def _kind(self, k):
        return self.kinds[k] if k is not None and k < len(self.kinds) else "comp"

    def _hit(self, pos):
        k, pp, _ip = self._at(pos)
        if k is None or not self.box:
            return None, k
        ox, oy, s, iw, ih = self._panel_geom(k)
        i = AN.hit(self.annots, pp, self._box(k), iw, ih, self._kind(k), self.roi, tol=6.0 / s)
        return i, k

    def _emit(self, what):
        self.annotsChanged.emit([dict(a) for a in self.annots], what)
        self.update()

    def _new_annot(self, t, k, ip):
        on = self.style.get("on", "all")
        if on == "panel":
            on = self._kind(k)
        return {"type": t, "pts": [[ip[0], ip[1]], [ip[0], ip[1]]], "color": self.style["color"],
                "size": float(self.style["size"]), "dash": bool(self.style.get("dash")),
                "on": on, "text": "", "roi": dict(self.roi) if self.roi else None,
                "only_roi": False}

    def _ask_text(self, old=""):
        txt, ok = QtWidgets.QInputDialog.getText(self, "Annotation text",
                                                 "Text (e.g. *, #, a label):", text=old)
        return txt.strip() if ok else None

    def mousePressEvent(self, ev):
        pos = ev.position()
        if ev.button() == Qt.LeftButton and self.tool and self.box:
            k, _pp, ip = self._at(pos)
            if k is None:
                return
            if self.tool == "text":
                txt = self._ask_text()
                if txt:
                    a = self._new_annot("text", k, ip)
                    a["pts"] = [[ip[0], ip[1]]]
                    a["text"] = txt
                    self.annots.append(a)
                    self.selected = len(self.annots) - 1
                    self._emit("add text")
                return
            if self.tool == "zoom" and k >= self.n_main:
                return                            # the zoom region is chosen on the others
            self._draft = (k, self._new_annot("zoomsel" if self.tool == "zoom" else self.tool,
                                              k, ip))
            self.update()
            return
        if ev.button() == Qt.LeftButton:
            i, k = self._hit(pos)
            if i is None and self._zoom_hit(pos):
                _k, _pp, ip = self._at(pos)
                z = self.zbox
                self._zmove = (ip, ((z[0] + z[1]) / 2, (z[2] + z[3]) / 2), _k, None)
                return
            if i is not None:
                self.selected = i
                _k, _pp, ip = self._at(pos)
                self._move = (i, ip, dict(self.annots[i]), False)
                self.update()
                return
            if self.selected is not None:
                self.selected = None
                self.update()
        if ev.button() == Qt.RightButton:
            i, k = self._hit(pos)
            if i is not None:
                self.selected = i
                self.update()
                self._annot_menu(i, k, ev.globalPosition().toPoint())
                return
        if ev.button() in (Qt.LeftButton, Qt.RightButton):
            for k, r in enumerate(self._rects):
                if r.contains(pos):
                    if ev.button() == Qt.LeftButton:
                        self.panelClicked.emit(k)
                    else:
                        self.panelMenu.emit(k, ev.globalPosition().toPoint())
                    return
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        pos = ev.position()
        if self._draft is not None:
            k, a = self._draft
            ox, oy, s, iw, ih = self._panel_geom(k)
            pp = ((pos.x() - ox) / s, (pos.y() - oy) / s)
            ip = AN.to_image(pp, self._box(k), iw, ih)
            if a["type"] == "zoomsel":           # the zoom region is a square
                x0, y0 = a["pts"][0]
                d = max(abs(ip[0] - x0), abs(ip[1] - y0))
                ip = (x0 + math.copysign(d, ip[0] - x0), y0 + math.copysign(d, ip[1] - y0))
            a["pts"][1] = [ip[0], ip[1]]
            self.update()
            return
        if self._zmove is not None:
            start, _orig, k0 = self._zmove[:3]
            _k, _pp, ip = self._at(pos)
            if ip is not None:
                dx, dy = ip[0] - start[0], ip[1] - start[1]
                self._zmove = (start, _orig, k0, (dx, dy))
                self.update()
            return
        if self._move is not None:
            i, start, orig, _ = self._move
            _k, _pp, ip = self._at(pos)
            if ip is not None and start is not None:
                self.annots[i] = AN.moved(orig, ip[0] - start[0], ip[1] - start[1])
                self._move = (i, start, orig, True)
                self.update()
            return
        if self.tool:
            self.setCursor(Qt.CrossCursor)
            return
        i, _k = self._hit(pos)
        hit = i is not None or any(r.contains(pos) for r in self._rects)
        self.setCursor(Qt.SizeAllCursor if i is not None or self._zoom_hit(pos) else
                       Qt.PointingHandCursor if hit else Qt.ArrowCursor)

    def mouseReleaseEvent(self, ev):
        if self._draft is not None:
            k, a = self._draft
            self._draft = None
            ox, oy, s, iw, ih = self._panel_geom(k)
            bx = self._box(k)
            p0 = AN.to_panel(a["pts"][0], bx, iw, ih)
            p1 = AN.to_panel(a["pts"][1], bx, iw, ih)
            if a["type"] == "zoomsel":
                (x0, y0), (x1, y1) = a["pts"]
                if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) * s < 6:
                    self.zoomPicked.emit(float(x0), float(y0), None)
                else:
                    self.zoomPicked.emit(float((x0 + x1) / 2), float((y0 + y1) / 2),
                                         float(max(abs(x1 - x0), abs(y1 - y0))))
                self.update()
                return
            if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) * s < 6:     # a click, no drag
                side = max(iw, ih)
                x, y = p0
                if a["type"] == "line":
                    self.update()
                    return
                if a["type"] in ("arrow", "head"):
                    d = side * (0.16 if a["type"] == "arrow" else 0.1)
                    tail = AN.to_image((x - d, y - d), bx, iw, ih)
                    a["pts"] = [[tail[0], tail[1]], a["pts"][0]]
                else:
                    d = side * 0.08
                    c0 = AN.to_image((x - d, y - d), bx, iw, ih)
                    c1 = AN.to_image((x + d, y + d), bx, iw, ih)
                    a["pts"] = [[c0[0], c0[1]], [c1[0], c1[1]]]
            self.annots.append(a)
            self.selected = len(self.annots) - 1
            self._emit(f"add {AN.TYPE_NAME.get(a['type'], 'annotation').lower()}")
            return
        if self._move is not None:
            i, _start, orig, did = self._move
            self._move = None
            if did:
                self._emit("move annotation")
            return
        if self._zmove is not None:
            start, (cx, cy), k0, d = self._zmove
            self._zmove = None
            if d is not None and math.hypot(*d) > 0.5:
                self.zoomPicked.emit(float(cx + d[0]), float(cy + d[1]), None)
            else:
                self.panelClicked.emit(k0)          # a click: as before (large view)
            self.update()
            return
        super().mouseReleaseEvent(ev)

    def mouseDoubleClickEvent(self, ev):
        i, _k = self._hit(ev.position())
        if i is not None and self.annots[i].get("type") == "text":
            txt = self._ask_text(self.annots[i].get("text", ""))
            if txt:
                self.annots[i] = dict(self.annots[i], text=txt)
                self._emit("edit text")
            return
        super().mouseDoubleClickEvent(ev)

    def event(self, ev):
        # Del / Esc belong to the selected annotation, not to the window shortcuts
        if ev.type() == QtCore.QEvent.ShortcutOverride and (
                ev.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.selected is not None
                or ev.key() == Qt.Key_Escape and (self.tool or self.selected is not None)):
            ev.accept()
            return True
        return super().event(ev)

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.selected is not None:
            self.delete_selected()
            return
        if ev.key() == Qt.Key_Escape and (self.tool or self.selected is not None):
            self.selected = None
            if self.tool:
                self.set_tool(None)
                self.toolChanged.emit(None)
            self.update()
            return
        super().keyPressEvent(ev)

    def _zoom_hit(self, pos):
        """Inside the frame of the zoom region (a panel that shows the frame)?"""
        if not self.zbox or not self.zoom_extra:
            return False
        k, pp, ip = self._at(pos)
        if k is None or k >= self.n_main or ip is None:
            return False
        frame = next((a for a in self.zoom_extra if a.get("type") == "rect"), None)
        if frame is None or not AN.visible(frame, self._kind(k), self.roi):
            return False
        x0, x1, y0, y1 = self.zbox
        return x0 <= ip[0] <= x1 and y0 <= ip[1] <= y1

    def delete_selected(self):
        if self.selected is None or self.selected >= len(self.annots):
            return False
        del self.annots[self.selected]
        self.selected = None
        self._emit("delete annotation")
        return True

    def _annot_menu(self, i, k, gpos):
        a = self.annots[i]
        m = QtWidgets.QMenu(self)
        m.setToolTipsVisible(True)
        mc = m.addMenu("Colour")
        for name, rgb in AN.COLORS:
            act = mc.addAction(_swatch(rgb), name.capitalize())
            act.setCheckable(True)
            act.setChecked(a.get("color") == name)
            act.triggered.connect(lambda _=False, n=name: self._set(i, "color", n))
        ms = m.addMenu("Size")
        for name, f in AN.SIZES:
            act = ms.addAction(name)
            act.setCheckable(True)
            act.setChecked(abs(float(a.get("size", 1)) - f) < 1e-6)
            act.triggered.connect(lambda _=False, f=f: self._set(i, "size", f))
        mo = m.addMenu("Show on")
        kind = self._kind(k)
        name = "the merge" if kind == "comp" else f"channel {self._kind_name(k)}"
        for label, val in (("All panels", "all"), ("Merge only", "merge"),
                           (f"Only this panel ({name})", kind)):
            act = mo.addAction(label)
            act.setCheckable(True)
            act.setChecked(a.get("on", "all") == val)
            act.triggered.connect(lambda _=False, v=val: self._set(i, "on", v))
        if a.get("type") != "text" and a.get("type") != "head":
            act = m.addAction("Dashed")
            act.setCheckable(True)
            act.setChecked(bool(a.get("dash")))
            act.triggered.connect(lambda on: self._set(i, "dash", bool(on)))
        act = m.addAction("Only in panels with this crop")
        act.setCheckable(True)
        act.setChecked(bool(a.get("only_roi")))
        act.setToolTip("Off: every panel of this image shows it (e.g. also an overview).\n"
                       "On: only panels with the crop it was drawn in.")
        act.triggered.connect(lambda on: self._set_only_roi(i, on))
        if a.get("type") == "text":
            m.addAction("Edit text …", lambda: self._edit_text(i))
        if a.get("type") in ("arrow", "head"):
            m.addAction("Reverse direction", lambda: self._reverse(i))
        m.addSeparator()
        m.addAction("Delete  (Del)", self.delete_selected)
        m.exec(gpos)

    def _kind_name(self, k):
        kind = self._kind(k)
        if kind == "comp":
            return "Merge"
        return self.panels[k][0] if k < len(self.panels) else str(kind)

    def _set(self, i, key, val):
        if i < len(self.annots):
            self.annots[i] = dict(self.annots[i], **{key: val})
            self._emit(f"annotation {key}")

    def _set_only_roi(self, i, on):
        if i < len(self.annots):
            a = dict(self.annots[i], only_roi=bool(on))
            if on and not a.get("roi"):
                a["roi"] = dict(self.roi) if self.roi else None
            self.annots[i] = a
            self._emit("annotation crop")

    def _edit_text(self, i):
        txt = self._ask_text(self.annots[i].get("text", ""))
        if txt:
            self._set(i, "text", txt)

    def _reverse(self, i):
        a = self.annots[i]
        self.annots[i] = dict(a, pts=list(reversed(a["pts"])))
        self._emit("reverse arrow")

    def set_data(self, panels, px_eff, sb, sb_all, caption, tcols=None, zoom=None):
        """zoom: (title, RGB, px_eff, box) of the zoom panel (shown last) or None."""
        panels = list(panels)
        self.n_main = len(panels)
        self.zbox = self.zpx = None
        if zoom is not None:
            panels.append((zoom[0], zoom[1]))
            self.zpx, self.zbox = zoom[2], tuple(zoom[3])
        self.panels = panels
        self.tcols = tcols or [None] * len(panels)
        self.imgs = []
        for _, rgb in panels:
            rgb = np.ascontiguousarray(rgb)
            h, w = rgb.shape[:2]
            self.imgs.append(QtGui.QImage(rgb.data, w, h, rgb.strides[0],
                                          QtGui.QImage.Format_RGB888).copy())
        self.px_eff, self.sb, self.sb_all, self.caption = px_eff, sb, sb_all, caption
        self.update()

    def _layout(self, n):
        fm = QtGui.QFontMetrics(self.font())
        margin, gap = 10, 5
        cap_h, title_h = fm.height() + 6, fm.height() + 3
        side = min((self.width() - 2 * margin - (n - 1) * gap) / n,
                   self.height() - 2 * margin - cap_h - title_h)
        return max(side, 10), margin, gap, cap_h, title_h

    def panel_px(self):
        side = self._layout(max(self.n_expected, 1))[0]
        return int(min(PREVIEW_MAX_PX, side * self.devicePixelRatioF()))

    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor(252, 252, 252))
        n = len(self.imgs)
        if not n:
            p.setPen(QtGui.QColor(120, 120, 120))
            p.drawText(self.rect(), Qt.AlignCenter, self.placeholder)
            return
        side, margin, gap, cap_h, title_h = self._layout(n)
        total = n * side + (n - 1) * gap
        xs = (self.width() - total) / 2
        y_top = margin
        fm = QtGui.QFontMetrics(self.font())
        p.setPen(QtGui.QColor(30, 30, 30))
        cap = fm.elidedText(self.caption, Qt.ElideRight, int(total))
        p.drawText(QtCore.QRectF(xs, y_top, total, cap_h), Qt.AlignLeft | Qt.AlignVCenter, cap)
        y_img = y_top + cap_h + title_h
        self._rects = [QtCore.QRectF(xs + k * (side + gap), y_img, side, side) for k in range(n)]
        for k, ((title, rgb), img) in enumerate(zip(self.panels, self.imgs)):
            x = xs + k * (side + gap)
            tc = self.tcols[k] if k < len(self.tcols) else None
            tf = QtGui.QFont(self.font())
            tf.setBold(tc is not None)
            p.setFont(tf)
            p.setPen(qcolor(tc) if tc is not None else QtGui.QColor(30, 30, 30))
            p.drawText(QtCore.QRectF(x, y_top + cap_h, side, title_h),
                       Qt.AlignHCenter | Qt.AlignBottom,
                       QtGui.QFontMetrics(tf).elidedText(title, Qt.ElideRight, int(side)))
            p.setFont(self.font())
            ih, iw = rgb.shape[:2]
            s = side / max(ih, iw)
            ox, oy = x + (side - iw * s) / 2, y_img + (side - ih * s) / 2
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, s < 1)
            p.drawImage(QtCore.QRectF(ox, oy, iw * s, ih * s), img)
            if k >= self.n_main and self.zpx:              # zoom panel: own scale bar
                from .core import zoom_scalebar
                zsb = zoom_scalebar(self.sb, iw * self.zpx)
                g = scalebar_geom(iw, ih, self.zpx, zsb) if zsb else None
                if g is not None:
                    self._draw_sb(p, g, ox, oy, s, side, zsb)
            elif self.sb_all or k == self.n_main - 1:
                g = scalebar_geom(iw, ih, self.px_eff, self.sb)
                if g is not None:
                    self._draw_sb(p, g, ox, oy, s, side)
            if self.box is not None:
                rect = QtCore.QRectF(ox, oy, iw * s, ih * s)
                bx = self._box(k)
                extra = self.zoom_extra
                if self._zmove is not None and self._zmove[3] is not None:
                    dx, dy = self._zmove[3]
                    extra = [AN.moved(a, dx, dy) if a.get("type") == "rect" else a
                             for a in extra]
                AN.draw_qt(p, self.annots + extra, bx, iw, ih, self._kind(k), ox, oy, s,
                           self.roi, self.selected, clip=rect)
                if self._draft is not None:
                    d = self._draft[1]
                    if d["type"] == "zoomsel":
                        d = dict(d, type="rect", dash=True, on="all")
                    AN.draw_qt(p, [d], bx, iw, ih, self._kind(k), ox, oy, s, self.roi,
                               clip=rect)

    def _draw_sb(self, p, g, ox, oy, s, side, sb=None):
        sb = sb or self.sb
        x0, x1, yb, ty, below = g
        col = QtGui.QColor(255, 255, 255) if sb.get("color", "white") == "white" \
            else QtGui.QColor(0, 0, 0)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        pen = QtGui.QPen(col, max(1.5, side * 0.0146))
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        p.drawLine(QtCore.QPointF(ox + x0 * s, oy + yb * s), QtCore.QPointF(ox + x1 * s, oy + yb * s))
        f = QtGui.QFont(self.font())
        f.setPixelSize(max(8, int(side * 0.051)))
        p.setFont(f)
        txt = f"{sb['um']:g} µm"
        th = QtGui.QFontMetrics(f).height()
        cx, w = ox + (x0 + x1) / 2 * s, 200
        y = oy + ty * s
        rect = QtCore.QRectF(cx - w / 2, y if below else y - th, w, th)
        p.drawText(rect, Qt.AlignHCenter | (Qt.AlignTop if below else Qt.AlignBottom), txt)
        p.setFont(self.font())


class CurrentStack(QtWidgets.QStackedWidget):
    """Stacked widget whose size limits come from the visible page only (a plain
    QStackedWidget is as wide as its widest page, even if that page is hidden)."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.currentChanged.connect(lambda *_: self.updateGeometry())

    def sizeHint(self):
        w = self.currentWidget()
        return w.sizeHint() if w is not None else super().sizeHint()

    def minimumSizeHint(self):
        w = self.currentWidget()
        return w.minimumSizeHint() if w is not None else super().minimumSizeHint()


class CompactToolButton(QtWidgets.QToolButton):
    """Tool button with icon and text; inside a CompactRow it shows only its icon when the
    row is too narrow for all texts (a small screen) instead of widening the window."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.compact = False
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)

    def full_width(self):
        if self.compact:
            self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            w = super().sizeHint().width()
            self.setToolButtonStyle(Qt.ToolButtonIconOnly)
            return w
        return super().sizeHint().width()

    def set_compact(self, on):
        if on != self.compact:
            self.compact = on
            self.setToolButtonStyle(Qt.ToolButtonIconOnly if on else
                                    Qt.ToolButtonTextBesideIcon)
            self.updateGeometry()


class CompactRow(QtWidgets.QWidget):
    """A row of controls: CompactToolButtons lose their text when the row is too narrow."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.row = QtWidgets.QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self._busy = False

    def _items(self):
        return [self.row.itemAt(i).widget() for i in range(self.row.count())
                if self.row.itemAt(i).widget() is not None]

    def minimumSizeHint(self):
        h = super().minimumSizeHint().height()
        w = 0
        for wd in self._items():
            if not wd.isVisibleTo(self):
                continue
            if isinstance(wd, CompactToolButton):
                w += wd.iconSize().width() + 14
            else:
                w += wd.minimumSizeHint().width()
            w += self.row.spacing()
        return QtCore.QSize(w, h)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self._busy:
            return
        self._busy = True
        try:
            need = 0
            for wd in self._items():
                if wd.isVisibleTo(self):
                    need += (wd.full_width() if isinstance(wd, CompactToolButton)
                             else wd.sizeHint().width()) + self.row.spacing()
            compact = self.width() < need
            for wd in self._items():
                if isinstance(wd, CompactToolButton):
                    wd.set_compact(compact)
        finally:
            self._busy = False


def _swatch(rgb, n=14):
    pm = QtGui.QPixmap(n, n)
    pm.fill(QtGui.QColor(int(rgb[0] * 255), int(rgb[1] * 255), int(rgb[2] * 255)))
    p = QtGui.QPainter(pm)
    p.setPen(QtGui.QColor(90, 90, 90))
    p.drawRect(0, 0, n - 1, n - 1)
    p.end()
    return QtGui.QIcon(pm)


# --------------------------------------------------------------------------
# Channel controls
# --------------------------------------------------------------------------
class RangeSlider(QtWidgets.QWidget):
    """One slider with two handles (min / max). Drag a handle to move it, drag the bar
    between them to move both. Ignores the mouse wheel."""
    changed = Signal(float, float)          # fractions 0..1

    def __init__(self, color=(1, 1, 1), parent=None):
        super().__init__(parent)
        self.lo, self.hi = 0.0, 1.0
        self.color = QtGui.QColor(255, 255, 255)
        self._drag, self._grab = None, 0.0
        self.setFixedHeight(18)
        self.setMinimumWidth(60)
        self.setCursor(Qt.SizeHorCursor)
        self.setToolTip("Drag min / max  ·  drag the bar to move both")
        self.set_color(color)

    def set_color(self, col):
        c = qcolor(col)
        if min(col) > 0.9:
            c = QtGui.QColor(200, 200, 200)
        self.color = c
        self.update()

    def set_values(self, lo, hi):
        self.lo, self.hi = float(np.clip(lo, 0, 1)), float(np.clip(hi, 0, 1))
        self.update()

    def _x(self, v):
        return 6 + v * (self.width() - 12)

    def _v(self, x):
        return float(np.clip((x - 6) / max(self.width() - 12, 1), 0, 1))

    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        cy = self.height() / 2
        p.setPen(Qt.NoPen)
        p.setBrush(QtGui.QColor(70, 72, 78))
        p.drawRoundedRect(QtCore.QRectF(6, cy - 2, self.width() - 12, 4), 2, 2)
        x0, x1 = self._x(self.lo), self._x(self.hi)
        g = QtGui.QLinearGradient(x0, 0, x1, 0)
        g.setColorAt(0, QtGui.QColor(0, 0, 0))
        g.setColorAt(1, self.color)
        p.setBrush(g)
        p.drawRoundedRect(QtCore.QRectF(x0, cy - 3, max(x1 - x0, 1), 6), 3, 3)
        for x in (x0, x1):
            p.setBrush(QtGui.QColor(235, 235, 235))
            p.setPen(QtGui.QPen(QtGui.QColor(30, 30, 30), 1))
            p.drawRoundedRect(QtCore.QRectF(x - 4, cy - 7, 8, 14), 2, 2)

    def mousePressEvent(self, ev):
        x = ev.position().x()
        x0, x1 = self._x(self.lo), self._x(self.hi)
        if abs(x - x0) <= 7 and abs(x - x0) <= abs(x - x1):
            self._drag = "lo"
        elif abs(x - x1) <= 7:
            self._drag = "hi"
        elif x0 < x < x1:
            self._drag, self._grab = "both", self._v(x) - self.lo
        else:                                   # click outside: move nearest handle there
            self._drag = "lo" if abs(x - x0) < abs(x - x1) else "hi"
            self.mouseMoveEvent(ev)

    def mouseMoveEvent(self, ev):
        if not self._drag:
            return
        v, eps = self._v(ev.position().x()), 0.002
        if self._drag == "lo":
            self.lo = min(v, self.hi - eps)
        elif self._drag == "hi":
            self.hi = max(v, self.lo + eps)
        else:
            w = self.hi - self.lo
            self.lo = float(np.clip(v - self._grab, 0, 1 - w))
            self.hi = self.lo + w
        self.update()
        self.changed.emit(self.lo, self.hi)

    def mouseReleaseEvent(self, ev):
        self._drag = None

    def wheelEvent(self, ev):
        ev.ignore()                              # never change values with the wheel


def channel_grid(parent):
    """Shared column grid for channel rows and their header."""
    g = QtWidgets.QGridLayout(parent)
    g.setContentsMargins(0, 1, 0, 1)
    g.setHorizontalSpacing(4)
    g.setVerticalSpacing(0)
    for col, w in ((0, 42), (2, 38), (3, 38), (4, 50), (5, 50), (6, 30)):
        g.setColumnMinimumWidth(col, w)
    g.setColumnStretch(1, 1)
    return g


AUTO_TIP = ("Auto contrast may change this channel.\nOff = excluded from auto contrast: the "
            "range you set stays (in Figure, Classify and Analyze)")


class ChannelHeader(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        g = channel_grid(self)
        g.setContentsMargins(0, 0, 0, 0)
        for col, text, tip, al in (
                (1, "Channel", "", Qt.AlignLeft),
                (2, "Single", "Show the channel as its own panel", Qt.AlignCenter),
                (3, "Merge", "Use the channel in the merge", Qt.AlignCenter),
                (4, "Min", "", Qt.AlignRight), (5, "Max", "", Qt.AlignRight),
                (6, "Auto", "Auto contrast may change this channel.\nOff = excluded: the range "
                            "you set stays, whatever Auto does", Qt.AlignCenter)):
            lab = QtWidgets.QLabel(text)
            lab.setObjectName("colhead")
            lab.setToolTip(tip)
            g.addWidget(lab, 0, col, al)


class ChannelControl(QtWidgets.QWidget):
    """Two compact rows:  [color] [name] [single] [merge] [min] [max]
                          [=====o--------o=====]"""
    contrast = Signal(int)
    color = Signal(int, int)
    comp = Signal(int, bool)
    single = Signal(int, bool)
    name = Signal(int, str)
    auto = Signal(int, bool)

    def __init__(self, c, base_name, parent=None):
        super().__init__(parent)
        self.c, self.lim = c, 1.0
        self.lo, self.hi = 0.0, 1.0
        g = channel_grid(self)
        self.cb_color = QtWidgets.QComboBox()
        self.cb_color.setToolTip("Channel color")
        for nm, col in COLOR_CYCLE:
            self.cb_color.addItem(swatch_icon(col, 12), "", nm)
            self.cb_color.setItemData(self.cb_color.count() - 1, nm, Qt.ToolTipRole)
        self.cb_color.setFixedWidth(42)
        self.cb_color.currentIndexChanged.connect(lambda i: self.color.emit(self.c, i))
        self.ed_name = QtWidgets.QLineEdit()
        self.ed_name.setPlaceholderText(base_name)
        self.ed_name.setToolTip(f"Channel name in preview and PDF (original: {base_name})")
        self.ed_name.setMinimumWidth(40)
        self.ed_name.editingFinished.connect(lambda: self.name.emit(self.c, self.ed_name.text()))
        self.ck_comp = QtWidgets.QCheckBox()
        self.ck_comp.setToolTip("Use in the merge")
        self.ck_comp.toggled.connect(lambda v: self.comp.emit(self.c, v))
        self.ck_single = QtWidgets.QCheckBox()
        self.ck_single.setToolTip("Show as its own panel\n(off = merge only, e.g. for DAPI)")
        self.ck_single.toggled.connect(lambda v: self.single.emit(self.c, v))
        self.sp = {}
        for key, tip in (("lo", "Minimum (black)"), ("hi", "Maximum (full color)")):
            sp = QtWidgets.QDoubleSpinBox()
            sp.setRange(0, 1e9)
            sp.setDecimals(0)
            sp.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
            sp.setKeyboardTracking(False)
            sp.setFixedWidth(50)
            sp.setAlignment(Qt.AlignRight)
            sp.setToolTip(tip)
            sp.valueChanged.connect(lambda v, k=key: self._from_spin(k, v))
            self.sp[key] = sp
        self.slider = RangeSlider()
        self.slider.changed.connect(self._from_slider)
        self.ck_auto = QtWidgets.QCheckBox()
        self.ck_auto.setChecked(True)
        self.ck_auto.setToolTip(AUTO_TIP)
        self.ck_auto.toggled.connect(lambda v: self.auto.emit(self.c, v))
        g.addWidget(self.ck_auto, 0, 6, Qt.AlignCenter)
        g.addWidget(self.cb_color, 0, 0)
        g.addWidget(self.ed_name, 0, 1)
        g.addWidget(self.ck_single, 0, 2, Qt.AlignCenter)
        g.addWidget(self.ck_comp, 0, 3, Qt.AlignCenter)
        g.addWidget(self.sp["lo"], 0, 4)
        g.addWidget(self.sp["hi"], 0, 5)
        g.addWidget(self.slider, 1, 0, 1, 6)

    def _quiet(self, fn):
        ws = list(self.sp.values()) + [self.cb_color, self.ck_comp, self.ck_single, self.ed_name,
                                       self.ck_auto]
        for w in ws:
            w.blockSignals(True)
        try:
            fn()
        finally:
            for w in ws:
                w.blockSignals(False)

    def _push(self):
        self.slider.set_values(min(self.lo, self.lim) / self.lim, min(self.hi, self.lim) / self.lim)
        self.sp["lo"].setValue(self.lo)
        self.sp["hi"].setValue(self.hi)

    def set_limits(self, lim):
        self.lim = max(float(lim), 1e-6)
        dec = 0 if self.lim >= 100 else 3
        self._quiet(lambda: [sp.setDecimals(dec) for sp in self.sp.values()])
        self._quiet(self._push)

    def set_values(self, lo, hi):
        self.lo, self.hi = float(lo), float(hi)
        if self.hi > self.lim:
            self.lim = self.hi * 1.1
        self._quiet(self._push)

    def _from_slider(self, flo, fhi):
        self.lo, self.hi = flo * self.lim, fhi * self.lim
        self._quiet(lambda: (self.sp["lo"].setValue(self.lo), self.sp["hi"].setValue(self.hi)))
        self.contrast.emit(self.c)

    def _from_spin(self, key, v):
        eps = max(self.lim * 1e-4, 1e-6)
        if key == "lo":
            self.lo = min(float(v), self.hi - eps)
        else:
            self.hi = max(float(v), self.lo + eps)
        if self.hi > self.lim:
            self.lim = self.hi * 1.1
        self._quiet(self._push)
        self.contrast.emit(self.c)

    def set_auto(self, on):
        self._quiet(lambda: self.ck_auto.setChecked(bool(on)))

    def set_color(self, idx):
        self._quiet(lambda: self.cb_color.setCurrentIndex(idx))
        self.slider.set_color(COLOR_CYCLE[idx][1])

    def set_comp(self, on):
        self._quiet(lambda: self.ck_comp.setChecked(bool(on)))

    def set_single(self, on):
        self._quiet(lambda: self.ck_single.setChecked(bool(on)))

    def set_name(self, custom, placeholder, tip=None):
        self.ed_name.setPlaceholderText(placeholder)
        self.ed_name.setToolTip(tip or f"Channel name in preview and PDF (original: {placeholder})")
        self._quiet(lambda: self.ed_name.setText(custom))


class WheelGuard(QtCore.QObject):
    """The mouse wheel over sliders, number fields and drop-downs in the settings panel
    never changes values; it scrolls the panel instead. Number fields and drop-downs only
    react to the wheel after they were clicked; sliders never."""

    def __init__(self, scroll_area, parent=None):
        super().__init__(parent)
        self.scroll = scroll_area

    def eventFilter(self, obj, ev):
        if ev.type() == QtCore.QEvent.Wheel:
            if isinstance(obj, QtWidgets.QAbstractSlider) or not obj.hasFocus():
                QtWidgets.QApplication.sendEvent(self.scroll.verticalScrollBar(), ev)
                return True
        return False

    def protect(self, root):
        for w in root.findChildren(QtWidgets.QWidget):
            if isinstance(w, (QtWidgets.QAbstractSlider, QtWidgets.QAbstractSpinBox,
                              QtWidgets.QComboBox)):
                if not isinstance(w, QtWidgets.QAbstractSlider):
                    w.setFocusPolicy(Qt.StrongFocus)     # the wheel must not give focus
                w.installEventFilter(self)


# --------------------------------------------------------------------------
# File explorer: project tree + folder browser
# --------------------------------------------------------------------------
class ProjectTree(QtWidgets.QTreeWidget):
    """Files of the project with their series. Multi-series files are expandable."""
    activated_series = Signal(str, int)     # path, series
    remove_requested = Signal(list)         # paths
    exclude_requested = Signal(str, int)
    reveal_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(2)
        self.setHeaderHidden(True)
        self.setRootIsDecorated(True)
        self.setIndentation(14)
        self.setUniformRowHeights(True)
        self.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.setIconSize(QtCore.QSize(16, 16))
        self.setTextElideMode(Qt.ElideMiddle)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.currentItemChanged.connect(self._on_current)
        self.itemDoubleClicked.connect(self._on_double)
        self._populating = False
        self.setToolTip("")

    @staticmethod
    def _data(it):
        return it.data(0, Qt.UserRole) if it is not None else None

    def populate(self, items, counts, excluded, current):
        """items: [(path, series)], counts: {(path, p): n panels}, current: (path, p)."""
        self._populating = True
        expanded = {self._data(self.topLevelItem(i))["path"]
                    for i in range(self.topLevelItemCount())
                    if self.topLevelItem(i).isExpanded()}
        known_before = {self._data(self.topLevelItem(i))["path"]
                        for i in range(self.topLevelItemCount())}
        self.clear()
        files = OrderedDict()
        for path, p in items:
            files.setdefault(path, []).append(p)
        cur_item = None
        bold = QtGui.QFont(self.font())
        bold.setBold(True)
        green, gray = QtGui.QColor(123, 216, 143), QtGui.QColor(130, 130, 130)
        for path, series in files.items():
            name = Path(path).name
            single = len(series) == 1
            top = QtWidgets.QTreeWidgetItem([name, ""])
            top.setIcon(0, icon("file", 16))
            top.setData(0, Qt.UserRole, {"kind": "file", "path": path,
                                         "p": series[0] if single else None})
            n_file = sum(counts.get((path, p), 0) for p in series)
            tip = f"{path}\n{len(series)} series"
            if single:
                ex = (path, series[0]) in excluded
                if ex:
                    top.setText(1, "excluded")
                    top.setForeground(0, gray)
                    top.setForeground(1, gray)
                    tip += "  ·  excluded from the PDF"
                elif n_file:
                    top.setText(1, f"● {n_file}")
                    top.setForeground(1, green)
                if current == (path, series[0]):
                    cur_item = top
            else:
                top.setText(1, f"● {n_file}" if n_file else "")
                top.setForeground(1, green)
                for p in series:
                    ch = QtWidgets.QTreeWidgetItem([f"Series {p + 1}", ""])
                    ch.setIcon(0, icon("series", 16))
                    ch.setData(0, Qt.UserRole, {"kind": "series", "path": path, "p": p})
                    n = counts.get((path, p), 0)
                    if (path, p) in excluded:
                        ch.setText(1, "excluded")
                        ch.setForeground(0, gray)
                        ch.setForeground(1, gray)
                    elif n:
                        ch.setText(1, f"● {n}")
                        ch.setForeground(1, green)
                    ch.setToolTip(0, f"{name}  ·  Series {p + 1}")
                    top.addChild(ch)
                    if current == (path, p):
                        cur_item = ch
            top.setToolTip(0, tip + "\nRight-click for options  ·  Del removes the file")
            self.addTopLevelItem(top)
            if not single and (path in expanded or path not in known_before
                               or (current and current[0] == path)):
                top.setExpanded(True)
        if cur_item is not None:
            cur_item.setFont(0, bold)
            self.setCurrentItem(cur_item)
            self.scrollToItem(cur_item)
        self._populating = False

    def _on_current(self, it, prev=None):
        if self._populating or it is None:
            return
        d = self._data(it)
        if d and d["p"] is not None:
            self.activated_series.emit(d["path"], d["p"])

    def _on_double(self, it, col):
        d = self._data(it)
        if d and d["p"] is not None:
            self.activated_series.emit(d["path"], d["p"])

    def selected_paths(self):
        out = []
        for it in self.selectedItems():
            d = self._data(it)
            if d and d["path"] not in out:
                out.append(d["path"])
        return out

    def _menu(self, pos):
        it = self.itemAt(pos)
        if it is None:
            return
        if not it.isSelected():
            self.setCurrentItem(it)
        d = self._data(it)
        paths = self.selected_paths() or [d["path"]]
        m = QtWidgets.QMenu(self)
        if d["p"] is not None:
            m.addAction(icon("next", 16), "Open", lambda: self.activated_series.emit(d["path"], d["p"]))
            m.addAction(icon("exclude", 16), "Exclude / include in PDF",
                        lambda: self.exclude_requested.emit(d["path"], d["p"]))
            m.addSeparator()
        m.addAction(icon("explorer", 16), "Show in Explorer",
                    lambda: self.reveal_requested.emit(d["path"]))
        m.addAction("Copy path", lambda: QtWidgets.QApplication.clipboard().setText(
            "\n".join(paths)))
        m.addSeparator()
        txt = "Remove from project" if len(paths) == 1 else f"Remove {len(paths)} files from project"
        m.addAction(icon("remove", 16), txt, lambda: self.remove_requested.emit(paths))
        m.exec(self.viewport().mapToGlobal(pos))


class FolderBrowser(QtWidgets.QWidget):
    """A small file explorer showing folders and .nd2 files. Double-click a file to add it,
    double-click a folder to open it; files can also be dragged into the window."""
    add_requested = Signal(list)

    def __init__(self, start_dir=None, parent=None):
        super().__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.model = QtWidgets.QFileSystemModel(self)
        self.model.setRootPath("")
        self.model.setFilter(QtCore.QDir.AllDirs | QtCore.QDir.Files |
                             QtCore.QDir.NoDotAndDotDot | QtCore.QDir.Drives)
        self.model.setNameFilters(["*.nd2", "*.ND2"])
        self.model.setNameFilterDisables(False)          # hide all other files
        self.view = QtWidgets.QTreeView()
        self.view.setModel(self.model)
        for c in (1, 2, 3):
            self.view.hideColumn(c)
        self.view.setHeaderHidden(True)
        self.view.setUniformRowHeights(True)
        self.view.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.view.setDragEnabled(True)
        self.view.setDragDropMode(QtWidgets.QAbstractItemView.DragOnly)
        self.view.setTextElideMode(Qt.ElideMiddle)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu)
        self.view.doubleClicked.connect(self._double)
        self.view.setToolTip("Double-click an .nd2 file to add it  ·  "
                             "drag files into the window  ·  right-click for options")
        self.ed_path = QtWidgets.QLineEdit()
        self.ed_path.setPlaceholderText("Folder path …")
        self.ed_path.returnPressed.connect(lambda: self.set_dir(self.ed_path.text()))
        b_up = tool_button("up", "Parent folder", self.go_up)
        b_add = tool_button("open_folder", "Add all .nd2 files in this folder",
                            lambda: self.add_requested.emit([self.current_dir()]))
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(2)
        row.addWidget(b_up)
        row.addWidget(self.ed_path, 1)
        row.addWidget(b_add)
        lay.addLayout(row)
        lay.addWidget(self.view, 1)
        self.set_dir(start_dir or str(Path.home()))

    def current_dir(self):
        return self.model.filePath(self.view.rootIndex()) or ""

    def set_dir(self, path):
        path = str(path or "").strip().strip('"')
        if path and not os.path.isdir(path):
            return
        idx = self.model.index(path) if path else QtCore.QModelIndex()
        self.view.setRootIndex(idx)
        self.ed_path.setText(path)

    def go_up(self):
        cur = self.current_dir()
        if not cur:
            return
        parent = str(Path(cur).parent)
        self.set_dir("" if parent == cur else parent)

    def _double(self, idx):
        path = self.model.filePath(idx)
        if self.model.isDir(idx):
            self.set_dir(path)
        elif path.lower().endswith(".nd2"):
            self.add_requested.emit([path])

    def _menu(self, pos):
        idx = self.view.indexAt(pos)
        paths = [self.model.filePath(i) for i in self.view.selectionModel().selectedRows()]
        if idx.isValid() and self.model.filePath(idx) not in paths:
            paths = [self.model.filePath(idx)]
        if not paths:
            paths = [self.current_dir()]
        m = QtWidgets.QMenu(self)
        n_dirs = sum(os.path.isdir(p) for p in paths)
        label = "Add to project" if not n_dirs else "Add .nd2 files to project"
        m.addAction(icon("open_file", 16), label, lambda: self.add_requested.emit(paths))
        if idx.isValid() and self.model.isDir(idx):
            m.addAction("Open folder here", lambda: self.set_dir(self.model.filePath(idx)))
        m.addAction(icon("explorer", 16), f"Show in {FILE_MANAGER}",
                    lambda: show_in_explorer(paths[0]))
        m.exec(self.view.viewport().mapToGlobal(pos))
