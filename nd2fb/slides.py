"""Plan mode section Slides: the virtual slide storage.

Boxes are drawn as trays of glass slides; every slide shows its label end and the round
coverslips on it - filled with the colour of the sample (or condition / staining /
experiment), ringed with the condition, with small dots for the channels of the staining.
Coverslips made from wells wait in 'To mount' on the left and are dragged onto a slide
(or onto an empty slot: a new slide). Slides are dragged between slots and onto the box
tabs; everything is searchable (sample, antibody, label, location …)."""

import json
import math

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import QPointF, QRectF, Qt, Signal

from .labstore import BOX_COLORS, MEDIA, fluor_color, short_well, stain_text
from .widgets import CurrentStack

MIME_CS = "application/x-doma-coverslips"
MIME_SLIDE = "application/x-doma-slide"
COLOR_BY = [("s", "Sample"), ("c", "Condition"), ("t", "Staining"), ("e", "Experiment")]
EXP_COLORS = ["#5b8def", "#ef8a5b", "#5bbf7a", "#d6b13d", "#a07be0", "#3fbfb7", "#e0679d",
              "#9aa83c"]
BOX_PRESETS = [("25-slide box (5 × 5)", 25, 5), ("50-slide box (5 × 10)", 50, 5),
               ("100-slide box (10 × 10)", 100, 10), ("Slide tray / folder (2 × 10)", 20, 2),
               ("12 slides (3 × 4)", 12, 3)]
ROLE = Qt.UserRole
LABEL_W = 0.28          # frosted label end of a slide (part of its length)


def _exp_color(uid):
    if not uid:
        return "#8a8f99"
    return EXP_COLORS[sum(ord(ch) for ch in str(uid)) % len(EXP_COLORS)]


def cs_colors(c, by="s"):
    """(fill, ring) of a coverslip for the colour mode."""
    if by == "c":
        return c.get("c_color") or "#9aa0aa", c.get("s_color") or ""
    if by == "t":
        return c.get("t_color") or "#9aa0aa", c.get("c_color") or ""
    if by == "e":
        return _exp_color(c.get("exp_uid")), c.get("c_color") or ""
    return c.get("s_color") or "#9aa0aa", c.get("c_color") or ""


def draw_coverslip(p, center, r, c, by="s", label=True, ghost=False):
    """A round coverslip: fill, condition ring, channel dots of the staining, well name."""
    fill, ring = cs_colors(c, by)
    p.save()
    if not ghost:          # soft shadow
        p.setPen(Qt.NoPen)
        p.setBrush(QtGui.QColor(0, 0, 0, 70))
        p.drawEllipse(center + QPointF(r * 0.07, r * 0.1), r, r)
    col = QtGui.QColor(fill)
    col.setAlpha(170 if ghost else 235)
    grad = QtGui.QRadialGradient(center - QPointF(r * 0.35, r * 0.4), r * 1.4)
    grad.setColorAt(0, col.lighter(135))
    grad.setColorAt(1, col)
    p.setBrush(grad)
    p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 120), max(1.0, r * 0.05)))
    p.drawEllipse(center, r, r)
    if ring:
        rc = QtGui.QColor(ring)
        w = max(1.5, r * 0.18)
        p.setPen(QtGui.QPen(rc, w))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(center, r - w / 2, r - w / 2)
    dots = [fluor_color(it.get("fluor") or it.get("reagent")) for it in c.get("stain") or []
            if it.get("fluor") or it.get("kind") == "Dye"]
    if dots and r >= 9:
        d = max(2.2, r * 0.14)
        n = len(dots)
        for i, dc in enumerate(dots[:6]):
            a = math.radians(90 + (i - (min(n, 6) - 1) / 2) * 26)
            pt = center + QPointF(math.cos(a) * r * 0.62, math.sin(a) * r * 0.62)
            p.setPen(QtGui.QPen(QtGui.QColor(20, 20, 24, 160), max(0.8, d * 0.25)))
            p.setBrush(QtGui.QColor(dc))
            p.drawEllipse(pt, d, d)
    if label and r >= 12:
        f = QtGui.QFont()
        f.setPixelSize(int(max(8, min(r * 0.52, 15))))
        f.setBold(True)
        p.setFont(f)
        lum = 0.299 * col.red() + 0.587 * col.green() + 0.114 * col.blue()
        p.setPen(QtGui.QColor(15, 15, 18) if lum > 150 else QtGui.QColor(250, 250, 252))
        p.drawText(QRectF(center.x() - r, center.y() - r * 0.62, 2 * r, r * 0.9), Qt.AlignCenter,
                   short_well(c.get("well")) or c.get("label", "")[:4])
    p.restore()


def cs_tooltip(c, store=None):
    rows = [f"<b>Coverslip {c.get('label', '')}</b>"]
    if c.get("plate") or c.get("well"):
        rows.append(f"{c.get('plate', '')} · well {short_well(c.get('well'))}")
    for k, t in (("s", "Sample"), ("c", "Condition"), ("t", "Staining")):
        if c.get(k):
            rows.append(f"{t}: <b>{c[k]}</b>")
    st = stain_text(c.get("stain"))
    if st:
        rows.append(f"<span style='color:#9aa3b2'>{st}</span>")
    if c.get("exp_title"):
        rows.append(f"Experiment: {c['exp_title']}" + (f" ({c['exp_date']})"
                                                       if c.get("exp_date") else ""))
    if c.get("notes"):
        rows.append(f"<i>{c['notes']}</i>")
    return "<br>".join(rows)


def cs_icon(c, by="s", size=26):
    pm = QtGui.QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    draw_coverslip(p, QPointF(size / 2, size / 2), size / 2 - 2, c, by, label=False)
    p.end()
    return QtGui.QIcon(pm)


# ==========================================================================
# 'To mount'
# ==========================================================================
class CoverslipList(QtWidgets.QListWidget):
    """Coverslips not on a slide yet, grouped by experiment; drag them onto slides."""
    dropped = Signal(list)              # coverslips dragged back from a slide

    def __init__(self, sp):
        super().__init__()
        self.sp = sp
        self.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragDrop)
        self.setIconSize(QtCore.QSize(26, 26))
        self.setSpacing(1)

    def selected_uids(self):
        return [it.data(ROLE) for it in self.selectedItems() if it.data(ROLE)]

    def startDrag(self, actions):
        uids = self.selected_uids()
        if not uids:
            return
        drag = QtGui.QDrag(self)
        mime = QtCore.QMimeData()
        mime.setData(MIME_CS, json.dumps(uids).encode())
        drag.setMimeData(mime)
        drag.setPixmap(self.sp.drag_pixmap(uids))
        drag.setHotSpot(QtCore.QPoint(18, 18))
        drag.exec(Qt.MoveAction)

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasFormat(MIME_CS) and ev.source() is not self:
            ev.acceptProposedAction()
        else:
            ev.ignore()

    def dragMoveEvent(self, ev):
        self.dragEnterEvent(ev)

    def dropEvent(self, ev):
        if ev.mimeData().hasFormat(MIME_CS) and ev.source() is not self:
            uids = json.loads(bytes(ev.mimeData().data(MIME_CS)).decode())
            ev.acceptProposedAction()
            self.dropped.emit(uids)


