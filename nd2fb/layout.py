"""Free figure layout: place the panels of a figure anywhere on a page.

The Figure mode lays panels out in rows (PDF export). The Layout editor takes the same
panels (every channel, merge and zoom panel of every row) and lets you arrange them freely:
drag, resize (aspect ratio kept), snap to a grid and to the edges of other panels, align
and distribute, add text and panel letters (A, B, C ...), several pages, page sizes for
journals (single / 1.5 / double column) or A4 / Letter / slides.

Panels keep everything they have in the PDF: original pixels, channel title, scale bar and
annotations. Export: PDF (vector text, lossless pictures), PowerPoint (editable, via
pptx_export) and PNG / TIFF.

The layout is stored with its figure in the project ('layout' of the figure). Panels are
referenced by the row (spec uid) and the kind of panel (channel index, 'comp', 'zoom'),
so it follows changes of contrast, crop, annotations ... made in the Figure mode."""

import copy
import json
import math
import threading
import traceback
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import QPointF, QRectF, Qt, Signal

from . import annotate
from .core import (column_layout, default_output_dir, draw_scalebar, fit_text,
                   pixel_repeat_factor, render_spec_panels, safe_name, scalebar_geom)
from .icons import icon

MM_PER_IN = 25.4
PT_MM = MM_PER_IN / 72.0            # one point in mm
PAGE_GAP = 18.0                     # mm between pages in the editor
MIME_PANEL = "application/x-doma-layout-panel"
PREVIEW_PX = 900                    # panel pictures in the editor (export: full resolution)

PAGE_PRESETS = [
    ("a4p", "A4 portrait", 210.0, 297.0),
    ("a4l", "A4 landscape", 297.0, 210.0),
    ("letterp", "US Letter portrait", 215.9, 279.4),
    ("letterl", "US Letter landscape", 279.4, 215.9),
    ("col1", "Journal: single column (85 mm)", 85.0, 120.0),
    ("col15", "Journal: 1.5 columns (114 mm)", 114.0, 150.0),
    ("col2", "Journal: double column (178 mm)", 178.0, 230.0),
    ("slide", "Slide 16:9", 338.7, 190.5),
    ("custom", "Custom size", None, None),
]
PRESET_BY = {k: (lab, w, h) for k, lab, w, h in PAGE_PRESETS}


def default_layout():
    return {"version": 1, "page": {"preset": "a4p", "w": 210.0, "h": 297.0},
            "margin": 10.0, "grid": 5.0, "snap": True, "show_grid": True,
            "title_pt": 6.0, "sb_pt": 7.0, "gap": 1.0, "n_pages": 1, "items": [],
            "next_id": 1}


def normalized(lay):
    """A stored layout with all keys (older / damaged data get defaults)."""
    d = default_layout()
    if isinstance(lay, dict):
        for k, v in lay.items():
            if k in d:
                d[k] = v
    pg = d["page"] if isinstance(d["page"], dict) else {}
    d["page"] = {"preset": pg.get("preset", "a4p"),
                 "w": float(pg.get("w") or 210.0), "h": float(pg.get("h") or 297.0)}
    d["items"] = [dict(it) for it in d.get("items") or [] if isinstance(it, dict)
                  and it.get("type") in ("panel", "text")]
    d["n_pages"] = max(1, int(d.get("n_pages") or 1),
                       1 + max([int(it.get("page", 0)) for it in d["items"]] + [0]))
    nid = max([int(it.get("id", 0)) for it in d["items"]] + [0]) + 1
    d["next_id"] = max(int(d.get("next_id") or 1), nid)
    for it in d["items"]:
        if "id" not in it:
            it["id"] = d["next_id"]
            d["next_id"] += 1
    return d


def kind_key(kind):
    """JSON-safe key of a panel kind (channel index / 'comp' / 'zoom')."""
    return str(kind)


