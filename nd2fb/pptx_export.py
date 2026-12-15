"""PowerPoint export: rebuilds figure pages as editable slides.

Works on the matplotlib pages that the PDF export (core.build_pdf) and the free layout
(layout.py) draw, so the slides show exactly what the PDF shows:
  - every panel is its own picture, embedded with its original pixels (no recompression),
  - titles, captions, section headings and labels are real text boxes,
  - scale bars and annotations (arrows, boxes, ellipses, text) are PowerPoint shapes,
    grouped with their panel so they move and scale with it (or burned into the picture),
  - the speaker notes list where every panel comes from (file, plane, contrast, pixel size).

Slides: the page size of the figure (A4 / layout page), 16:9 or 4:3 (page scaled to fit),
or one panel per slide (16:9)."""

import io
import math
import re

import numpy as np

SLIDE_FORMATS = [("page", "Same as the figure page"), ("16:9", "Widescreen 16:9"),
                 ("4:3", "Standard 4:3")]
SLIDE_SIZE_IN = {"16:9": (13.333, 7.5), "4:3": (10.0, 7.5)}
EMU_PER_IN = 914400
FONT = "Arial"
MIN_DPI = 300           # pictures are enlarged (pixel repeat, no new values) to at least this
MAX_SIDE_PX = 6000


def _rgb(c, default=(0, 0, 0)):
    from matplotlib.colors import to_rgb
    try:
        r, g, b = to_rgb(c)
    except Exception:
        r, g, b = default
    from pptx.dml.color import RGBColor
    return RGBColor(int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))


def _is_none_color(c):
    if c is None:
        return True
    if isinstance(c, str) and c.lower() == "none":
        return True
    try:
        return len(c) == 4 and float(c[3]) == 0.0
    except Exception:
        return False


def png_bytes(rgb, upscale_to=None):
    """Lossless PNG of an RGB uint8 array; upscale_to: minimum edge length in pixels
    (every pixel repeated f x f, sharp in PowerPoint which smooths enlarged pictures)."""
    from PIL import Image
    a = np.ascontiguousarray(rgb)
    if a.ndim == 3 and a.shape[2] == 4:
        a = a[..., :3]
    if upscale_to:
        n = max(a.shape[:2])
        f = int(math.ceil(upscale_to / max(n, 1)))
        f = max(1, min(f, MAX_SIDE_PX // max(n, 1)))
        if f > 1:
            a = np.repeat(np.repeat(a, f, axis=0), f, axis=1)
    buf = io.BytesIO()
    Image.fromarray(a).save(buf, format="PNG", optimize=False)
    buf.seek(0)
    return buf


def _inside(pts, bb, tol=0.02):
    """All points inside the panel rectangle (inches, small tolerance)?"""
    return all(bb[0] - tol <= x <= bb[2] + tol and bb[1] - tol <= y <= bb[3] + tol
               for x, y in pts)


def _clip_segment(a, b, bb):
    """Line segment clipped to the rectangle bb (Liang-Barsky), or None."""
    x0, y0 = a
    dx, dy = b[0] - x0, b[1] - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - bb[0]), (dx, bb[2] - x0), (-dy, y0 - bb[1]), (dy, bb[3] - y0)):
        if p == 0:
            if q < 0:
                return None
            continue
        r = q / p
        if p < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 > t1:
            return None
    return (x0 + t0 * dx, y0 + t0 * dy), (x0 + t1 * dx, y0 + t1 * dy)


class _Mapper:
    """Figure inches (origin top left) -> slide EMU: uniform scale + offset."""

    def __init__(self, scale=1.0, ox=0.0, oy=0.0):
        self.s, self.ox, self.oy = scale, ox, oy

    def x(self, xin):
        return int(round((self.ox + xin * self.s) * EMU_PER_IN))

    def y(self, yin):
        return int(round((self.oy + yin * self.s) * EMU_PER_IN))

    def L(self, lin):
        return max(1, int(round(lin * self.s * EMU_PER_IN)))

    def pt(self, p):
        return p * self.s