# ==========================================================================
# the box
# ==========================================================================
class BoxView(QtWidgets.QWidget):
    """One box (or the bench) as a tray of slides."""
    selected = Signal()

    def __init__(self, sp):
        super().__init__()
        self.sp = sp
        self.store = sp.store
        self.box_uid = None
        self.sel_slide = None           # slide uid
        self.sel_slot = None            # empty slot index
        self.sel_cs = None              # coverslip uid
        self.hover = None
        self.drop_hint = None           # ('slot', i) / ('pos', slide_uid, pos)
        self.matches = set()
        self._press = None
        self._geom = []                 # [(slot, QRectF, slide)]
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(240)

    # ---------------------------------------------------------------- layout
    def dims(self):
        if self.box_uid is None:
            n = len(self.store.bench()) + 1
            return max(n, 4), 4
        b = self.store.box(self.box_uid)
        return (b["slots"], b["cols"]) if b else (0, 1)

    def content(self):
        return self.store.slides_in(self.box_uid)

    def layout_slots(self, width=None):
        """Slides in the columns of the box - fewer when the window is narrow, so a slide
        is never smaller than ~230 px."""
        slots, cols = self.dims()
        W = (width or self.width()) - 36
        gap = 14
        min_w = 230.0
        cols = max(1, min(cols, int((W + gap) // (min_w + gap))))
        self.eff_cols = cols
        sw = max(150.0, min(430.0, (W - gap * (cols - 1)) / cols))
        sh = sw / 3.0
        rows = int(math.ceil(slots / max(1, cols)))
        x0 = 18 + max(0.0, (W - (sw * cols + gap * (cols - 1))) / 2)
        out = []
        content = self.content()
        for i in range(slots):
            r, c = divmod(i, cols)
            rect = QRectF(x0 + c * (sw + gap), 18 + r * (sh + gap), sw, sh)
            out.append((i, rect, content.get(i)))
        h = int(18 * 2 + rows * sh + (rows - 1) * gap) if rows else 100
        return out, h

    def relayout(self):
        self._geom, h = self.layout_slots()
        self.setMinimumHeight(max(240, h))
        self.update()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._geom, _ = self.layout_slots()

    def positions(self, rect, n):
        """Centres and radius of the coverslip places on a slide."""
        lab = rect.width() * LABEL_W
        area = QRectF(rect.x() + lab, rect.y(), rect.width() - lab, rect.height())
        step = area.width() / max(1, n)
        r = min(rect.height() * 0.38, step * 0.42)
        return [QPointF(area.x() + step * (i + 0.5), area.center().y()) for i in range(n)], r

    # ---------------------------------------------------------------- hit test
    def hit(self, pos):
        """('cs', slide, pos, coverslip|None) / ('slide', slide) / ('slot', i) / (None,)."""
        for i, rect, s in self._geom:
            if not rect.contains(pos):
                continue
            if s is None:
                return ("slot", i)
            centres, r = self.positions(rect, int(s["capacity"]))
            on = self.store.on_slide(s["uid"])
            for k, cpt in enumerate(centres):
                if (pos - cpt).manhattanLength() <= r * 1.35 and \
                        math.hypot(pos.x() - cpt.x(), pos.y() - cpt.y()) <= r * 1.05:
                    return ("cs", s, k, on.get(k))
            return ("slide", s)
        return (None,)

    # ---------------------------------------------------------------- paint
    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.fillRect(self.rect(), QtGui.QColor(26, 27, 30))
        b = self.store.box(self.box_uid)
        accent = QtGui.QColor(b["color"] if b else "#7c8594")
        if not self._geom:
            self._geom, _ = self.layout_slots()
        if self._geom:
            x0 = min(r.left() for _, r, _ in self._geom) - 12
            y0 = min(r.top() for _, r, _ in self._geom) - 12
            x1 = max(r.right() for _, r, _ in self._geom) + 12
            y1 = max(r.bottom() for _, r, _ in self._geom) + 12
            tray = QRectF(x0, y0, x1 - x0, y1 - y0)
            body = QtGui.QLinearGradient(tray.topLeft(), tray.bottomLeft())
            base = QtGui.QColor(accent)
            base.setAlpha(42)
            body.setColorAt(0, QtGui.QColor(44, 46, 52))
            body.setColorAt(1, QtGui.QColor(36, 38, 43))
            p.setPen(QtGui.QPen(accent.darker(115), 2.2))
            p.setBrush(body)
            p.drawRoundedRect(tray, 12, 12)
            p.setPen(Qt.NoPen)
            p.setBrush(base)
            p.drawRoundedRect(tray.adjusted(3, 3, -3, -3), 10, 10)
        by = self.sp.color_by
        exp_only = self.sp.only_exp and self.sp.model.uid
        for i, rect, s in self._geom:
            self._paint_slot(p, i, rect, s, by, exp_only)
        p.end()

    def _paint_slot(self, p, i, rect, s, by, exp_only):
        slot = QRectF(rect).adjusted(-4, -4, 4, 4)
        p.setPen(QtGui.QPen(QtGui.QColor(18, 19, 22), 1))
        p.setBrush(QtGui.QColor(30, 31, 35))
        p.drawRoundedRect(slot, 6, 6)
        f = QtGui.QFont()
        f.setPixelSize(10)
        p.setFont(f)
        hint = self.drop_hint
        if s is None:
            hl = hint == ("slot", i) or (self.sel_slot == i and self.sel_slide is None)
            pen = QtGui.QPen(QtGui.QColor(255, 215, 94) if hl else QtGui.QColor(70, 73, 80),
                             1.6 if hl else 1.0, Qt.DashLine)
            p.setPen(pen)
            p.setBrush(QtGui.QColor(255, 215, 94, 26) if hl else Qt.NoBrush)
            p.drawRoundedRect(rect, 5, 5)
            p.setPen(QtGui.QColor(95, 99, 108))
            p.drawText(rect.adjusted(8, 4, -8, -4), Qt.AlignLeft | Qt.AlignTop,
                       str(i + 1) if self.box_uid else "")
            if self.hover == ("slot", i) or hl:
                p.setPen(QtGui.QColor(150, 155, 165))
                f.setPixelSize(11)
                p.setFont(f)
                p.drawText(rect, Qt.AlignCenter, "+ new slide")
            return
        dim = exp_only and s.get("exp_uid") != self.sp.model.uid and not any(
            c.get("exp_uid") == self.sp.model.uid for c in self.store.on_slide(s["uid"]).values())
        p.save()
        if dim:
            p.setOpacity(0.28)
        # glass
        glass = QtGui.QLinearGradient(rect.topLeft(), rect.bottomRight())
        glass.setColorAt(0, QtGui.QColor(214, 228, 236, 235))
        glass.setColorAt(0.55, QtGui.QColor(190, 206, 216, 225))
        glass.setColorAt(1, QtGui.QColor(206, 220, 230, 235))
        sel = s["uid"] == self.sel_slide
        found = s["uid"] in self.matches
        border = QtGui.QColor(79, 143, 216) if sel else QtGui.QColor(255, 215, 94) if found \
            else QtGui.QColor(150, 165, 175)
        if found and not sel:
            p.setPen(Qt.NoPen)
            p.setBrush(QtGui.QColor(255, 215, 94, 60))
            p.drawRoundedRect(rect.adjusted(-6, -6, 6, 6), 8, 8)
        p.setPen(QtGui.QPen(border, 2.6 if sel or found else 1.0))
        p.setBrush(glass)
        p.drawRoundedRect(rect, 3, 3)
        # reflection
        p.setPen(Qt.NoPen)
        p.setBrush(QtGui.QColor(255, 255, 255, 50))
        refl = QtGui.QPainterPath()
        refl.moveTo(rect.x() + rect.width() * 0.30, rect.top() + 1)
        refl.lineTo(rect.x() + rect.width() * 0.42, rect.top() + 1)
        refl.lineTo(rect.x() + rect.width() * 0.30, rect.bottom() - 1)
        refl.lineTo(rect.x() + rect.width() * 0.18, rect.bottom() - 1)
        p.drawPath(refl)
        # frosted label end
        lab = QRectF(rect.x() + 1, rect.y() + 1, rect.width() * LABEL_W - 2, rect.height() - 2)
        p.setBrush(QtGui.QColor(244, 245, 247))
        p.drawRoundedRect(lab, 2, 2)
        b = self.store.box(s.get("box"))
        stripe = QtGui.QColor(_exp_color(s.get("exp_uid")) if by == "e" else
                              (b["color"] if b else "#8a8f99"))
        p.setBrush(stripe)
        p.drawRect(QRectF(lab.x(), lab.bottom() - max(3.0, lab.height() * 0.1), lab.width(),
                          max(3.0, lab.height() * 0.1)))
        p.setPen(QtGui.QColor(25, 27, 32))
        txt_r = lab.adjusted(4, 3, -3, -4)
        label = s.get("label", "")
        fs = max(8, min(15, int(lab.height() * 0.22)))
        f.setBold(True)
        while True:                     # the label as large as it fits
            f.setPixelSize(fs)
            fm = QtGui.QFontMetricsF(f)
            if fm.horizontalAdvance(label) <= txt_r.width() or fs <= 7:
                break
            fs -= 1
        p.setFont(f)
        lines = [fm.elidedText(label, Qt.ElideMiddle, txt_r.width())]
        f2 = QtGui.QFont(f)
        f2.setBold(False)
        f2.setPixelSize(max(7, fs - 3))
        fm2 = QtGui.QFontMetricsF(f2)
        sub = [x for x in (s.get("exp_title"), s.get("medium")) if x]
        p.drawText(QRectF(txt_r.x(), txt_r.y(), txt_r.width(), fm.height()),
                   Qt.AlignLeft | Qt.AlignTop, lines[0])
        p.setFont(f2)
        p.setPen(QtGui.QColor(90, 94, 104))
        y = txt_r.y() + fm.height()
        for t in sub:
            if y + fm2.height() > txt_r.bottom():
                break
            p.drawText(QRectF(txt_r.x(), y, txt_r.width(), fm2.height()),
                       Qt.AlignLeft | Qt.AlignTop, fm2.elidedText(t, Qt.ElideRight, txt_r.width()))
            y += fm2.height()
        # coverslips
        centres, r = self.positions(rect, int(s["capacity"]))
        on = self.store.on_slide(s["uid"])
        for k, cpt in enumerate(centres):
            c = on.get(k)
            target = hint == ("pos", s["uid"], k)
            if c is None:
                p.setPen(QtGui.QPen(QtGui.QColor(255, 215, 94) if target else
                                    QtGui.QColor(120, 135, 145, 170), 1.6 if target else 1.0,
                                    Qt.DashLine))
                p.setBrush(QtGui.QColor(255, 215, 94, 50) if target else Qt.NoBrush)
                p.drawEllipse(cpt, r, r)
                continue
            draw_coverslip(p, cpt, r, c, by)
            if c["uid"] == self.sel_cs or target:
                p.setPen(QtGui.QPen(QtGui.QColor(255, 215, 94) if target else
                                    QtGui.QColor(79, 143, 216), 2.4))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(cpt, r + 3, r + 3)
        if hint == ("slide", s["uid"]):
            p.setPen(QtGui.QPen(QtGui.QColor(255, 215, 94), 2.4))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 4, 4)
        if self.hover and self.hover[0] == "slide" and self.hover[1] == s["uid"] and not sel:
            p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 90), 1.4))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(rect.adjusted(-1, -1, 1, 1), 3, 3)
        p.restore()
        if self.box_uid:
            p.setPen(QtGui.QColor(110, 114, 124))
            f.setPixelSize(9)
            f.setBold(False)
            p.setFont(f)
            p.drawText(QRectF(rect.right() - 26, rect.bottom() + 1, 26, 11),
                       Qt.AlignRight | Qt.AlignTop, str(i + 1))

    # ---------------------------------------------------------------- mouse
    def mousePressEvent(self, ev):
        self.setFocus()
        h = self.hit(ev.position())
        self._press = (ev.position(), h) if ev.button() == Qt.LeftButton else None
        if ev.button() == Qt.RightButton:
            self._select_hit(h)
            self.sp.context_menu(h, ev.globalPosition().toPoint())
            return
        self._select_hit(h)

    def _select_hit(self, h):
        if h[0] == "cs":
            self.sel_slide, self.sel_slot = h[1]["uid"], None
            self.sel_cs = h[3]["uid"] if h[3] else None
        elif h[0] == "slide":
            self.sel_slide, self.sel_slot, self.sel_cs = h[1]["uid"], None, None
        elif h[0] == "slot":
            self.sel_slide, self.sel_slot, self.sel_cs = None, h[1], None
        else:
            self.sel_slide = self.sel_slot = self.sel_cs = None
        self.update()
        self.selected.emit()

    def mouseMoveEvent(self, ev):
        pos = ev.position()
        if self._press and ev.buttons() & Qt.LeftButton:
            p0, h = self._press
            if (pos - p0).manhattanLength() >= QtWidgets.QApplication.startDragDistance():
                self._press = None
                if h[0] == "cs" and h[3] is not None:
                    self._start_drag(MIME_CS, [h[3]["uid"]])
                elif h[0] in ("cs", "slide"):
                    self._start_drag(MIME_SLIDE, h[1]["uid"])
                return
        h = self.hit(pos)
        hov = None
        if h[0] == "slot":
            hov = ("slot", h[1])
        elif h[0] in ("slide", "cs"):
            hov = ("slide", h[1]["uid"])
        if hov != self.hover:
            self.hover = hov
            self.update()
        if h[0] == "cs" and h[3] is not None:
            self.setToolTip(cs_tooltip(h[3]))
        elif h[0] in ("slide", "cs"):
            s = h[1]
            n = len(self.store.on_slide(s["uid"]))
            self.setToolTip(f"<b>{s['label']}</b><br>{s.get('exp_title', '')}<br>{n} of "
                            f"{s['capacity']} places · {s.get('medium', '')}<br>"
                            f"{self.store.where(s)}")
        elif h[0] == "slot":
            self.setToolTip("Empty slot – double-click: new slide · drop coverslips here")
        else:
            self.setToolTip("")

    def mouseReleaseEvent(self, ev):
        self._press = None

    def leaveEvent(self, ev):
        self.hover = None
        self.update()

    def mouseDoubleClickEvent(self, ev):
        h = self.hit(ev.position())
        if h[0] == "slot":
            self.sp.new_slide_at(h[1])
        elif h[0] in ("slide", "cs"):
            self.sp.ed_label.setFocus()
            self.sp.ed_label.selectAll()

    def _start_drag(self, kind, payload):
        drag = QtGui.QDrag(self)
        mime = QtCore.QMimeData()
        mime.setData(kind, json.dumps(payload).encode())
        drag.setMimeData(mime)
        if kind == MIME_CS:
            drag.setPixmap(self.sp.drag_pixmap(payload))
            drag.setHotSpot(QtCore.QPoint(18, 18))
        else:
            drag.setPixmap(self.sp.slide_pixmap(payload))
            drag.setHotSpot(QtCore.QPoint(20, 14))
        drag.exec(Qt.MoveAction)
        self.drop_hint = None
        self.update()

    def keyPressEvent(self, ev):
        k = ev.key()
        if k in (Qt.Key_Delete, Qt.Key_Backspace):
            if self.sel_cs:
                self.sp.unmount([self.sel_cs])
            elif self.sel_slide:
                self.sp.delete_slide(self.sel_slide)
            return
        if k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_F2):
            if self.sel_slide:
                self.sp.ed_label.setFocus()
                self.sp.ed_label.selectAll()
            elif self.sel_slot is not None:
                self.sp.new_slide_at(self.sel_slot)
            return
        moves = {Qt.Key_Left: -1, Qt.Key_Right: 1}
        slots, _c = self.dims()
        cols = getattr(self, "eff_cols", _c)
        moves.update({Qt.Key_Up: -cols, Qt.Key_Down: cols})
        if k in moves and slots:
            cur = self.current_slot()
            i = 0 if cur is None else max(0, min(slots - 1, cur + moves[k]))
            s = self.content().get(i)
            self.sel_slide, self.sel_slot, self.sel_cs = (s["uid"], None, None) if s else \
                (None, i, None)
            self.update()
            self.selected.emit()
            return
        super().keyPressEvent(ev)

    def current_slot(self):
        if self.sel_slot is not None:
            return self.sel_slot
        for i, s in self.content().items():
            if s["uid"] == self.sel_slide:
                return i
        return None

    # ---------------------------------------------------------------- drop
    def _drop_target(self, pos, mime):
        h = self.hit(pos)
        if mime.hasFormat(MIME_CS):
            if h[0] == "cs":
                return ("pos", h[1]["uid"], h[2])
            if h[0] == "slide":
                return ("slide", h[1]["uid"])
            if h[0] == "slot":
                return ("slot", h[1])
        if mime.hasFormat(MIME_SLIDE):
            if h[0] == "slot":
                return ("slot", h[1])
            if h[0] in ("slide", "cs"):
                return ("slide", h[1]["uid"])
        return None

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasFormat(MIME_CS) or ev.mimeData().hasFormat(MIME_SLIDE):
            ev.acceptProposedAction()
        else:
            ev.ignore()

    def dragMoveEvent(self, ev):
        t = self._drop_target(ev.position(), ev.mimeData())
        if t != self.drop_hint:
            self.drop_hint = t
            self.update()
        if t is None:
            ev.ignore()
        else:
            ev.acceptProposedAction()

    def dragLeaveEvent(self, ev):
        self.drop_hint = None
        self.update()

    def dropEvent(self, ev):
        mime = ev.mimeData()
        t = self._drop_target(ev.position(), mime)
        self.drop_hint = None
        if t is None:
            ev.ignore()
            return
        if mime.hasFormat(MIME_CS):
            uids = json.loads(bytes(mime.data(MIME_CS)).decode())
            self.sp.drop_coverslips(uids, t)
        else:
            uid = json.loads(bytes(mime.data(MIME_SLIDE)).decode())
            self.sp.drop_slide(uid, t)
        ev.acceptProposedAction()
        self.update()


