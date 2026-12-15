"""Interactive plate map: select wells (click, drag, Ctrl, row/column headers), show sample colours
or a heat map of any well statistic."""
from __future__ import annotations

import math

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from ..incell import row_label, well_id

Qt = QtCore.Qt


_VIRIDIS = [(np.float64(0.267), np.float64(0.0049), np.float64(0.3294)), (np.float64(0.2826), np.float64(0.1409), np.float64(0.4575)), (np.float64(0.2539), np.float64(0.2653), np.float64(0.53)), (np.float64(0.2068), np.float64(0.3718), np.float64(0.5531)), (np.float64(0.1636), np.float64(0.4711), np.float64(0.5581)), (np.float64(0.1276), np.float64(0.5669), np.float64(0.5506)), (np.float64(0.1347), np.float64(0.6586), np.float64(0.5176)), (np.float64(0.2669), np.float64(0.7488), np.float64(0.4406)), (np.float64(0.4775), np.float64(0.8214), np.float64(0.3182)), (np.float64(0.7414), np.float64(0.8734), np.float64(0.1496)), (np.float64(0.9932), np.float64(0.9062), np.float64(0.1439))]


def _cmap(t):
    """viridis colour (r, g, b, 1) for t in 0..1 (no matplotlib needed)."""
    t = min(max(float(t), 0.0), 1.0) * (len(_VIRIDIS) - 1)
    i = min(int(t), len(_VIRIDIS) - 2)
    f = t - i
    a, b = _VIRIDIS[i], _VIRIDIS[i + 1]
    return tuple(a[k] + (b[k] - a[k]) * f for k in range(3)) + (1.0,)


