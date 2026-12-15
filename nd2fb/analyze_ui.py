"""Building blocks of the Analyze mode user interface (Imaris-like guided workflow):
channel display adjustment with histograms, analysis tiles, step-by-step pages and the
mask editor that several analyses share."""

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

from .icons import icon


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------
def hint(text):
    lab = QtWidgets.QLabel(text)
    lab.setObjectName("hint")
    lab.setWordWrap(True)
    lab.setTextFormat(Qt.RichText)
    return lab


def section(title, *extra):
    """Section heading (same look as the rest of DOMA)."""
    w = QtWidgets.QWidget()
    v = QtWidgets.QVBoxLayout(w)
    v.setContentsMargins(0, 6, 0, 2)
    v.setSpacing(3)
    h = QtWidgets.QHBoxLayout()
    h.setContentsMargins(0, 0, 0, 0)
    lab = QtWidgets.QLabel(title.upper())
    lab.setObjectName("sechead")
    h.addWidget(lab)
    h.addStretch(1)
    for x in extra:
        h.addWidget(x)
    v.addLayout(h)
    line = QtWidgets.QFrame()
    line.setObjectName("secline")
    line.setFixedHeight(1)
    v.addWidget(line)
    return w


def swatch_icon(col, size=12):
    pm = QtGui.QPixmap(size, size)
    pm.fill(QtGui.QColor(*[int(255 * x) for x in col]))
    return QtGui.QIcon(pm)