def letter(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


_FONT_FAMILY = None


def font_family():
    """The font of the PDF (matplotlib's DejaVu Sans), so the editor shows the same sizes."""
    global _FONT_FAMILY
    if _FONT_FAMILY is None:
        _FONT_FAMILY = ""
        try:
            import matplotlib
            base = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
            fams = []
            for f in ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"):
                i = QtGui.QFontDatabase.addApplicationFont(str(base / f))
                if i >= 0:
                    fams += QtGui.QFontDatabase.applicationFontFamilies(i)
            _FONT_FAMILY = fams[0] if fams else ""
        except Exception:
            traceback.print_exc()
    return _FONT_FAMILY


def make_font(bold=False):
    f = QtGui.QFont(font_family()) if font_family() else QtGui.QFont()
    f.setPixelSize(100)
    f.setBold(bool(bold))
    return f


def text_size_mm(text, pt, bold=False):
    """(width, height) in mm of a text line at pt points."""
    fm = QtGui.QFontMetricsF(make_font(bold))
    k = pt * PT_MM / 100.0
    return fm.horizontalAdvance(text or " ") * k, fm.height() * k


def draw_text_mm(p, text, pt, bold, color, x, y, align="left", valign="top", max_w=None):
    """Text in a painter whose units are mm. (x, y): anchor point."""
    f = make_font(bold)
    fm = QtGui.QFontMetricsF(f)
    k = pt * PT_MM / 100.0
    if k <= 0:
        return
    if max_w:
        text = fm.elidedText(text, Qt.ElideRight, max_w / k)
    w = fm.horizontalAdvance(text) / 1.0
    h = fm.height()
    p.save()
    p.translate(x, y)
    p.scale(k, k)
    p.setFont(f)
    p.setPen(QtGui.QColor(color))
    x0 = {"left": 0.0, "center": -w / 2, "right": -w}[align]
    y0 = {"top": 0.0, "center": -h / 2, "bottom": -h}[valign]
    p.drawText(QRectF(x0, y0, w + 2, h), Qt.AlignLeft | Qt.AlignTop, text)
    p.restore()


def qcolor_of(rgb):
    if rgb is None:
        return QtGui.QColor(0, 0, 0)
    if isinstance(rgb, str):
        return QtGui.QColor(rgb)
    r, g, b = [float(v) for v in rgb[:3]]
    return QtGui.QColor(int(r * 255), int(g * 255), int(b * 255))


def qimage_of(rgb):
    a = np.ascontiguousarray(rgb[..., :3])
    h, w = a.shape[:2]
    img = QtGui.QImage(a.data, w, h, 3 * w, QtGui.QImage.Format_RGB888)
    return img.copy()


# ====================================================================== panel sources
class PanelSources:
    """Pictures of every panel of the figure's rows: {(uid, kind_key): source}."""

    def __init__(self):
        self.by_key = {}
        self.rows = []          # [(uid, caption, [kind_key, ...])] in figure order
        self.specs = {}         # uid -> spec

    def set(self, specs, rendered):
        self.by_key.clear()
        self.rows = []
        self.specs = {}
        for sp, panels in zip(specs, rendered):
            uid = sp.get("uid")
            self.specs[uid] = sp
            keys = []
            for pn in panels or []:
                k = kind_key(pn["kind"])
                src = dict(pn)
                src["uid"] = uid
                src["image"] = qimage_of(pn["rgb"])
                h, w = pn["rgb"].shape[:2]
                src["aspect"] = h / max(w, 1)
                src["shape"] = (h, w)
                self.by_key[(uid, k)] = src
                keys.append(k)
            self.rows.append((uid, sp.get("caption") or Path(sp.get("file", "")).name, keys))

    def get(self, uid, k):
        return self.by_key.get((uid, kind_key(k)))


def render_sources(specs, pool, cache, max_px, sb_all=False, cancel=None):
    out = []
    for sp in specs:
        if cancel is not None and cancel.is_set():
            break
        try:
            out.append(render_spec_panels(sp, pool, cache=cache, max_px=max_px, sb_all=sb_all))
        except Exception:
            traceback.print_exc()
            out.append([])
    return out


def scalebar_of(item, src):
    """Scale bar settings a placed panel shows."""
    base = src.get("scalebar") or {"on": False}
    want = item.get("sb")
    if want is None:
        return base
    full = dict(src.get("scalebar_spec") or base)
    if "um" not in full:
        return {"on": False}
    return dict(full, on=bool(want))


def title_of(item, src):
    t = item.get("title_text")
    return src.get("title", "") if t in (None, "") else str(t)


# ====================================================================== auto arrangement
def auto_arrange(specs_rows, sources, lay):
    """Panels in rows like the PDF (same columns), flowing over pages. Returns the items."""
    pw, ph = lay["page"]["w"], lay["page"]["h"]
    mg, gap = float(lay["margin"]), float(lay["gap"])
    title_h = lay["title_pt"] * PT_MM * 1.45
    cap_pt = 7.0
    cap_h = cap_pt * PT_MM * 1.5
    specs = [sp for sp in specs_rows if any(sources.get(sp.get("uid"), k)
                                            for k in _kinds(sp, sources))]
    if not specs:
        return []
    # the columns of the PDF (channels of the same name share a column)
    shown = [dict(sp) for sp in specs]
    ncols, colpos = column_layout(shown, "auto")
    side = (pw - 2 * mg - (ncols - 1) * gap) / max(ncols, 1)
    items, nid = [], int(lay.get("next_id", 1))
    page, y = 0, mg
    sec_pt = 9.0
    sec_h = sec_pt * PT_MM * 1.9
    cur_sec = None
    for i, sp in enumerate(specs):
        uid = sp.get("uid")
        keys = _kinds(sp, sources)
        row_h = cap_h + title_h + side + gap * 2
        sec = (sp.get("_section_title") or "").strip()
        new_sec = bool(sec) and sec != cur_sec
        if y + row_h + (sec_h if new_sec else 0) > ph - mg and y > mg:
            page += 1
            y = mg
        if new_sec:                         # section heading, as in the PDF
            items.append({"type": "text", "id": nid, "page": page, "x": mg, "y": y,
                          "text": sec, "pt": sec_pt, "bold": True, "color": "#000000"})
            nid += 1
            y += sec_h
        cur_sec = sec or cur_sec
        items.append({"type": "text", "id": nid, "page": page, "x": mg, "y": y,
                      "text": sp.get("caption") or "", "pt": cap_pt, "bold": False,
                      "color": "#000000"})
        nid += 1
        y += cap_h + title_h
        cols = colpos[i] if i < len(colpos) else list(range(len(keys)))
        for k, key in enumerate(keys):
            c = cols[k] if k < len(cols) else k
            src = sources.get(uid, key)
            items.append({"type": "panel", "id": nid, "page": page, "uid": uid, "kind": key,
                          "x": round(mg + c * (side + gap), 3), "y": round(y, 3),
                          "w": round(side, 3), "title": True, "sb": None})
            nid += 1
            _ = src
        y += side + gap * 2
    lay["next_id"] = nid
    lay["n_pages"] = max(int(lay.get("n_pages", 1)), page + 1)
    return items


def _kinds(sp, sources):
    for row in sources.rows:
        if row[0] == sp.get("uid"):
            return list(row[2])
    return []


# ====================================================================== export
def layout_figures(lay, sources, min_dpi=0, for_slides=False):
    """matplotlib figures of the layout pages (one per page), for PDF / PNG / PowerPoint.
    sources: PanelSources with full-resolution pictures."""
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from .pptx_export import spec_note
    pw, ph = lay["page"]["w"], lay["page"]["h"]
    W, H = pw / MM_PER_IN, ph / MM_PER_IN
    tpt, sbpt = float(lay["title_pt"]), float(lay["sb_pt"])
    n_pages = int(lay.get("n_pages", 1))
    missing = 0
    for pg in range(n_pages):
        fig = Figure(figsize=(W, H))
        rend = FigureCanvasAgg(fig).get_renderer()
        for z, it in enumerate(lay["items"]):       # list order = stacking order
            if int(it.get("page", 0)) != pg:
                continue
            if it["type"] == "text":
                if not str(it.get("text", "")).strip():
                    continue
                fig.text(float(it["x"]) / pw, 1 - float(it["y"]) / ph, str(it["text"]),
                         fontsize=float(it.get("pt", 10)), color=it.get("color", "#000000"),
                         fontweight="bold" if it.get("bold") else "normal", ha="left",
                         va="top", zorder=10 + z)
                continue
            src = sources.get(it["uid"], it["kind"])
            if src is None:
                missing += 1
                continue
            rgb, px_um = src["rgb"], src["px_um"]
            h, w = rgb.shape[:2]
            wi = float(it["w"])
            hi = wi * h / max(w, 1)
            side_in = wi / MM_PER_IN
            if min_dpi and not for_slides:
                f = pixel_repeat_factor(rgb.shape[:2], side_in, min_dpi)
                if f > 1:
                    rgb = np.repeat(np.repeat(rgb, f, axis=0), f, axis=1)
                    px_um = px_um / f
                    h, w = rgb.shape[:2]
            ax = fig.add_axes([float(it["x"]) / pw, 1 - (float(it["y"]) + hi) / ph,
                               wi / pw, hi / ph])
            ax.set_zorder(10 + z)
            sp = sources.specs.get(it["uid"]) or {}
            ax._doma = {"note": spec_note(sp, src["px_um"]) if sp else None,
                        "col_gap": 0.04, "title": title_of(it, src)}
            ax.imshow(rgb, interpolation="none", aspect="auto")
            if it.get("title", True) and title_of(it, src):
                col = src.get("title_color")
                if col is not None:
                    t = ax.set_title(title_of(it, src), fontsize=tpt, pad=1.5, color=col,
                                     fontweight="bold")
                else:
                    t = ax.set_title(title_of(it, src), fontsize=tpt, pad=1.5)
                fit_text(t, side_in + 0.03, rend, fig.dpi, min_fs=tpt)
            ax.axis("off")
            annots = src.get("annots") or []
            if annots:
                annotate.draw_mpl(ax, annots, src["box"], w, h, src["kind"], side_in,
                                  sp.get("roi"))
            draw_scalebar(ax, w, h, px_um, scalebar_of(it, src), fontsize=sbpt,
                          lw=2.0 * sbpt / 7.0)
            ax.set_xlim(-0.5, w - 0.5)
            ax.set_ylim(h - 0.5, -0.5)
        yield fig, missing


# ====================================================================== scene items
class PageItem(QtWidgets.QGraphicsRectItem):
    def __init__(self, editor, index):
        super().__init__()
        self.editor = editor
        self.index = index
        self.setZValue(-100)
        self.setAcceptedMouseButtons(Qt.NoButton)

    def paint(self, p, opt, widget=None):
        r = self.rect()
        p.setPen(Qt.NoPen)
        p.setBrush(QtGui.QColor(0, 0, 0, 90))
        p.drawRect(r.translated(1.2, 1.6))
        p.setBrush(QtGui.QColor(255, 255, 255))
        p.drawRect(r)
        lay = self.editor.lay
        if lay.get("show_grid"):
            g = float(lay.get("grid") or 0)
            lod = opt.levelOfDetailFromTransform(p.worldTransform())
            if g > 0 and g * lod >= 6:
                pen = QtGui.QPen(QtGui.QColor(205, 212, 224), 0)
                pen.setCosmetic(True)
                p.setPen(pen)
                x = r.left() + g
                while x < r.right() - 1e-6:
                    p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
                    x += g
                y = r.top() + g
                while y < r.bottom() - 1e-6:
                    p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
                    y += g
        mg = float(lay.get("margin") or 0)
        if mg > 0:
            pen = QtGui.QPen(QtGui.QColor(120, 160, 230), 0, Qt.DashLine)
            pen.setCosmetic(True)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRect(r.adjusted(mg, mg, -mg, -mg))
        # page number below the page
        draw_text_mm(p, f"Page {self.index + 1}", 9, False, "#9aa3b2", r.left(),
                     r.bottom() + 2.0)


class LayoutItem(QtWidgets.QGraphicsObject):
    """Base: a panel or a text, geometry in mm (data dict is the stored item)."""
    HANDLE = 2.2      # mm at 100 % (scaled with the view so it stays usable)

    def __init__(self, editor, data):
        super().__init__()
        self.editor = editor
        self.data = data
        self.setFlag(QtWidgets.QGraphicsItem.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.sync()

    def page_origin(self):
        return self.editor.page_origin(int(self.data.get("page", 0)))

    def sync(self):
        o = self.page_origin()
        self.prepareGeometryChange()
        self.setPos(o.x() + float(self.data["x"]), o.y() + float(self.data["y"]))
        self.update()

    def content_rect(self):
        """Rect (item coordinates) that snaps / aligns: the picture or the text box."""
        return QRectF(0, 0, 10, 10)

    def scene_content_rect(self):
        return self.content_rect().translated(self.pos())

    def handle_size(self):
        v = self.editor.view
        s = v.transform().m11() if v is not None else 1.0
        return max(0.8, 9.0 / max(s, 1e-6))

    def handle_rect(self):
        return None

    def boundingRect(self):
        r = self.content_rect()
        hs = self.handle_size()
        return r.adjusted(-hs, -hs - self.extra_top(), hs, hs)

    def extra_top(self):
        return 0.0

    def paint_selection(self, p):
        if not self.isSelected():
            return
        pen = QtGui.QPen(QtGui.QColor(60, 140, 255), 0)
        pen.setCosmetic(True)
        pen.setWidthF(1.6)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRect(self.content_rect())
        hr = self.handle_rect()
        if hr is not None:
            p.setBrush(QtGui.QColor(60, 140, 255))
            pen = QtGui.QPen(QtGui.QColor(255, 255, 255), 0)
            pen.setCosmetic(True)
            p.setPen(pen)
            p.drawRect(hr)


class PanelItem(LayoutItem):
    def source(self):
        return self.editor.sources.get(self.data["uid"], self.data["kind"])

    def aspect(self):
        src = self.source()
        if src is not None:
            return src["aspect"]
        return float(self.data.get("aspect", 1.0) or 1.0)

    def content_rect(self):
        w = float(self.data["w"])
        return QRectF(0, 0, w, w * self.aspect())

    def extra_top(self):
        return self.editor.lay["title_pt"] * PT_MM * 1.6 if self.data.get("title", True) else 0

    def handle_rect(self):
        r = self.content_rect()
        hs = self.handle_size()
        return QRectF(r.right() - hs / 2, r.bottom() - hs / 2, hs, hs)

    def paint(self, p, opt, widget=None):
        r = self.content_rect()
        src = self.source()
        lay = self.editor.lay
        if src is None:
            p.setPen(QtGui.QPen(QtGui.QColor(200, 80, 80), 0, Qt.DashLine))
            p.setBrush(QtGui.QColor(245, 235, 235))
            p.drawRect(r)
            msg = "Loading …" if self.editor.loading else "Panel no longer in the figure"
            draw_text_mm(p, msg, 7, False, "#a04040", r.center().x(), r.center().y(),
                         "center", "center", max_w=r.width() - 2)
            self.paint_selection(p)
            return
        img = src["image"]
        lod = opt.levelOfDetailFromTransform(p.worldTransform())
        scale = r.width() * lod / max(img.width(), 1)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, scale < 1.0)
        p.drawImage(r, img)
        h, w = src["shape"]
        s = r.width() / max(w, 1)
        # annotations (image pixels -> mm)
        if src.get("annots"):
            sp = self.editor.sources.specs.get(self.data["uid"]) or {}
            p.save()                    # in image pixels (draw_qt's minimum widths)
            p.scale(s, s)
            annotate.draw_qt(p, src["annots"], src["box"], w, h, src["kind"], 0.0, 0.0, 1.0,
                             roi=sp.get("roi"), clip=QRectF(0, 0, w, h))
            p.restore()
        # scale bar (same geometry as the PDF)
        sb = scalebar_of(self.data, src)
        g = scalebar_geom(w, h, src["px_um"], sb) if sb.get("on") else None
        if g is not None:
            x0, x1, yb, ty, below = g
            sbpt = float(lay["sb_pt"])
            col = QtGui.QColor(sb.get("color", "white"))
            pen = QtGui.QPen(col, 2.0 * sbpt / 7.0 * PT_MM)
            pen.setCapStyle(Qt.FlatCap)
            p.setPen(pen)
            p.drawLine(QPointF(x0 * s, yb * s), QPointF(x1 * s, yb * s))
            draw_text_mm(p, f"{sb['um']:g} µm", sbpt, False, col, (x0 + x1) / 2 * s,
                         ty * s, "center", "top" if below else "bottom")
        if self.data.get("title", True):
            t = title_of(self.data, src)
            col = src.get("title_color")
            draw_text_mm(p, t, lay["title_pt"], col is not None,
                         qcolor_of(col) if col is not None else QtGui.QColor(0, 0, 0),
                         r.center().x(), -1.5 * PT_MM, "center", "bottom",
                         max_w=r.width() + 1.0)
        self.paint_selection(p)


class TextItem(LayoutItem):
    def content_rect(self):
        w, h = text_size_mm(str(self.data.get("text") or " "), float(self.data.get("pt", 10)),
                            self.data.get("bold"))
        return QRectF(0, 0, max(w, 2.0), h)

    def paint(self, p, opt, widget=None):
        t = str(self.data.get("text") or "")
        if t:
            draw_text_mm(p, t, float(self.data.get("pt", 10)), self.data.get("bold"),
                         self.data.get("color", "#000000"), 0, 0)
        else:
            pen = QtGui.QPen(QtGui.QColor(150, 150, 150), 0, Qt.DotLine)
            pen.setCosmetic(True)
            p.setPen(pen)
            p.drawRect(self.content_rect())
        self.paint_selection(p)


# ====================================================================== view
class LayoutView(QtWidgets.QGraphicsView):
    sig_changed = Signal(str)            # description for undo
    sig_add_panel = Signal(str, str, QPointF)   # uid, kind, scene position

    def __init__(self, editor):
        super().__init__(editor.scene)
        self.editor = editor
        self.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.TextAntialiasing)
        self.setBackgroundBrush(QtGui.QColor(58, 60, 66))
        self.setDragMode(QtWidgets.QGraphicsView.NoDrag)
        self.setTransformationAnchor(QtWidgets.QGraphicsView.AnchorUnderMouse)
        self.setViewportUpdateMode(QtWidgets.QGraphicsView.FullViewportUpdate)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._mode = None
        self._press = None
        self._starts = {}
        self._anchor = None
        self._guides = []
        self._band = None
        self._band_origin = None
        self.scale(3.0, 3.0)

    # ---- zoom
    def zoom_by(self, f):
        s = self.transform().m11() * f
        if 0.2 <= s <= 60:
            self.scale(f, f)

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.zoom_by(1.15 if e.angleDelta().y() > 0 else 1 / 1.15)
            e.accept()
            return
        super().wheelEvent(e)

    # ---- items
    def _item_at(self, pos):
        for it in self.items(pos):
            if isinstance(it, LayoutItem):
                return it
        return None

    def _snap_tol(self):
        return 6.0 / max(self.transform().m11(), 1e-6)

    def mousePressEvent(self, e):
        if e.button() == Qt.MiddleButton:
            self._mode = "pan"
            self._press = e.position()
            self.setCursor(Qt.ClosedHandCursor)
            return
        if e.button() != Qt.LeftButton:
            super().mousePressEvent(e)
            return
        sp = self.mapToScene(e.position().toPoint())
        it = self._item_at(e.position().toPoint())
        ctrl = bool(e.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier))
        # resize handle of a selected panel
        for cand in self.editor.selected_items():
            hr = cand.handle_rect()
            if hr is not None and hr.adjusted(-0.5, -0.5, 0.5, 0.5).contains(
                    cand.mapFromScene(sp)):
                self._mode = "resize"
                self._anchor = cand
                self._press = sp
                self._starts = {cand: (QPointF(cand.pos()), float(cand.data.get("w", 0)))}
                return
        if it is None:
            if not ctrl:
                self.editor.scene.clearSelection()
            self._mode = "band"
            self._band_origin = sp
            self._band = QtWidgets.QGraphicsRectItem()
            pen = QtGui.QPen(QtGui.QColor(60, 140, 255), 0, Qt.DashLine)
            pen.setCosmetic(True)
            self._band.setPen(pen)
            self._band.setBrush(QtGui.QColor(60, 140, 255, 30))
            self._band.setZValue(1000)
            self.editor.scene.addItem(self._band)
            self._band.setRect(QRectF(sp, sp))
            return
        if ctrl:
            it.setSelected(not it.isSelected())
            if not it.isSelected():
                self._mode = None
                return
        elif not it.isSelected():
            self.editor.scene.clearSelection()
            it.setSelected(True)
        self.editor.current = it
        self._mode = "move"
        self._anchor = it
        self._press = sp
        self._starts = {c: QPointF(c.pos()) for c in self.editor.selected_items()}
        self._moved = False

    def mouseMoveEvent(self, e):
        if self._mode == "pan":
            d = e.position() - self._press
            self._press = e.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(d.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(d.y()))
            return
        sp = self.mapToScene(e.position().toPoint())
        if self._mode == "band" and self._band is not None:
            r = QRectF(self._band_origin, sp).normalized()
            self._band.setRect(r)
            add = bool(e.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier))
            for it in self.editor.items:
                inside = r.intersects(it.scene_content_rect())
                if inside or not add:
                    it.setSelected(inside or (add and it.isSelected()))
            return
        if self._mode == "move" and self._anchor is not None:
            d = sp - self._press
            if not self._moved and abs(d.x()) + abs(d.y()) < 0.3 / 3.0 * 3:
                return
            self._moved = True
            free = bool(e.modifiers() & Qt.AltModifier)
            a0 = self._starts[self._anchor]
            r = self._anchor.content_rect().translated(a0 + d)
            dx, dy, guides = (0.0, 0.0, []) if free else self.editor.snap_rect(
                r, exclude=set(self._starts), tol=self._snap_tol())
            for c, p0 in self._starts.items():
                c.setPos(p0 + d + QPointF(dx, dy))
            self._set_guides(guides)
            self.editor.show_pos(self._anchor)
            return
        if self._mode == "resize" and self._anchor is not None:
            c = self._anchor
            p0, w0 = self._starts[c]
            r0 = c.content_rect()
            asp = c.aspect()
            free = bool(e.modifiers() & Qt.AltModifier)
            new_w = max(3.0, sp.x() - p0.x())
            # by the corner: follow whichever direction moved more
            new_w2 = max(3.0, (sp.y() - p0.y()) / max(asp, 1e-6))
            if abs(new_w2 - w0) > abs(new_w - w0):
                new_w = new_w2
            guides = []
            if not free:
                right = p0.x() + new_w
                bottom = p0.y() + new_w * asp
                sx, gx = self.editor.snap_value(right, "x", exclude={c},
                                                tol=self._snap_tol(), page_of=c)
                sy, gy = self.editor.snap_value(bottom, "y", exclude={c},
                                                tol=self._snap_tol(), page_of=c)
                if gx is not None and (gy is None or abs(sx - right) <= abs(sy - bottom)):
                    new_w = sx - p0.x()
                    guides = [gx]
                elif gy is not None:
                    new_w = (sy - p0.y()) / max(asp, 1e-6)
                    guides = [gy]
            c.prepareGeometryChange()
            c.data["w"] = round(max(3.0, new_w), 3)
            c.update()
            self._set_guides(guides)
            self.editor.show_pos(c)
            _ = r0
            return
        # hover: resize cursor over a handle
        cur = Qt.ArrowCursor
        for cand in self.editor.selected_items():
            hr = cand.handle_rect()
            if hr is not None and hr.adjusted(-0.5, -0.5, 0.5, 0.5).contains(
                    cand.mapFromScene(sp)):
                cur = Qt.SizeFDiagCursor
                break
        else:
            if self._item_at(e.position().toPoint()) is not None:
                cur = Qt.SizeAllCursor
        self.viewport().setCursor(cur)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        mode = self._mode
        self._mode = None
        if mode == "pan":
            self.unsetCursor()
            return
        if mode == "band":
            if self._band is not None:
                self.editor.scene.removeItem(self._band)
            self._band = None
            self.editor.selection_changed()
            return
        self._set_guides([])
        if mode == "move" and getattr(self, "_moved", False):
            self.editor.commit_positions(list(self._starts))
            self.sig_changed.emit("Move")
        elif mode == "resize":
            self.editor.commit_positions(list(self._starts))
            self.sig_changed.emit("Resize")
        self._starts = {}
        self._anchor = None
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e):
        k = e.key()
        if k in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down) and \
                self.editor.selected_items():
            step = float(self.editor.lay["grid"]) if e.modifiers() & Qt.ShiftModifier else 0.5
            self.editor.nudge({Qt.Key_Left: -step, Qt.Key_Right: step}.get(k, 0.0),
                              {Qt.Key_Up: -step, Qt.Key_Down: step}.get(k, 0.0))
            e.accept()
            return
        super().keyPressEvent(e)

    def mouseDoubleClickEvent(self, e):
        it = self._item_at(e.position().toPoint())
        if isinstance(it, TextItem):
            self.editor.edit_text(it)
            return
        super().mouseDoubleClickEvent(e)

    def _set_guides(self, guides):
        self._guides = guides
        self.viewport().update()

    def drawForeground(self, p, rect):
        if not self._guides:
            return
        pen = QtGui.QPen(QtGui.QColor(255, 60, 160), 0)
        pen.setCosmetic(True)
        p.setPen(pen)
        for g in self._guides:
            if g[0] == "x":
                p.drawLine(QPointF(g[1], g[2]), QPointF(g[1], g[3]))
            else:
                p.drawLine(QPointF(g[2], g[1]), QPointF(g[3], g[1]))

    # ---- drop panels from the list
    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(MIME_PANEL):
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if e.mimeData().hasFormat(MIME_PANEL):
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e):
        if e.mimeData().hasFormat(MIME_PANEL):
            raw = bytes(e.mimeData().data(MIME_PANEL)).decode("utf-8")
            sp = self.mapToScene(e.position().toPoint())
            for line in raw.splitlines():
                uid, _, k = line.partition("|")
                self.sig_add_panel.emit(uid, k, sp)
                sp = sp + QPointF(6, 6)
            e.acceptProposedAction()
            return
        super().dropEvent(e)