class PlateWidget(QtWidgets.QWidget):
    selectionChanged = QtCore.Signal()
    contextRequested = QtCore.Signal(QtCore.QPoint)
    wellHovered = QtCore.Signal(str)
    wellDoubleClicked = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows, self.cols = 8, 12
        self.imaged: set[str] = set()
        self.colors: dict[str, str] = {}          # well -> fill colour
        self.labels: dict[str, str] = {}          # well -> short text inside
        self.excluded: set[str] = set()
        self.selected: set[str] = set()
        self.tooltips: dict[str, str] = {}
        self.legend: list[tuple[str, str]] = []   # (colour, text)
        self.heat = None                          # (vmin, vmax, cmap name, label)
        self._drag_from = None
        self._drag_to = None
        self._drag_mode = "replace"
        self._before = set()
        self.setMouseTracking(True)
        self.setMinimumSize(420, 300)
        self.setFocusPolicy(Qt.StrongFocus)

    # ------------------------------------------------------------------ geometry
    def _geom(self):
        legend_h = 30 if (self.legend or self.heat) else 0
        W, H = self.width(), self.height() - legend_h
        hdr = 26
        cell = min((W - hdr - 16) / self.cols, (H - hdr - 16) / self.rows)
        cell = max(cell, 8)
        x0 = (W - (hdr + cell * self.cols)) / 2 + hdr
        y0 = (H - (hdr + cell * self.rows)) / 2 + hdr
        return x0, y0, cell, hdr

    def _hit(self, pos):
        x0, y0, cell, hdr = self._geom()
        c = math.floor((pos.x() - x0) / cell)
        r = math.floor((pos.y() - y0) / cell)
        if pos.x() < x0 and pos.y() < y0 and pos.x() > x0 - hdr and pos.y() > y0 - hdr:
            return ("all", None)
        if 0 <= c < self.cols and y0 - hdr <= pos.y() < y0:
            return ("col", c + 1)
        if 0 <= r < self.rows and x0 - hdr <= pos.x() < x0:
            return ("row", r)
        if 0 <= r < self.rows and 0 <= c < self.cols:
            return ("well", (r, c + 1))
        return (None, None)

    def all_wells(self):
        return [well_id(r, c) for r in range(self.rows) for c in range(1, self.cols + 1)]

    # ------------------------------------------------------------------ painting
    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.fillRect(self.rect(), QtGui.QColor("#1c1d20"))
        x0, y0, cell, hdr = self._geom()
        f = p.font()
        f.setPointSizeF(max(7.0, min(10.0, cell / 4.2)))
        p.setFont(f)
        # plate outline
        plate = QtCore.QRectF(x0 - hdr - 6, y0 - hdr - 6, hdr + cell * self.cols + 12, hdr + cell * self.rows + 12)
        p.setPen(QtGui.QPen(QtGui.QColor("#3c3e44"), 1.2))
        p.setBrush(QtGui.QColor("#26272b"))
        p.drawRoundedRect(plate, 10, 10)
        sel_rows = {r for r in range(self.rows) if all(well_id(r, c) in self.selected for c in range(1, self.cols + 1))}
        sel_cols = {c for c in range(1, self.cols + 1) if all(well_id(r, c) in self.selected for r in range(self.rows))}
        p.setPen(QtGui.QColor("#8fa3bf"))
        for c in range(self.cols):
            rr = QtCore.QRectF(x0 + c * cell, y0 - hdr, cell, hdr)
            if c + 1 in sel_cols:
                p.setPen(QtGui.QColor("#6aa8ff"))
            p.drawText(rr, Qt.AlignCenter, str(c + 1))
            p.setPen(QtGui.QColor("#8fa3bf"))
        for r in range(self.rows):
            rr = QtCore.QRectF(x0 - hdr, y0 + r * cell, hdr, cell)
            if r in sel_rows:
                p.setPen(QtGui.QColor("#6aa8ff"))
            p.drawText(rr, Qt.AlignCenter, row_label(r))
            p.setPen(QtGui.QColor("#8fa3bf"))
        drag = self._drag_rect_wells()
        small = QtGui.QFont(f)
        small.setPointSizeF(max(6.0, min(8.5, cell / 5.5)))
        for r in range(self.rows):
            for c in range(1, self.cols + 1):
                w = well_id(r, c)
                rect = QtCore.QRectF(x0 + (c - 1) * cell + cell * 0.08, y0 + r * cell + cell * 0.08,
                                     cell * 0.84, cell * 0.84)
                imaged = w in self.imaged
                col = self.colors.get(w)
                if col:
                    qc = QtGui.QColor(col)
                    p.setBrush(qc)
                    p.setPen(QtGui.QPen(qc.darker(125), 1))
                elif imaged:
                    p.setBrush(QtGui.QColor("#3a3c42"))
                    p.setPen(QtGui.QPen(QtGui.QColor("#55585f"), 1))
                else:
                    p.setBrush(Qt.NoBrush)
                    p.setPen(QtGui.QPen(QtGui.QColor("#3c3e44"), 1, Qt.DashLine))
                p.drawEllipse(rect)
                if w in self.excluded:
                    p.setBrush(QtGui.QColor(28, 29, 32, 170))
                    p.setPen(Qt.NoPen)
                    p.drawEllipse(rect)
                    p.setPen(QtGui.QPen(QtGui.QColor("#ff6b6b"), 1.6))
                    d = cell * 0.22
                    cc = rect.center()
                    p.drawLine(cc + QtCore.QPointF(-d, -d), cc + QtCore.QPointF(d, d))
                    p.drawLine(cc + QtCore.QPointF(-d, d), cc + QtCore.QPointF(d, -d))
                lab = self.labels.get(w)
                if lab and cell > 26 and w not in self.excluded:
                    p.setFont(small)
                    qc = QtGui.QColor(col) if col else QtGui.QColor("#3a3c42")
                    lum = 0.299 * qc.red() + 0.587 * qc.green() + 0.114 * qc.blue()
                    p.setPen(QtGui.QColor("#111111" if lum > 150 else "#FFFFFF"))
                    p.drawText(rect, Qt.AlignCenter, lab)
                    p.setFont(f)
                if w in self.selected or w in drag:
                    p.setBrush(Qt.NoBrush)
                    p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 2.4))
                    p.drawEllipse(rect.adjusted(-2.5, -2.5, 2.5, 2.5))
        # drag rectangle
        if self._drag_from and self._drag_to:
            a, b = self._drag_from, self._drag_to
            p.setPen(QtGui.QPen(QtGui.QColor("#6aa8ff"), 1, Qt.DashLine))
            p.setBrush(QtGui.QColor(79, 143, 216, 40))
            p.drawRect(QtCore.QRectF(a, b).normalized())
        self._paint_legend(p)
        p.end()

    def _paint_legend(self, p):
        y = self.height() - 22
        f = p.font()
        f.setPointSizeF(8.5)
        p.setFont(f)
        if self.heat:
            vmin, vmax, cmap, label = self.heat
            W = min(260, self.width() - 160)
            x = (self.width() - W) / 2
            cm = _cmap
            for i in range(int(W)):
                rgba = cm(i / max(W - 1, 1))
                p.setPen(QtGui.QColor.fromRgbF(*rgba))
                p.drawLine(QtCore.QPointF(x + i, y), QtCore.QPointF(x + i, y + 10))
            p.setPen(QtGui.QColor("#c9ccd2"))
            from .tables import fmt
            p.drawText(QtCore.QRectF(x - 90, y - 3, 85, 16), Qt.AlignRight | Qt.AlignVCenter, fmt(vmin))
            p.drawText(QtCore.QRectF(x + W + 5, y - 3, 85, 16), Qt.AlignLeft | Qt.AlignVCenter, fmt(vmax))
            p.drawText(QtCore.QRectF(0, y - 18, self.width(), 14), Qt.AlignCenter, label)
            return
        if not self.legend:
            return
        fm = QtGui.QFontMetrics(f)
        items = [(c, t, fm.horizontalAdvance(t) + 26) for c, t in self.legend]
        total = sum(w for _, _, w in items)
        x = max(8, (self.width() - total) / 2)
        for c, t, w in items:
            if x + w > self.width():
                break
            p.setPen(Qt.NoPen)
            p.setBrush(QtGui.QColor(c))
            p.drawEllipse(QtCore.QRectF(x, y, 11, 11))
            p.setPen(QtGui.QColor("#c9ccd2"))
            p.drawText(QtCore.QRectF(x + 15, y - 3, w, 17), Qt.AlignLeft | Qt.AlignVCenter, t)
            x += w

    # ------------------------------------------------------------------ mouse
    def _drag_rect_wells(self):
        if not (self._drag_from and self._drag_to):
            return set()
        x0, y0, cell, hdr = self._geom()
        r = QtCore.QRectF(self._drag_from, self._drag_to).normalized()
        out = set()
        for rr in range(self.rows):
            for c in range(self.cols):
                cx = x0 + (c + 0.5) * cell
                cy = y0 + (rr + 0.5) * cell
                cr = QtCore.QRectF(cx - cell * 0.42, cy - cell * 0.42, cell * 0.84, cell * 0.84)
                if r.intersects(cr):
                    out.add(well_id(rr, c + 1))
        return out

    def mousePressEvent(self, ev):
        if ev.button() == Qt.RightButton:
            kind, val = self._hit(ev.position())
            if kind == "well":
                w = well_id(*val)
                if w not in self.selected:
                    self.selected = {w}
                    self.selectionChanged.emit()
                    self.update()
            self.contextRequested.emit(ev.globalPosition().toPoint())
            return
        if ev.button() != Qt.LeftButton:
            return
        mods = ev.modifiers()
        add = bool(mods & (Qt.ControlModifier | Qt.ShiftModifier))
        kind, val = self._hit(ev.position())
        if kind in ("row", "col", "all"):
            if kind == "row":
                ws = {well_id(val, c) for c in range(1, self.cols + 1)}
            elif kind == "col":
                ws = {well_id(r, val) for r in range(self.rows)}
            else:
                ws = set(self.all_wells())
            if add:
                self.selected = (self.selected - ws) if ws <= self.selected else (self.selected | ws)
            else:
                self.selected = ws
            self.selectionChanged.emit()
            self.update()
            return
        self._before = set(self.selected) if add else set()
        self._drag_mode = "toggle" if add else "replace"
        self._drag_from = ev.position()
        self._drag_to = ev.position()
        if kind == "well":
            w = well_id(*val)
            if add and w in self.selected:
                self._drag_mode = "remove"
        self.update()

    def mouseMoveEvent(self, ev):
        kind, val = self._hit(ev.position())
        if kind == "well":
            w = well_id(*val)
            self.setToolTip(self.tooltips.get(w, w))
            self.wellHovered.emit(w)
        else:
            self.setToolTip("Click a row letter / column number to select it; click the corner for all wells"
                            if kind in ("row", "col", "all") else "")
        if self._drag_from is not None:
            self._drag_to = ev.position()
            self.update()

    def mouseReleaseEvent(self, ev):
        if self._drag_from is None:
            return
        ws = self._drag_rect_wells()
        if self._drag_mode == "remove":
            self.selected = self._before - ws
        elif self._drag_mode == "toggle":
            self.selected = self._before | ws
        else:
            self.selected = ws
        self._drag_from = self._drag_to = None
        self.selectionChanged.emit()
        self.update()

    def mouseDoubleClickEvent(self, ev):
        kind, val = self._hit(ev.position())
        if kind == "well":
            self.wellDoubleClicked.emit(well_id(*val))

    def keyPressEvent(self, ev):
        if ev.matches(QtGui.QKeySequence.SelectAll):
            self.selected = set(self.all_wells())
            self.selectionChanged.emit()
            self.update()
            return
        if ev.key() == Qt.Key_Escape:
            self.selected = set()
            self.selectionChanged.emit()
            self.update()
            return
        super().keyPressEvent(ev)

    def heat_colors(self, values: dict[str, float], cmap="viridis", label="", vmin=None, vmax=None):
        v = np.array([x for x in values.values() if x is not None and np.isfinite(x)], float)
        if v.size == 0:
            self.colors, self.heat = {}, None
            return
        lo = np.nanmin(v) if vmin is None else vmin
        hi = np.nanmax(v) if vmax is None else vmax
        cm = _cmap
        out = {}
        for w, x in values.items():
            if x is None or not np.isfinite(x):
                continue
            t = 0.5 if hi == lo else (x - lo) / (hi - lo)
            r, g, b, _ = cm(min(max(t, 0), 1))
            out[w] = QtGui.QColor.fromRgbF(r, g, b).name()
        self.colors = out
        self.heat = (lo, hi, cmap, label)
