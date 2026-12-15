"""Annotations of figure panels: arrows, arrowheads, lines, boxes, ellipses and text.

An annotation belongs to an image (file + series), not to a single panel: its points are
stored in pixels of the whole image, so it stays on the structure it marks, whatever crop a
panel shows. Every panel of that image draws it (where it lies inside the crop), in the
preview, the PDF, the layout preview and on the clipboard - with the same geometry.

annotation = {"type": "arrow" | "head" | "line" | "rect" | "ellipse" | "text",
              "pts": [[x, y], [x, y]]   (image pixels; text: one point = its centre),
              "color": "white" ..., "size": 1.0, "dash": False, "text": "",
              "on": "all" | "merge" | <channel index>,
              "roi": the crop it was drawn in, "only_roi": False (only panels with that crop)}

Sizes are relative to the panel (like the scale bar): a 'Normal' arrow looks the same in a
small and a large panel."""

import math

COLORS = [("white", (1.0, 1.0, 1.0)), ("yellow", (1.0, 0.9, 0.1)), ("black", (0.0, 0.0, 0.0)),
          ("red", (1.0, 0.25, 0.25)), ("green", (0.25, 1.0, 0.25)), ("cyan", (0.0, 1.0, 1.0)),
          ("magenta", (1.0, 0.2, 1.0)), ("blue", (0.35, 0.55, 1.0)),
          ("orange", (1.0, 0.6, 0.1))]
COLOR_RGB = dict(COLORS)
SIZES = [("Small", 0.7), ("Normal", 1.0), ("Large", 1.4), ("Extra large", 2.0)]
TYPES = [("arrow", "Arrow"), ("head", "Arrowhead"), ("line", "Line"), ("rect", "Box"),
         ("ellipse", "Ellipse"), ("text", "Text")]
TYPE_NAME = dict(TYPES)

LW = 0.011          # line width, fraction of the panel side (scale bar: 0.0146)
HEAD = 0.075        # arrowhead length, fraction of the panel side
FONT = 0.065        # text height, fraction of the panel side (scale bar label: 0.051)


def rgb_of(a):
    return COLOR_RGB.get(a.get("color", "white"), (1.0, 1.0, 1.0))


def same_roi(r1, r2):
    if not r1 and not r2:
        return True
    if not r1 or not r2:
        return False
    return all(abs(float(r1.get(k, 0)) - float(r2.get(k, 0))) < 1e-6
               for k in ("cx", "cy", "side_um"))


def visible(a, kind, roi=None):
    """Is the annotation drawn on a panel of this kind (channel index or 'comp')?"""
    on = a.get("on", "all")
    if on == "merge" and kind != "comp":
        return False
    if on == "zoom" and kind != "zoom":
        return False
    if on == "notzoom" and kind == "zoom":
        return False
    if isinstance(on, int) and not isinstance(on, bool) and kind != on:
        return False
    if a.get("only_roi") and not same_roi(a.get("roi"), roi):
        return False
    return True


def panel_kinds(spec):
    """Kind of every panel of a spec, in the order of panels_from_crop."""
    from .core import shown_channels
    kinds = list(shown_channels(spec))
    if any(spec.get("comp") or []):
        kinds.append("comp")
    if spec.get("zoom"):
        kinds.append("zoom")
    return kinds


def with_zoom(annots, spec, zbox):
    """The annotations plus the frame of the zoom region (in the merge, or in every panel)
    and the frame around the zoom panel - same colour, so the reader sees where it is from."""
    z = spec.get("zoom")
    if not z or zbox is None:
        return list(annots)
    x0, x1, y0, y1 = zbox
    col = z.get("color", "white")
    size = float(z.get("size", 1.0) or 1.0)
    on = "merge" if z.get("box", "merge") == "merge" and any(spec.get("comp") or []) \
        else "notzoom"
    out = list(annots)
    out.append({"type": "rect", "pts": [[x0, y0], [x1, y1]], "color": col, "size": size,
                "dash": bool(z.get("dash")), "on": on, "_zoom": True})
    if z.get("frame", True):
        out.append({"type": "frame", "pts": [[x0, y0], [x1, y1]], "color": col, "size": size,
                    "on": "zoom", "_zoom": True})
    return out