class PanelList(QtWidgets.QTreeWidget):
    """Panels of the figure (rows -> panels), drag them onto the page."""

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.setHeaderHidden(True)
        self.setIconSize(QtCore.QSize(44, 44))
        self.setDragEnabled(True)
        self.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragOnly)

    def mimeTypes(self):
        return [MIME_PANEL]

    def mimeData(self, items):
        lines = []
        for it in items:
            d = it.data(0, Qt.UserRole)
            if d:
                lines.append(f"{d[0]}|{d[1]}")
            else:
                for i in range(it.childCount()):
                    c = it.child(i).data(0, Qt.UserRole)
                    if c:
                        lines.append(f"{c[0]}|{c[1]}")
        md = QtCore.QMimeData()
        md.setData(MIME_PANEL, "\n".join(lines).encode("utf-8"))
        return md


# ====================================================================== editor window
class LayoutEditor(QtWidgets.QMainWindow):
    """Free layout of one figure of the project."""
    sig_loaded = Signal(object, object)      # specs, rendered panels
    sig_export_done = Signal(str, str)
    sig_export_progress = Signal(int, int)

    def __init__(self, win, fig_uid):
        super().__init__(win, Qt.Window)
        self.win = win
        self.fig_uid = fig_uid
        self.setWindowTitle("Layout Editor")
        self.resize(1400, 920)
        self.sources = PanelSources()
        self.loading = True
        self.items = []
        self.pages = []
        self.current = None
        self._undo, self._redo = [], []
        self._exporting = False
        self._cancel = threading.Event()
        fig = self._figure()
        self.lay = normalized(copy.deepcopy((fig or {}).get("layout")))
        self.scene = QtWidgets.QGraphicsScene(self)
        self.scene.selectionChanged.connect(self.selection_changed)
        self.view = None
        self._build_ui()
        self.sig_loaded.connect(self._on_loaded)
        self.sig_export_done.connect(self._on_export_done)
        self.sig_export_progress.connect(self._on_export_progress)
        self.rebuild_scene()
        QtCore.QTimer.singleShot(0, self.fit_page)
        self.reload_panels()

    # ---- the figure this editor belongs to
    def _figure(self):
        for f in self.win.figures:
            if f.get("uid") == self.fig_uid:
                return f
        return None

    def _entries(self):
        """Specs of the figure (as the PDF export gets them)."""
        win = self.win
        if win.figures and win.figures[win.fig_cur].get("uid") != self.fig_uid:
            idx = next((i for i, f in enumerate(win.figures) if f.get("uid") == self.fig_uid),
                       None)
            if idx is None:
                return []
            cur = win.fig_cur
            win._store_figure()
            win._load_figure(idx, refresh=False)
            try:
                entries, _ = win._pdf_entries()
            finally:
                win._store_figure()
                win._load_figure(cur, refresh=False)
            return entries
        entries, _ = win._pdf_entries()
        return entries

    def specs(self):
        return [e for e in self._entries() if "_section" not in e]

    def reload_panels(self):
        specs = self.specs()
        self.loading = True
        self.lbl_status.setText(f"Loading {len(specs)} row(s) …")
        pool, cache, sb_all = self.win.pool, self.win.cache, bool(self.win.sb_all)

        def job():
            rendered = render_sources(specs, pool, cache, PREVIEW_PX, sb_all)
            self.sig_loaded.emit(specs, rendered)
        threading.Thread(target=job, daemon=True, name="layout-load").start()

    def _on_loaded(self, specs, rendered):
        for sp, panels in zip(specs, rendered):
            for pn in panels or []:
                pn["scalebar_spec"] = _sb_spec(sp, pn)
        self.sources.set(specs, rendered)
        self.loading = False
        self._fill_list()
        for it in self.items:
            it.prepareGeometryChange()
            it.update()
        n = len(self.sources.by_key)
        self.lbl_status.setText(f"{len(specs)} row(s), {n} panel(s)")
        if not self.lay["items"] and specs:
            self.auto_arrange(ask=False)

    # ---- UI
    def _build_ui(self):
        tb = QtWidgets.QToolBar("Layout")
        tb.setObjectName("main_toolbar")
        tb.setMovable(False)
        tb.setIconSize(QtCore.QSize(18, 18))
        self.addToolBar(tb)
        self.A = {}

        def act(key, text, slot, sc=None, ic=None, tip=None, checkable=False):
            a = QtGui.QAction(text, self)
            if ic:
                a.setIcon(icon(ic, 18))
            if sc:
                a.setShortcuts([QtGui.QKeySequence(s) for s in
                                (sc if isinstance(sc, list) else [sc])])
                a.setShortcutContext(Qt.WindowShortcut)
            if tip:
                a.setToolTip(tip + (f"  ({a.shortcut().toString()})" if sc else ""))
            a.setCheckable(checkable)
            a.triggered.connect(slot)
            self.addAction(a)
            self.A[key] = a
            return a

        act("undo", "Undo", self.undo, "Ctrl+Z", None, "Undo")
        act("redo", "Redo", self.redo, ["Ctrl+Y", "Ctrl+Shift+Z"], None, "Redo")
        act("auto", "Auto Arrange", lambda: self.auto_arrange(True), None, "grid",
            "Place all panels in rows like the PDF (replaces the current layout)")
        act("text", "Add Text", self.add_text, "T", "an_text", "Add a text (double-click "
            "to edit)")
        act("letters", "Panel Letters", self.add_letters, "L", None,
            "Add bold letters A, B, C … to the selected panels (or to the first panel "
            "of every row)")
        act("grid_sel", "Arrange in Grid…", self.arrange_grid, "G", None,
            "Arrange the selected panels in a grid with equal gaps")
        act("same_w", "Same Size", self.same_size, None, None,
            "Give the selected panels the size of the last clicked one")
        for k, lab in (("al_left", "Align Left"), ("al_right", "Align Right"),
                       ("al_top", "Align Top"), ("al_bottom", "Align Bottom"),
                       ("al_hc", "Align Centres Horizontally"),
                       ("al_vc", "Align Centres Vertically")):
            act(k, lab, lambda *_, k=k: self.align(k[3:]))
        act("dist_h", "Distribute Horizontally", lambda: self.distribute("x"))
        act("dist_v", "Distribute Vertically", lambda: self.distribute("y"))
        act("front", "Bring to Front", lambda: self.z_order(True), "Ctrl+]")
        act("back", "Send to Back", lambda: self.z_order(False), "Ctrl+[")
        act("dup", "Duplicate", self.duplicate, "Ctrl+D")
        act("delete", "Delete", self.delete_selected, ["Delete", "Backspace"], "trash",
            "Remove the selected items from the layout")
        act("sel_all", "Select All", self.select_all, "Ctrl+A")
        act("add_page", "Add Page", self.add_page, None, None, "Add an empty page")
        act("del_page", "Delete Last Page", self.delete_last_page)
        act("fit", "Fit Page", self.fit_page, "H", "fit", "Show the whole page")
        act("zoom_in", "Zoom In", lambda: self.view.zoom_by(1.25), ["Ctrl++", "Ctrl+="],
            "zoom_in")
        act("zoom_out", "Zoom Out", lambda: self.view.zoom_by(0.8), "Ctrl+-", "zoom_out")
        act("reload", "Reload Panels", self.reload_panels, "F5", "refresh",
            "Read the panels of the figure again (after changes in the Figure mode)")
        act("pdf", "Export PDF…", lambda: self.export("pdf"), "Ctrl+E", "export_pdf",
            "Export the layout as PDF")
        act("pptx", "Export PowerPoint…", lambda: self.export("pptx"), None,
            "export_pptx", "Export the layout as PowerPoint (editable)")
        act("png", "Export Image (PNG / TIFF)…", lambda: self.export("png"), None,
            "tiff", "Export every page as PNG or TIFF")
        for k in ("undo", "redo"):
            self.A[k].setEnabled(False)

        def tbtn(key, text=True, menu=None):
            b = QtWidgets.QToolButton()
            b.setDefaultAction(self.A[key])
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if text and self.A[key].icon()
                                 and not self.A[key].icon().isNull() else
                                 Qt.ToolButtonTextOnly if text else Qt.ToolButtonIconOnly)
            b.setAutoRaise(True)
            b.setFocusPolicy(Qt.NoFocus)
            if menu is not None:
                b.setMenu(menu)
                b.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup)
            tb.addWidget(b)
            return b

        tbtn("undo")
        tbtn("redo")
        tb.addSeparator()
        tbtn("auto")
        tbtn("text")
        tbtn("letters")
        m_al = QtWidgets.QMenu(self)
        for k in ("al_left", "al_right", "al_top", "al_bottom", "al_hc", "al_vc"):
            m_al.addAction(self.A[k])
        m_al.addSeparator()
        m_al.addAction(self.A["dist_h"])
        m_al.addAction(self.A["dist_v"])
        m_al.addSeparator()
        m_al.addAction(self.A["same_w"])
        m_al.addAction(self.A["grid_sel"])
        b = QtWidgets.QToolButton()
        b.setText("Align")
        b.setMenu(m_al)
        b.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        b.setAutoRaise(True)
        b.setFocusPolicy(Qt.NoFocus)
        tb.addWidget(b)
        tbtn("grid_sel")
        tbtn("delete", text=False)
        tb.addSeparator()
        tbtn("fit", text=False)
        tbtn("zoom_out", text=False)
        tbtn("zoom_in", text=False)
        tbtn("reload", text=False)
        spacer = QtWidgets.QWidget()
        spacer.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        tb.addWidget(spacer)
        m_exp = QtWidgets.QMenu(self)
        for k in ("pdf", "pptx", "png"):
            m_exp.addAction(self.A[k])
        bx = QtWidgets.QToolButton()
        bx.setDefaultAction(self.A["pdf"])
        bx.setText("Export")
        bx.setObjectName("tb_export")
        bx.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        bx.setMenu(m_exp)
        bx.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup)
        bx.setFocusPolicy(Qt.NoFocus)
        tb.addWidget(bx)
        self.b_export = bx
        tbtn("pptx")

        # menus (same actions; context menu of the canvas)
        mb = self.menuBar()
        m = mb.addMenu("&File")
        for k in ("pdf", "pptx", "png"):
            m.addAction(self.A[k])
        m.addSeparator()
        m.addAction(self.A["reload"])
        m = mb.addMenu("&Edit")
        for k in ("undo", "redo", None, "dup", "delete", "sel_all", None, "front", "back"):
            m.addAction(self.A[k]) if k else m.addSeparator()
        m = mb.addMenu("&Arrange")
        for k in ("auto", "grid_sel", "same_w", None, "al_left", "al_right", "al_top",
                  "al_bottom", "al_hc", "al_vc", None, "dist_h", "dist_v"):
            m.addAction(self.A[k]) if k else m.addSeparator()
        m = mb.addMenu("&Insert")
        for k in ("text", "letters", None, "add_page", "del_page"):
            m.addAction(self.A[k]) if k else m.addSeparator()
        m = mb.addMenu("&View")
        for k in ("fit", "zoom_in", "zoom_out"):
            m.addAction(self.A[k])

        # centre: canvas
        self.view = LayoutView(self)
        self.view.sig_changed.connect(self.push_undo_after)
        self.view.sig_add_panel.connect(self.add_panel_at)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._context_menu)
        self.setCentralWidget(self.view)

        # left: panel list
        left = QtWidgets.QWidget()
        lv = QtWidgets.QVBoxLayout(left)
        lv.setContentsMargins(6, 6, 6, 6)
        lab = QtWidgets.QLabel("PANELS OF THE FIGURE")
        lab.setObjectName("sechead")
        lv.addWidget(lab)
        hint = QtWidgets.QLabel("Drag panels onto the page, or double-click. ✓ = placed.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lv.addWidget(hint)
        self.list = PanelList(self)
        self.list.itemDoubleClicked.connect(self._list_double)
        lv.addWidget(self.list, 1)
        self.lbl_status = QtWidgets.QLabel("")
        self.lbl_status.setObjectName("hint")
        lv.addWidget(self.lbl_status)
        dl = QtWidgets.QDockWidget("Panels", self)
        dl.setObjectName("layout_panels")
        dl.setFeatures(QtWidgets.QDockWidget.NoDockWidgetFeatures)
        dl.setTitleBarWidget(QtWidgets.QWidget())
        dl.setWidget(left)
        left.setMinimumWidth(230)
        self.addDockWidget(Qt.LeftDockWidgetArea, dl)

        # right: page + selection properties
        right = QtWidgets.QWidget()
        rv = QtWidgets.QVBoxLayout(right)
        rv.setContentsMargins(8, 6, 8, 6)
        right.setMinimumWidth(270)

        def head(t):
            lab = QtWidgets.QLabel(t)
            lab.setObjectName("sechead")
            rv.addWidget(lab)

        def spin(lo, hi, step, dec, suffix):
            s = QtWidgets.QDoubleSpinBox()
            s.setRange(lo, hi)
            s.setSingleStep(step)
            s.setDecimals(dec)
            s.setSuffix(suffix)
            s.setKeyboardTracking(False)
            return s

        head("PAGE")
        form = QtWidgets.QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.cb_page = QtWidgets.QComboBox()
        for k, lab, _w, _h in PAGE_PRESETS:
            self.cb_page.addItem(lab, k)
        self.cb_page.currentIndexChanged.connect(self._page_preset)
        form.addRow("Format", self.cb_page)
        self.sp_pw, self.sp_ph = spin(20, 2000, 1, 1, " mm"), spin(20, 2000, 1, 1, " mm")
        self.sp_pw.valueChanged.connect(lambda v: self._page_size(v, None))
        self.sp_ph.valueChanged.connect(lambda v: self._page_size(None, v))
        hw = QtWidgets.QHBoxLayout()
        hw.addWidget(self.sp_pw)
        hw.addWidget(QtWidgets.QLabel("×"))
        hw.addWidget(self.sp_ph)
        form.addRow("Size", hw)
        self.sp_margin = spin(0, 100, 1, 1, " mm")
        self.sp_margin.valueChanged.connect(lambda v: self._set_lay("margin", v))
        form.addRow("Margin", self.sp_margin)
        self.sp_grid = spin(0.5, 50, 0.5, 1, " mm")
        self.sp_grid.valueChanged.connect(lambda v: self._set_lay("grid", v))
        form.addRow("Grid", self.sp_grid)
        self.ck_snap = QtWidgets.QCheckBox("Snap to grid and edges (Alt = free)")
        self.ck_snap.toggled.connect(lambda v: self._set_lay("snap", v, undo=False))
        form.addRow("", self.ck_snap)
        self.ck_grid = QtWidgets.QCheckBox("Show grid")
        self.ck_grid.toggled.connect(lambda v: self._set_lay("show_grid", v, undo=False))
        form.addRow("", self.ck_grid)
        self.sp_gap = spin(0, 30, 0.5, 1, " mm")
        self.sp_gap.valueChanged.connect(lambda v: self._set_lay("gap", v))
        self.sp_gap.setToolTip("Gap between panels for Auto Arrange and Arrange in Grid")
        form.addRow("Panel gap", self.sp_gap)
        self.sp_tpt = spin(3, 30, 0.5, 1, " pt")
        self.sp_tpt.valueChanged.connect(lambda v: self._set_lay("title_pt", v))
        form.addRow("Panel titles", self.sp_tpt)
        self.sp_sbpt = spin(3, 30, 0.5, 1, " pt")
        self.sp_sbpt.valueChanged.connect(lambda v: self._set_lay("sb_pt", v))
        form.addRow("Scale bar text", self.sp_sbpt)
        rv.addLayout(form)
        rv.addSpacing(8)

        head("SELECTION")
        self.lbl_sel = QtWidgets.QLabel("Nothing selected")
        self.lbl_sel.setObjectName("hint")
        self.lbl_sel.setWordWrap(True)
        rv.addWidget(self.lbl_sel)
        self.props = QtWidgets.QWidget()
        pf = QtWidgets.QFormLayout(self.props)
        pf.setContentsMargins(0, 0, 0, 0)
        pf.setLabelAlignment(Qt.AlignRight)
        self.sp_x, self.sp_y = spin(-500, 3000, 0.5, 2, " mm"), spin(-500, 3000, 0.5, 2, " mm")
        self.sp_w, self.sp_h = spin(1, 3000, 0.5, 2, " mm"), spin(1, 3000, 0.5, 2, " mm")
        for s_, k in ((self.sp_x, "x"), (self.sp_y, "y"), (self.sp_w, "w"), (self.sp_h, "h")):
            s_.valueChanged.connect(lambda v, k=k: self._prop_geom(k, v))
        pf.addRow("X", self.sp_x)
        pf.addRow("Y", self.sp_y)
        pf.addRow("Width", self.sp_w)
        pf.addRow("Height", self.sp_h)
        self.ck_title = QtWidgets.QCheckBox("Show title")
        self.ck_title.toggled.connect(lambda v: self._prop("title", v))
        pf.addRow("", self.ck_title)
        self.ed_title = QtWidgets.QLineEdit()
        self.ed_title.setPlaceholderText("(channel name)")
        self.ed_title.editingFinished.connect(
            lambda: self._prop("title_text", self.ed_title.text().strip() or None))
        pf.addRow("Title", self.ed_title)
        self.cb_sb = QtWidgets.QComboBox()
        for lab, v in (("As in the figure", None), ("Show", True), ("Hide", False)):
            self.cb_sb.addItem(lab, v)
        self.cb_sb.currentIndexChanged.connect(
            lambda i: self._prop("sb", self.cb_sb.itemData(i)))
        pf.addRow("Scale bar", self.cb_sb)
        self.ed_text = QtWidgets.QLineEdit()
        self.ed_text.editingFinished.connect(lambda: self._prop("text", self.ed_text.text()))
        pf.addRow("Text", self.ed_text)
        self.sp_pt = spin(3, 96, 0.5, 1, " pt")
        self.sp_pt.valueChanged.connect(lambda v: self._prop("pt", v))
        pf.addRow("Size", self.sp_pt)
        self.ck_bold = QtWidgets.QCheckBox("Bold")
        self.ck_bold.toggled.connect(lambda v: self._prop("bold", v))
        pf.addRow("", self.ck_bold)
        self.b_color = QtWidgets.QPushButton("Colour …")
        self.b_color.clicked.connect(self._pick_color)
        pf.addRow("", self.b_color)
        rv.addWidget(self.props)
        rv.addStretch(1)
        self.lbl_pos = QtWidgets.QLabel("")
        self.lbl_pos.setObjectName("hint")
        rv.addWidget(self.lbl_pos)
        tips = QtWidgets.QLabel(
            "Drag to move, drag the blue corner to resize (aspect ratio kept). Alt = no "
            "snapping. Arrow keys move by 0.5 mm (Shift: grid). Ctrl+wheel zooms, middle "
            "mouse button pans.")
        tips.setObjectName("hint")
        tips.setWordWrap(True)
        rv.addWidget(tips)
        dr = QtWidgets.QDockWidget("Properties", self)
        dr.setObjectName("layout_props")
        dr.setFeatures(QtWidgets.QDockWidget.NoDockWidgetFeatures)
        dr.setTitleBarWidget(QtWidgets.QWidget())
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(right)
        dr.setWidget(scroll)
        self.addDockWidget(Qt.RightDockWidgetArea, dr)
        self.pbar = QtWidgets.QProgressBar()
        self.pbar.setMaximumWidth(220)
        self.pbar.setVisible(False)
        self.statusBar().addPermanentWidget(self.pbar)
        self._sync_page_controls()
        self.selection_changed()

    # ---- page
    def page_origin(self, i):
        return QPointF(0.0, i * (self.lay["page"]["h"] + PAGE_GAP))

    def page_of_point(self, y):
        h = self.lay["page"]["h"] + PAGE_GAP
        return int(np.clip(math.floor((y + PAGE_GAP / 2) / h), 0, self.lay["n_pages"] - 1))

    def _sync_page_controls(self):
        pg = self.lay["page"]
        widgets = (self.cb_page, self.sp_pw, self.sp_ph, self.sp_margin, self.sp_grid,
                   self.ck_snap, self.ck_grid, self.sp_gap, self.sp_tpt, self.sp_sbpt)
        for w in widgets:
            w.blockSignals(True)
        self.cb_page.setCurrentIndex(max(0, self.cb_page.findData(pg.get("preset", "custom"))))
        self.sp_pw.setValue(pg["w"])
        self.sp_ph.setValue(pg["h"])
        self.sp_margin.setValue(float(self.lay["margin"]))
        self.sp_grid.setValue(float(self.lay["grid"]))
        self.ck_snap.setChecked(bool(self.lay["snap"]))
        self.ck_grid.setChecked(bool(self.lay["show_grid"]))
        self.sp_gap.setValue(float(self.lay["gap"]))
        self.sp_tpt.setValue(float(self.lay["title_pt"]))
        self.sp_sbpt.setValue(float(self.lay["sb_pt"]))
        for w in widgets:
            w.blockSignals(False)

    def _page_preset(self, i):
        k = self.cb_page.itemData(i)
        lab, w, h = PRESET_BY.get(k, (None, None, None))
        self.push_undo("Page format")
        self.lay["page"]["preset"] = k
        if w:
            self.lay["page"]["w"], self.lay["page"]["h"] = w, h
        self._sync_page_controls()
        self.rebuild_scene()
        self.fit_page()
        self.changed()

    def _page_size(self, w, h):
        self.push_undo("Page size")
        pg = self.lay["page"]
        if w is not None:
            pg["w"] = float(w)
        if h is not None:
            pg["h"] = float(h)
        pg["preset"] = next((k for k, _l, pw, ph in PAGE_PRESETS
                             if pw and abs(pw - pg["w"]) < 0.05 and abs(ph - pg["h"]) < 0.05),
                            "custom")
        self._sync_page_controls()
        self.rebuild_scene()
        self.changed()

    def _set_lay(self, key, v, undo=True):
        if undo:
            self.push_undo("Settings")
        self.lay[key] = v
        for pg in self.pages:
            pg.update()
        for it in self.items:
            it.prepareGeometryChange()
            it.update()
        self.changed()

    def add_page(self):
        self.push_undo("Add page")
        self.lay["n_pages"] += 1
        self.rebuild_scene()
        self.changed()

    def delete_last_page(self):
        n = self.lay["n_pages"]
        if n <= 1:
            return
        if any(int(it.get("page", 0)) == n - 1 for it in self.lay["items"]):
            r = QtWidgets.QMessageBox.question(
                self, "Delete page", f"Page {n} is not empty. Delete it with its items?")
            if r != QtWidgets.QMessageBox.Yes:
                return
        self.push_undo("Delete page")
        self.lay["items"] = [it for it in self.lay["items"] if int(it.get("page", 0)) < n - 1]
        self.lay["n_pages"] = n - 1
        self.rebuild_scene()
        self.changed()

    # ---- scene
    def rebuild_scene(self):
        sel = {it.data.get("id") for it in self.selected_items()}
        cur = self.current.data.get("id") if self.current is not None else None
        self.scene.blockSignals(True)
        self.scene.clear()
        self.items, self.pages = [], []
        pw, ph = self.lay["page"]["w"], self.lay["page"]["h"]
        for i in range(self.lay["n_pages"]):
            pg = PageItem(self, i)
            o = self.page_origin(i)
            pg.setRect(QRectF(o.x(), o.y(), pw, ph))
            self.scene.addItem(pg)
            self.pages.append(pg)
        self.current = None
        for z, d in enumerate(self.lay["items"]):
            it = PanelItem(self, d) if d["type"] == "panel" else TextItem(self, d)
            it.setZValue(z)
            self.scene.addItem(it)
            self.items.append(it)
            if d.get("id") in sel:
                it.setSelected(True)
            if d.get("id") == cur:
                self.current = it
        total_h = self.lay["n_pages"] * (ph + PAGE_GAP)
        self.scene.setSceneRect(QRectF(-40, -30, pw + 80, total_h + 50))
        self.scene.blockSignals(False)
        self._fill_list_marks()
        self.selection_changed()

    def fit_page(self):
        if not self.pages:
            return
        i = self.pages[0].index
        sel = self.selected_items()
        if sel:
            i = int(sel[0].data.get("page", 0))
        r = self.pages[min(i, len(self.pages) - 1)].rect().adjusted(-6, -6, 6, 12)
        self.view.fitInView(r, Qt.KeepAspectRatio)

    def selected_items(self):
        return [it for it in self.items if it.isSelected()]

    def select_all(self):
        for it in self.items:
            it.setSelected(True)

    # ---- snapping
    def _targets(self, axis, exclude, page):
        """Lines to snap to: grid, margins, page centre, edges / centres of other items."""
        o = self.page_origin(page)
        pg = self.lay["page"]
        L = pg["w"] if axis == "x" else pg["h"]
        base = o.x() if axis == "x" else o.y()
        out = []
        mg = float(self.lay["margin"])
        out += [(base, "page"), (base + L, "page"), (base + mg, "margin"),
                (base + L - mg, "margin"), (base + L / 2, "centre")]
        g = float(self.lay["grid"])
        if g > 0:
            k = 1
            while k * g < L - 1e-6:
                out.append((base + k * g, "grid"))
                k += 1
        for it in self.items:
            if it in exclude or int(it.data.get("page", 0)) != page:
                continue
            r = it.scene_content_rect()
            if axis == "x":
                out += [(r.left(), "item"), (r.right(), "item"), (r.center().x(), "item")]
            else:
                out += [(r.top(), "item"), (r.bottom(), "item"), (r.center().y(), "item")]
        return out

    def snap_rect(self, r, exclude=(), tol=1.0):
        """Shift (dx, dy) that snaps the rect's edges / centre; guides to draw."""
        if not self.lay.get("snap"):
            return 0.0, 0.0, []
        page = self.page_of_point(r.center().y())
        o = self.page_origin(page)
        pg = self.lay["page"]
        res = []
        for axis, vals in (("x", (r.left(), r.right(), r.center().x())),
                           ("y", (r.top(), r.bottom(), r.center().y()))):
            best = None
            for t, kind in self._targets(axis, exclude, page):
                for v in vals:
                    d = t - v
                    # items and margins win over the grid when equally close
                    pri = 0 if kind != "grid" else 1
                    if abs(d) <= tol and (best is None or (abs(d), pri) < (abs(best[0]), best[2])):
                        best = (d, t, pri)
            res.append(best)
        dx = res[0][0] if res[0] else 0.0
        dy = res[1][0] if res[1] else 0.0
        guides = []
        if res[0]:
            guides.append(("x", res[0][1], o.y(), o.y() + pg["h"]))
        if res[1]:
            guides.append(("y", res[1][1], o.x(), o.x() + pg["w"]))
        return dx, dy, guides

    def snap_value(self, v, axis, exclude=(), tol=1.0, page_of=None):
        if not self.lay.get("snap"):
            return v, None
        page = int(page_of.data.get("page", 0)) if page_of is not None else 0
        o = self.page_origin(page)
        pg = self.lay["page"]
        best = None
        for t, kind in self._targets(axis, set(exclude), page):
            d = t - v
            pri = 0 if kind != "grid" else 1
            if abs(d) <= tol and (best is None or (abs(d), pri) < (abs(best - v), 2)):
                best = t
        if best is None:
            return v, None
        if axis == "x":
            return best, ("x", best, o.y(), o.y() + pg["h"])
        return best, ("y", best, o.x(), o.x() + pg["w"])

    # ---- changes
    def commit_positions(self, items):
        """Item scene positions -> stored page / x / y."""
        for it in items:
            r = it.scene_content_rect()
            page = self.page_of_point(r.center().y())
            o = self.page_origin(page)
            it.data["page"] = page
            it.data["x"] = round(it.pos().x() - o.x(), 3)
            it.data["y"] = round(it.pos().y() - o.y(), 3)
            it.sync()
        self._fill_list_marks()
        self.selection_changed()

    def show_pos(self, it):
        r = it.scene_content_rect()
        o = self.page_origin(self.page_of_point(r.center().y()))
        self.lbl_pos.setText(f"x {r.left() - o.x():.1f}  y {r.top() - o.y():.1f}  "
                             f"w {r.width():.1f}  h {r.height():.1f} mm")

    def snapshot(self):
        return json.dumps(self.lay, sort_keys=True, default=float)

    def push_undo(self, what=""):
        self._undo.append(self.snapshot())
        self._undo = self._undo[-100:]
        self._redo.clear()
        self._upd_undo()

    def push_undo_after(self, what=""):
        """For changes already made on the canvas: the state before is the last saved one."""
        before = getattr(self, "_saved_state", None)
        if before is not None and before != self.snapshot():
            self._undo.append(before)
            self._undo = self._undo[-100:]
            self._redo.clear()
            self._upd_undo()
        self.changed()

    def _upd_undo(self):
        self.A["undo"].setEnabled(bool(self._undo))
        self.A["redo"].setEnabled(bool(self._redo))

    def undo(self):
        if not self._undo:
            return
        self._redo.append(self.snapshot())
        self.lay = normalized(json.loads(self._undo.pop()))
        self._after_restore()

    def redo(self):
        if not self._redo:
            return
        self._undo.append(self.snapshot())
        self.lay = normalized(json.loads(self._redo.pop()))
        self._after_restore()

    def _after_restore(self):
        self._sync_page_controls()
        self.rebuild_scene()
        self._upd_undo()
        self.changed(push=False)

    def changed(self, push=True):
        """Store the layout in the figure and save the project (debounced)."""
        self._saved_state = self.snapshot()
        f = self._figure()
        if f is not None:
            f["layout"] = copy.deepcopy(self.lay)
        if not hasattr(self, "_save_timer"):
            self._save_timer = QtCore.QTimer(self)
            self._save_timer.setSingleShot(True)
            self._save_timer.setInterval(800)
            self._save_timer.timeout.connect(self._save_project)
        self._save_timer.start()

    def _save_project(self):
        try:
            self.win._save()
        except Exception:
            traceback.print_exc()

    # ---- list of panels
    def _fill_list(self):
        self.list.clear()
        for uid, cap, keys in self.sources.rows:
            row = QtWidgets.QTreeWidgetItem([cap or "(row)"])
            row.setFlags(row.flags() | Qt.ItemIsDragEnabled)
            self.list.addTopLevelItem(row)
            for k in keys:
                src = self.sources.get(uid, k)
                c = QtWidgets.QTreeWidgetItem([src.get("title") or str(k)])
                c.setData(0, Qt.UserRole, (uid, k))
                pm = QtGui.QPixmap.fromImage(src["image"].scaled(
                    88, 88, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                c.setIcon(0, QtGui.QIcon(pm))
                c.setFlags(c.flags() | Qt.ItemIsDragEnabled)
                row.addChild(c)
            row.setExpanded(True)
        self._fill_list_marks()

    def _fill_list_marks(self):
        placed = {(it["uid"], kind_key(it["kind"])) for it in self.lay["items"]
                  if it["type"] == "panel"}
        for i in range(self.list.topLevelItemCount()):
            row = self.list.topLevelItem(i)
            for j in range(row.childCount()):
                c = row.child(j)
                uid, k = c.data(0, Qt.UserRole)
                src = self.sources.get(uid, k)
                base = (src.get("title") if src else None) or str(k)
                c.setText(0, ("✓ " if (uid, kind_key(k)) in placed else "") + base)

    def _list_double(self, item, col):
        d = item.data(0, Qt.UserRole)
        if not d:
            return
        self.add_panel_at(str(d[0]), str(d[1]), None)

    def _uid_from(self, s):
        for uid in self.sources.specs:
            if str(uid) == str(s):
                return uid
        return s

    def add_panel_at(self, uid, k, scene_pos):
        uid = self._uid_from(uid)
        src = self.sources.get(uid, k)
        if src is None:
            return
        self.push_undo("Add panel")
        pw = self.lay["page"]["w"]
        w = round(min(45.0, (pw - 2 * self.lay["margin"]) / 3), 1)
        if scene_pos is None:          # below the lowest item of the current page
            page = int(self.current.data.get("page", 0)) if self.current is not None else 0
            o = self.page_origin(page)
            ys = [it.scene_content_rect().bottom() for it in self.items
                  if int(it.data.get("page", 0)) == page]
            x = float(self.lay["margin"])
            y = (max(ys) - o.y() + self.lay["title_pt"] * PT_MM * 2 + 2) if ys else \
                float(self.lay["margin"]) + 4
        else:
            page = self.page_of_point(scene_pos.y())
            o = self.page_origin(page)
            x, y = scene_pos.x() - o.x() - w / 2, scene_pos.y() - o.y() - w * src["aspect"] / 2
        g = float(self.lay["grid"]) if self.lay.get("snap") else 0
        if g > 0:
            x, y = round(x / g) * g, round(y / g) * g
        d = {"type": "panel", "id": self._new_id(), "page": page, "uid": uid, "kind": str(k),
             "x": round(x, 3), "y": round(y, 3), "w": w, "title": True, "sb": None}
        self.lay["items"].append(d)
        self.rebuild_scene()
        self._select_ids([d["id"]])
        self.changed()

    def _new_id(self):
        i = int(self.lay.get("next_id", 1))
        self.lay["next_id"] = i + 1
        return i

    def _select_ids(self, ids):
        self.scene.clearSelection()
        for it in self.items:
            if it.data.get("id") in ids:
                it.setSelected(True)
                self.current = it

    # ---- commands
    def auto_arrange(self, ask=True):
        specs = [self.sources.specs[uid] for uid, _c, _k in self.sources.rows]
        if not specs:
            return
        if ask and self.lay["items"]:
            r = QtWidgets.QMessageBox.question(
                self, "Auto arrange", "Replace the current layout with rows like the PDF?")
            if r != QtWidgets.QMessageBox.Yes:
                return
        self.push_undo("Auto arrange")
        self.lay["items"] = auto_arrange(specs, self.sources, self.lay)
        self.lay["n_pages"] = max(1, 1 + max([int(it["page"]) for it in self.lay["items"]] + [0]))
        self.rebuild_scene()
        self.changed()

    def add_text(self):
        self.push_undo("Add text")
        page = int(self.current.data.get("page", 0)) if self.current is not None else 0
        c = self.view.mapToScene(self.view.viewport().rect().center())
        o = self.page_origin(page)
        d = {"type": "text", "id": self._new_id(), "page": page,
             "x": round(max(0.0, c.x() - o.x() - 10), 2),
             "y": round(max(0.0, c.y() - o.y()), 2), "text": "Text", "pt": 10.0,
             "bold": False, "color": "#000000"}
        self.lay["items"].append(d)
        self.rebuild_scene()
        self._select_ids([d["id"]])
        self.changed()
        it = next((i for i in self.items if i.data.get("id") == d["id"]), None)
        if it is not None and not getattr(self.win, "_testing", False):
            self.edit_text(it, new=True)

    def edit_text(self, it, new=False):
        t, ok = QtWidgets.QInputDialog.getText(self, "Text", "Text:", text=it.data.get("text", ""))
        if not ok:
            return
        if not new:
            self.push_undo("Edit text")
        it.prepareGeometryChange()
        it.data["text"] = t
        it.update()
        self.selection_changed()
        self.changed()

    def add_letters(self):
        panels = [it for it in self.selected_items() if isinstance(it, PanelItem)]
        if not panels:          # first panel of every row (reading order)
            seen, panels = set(), []
            for it in sorted((i for i in self.items if isinstance(i, PanelItem)),
                             key=lambda i: (i.data["page"], round(i.data["y"], 0), i.data["x"])):
                if it.data["uid"] not in seen:
                    seen.add(it.data["uid"])
                    panels.append(it)
        else:
            panels.sort(key=lambda i: (i.data["page"], round(i.data["y"], 0), i.data["x"]))
        if not panels:
            return
        self.push_undo("Panel letters")
        n0 = sum(1 for it in self.lay["items"] if it["type"] == "text" and it.get("letter"))
        pt = 12.0
        _w, th = text_size_mm("A", pt, True)
        ids = []
        for i, it in enumerate(panels):
            r = it.content_rect()
            above = it.extra_top() if it.data.get("title", True) else 0.0
            d = {"type": "text", "id": self._new_id(), "page": it.data["page"],
                 "x": round(float(it.data["x"]) - min(4.0, float(it.data["x"])), 2),
                 "y": round(max(0.0, float(it.data["y"]) - above - th), 2),
                 "text": letter(n0 + i), "pt": pt, "bold": True, "color": "#000000",
                 "letter": True}
            self.lay["items"].append(d)
            ids.append(d["id"])
            _ = r
        self.rebuild_scene()
        self._select_ids(ids)
        self.changed()

    def delete_selected(self):
        sel = self.selected_items()
        if not sel:
            return
        self.push_undo("Delete")
        ids = {it.data.get("id") for it in sel}
        self.lay["items"] = [d for d in self.lay["items"] if d.get("id") not in ids]
        self.rebuild_scene()
        self.changed()

    def duplicate(self):
        sel = self.selected_items()
        if not sel:
            return
        self.push_undo("Duplicate")
        ids = []
        for it in sel:
            d = copy.deepcopy(it.data)
            d["id"] = self._new_id()
            d["x"] = float(d["x"]) + 5
            d["y"] = float(d["y"]) + 5
            d.pop("letter", None)
            self.lay["items"].append(d)
            ids.append(d["id"])
        self.rebuild_scene()
        self._select_ids(ids)
        self.changed()

    def z_order(self, front):
        sel = self.selected_items()
        if not sel:
            return
        self.push_undo("Order")
        ids = {it.data.get("id") for it in sel}
        a = [d for d in self.lay["items"] if d.get("id") not in ids]
        b = [d for d in self.lay["items"] if d.get("id") in ids]
        self.lay["items"] = a + b if front else b + a
        self.rebuild_scene()
        self.changed()

    def _anchor_item(self, sel):
        if self.current is not None and self.current in sel:
            return self.current
        return sel[0]

    def align(self, how):
        sel = self.selected_items()
        if len(sel) < 2:
            self.statusBar().showMessage("Select at least two items to align them", 4000)
            return
        self.push_undo("Align")
        a = self._anchor_item(sel).scene_content_rect()
        for it in sel:
            r = it.scene_content_rect()
            dx = dy = 0.0
            if how == "left":
                dx = a.left() - r.left()
            elif how == "right":
                dx = a.right() - r.right()
            elif how == "top":
                dy = a.top() - r.top()
            elif how == "bottom":
                dy = a.bottom() - r.bottom()
            elif how == "hc":
                dy = a.center().y() - r.center().y()
            elif how == "vc":
                dx = a.center().x() - r.center().x()
            it.setPos(it.pos() + QPointF(dx, dy))
        self.commit_positions(sel)
        self.changed()

    def distribute(self, axis):
        sel = self.selected_items()
        if len(sel) < 3:
            self.statusBar().showMessage("Select at least three items to distribute them", 4000)
            return
        self.push_undo("Distribute")
        rs = sorted(sel, key=lambda i: i.scene_content_rect().left() if axis == "x"
                    else i.scene_content_rect().top())
        rects = [i.scene_content_rect() for i in rs]
        if axis == "x":
            total = rects[-1].right() - rects[0].left()
            gap = (total - sum(r.width() for r in rects)) / (len(rs) - 1)
            pos = rects[0].left()
            for it, r in zip(rs, rects):
                it.setPos(it.pos() + QPointF(pos - r.left(), 0))
                pos += r.width() + gap
        else:
            total = rects[-1].bottom() - rects[0].top()
            gap = (total - sum(r.height() for r in rects)) / (len(rs) - 1)
            pos = rects[0].top()
            for it, r in zip(rs, rects):
                it.setPos(it.pos() + QPointF(0, pos - r.top()))
                pos += r.height() + gap
        self.commit_positions(rs)
        self.changed()

    def same_size(self):
        sel = [it for it in self.selected_items() if isinstance(it, PanelItem)]
        if len(sel) < 2:
            self.statusBar().showMessage("Select at least two panels", 4000)
            return
        self.push_undo("Same size")
        w = float(self._anchor_item(sel).data["w"])
        for it in sel:
            it.prepareGeometryChange()
            it.data["w"] = w
            it.update()
        self.selection_changed()
        self.changed()

    def arrange_grid(self, n_cols=None):
        sel = [it for it in self.selected_items() if isinstance(it, PanelItem)]
        if len(sel) < 2:
            self.statusBar().showMessage("Select the panels to arrange (at least two)", 4000)
            return
        sel.sort(key=lambda i: (i.data["page"], round(i.data["y"], 0), i.data["x"]))
        if n_cols is None:
            n_cols, ok = QtWidgets.QInputDialog.getInt(
                self, "Arrange in grid", "Columns:", min(len(sel), 4), 1, len(sel))
            if not ok:
                return
        self.push_undo("Arrange in grid")
        gap = float(self.lay["gap"])
        first = sel[0]
        x0, y0 = float(first.data["x"]), float(first.data["y"])
        pw = self.lay["page"]["w"]
        avail = pw - float(self.lay["margin"]) - x0
        w = min(max(float(i.data["w"]) for i in sel),
                (avail - (n_cols - 1) * gap) / n_cols)
        title_h = self.lay["title_pt"] * PT_MM * 1.6
        y = y0
        for r0 in range(0, len(sel), n_cols):
            row = sel[r0:r0 + n_cols]
            row_h = 0.0
            for c, it in enumerate(row):
                it.prepareGeometryChange()
                it.data.update(page=first.data["page"], x=round(x0 + c * (w + gap), 3),
                               y=round(y, 3), w=round(w, 3))
                row_h = max(row_h, w * it.aspect())
                it.sync()
            nxt = sel[r0 + n_cols:r0 + 2 * n_cols]
            y += row_h + gap + (title_h if any(i.data.get("title", True) for i in nxt) else 0)
        self.selection_changed()
        self.changed()

    def nudge(self, dx, dy):
        sel = self.selected_items()
        if not sel:
            return
        self.push_undo("Nudge")
        for it in sel:
            it.setPos(it.pos() + QPointF(dx, dy))
        self.commit_positions(sel)
        self.changed()

    def _context_menu(self, pos):
        it = self.view._item_at(pos)
        if it is not None and not it.isSelected():
            self.scene.clearSelection()
            it.setSelected(True)
            self.current = it
        m = QtWidgets.QMenu(self)
        if self.selected_items():
            for k in ("dup", "delete", None, "front", "back", None, "letters", "grid_sel",
                      "same_w"):
                m.addAction(self.A[k]) if k else m.addSeparator()
            sm = m.addMenu("Align")
            for k in ("al_left", "al_right", "al_top", "al_bottom", "al_hc", "al_vc", "dist_h",
                      "dist_v"):
                sm.addAction(self.A[k])
        else:
            for k in ("text", "auto", "add_page", None, "fit"):
                m.addAction(self.A[k]) if k else m.addSeparator()
        m.exec(self.view.mapToGlobal(pos))

    # ---- properties
    def selection_changed(self):
        if not hasattr(self, "props"):
            return
        sel = self.selected_items()
        if self.current is not None and self.current not in sel:
            self.current = sel[-1] if sel else None
        if self.current is None and sel:
            self.current = sel[-1]
        it = self.current
        panels = [s for s in sel if isinstance(s, PanelItem)]
        texts = [s for s in sel if isinstance(s, TextItem)]
        if not sel:
            self.lbl_sel.setText("Nothing selected. Click an item, drag a frame around "
                                 "several, or drag panels from the list onto the page.")
        elif len(sel) == 1:
            if isinstance(it, PanelItem):
                src = it.source()
                cap = self.sources.specs.get(it.data["uid"], {}).get("caption", "")
                self.lbl_sel.setText(f"Panel: {src.get('title') if src else it.data['kind']}"
                                     + (f"  –  {cap}" if cap else ""))
            else:
                self.lbl_sel.setText("Text")
        else:
            self.lbl_sel.setText(f"{len(sel)} items selected ({len(panels)} panels, "
                                 f"{len(texts)} texts)")
        self.props.setVisible(bool(sel))
        ws = (self.sp_x, self.sp_y, self.sp_w, self.sp_h, self.ck_title, self.ed_title,
              self.cb_sb, self.ed_text, self.sp_pt, self.ck_bold)
        for w in ws:
            w.blockSignals(True)
        if it is not None:
            r = it.content_rect()
            self.sp_x.setValue(float(it.data["x"]))
            self.sp_y.setValue(float(it.data["y"]))
            self.sp_w.setValue(r.width())
            self.sp_h.setValue(r.height())
        is_p = isinstance(it, PanelItem)
        for w in (self.sp_w, self.sp_h):
            w.setEnabled(is_p)
        lay = self.props.layout()
        for w, show in ((self.ck_title, bool(panels)), (self.ed_title, len(panels) == 1),
                        (self.cb_sb, bool(panels)), (self.ed_text, len(texts) == 1 and not panels),
                        (self.sp_pt, bool(texts) and not panels),
                        (self.ck_bold, bool(texts) and not panels),
                        (self.b_color, bool(texts) and not panels)):
            w.setVisible(show)
            lab = lay.labelForField(w)
            if lab is not None:
                lab.setVisible(show)
        if panels:
            p0 = panels[0] if it not in panels else it
            self.ck_title.setChecked(bool(p0.data.get("title", True)))
            self.ed_title.setText(p0.data.get("title_text") or "")
            src = p0.source()
            self.ed_title.setPlaceholderText((src or {}).get("title") or "(channel name)")
            self.cb_sb.setCurrentIndex(max(0, self.cb_sb.findData(p0.data.get("sb"))))
        if texts and not panels:
            t0 = texts[0] if it not in texts else it
            self.ed_text.setText(t0.data.get("text", ""))
            self.sp_pt.setValue(float(t0.data.get("pt", 10)))
            self.ck_bold.setChecked(bool(t0.data.get("bold")))
        for w in ws:
            w.blockSignals(False)
        if it is not None:
            self.show_pos(it)
        else:
            self.lbl_pos.setText("")

    def _prop_geom(self, key, v):
        it = self.current
        if it is None:
            return
        self.push_undo("Geometry")
        if key in ("x", "y"):
            it.data[key] = round(float(v), 3)
            it.sync()
        elif isinstance(it, PanelItem):
            it.prepareGeometryChange()
            it.data["w"] = round(float(v) if key == "w" else float(v) / max(it.aspect(), 1e-6), 3)
            it.update()
        self.selection_changed()
        self.changed()

    def _prop(self, key, v):
        sel = self.selected_items()
        if key in ("title", "title_text", "sb"):
            targets = [s for s in sel if isinstance(s, PanelItem)]
            if key == "title_text":
                targets = [self.current] if isinstance(self.current, PanelItem) else targets[:1]
        else:
            targets = [s for s in sel if isinstance(s, TextItem)]
            if key == "text":
                targets = [self.current] if isinstance(self.current, TextItem) else targets[:1]
        targets = [t for t in targets if t is not None and t.data.get(key) != v]
        if not targets:
            return
        self.push_undo("Properties")
        for t in targets:
            t.prepareGeometryChange()
            if v is None and key in ("title_text",):
                t.data.pop(key, None)
            else:
                t.data[key] = v
            if key == "text":
                t.data.pop("letter", None)
            t.update()
        self.selection_changed()
        self.changed()

    def _pick_color(self):
        texts = [s for s in self.selected_items() if isinstance(s, TextItem)]
        if not texts:
            return
        c = QtWidgets.QColorDialog.getColor(QtGui.QColor(texts[0].data.get("color", "#000000")),
                                            self, "Text colour")
        if c.isValid():
            self._prop("color", c.name())

    # ---- export
    def _ask_path(self, kind):
        win = self.win
        out_dir = win.out_path("figures") if win.out_dir else None
        if out_dir is None:
            specs = list(self.sources.specs.values())
            out_dir = default_output_dir(specs[0]["file"]) if specs else Path.home()
        f = self._figure() or {}
        base = safe_name((f.get("title") or f.get("name") or "Figure") + " layout", 120)
        ext, filt = {"pdf": (".pdf", "PDF (*.pdf)"),
                     "pptx": (".pptx", "PowerPoint (*.pptx)"),
                     "png": (".png", "PNG image (*.png);;TIFF image (*.tif)")}[kind]
        path, sel = QtWidgets.QFileDialog.getSaveFileName(
            self, "Export layout", str(Path(out_dir) / (base + ext)), filt)
        if not path:
            return None
        if kind == "png" and "TIFF" in sel and not path.lower().endswith((".tif", ".tiff")):
            path = str(Path(path).with_suffix(".tif"))
        return path

    def export(self, kind, path=None, opts=None):
        """kind: 'pdf' | 'pptx' | 'png'. path / opts: given in tests (no dialogs)."""
        if self._exporting:
            return
        if not any(d["type"] == "panel" for d in self.lay["items"]):
            self.statusBar().showMessage("The layout has no panels yet", 5000)
            return
        if opts is None:
            opts = {}
            if kind == "pptx":
                opts = pptx_options_dialog(self, layout=True)
                if opts is None:
                    return
            elif kind == "png":
                dpi, ok = QtWidgets.QInputDialog.getInt(self, "Export image", "Resolution (dpi):",
                                                        600, 72, 2400, 50)
                if not ok:
                    return
                opts = {"dpi": dpi}
        if path is None:
            path = self._ask_path(kind)
            if not path:
                return
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._exporting = True
        self.pbar.setRange(0, 0)
        self.pbar.setVisible(True)
        self.statusBar().showMessage("Exporting …")
        lay = copy.deepcopy(self.lay)
        specs = [self.sources.specs[uid] for uid, _c, _k in self.sources.rows]
        pool, cache, sb_all = self.win.pool, self.win.cache, bool(self.win.sb_all)
        min_dpi = int((self.win.pdf_opts or {}).get("dpi", 0) or 0)
        self._last_export = path

        def job():
            try:
                rendered = render_sources(specs, pool, cache, None, sb_all)
                for sp, panels in zip(specs, rendered):
                    for pn in panels or []:
                        pn["scalebar_spec"] = _sb_spec(sp, pn)
                srcs = PanelSources()
                srcs.set(specs, rendered)
                n = export_layout(lay, srcs, kind, path, opts, min_dpi,
                                  progress=lambda a, b: self.sig_export_progress.emit(a, b))
                self.sig_export_done.emit(path, f"missing:{n}" if n else "")
            except Exception as e:
                traceback.print_exc()
                self.sig_export_done.emit("", str(e))
        if getattr(self.win, "_testing", False) and opts.get("sync"):
            job()
        else:
            threading.Thread(target=job, daemon=True, name="layout-export").start()

    def _on_export_progress(self, a, b):
        self.pbar.setRange(0, b)
        self.pbar.setValue(a)

    def _on_export_done(self, path, err):
        self._exporting = False
        self.pbar.setVisible(False)
        if not path:
            self.statusBar().showMessage(f"Export failed: {err}", 0)
            if not getattr(self.win, "_testing", False):
                QtWidgets.QMessageBox.warning(self, "Export failed", err)
            return
        extra = ""
        if err.startswith("missing:"):
            extra = f" – {err.split(':')[1]} panel(s) no longer in the figure were skipped"
        self.statusBar().showMessage(f"Saved: {Path(path).name}{extra}", 0)
        self.win.status(f"Layout saved: {Path(path).name}", "ok", 0)
        self.win._last_pdf = Path(path) if path.lower().endswith(".pdf") else \
            getattr(self.win, "_last_pdf", None)

    def closeEvent(self, e):
        self.changed()
        if hasattr(self, "_save_timer") and self._save_timer.isActive():
            self._save_timer.stop()
            self._save_project()
        super().closeEvent(e)


def _sb_spec(sp, pn):
    """Scale bar settings of a panel when it is switched on by hand."""
    from .core import zoom_scalebar
    sb = dict(sp.get("scalebar") or {})
    if not sb.get("um"):
        return {"on": False}
    if pn.get("zoom"):
        w = pn["rgb"].shape[1] * pn["px_um"]
        return zoom_scalebar(dict(sb, on=True), w) or {"on": False}
    return dict(sb, on=True)


def export_layout(lay, sources, kind, path, opts, min_dpi=0, progress=None):
    """Writes the layout; returns the number of skipped (missing) panels."""
    missing = 0
    n_pages = int(lay.get("n_pages", 1))
    if kind == "pdf":
        from matplotlib.backends.backend_pdf import PdfPages
        from . import APP_FULL_NAME, APP_NAME
        with PdfPages(str(path), metadata={"Creator": f"{APP_NAME} - {APP_FULL_NAME}"}) as pdf:
            for i, (fig, missing) in enumerate(layout_figures(lay, sources, min_dpi)):
                pdf.savefig(fig, dpi=300)
                if progress:
                    progress(i + 1, n_pages)
    elif kind == "pptx":
        from .pptx_export import FigureToSlides
        conv = FigureToSlides(opts.get("slide_format", "page"), opts.get("per_panel", False),
                              opts.get("burn", False),
                              (lambda ax: (ax._doma or {}).get("note"))
                              if opts.get("notes", True) else None)
        for i, (fig, missing) in enumerate(layout_figures(lay, sources, 0, for_slides=True)):
            conv.add_figure(fig)
            if progress:
                progress(i + 1, n_pages)
        conv.save(path)
    else:
        dpi = int(opts.get("dpi", 600))
        p = Path(path)
        for i, (fig, missing) in enumerate(layout_figures(lay, sources, 0)):
            out = p if n_pages == 1 else p.with_name(f"{p.stem}_page{i + 1}{p.suffix}")
            kw = {"pil_kwargs": {"compression": "tiff_lzw"}} \
                if out.suffix.lower() in (".tif", ".tiff") else {}
            fig.savefig(str(out), dpi=dpi, facecolor="white", **kw)
            if progress:
                progress(i + 1, n_pages)
    return missing


# ====================================================================== PowerPoint options
def pptx_options_dialog(parent, layout=False, stored=None):
    """Options of the PowerPoint export; None = cancelled."""
    from .pptx_export import SLIDE_FORMATS
    st = dict(stored or {})
    dlg = QtWidgets.QDialog(parent)
    dlg.setWindowTitle("Export PowerPoint")
    v = QtWidgets.QVBoxLayout(dlg)
    form = QtWidgets.QFormLayout()
    cb_fmt = QtWidgets.QComboBox()
    for k, lab in SLIDE_FORMATS:
        cb_fmt.addItem(lab if not (k == "page" and layout) else "Same as the layout page", k)
    cb_fmt.setCurrentIndex(max(0, cb_fmt.findData(st.get("slide_format", "16:9"))))
    form.addRow("Slide size", cb_fmt)
    cb_content = QtWidgets.QComboBox()
    cb_content.addItem("One slide per page", False)
    cb_content.addItem("One slide per panel (16:9)", True)
    cb_content.setCurrentIndex(1 if st.get("per_panel") else 0)
    form.addRow("Slides", cb_content)
    cb_burn = QtWidgets.QComboBox()
    cb_burn.addItem("Editable shapes, grouped with the picture", False)
    cb_burn.addItem("Burned into the picture", True)
    cb_burn.setCurrentIndex(1 if st.get("burn") else 0)
    cb_burn.setToolTip("Editable: scale bars, arrows, boxes and texts can be changed in "
                       "PowerPoint and scale with their picture (keep the group).\n"
                       "Burned in: they are part of the picture and can never be separated "
                       "from it.")
    form.addRow("Scale bars & annotations", cb_burn)
    ck_notes = QtWidgets.QCheckBox("Image information in the speaker notes")
    ck_notes.setChecked(st.get("notes", True))
    ck_notes.setToolTip("File, Z plane / projection, contrast and pixel size of every panel")
    form.addRow("", ck_notes)
    v.addLayout(form)
    note = QtWidgets.QLabel("Pictures are embedded losslessly with their original pixels; "
                            "titles, captions and labels stay editable text.")
    note.setObjectName("hint")
    note.setWordWrap(True)
    v.addWidget(note)
    bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok |
                                    QtWidgets.QDialogButtonBox.Cancel)
    bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Export …")
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    v.addWidget(bb)
    if dlg.exec() != QtWidgets.QDialog.Accepted:
        return None
    return {"slide_format": cb_fmt.currentData(), "per_panel": bool(cb_content.currentData()),
            "burn": bool(cb_burn.currentData()), "notes": ck_notes.isChecked()}