# --------------------------------------------------------------------------
# display adjustment: histogram with black and white point
# --------------------------------------------------------------------------
class HistRange(QtWidgets.QWidget):
    """Histogram of a channel (log scale) with a draggable black point and white point -
    like the display adjustment in Imaris / Fiji. Double-click = auto contrast."""
    sigChanged = Signal(float, float)       # while dragging
    sigFinished = Signal(float, float)
    sigAuto = Signal()

    def __init__(self, color=(1, 1, 1), parent=None, interactive=True):
        super().__init__(parent)
        self.color = QtGui.QColor(*[int(255 * c) for c in color])
        self.hist = None
        self.x0, self.x1 = 0.0, 1.0           # axis range (intensity)
        self.lo, self.hi = 0.0, 1.0
        self.marker = None                    # background level of the auto contrast
        self.interactive = interactive
        self._drag = None
        self.setMinimumHeight(30)
        self.setMaximumHeight(36)
        self.setMouseTracking(True)
        if interactive:
            self.setCursor(Qt.SizeHorCursor)
            self.setToolTip("Drag the left line (black) or the right line (white).\n"
                            "Double-click: auto contrast for this channel.")

    def set_marker(self, v):
        """Background level (dashed line) - shows where the auto contrast found it."""
        self.marker = None if v is None else float(v)
        self.update()

    def set_color(self, color):
        self.color = QtGui.QColor(*[int(255 * c) for c in color])
        self.update()

    def set_data(self, values, lo, hi):
        """values: intensities (sample) of the displayed image; lo / hi: current range."""
        v = np.asarray(values, np.float32).ravel()
        v = v[np.isfinite(v)]
        if v.size:
            top = float(np.percentile(v, 99.98))
            self.x0 = float(min(v.min(), lo))
            self.x1 = float(max(top * 1.15, hi * 1.05, self.x0 + 1))
            h, _ = np.histogram(v, bins=160, range=(self.x0, self.x1))
            self.hist = np.log1p(h.astype(np.float32))
        self.set_range(lo, hi)

    def set_range(self, lo, hi):
        self.lo, self.hi = float(lo), float(max(hi, lo + 1e-6))
        if self.hi > self.x1:
            self.x1 = self.hi * 1.05
        self.update()

    # geometry
    def _px(self, v):
        w = max(self.width() - 2, 1)
        return 1 + (v - self.x0) / max(self.x1 - self.x0, 1e-9) * w

    def _val(self, x):
        w = max(self.width() - 2, 1)
        return self.x0 + (x - 1) / w * (self.x1 - self.x0)

    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        r = self.rect().adjusted(0, 0, -1, -1)
        p.fillRect(r, QtGui.QColor(24, 25, 28))
        h = r.height()
        if self.hist is not None and self.hist.max() > 0:
            n = len(self.hist)
            hn = self.hist / self.hist.max()
            poly = QtGui.QPolygonF()
            poly.append(QtCore.QPointF(r.left(), r.bottom()))
            for i, y in enumerate(hn):
                x = r.left() + (i + 0.5) / n * r.width()
                poly.append(QtCore.QPointF(x, r.bottom() - y * (h - 3)))
            poly.append(QtCore.QPointF(r.right(), r.bottom()))
            c = QtGui.QColor(self.color)
            c.setAlpha(150)
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawPolygon(poly)
        if self.marker is not None and self.x0 <= self.marker <= self.x1:
            xm = self._px(self.marker)
            pen = QtGui.QPen(QtGui.QColor(255, 200, 60), 1.2, Qt.DashLine)
            p.setPen(pen)
            p.drawLine(QtCore.QPointF(xm, r.top() + 6), QtCore.QPointF(xm, r.bottom()))
        xl, xh = self._px(self.lo), self._px(self.hi)
        dim = QtGui.QColor(0, 0, 0, 120)
        p.fillRect(QtCore.QRectF(r.left(), r.top(), max(xl - r.left(), 0), h + 1), dim)
        p.fillRect(QtCore.QRectF(xh, r.top(), max(r.right() - xh, 0), h + 1), dim)
        # gradient line black -> white between the points
        for x, col in ((xl, QtGui.QColor(230, 230, 230)), (xh, QtGui.QColor(255, 255, 255))):
            p.setPen(QtGui.QPen(col, 1.6))
            p.drawLine(QtCore.QPointF(x, r.top()), QtCore.QPointF(x, r.bottom()))
            tri = QtGui.QPolygonF([QtCore.QPointF(x - 4, r.top()), QtCore.QPointF(x + 4, r.top()),
                                   QtCore.QPointF(x, r.top() + 5)])
            p.setBrush(col)
            p.setPen(Qt.NoPen)
            p.drawPolygon(tri)
        p.setPen(QtGui.QPen(QtGui.QColor(70, 72, 78), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r)
        p.end()

    def mousePressEvent(self, ev):
        if ev.button() != Qt.LeftButton or not self.interactive:
            return
        x = ev.position().x()
        dl, dh = abs(x - self._px(self.lo)), abs(x - self._px(self.hi))
        self._drag = "lo" if dl <= dh else "hi"
        self._move(x)

    def mouseMoveEvent(self, ev):
        if self._drag:
            self._move(ev.position().x())

    def mouseReleaseEvent(self, ev):
        if self._drag:
            self._drag = None
            self.sigFinished.emit(self.lo, self.hi)

    def mouseDoubleClickEvent(self, ev):
        self._drag = None
        if self.interactive:
            self.sigAuto.emit()

    def _move(self, x):
        v = self._val(x)
        span = (self.x1 - self.x0) * 0.004
        if self._drag == "lo":
            self.lo = float(np.clip(v, self.x0, self.hi - span))
        else:
            self.hi = float(np.clip(v, self.lo + span, self.x1))
        self.update()
        self.sigChanged.emit(self.lo, self.hi)


class ChannelRow(QtWidgets.QWidget):
    """One channel of the display card: visible, name, histogram, values."""
    sigVisible = Signal(int, bool)
    sigRange = Signal(int, float, float, bool)      # channel, lo, hi, finished
    sigAuto = Signal(int)
    sigAutoOn = Signal(int, bool)       # auto contrast may change this channel

    def __init__(self, c, name, color, visible=True, parent=None):
        super().__init__(parent)
        self.c = c
        g = QtWidgets.QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(6)
        g.setVerticalSpacing(0)
        self.ck = QtWidgets.QCheckBox(name)
        self.ck.setIcon(swatch_icon(color))
        self.ck.setChecked(visible)
        self.ck.setToolTip("Show / hide this channel")
        self.ck.toggled.connect(lambda v: self.sigVisible.emit(self.c, bool(v)))
        self.ck.setMinimumWidth(70)
        self.ck.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
        self.hist = HistRange(color)
        self.hist.sigChanged.connect(lambda lo, hi: self._range(lo, hi, False))
        self.hist.sigFinished.connect(lambda lo, hi: self._range(lo, hi, True))
        self.hist.sigAuto.connect(lambda: self.sigAuto.emit(self.c))
        self.lbl = QtWidgets.QLabel()
        self.lbl.setObjectName("hint")
        self.lbl.setMinimumWidth(64)
        self.lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.b_auto = QtWidgets.QToolButton()
        self.b_auto.setText("A")
        self.b_auto.setCheckable(True)
        self.b_auto.setChecked(True)
        self.b_auto.setAutoRaise(True)
        self.b_auto.setFixedWidth(22)
        self.b_auto.setFocusPolicy(Qt.NoFocus)
        self.b_auto.toggled.connect(self._auto_toggled)
        self._auto_look(True)
        g.addWidget(self.ck, 0, 0)
        g.addWidget(self.hist, 0, 1)
        g.addWidget(self.lbl, 0, 2)
        g.addWidget(self.b_auto, 0, 3)
        g.setColumnStretch(1, 1)

    def _auto_look(self, on):
        self.b_auto.setText("A" if on else "\u2013")
        self.b_auto.setToolTip(
            "Auto contrast is used for this channel (every new image, the Auto button).\n"
            "Click to exclude the channel: its range then stays as you set it." if on else
            "Excluded from auto contrast: the range stays as you set it, for every image.\n"
            "Click to use auto contrast again (double-click the histogram: auto once).")

    def _auto_toggled(self, on):
        self._auto_look(on)
        self.sigAutoOn.emit(self.c, bool(on))

    def set_auto_on(self, on):
        self.b_auto.blockSignals(True)
        self.b_auto.setChecked(bool(on))
        self.b_auto.blockSignals(False)
        self._auto_look(bool(on))

    def _range(self, lo, hi, done):
        self._label(lo, hi)
        self.sigRange.emit(self.c, lo, hi, done)

    def _label(self, lo, hi):
        f = (lambda v: f"{v:.0f}") if max(abs(lo), abs(hi)) >= 100 else (lambda v: f"{v:.3g}")
        self.lbl.setText(f"{f(lo)}–{f(hi)}")

    def set_values(self, values, lo, hi):
        self.hist.set_data(values, lo, hi)
        self._label(lo, hi)

    def set_range(self, lo, hi):
        self.hist.set_range(lo, hi)
        self._label(lo, hi)

    def set_auto_info(self, text, bg=None):
        """How the auto contrast found black and white (tooltip, dashed background line)."""
        tip = ("Drag the left line (black) or the right line (white); double-click: auto "
               "contrast for this channel.")
        if text:
            tip = (f"<b>Auto contrast:</b> {text}<br><span style='color:#ffc83c'>- - -</span> "
                   f"background level<br>{tip}")
        self.hist.setToolTip(tip)
        self.lbl.setToolTip(tip)
        self.hist.set_marker(bg)


# --------------------------------------------------------------------------
# analysis tiles and step pages
# --------------------------------------------------------------------------
class TaskTiles(QtWidgets.QWidget):
    """Big buttons that choose the analysis (like Imaris' object toolbar)."""
    sigTask = Signal(str)

    def __init__(self, tasks, parent=None):
        super().__init__(parent)
        g = QtWidgets.QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(4)
        self.group = QtWidgets.QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        for i, (key, text, ic, tip) in enumerate(tasks):
            b = QtWidgets.QToolButton()
            b.setObjectName("tile")
            b.setText(text)
            b.setIcon(icon(ic, 24))
            b.setIconSize(QtCore.QSize(22, 22))
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.setMinimumHeight(52)
            b.clicked.connect(lambda _=False, k=key: self.sigTask.emit(k))
            self.group.addButton(b)
            g.addWidget(b, i // 3, i % 3)
            self.buttons[key] = b
        for c in range(3):
            g.setColumnStretch(c, 1)

    def select(self, key):
        b = self.buttons.get(key)
        if b is not None and not b.isChecked():
            b.setChecked(True)


class StepBar(QtWidgets.QWidget):
    """① Channels › ② Threshold › … - shows where you are, click to jump.  If the panel is
    too narrow for all names, only the current step keeps its name (the others: number)."""
    sigStep = Signal(int)
    CIRCLED = "①②③④⑤⑥⑦⑧"

    def __init__(self, labels, parent=None):
        super().__init__(parent)
        h = QtWidgets.QHBoxLayout(self)
        h.setContentsMargins(0, 2, 0, 2)
        h.setSpacing(0)
        self.labels = list(labels)
        self.buttons = []
        self.arrows = []
        self.cur = 0
        self._compact = None
        for i, lab in enumerate(labels):
            if i:
                arrow = QtWidgets.QLabel("›")
                arrow.setObjectName("hint")
                h.addWidget(arrow)
                self.arrows.append(arrow)
            b = QtWidgets.QToolButton()
            b.setObjectName("step")
            b.setText(f"{self.CIRCLED[i]} {lab}")
            b.setToolTip(f"Step {i + 1}: {lab}")
            b.setCheckable(True)
            b.setAutoRaise(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _=False, k=i: self.sigStep.emit(k))
            h.addWidget(b)
            self.buttons.append(b)
        h.addStretch(1)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)

    def _width(self, compact):
        font = self.buttons[0].font() if self.buttons else self.font()
        fm = QtGui.QFontMetrics(font)
        bold = QtGui.QFont(font)
        bold.setBold(True)
        fb = QtGui.QFontMetrics(bold)
        w = sum(a.sizeHint().width() for a in self.arrows)
        for k, lab in enumerate(self.labels):
            if compact and k != self.cur:
                w += fm.horizontalAdvance(self.CIRCLED[k]) + 16
            else:
                w += fb.horizontalAdvance(f"{self.CIRCLED[k]} {lab}") + 18
        return w

    def minimumSizeHint(self):
        return QtCore.QSize(self._width(True), super().minimumSizeHint().height())

    def sizeHint(self):
        return QtCore.QSize(self._width(False), super().sizeHint().height())

    def _fit(self):
        compact = self._width(False) > self.width()
        for k, (b, lab) in enumerate(zip(self.buttons, self.labels)):
            b.setText(self.CIRCLED[k] if compact and k != self.cur else f"{self.CIRCLED[k]} {lab}")
        self._compact = compact

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._fit()

    def set_current(self, i):
        self.cur = i
        for k, b in enumerate(self.buttons):
            b.setChecked(k == i)
            b.setProperty("done", k < i)
            b.style().unpolish(b)
            b.style().polish(b)
        self._fit()


class TaskPage(QtWidgets.QWidget):
    """One analysis as a short sequence of steps (Back / Next, live preview in the image)."""
    sigStep = Signal(int)

    def __init__(self, title, intro, steps, parent=None):
        """steps: [(short label, step hint (rich text), widget)]."""
        super().__init__(parent)
        self.n = len(steps)
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        head = QtWidgets.QLabel(title)
        head.setObjectName("tasktitle")
        v.addWidget(head)
        v.addWidget(hint(intro))
        self.bar = StepBar([s[0] for s in steps])
        self.bar.sigStep.connect(self.set_step)
        v.addWidget(self.bar)
        # only the current step is visible (the page is as tall as that step)
        self.pages = []
        self.hints = []
        for lab, text, w in steps:
            page = QtWidgets.QWidget()
            pv = QtWidgets.QVBoxLayout(page)
            pv.setContentsMargins(0, 2, 0, 0)
            pv.setSpacing(6)
            hl = hint(text)
            hl.setObjectName("stephint")
            pv.addWidget(hl)
            self.hints.append(hl)
            if w is not None:
                pv.addWidget(w)
            page.setVisible(False)
            v.addWidget(page)
            self.pages.append(page)
        nav = QtWidgets.QHBoxLayout()
        self.b_back = QtWidgets.QPushButton("‹ Back")
        self.b_back.clicked.connect(lambda: self.set_step(self.step - 1))
        self.b_next = QtWidgets.QPushButton("Next ›")
        self.b_next.setObjectName("btn_pdf_side")
        self.b_next.clicked.connect(lambda: self.set_step(self.step + 1))
        nav.addWidget(self.b_back)
        nav.addStretch(1)
        nav.addWidget(self.b_next)
        v.addLayout(nav)
        self.step = -1
        self.set_step(0)

    def set_step(self, i):
        i = int(np.clip(i, 0, self.n - 1))
        changed = i != self.step
        self.step = i
        for k, page in enumerate(self.pages):
            page.setVisible(k == i)
        self.bar.set_current(i)
        self.b_back.setEnabled(i > 0)
        self.b_back.setVisible(self.n > 1)
        self.bar.setVisible(self.n > 1)
        self.b_next.setVisible(i < self.n - 1)
        if changed:
            self.sigStep.emit(i)


# --------------------------------------------------------------------------
# mask editor (shared by objects, rim enrichment, colocalization / intensity in a mask)
# --------------------------------------------------------------------------
class MaskEditor(QtWidgets.QWidget):
    """Channel + threshold method + blur + minimum size + fill holes of the analysis mask.
    Several instances (one per analysis page) edit the same settings."""

    def __init__(self, ctrl, methods, show_min=True, parent=None):
        super().__init__(parent)
        self.ctrl = ctrl
        g = QtWidgets.QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(6)
        g.setVerticalSpacing(4)
        self.cb_ch = QtWidgets.QComboBox()
        self.cb_ch.setToolTip("Channel the mask is made from (e.g. the cell / organelle "
                              "marker)")
        self.cb_ch.currentIndexChanged.connect(
            lambda *_: ctrl._set_cfg("mask_ch", self.cb_ch.currentData(), mask=True))
        self.cb_method = QtWidgets.QComboBox()
        for code, lab in methods:
            self.cb_method.addItem(lab, code)
        self.cb_method.setToolTip("Automatic threshold (Otsu: two clear populations; Triangle: "
                                  "small bright structures; Li: dim objects)")
        self.cb_method.currentIndexChanged.connect(
            lambda *_: ctrl._set_cfg("method", self.cb_method.currentData(), mask=True))
        self.sp_value = QtWidgets.QDoubleSpinBox()
        self.sp_value.setRange(0, 1e9)
        self.sp_value.setDecimals(1)
        self.sp_value.setKeyboardTracking(False)
        self.sp_value.setToolTip("Manual: intensity threshold  ·  Percentile: e.g. 99")
        self.sp_value.valueChanged.connect(
            lambda v: ctrl._set_cfg("value", float(v), mask=True))
        self.sp_smooth = QtWidgets.QDoubleSpinBox()
        self.sp_smooth.setRange(0, 20)
        self.sp_smooth.setDecimals(1)
        self.sp_smooth.setSingleStep(0.5)
        self.sp_smooth.setPrefix("blur ")
        self.sp_smooth.setSuffix(" px")
        self.sp_smooth.setSpecialValueText("no blur")
        self.sp_smooth.setToolTip("Gaussian smoothing before thresholding (0 = off)")
        self.sp_smooth.setKeyboardTracking(False)
        self.sp_smooth.valueChanged.connect(
            lambda v: ctrl._set_cfg("smooth", float(v), mask=True))
        self.sp_min = QtWidgets.QSpinBox()
        self.sp_min.setRange(0, 10 ** 7)
        self.sp_min.setPrefix("min ")
        self.sp_min.setSuffix(" px")
        self.sp_min.setToolTip("Remove pieces of the mask smaller than this (pixels)")
        self.sp_min.setKeyboardTracking(False)
        self.sp_min.valueChanged.connect(lambda v: ctrl._set_cfg("min_size", int(v), mask=True))
        self.ck_fill = QtWidgets.QCheckBox("Fill holes")
        self.ck_fill.setToolTip("Fill holes inside objects (e.g. an organelle stained only at its "
                                "membrane)")
        self.ck_fill.toggled.connect(lambda v: ctrl._set_cfg("fill", bool(v), mask=True))
        self.lbl = QtWidgets.QLabel()
        self.lbl.setObjectName("hint")
        self.lbl.setWordWrap(True)
        g.addWidget(QtWidgets.QLabel("Channel"), 0, 0)
        g.addWidget(self.cb_ch, 0, 1, 1, 2)
        g.addWidget(QtWidgets.QLabel("Threshold"), 1, 0)
        g.addWidget(self.cb_method, 1, 1)
        g.addWidget(self.sp_value, 1, 2)
        g.addWidget(self.sp_smooth, 2, 1)
        if show_min:
            g.addWidget(self.sp_min, 2, 2)
        else:
            self.sp_min.hide()
        g.addWidget(self.ck_fill, 3, 1, 1, 2)
        g.addWidget(self.lbl, 4, 0, 1, 3)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(2, 1)

    def widgets(self):
        return [self.cb_ch, self.cb_method, self.sp_value, self.sp_smooth, self.sp_min,
                self.ck_fill]

    def sync(self, cfg, names, colors):
        for w in self.widgets():
            w.blockSignals(True)
        try:
            self.cb_ch.clear()
            for i, nm in enumerate(names):
                self.cb_ch.addItem(swatch_icon(colors[i]), nm, i)
            self.cb_ch.setCurrentIndex(max(0, self.cb_ch.findData(cfg["mask_ch"])))
            self.cb_method.setCurrentIndex(max(0, self.cb_method.findData(cfg["method"])))
            self.sp_value.setValue(float(cfg["value"]))
            self.sp_smooth.setValue(float(cfg["smooth"]))
            self.sp_min.setValue(int(cfg["min_size"]))
            self.ck_fill.setChecked(bool(cfg["fill"]))
        finally:
            for w in self.widgets():
                w.blockSignals(False)
        m = cfg["method"]
        self.sp_value.setEnabled(m in ("manual", "percentile"))
        self.sp_value.setPrefix("thr " if m == "manual" else "pct " if m == "percentile" else "")


def channel_combo(tip=""):
    cb = QtWidgets.QComboBox()
    cb.setToolTip(tip)
    cb.setMinimumWidth(60)
    return cb


def fill_channels(cb, names, colors, current):
    cb.blockSignals(True)
    cb.clear()
    for i, nm in enumerate(names):
        cb.addItem(swatch_icon(colors[i]), nm, i)
    cb.setCurrentIndex(max(0, cb.findData(current)))
    cb.blockSignals(False)


def value_grid(items):
    """Grid of 'name  value' labels; returns (widget, {key: value label})."""
    w = QtWidgets.QWidget()
    g = QtWidgets.QGridLayout(w)
    g.setContentsMargins(0, 0, 0, 0)
    g.setHorizontalSpacing(8)
    g.setVerticalSpacing(3)
    labels = {}
    for i, (k, lab, tip) in enumerate(items):
        l1 = QtWidgets.QLabel(lab)
        l1.setObjectName("hint")
        l1.setToolTip(tip)
        l2 = QtWidgets.QLabel("–")
        l2.setObjectName("bigvalue")
        l2.setTextInteractionFlags(Qt.TextSelectableByMouse)
        l2.setToolTip(tip)
        g.addWidget(l1, i // 2, (i % 2) * 2)
        g.addWidget(l2, i // 2, (i % 2) * 2 + 1)
        labels[k] = l2
    g.setColumnStretch(1, 1)
    g.setColumnStretch(3, 1)
    return w, labels