def _scale(box, w, h):
    x0, x1, y0, y1 = box
    return w / max(x1 - x0, 1e-9), h / max(y1 - y0, 1e-9)


def to_panel(pt, box, w, h):
    sx, sy = _scale(box, w, h)
    return ((float(pt[0]) - box[0]) * sx, (float(pt[1]) - box[2]) * sy)


def to_image(pt, box, w, h):
    sx, sy = _scale(box, w, h)
    return (box[0] + float(pt[0]) / sx, box[2] + float(pt[1]) / sy)


def _head(tip, tail, hl):
    """Triangle of an arrowhead: tip, and the two corners of its base."""
    dx, dy = tip[0] - tail[0], tip[1] - tail[1]
    L = math.hypot(dx, dy) or 1.0
    ux, uy = dx / L, dy / L
    bx, by = tip[0] - ux * hl, tip[1] - uy * hl
    hw = hl * 0.36
    return [tip, (bx - uy * hw, by + ux * hw), (bx + uy * hw, by - ux * hw)], (bx, by)


def primitives(a, box, w, h):
    """What to draw for one annotation, in panel pixels (0..w, 0..h, edges):
    ("path", [points], lw, dash) | ("poly", [points]) | ("rect", x, y, w, h, lw, dash) |
    ("ellipse", cx, cy, rx, ry, lw, dash) | ("text", x, y, text, font height)"""
    side = max(w, h)
    size = float(a.get("size", 1.0) or 1.0)
    lw = LW * size * side
    dash = bool(a.get("dash"))
    pts = [to_panel(p, box, w, h) for p in a.get("pts") or []]
    t = a.get("type")
    if not pts:
        return []
    if t == "text":
        return [("text", pts[0][0], pts[0][1], str(a.get("text", "")), FONT * size * side)]
    if t == "frame":                    # around the whole panel (zoom panel)
        lw2 = lw * 1.4
        return [("rect", lw2 / 2, lw2 / 2, w - lw2, h - lw2, lw2, False)]
    if len(pts) < 2:
        return []
    p0, p1 = pts[0], pts[1]
    if t == "line":
        return [("path", [p0, p1], lw, dash)]
    if t in ("arrow", "head"):
        L = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        hl = HEAD * size * side * (1.25 if t == "head" else 1.0)
        if t == "arrow":
            hl = min(hl, 0.8 * L) if L > 0 else hl
        tri, base = _head(p1, p0, hl)
        out = [("poly", tri)]
        if t == "arrow" and L > hl:
            # the shaft ends inside the head (no gap at the base)
            ux, uy = (p1[0] - p0[0]) / L, (p1[1] - p0[1]) / L
            end = (base[0] + ux * hl * 0.3, base[1] + uy * hl * 0.3)
            out.insert(0, ("path", [p0, end], lw, dash))
        return out
    x0, x1 = sorted((p0[0], p1[0]))
    y0, y1 = sorted((p0[1], p1[1]))
    if t == "rect":
        return [("rect", x0, y0, x1 - x0, y1 - y0, lw, dash)]
    if t == "ellipse":
        return [("ellipse", (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2, lw,
                 dash)]
    return []


def bounds(a, box, w, h):
    """Bounding box (x0, y0, x1, y1) in panel pixels."""
    xs, ys = [], []
    for pr in primitives(a, box, w, h):
        k = pr[0]
        if k == "path":
            xs += [p[0] for p in pr[1]]
            ys += [p[1] for p in pr[1]]
        elif k == "poly":
            xs += [p[0] for p in pr[1]]
            ys += [p[1] for p in pr[1]]
        elif k == "rect":
            xs += [pr[1], pr[1] + pr[3]]
            ys += [pr[2], pr[2] + pr[4]]
        elif k == "ellipse":
            xs += [pr[1] - pr[3], pr[1] + pr[3]]
            ys += [pr[2] - pr[4], pr[2] + pr[4]]
        elif k == "text":
            tw = 0.58 * pr[4] * max(len(pr[3]), 1)
            xs += [pr[1] - tw / 2, pr[1] + tw / 2]
            ys += [pr[2] - pr[4] / 2, pr[2] + pr[4] / 2]
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _seg_dist(p, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def distance(a, pt, box, w, h):
    """Distance of a panel point to the drawn annotation (panel pixels)."""
    best = float("inf")
    for pr in primitives(a, box, w, h):
        k = pr[0]
        if k == "path":
            best = min(best, _seg_dist(pt, pr[1][0], pr[1][1]))
        elif k == "poly":
            tri = pr[1]
            best = min(best, *(_seg_dist(pt, tri[i], tri[(i + 1) % 3]) for i in range(3)))
            if _inside(pt, tri):
                best = 0.0
        elif k == "rect":
            x, y, rw, rh = pr[1:5]
            c = [(x, y), (x + rw, y), (x + rw, y + rh), (x, y + rh)]
            best = min(best, *(_seg_dist(pt, c[i], c[(i + 1) % 4]) for i in range(4)))
        elif k == "ellipse":
            cx, cy, rx, ry = pr[1:5]
            if rx <= 0 or ry <= 0:
                best = min(best, math.hypot(pt[0] - cx, pt[1] - cy))
                continue
            r = math.hypot((pt[0] - cx) / rx, (pt[1] - cy) / ry)
            best = min(best, abs(r - 1.0) * min(rx, ry))
        elif k == "text":
            b = bounds(a, box, w, h)
            if b and b[0] <= pt[0] <= b[2] and b[1] <= pt[1] <= b[3]:
                best = 0.0
            elif b:
                best = min(best, math.hypot(max(b[0] - pt[0], 0, pt[0] - b[2]),
                                            max(b[1] - pt[1], 0, pt[1] - b[3])))
    return best


def _inside(p, tri):
    def s(a, b, c):
        return (a[0] - c[0]) * (b[1] - c[1]) - (b[0] - c[0]) * (a[1] - c[1])
    d1, d2, d3 = s(p, tri[0], tri[1]), s(p, tri[1], tri[2]), s(p, tri[2], tri[0])
    neg = d1 < 0 or d2 < 0 or d3 < 0
    pos = d1 > 0 or d2 > 0 or d3 > 0
    return not (neg and pos)


def hit(annots, pt, box, w, h, kind, roi=None, tol=6.0):
    """Index of the topmost annotation at a panel point (or None)."""
    for i in range(len(annots) - 1, -1, -1):
        a = annots[i]
        if visible(a, kind, roi) and distance(a, pt, box, w, h) <= tol:
            return i
    return None


def moved(a, dx, dy):
    b = dict(a)
    b["pts"] = [[float(p[0]) + dx, float(p[1]) + dy] for p in a.get("pts") or []]
    return b


def describe(a):
    t = TYPE_NAME.get(a.get("type"), "Annotation")
    if a.get("type") == "text":
        return f"Text '{a.get('text', '')}'"
    return t


# ----------------------------------------------------------------- drawing with Qt
def draw_qt(p, annots, box, iw, ih, kind, ox=0.0, oy=0.0, s=1.0, roi=None, selected=None,
            clip=None):
    """Draws the annotations of one panel with a QPainter. (ox, oy, s): position and scale
    of the panel image on the painter; clip: QRectF to clip to (the panel)."""
    from PySide6 import QtCore, QtGui
    from PySide6.QtCore import Qt
    if not annots:
        return
    p.save()
    if clip is not None:
        p.setClipRect(clip)
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)

    def P(pt):
        return QtCore.QPointF(ox + pt[0] * s, oy + pt[1] * s)
    for i, a in enumerate(annots):
        if not visible(a, kind, roi):
            continue
        r, g, b = rgb_of(a)
        col = QtGui.QColor(int(r * 255), int(g * 255), int(b * 255))
        for pr in primitives(a, box, iw, ih):
            k = pr[0]
            if k == "poly":
                p.setPen(Qt.NoPen)
                p.setBrush(col)
                p.drawPolygon(QtGui.QPolygonF([P(q) for q in pr[1]]))
                continue
            if k == "text":
                f = QtGui.QFont()
                f.setPixelSize(max(6, int(round(pr[4] * s))))
                f.setBold(True)
                p.setFont(f)
                p.setPen(col)
                c = P((pr[1], pr[2]))
                rect = QtCore.QRectF(c.x() - 2000, c.y() - pr[4] * s, 4000, 2 * pr[4] * s)
                p.drawText(rect, Qt.AlignCenter, pr[3])
                continue
            lw, dash = pr[-2], pr[-1]
            pen = QtGui.QPen(col, max(1.0, lw * s))
            pen.setCapStyle(Qt.RoundCap if not dash else Qt.FlatCap)
            pen.setJoinStyle(Qt.RoundJoin)
            if dash:
                pen.setDashPattern([3.0, 2.0])
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            if k == "path":
                p.drawLine(P(pr[1][0]), P(pr[1][1]))
            elif k == "rect":
                p.drawRect(QtCore.QRectF(P((pr[1], pr[2])), P((pr[1] + pr[3], pr[2] + pr[4]))))
            elif k == "ellipse":
                p.drawEllipse(P((pr[1], pr[2])), pr[3] * s, pr[4] * s)
        if selected is not None and i == selected:
            bb = bounds(a, box, iw, ih)
            if bb:
                pen = QtGui.QPen(QtGui.QColor(80, 160, 255), 1.2)
                pen.setDashPattern([3.0, 3.0])
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                m = 3.0
                p.drawRect(QtCore.QRectF(P((bb[0], bb[1])) - QtCore.QPointF(m, m),
                                         P((bb[2], bb[3])) + QtCore.QPointF(m, m)))
    p.restore()


def draw_qimage(img, annots, box, kind, roi=None):
    """Draws into a QImage of a whole panel (clipboard)."""
    from PySide6 import QtGui
    if not annots:
        return
    p = QtGui.QPainter(img)
    draw_qt(p, annots, box, img.width(), img.height(), kind, roi=roi)
    p.end()


# ------------------------------------------------------------ drawing with matplotlib
def draw_mpl(ax, annots, box, w, h, kind, side_in, roi=None):
    """Draws the annotations of one PDF panel. The axes show the panel image in data
    coordinates -0.5 .. w-0.5; side_in: edge length of the panel in inches."""
    if not annots:
        return
    from matplotlib import patches
    side = max(w, h)
    pt_per_px = side_in * 72.0 / max(side, 1)

    def D(q):
        return (q[0] - 0.5, q[1] - 0.5)
    for a in annots:
        if not visible(a, kind, roi):
            continue
        col = rgb_of(a)
        for pr in primitives(a, box, w, h):
            k = pr[0]
            if k == "poly":
                ax.add_patch(patches.Polygon([D(q) for q in pr[1]], closed=True, fc=col,
                                             ec="none", lw=0, zorder=5))
                continue
            if k == "text":
                x, y = D((pr[1], pr[2]))
                t = ax.text(x, y, pr[3], color=col, fontsize=pr[4] * pt_per_px,
                            fontweight="bold", ha="center", va="center", zorder=6)
                t.set_clip_on(True)
                continue
            lw, dash = pr[-2] * pt_per_px, pr[-1]
            ls = (0, (3, 2)) if dash else "solid"
            if k == "path":
                (x0, y0), (x1, y1) = D(pr[1][0]), D(pr[1][1])
                ax.plot([x0, x1], [y0, y1], color=col, lw=lw, ls=ls,
                        solid_capstyle="round", zorder=5)
            elif k == "rect":
                x, y = D((pr[1], pr[2]))
                ax.add_patch(patches.Rectangle((x, y), pr[3], pr[4], fill=False, ec=col, lw=lw,
                                               ls=ls, zorder=5))
            elif k == "ellipse":
                ax.add_patch(patches.Ellipse(D((pr[1], pr[2])), 2 * pr[3], 2 * pr[4],
                                             fill=False, ec=col, lw=lw, ls=ls, zorder=5))
