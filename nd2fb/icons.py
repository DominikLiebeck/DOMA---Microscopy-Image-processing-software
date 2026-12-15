"""Minimal line icons drawn with QPainter (no external image files needed).
All icons are defined on a 24 x 24 grid and rendered at high resolution."""

import os
import sys
from pathlib import Path

from PySide6 import QtGui
from PySide6.QtCore import Qt, QPointF, QRectF

FG = QtGui.QColor(220, 224, 232)
ACCENT = {"green": QtGui.QColor(110, 205, 140), "blue": QtGui.QColor(110, 170, 245),
          "amber": QtGui.QColor(255, 196, 92), "red": QtGui.QColor(255, 120, 120)}


def resource_path(*parts):
    """Path to bundled files - works from source and inside the installed (frozen) app."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return str(base.joinpath(*parts))


def _pen(color, w=1.7):
    p = QtGui.QPen(color, w)
    p.setCapStyle(Qt.RoundCap)
    p.setJoinStyle(Qt.RoundJoin)
    return p


def _doc(p, x=5, y=3, w=12, h=18, fold=4):
    path = QtGui.QPainterPath()
    path.moveTo(x, y)
    path.lineTo(x + w - fold, y)
    path.lineTo(x + w, y + fold)
    path.lineTo(x + w, y + h)
    path.lineTo(x, y + h)
    path.closeSubpath()
    p.drawPath(path)
    p.drawPolyline([QPointF(x + w - fold, y), QPointF(x + w - fold, y + fold),
                    QPointF(x + w, y + fold)])


def _folder(p, x=3, y=5, w=18, h=14):
    path = QtGui.QPainterPath()
    path.moveTo(x, y + 2)
    path.lineTo(x, y + h)
    path.lineTo(x + w, y + h)
    path.lineTo(x + w, y + 4)
    path.lineTo(x + 9, y + 4)
    path.lineTo(x + 7, y + 1)
    path.lineTo(x + 1, y + 1)
    path.closeSubpath()
    p.drawPath(path)


def _plus(p, cx, cy, r):
    p.drawLine(QPointF(cx - r, cy), QPointF(cx + r, cy))
    p.drawLine(QPointF(cx, cy - r), QPointF(cx, cy + r))


def _minus(p, cx, cy, r):
    p.drawLine(QPointF(cx - r, cy), QPointF(cx + r, cy))


def _badge(p, cx, cy, color):
    p.save()
    p.setPen(Qt.NoPen)
    p.setBrush(QtGui.QColor(37, 38, 41))
    p.drawEllipse(QPointF(cx, cy), 5.4, 5.4)
    p.setBrush(Qt.NoBrush)
    p.setPen(_pen(color, 1.8))
    p.restore()


def _draw(name, p):
    fg = FG
    p.setPen(_pen(fg))
    if name == "new":
        _doc(p)
    elif name == "open_file":
        _doc(p, 3, 3)
        _badge(p, 17.5, 17.5, ACCENT["green"])
        p.setPen(_pen(ACCENT["green"], 1.9))
        _plus(p, 17.5, 17.5, 3.2)
    elif name == "open_folder":
        _folder(p)
        p.setPen(_pen(ACCENT["green"], 1.9))
        _plus(p, 12, 12.5, 3)
    elif name == "remove":
        _doc(p, 3, 3)
        _badge(p, 17.5, 17.5, ACCENT["red"])
        p.setPen(_pen(ACCENT["red"], 1.9))
        _minus(p, 17.5, 17.5, 3.2)
    elif name == "prev":
        p.setPen(_pen(fg, 2.0))
        p.drawPolyline([QPointF(14.5, 5), QPointF(7.5, 12), QPointF(14.5, 19)])
    elif name == "next":
        p.setPen(_pen(fg, 2.0))
        p.drawPolyline([QPointF(9.5, 5), QPointF(16.5, 12), QPointF(9.5, 19)])
    elif name in ("exclude", "include"):
        path = QtGui.QPainterPath()
        path.moveTo(2.5, 12)
        path.quadTo(12, 2.5, 21.5, 12)
        path.quadTo(12, 21.5, 2.5, 12)
        p.drawPath(path)
        p.drawEllipse(QPointF(12, 12), 3, 3)
        if name == "exclude":
            p.setPen(_pen(ACCENT["amber"], 2.0))
            p.drawLine(QPointF(4, 20), QPointF(20, 4))
    elif name == "protocol":        # clock + list
        p.drawEllipse(QPointF(8.5, 8.5), 5.5, 5.5)
        p.drawPolyline([QPointF(8.5, 5.5), QPointF(8.5, 8.5), QPointF(10.6, 10)])
        for y in (15.5, 19.5):
            p.drawLine(QPointF(4, y), QPointF(20, y))
        p.drawLine(QPointF(16, 6), QPointF(20, 6))
        p.drawLine(QPointF(16, 10), QPointF(20, 10))
    elif name == "staining":        # drop + three coloured dots
        path = QtGui.QPainterPath()
        path.moveTo(12, 2.8)
        path.cubicTo(17.5, 9.5, 18.5, 12.5, 18.5, 14.5)
        path.cubicTo(18.5, 18.5, 15.5, 21.2, 12, 21.2)
        path.cubicTo(8.5, 21.2, 5.5, 18.5, 5.5, 14.5)
        path.cubicTo(5.5, 12.5, 6.5, 9.5, 12, 2.8)
        p.drawPath(path)
        p.setPen(Qt.NoPen)
        for (x, y), col in zip(((9.6, 15.6), (14.4, 15.6), (12, 11.8)),
                               ("#45d35a", "#ff4d5e", "#4f6bff")):
            p.setBrush(QtGui.QColor(col))
            p.drawEllipse(QPointF(x, y), 1.9, 1.9)
    elif name == "slides":          # glass slide with label end and two coverslips
        p.drawRoundedRect(QRectF(2.5, 7, 19, 10), 1.4, 1.4)
        p.setBrush(QtGui.QColor(220, 224, 232, 90))
        p.drawRect(QRectF(2.5, 7, 4.5, 10))
        p.setBrush(Qt.NoBrush)
        p.setPen(_pen(ACCENT["blue"], 1.5))
        p.drawEllipse(QPointF(11, 12), 2.8, 2.8)
        p.drawEllipse(QPointF(17.2, 12), 2.8, 2.8)
    elif name == "notebook":        # notebook with rings and lines
        p.drawRoundedRect(QRectF(5.5, 3, 14, 18), 1.6, 1.6)
        for y in (7, 12, 17):
            p.drawLine(QPointF(3.5, y), QPointF(7, y))
        p.setPen(_pen(fg, 1.3))
        for y in (8.5, 11.5, 14.5):
            p.drawLine(QPointF(10, y), QPointF(16.5, y))
    elif name == "warning":         # amber triangle with "!" (damaged / incomplete file)
        p.setPen(_pen(ACCENT["amber"], 1.8))
        path = QtGui.QPainterPath()
        path.moveTo(12, 3.5)
        path.lineTo(21.5, 20)
        path.lineTo(2.5, 20)
        path.closeSubpath()
        p.drawPath(path)
        p.setPen(_pen(ACCENT["amber"], 2.2))
        p.drawLine(QPointF(12, 9.5), QPointF(12, 14))
        p.drawPoint(QPointF(12, 17.2))
    elif name == "add_panel":
        p.setPen(_pen(ACCENT["green"], 1.8))
        p.drawRoundedRect(QRectF(3.5, 3.5, 17, 17), 3, 3)
        _plus(p, 12, 12, 4.5)
    elif name == "add_next":
        p.setPen(_pen(ACCENT["green"], 1.8))
        p.drawRoundedRect(QRectF(2.5, 4.5, 13, 15), 3, 3)
        _plus(p, 9, 12, 3.3)
        p.drawPolyline([QPointF(18, 8), QPointF(22, 12), QPointF(18, 16)])
    elif name == "export_pdf":
        _doc(p, 4, 2.5, 13, 18)
        p.setPen(_pen(ACCENT["blue"], 2.0))
        p.drawLine(QPointF(10.5, 8), QPointF(10.5, 16))
        p.drawPolyline([QPointF(7, 12.8), QPointF(10.5, 16.3), QPointF(14, 12.8)])
    elif name == "open_pdf":
        _doc(p, 3, 3, 12, 17)
        p.setPen(_pen(ACCENT["blue"], 1.9))
        p.drawLine(QPointF(12, 15), QPointF(20.5, 6.5))
        p.drawPolyline([QPointF(15.5, 6), QPointF(21, 6), QPointF(21, 11.5)])
    elif name == "folder":
        _folder(p)
    elif name == "panel_left":
        p.drawRoundedRect(QRectF(3, 4, 18, 16), 2.5, 2.5)
        p.drawLine(QPointF(9, 4), QPointF(9, 20))
        p.setPen(Qt.NoPen)
        p.setBrush(fg)
        p.drawRect(QRectF(4.2, 5.2, 4, 13.6))
    elif name == "panel_right":
        p.drawRoundedRect(QRectF(3, 4, 18, 16), 2.5, 2.5)
        p.drawLine(QPointF(15, 4), QPointF(15, 20))
        p.setPen(Qt.NoPen)
        p.setBrush(fg)
        p.drawRect(QRectF(15.8, 5.2, 4, 13.6))
    elif name == "help":
        p.drawEllipse(QPointF(12, 12), 9, 9)
        path = QtGui.QPainterPath()
        path.moveTo(9.3, 9.6)
        path.cubicTo(9.3, 6.2, 14.9, 6.2, 14.9, 9.6)
        path.cubicTo(14.9, 11.6, 12, 11.8, 12, 14)
        p.drawPath(path)
        p.setPen(Qt.NoPen)
        p.setBrush(fg)
        p.drawEllipse(QPointF(12, 17.2), 1.2, 1.2)
    elif name == "fit":
        for (x, y, dx, dy) in ((4, 4, 1, 1), (20, 4, -1, 1), (4, 20, 1, -1), (20, 20, -1, -1)):
            p.drawPolyline([QPointF(x, y + 5 * dy), QPointF(x, y), QPointF(x + 5 * dx, y)])
    elif name == "crop":
        p.drawPolyline([QPointF(7, 2.5), QPointF(7, 17), QPointF(21.5, 17)])
        p.drawPolyline([QPointF(2.5, 7), QPointF(17, 7), QPointF(17, 21.5)])
    elif name == "actual":
        f = QtGui.QFont()
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        p.drawRoundedRect(QRectF(2.5, 4.5, 19, 15), 2.5, 2.5)
        p.drawText(QRectF(2.5, 4.5, 19, 15), Qt.AlignCenter, "1:1")
    elif name in ("zoom_in", "zoom_out"):
        p.drawEllipse(QPointF(10, 10), 6.5, 6.5)
        p.setPen(_pen(fg, 2.2))
        p.drawLine(QPointF(15, 15), QPointF(21, 21))
        p.setPen(_pen(fg, 1.7))
        if name == "zoom_in":
            _plus(p, 10, 10, 3)
        else:
            _minus(p, 10, 10, 3)
    elif name == "section":
        p.setPen(_pen(ACCENT["amber"], 1.9))
        p.drawLine(QPointF(3, 6), QPointF(14, 6))
        p.setPen(_pen(fg, 1.6))
        for y in (11, 15, 19):
            p.drawLine(QPointF(6, y), QPointF(15, y))
        p.setPen(_pen(ACCENT["amber"], 1.9))
        _plus(p, 19.5, 6, 3)
    elif name == "file":
        _doc(p, 5, 3, 13, 18)
        p.setPen(Qt.NoPen)
        for i, c in enumerate(((235, 80, 80), (90, 210, 110), (90, 150, 255))):
            p.setBrush(QtGui.QColor(*c))
            p.drawRoundedRect(QRectF(7.3 + i * 3.1, 12.5, 2.4, 5.5), 0.8, 0.8)
    elif name == "series":
        p.drawRoundedRect(QRectF(7, 3.5, 13, 13), 2, 2)
        p.drawPolyline([QPointF(4, 7), QPointF(4, 20), QPointF(17, 20)])
    elif name == "trash":
        p.drawLine(QPointF(4, 6.5), QPointF(20, 6.5))
        p.drawPolyline([QPointF(9, 6.5), QPointF(9.8, 3.5), QPointF(14.2, 3.5), QPointF(15, 6.5)])
        path = QtGui.QPainterPath()
        path.moveTo(6, 6.5)
        path.lineTo(7.2, 20.5)
        path.lineTo(16.8, 20.5)
        path.lineTo(18, 6.5)
        p.drawPath(path)
    elif name == "up":
        p.setPen(_pen(fg, 2.0))
        p.drawPolyline([QPointF(6, 13), QPointF(12, 7), QPointF(18, 13)])
        p.drawLine(QPointF(12, 7), QPointF(12, 19))
    elif name == "explorer":
        _folder(p)
        p.setPen(_pen(ACCENT["blue"], 1.8))
        p.drawPolyline([QPointF(11, 10), QPointF(15, 13.5), QPointF(11, 17)])
    elif name == "figure":
        for i, (x, y) in enumerate(((3.5, 4), (12.5, 4), (3.5, 13), (12.5, 13))):
            if i == 3:
                p.setPen(_pen(ACCENT["blue"], 1.7))
            p.drawRoundedRect(QRectF(x, y, 8, 7), 1.5, 1.5)
    elif name == "classify":
        p.drawRoundedRect(QRectF(3, 3, 18, 18), 3, 3)
        p.setPen(_pen(ACCENT["green"], 2.2))
        p.drawPolyline([QPointF(7, 12.5), QPointF(10.5, 16), QPointF(17, 8.5)])
    elif name == "tiff":
        _doc(p, 5, 3, 13, 18)
        p.setPen(_pen(ACCENT["amber"], 1.6))
        for y in (11, 14, 17):
            p.drawLine(QPointF(8, y), QPointF(15, y))
    elif name == "refresh":
        path = QtGui.QPainterPath()
        path.arcMoveTo(QRectF(4.5, 4.5, 15, 15), 60)
        path.arcTo(QRectF(4.5, 4.5, 15, 15), 60, 280)
        p.drawPath(path)
        p.drawPolyline([QPointF(14.5, 3.5), QPointF(16.2, 6.2), QPointF(13.2, 7.8)])
    elif name == "collapse":
        p.drawRoundedRect(QRectF(3.5, 3.5, 17, 17), 2.5, 2.5)
        p.drawLine(QPointF(8, 12), QPointF(16, 12))
    elif name == "folder_add":
        _folder(p)
        p.setPen(_pen(ACCENT["green"], 1.9))
        _plus(p, 12, 12.5, 3)
    elif name == "analyze":           # scatter plot with regression line
        p.drawPolyline([QPointF(4, 3.5), QPointF(4, 20), QPointF(20.5, 20)])
        p.setPen(Qt.NoPen)
        p.setBrush(ACCENT["blue"])
        for x, y in ((8, 16), (10, 13.5), (12.5, 14), (14, 10.5), (16.5, 9), (18, 6.5), (9.5, 17)):
            p.drawEllipse(QPointF(x, y), 1.25, 1.25)
        p.setBrush(Qt.NoBrush)
        p.setPen(_pen(ACCENT["amber"], 1.5))
        p.drawLine(QPointF(6.5, 18.5), QPointF(19.5, 5))
    elif name == "cube":
        p.setPen(_pen(fg, 1.6))
        front = [QPointF(4, 8), QPointF(15, 8), QPointF(15, 20), QPointF(4, 20), QPointF(4, 8)]
        p.drawPolyline(front)
        p.drawPolyline([QPointF(4, 8), QPointF(9, 3.5), QPointF(20, 3.5), QPointF(15, 8)])
        p.drawPolyline([QPointF(20, 3.5), QPointF(20, 15.5), QPointF(15, 20)])
        p.setPen(Qt.NoPen)
        for (x, y), col in (((8.5, 13), (255, 90, 100)), ((11.5, 15.5), (90, 220, 130))):
            p.setBrush(QtGui.QColor(*col))
            p.drawEllipse(QPointF(x, y), 2.1, 2.1)
    elif name == "preview":           # page with panel rows + magnifier
        _doc(p, 3, 2.5, 13, 18)
        p.setPen(_pen(ACCENT["blue"], 1.4))
        for y in (8, 12):
            p.drawRect(QRectF(5.5, y, 3, 2.6))
            p.drawRect(QRectF(9.5, y, 3, 2.6))
        p.setPen(_pen(fg, 1.8))
        p.setBrush(QtGui.QColor(37, 38, 41))
        p.drawEllipse(QPointF(16.5, 16.5), 3.6, 3.6)
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(19.2, 19.2), QPointF(22, 22))
    elif name == "pan":
        p.setPen(_pen(fg, 1.7))
        p.drawLine(QPointF(12, 3), QPointF(12, 21))
        p.drawLine(QPointF(3, 12), QPointF(21, 12))
        for pts in (((9.5, 5.5), (12, 3), (14.5, 5.5)), ((9.5, 18.5), (12, 21), (14.5, 18.5)),
                    ((5.5, 9.5), (3, 12), (5.5, 14.5)), ((18.5, 9.5), (21, 12), (18.5, 14.5))):
            p.drawPolyline([QPointF(*q) for q in pts])
    elif name == "grid":                       # section view: XY + XZ + YZ
        p.setPen(_pen(fg, 1.6))
        p.drawRect(QRectF(3, 3, 12, 12))
        p.drawRect(QRectF(17, 3, 4, 12))
        p.drawRect(QRectF(3, 17, 12, 4))
        p.setPen(_pen(ACCENT["amber"], 1.2))
        p.drawLine(QPointF(9, 3), QPointF(9, 15))
        p.drawLine(QPointF(3, 9), QPointF(15, 9))
    elif name == "an_arrow":
        p.setPen(_pen(fg, 2.0))
        p.drawLine(QPointF(4, 20), QPointF(15, 9))
        p.setPen(Qt.NoPen)
        p.setBrush(fg)
        p.drawPolygon(QtGui.QPolygonF([QPointF(20, 4), QPointF(11.5, 7.5), QPointF(16.5, 12.5)]))
    elif name == "an_head":
        p.setPen(Qt.NoPen)
        p.setBrush(fg)
        p.drawPolygon(QtGui.QPolygonF([QPointF(19, 5), QPointF(7, 10), QPointF(14, 17)]))
    elif name == "an_line":
        p.setPen(_pen(fg, 2.0))
        p.drawLine(QPointF(4, 19), QPointF(20, 5))
    elif name == "an_rect":
        p.setPen(_pen(fg, 1.8))
        p.drawRect(QRectF(4, 6, 16, 12))
    elif name == "an_ellipse":
        p.setPen(_pen(fg, 1.8))
        p.drawEllipse(QRectF(3.5, 5.5, 17, 13))
    elif name == "an_text":
        f = QtGui.QFont()
        f.setPixelSize(17)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(0, 0, 24, 24), Qt.AlignCenter, "T")
    elif name == "roi_rect":
        p.setPen(_pen(ACCENT["amber"], 1.8))
        p.drawRect(QRectF(4, 6, 16, 12))
    elif name == "roi_ellipse":
        p.setPen(_pen(ACCENT["amber"], 1.8))
        p.drawEllipse(QRectF(3.5, 6, 17, 12))
    elif name == "roi_poly":
        p.setPen(_pen(ACCENT["amber"], 1.8))
        p.drawPolygon(QtGui.QPolygonF([QPointF(4, 9), QPointF(11, 4), QPointF(20, 8),
                                       QPointF(17, 19), QPointF(7, 17)]))
    elif name == "roi_line":
        p.setPen(_pen(QtGui.QColor(255, 120, 210), 2.0))
        p.drawLine(QPointF(4, 19), QPointF(20, 5))
        p.setBrush(QtGui.QColor(255, 120, 210))
        p.drawEllipse(QPointF(4, 19), 1.8, 1.8)
        p.drawEllipse(QPointF(20, 5), 1.8, 1.8)
    elif name == "mask":
        p.setPen(_pen(fg, 1.5))
        p.drawRoundedRect(QRectF(3, 3, 18, 18), 3, 3)
        p.setPen(Qt.NoPen)
        p.setBrush(QtGui.QColor(255, 214, 0, 200))
        p.drawEllipse(QPointF(9, 10), 3.5, 3.5)
        p.drawEllipse(QPointF(15.5, 15), 3, 3)
    elif name == "objects":
        p.setPen(Qt.NoPen)
        for (x, y, r), col in (((8, 8, 3.5), (255, 120, 120)), ((16, 9, 3), (110, 205, 140)),
                               ((10, 16.5, 3), (110, 170, 245)), ((17, 17, 2.5), (255, 196, 92))):
            p.setBrush(QtGui.QColor(*col))
            p.drawEllipse(QPointF(x, y), r, r)
    elif name == "decon":             # blurred spot -> sharp spot
        grad = QtGui.QRadialGradient(QPointF(6.5, 12), 5.5)
        grad.setColorAt(0, QtGui.QColor(110, 205, 140, 230))
        grad.setColorAt(1, QtGui.QColor(110, 205, 140, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawEllipse(QPointF(6.5, 12), 5.5, 5.5)
        p.setBrush(QtGui.QColor(110, 205, 140))
        p.drawEllipse(QPointF(19, 12), 2.2, 2.2)
        p.setBrush(Qt.NoBrush)
        p.setPen(_pen(fg, 1.4))
        p.drawLine(QPointF(11.5, 12), QPointF(15, 12))
        p.drawLine(QPointF(13.3, 10.2), QPointF(15, 12))
        p.drawLine(QPointF(13.3, 13.8), QPointF(15, 12))
    elif name == "copy":              # two sheets: copy to the clipboard
        p.setBrush(Qt.NoBrush)
        p.setPen(_pen(fg, 1.5))
        p.drawPolyline(QtGui.QPolygonF([QPointF(6.5, 15.5), QPointF(4.5, 15.5),
                                        QPointF(4.5, 3.5), QPointF(14.5, 3.5),
                                        QPointF(14.5, 5.5)]))
        p.setBrush(QtGui.QColor(ACCENT["blue"].red(), ACCENT["blue"].green(),
                                ACCENT["blue"].blue(), 110))
        p.drawRoundedRect(QRectF(8.5, 7.5, 11, 13), 1.5, 1.5)
    elif name == "table":             # grid with a highlighted header row
        p.setPen(Qt.NoPen)
        p.setBrush(QtGui.QColor(ACCENT["blue"].red(), ACCENT["blue"].green(),
                                ACCENT["blue"].blue(), 150))
        p.drawRect(QRectF(3.5, 4.5, 17, 4))
        p.setBrush(Qt.NoBrush)
        p.setPen(_pen(fg, 1.5))
        p.drawRect(QRectF(3.5, 4.5, 17, 15))
        for y in (8.5, 12.2, 15.9):
            p.drawLine(QPointF(3.5, y), QPointF(20.5, y))
        p.drawLine(QPointF(9.5, 4.5), QPointF(9.5, 19.5))
        p.drawLine(QPointF(15, 4.5), QPointF(15, 19.5))
    elif name == "measure":
        p.setPen(_pen(fg, 1.6))
        p.drawRect(QRectF(3, 8, 18, 8))
        for i, x in enumerate(range(6, 20, 3)):
            p.drawLine(QPointF(x, 8), QPointF(x, 11 if i % 2 else 12.5))
    elif name == "contacts":          # two overlapping organelles, contact zone highlighted
        a = QtGui.QPainterPath()
        a.addEllipse(QPointF(9, 12), 6, 6)
        b = QtGui.QPainterPath()
        b.addEllipse(QPointF(15.5, 12), 5.5, 5.5)
        p.setPen(_pen(QtGui.QColor(255, 105, 200), 1.6))
        p.setBrush(QtGui.QColor(255, 105, 200, 60))
        p.drawPath(a)
        p.setPen(_pen(QtGui.QColor(110, 205, 140), 1.6))
        p.setBrush(QtGui.QColor(110, 205, 140, 60))
        p.drawPath(b)
        p.setPen(Qt.NoPen)
        p.setBrush(QtGui.QColor(255, 255, 255, 235))
        p.drawPath(a.intersected(b))
    elif name == "search":            # magnifier
        p.setPen(_pen(fg, 1.8))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(10, 10), 5.5, 5.5)
        p.drawLine(QPointF(14.2, 14.2), QPointF(20, 20))
    elif name == "plate":             # well plate: rounded body with wells
        p.setPen(_pen(fg, 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(2.5, 5, 19, 14), 2.5, 2.5)
        cols = [(110, 170, 245), (110, 170, 245), (255, 196, 92), (255, 196, 92)]
        p.setPen(Qt.NoPen)
        for i, x in enumerate((7, 12, 17)):
            for j, y in enumerate((9.5, 14.5)):
                p.setBrush(QtGui.QColor(*cols[(i + j * 2) % 4]) if (i + j) % 3 else
                           QtGui.QColor(90, 94, 104))
                p.drawEllipse(QPointF(x, y), 1.9, 1.9)
    elif name == "home":
        p.setPen(_pen(fg, 1.6))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QtGui.QPolygonF([QPointF(3, 12), QPointF(12, 4), QPointF(21, 12)]))
        p.drawPolyline(QtGui.QPolygonF([QPointF(6, 10), QPointF(6, 20), QPointF(18, 20),
                                        QPointF(18, 10)]))
        p.drawRect(QRectF(10, 14, 4, 6))
    elif name == "samples":           # a label / tag
        p.setPen(_pen(fg, 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawPolygon(QtGui.QPolygonF([QPointF(3, 4), QPointF(12, 4), QPointF(21, 13),
                                       QPointF(13, 21), QPointF(3, 12)]))
        p.setBrush(QtGui.QColor(110, 170, 245))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(8, 9), 2, 2)
    elif name == "tour":              # play button in a circle
        p.setPen(_pen(fg, 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.setPen(Qt.NoPen)
        p.setBrush(QtGui.QColor(110, 205, 140))
        p.drawPolygon(QtGui.QPolygonF([QPointF(10, 8), QPointF(16.5, 12), QPointF(10, 16)]))
    elif name == "count":             # objects counted over time: dots + falling line
        p.setPen(Qt.NoPen)
        for (x, y), col in (((6, 7), (110, 205, 140)), ((10, 9.5), (110, 205, 140)),
                            ((15, 13), (110, 205, 140)), ((19, 17), (255, 120, 120))):
            p.setBrush(QtGui.QColor(*col))
            p.drawEllipse(QPointF(x, y), 2.1, 2.1)
        p.setPen(_pen(fg, 1.3))
        p.drawPolyline(QtGui.QPolygonF([QPointF(3, 4), QPointF(3, 21), QPointF(21, 21)]))
    elif name == "chart":             # bars with error bars
        p.setPen(Qt.NoPen)
        for x, h, col in ((5, 9, (110, 170, 245)), (11, 13, (255, 196, 92)),
                          (17, 6, (110, 205, 140))):
            p.setBrush(QtGui.QColor(*col))
            p.drawRect(QRectF(x - 2.3, 20 - h, 4.6, h))
        p.setPen(_pen(fg, 1.3))
        p.drawLine(QPointF(2.5, 20.5), QPointF(21.5, 20.5))
        for x, h in ((5, 9), (11, 13), (17, 6)):
            p.drawLine(QPointF(x, 20 - h - 3), QPointF(x, 20 - h + 1))
    elif name == "export_pptx":       # slide with a picture and a text line
        p.drawRoundedRect(QRectF(2.5, 5, 19, 13), 1.5, 1.5)
        p.drawLine(QPointF(12, 18), QPointF(12, 21))
        p.drawLine(QPointF(8.5, 21), QPointF(15.5, 21))
        p.setPen(Qt.NoPen)
        p.setBrush(ACCENT["amber"])
        p.drawRect(QRectF(5, 7.5, 6.5, 8))
        p.setPen(_pen(ACCENT["amber"], 1.6))
        p.drawLine(QPointF(13.5, 9), QPointF(19, 9))
        p.drawLine(QPointF(13.5, 12), QPointF(19, 12))
        p.drawLine(QPointF(13.5, 15), QPointF(17, 15))
    elif name == "layout":            # page with freely placed panels
        _doc(p, 4, 2.5, 16, 19, 4)
        p.setPen(Qt.NoPen)
        p.setBrush(ACCENT["blue"])
        p.drawRect(QRectF(6.5, 8, 5, 5))
        p.drawRect(QRectF(12.5, 8, 5, 5))
        p.setBrush(ACCENT["green"])
        p.drawRect(QRectF(6.5, 14, 11, 5.5))
    else:   # fallback: small square
        p.drawRect(QRectF(6, 6, 12, 12))


_cache = {}


def icon(name, size=24):
    """QIcon for the given name (cached). Disabled state is generated automatically."""
    key = (name, size)
    if key in _cache:
        return _cache[key]
    ic = QtGui.QIcon()
    for scale in (1, 2, 3):
        px = size * scale
        pm = QtGui.QPixmap(px, px)
        pm.fill(Qt.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.scale(px / 24.0, px / 24.0)
        _draw(name, p)
        p.end()
        pm.setDevicePixelRatio(1)
        ic.addPixmap(pm, QtGui.QIcon.Normal)
        # disabled: same shape, dimmed
        dim = QtGui.QPixmap(pm.size())
        dim.fill(Qt.transparent)
        q = QtGui.QPainter(dim)
        q.setOpacity(0.35)
        q.drawPixmap(0, 0, pm)
        q.end()
        ic.addPixmap(dim, QtGui.QIcon.Disabled)
    _cache[key] = ic
    return ic


def app_icon():
    """Application icon (bundled file; falls back to a drawn icon)."""
    for f in ("app.ico", "app.png"):
        pth = resource_path("assets", f)
        if os.path.exists(pth):
            return QtGui.QIcon(pth)
    return render_app_icon_qicon()


def paint_app_icon(p, s):
    """DOMA icon: a microscope field of view with three overlapping fluorescence channels
    (red, green, blue) that merge to white, and a scale bar."""
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    # tile
    grad = QtGui.QLinearGradient(0, 0, s, s)
    grad.setColorAt(0, QtGui.QColor(36, 46, 66))
    grad.setColorAt(1, QtGui.QColor(14, 17, 26))
    p.setPen(Qt.NoPen)
    p.setBrush(grad)
    r = s * 0.22
    p.drawRoundedRect(QRectF(s * 0.03, s * 0.03, s * 0.94, s * 0.94), r, r)
    # field of view
    c, R = s / 2, s * 0.385
    fov = QRectF(c - R, c - R, 2 * R, 2 * R)
    g = QtGui.QRadialGradient(c, c, R)
    g.setColorAt(0, QtGui.QColor(10, 12, 18))
    g.setColorAt(1, QtGui.QColor(4, 5, 8))
    p.setBrush(g)
    p.drawEllipse(fov)
    clip = QtGui.QPainterPath()
    clip.addEllipse(fov)
    p.save()
    p.setClipPath(clip)
    p.setCompositionMode(QtGui.QPainter.CompositionMode_Plus)     # additive = merge
    cr = R * 0.50
    for (dx, dy), col in (((-0.24, -0.15), (255, 40, 60)), ((0.24, -0.15), (40, 230, 90)),
                          ((0.0, 0.25), (50, 110, 255))):
        x, y = c + dx * R * 1.15, c + dy * R * 1.15
        rg = QtGui.QRadialGradient(x, y, cr)
        rg.setColorAt(0, QtGui.QColor(*col, 255))
        rg.setColorAt(0.7, QtGui.QColor(*col, 215))
        rg.setColorAt(1, QtGui.QColor(*col, 0))
        p.setBrush(rg)
        p.drawEllipse(QRectF(x - cr, y - cr, 2 * cr, 2 * cr))
    p.restore()
    # eyepiece ring
    ring = QtGui.QPen(QtGui.QColor(150, 180, 220), max(1.0, s * 0.045))
    p.setPen(ring)
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(fov)
    # scale bar
    if s >= 24:
        p.setPen(Qt.NoPen)
        p.setBrush(QtGui.QColor(255, 255, 255))
        p.drawRect(QRectF(c + R * 0.18, c + R * 0.66, R * 0.42, max(1.0, s * 0.03)))


def render_app_icon_qicon():
    ic = QtGui.QIcon()
    for s in (16, 24, 32, 48, 64, 128, 256):
        pm = QtGui.QPixmap(s, s)
        pm.fill(Qt.transparent)
        p = QtGui.QPainter(pm)
        paint_app_icon(p, s)
        p.end()
        ic.addPixmap(pm)
    return ic