class FigureToSlides:
    """Collects matplotlib figure pages and writes them as a .pptx.

    slide_format: 'page' | '16:9' | '4:3'
    per_panel:    one slide per panel instead of one per page
    burn:         scale bars and annotations burned into the pictures
    note_of:      callable(ax) -> text for the speaker notes, or None"""

    def __init__(self, slide_format="page", per_panel=False, burn=False, note_of=None,
                 title=""):
        from pptx import Presentation
        self.prs = Presentation()
        self.fmt = slide_format if slide_format in ("page", "16:9", "4:3") else "page"
        self.per_panel = bool(per_panel)
        self.burn = bool(burn)
        self.note_of = note_of
        self._size_set = False
        self.n_slides = 0
        if title:
            self.prs.core_properties.title = title
        from . import APP_FULL_NAME, APP_NAME
        self.prs.core_properties.author = ""
        self.prs.core_properties.comments = f"Created with {APP_NAME} - {APP_FULL_NAME}"

    # ------------------------------------------------------------ slides
    def _set_size(self, w_in, h_in):
        if not self._size_set:
            self.prs.slide_width = int(round(w_in * EMU_PER_IN))
            self.prs.slide_height = int(round(h_in * EMU_PER_IN))
            self._size_set = True

    def _new_slide(self):
        layout = self.prs.slide_layouts[6]          # blank
        slide = self.prs.slides.add_slide(layout)
        self.n_slides += 1
        return slide

    def add_figure(self, fig):
        """Adds one matplotlib page (one slide, or one slide per panel)."""
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        canvas = FigureCanvasAgg(fig)
        rend = canvas.get_renderer()
        W, H = fig.get_size_inches()
        axes = [ax for ax in fig.axes if getattr(ax, "_doma", None) is not None]
        for ax in axes:
            ax.apply_aspect()
        burned = self._burn_images(fig, axes) if self.burn else {}
        if self.per_panel:
            sw, sh = SLIDE_SIZE_IN["16:9"]
            self._set_size(sw, sh)
            for ax in axes:
                self._panel_slide(fig, ax, rend, sw, sh, burned.get(id(ax)))
            return
        if self.fmt == "page":
            sw, sh = W, H
            m = _Mapper()
        else:               # the used part of the page, as large as fits on the slide
            sw, sh = SLIDE_SIZE_IN[self.fmt]
            cx0, cy0, cx1, cy1 = self._content_box(fig, rend, axes)
            pad = 0.35
            cw, ch = max(cx1 - cx0, 0.1), max(cy1 - cy0, 0.1)
            s = min((sw - 2 * pad) / cw, (sh - 2 * pad) / ch)
            m = _Mapper(s, (sw - cw * s) / 2 - cx0 * s, (sh - ch * s) / 2 - cy0 * s)
        self._set_size(sw, sh)
        slide = self._new_slide()
        shapes = slide.shapes
        for art in fig.artists + list(getattr(fig, "lines", [])):
            self._fig_line(shapes, art, fig, m)
        # texts and panels in the stacking order of the page
        order = sorted([(t.get_zorder(), k, "t", t) for k, t in enumerate(fig.texts)] +
                       [(ax.get_zorder(), k, "a", ax) for k, ax in enumerate(axes)],
                       key=lambda q: (q[0], q[2] == "t", q[1]))
        notes = []
        for _z, _k, kind, obj in order:
            if kind == "t":
                self._fig_text(shapes, obj, fig, rend, m)
                continue
            ax = obj
            self._axes(shapes, ax, fig, rend, m, burned.get(id(ax)))
            if self.note_of:
                n = self.note_of(ax)
                if n:
                    notes.append(n)
        if notes:
            slide.notes_slide.notes_text_frame.text = "\n\n".join(dict.fromkeys(notes))

    def _content_box(self, fig, rend, axes):
        """(x0, y0, x1, y1) in inches of everything drawn on the page (no page number)."""
        W, H = fig.get_size_inches()
        xs, ys = [], []
        for ax in axes:
            x0, y0, w, h = self._img_rect(ax, fig)
            xs += [x0, x0 + w]
            ys += [y0 - (ax.title.get_fontsize() * 1.5 / 72.0 if ax.title.get_text() else 0),
                   y0 + h]
        for t in fig.texts:
            if not t.get_text().strip() or (t.get_position()[1] < 0.02 and
                                            re.fullmatch(r"\d+/\d+", t.get_text().strip())):
                continue
            try:
                bb = t.get_window_extent(renderer=rend)
            except Exception:
                continue
            a = self._disp_to_in(fig, bb.x0, bb.y1)
            b = self._disp_to_in(fig, bb.x1, bb.y0)
            xs += [a[0], b[0]]
            ys += [a[1], b[1]]
        for ln in fig.artists + list(getattr(fig, "lines", [])):
            try:
                for x, y in ln.get_transform().transform(ln.get_xydata()):
                    xi, yi = self._disp_to_in(fig, x, y)
                    xs.append(xi)
                    ys.append(yi)
            except Exception:
                pass
        if not xs:
            return 0.0, 0.0, W, H
        return max(0.0, min(xs)), max(0.0, min(ys)), min(W, max(xs)), min(H, max(ys))

    def _panel_slide(self, fig, ax, rend, sw, sh, burned):
        """One panel, as large as fits on a 16:9 slide below its title."""
        W, H = fig.get_size_inches()
        x0, y0, w_in, h_in = self._img_rect(ax, fig)
        title_h = 0.5
        avail_w, avail_h = sw - 1.0, sh - 1.0 - title_h
        s = min(avail_w / max(w_in, 1e-6), avail_h / max(h_in, 1e-6))
        ox = (sw - w_in * s) / 2 - x0 * s
        oy = 0.5 + title_h + (avail_h - h_in * s) / 2 - y0 * s
        m = _Mapper(s, ox, oy)
        slide = self._new_slide()
        self._axes(slide.shapes, ax, fig, rend, m, burned, title_pt=14)
        if self.note_of:
            n = self.note_of(ax)
            if n:
                slide.notes_slide.notes_text_frame.text = n

    # ------------------------------------------------------------ geometry
    @staticmethod
    def _disp_to_in(fig, x, y):
        """Display pixels (origin bottom left) -> inches (origin top left)."""
        dpi = fig.dpi
        H = fig.get_size_inches()[1]
        return x / dpi, H - y / dpi

    def _img_rect(self, ax, fig):
        """(x, y, w, h) in inches of the picture inside the axes."""
        im = ax.images[0] if ax.images else None
        if im is not None:
            h, w = im.get_array().shape[:2]
            (ax0, ay0), (ax1, ay1) = ax.transData.transform([(-0.5, h - 0.5), (w - 0.5, -0.5)])
        else:
            bb = ax.get_position(original=False)
            Wf, Hf = fig.get_size_inches() * fig.dpi
            ax0, ay0, ax1, ay1 = bb.x0 * Wf, bb.y0 * Hf, bb.x1 * Wf, bb.y1 * Hf
        x0, ytop = self._disp_to_in(fig, min(ax0, ax1), max(ay0, ay1))
        x1, ybot = self._disp_to_in(fig, max(ax0, ax1), min(ay0, ay1))
        return x0, ytop, x1 - x0, ybot - ytop

    def _data_to_in(self, ax, fig, pts):
        d = ax.transData.transform(np.asarray(pts, float).reshape(-1, 2))
        return [self._disp_to_in(fig, x, y) for x, y in d]

    # ------------------------------------------------------------ elements
    def _textbox(self, shapes, text, x_in, y_in, size_pt, color, bold, ha, va, m,
                 width_in=None):
        from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
        from pptx.util import Pt
        h_in = size_pt / 72.0 * 1.35
        w_in = width_in if width_in else max(0.3, 0.62 * size_pt / 72.0 * max(len(text), 1) + 0.1)
        left = {"left": x_in, "center": x_in - w_in / 2, "right": x_in - w_in}.get(ha, x_in)
        top = {"top": y_in, "center": y_in - h_in / 2, "center_baseline": y_in - h_in / 2,
               "bottom": y_in - h_in, "baseline": y_in - h_in * 0.8}.get(va, y_in)
        tb = shapes.add_textbox(m.x(left), m.y(top), m.L(w_in), m.L(h_in))
        tf = tb.text_frame
        tf.word_wrap = False
        tf.auto_size = MSO_AUTO_SIZE.NONE
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        tf.vertical_anchor = {"top": MSO_ANCHOR.TOP, "bottom": MSO_ANCHOR.BOTTOM,
                              "baseline": MSO_ANCHOR.BOTTOM}.get(va, MSO_ANCHOR.MIDDLE)
        p = tf.paragraphs[0]
        p.alignment = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER,
                       "right": PP_ALIGN.RIGHT}.get(ha, PP_ALIGN.LEFT)
        r = p.add_run()
        r.text = text
        f = r.font
        f.name = FONT
        f.size = Pt(max(1.0, round(m.pt(size_pt) * 2) / 2))
        f.bold = bool(bold)
        f.color.rgb = _rgb(color)
        return tb

    def _fig_text(self, shapes, t, fig, rend, m):
        text = t.get_text()
        if not text.strip():
            return
        if t.get_position()[1] < 0.02 and re.fullmatch(r"\d+/\d+", text.strip()):
            return                      # page number of the PDF: slides have their own
        x, y = t.get_transform().transform(t.get_position())
        xin, yin = self._disp_to_in(fig, x, y)
        bold = str(t.get_fontweight()) in ("bold", "heavy", "700", "800", "900")
        try:
            w_in = t.get_window_extent(renderer=rend).width / fig.dpi * 1.15 + 0.05
        except Exception:
            w_in = None
        self._textbox(shapes, text, xin, yin, t.get_fontsize(), t.get_color(), bold,
                      t.get_ha(), t.get_va(), m, w_in)

    def _line(self, shapes, p0, p1, color, lw_pt, dashed, m):
        from pptx.enum.dml import MSO_LINE_DASH_STYLE
        from pptx.enum.shapes import MSO_CONNECTOR
        from pptx.util import Pt
        c = shapes.add_connector(MSO_CONNECTOR.STRAIGHT, m.x(p0[0]), m.y(p0[1]), m.x(p1[0]),
                                 m.y(p1[1]))
        c.line.color.rgb = _rgb(color)
        c.line.width = Pt(max(0.25, m.pt(lw_pt)))
        if dashed:
            c.line.dash_style = MSO_LINE_DASH_STYLE.DASH
        return c

    def _fig_line(self, shapes, ln, fig, m):
        from matplotlib.lines import Line2D
        if not isinstance(ln, Line2D):
            return
        xy = ln.get_transform().transform(ln.get_xydata())
        pts = [self._disp_to_in(fig, x, y) for x, y in xy]
        for a, b in zip(pts[:-1], pts[1:]):
            self._line(shapes, a, b, ln.get_color(), ln.get_linewidth(),
                       ln.get_linestyle() not in ("-", "solid"), m)

    def _burn_images(self, fig, axes):
        """Pictures with scale bar and annotations drawn in: the page rendered at a
        resolution that keeps every panel's pixels, cut out per panel."""
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        need = 150.0
        for ax in axes:
            if ax.images:
                h, w = ax.images[0].get_array().shape[:2]
                _x, _y, w_in, _h = self._img_rect(ax, fig)
                need = max(need, w / max(w_in, 1e-6))
        dpi = float(min(need, 600.0))
        old = fig.dpi
        titles = [(ax, ax.title.get_visible()) for ax in axes]
        for ax, _v in titles:
            ax.title.set_visible(False)
        fig.set_dpi(dpi)
        try:
            canvas = FigureCanvasAgg(fig)
            canvas.draw()
            buf = np.asarray(canvas.buffer_rgba())
            Hpx = buf.shape[0]
            out = {}
            for ax in axes:
                x0, y0, w_in, h_in = self._img_rect(ax, fig)
                c0, r0 = int(round(x0 * dpi)), int(round(y0 * dpi))
                c1, r1 = int(round((x0 + w_in) * dpi)), int(round((y0 + h_in) * dpi))
                r0, r1 = max(0, r0), min(Hpx, r1)
                if r1 > r0 and c1 > c0:
                    out[id(ax)] = buf[r0:r1, c0:c1, :3].copy()
        finally:
            fig.set_dpi(old)
            for ax, v in titles:
                ax.title.set_visible(v)
        for ax in axes:
            ax.apply_aspect()
        return out

    def _axes(self, shapes, ax, fig, rend, m, burned=None, title_pt=None):
        """Picture + title + (grouped) scale bar and annotations of one panel."""
        from matplotlib import patches as mp
        from matplotlib.lines import Line2D
        from pptx.enum.shapes import MSO_SHAPE
        info = ax._doma
        x0, y0, w_in, h_in = self._img_rect(ax, fig)
        # title above the picture
        t = ax.title
        if t.get_text().strip() and t.get_visible():
            bold = str(t.get_fontweight()) in ("bold", "heavy", "700")
            fs = t.get_fontsize() if title_pt is None else title_pt / max(m.s, 1e-6)
            gap = float(info.get("col_gap", 0.04))
            self._textbox(shapes, t.get_text(), x0 + w_in / 2, y0 - 1.5 / 72.0, fs,
                          t.get_color(), bold, "center", "bottom", m, width_in=w_in + gap * 0.6)
        overlays = [] if burned is not None else \
            [a for a in list(ax.lines) + list(ax.patches) + list(ax.texts)]
        grp = shapes.add_group_shape() if overlays else None
        target = grp.shapes if grp is not None else shapes
        if burned is not None:
            rgb = burned
        elif ax.images:
            rgb = ax.images[0].get_array()
            rgb = np.asarray(rgb)
            if rgb.dtype != np.uint8:
                rgb = np.clip(rgb * (255 if rgb.max() <= 1.0 else 1), 0, 255).astype(np.uint8)
        else:
            rgb = None
        if rgb is not None:
            need = int(math.ceil(MIN_DPI * w_in * m.s)) if burned is None else None
            target.add_picture(png_bytes(rgb, need), m.x(x0), m.y(y0), m.L(w_in), m.L(h_in))
        if not overlays:
            return
        ax_bb = (x0, y0, x0 + w_in, y0 + h_in)
        for art in overlays:
            try:
                if isinstance(art, Line2D):
                    pts = self._data_to_in(ax, fig, art.get_xydata())
                    for a, b in zip(pts[:-1], pts[1:]):
                        seg = _clip_segment(a, b, ax_bb)
                        if seg is None:
                            continue
                        a, b = seg
                        self._line(target, a, b, art.get_color(), art.get_linewidth(),
                                   art.get_linestyle() not in ("-", "solid"), m)
                elif isinstance(art, mp.Polygon):
                    pts = self._data_to_in(ax, fig, art.get_xy())
                    if not _inside(pts, ax_bb):
                        continue        # (partly) outside the panel: the PDF clips it
                    ff = target.build_freeform(m.x(pts[0][0]), m.y(pts[0][1]), scale=1.0)
                    ff.add_line_segments([(m.x(px), m.y(py)) for px, py in pts[1:]], close=True)
                    shp = ff.convert_to_shape()
                    self._style(shp, art, m)
                elif isinstance(art, (mp.Rectangle, mp.Ellipse)):
                    if isinstance(art, mp.Rectangle):
                        xa, ya = art.get_x(), art.get_y()
                        pts = self._data_to_in(ax, fig, [(xa, ya), (xa + art.get_width(),
                                                                    ya + art.get_height())])
                        kind = MSO_SHAPE.RECTANGLE
                    else:
                        cx, cy = art.center
                        pts = self._data_to_in(ax, fig, [(cx - art.width / 2, cy - art.height / 2),
                                                         (cx + art.width / 2, cy + art.height / 2)])
                        kind = MSO_SHAPE.OVAL
                    if not _inside(pts, ax_bb):
                        continue
                    (ax_, ay_), (bx_, by_) = pts
                    lx, ty = min(ax_, bx_), min(ay_, by_)
                    shp = target.add_shape(kind, m.x(lx), m.y(ty), m.L(abs(bx_ - ax_)),
                                           m.L(abs(by_ - ay_)))
                    self._style(shp, art, m)
                elif hasattr(art, "get_text"):
                    text = art.get_text()
                    if not text.strip():
                        continue
                    (xin, yin), = self._data_to_in(ax, fig, [art.get_position()])
                    if not (ax_bb[0] - 0.01 <= xin <= ax_bb[2] + 0.01
                            and ax_bb[1] - 0.01 <= yin <= ax_bb[3] + 0.01):
                        continue          # clipped away in the PDF as well
                    bold = str(art.get_fontweight()) in ("bold", "heavy", "700")
                    self._textbox(target, text, xin, yin, art.get_fontsize(), art.get_color(),
                                  bold, art.get_ha(), art.get_va(), m)
            except Exception:
                import traceback
                traceback.print_exc()

    def _style(self, shp, art, m):
        from pptx.enum.dml import MSO_LINE_DASH_STYLE
        from pptx.util import Pt
        fc = art.get_facecolor() if art.get_fill() else None
        if fc is None or _is_none_color(fc):
            shp.fill.background()
        else:
            shp.fill.solid()
            shp.fill.fore_color.rgb = _rgb(fc)
        ec = art.get_edgecolor()
        lw = art.get_linewidth()
        if _is_none_color(ec) or not lw:
            shp.line.fill.background()
        else:
            shp.line.color.rgb = _rgb(ec)
            shp.line.width = Pt(max(0.25, m.pt(lw)))
            ls = art.get_linestyle()
            if ls not in ("-", "solid", None):
                shp.line.dash_style = MSO_LINE_DASH_STYLE.DASH
        shp.shadow.inherit = False

    def save(self, path):
        if not self.n_slides:
            raise ValueError("nothing to export")
        self.prs.save(str(path))


