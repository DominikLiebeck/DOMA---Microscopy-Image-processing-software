"""Copying images to the system clipboard (like Fiji's Edit > Copy to System, key Q):
the image as it is displayed (contrast, colours), optionally with the scale bar, ready to
paste into PowerPoint, Word, Illustrator, Inkscape ..."""

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from .core import scalebar_geom

GAP = 8                     # white gap between panels of a copied row (pixels)


def to_qimage(rgb):
    """uint8 (H, W, 3) -> QImage (own copy of the data)."""
    rgb = np.ascontiguousarray(rgb, dtype=np.uint8)
    h, w = rgb.shape[:2]
    return QtGui.QImage(rgb.data, w, h, 3 * w, QtGui.QImage.Format_RGB888).copy()


def draw_scalebar(img, px_um, sb):
    """Scale bar (and its label) into a QImage - the same geometry as preview and PDF."""
    if not sb or not px_um or px_um <= 0:
        return False
    w, h = img.width(), img.height()
    g = scalebar_geom(w, h, px_um, sb)
    if g is None:
        return False
    x0, x1, yb, ty, below = g
    side = max(w, h)
    col = QtGui.QColor(255, 255, 255) if sb.get("color", "white") == "white" \
        else QtGui.QColor(0, 0, 0)
    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)
    pen = QtGui.QPen(col, max(1.5, side * 0.0146))
    pen.setCapStyle(Qt.FlatCap)
    p.setPen(pen)
    p.drawLine(QtCore.QPointF(x0, yb), QtCore.QPointF(x1, yb))
    f = QtGui.QFont()
    f.setPixelSize(max(8, int(side * 0.051)))
    p.setFont(f)
    th = QtGui.QFontMetrics(f).height()
    cx, tw = (x0 + x1) / 2, max(200, (x1 - x0) * 3)
    rect = QtCore.QRectF(cx - tw / 2, ty if below else ty - th, tw, th)
    p.drawText(rect, Qt.AlignHCenter | (Qt.AlignTop if below else Qt.AlignBottom),
               f"{sb['um']:g} µm")
    p.end()
    return True


def compose_row(images, gap=GAP):
    """QImages side by side (white gaps), vertically centred."""
    w = sum(i.width() for i in images) + gap * max(0, len(images) - 1)
    h = max(i.height() for i in images)
    out = QtGui.QImage(w, h, QtGui.QImage.Format_RGB888)
    out.fill(QtGui.QColor(255, 255, 255))
    p = QtGui.QPainter(out)
    x = 0
    for i in images:
        p.drawImage(QtCore.QPointF(x, (h - i.height()) / 2), i)
        x += i.width() + gap
    p.end()
    return out


def compose_grid(images, cols, merge=False, gap=GAP):
    """Classify arrangement: the channel images in rows of `cols` (last row centred) and,
    with merge, the last image centred above them. White gaps."""
    chans = images[:-1] if merge else list(images)
    cols = max(1, min(int(cols), len(chans) or 1))
    pw = max(i.width() for i in images)
    ph = max(i.height() for i in images)
    rows = [chans[k:k + cols] for k in range(0, len(chans), cols)]
    if merge:
        rows = [[images[-1]]] + rows
    W = cols * pw + (cols - 1) * gap
    H = len(rows) * ph + (len(rows) - 1) * gap
    out = QtGui.QImage(W, H, QtGui.QImage.Format_RGB888)
    out.fill(QtGui.QColor(255, 255, 255))
    p = QtGui.QPainter(out)
    for r, row in enumerate(rows):
        x = (W - (len(row) * pw + (len(row) - 1) * gap)) / 2
        for i in row:
            p.drawImage(QtCore.QPointF(x + (pw - i.width()) / 2,
                                       r * (ph + gap) + (ph - i.height()) / 2), i)
            x += pw + gap
    p.end()
    return out


def copy_panels(panels, px_um=None, sb=None, sb_all=False, annots=None, zoom=None):
    """panels: [uint8 RGB]; one -> that image, several -> a row (scale bar in the last
    panel, or in every panel with sb_all). annots: (annotations, crop box, panel kinds, roi)
    - drawn like in the PDF. Returns the QImage put on the clipboard."""
    imgs = [to_qimage(rgb) for rgb in panels]
    n_main = len(imgs) - (1 if zoom else 0)
    for k, img in enumerate(imgs):
        if annots and annots[0]:
            from .annotate import draw_qimage
            lst, box, kinds, roi = annots
            bx = zoom[0] if (zoom and k >= n_main) else box
            draw_qimage(img, lst, bx, kinds[k] if k < len(kinds) else "comp", roi)
        if zoom and k >= n_main:
            if sb:                              # zoom panel: its own scale bar
                from .core import zoom_scalebar
                zpx = zoom[1] / max(img.width(), 1)
                draw_scalebar(img, zpx, zoom_scalebar(sb, zoom[1]))
        elif sb and (sb_all or k == n_main - 1):
            draw_scalebar(img, px_um, sb)
    out = imgs[0] if len(imgs) == 1 else compose_row(imgs)
    QtWidgets.QApplication.clipboard().setImage(out)
    return out


def blend_overlay(rgb, rgba):
    """Alpha-blend an RGBA overlay (uint8) onto an RGB image (uint8)."""
    a = rgba[..., 3:4].astype(np.float32) / 255.0
    out = rgb.astype(np.float32) * (1 - a) + rgba[..., :3].astype(np.float32) * a
    return (out + 0.5).astype(np.uint8)