class BoxTabs(QtWidgets.QTabBar):
    """Box tabs; a slide dropped on a tab goes into that box (first free slot)."""
    slideDropped = Signal(str, object)          # slide uid, box uid (None = bench)
    csDropped = Signal(list, object)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setExpanding(False)
        self.setDocumentMode(True)
        self.setDrawBase(False)

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasFormat(MIME_SLIDE):
            ev.acceptProposedAction()
        else:
            ev.ignore()

    def dragMoveEvent(self, ev):
        i = self.tabAt(ev.position().toPoint())
        if i >= 0 and ev.mimeData().hasFormat(MIME_SLIDE):
            ev.acceptProposedAction()
        else:
            ev.ignore()

    def dropEvent(self, ev):
        i = self.tabAt(ev.position().toPoint())
        if i < 0:
            return
        uid = json.loads(bytes(ev.mimeData().data(MIME_SLIDE)).decode())
        self.slideDropped.emit(uid, self.tabData(i))
        ev.acceptProposedAction()


# ==========================================================================
# dialogs
# ==========================================================================
class BoxDialog(QtWidgets.QDialog):
    def __init__(self, parent, box):
        super().__init__(parent)
        self.setWindowTitle("Box")
        self.color = box.get("color") or BOX_COLORS[0]
        f = QtWidgets.QFormLayout(self)
        self.ed_name = QtWidgets.QLineEdit(box.get("name", ""))
        self.ed_loc = QtWidgets.QLineEdit(box.get("location", ""))
        self.ed_loc.setPlaceholderText("e.g. 4 °C fridge, room 2.14, shelf 2")
        self.cb_preset = QtWidgets.QComboBox()
        self.cb_preset.addItem("Custom", None)
        for t, n, c in BOX_PRESETS:
            self.cb_preset.addItem(t, (n, c))
        self.sp_slots = QtWidgets.QSpinBox()
        self.sp_slots.setRange(1, 200)
        self.sp_slots.setValue(int(box.get("slots", 25)))
        self.sp_cols = QtWidgets.QSpinBox()
        self.sp_cols.setRange(1, 12)
        self.sp_cols.setValue(int(box.get("cols", 5)))
        self.cb_preset.activated.connect(self._preset)
        self.b_color = QtWidgets.QPushButton()
        self.b_color.clicked.connect(self._pick)
        self._paint_color()
        self.ed_notes = QtWidgets.QLineEdit(box.get("notes", ""))
        f.addRow("Name", self.ed_name)
        f.addRow("Location", self.ed_loc)
        f.addRow("Type", self.cb_preset)
        f.addRow("Slots", self.sp_slots)
        f.addRow("Columns on screen", self.sp_cols)
        f.addRow("Colour", self.b_color)
        f.addRow("Notes", self.ed_notes)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok |
                                        QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def _preset(self):
        d = self.cb_preset.currentData()
        if d:
            self.sp_slots.setValue(d[0])
            self.sp_cols.setValue(d[1])

    def _paint_color(self):
        pm = QtGui.QPixmap(40, 14)
        pm.fill(QtGui.QColor(self.color))
        self.b_color.setIcon(QtGui.QIcon(pm))
        self.b_color.setIconSize(pm.size())

    def _pick(self):
        c = QtWidgets.QColorDialog.getColor(QtGui.QColor(self.color), self, "Box colour")
        if c.isValid():
            self.color = c.name()
            self._paint_color()

    def values(self):
        return {"name": self.ed_name.text().strip() or "Box", "location": self.ed_loc.text().strip(),
                "slots": self.sp_slots.value(), "cols": self.sp_cols.value(),
                "color": self.color, "notes": self.ed_notes.text().strip()}


class MountDialog(QtWidgets.QDialog):
    """Auto-mount: n coverslips per slide, new slide per group, into a box from a slot."""

    def __init__(self, sp, uids):
        super().__init__(sp)
        self.sp, self.store, self.uids = sp, sp.store, uids
        self.setWindowTitle("Mount coverslips")
        f = QtWidgets.QFormLayout(self)
        self.lbl = QtWidgets.QLabel(f"<b>{len(uids)} coverslip{'s' if len(uids) != 1 else ''}"
                                    "</b>")
        f.addRow(self.lbl)
        self.sp_cap = QtWidgets.QSpinBox()
        self.sp_cap.setRange(1, 8)
        self.sp_cap.setValue(int(self.store.settings.get("capacity") or 3))
        self.sp_cap.setSuffix(" per slide")
        self.cb_group = QtWidgets.QComboBox()
        for code, t in (("", "fill slides in well order"),
                        ("s", "new slide for every sample"),
                        ("c", "new slide for every condition"),
                        ("t", "new slide for every staining")):
            self.cb_group.addItem(t, code)
        self.cb_box = QtWidgets.QComboBox()
        for b in self.store.boxes:
            self.cb_box.addItem(f"{b['name']}  ({len(self.store.free_slots(b['uid']))} free)",
                                b["uid"])
        self.cb_box.addItem("On the bench (store later)", None)
        cur = sp.view.box_uid
        i = self.cb_box.findData(cur)
        self.cb_box.setCurrentIndex(i if i >= 0 else 0)
        self.sp_start = QtWidgets.QSpinBox()
        self.sp_start.setRange(1, 200)
        self.cb_med = QtWidgets.QComboBox()
        self.cb_med.setEditable(True)
        self.cb_med.addItems(MEDIA)
        self.cb_med.setCurrentText(self.store.settings.get("medium", MEDIA[0]))
        self.preview = QtWidgets.QLabel("")
        self.preview.setObjectName("hint")
        self.preview.setWordWrap(True)
        f.addRow("Coverslips", self.sp_cap)
        f.addRow("Slides", self.cb_group)
        f.addRow("Store in", self.cb_box)
        f.addRow("From slot", self.sp_start)
        f.addRow("Mounting medium", self.cb_med)
        f.addRow(self.preview)
        for w in (self.sp_cap, self.sp_start):
            w.valueChanged.connect(self._update)
        self.cb_group.currentIndexChanged.connect(self._update)
        self.cb_box.currentIndexChanged.connect(self._box_changed)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok |
                                        QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Mount")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)
        self._box_changed()

    def _box_changed(self):
        uid = self.cb_box.currentData()
        free = self.store.free_slots(uid) if uid else []
        self.sp_start.setEnabled(bool(uid))
        if free:
            self.sp_start.setValue(free[0] + 1)
        self._update()

    def n_slides(self):
        cap, g = self.sp_cap.value(), self.cb_group.currentData()
        cs = [self.store.cs(u) for u in self.uids]
        cs = [c for c in cs if c]
        if not g:
            return int(math.ceil(len(cs) / cap)) if cs else 0
        groups = {}
        for c in cs:
            groups[c.get(g, "")] = groups.get(c.get(g, ""), 0) + 1
        return sum(int(math.ceil(n / cap)) for n in groups.values())

    def _update(self):
        n = self.n_slides()
        uid = self.cb_box.currentData()
        b = self.store.box(uid)
        where = "on the bench"
        if b:
            free = [i for i in self.store.free_slots(uid) if i >= self.sp_start.value() - 1] + \
                [i for i in self.store.free_slots(uid) if i < self.sp_start.value() - 1]
            use = free[:n]
            where = f"into {b['name']}, slot{'s' if len(use) != 1 else ''} " + \
                ", ".join(str(i + 1) for i in use[:12]) + ("…" if len(use) > 12 else "")
            if len(free) < n:
                where += f" – {n - len(free)} on the bench (box full)"
        first = self.store.next_label()
        self.preview.setText(f"→ {n} new slide{'s' if n != 1 else ''} ({first} …) {where}")

    def run(self):
        uid = self.cb_box.currentData()
        med = self.cb_med.currentText().strip()
        self.store.settings["capacity"] = self.sp_cap.value()
        if med:
            self.store.settings["medium"] = med
        return self.store.auto_mount(self.uids, self.sp_cap.value(), uid,
                                     self.cb_group.currentData(),
                                     self.sp_start.value() - 1 if uid else None, med)