def spec_note(spec, px_um=None):
    """Speaker notes: where a panel comes from."""
    from pathlib import Path
    lines = [f"File: {Path(spec.get('file', '')).name}"
             + (f"  (series {int(spec.get('series', 0)) + 1})" if spec.get("series") else "")]
    zm = spec.get("z_mode")
    if zm == "mip":
        lines.append(f"Maximum projection, Z {int(spec.get('zmin', 0)) + 1}"
                     f"–{int(spec.get('zmax', 0)) + 1}")
    else:
        lines.append(f"Z plane {int(spec.get('z', 0)) + 1}")
    if spec.get("t"):
        lines.append(f"Time point {int(spec['t']) + 1}")
    names = spec.get("names") or []
    rng = spec.get("ranges") or []
    if names and rng:
        lines.append("Contrast: " + "; ".join(
            f"{n} {float(r[0]):g}–{float(r[1]):g}" for n, r in zip(names, rng)))
    roi = spec.get("roi")
    if roi:
        lines.append(f"Crop: {float(roi.get('side_um', 0)):g} µm, centre "
                     f"({float(roi.get('cx', 0)):.0f}, {float(roi.get('cy', 0)):.0f}) px")
    px = px_um if px_um else spec.get("px_um")
    if px:
        lines.append(f"Pixel size: {float(px):.4g} µm")
    if spec.get("caption"):
        lines.insert(0, str(spec["caption"]))
    return "\n".join(lines)


def build_pptx(entries, pool, out, slide_format="page", per_panel=False, burn=False,
               notes=True, progress=None, cancel=None, **pdf_kwargs):
    """The figure (same entries and options as core.build_pdf) as a PowerPoint file."""
    from .core import build_pdf
    specs = [e for e in entries if "_section" not in e]

    def note_of(ax):
        info = getattr(ax, "_doma", None) or {}
        if "note" in info:
            return info["note"]
        i = info.get("spec")
        if i is None or not (0 <= i < len(specs)):
            return None
        return spec_note(specs[i], info.get("px_um"))

    conv = FigureToSlides(slide_format, per_panel, burn, note_of if notes else None,
                          title=pdf_kwargs.get("title", ""))

    def sink(page_no, total, fig):
        if cancel is not None and cancel.is_set():
            return False
        conv.add_figure(fig)
        if progress:
            progress(page_no, total)
        return True

    pdf_kwargs.pop("crops_dir", None)
    pdf_kwargs.pop("min_dpi", None)
    pdf_kwargs.pop("progress", None)
    build_pdf(entries, pool, None, page_sink=sink, preview_px=None, **pdf_kwargs)
    if cancel is not None and cancel.is_set():
        return None
    conv.save(out)
    return out