# ==========================================================================
# the page
# ==========================================================================
def _abbrev(text):
    t = "".join(ch for ch in str(text) if ch.isalnum() or ch in "-_ ").strip()
    return (t.replace(" ", "")[:8] or "CS")


def _new_uid():
    import uuid
    return uuid.uuid4().hex[:12]


def _stamp():
    from datetime import datetime
    return datetime.now().isoformat(timespec="seconds")


class ColorButton(QtWidgets.QToolButton):
    def __init__(self, color="#888888"):
        super().__init__()
        self.color = color
        self.setFixedSize(26, 22)
        self.clicked.connect(self._pick)
        self._paint()

    def _paint(self):
        self.setStyleSheet(f"QToolButton {{ background: {self.color}; border: 1px solid #555; "
                           f"border-radius: 3px; }}")

    def set_color(self, c):
        if c:
            self.color = c
            self._paint()

    def _pick(self):
        c = QtWidgets.QColorDialog.getColor(QtGui.QColor(self.color), self, "Colour")
        if c.isValid():
            self.set_color(c.name())


class CoverslipDialog(QtWidgets.QDialog):
    """New coverslips (or edit selected ones) without a plate plan: experiment, sample,
    condition and the staining with its parameters - from the staining library or typed in
    (and kept in the library if wanted)."""

    def __init__(self, sp, edit=None):
        super().__init__(sp)
        from .labbook import ITEM_COLS
        from .labstore import STAIN_KINDS
        from .plate import COND_COLORS, SAMPLE_COLORS, STAIN_COLORS
        self.sp, self.store, self.edit = sp, sp.store, edit or []
        self.cols = ITEM_COLS
        self.kinds = STAIN_KINDS
        first = self.edit[0] if self.edit else {}
        n_ed = len(self.edit)
        self.setWindowTitle("Edit coverslips" if n_ed else "New coverslips")
        self.resize(820, 560)
        v = QtWidgets.QVBoxLayout(self)
        if n_ed > 1:
            lab = QtWidgets.QLabel(f"{n_ed} coverslips: sample, condition and staining are set "
                                   "for all of them.")
            lab.setObjectName("hint")
            v.addWidget(lab)
        form = QtWidgets.QFormLayout()
        cs_all = self.store.coverslips

        def names(key):
            out = []
            for c in cs_all:
                if c.get(key) and c[key] not in out:
                    out.append(c[key])
            plan = getattr(sp.win, "plan", None)
            layer = {"s": "s", "c": "c"}.get(key)
            if plan is not None and layer:
                for e in plan.entries(layer):
                    if e["name"] not in out:
                        out.append(e["name"])
            return sorted(out, key=str.lower)

        def color_of(key, name, pal):
            for c in reversed(cs_all):
                if c.get(key) == name and c.get(key + "_color"):
                    return c[key + "_color"]
            used = {c.get(key + "_color") for c in cs_all}
            return next((x for x in pal if x not in used), pal[0])

        self._color_of = color_of
        self.cb_exp = QtWidgets.QComboBox()
        self.cb_exp.setEditable(True)
        exps = []
        for c in cs_all:
            if c.get("exp_title") and c["exp_title"] not in exps:
                exps.append(c["exp_title"])
        self.cb_exp.addItems(exps)
        self.cb_exp.setCurrentText(first.get("exp_title", "") if first else "")
        self.cb_exp.lineEdit().setPlaceholderText("Experiment (optional) \u2013 groups the "
                                                  "coverslips, e.g. 'Exp 12 HSP70 60 h'")
        self.ed_date = QtWidgets.QLineEdit(first.get("exp_date", "") if first else
                                           QtCore.QDate.currentDate().toString("yyyy-MM-dd"))
        self.ed_date.setMaximumWidth(120)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.cb_exp, 1)
        row.addWidget(QtWidgets.QLabel("Date"))
        row.addWidget(self.ed_date)
        form.addRow("Experiment", row)

        def named(key, pal, label, ph):
            cb = QtWidgets.QComboBox()
            cb.setEditable(True)
            cb.addItems(names(key))
            cb.setCurrentText(first.get(key, "") if first else "")
            cb.lineEdit().setPlaceholderText(ph)
            btn = ColorButton(first.get(key + "_color") or color_of(key, cb.currentText(), pal)
                              if first else color_of(key, "", pal))
            cb.currentTextChanged.connect(
                lambda t: btn.set_color(color_of(key, t, pal)) if t else None)
            r = QtWidgets.QHBoxLayout()
            r.addWidget(cb, 1)
            r.addWidget(btn)
            form.addRow(label, r)
            return cb, btn
        self.cb_s, self.c_s = named("s", SAMPLE_COLORS, "Sample", "e.g. HeLa WT")
        self.cb_c, self.c_c = named("c", COND_COLORS, "Condition", "e.g. 24 h, drug A "
                                    "(optional)")
        # staining
        self.cb_t = QtWidgets.QComboBox()
        self.cb_t.setEditable(True)
        self.lib = self.store.library["stainings"]
        self.cb_t.addItem("")
        for e in self.lib:
            self.cb_t.addItem(e["name"])
        self.cb_t.lineEdit().setPlaceholderText("Staining: pick from the library or type a "
                                                "new name")
        self.c_t = ColorButton(first.get("t_color") or STAIN_COLORS[0])
        self.cb_t.activated.connect(lambda *_: self._take_library())
        r = QtWidgets.QHBoxLayout()
        r.addWidget(self.cb_t, 1)
        r.addWidget(self.c_t)
        form.addRow("Staining", r)
        v.addLayout(form)
        self.table = QtWidgets.QTableWidget(0, len(self.cols))
        self.table.setHorizontalHeaderLabels([t for _k, t in self.cols])
        self.table.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(150)
        v.addWidget(self.table, 1)
        tr = QtWidgets.QHBoxLayout()
        for text, kind in (("+ Primary antibody", "Primary antibody"),
                           ("+ Secondary antibody", "Secondary antibody"), ("+ Dye", "Dye"),
                           ("+ Fluorescent protein", "Fluorescent protein")):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(lambda _=False, k=kind: self.add_item({"kind": k}))
            tr.addWidget(b)
        b = QtWidgets.QPushButton("Remove")
        b.clicked.connect(self._remove_item)
        tr.addWidget(b)
        tr.addStretch(1)
        self.ck_lib = QtWidgets.QCheckBox("Save to the staining library")
        self.ck_lib.setToolTip("Keeps this staining (name and all parameters) for the next "
                               "coverslips")
        tr.addWidget(self.ck_lib)
        v.addLayout(tr)
        form2 = QtWidgets.QFormLayout()
        self.sp_n = QtWidgets.QSpinBox()
        self.sp_n.setRange(1, 200)
        self.sp_n.setValue(1)
        self.ed_label = QtWidgets.QLineEdit(first.get("label", "") if n_ed == 1 else "")
        self.ed_label.setPlaceholderText("Label on the coverslip (default: short sample "
                                         "name; several get /1, /2 \u2026)")
        self.ed_notes = QtWidgets.QLineEdit(first.get("notes", "") if n_ed == 1 else "")
        if not n_ed:
            form2.addRow("Number", self.sp_n)
        if n_ed <= 1:
            form2.addRow("Label", self.ed_label)
            form2.addRow("Note", self.ed_notes)
        v.addLayout(form2)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok |
                                        QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Apply" if n_ed else
                                                         "Add to 'To mount'")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        if first:
            self.cb_t.setCurrentText(first.get("t", ""))
            for it in first.get("stain") or []:
                self.add_item(it)
        self.cb_s.setFocus()

    def _take_library(self):
        name = self.cb_t.currentText().strip()
        e = next((x for x in self.lib if x.get("name") == name), None)
        if e is None:
            return
        self.table.setRowCount(0)
        for it in e.get("items") or []:
            self.add_item(it)
        self.c_t.set_color(e.get("color"))
        self.ck_lib.setChecked(False)

    def add_item(self, it):
        r = self.table.rowCount()
        self.table.insertRow(r)
        for j, (k, _t) in enumerate(self.cols):
            if k == "kind":
                cb = QtWidgets.QComboBox()
                cb.addItems(self.kinds)
                cb.setCurrentText(it.get("kind") or self.kinds[0])
                self.table.setCellWidget(r, j, cb)
            else:
                self.table.setItem(r, j, QtWidgets.QTableWidgetItem(str(it.get(k, "") or "")))
        if not it.get("reagent") and not it.get("target"):
            self.table.setCurrentCell(r, 1)

    def _remove_item(self):
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)

    def items(self):
        out = []
        for r in range(self.table.rowCount()):
            d = {}
            for j, (k, _t) in enumerate(self.cols):
                if k == "kind":
                    d[k] = self.table.cellWidget(r, j).currentText()
                else:
                    cell = self.table.item(r, j)
                    d[k] = cell.text().strip() if cell else ""
            if any(d.get(k) for k in ("target", "reagent", "fluor")):
                out.append(d)
        return out

    def values(self):
        stain = self.items()
        t = self.cb_t.currentText().strip()
        if stain and not t:
            from .labstore import stain_text
            t = stain_text(stain)[:40]
        lib_e = next((x for x in self.lib if x.get("name") == t), None)
        changed = lib_e is None or [dict(i) for i in lib_e.get("items") or []] != stain
        return {"exp_title": self.cb_exp.currentText().strip(),
                "exp_date": self.ed_date.text().strip(),
                "s": self.cb_s.currentText().strip(),
                "s_color": self.c_s.color if self.cb_s.currentText().strip() else "",
                "c": self.cb_c.currentText().strip(),
                "c_color": self.c_c.color if self.cb_c.currentText().strip() else "",
                "t": t, "t_color": self.c_t.color if t else "", "stain": stain,
                "n": self.sp_n.value(), "label": self.ed_label.text().strip(),
                "notes": self.ed_notes.text().strip(),
                "save_lib": bool(t and stain and self.ck_lib.isChecked() and changed)}


class SlidesPage(QtWidgets.QWidget):
    def __init__(self, page):
        super().__init__()
        self.page, self.model, self.store, self.win = page, page.model, page.store, page.win
        st = QtCore.QSettings()
        self.color_by = str(st.value("slides/color_by", "s"))
        self.only_exp = str(st.value("slides/only_exp", "false")).lower() in ("true", "1")
        self._sync = False
        h = QtWidgets.QHBoxLayout(self)
        h.setContentsMargins(10, 8, 10, 8)
        h.setSpacing(10)
        # ---------------- to mount
        left = QtWidgets.QVBoxLayout()
        self.lbl_inbox = QtWidgets.QLabel("<b>To mount</b>")
        left.addWidget(self.lbl_inbox)
        self.inbox = CoverslipList(self)
        self.inbox.dropped.connect(self.unmount)
        self.inbox.itemSelectionChanged.connect(self._inbox_sel)
        self.inbox.itemDoubleClicked.connect(
            lambda it: it.data(ROLE) and self.edit_coverslips([it.data(ROLE)]))
        left.addWidget(self.inbox, 1)
        g = QtWidgets.QGridLayout()
        self.b_mount = QtWidgets.QPushButton("Mount…")
        self.b_mount.setObjectName("btn_pdf_side")
        self.b_mount.setToolTip("Puts the selected coverslips (or all) on new slides – n per "
                                "slide – and the slides into a box")
        self.b_mount.clicked.connect(self.mount_dialog)
        b_here = QtWidgets.QPushButton("On slide")
        b_here.setToolTip("Puts the selected coverslips on the slide selected in the box")
        b_here.clicked.connect(self.mount_here)
        b_rm = QtWidgets.QPushButton("Remove")
        b_rm.setToolTip("Delete the selected coverslips (Ctrl+Z brings them back)")
        b_rm.clicked.connect(self.remove_coverslips)
        b_from = QtWidgets.QPushButton("From wells…")
        b_from.setToolTip("Plate plan: select wells → 'Coverslips from wells'")
        b_from.clicked.connect(self._from_wells)
        self.b_new_cs = QtWidgets.QPushButton("+ Coverslips…")
        self.b_new_cs.setObjectName("btn_pdf_side")
        self.b_new_cs.setToolTip("New coverslips: sample, condition and staining with its "
                                 "parameters (antibodies, dyes, host, dilution, fluorophore, "
                                 "lot) \u2013 they wait in 'To mount'")
        self.b_new_cs.clicked.connect(self.new_coverslips)
        b_edit = QtWidgets.QPushButton("Edit…")
        b_edit.setToolTip("Change sample, condition, staining or note of the selected "
                          "coverslips")
        b_edit.clicked.connect(lambda: self.edit_coverslips(self.inbox.selected_uids()))
        for i, b in enumerate((self.b_new_cs, b_edit, self.b_mount, b_here, b_from, b_rm)):
            g.addWidget(b, i // 2, i % 2)
        left.addLayout(g)
        hint = QtWidgets.QLabel("Drag coverslips onto a slide – or onto an empty slot for a "
                                "new slide. Drag slides between slots or onto a box tab.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        left.addWidget(hint)
        lw = QtWidgets.QWidget()
        lw.setLayout(left)
        lw.setFixedWidth(250)
        h.addWidget(lw)
        # ---------------- boxes
        mid = QtWidgets.QVBoxLayout()
        bar = QtWidgets.QHBoxLayout()
        self.tabs = BoxTabs()
        self.tabs.currentChanged.connect(self._on_tab)
        self.tabs.slideDropped.connect(self._slide_to_box)
        self.tabs.tabBarDoubleClicked.connect(lambda i: self.edit_box())
        bar.addWidget(self.tabs, 1)
        b = QtWidgets.QToolButton()
        b.setText("+ Box")
        b.setToolTip("New slide box")
        b.clicked.connect(self.new_box)
        bar.addWidget(b)
        b = QtWidgets.QToolButton()
        b.setText("Box…")
        b.setToolTip("Name, location, number of slots, colour of this box")
        b.clicked.connect(self.edit_box)
        bar.addWidget(b)
        more = QtWidgets.QToolButton()
        more.setText("⋯")
        more.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        mm = QtWidgets.QMenu(self)
        mm.addAction("Delete this box (slides to the bench)", self.delete_box)
        mm.addSeparator()
        mm.addAction("Slide label prefix…", self.set_prefix)
        mm.addAction("Storage file…", self.storage_file)
        mm.addAction("Open the storage folder", self.open_folder)
        more.setMenu(mm)
        bar.addWidget(more)
        mid.addLayout(bar)
        bar2 = QtWidgets.QHBoxLayout()
        self.ed_find = QtWidgets.QLineEdit()
        self.ed_find.setPlaceholderText("Find slides: sample, antibody, label, experiment …")
        self.ed_find.setClearButtonEnabled(True)
        self.ed_find.textChanged.connect(self.find)
        self.ed_find.returnPressed.connect(self.find_next)
        bar2.addWidget(self.ed_find, 1)
        self.lbl_find = QtWidgets.QLabel("")
        self.lbl_find.setObjectName("hint")
        bar2.addWidget(self.lbl_find)
        bar2.addWidget(QtWidgets.QLabel("Colour:"))
        self.cb_color = QtWidgets.QComboBox()
        for code, t in COLOR_BY:
            self.cb_color.addItem(t, code)
        self.cb_color.setCurrentIndex(max(0, self.cb_color.findData(self.color_by)))
        self.cb_color.currentIndexChanged.connect(self._color_changed)
        bar2.addWidget(self.cb_color)
        self.ck_exp = QtWidgets.QCheckBox("Only this experiment")
        self.ck_exp.setToolTip("Dims the slides of other experiments")
        self.ck_exp.setChecked(self.only_exp)
        self.ck_exp.toggled.connect(self._exp_toggled)
        bar2.addWidget(self.ck_exp)
        mid.addLayout(bar2)
        self.lbl_box = QtWidgets.QLabel("")
        self.lbl_box.setObjectName("hint")
        self.lbl_box.setWordWrap(True)
        self.lbl_box.setMinimumWidth(0)
        self.lbl_box.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        mid.addWidget(self.lbl_box)
        self.view = BoxView(self)
        self.view.selected.connect(self._show_detail)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidget(self.view)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        mid.addWidget(self.scroll, 1)
        h.addLayout(mid, 1)
        # ---------------- detail
        self.detail = CurrentStack()     # minimum width: shown page only
        self.detail.setFixedWidth(300)
        self.detail.addWidget(self._build_empty())
        self.detail.addWidget(self._build_slide())
        self.detail.addWidget(self._build_slot())
        h.addWidget(self.detail)
        self._last_find = []
        self.refresh()

    # ================================================================ detail panels
    def _build_empty(self):
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        self.lbl_stats = QtWidgets.QLabel("")
        self.lbl_stats.setWordWrap(True)
        self.lbl_stats.setTextFormat(Qt.RichText)
        v.addWidget(self.lbl_stats)
        v.addStretch(1)
        return w

    def _build_slot(self):
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        self.lbl_slot = QtWidgets.QLabel("")
        v.addWidget(self.lbl_slot)
        b = QtWidgets.QPushButton("New slide here")
        b.clicked.connect(lambda: self.new_slide_at(self.view.sel_slot))
        v.addWidget(b)
        self.b_slot_mount = QtWidgets.QPushButton("")
        self.b_slot_mount.setObjectName("btn_pdf_side")
        self.b_slot_mount.clicked.connect(lambda: self.new_slide_at(self.view.sel_slot,
                                                                    mount_selected=True))
        v.addWidget(self.b_slot_mount)
        v.addStretch(1)
        return w

    def _build_slide(self):
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        self.ed_label = QtWidgets.QLineEdit()
        f = self.ed_label.font()
        f.setPointSize(f.pointSize() + 3)
        f.setBold(True)
        self.ed_label.setFont(f)
        self.ed_label.setToolTip("Label of the slide (what you write on it)")
        self.ed_label.editingFinished.connect(self._commit_slide)
        v.addWidget(self.ed_label)
        self.lbl_where = QtWidgets.QLabel("")
        self.lbl_where.setObjectName("hint")
        self.lbl_where.setWordWrap(True)
        v.addWidget(self.lbl_where)
        form = QtWidgets.QFormLayout()
        self.ed_date = QtWidgets.QLineEdit()
        self.ed_date.editingFinished.connect(self._commit_slide)
        self.cb_medium = QtWidgets.QComboBox()
        self.cb_medium.setEditable(True)
        self.cb_medium.addItems(MEDIA)
        self.cb_medium.lineEdit().editingFinished.connect(self._commit_slide)
        self.cb_medium.activated.connect(lambda *_: self._commit_slide())
        self.sp_cap = QtWidgets.QSpinBox()
        self.sp_cap.setRange(1, 12)
        self.sp_cap.setToolTip("Places for coverslips on this slide")
        self.sp_cap.valueChanged.connect(self._cap_changed)
        form.addRow("Date", self.ed_date)
        form.addRow("Medium", self.cb_medium)
        form.addRow("Places", self.sp_cap)
        v.addLayout(form)
        self.t_cs = QtWidgets.QListWidget()
        self.t_cs.setIconSize(QtCore.QSize(26, 26))
        self.t_cs.setSpacing(2)
        self.t_cs.setDragEnabled(False)
        self.t_cs.itemSelectionChanged.connect(self._cs_row)
        self.t_cs.itemDoubleClicked.connect(
            lambda it: it.data(ROLE) and self.edit_coverslips([it.data(ROLE)]))
        self.t_cs.setToolTip("Double-click a coverslip to change its sample, condition or "
                             "staining")
        v.addWidget(self.t_cs, 1)
        self.lbl_cs = QtWidgets.QLabel("")
        self.lbl_cs.setWordWrap(True)
        self.lbl_cs.setTextFormat(Qt.RichText)
        v.addWidget(self.lbl_cs)
        self.ed_cs_notes = QtWidgets.QLineEdit()
        self.ed_cs_notes.setPlaceholderText("Note on this coverslip (e.g. 'few cells')")
        self.ed_cs_notes.editingFinished.connect(self._commit_cs)
        v.addWidget(self.ed_cs_notes)
        self.ed_notes = QtWidgets.QPlainTextEdit()
        self.ed_notes.setPlaceholderText("Notes on the slide (imaged on …, quality …)")
        self.ed_notes.setFixedHeight(60)
        self.ed_notes.installEventFilter(self)
        v.addWidget(self.ed_notes)
        g = QtWidgets.QGridLayout()
        for i, (text, fn, tip) in enumerate((
                ("Unmount", lambda: self.unmount([self.view.sel_cs] if self.view.sel_cs else
                                                 [c["uid"] for c in self._slide_cs()]),
                 "The selected coverslip (or all) back to 'To mount'"),
                ("Move to ▾", None, "Into another box or onto the bench"),
                ("Copy info", self.copy_slide, "Slide and coverslips as text"),
                ("Delete slide", lambda: self.delete_slide(self.view.sel_slide),
                 "Delete the slide; its coverslips go back to 'To mount'"))):
            b = QtWidgets.QPushButton(text)
            b.setToolTip(tip)
            if fn is None:
                self.move_menu = QtWidgets.QMenu(self)
                self.move_menu.aboutToShow.connect(self._fill_move_menu)
                b.setMenu(self.move_menu)
            else:
                b.clicked.connect(fn)
            g.addWidget(b, i // 2, i % 2)
        v.addLayout(g)
        return w

    def eventFilter(self, obj, ev):
        if obj is self.ed_notes and ev.type() == QtCore.QEvent.FocusOut:
            self._commit_slide()
        return False

    # ================================================================ refresh
    def focus_main(self):
        self.view.setFocus()

    def store_changed(self):
        self.refresh()

    def refresh(self):
        if self.store is None:
            return
        self._sync = True
        try:
            cur = self.tabs.tabData(self.tabs.currentIndex()) if self.tabs.count() else \
                QtCore.QSettings().value("slides/box", "")
            if cur == "":
                cur = self.store.boxes[0]["uid"] if self.store.boxes else None
            self.tabs.blockSignals(True)
            while self.tabs.count():
                self.tabs.removeTab(0)
            for b in self.store.boxes:
                n = len(self.store.slides_in(b["uid"]))
                i = self.tabs.addTab(f"{b['name']}  {n}/{b['slots']}")
                self.tabs.setTabData(i, b["uid"])
                pm = QtGui.QPixmap(12, 12)
                pm.fill(Qt.transparent)
                pp = QtGui.QPainter(pm)
                pp.setRenderHint(QtGui.QPainter.Antialiasing)
                pp.setPen(Qt.NoPen)
                pp.setBrush(QtGui.QColor(b["color"]))
                pp.drawRoundedRect(QRectF(0, 1, 12, 10), 3, 3)
                pp.end()
                self.tabs.setTabIcon(i, QtGui.QIcon(pm))
                self.tabs.setTabToolTip(i, b.get("location") or "")
            nb = len(self.store.bench())
            i = self.tabs.addTab(f"Bench  {nb}")
            self.tabs.setTabData(i, None)
            self.tabs.setTabToolTip(i, "Slides that are not in a box yet (e.g. drying)")
            uids = [self.tabs.tabData(k) for k in range(self.tabs.count())]
            self.tabs.setCurrentIndex(uids.index(cur) if cur in uids else 0)
            self.tabs.blockSignals(False)
            self.view.box_uid = self.tabs.tabData(self.tabs.currentIndex())
            if self.view.sel_slide and not self.store.slide(self.view.sel_slide):
                self.view.sel_slide = self.view.sel_cs = None
            self._fill_inbox()
            self._update_box_label()
        finally:
            self._sync = False
        self.find(self.ed_find.text())
        self.view.relayout()
        self._show_detail()

    def _update_box_label(self):
        b = self.store.box(self.view.box_uid)
        if b is None:
            self.lbl_box.setText("On the bench: slides that are not stored yet – drag them "
                                 "onto a box tab to store them.")
            return
        n = len(self.store.slides_in(b["uid"]))
        loc = f" · {b['location']}" if b.get("location") else " · no location set (Box…)"
        self.lbl_box.setText(f"<b>{b['name']}</b>{loc} · {n} of {b['slots']} slots used")

    def _fill_inbox(self):
        sel = set(self.inbox.selected_uids())
        self.inbox.clear()
        cs = self.store.inbox()
        cur = self.model.uid
        groups = {}
        for c in cs:
            groups.setdefault((c.get("exp_uid") != cur, c.get("exp_title") or "(no experiment)",
                               c.get("exp_uid")), []).append(c)
        from .samples import well_rc
        for (_o, title, _u), lst in sorted(groups.items(), key=lambda kv: kv[0][:2]):
            head = QtWidgets.QListWidgetItem(f"{title}  ({len(lst)})")
            head.setFlags(Qt.NoItemFlags)
            f = head.font()
            f.setBold(True)
            head.setFont(f)
            self.inbox.addItem(head)
            lst.sort(key=lambda c: (c.get("plate", ""), well_rc(c.get("well")) or (99, 99)))
            for c in lst:
                txt = c.get("label", "")
                sub = " · ".join(x for x in (c.get("s"), c.get("c"), c.get("t")) if x)
                it = QtWidgets.QListWidgetItem(cs_icon(c, self.color_by),
                                               f"{txt}   {sub}" if sub else txt)
                it.setData(ROLE, c["uid"])
                it.setToolTip(cs_tooltip(c))
                self.inbox.addItem(it)
                if c["uid"] in sel:
                    it.setSelected(True)
        n = len(cs)
        self.lbl_inbox.setText(f"<b>To mount</b>  ({n})")
        if not n:
            it = QtWidgets.QListWidgetItem("Nothing to mount.\n\n'+ Coverslips…' below, or\n"
                                           "plate plan: select wells →\n"
                                           "'Coverslips from wells'")
            it.setFlags(Qt.NoItemFlags)
            self.inbox.addItem(it)
        self.b_mount.setEnabled(n > 0)

    def _inbox_sel(self):
        if self.detail.currentIndex() == 2:
            self._show_detail()

    def _show_detail(self):
        v = self.view
        s = self.store.slide(v.sel_slide) if v.sel_slide else None
        if s is not None:
            self.detail.setCurrentIndex(1)
            self._fill_slide(s)
        elif v.sel_slot is not None:
            self.detail.setCurrentIndex(2)
            n = len(self.inbox.selected_uids())
            self.lbl_slot.setText(f"<b>Empty slot {v.sel_slot + 1}</b>" if v.box_uid else
                                  "<b>Bench</b>")
            self.b_slot_mount.setText(f"New slide with the {n} selected coverslip"
                                      f"{'s' if n != 1 else ''}" if n else
                                      "Select coverslips on the left to mount them here")
            self.b_slot_mount.setEnabled(n > 0)
        else:
            self.detail.setCurrentIndex(0)
            self._stats()

    def _stats(self):
        st = self.store
        n_s, n_c, n_in = len(st.slides), len(st.coverslips), len(st.inbox())
        boxes = "".join(f"<br>• {b['name']}: {len(st.slides_in(b['uid']))}/{b['slots']}"
                        + (f" – {b['location']}" if b.get("location") else "")
                        for b in st.boxes)
        mine = st.for_experiment(self.model.uid)
        exp = (f"<br><br><b>This experiment</b>: {len(mine)} coverslips, "
               f"{sum(1 for c in mine if c.get('slide'))} mounted") if mine else ""
        path = str(st.path) if st.path else ""
        if st.error:
            path += f"<br><span style='color:#ff6b6b'>{st.error}</span>"
        self.lbl_stats.setText(
            f"<b>Slide storage</b><br>{n_s} slides · {n_c} coverslips · {n_in} to mount"
            f"{boxes}{exp}<br><br><span style='color:#8a93a3'>Click a slide for its details. "
            f"Saved automatically in<br>{path}</span>")

    def _slide_cs(self):
        s = self.store.slide(self.view.sel_slide)
        if s is None:
            return []
        on = self.store.on_slide(s["uid"])
        return [on[k] for k in sorted(on)]

    def _fill_slide(self, s):
        self._sync = True
        try:
            if not self.ed_label.hasFocus():
                self.ed_label.setText(s.get("label", ""))
            self.lbl_where.setText(self.store.where(s) + (f"<br>{s['exp_title']}" if
                                                         s.get("exp_title") else ""))
            if not self.ed_date.hasFocus():
                self.ed_date.setText(s.get("date", ""))
            self.cb_medium.setCurrentText(s.get("medium", ""))
            self.sp_cap.setValue(int(s.get("capacity", 3)))
            if not self.ed_notes.hasFocus():
                self.ed_notes.setPlainText(s.get("notes", ""))
            on = self.store.on_slide(s["uid"])
            self.t_cs.clear()
            for k in range(int(s["capacity"])):
                c = on.get(k)
                if c is None:
                    it = QtWidgets.QListWidgetItem(f"{k + 1}   – free –")
                    it.setForeground(QtGui.QColor(120, 125, 135))
                    it.setData(ROLE, None)
                else:
                    line1 = " · ".join(x for x in (c.get("label"), c.get("s")) if x)
                    line2 = " · ".join(x for x in (c.get("c"), c.get("t")) if x)
                    it = QtWidgets.QListWidgetItem(cs_icon(c, self.color_by),
                                                   f"{k + 1}   {line1}\n      {line2}")
                    it.setData(ROLE, c["uid"])
                    it.setToolTip(cs_tooltip(c))
                self.t_cs.addItem(it)
                if c and c["uid"] == self.view.sel_cs:
                    it.setSelected(True)
                    self.t_cs.setCurrentItem(it)
            if self.view.sel_cs is None:
                self.t_cs.clearSelection()
        finally:
            self._sync = False
        self._cs_detail()

    def _cs_row(self):
        if self._sync:
            return
        sel = self.t_cs.selectedItems()
        it = sel[0] if sel else None
        self.view.sel_cs = it.data(ROLE) if it else None
        self.view.update()
        self._cs_detail()

    def _cs_detail(self):
        c = self.store.cs(self.view.sel_cs) if self.view.sel_cs else None
        self.lbl_cs.setVisible(c is not None)
        self.ed_cs_notes.setVisible(c is not None)
        if c is not None:
            self.lbl_cs.setText(cs_tooltip(c))
            if not self.ed_cs_notes.hasFocus():
                self.ed_cs_notes.setText(c.get("notes", ""))

    def _commit_slide(self):
        s = self.store.slide(self.view.sel_slide)
        if s is None or self._sync:
            return
        new = {"label": self.ed_label.text().strip() or s["label"],
               "date": self.ed_date.text().strip(), "medium": self.cb_medium.currentText().strip(),
               "notes": self.ed_notes.toPlainText()}
        if all(s.get(k, "") == v for k, v in new.items()):
            return
        self.store.checkpoint()
        s.update(new)
        self.store.changed.emit()

    def _commit_cs(self):
        c = self.store.cs(self.view.sel_cs)
        if c is None or c.get("notes", "") == self.ed_cs_notes.text().strip():
            return
        self.store.checkpoint()
        c["notes"] = self.ed_cs_notes.text().strip()
        self.store.changed.emit()

    def _cap_changed(self, n):
        s = self.store.slide(self.view.sel_slide)
        if s is None or self._sync or int(s["capacity"]) == n:
            return
        self.store.checkpoint()
        self.store.set_capacity(s["uid"], n)

    # ================================================================ actions
    def _on_tab(self, i):
        if self._sync or i < 0:
            return
        self.view.box_uid = self.tabs.tabData(i)
        self.view.sel_slide = self.view.sel_slot = self.view.sel_cs = None
        QtCore.QSettings().setValue("slides/box", self.view.box_uid or "")
        self._update_box_label()
        self.find(self.ed_find.text())
        self.view.relayout()
        self._show_detail()

    def select_box(self, uid):
        for i in range(self.tabs.count()):
            if self.tabs.tabData(i) == uid:
                self.tabs.setCurrentIndex(i)
                return

    def _color_changed(self):
        self.color_by = self.cb_color.currentData()
        QtCore.QSettings().setValue("slides/color_by", self.color_by)
        self._fill_inbox()
        self.view.update()
        self._show_detail()

    def _exp_toggled(self, on):
        self.only_exp = on
        QtCore.QSettings().setValue("slides/only_exp", on)
        self.view.update()

    def new_box(self):
        self.store.checkpoint()
        uid = self.store.add_box()
        self.select_box(uid)
        self.edit_box()
        return uid

    def edit_box(self):
        b = self.store.box(self.view.box_uid)
        if b is None:
            if not self.store.boxes:
                self.new_box()
            return
        d = BoxDialog(self, b)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return
        vals = d.values()
        self.store.checkpoint()
        lost = [s for s in self.store.slides if s.get("box") == b["uid"] and
                int(s.get("slot") or 0) >= vals["slots"]]
        b.update({k: v for k, v in vals.items() if k not in ("slots", "cols")})
        self.store.resize_box(b["uid"], vals["slots"], vals["cols"])
        if lost:
            self.win.status(f"{len(lost)} slide(s) did not fit any more and are on the bench",
                            "warn", 6000)

    def delete_box(self):
        b = self.store.box(self.view.box_uid)
        if b is None:
            return
        n = len(self.store.slides_in(b["uid"]))
        if n and QtWidgets.QMessageBox.question(
                self, "Delete box", f"Delete '{b['name']}'? Its {n} slides go to the bench.") \
                != QtWidgets.QMessageBox.Yes:
            return
        self.store.checkpoint()
        self.store.delete_box(b["uid"])

    def new_slide_at(self, slot, mount_selected=None):
        """New slide in this slot (bench: at the end); takes the selected coverslips."""
        uids = self.inbox.selected_uids()
        if mount_selected is None:
            mount_selected = bool(uids)
        self.store.checkpoint()
        box = self.view.box_uid
        if mount_selected and uids:
            new = self.store.auto_mount(uids, self.store.settings.get("capacity"), box,
                                        "", slot if box else None)
            if new:
                self.view.sel_slide, self.view.sel_slot = new[0], None
                self.win.status(f"{len(uids)} coverslips on {len(new)} new slide"
                                f"{'s' if len(new) != 1 else ''}", "ok", 4000)
            return new
        exp = self.model
        uid = self.store.add_slide(box, slot if box else None, exp_uid=exp.uid,
                                   exp_title=exp.title)
        self.view.sel_slide, self.view.sel_slot = uid, None
        self.refresh()
        return [uid]

    def mount_dialog(self):
        uids = self.inbox.selected_uids() or [c["uid"] for c in self.store.inbox()
                                               if c.get("exp_uid") == self.model.uid] or \
            [c["uid"] for c in self.store.inbox()]
        if not uids:
            self.win.status("Nothing to mount – make coverslips from wells first (Plates)",
                            "warn", 5000)
            return []
        if not self.store.boxes:
            self.store.add_box()
        d = MountDialog(self, uids)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return []
        self.store.checkpoint()
        new = d.run()
        if new:
            s = self.store.slide(new[0])
            self.select_box(s.get("box"))
            self.view.sel_slide = new[0]
            self.refresh()
            self.win.status(f"{len(uids)} coverslips on {len(new)} slides", "ok", 5000)
        return new

    def mount_here(self):
        uids = self.inbox.selected_uids()
        s = self.store.slide(self.view.sel_slide)
        if not uids or s is None:
            self.win.status("Select coverslips on the left and a slide in the box", "warn", 5000)
            return []
        self.store.checkpoint()
        placed = self.store.mount(uids, s["uid"])
        if len(placed) < len(uids):
            self.win.status(f"{len(placed)} placed – the slide is full", "warn", 5000)
        return placed

    def unmount(self, uids):
        uids = [u for u in uids if u]
        if not uids:
            return
        self.store.checkpoint()
        self.store.unmount(uids)
        self.view.sel_cs = None

    def _from_wells(self):
        lb = getattr(self.win, "labbook", None)
        if lb is not None:
            lb.show_entry()
        self.page.set_section("plates")

    def new_coverslips(self):
        """'+ Coverslips…': coverslips without a plate plan (sample, condition, staining)."""
        dlg = CoverslipDialog(self)
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return []
        return self.add_coverslips(dlg.values())

    def add_coverslips(self, v):
        self.store.checkpoint()
        if v.get("save_lib") and v["stain"]:
            self._to_library(v["t"], v["t_color"], v["stain"])
        n = max(1, int(v.get("n", 1)))
        base = (v.get("label") or "").strip() or _abbrev(v.get("s") or v.get("t") or "CS")
        made = []
        for k in range(n):
            lab = base if n == 1 else f"{base}/{k + 1}"
            c = {"uid": _new_uid(), "label": lab, "slide": None, "pos": None, "exp_uid": "",
                 "exp_title": v.get("exp_title", ""), "exp_date": v.get("exp_date", ""),
                 "plate": "", "well": "", "notes": v.get("notes", ""), "created": _stamp(),
                 "manual": True}
            c.update({k2: v.get(k2, "") for k2 in ("s", "c", "t", "s_color", "c_color",
                                                   "t_color")})
            c["stain"] = [dict(i) for i in v.get("stain") or []]
            self.store.coverslips.append(c)
            made.append(c["uid"])
        self.store.changed.emit()
        self.refresh()
        for i in range(self.inbox.count()):
            it = self.inbox.item(i)
            it.setSelected(it.data(ROLE) in made)
        self.win.status(f"{n} coverslip{'s' if n != 1 else ''} ready to mount \u2013 drag "
                        "them onto a slide or 'Mount…'", "ok", 6000)
        return made

    def edit_coverslips(self, uids):
        cs = [c for c in (self.store.cs(u) for u in uids or []) if c is not None]
        if not cs:
            self.win.status("Select coverslips first (left list or on a slide)", "warn", 4000)
            return False
        dlg = CoverslipDialog(self, cs)
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return False
        return self.apply_edit(cs, dlg.values())

    def apply_edit(self, cs, v):
        self.store.checkpoint()
        if v.get("save_lib") and v["stain"]:
            self._to_library(v["t"], v["t_color"], v["stain"])
        for c in cs:
            for k in ("s", "c", "t", "s_color", "c_color", "t_color", "exp_title", "exp_date"):
                if k in v:
                    c[k] = v[k]
            c["stain"] = [dict(i) for i in v.get("stain") or []]
            if len(cs) == 1:
                if v.get("label"):
                    c["label"] = v["label"]
                c["notes"] = v.get("notes", "")
            c["manual"] = True            # no longer follows the plate plan
        self.store.changed.emit()
        self.refresh()
        return True

    def _to_library(self, name, color, items):
        if not name:
            return
        lib = self.store.library["stainings"]
        e = next((x for x in lib if x.get("name", "").lower() == name.lower()), None)
        if e is None:
            lib.append({"name": name, "color": color or "#888888",
                        "items": [dict(i) for i in items]})
        else:
            e["items"] = [dict(i) for i in items]
            if color:
                e["color"] = color

    def remove_coverslips(self):
        uids = self.inbox.selected_uids()
        if not uids:
            return
        self.store.checkpoint()
        self.store.delete_coverslips(uids)
        self.win.status(f"{len(uids)} coverslip(s) removed (Ctrl+Z brings them back)", "ok",
                        5000)

    def delete_slide(self, uid):
        s = self.store.slide(uid)
        if s is None:
            return
        self.store.checkpoint()
        self.store.delete_slide(uid)
        self.view.sel_slide = self.view.sel_cs = None
        self.win.status(f"Slide {s['label']} deleted – its coverslips are back in 'To mount' "
                        "(Ctrl+Z undoes)", "ok", 6000)

    def drop_coverslips(self, uids, target):
        self.store.checkpoint()
        if target[0] == "pos":
            placed = self.store.mount(uids, target[1], target[2])
            self.view.sel_slide = target[1]
        elif target[0] == "slide":
            placed = self.store.mount(uids, target[1])
            self.view.sel_slide = target[1]
        else:
            new = self.store.auto_mount(uids, self.store.settings.get("capacity"),
                                        self.view.box_uid, "", target[1] if self.view.box_uid
                                        else None)
            placed = uids
            self.view.sel_slide = new[0] if new else None
        if len(placed) < len(uids):
            self.win.status(f"{len(uids) - len(placed)} coverslip(s) did not fit – the slide "
                            "is full", "warn", 5000)
        self.view.sel_cs = uids[0] if len(uids) == 1 else None
        self._show_detail()

    def drop_slide(self, uid, target):
        s = self.store.slide(uid)
        if s is None:
            return
        self.store.checkpoint()
        if target[0] == "slot":
            if self.view.box_uid is None:
                self.store.move_slide(uid, None, None)
            else:
                self.store.move_slide(uid, self.view.box_uid, target[1])
        elif target[0] == "slide" and target[1] != uid:
            other = self.store.slide(target[1])
            if other.get("box") is not None:
                self.store.move_slide(uid, other["box"], other["slot"])
        self.view.sel_slide = uid
        self._show_detail()

    def _slide_to_box(self, uid, box_uid):
        s = self.store.slide(uid)
        if s is None:
            return
        self.store.checkpoint()
        if box_uid is None:
            self.store.move_slide(uid, None, None)
        else:
            free = self.store.free_slots(box_uid)
            if not free:
                self.win.status("This box is full", "warn", 4000)
                return
            self.store.move_slide(uid, box_uid, free[0])
        self.win.status(f"{s['label']} → {self.store.where(s)}", "ok", 4000)

    def _fill_move_menu(self):
        m = self.move_menu
        m.clear()
        uid = self.view.sel_slide
        for b in self.store.boxes:
            free = len(self.store.free_slots(b["uid"]))
            a = m.addAction(f"{b['name']}  ({free} free)",
                            lambda b=b: self._slide_to_box(uid, b["uid"]))
            a.setEnabled(free > 0)
        m.addAction("On the bench", lambda: self._slide_to_box(uid, None))

    def context_menu(self, h, gpos):
        m = QtWidgets.QMenu(self)
        if h[0] == "slot":
            m.addAction("New slide here", lambda: self.new_slide_at(h[1], mount_selected=False))
            n = len(self.inbox.selected_uids())
            if n:
                m.addAction(f"New slide with the {n} selected coverslips",
                            lambda: self.new_slide_at(h[1], mount_selected=True))
        elif h[0] in ("slide", "cs"):
            s = h[1]
            if h[0] == "cs" and h[3] is not None:
                m.addAction(f"Unmount {h[3].get('label', '')}", lambda: self.unmount([h[3]["uid"]]))
                m.addAction(f"Edit {h[3].get('label', '')}\u2026",
                            lambda: self.edit_coverslips([h[3]["uid"]]))
            n = len(self.inbox.selected_uids())
            if n:
                m.addAction(f"Mount the {n} selected coverslips here", self.mount_here)
            m.addAction("Rename…", lambda: (self.ed_label.setFocus(), self.ed_label.selectAll()))
            mv = m.addMenu("Move to")
            for b in self.store.boxes:
                a = mv.addAction(b["name"], lambda b=b: self._slide_to_box(s["uid"], b["uid"]))
                a.setEnabled(bool(self.store.free_slots(b["uid"])))
            mv.addAction("On the bench", lambda: self._slide_to_box(s["uid"], None))
            m.addAction("Copy info", self.copy_slide)
            m.addSeparator()
            m.addAction("Unmount all", lambda: self.unmount(
                [c["uid"] for c in self.store.on_slide(s["uid"]).values()]))
            m.addAction("Delete slide", lambda: self.delete_slide(s["uid"]))
        else:
            return
        m.exec(gpos)

    def copy_slide(self):
        s = self.store.slide(self.view.sel_slide)
        if s is None:
            return ""
        lines = [f"{s['label']} – {self.store.where(s)}" + (f" – {s['medium']}" if
                                                          s.get("medium") else "")]
        if s.get("exp_title"):
            lines.append(s["exp_title"])
        on = self.store.on_slide(s["uid"])
        for k in sorted(on):
            c = on[k]
            parts = [x for x in (c.get("plate"), short_well(c.get("well")), c.get("s"),
                                 c.get("c"), c.get("t")) if x]
            lines.append(f"  {k + 1}: " + " · ".join(parts))
        txt = "\n".join(lines)
        QtWidgets.QApplication.clipboard().setText(txt)
        self.win.status("Slide info copied", "ok", 3000)
        return txt

    # ================================================================ search
    def find(self, text):
        hits = self.store.search(text) if self.store else []
        self._last_find = hits
        self.view.matches = set(hits)
        if text.strip():
            per = {}
            for u in hits:
                s = self.store.slide(u)
                b = self.store.box(s.get("box"))
                per[b["name"] if b else "bench"] = per.get(b["name"] if b else "bench", 0) + 1
            self.lbl_find.setText(f"{len(hits)} found" + (" (" + ", ".join(
                f"{k}: {v}" for k, v in per.items()) + ")" if per else "") +
                ("  · Enter: next" if hits else ""))
        else:
            self.lbl_find.setText("")
        self.view.update()
        return hits

    def find_next(self):
        hits = self._last_find
        if not hits:
            return
        cur = self.view.sel_slide
        i = (hits.index(cur) + 1) % len(hits) if cur in hits else 0
        s = self.store.slide(hits[i])
        self.select_box(s.get("box"))
        self.view.sel_slide, self.view.sel_slot, self.view.sel_cs = s["uid"], None, None
        self.view.update()
        self._show_detail()
        for _i, rect, sl in self.view._geom:
            if sl is not None and sl["uid"] == s["uid"]:
                self.scroll.ensureVisible(int(rect.center().x()), int(rect.center().y()), 50, 80)

    # ================================================================ settings
    def set_prefix(self):
        cur = self.store.settings.get("prefix", "")
        txt, ok = QtWidgets.QInputDialog.getText(
            self, "Slide labels", "Prefix of new slide labels (empty: the initials of the "
            "author):", text=cur)
        if ok:
            self.store.settings["prefix"] = txt.strip()
            self.store.changed.emit()
            self.win.status(f"Next slide label: {self.store.next_label()}", "ok", 4000)

    def storage_file(self):
        path = str(self.store.path)
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("Slide storage file")
        box.setText(f"Your slides, coverslips and the library are saved in<br><b>{path}</b>"
                    "<br><br>Keep it in your private OneDrive so that it is the same on every computer. A "
                    "daily backup is kept in the 'backups' folder next to it.")
        b_move = box.addButton("Use another file…", QtWidgets.QMessageBox.ActionRole)
        box.addButton(QtWidgets.QMessageBox.Close)
        box.exec()
        if box.clickedButton() is b_move:
            new, _ = QtWidgets.QFileDialog.getSaveFileName(
                self, "Slide storage file", path, "DOMA lab storage (*.json)",
                options=QtWidgets.QFileDialog.DontConfirmOverwrite)
            if new:
                from .labstore import is_work_cloud
                if is_work_cloud(new):
                    QtWidgets.QMessageBox.warning(
                        self, "Slide storage file",
                        "This folder is in a work / university OneDrive. Your slide storage "
                        "stays personal \u2013 please choose a folder in your private OneDrive or on "
                        "this computer.")
                    return
                self.use_file(new)

    def use_file(self, new):
        """Switches to another storage file: loads it if it exists, else saves there."""
        from pathlib import Path
        new = Path(new)
        self.store.flush()
        QtCore.QSettings().setValue("labstore/path", str(new))
        if new.exists():
            self.store.load(new)
        else:
            self.store.path = new
            self.store.save()
        self.refresh()
        self.win.status(f"Slide storage: {new}", "ok", 6000)

    def open_folder(self):
        if self.store.path:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self.store.path.parent)))

    # ================================================================ drag pixmaps
    def drag_pixmap(self, uids):
        cs = [c for c in (self.store.cs(u) for u in uids[:5]) if c]
        r = 16
        w = int(2 * r + 4 + (len(cs) - 1) * r * 1.1)
        pm = QtGui.QPixmap(w * 2, (2 * r + 6) * 2)
        pm.setDevicePixelRatio(2)
        pm.fill(Qt.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        for i, c in enumerate(cs):
            draw_coverslip(p, QPointF(r + 2 + i * r * 1.1, r + 2), r, c, self.color_by,
                           label=False, ghost=True)
        if len(uids) > 1:
            f = QtGui.QFont()
            f.setPixelSize(11)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QtGui.QColor(255, 255, 255))
            p.setBrush(QtGui.QColor(44, 93, 143))
            p.drawRoundedRect(QRectF(0, 0, 22, 15), 7, 7)
            p.drawText(QRectF(0, 0, 22, 15), Qt.AlignCenter, str(len(uids)))
        p.end()
        return pm

    def slide_pixmap(self, uid):
        s = self.store.slide(uid)
        w, h = 150, 50
        pm = QtGui.QPixmap(w * 2, h * 2)
        pm.setDevicePixelRatio(2)
        pm.fill(Qt.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setOpacity(0.85)
        p.setPen(QtGui.QPen(QtGui.QColor(79, 143, 216), 2))
        p.setBrush(QtGui.QColor(206, 220, 230))
        p.drawRoundedRect(QRectF(1, 1, w - 2, h - 2), 3, 3)
        p.setBrush(QtGui.QColor(244, 245, 247))
        p.drawRect(QRectF(2, 2, w * LABEL_W, h - 4))
        f = QtGui.QFont()
        f.setPixelSize(10)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QtGui.QColor(20, 20, 24))
        p.drawText(QRectF(4, 4, w * LABEL_W, h - 8), Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                   s["label"] if s else "")
        if s:
            lab = w * LABEL_W
            on = self.store.on_slide(uid)
            n = int(s["capacity"])
            step = (w - lab) / n
            r = min(h * 0.36, step * 0.42)
            for k in range(n):
                c = on.get(k)
                if c:
                    draw_coverslip(p, QPointF(lab + step * (k + 0.5), h / 2), r, c,
                                   self.color_by, label=False, ghost=True)
        p.end()
        return pm
