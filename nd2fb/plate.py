"""Plan mode: lay out experiments on 6- to 384-well plates (like PLATO's plate layout).

Three layers per well: the SAMPLE (e.g. cell line, strain), above it the CONDITION
(e.g. treatment, concentration) and the STAINING (antibodies / dyes of the coverslip). Wells are selected by dragging, by clicking row letters /
column numbers, Ctrl / Shift; a name typed + Enter, a click on an entry or the keys 1-9
assign it. Quick fill (one name per row / column / n replicates), dilution series, copy /
paste of a block, undo. Plates can be linked to the images (Samples & conditions), exported
as PDF / CSV / picture and saved as templates."""

import copy
import csv
import json
import uuid
from datetime import date
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import QPointF, QRectF, Qt, Signal

from .samples import well_name, well_rc
from .widgets import CurrentStack

PLATE_FORMATS = {6: (2, 3), 12: (3, 4), 24: (4, 6), 48: (6, 8), 96: (8, 12), 384: (16, 24)}
SAMPLE_COLORS = ["#4f8fd8", "#e2725b", "#5cb85c", "#d9a52a", "#9b6fd6", "#3fb8af",
                 "#e05c9a", "#8c9c3a", "#c47b3d", "#6f86b8", "#b0566a", "#4aa36c"]
COND_COLORS = ["#ffd75e", "#ff8a65", "#81d4fa", "#a5d6a7", "#ce93d8", "#f48fb1",
               "#ffcc80", "#80cbc4", "#b39ddb", "#e6ee9c", "#90caf9", "#bcaaa4"]
STAIN_COLORS = ["#7e57c2", "#26a69a", "#ef6c00", "#5c6bc0", "#ec407a", "#9ccc65",
                "#8d6e63", "#29b6f6", "#ffa726", "#ab47bc", "#66bb6a", "#78909c"]
LAYERS = {"s": "Samples", "c": "Conditions", "t": "Stainings"}
LAYER_ORDER = ("s", "c", "t")
PLATE_EXT = ".domaplate"


def _lum(col):
    c = QtGui.QColor(col)
    return 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()


def ordered_wells(wells, order="rows"):
    """Sort well names row by row, column by column or serpentine."""
    rc = [(well_rc(w), w) for w in wells if well_rc(w)]
    if order == "cols":
        rc.sort(key=lambda t: (t[0][1], t[0][0]))
    elif order == "snake":
        rc.sort(key=lambda t: (t[0][0], t[0][1] if t[0][0] % 2 == 0 else -t[0][1]))
    else:
        rc.sort(key=lambda t: t[0])
    return [w for _, w in rc]


# ==========================================================================
# model
# ==========================================================================
class PlanModel(QtCore.QObject):
    """One experiment.
    plates: [{"uid", "name", "fmt", "wells": {"A01": {"s", "c", "t", "x"}}, "notes"}],
    samples / conditions: [{"name", "color"}], stainings: [{"name", "color", "items"}]
    (the legends of the three layers; items = antibodies / dyes, see labstore),
    steps: the protocol [{"uid", "when" (ISO), "title", "text", "wells"}],
    uid / exp_id / author / aim / results: for the lab notebook entry."""
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.uid = uuid.uuid4().hex[:12]
        self.title = ""
        self.notes = ""
        self.date = ""
        self.exp_id = ""
        self.author = ""
        self.aim = ""
        self.results = ""
        self.plates = []
        self.samples = []
        self.conditions = []
        self.stainings = []
        self.steps = []
        self.kind = "experiment"         # lab book entry: "experiment" or "day"
        self.created = ""
        self.modified = ""
        self.tags = []
        self.analyses = []               # results linked to the entry (counting, PLATO …)
        self.elab = {}                   # {"id", "url", "synced"} of the eLabFTW experiment
        self._undo, self._redo = [], []

    # ---------------------------------------------------------------- persistence
    def to_dict(self):
        return {"uid": self.uid, "title": self.title, "notes": self.notes, "date": self.date,
                "exp_id": self.exp_id, "author": self.author, "aim": self.aim,
                "results": self.results, "plates": self.plates, "samples": self.samples,
                "conditions": self.conditions, "stainings": self.stainings,
                "steps": self.steps, "kind": self.kind, "created": self.created,
                "modified": self.modified, "tags": self.tags, "analyses": self.analyses,
                "elab": self.elab}

    def from_dict(self, d, signal=True):
        d = d or {}
        self.uid = str(d.get("uid") or uuid.uuid4().hex[:12])
        self.title = str(d.get("title", ""))
        self.notes = str(d.get("notes", ""))
        self.date = str(d.get("date", ""))
        for k in ("exp_id", "author", "aim", "results"):
            setattr(self, k, str(d.get(k, "") or ""))
        self.plates = [self._clean_plate(p) for p in d.get("plates") or [] if isinstance(p, dict)]
        self.samples = [dict(e) for e in d.get("samples") or [] if e.get("name")]
        self.conditions = [dict(e) for e in d.get("conditions") or [] if e.get("name")]
        self.stainings = [dict(e, items=[dict(i) for i in e.get("items") or []])
                          for e in d.get("stainings") or [] if e.get("name")]
        self.steps = [dict(s) for s in d.get("steps") or [] if isinstance(s, dict)]
        for s in self.steps:
            s.setdefault("uid", uuid.uuid4().hex[:10])
        self.kind = d.get("kind") or "experiment"
        self.created = str(d.get("created") or "")
        self.modified = str(d.get("modified") or "")
        self.tags = list(d.get("tags") or [])
        self.analyses = [dict(a) for a in d.get("analyses") or [] if isinstance(a, dict)]
        self.elab = dict(d.get("elab") or {})
        if signal:
            self.changed.emit()

    @staticmethod
    def _clean_plate(p):
        fmt = int(p.get("fmt", 96))
        if fmt not in PLATE_FORMATS:
            fmt = 96
        wells = {}
        for w, v in (p.get("wells") or {}).items():
            if isinstance(v, dict) and well_rc(w):
                e = {k: v[k] for k in ("s", "c", "t", "x", "n") if v.get(k)}
                if e:
                    wells[w] = e
        return {"uid": str(p.get("uid") or uuid.uuid4().hex[:10]),
                "name": str(p.get("name") or "Plate"), "fmt": fmt, "wells": wells,
                "notes": str(p.get("notes", ""))}

    def is_empty(self):
        return not any(p["wells"] for p in self.plates) and not self.title and \
            not self.steps and not self.aim and not self.analyses

    # ---------------------------------------------------------------- undo
    def checkpoint(self):
        self._undo.append(json.dumps(self.to_dict()))
        del self._undo[:-200]
        self._redo.clear()

    def undo(self):
        if not self._undo:
            return False
        self._redo.append(json.dumps(self.to_dict()))
        self.from_dict(json.loads(self._undo.pop()))
        return True

    def redo(self):
        if not self._redo:
            return False
        self._undo.append(json.dumps(self.to_dict()))
        self.from_dict(json.loads(self._redo.pop()))
        return True

    # ---------------------------------------------------------------- plates
    def plate(self, uid):
        for p in self.plates:
            if p["uid"] == uid:
                return p
        return None

    def plate_name(self, uid):
        p = self.plate(uid)
        return p["name"] if p else ""

    def add_plate(self, fmt=96, name=None):
        n = len(self.plates) + 1
        names = {p["name"] for p in self.plates}
        name = name or f"Plate {n}"
        while name in names:
            n += 1
            name = f"Plate {n}"
        p = {"uid": uuid.uuid4().hex[:10], "name": name, "fmt": int(fmt), "wells": {},
             "notes": ""}
        self.plates.append(p)
        self.changed.emit()
        return p["uid"]

    def duplicate_plate(self, uid):
        src = self.plate(uid)
        if src is None:
            return None
        p = copy.deepcopy(src)
        p["uid"] = uuid.uuid4().hex[:10]
        p["name"] = src["name"] + " (copy)"
        self.plates.insert(self.plates.index(src) + 1, p)
        self.changed.emit()
        return p["uid"]

    def delete_plate(self, uid):
        p = self.plate(uid)
        if p is not None:
            self.plates.remove(p)
            self.changed.emit()

    def set_format(self, uid, fmt):
        p = self.plate(uid)
        if p is None:
            return
        rows, cols = PLATE_FORMATS[int(fmt)]
        p["fmt"] = int(fmt)
        p["wells"] = {w: v for w, v in p["wells"].items()
                      if well_rc(w)[0] < rows and well_rc(w)[1] < cols}
        self.changed.emit()

    def lost_by_format(self, uid, fmt):
        p = self.plate(uid)
        rows, cols = PLATE_FORMATS[int(fmt)]
        return [w for w in p["wells"] if not (well_rc(w)[0] < rows and well_rc(w)[1] < cols)]

    # ---------------------------------------------------------------- legend entries
    def entries(self, layer):
        return {"s": self.samples, "c": self.conditions, "t": self.stainings}[layer]

    def entry(self, layer, name):
        for e in self.entries(layer):
            if e["name"] == name:
                return e
        return None

    def color(self, layer, name):
        e = self.entry(layer, name)
        return e["color"] if e else "#888888"

    def ensure(self, layer, name, color=None):
        name = str(name).strip()
        e = self.entry(layer, name)
        if e is None:
            pal = {"s": SAMPLE_COLORS, "c": COND_COLORS, "t": STAIN_COLORS}[layer]
            used = {x["color"] for x in self.entries(layer)}
            col = color or next((c for c in pal if c not in used),
                                pal[len(self.entries(layer)) % len(pal)])
            e = {"name": name, "color": col}
            if layer == "t":
                e["items"] = []
            self.entries(layer).append(e)
        return e

    def rename(self, layer, old, new):
        new = str(new).strip()
        if not new or new == old:
            return
        e = self.entry(layer, old)
        other = self.entry(layer, new)
        if e is None:
            return
        if other is not None:           # merging into an existing entry
            self.entries(layer).remove(e)
        else:
            e["name"] = new
        for p in self.plates:
            for v in p["wells"].values():
                if v.get(layer) == old:
                    v[layer] = new
        self.changed.emit()

    def recolor(self, layer, name, color):
        e = self.entry(layer, name)
        if e is not None:
            e["color"] = color
            self.changed.emit()

    def delete_entry(self, layer, name):
        e = self.entry(layer, name)
        if e is not None:
            self.entries(layer).remove(e)
        for p in self.plates:
            for w in list(p["wells"]):
                v = p["wells"][w]
                if v.get(layer) == name:
                    v.pop(layer, None)
                if not v:
                    del p["wells"][w]
        self.changed.emit()

    def move_entry(self, layer, name, d):
        lst = self.entries(layer)
        e = self.entry(layer, name)
        if e is None:
            return
        i = lst.index(e)
        j = max(0, min(len(lst) - 1, i + d))
        lst.insert(j, lst.pop(i))
        self.changed.emit()

    # ---------------------------------------------------------------- wells
    def assign(self, uid, wells, layer, name):
        p = self.plate(uid)
        if p is None:
            return
        if name:
            self.ensure(layer, name)
        for w in wells:
            v = p["wells"].setdefault(w, {})
            if name:
                v[layer] = name
            else:
                v.pop(layer, None)
            if not v:
                del p["wells"][w]
        self.changed.emit()

    def assign_map(self, uid, mapping, layer):
        """{well: name} in one step."""
        p = self.plate(uid)
        for w, name in mapping.items():
            if name:
                self.ensure(layer, name)
            v = p["wells"].setdefault(w, {})
            if name:
                v[layer] = name
            else:
                v.pop(layer, None)
            if not v:
                del p["wells"][w]
        self.changed.emit()

    def set_excluded(self, uid, wells, flag):
        p = self.plate(uid)
        for w in wells:
            v = p["wells"].setdefault(w, {})
            if flag:
                v["x"] = True
            else:
                v.pop("x", None)
            if not v:
                del p["wells"][w]
        self.changed.emit()

    def well_info(self, uid, well):
        p = self.plate(uid)
        if p is None:
            return None
        return p["wells"].get(well)

    def used_wells(self, uid, order="rows"):
        """Wells with a sample or condition (not excluded), in acquisition order."""
        p = self.plate(uid)
        if p is None:
            return []
        return ordered_wells([w for w, v in p["wells"].items()
                              if (v.get("s") or v.get("c")) and not v.get("x")], order)

    def counts(self, layer, uid=None):
        out = {}
        for p in self.plates:
            if uid is not None and p["uid"] != uid:
                continue
            for v in p["wells"].values():
                if v.get(layer) and not v.get("x"):
                    out[v[layer]] = out.get(v[layer], 0) + 1
        return out

    def groups(self, uid=None):
        """{(sample, condition): [wells]} (replicates)."""
        out = {}
        for p in self.plates:
            if uid is not None and p["uid"] != uid:
                continue
            for w in ordered_wells(p["wells"]):
                v = p["wells"][w]
                if (v.get("s") or v.get("c")) and not v.get("x"):
                    out.setdefault((v.get("s", ""), v.get("c", "")), []).append(
                        w if uid is not None else f"{p['name']}:{w}")
        return out

    def prune_entries(self):
        """Removes legend entries that no well uses any more."""
        for layer in LAYER_ORDER:
            used = set(self.counts(layer))
            lst = self.entries(layer)
            lst[:] = [e for e in lst if e["name"] in used]


# ==========================================================================
# drawing (shared by the screen, the PDF and pictures)
# ==========================================================================
def plate_geom(rect, rows, cols):
    hdr = max(14.0, min(rect.width(), rect.height()) * 0.05)
    cell = max(4.0, min((rect.width() - hdr - 6) / cols, (rect.height() - hdr - 6) / rows))
    w, h = hdr + cols * cell, hdr + rows * cell
    x0 = rect.x() + (rect.width() - w) / 2 + hdr
    y0 = rect.y() + (rect.height() - h) / 2 + hdr
    return {"x0": x0, "y0": y0, "cell": cell, "hdr": hdr, "rows": rows, "cols": cols}


def _short(text, fm, width):
    return fm.elidedText(str(text), Qt.ElideRight, int(width))


def _wrap(text, fm, width, max_lines=3):
    """Words on up to max_lines lines (the last one elided) - 'OSW-1 10 µM' keeps its
    concentration instead of becoming 'OSW…'."""
    words, lines, cur = str(text).split(), [], ""
    for wd in words:
        t = f"{cur} {wd}".strip()
        if fm.horizontalAdvance(t) <= width or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = wd
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines - 1] + [" ".join(lines[max_lines - 1:])]
    return [_short(ln, fm, width) for ln in lines]


def render_plate(p, rect, plate, model, view="both", sel=(), cursor=None, dark=True,
                 labels=True, active="s", marks=None):
    """Draws a plate into rect; returns its geometry (for hit tests). view: both / s / c /
    t (staining). marks: {well: 'cs' | 'mounted'} - wells that have coverslips."""
    marks = marks or {}
    rows, cols = PLATE_FORMATS[plate["fmt"]]
    g = plate_geom(rect, rows, cols)
    x0, y0, cell, hdr = g["x0"], g["y0"], g["cell"], g["hdr"]
    p.save()
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)
    fg = QtGui.QColor(205, 208, 214) if dark else QtGui.QColor(40, 40, 45)
    body = QtGui.QColor(36, 38, 43) if dark else QtGui.QColor(246, 246, 248)
    empty = QtGui.QColor(48, 50, 56) if dark else QtGui.QColor(255, 255, 255)
    edge = QtGui.QColor(78, 82, 92) if dark else QtGui.QColor(170, 172, 178)
    # plate body
    p.setPen(QtGui.QPen(edge, 1.2))
    p.setBrush(body)
    p.drawRoundedRect(QRectF(x0 - hdr * 0.85, y0 - hdr * 0.85, cols * cell + hdr * 1.1,
                             rows * cell + hdr * 1.1), cell * 0.25, cell * 0.25)
    # headers
    f = QtGui.QFont()
    f.setPixelSize(int(max(8, min(hdr * 0.62, cell * 0.42))))
    f.setBold(True)
    p.setFont(f)
    selset = set(sel)
    sel_rows = {r for r in range(rows) if all(well_name(r, c) in selset for c in range(cols))}
    sel_cols = {c for c in range(cols) if all(well_name(r, c) in selset for r in range(rows))}
    for c in range(cols):
        p.setPen(QtGui.QColor(255, 215, 94) if c in sel_cols else fg)
        p.drawText(QRectF(x0 + c * cell, y0 - hdr, cell, hdr), Qt.AlignCenter, str(c + 1))
    for r in range(rows):
        p.setPen(QtGui.QColor(255, 215, 94) if r in sel_rows else fg)
        p.drawText(QRectF(x0 - hdr, y0 + r * cell, hdr, cell), Qt.AlignCenter, chr(65 + r))
    # wells
    rad = cell * 0.43
    fl = QtGui.QFont()
    fl.setPixelSize(int(max(7, cell * 0.2)))
    fms = QtGui.QFontMetricsF(fl)
    fc = QtGui.QFont()
    fc.setPixelSize(int(max(6, cell * 0.16)))
    fmc = QtGui.QFontMetricsF(fc)
    for r in range(rows):
        for c in range(cols):
            w = well_name(r, c)
            v = plate["wells"].get(w, {})
            cx, cy = x0 + (c + 0.5) * cell, y0 + (r + 0.5) * cell
            s_name, c_name, t_name = v.get("s"), v.get("c"), v.get("t")
            p.setPen(QtGui.QPen(edge, 1.0))
            p.setBrush(empty)
            p.drawEllipse(QPointF(cx, cy), rad, rad)
            fill = None
            if s_name and view in ("s", "both"):
                fill = QtGui.QColor(model.color("s", s_name))
            if c_name and view == "c":
                fill = QtGui.QColor(model.color("c", c_name))
            if t_name and view == "t":
                fill = QtGui.QColor(model.color("t", t_name))
            ring = c_name and view == "both"
            inner = rad * (0.70 if ring else 1.0)
            if fill is not None:
                if v.get("x"):
                    fill.setAlpha(80)
                p.setPen(Qt.NoPen)
                p.setBrush(fill)
                p.drawEllipse(QPointF(cx, cy), inner, inner)
            if ring:
                rc = QtGui.QColor(model.color("c", c_name))
                if v.get("x"):
                    rc.setAlpha(80)
                wid = rad - inner
                p.setPen(QtGui.QPen(rc, wid))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QPointF(cx, cy), rad - wid / 2, rad - wid / 2)
            if v.get("x"):
                p.setPen(QtGui.QPen(QtGui.QColor(150, 150, 155), max(1.2, cell * 0.05)))
                d = rad * 0.62
                p.drawLine(QPointF(cx - d, cy - d), QPointF(cx + d, cy + d))
                p.drawLine(QPointF(cx - d, cy + d), QPointF(cx + d, cy - d))
            if labels and cell >= 30 and not v.get("x"):
                lines = []
                if s_name and view in ("s", "both"):
                    lines.append((s_name, fl, fms))
                if c_name and (view == "c" or (view == "both" and cell >= 44)):
                    lines.append((c_name, fc if view == "both" else fl,
                                  fmc if view == "both" else fms))
                if t_name and view == "t":
                    lines.append((t_name, fl, fms))
                if lines:
                    bg = fill if fill is not None else empty
                    tc = QtGui.QColor(20, 20, 24) if _lum(bg) > 140 else QtGui.QColor(245, 246, 248)
                    tw = inner * 1.75
                    budget = 3 if len(lines) == 1 else 2
                    parts = []
                    for txt, font, fm in lines:
                        for ln in _wrap(txt, fm, tw, budget if len(lines) == 1 else 1 +
                                        (fm is fmc and cell >= 60)):
                            parts.append((ln, font, fm))
                    tot = sum(fm.height() for _, _, fm in parts)
                    y = cy - tot / 2
                    for txt, font, fm in parts:
                        p.setFont(font)
                        p.setPen(tc)
                        p.drawText(QRectF(cx - tw / 2, y, tw, fm.height()), Qt.AlignCenter, txt)
                        y += fm.height()
            if t_name and view == "both":        # staining: small square bottom right
                b = max(4.0, rad * 0.42)
                col = QtGui.QColor(model.color("t", t_name))
                if v.get("x"):
                    col.setAlpha(80)
                p.setPen(QtGui.QPen(body, max(1.0, b * 0.18)))
                p.setBrush(col)
                p.drawRoundedRect(QRectF(cx + rad * 0.92 - b, cy + rad * 0.92 - b, b, b),
                                  b * 0.25, b * 0.25)
            mk = marks.get(w)
            if mk and cell >= 16:                   # coverslip taken from this well
                m = max(3.0, rad * 0.24)
                mx, my = cx - rad * 0.72, cy - rad * 0.72
                p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 230), max(1.0, m * 0.32)))
                p.setBrush(QtGui.QColor(120, 200, 255) if mk == "mounted" else body)
                p.drawEllipse(QPointF(mx, my), m, m)
            if w in selset:
                p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255), max(2.0, cell * 0.07)))
                p.setBrush(QtGui.QColor(255, 255, 255, 46))
                p.drawEllipse(QPointF(cx, cy), rad + 1.5, rad + 1.5)
    if cursor and well_rc(cursor):
        r, c = well_rc(cursor)
        if r < rows and c < cols:
            pen = QtGui.QPen(QtGui.QColor(255, 215, 94), 1.4, Qt.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(x0 + c * cell + 1, y0 + r * cell + 1, cell - 2, cell - 2))
    p.restore()
    return g


def render_legend(p, rect, model, uid=None, dark=False, title_size=13):
    """Samples and conditions with their colour and number of wells."""
    p.save()
    fg = QtGui.QColor(220, 222, 228) if dark else QtGui.QColor(30, 30, 34)
    sub = QtGui.QColor(140, 145, 155) if dark else QtGui.QColor(110, 112, 120)
    y = rect.y()
    for layer in LAYER_ORDER:
        counts = model.counts(layer, uid)
        ents = [e for e in model.entries(layer) if e["name"] in counts]
        if not ents:
            continue
        f = QtGui.QFont()
        f.setPixelSize(title_size)
        f.setBold(True)
        p.setFont(f)
        p.setPen(fg)
        p.drawText(QRectF(rect.x(), y, rect.width(), title_size * 1.6), Qt.AlignLeft | Qt.AlignVCenter,
                   LAYERS[layer])
        y += title_size * 1.7
        f.setBold(False)
        f.setPixelSize(int(title_size * 0.85))
        p.setFont(f)
        fm = QtGui.QFontMetricsF(f)
        lh = fm.height() * 1.35
        for e in ents:
            if y + lh > rect.bottom():
                break
            col = QtGui.QColor(e["color"])
            d = fm.height() * 0.8
            if layer == "s":
                p.setPen(Qt.NoPen)
                p.setBrush(col)
                p.drawEllipse(QRectF(rect.x(), y + (lh - d) / 2, d, d))
            elif layer == "t":
                p.setPen(Qt.NoPen)
                p.setBrush(col)
                p.drawRoundedRect(QRectF(rect.x() + d * 0.15, y + (lh - d) / 2 + d * 0.15,
                                         d * 0.7, d * 0.7), d * 0.15, d * 0.15)
            else:
                p.setPen(QtGui.QPen(col, d * 0.3))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QRectF(rect.x() + d * 0.15, y + (lh - d) / 2 + d * 0.15,
                                     d * 0.7, d * 0.7))
            p.setPen(fg)
            name = _short(e["name"], fm, rect.width() - d * 2 - fm.horizontalAdvance("000 wells"))
            p.drawText(QRectF(rect.x() + d * 1.6, y, rect.width(), lh), Qt.AlignLeft | Qt.AlignVCenter,
                       name)
            p.setPen(sub)
            n = counts[e["name"]]
            p.drawText(QRectF(rect.x(), y, rect.width(), lh), Qt.AlignRight | Qt.AlignVCenter,
                       f"{n} well{'s' if n != 1 else ''}")
            y += lh
        y += lh * 0.6
    p.restore()
    return y


# ==========================================================================
# the plate on screen
# ==========================================================================
class PlateView(QtWidgets.QWidget):
    """Interactive plate: drag = select a rectangle, Ctrl = add, Shift = extend, click on a
    row letter / column number = whole row / column, arrows move (Shift: extend)."""
    selectionChanged = Signal()
    keyAssign = Signal(int)             # 1-9
    keyAction = Signal(str)             # "clear", "exclude", "layer", "copy", "paste", "name"

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.model = page.model
        self.uid = None
        self.view = "both"
        self.sel = []                   # ordered selection (well names)
        self.cursor = "A01"
        self.anchor = "A01"
        self._drag = None               # (kind, start, base selection, additive)
        self._geom = None
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(360, 260)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)

    def plate(self):
        return self.model.plate(self.uid)

    def dims(self):
        p = self.plate()
        return PLATE_FORMATS[p["fmt"]] if p else (8, 12)

    def set_selection(self, wells, emit=True):
        rows, cols = self.dims()
        seen, out = set(), []
        for w in wells:
            rc = well_rc(w)
            if rc and rc[0] < rows and rc[1] < cols and w not in seen:
                seen.add(w)
                out.append(w)
        self.sel = out
        self.update()
        if emit:
            self.selectionChanged.emit()

    # ---------------------------------------------------------------- paint
    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor(28, 29, 32))
        plate = self.plate()
        if plate is None:
            p.setPen(QtGui.QColor(140, 145, 155))
            p.drawText(self.rect(), Qt.AlignCenter, "No plate – click '+ Plate'")
            return
        r = QRectF(self.rect()).adjusted(10, 10, -10, -10)
        self._geom = render_plate(p, r, plate, self.model, self.view, self.sel,
                                  self.cursor if self.hasFocus() else None, dark=True,
                                  active=self.page.layer, marks=self.page.marks())

    # ---------------------------------------------------------------- hit tests
    def hit(self, pos):
        """('well', 'B03') / ('row', r) / ('col', c) / ('all', None) / (None, None)."""
        g = self._geom
        if not g:
            return None, None
        x, y = pos.x(), pos.y()
        c = int((x - g["x0"]) // g["cell"])
        r = int((y - g["y0"]) // g["cell"])
        in_c = 0 <= c < g["cols"]
        in_r = 0 <= r < g["rows"]
        hx = g["x0"] - g["hdr"] <= x < g["x0"]
        hy = g["y0"] - g["hdr"] <= y < g["y0"]
        if hx and hy:
            return "all", None
        if hy and in_c:
            return "col", c
        if hx and in_r:
            return "row", r
        if in_c and in_r:
            return "well", well_name(r, c)
        return None, None

    def _clamp_rc(self, pos):
        g = self._geom
        c = int((pos.x() - g["x0"]) // g["cell"])
        r = int((pos.y() - g["y0"]) // g["cell"])
        return max(0, min(g["rows"] - 1, r)), max(0, min(g["cols"] - 1, c))

    def _rect_wells(self, a, b):
        (r0, c0), (r1, c1) = well_rc(a), well_rc(b)
        return [well_name(r, c) for r in range(min(r0, r1), max(r0, r1) + 1)
                for c in range(min(c0, c1), max(c0, c1) + 1)]

    def _row_wells(self, r0, r1):
        rows, cols = self.dims()
        return [well_name(r, c) for r in range(min(r0, r1), max(r0, r1) + 1) for c in range(cols)]

    def _col_wells(self, c0, c1):
        rows, cols = self.dims()
        return [well_name(r, c) for c in range(min(c0, c1), max(c0, c1) + 1) for r in range(rows)]

    # ---------------------------------------------------------------- mouse
    def mousePressEvent(self, ev):
        if ev.button() != Qt.LeftButton or self.plate() is None:
            return super().mousePressEvent(ev)
        self.setFocus()
        kind, v = self.hit(ev.position())
        mods = ev.modifiers()
        add = bool(mods & Qt.ControlModifier)
        base = list(self.sel) if add else []
        if kind == "all":
            rows, cols = self.dims()
            allw = [well_name(r, c) for r in range(rows) for c in range(cols)]
            self.set_selection([] if len(self.sel) == len(allw) else allw)
            return
        if kind == "well" and mods & Qt.ShiftModifier:
            self.set_selection(base + self._rect_wells(self.anchor, v) if add
                               else self._rect_wells(self.anchor, v))
            self.cursor = v
            return
        if kind == "well":
            self.anchor = self.cursor = v
            if add and v in self.sel:           # Ctrl+click on a selected well: deselect
                self._drag = ("well-off", v, [w for w in self.sel if w != v], add)
                self.set_selection(self._drag[2])
            else:
                self._drag = ("well", v, base, add)
                self.set_selection(base + [v])
        elif kind == "row":
            self._drag = ("row", v, base, add)
            self.set_selection(base + self._row_wells(v, v))
        elif kind == "col":
            self._drag = ("col", v, base, add)
            self.set_selection(base + self._col_wells(v, v))
        else:
            self._drag = None
            if not add:
                self.set_selection([])

    def mouseMoveEvent(self, ev):
        kind, v = self.hit(ev.position())
        self._tooltip(kind, v, ev)
        if not self._drag or not (ev.buttons() & Qt.LeftButton) or self._geom is None:
            return
        dk, start, base, add = self._drag
        r, c = self._clamp_rc(ev.position())
        if dk in ("well", "well-off"):
            self.cursor = well_name(r, c)
            rect = self._rect_wells(start, self.cursor)
            if dk == "well-off":
                self.set_selection([w for w in base if w not in set(rect)])
            else:
                self.set_selection(base + rect)
        elif dk == "row":
            self.set_selection(base + self._row_wells(start, r))
        elif dk == "col":
            self.set_selection(base + self._col_wells(start, c))

    def mouseReleaseEvent(self, ev):
        self._drag = None
        super().mouseReleaseEvent(ev)

    def mouseDoubleClickEvent(self, ev):
        kind, v = self.hit(ev.position())
        if kind == "well":
            self.keyAction.emit("name")

    def _tooltip(self, kind, v, ev):
        plate = self.plate()
        if kind != "well" or plate is None:
            QtWidgets.QToolTip.hideText()
            return
        e = plate["wells"].get(v, {})
        txt = f"<b>{v}</b>"
        if e.get("s"):
            txt += f"<br>Sample: {e['s']}"
        if e.get("c"):
            txt += f"<br>Condition: {e['c']}"
        if e.get("t"):
            txt += f"<br>Staining: {e['t']}"
        mk = self.page.marks().get(v)
        if mk:
            txt += "<br><i>coverslip " + ("mounted on a slide" if mk == "mounted" else
                                          "taken (to mount)") + "</i>"
        if e.get("x"):
            txt += "<br><i>excluded</i>"
        QtWidgets.QToolTip.showText(ev.globalPosition().toPoint(), txt, self)

    # ---------------------------------------------------------------- keys
    def event(self, ev):
        if ev.type() == QtCore.QEvent.KeyPress and ev.key() == Qt.Key_Tab:
            self.keyAction.emit("layer")
            return True
        return super().event(ev)

    def keyPressEvent(self, ev):
        k, mods = ev.key(), ev.modifiers()
        rows, cols = self.dims()
        moves = {Qt.Key_Left: (0, -1), Qt.Key_Right: (0, 1), Qt.Key_Up: (-1, 0),
                 Qt.Key_Down: (1, 0)}
        if k in moves and self.plate() is not None:
            r, c = well_rc(self.cursor) or (0, 0)
            dr, dc = moves[k]
            r, c = max(0, min(rows - 1, r + dr)), max(0, min(cols - 1, c + dc))
            self.cursor = well_name(r, c)
            if mods & Qt.ShiftModifier:
                self.set_selection(self._rect_wells(self.anchor, self.cursor))
            else:
                self.anchor = self.cursor
                self.set_selection([self.cursor])
            return
        if ev.matches(QtGui.QKeySequence.SelectAll):
            self.set_selection([well_name(r, c) for r in range(rows) for c in range(cols)])
            return
        if ev.matches(QtGui.QKeySequence.Copy):
            self.keyAction.emit("copy")
            return
        if ev.matches(QtGui.QKeySequence.Paste):
            self.keyAction.emit("paste")
            return
        if k == Qt.Key_Escape:
            self.set_selection([])
            return
        if k in (Qt.Key_Delete, Qt.Key_Backspace):
            self.keyAction.emit("clear")
            return
        if k == Qt.Key_X and not mods & (Qt.ControlModifier | Qt.AltModifier):
            self.keyAction.emit("exclude")
            return
        if k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_F2):
            self.keyAction.emit("name")
            return
        if Qt.Key_1 <= k <= Qt.Key_9 and not mods & (Qt.ControlModifier | Qt.AltModifier):
            self.keyAssign.emit(k - Qt.Key_1)
            return
        txt = ev.text()
        if txt and txt.isprintable() and txt.strip() and not mods & (Qt.ControlModifier |
                                                                     Qt.AltModifier):
            self.page.start_typing(txt)
            return
        super().keyPressEvent(ev)

    def focusInEvent(self, ev):
        self.update()
        super().focusInEvent(ev)

    def focusOutEvent(self, ev):
        self.update()
        super().focusOutEvent(ev)


# ==========================================================================
# the Plan page
# ==========================================================================
class _EntryList(QtWidgets.QListWidget):
    def __init__(self, page):
        super().__init__()
        self.page = page
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.setIconSize(QtCore.QSize(16, 16))
        self.setDragDropMode(QtWidgets.QAbstractItemView.NoDragDrop)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)


def _swatch(color, ring=False, size=16, square=False):
    pm = QtGui.QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    col = QtGui.QColor(color)
    if square:
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawRoundedRect(QRectF(2, 2, size - 4, size - 4), 3, 3)
    elif ring:
        p.setPen(QtGui.QPen(col, 3.4))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(2.5, 2.5, size - 5, size - 5))
    else:
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawEllipse(QRectF(1, 1, size - 2, size - 2))
    p.end()
    return QtGui.QIcon(pm)


SECTIONS = [("plates", "Plates", "plate", "Plate layout: samples, conditions, stainings"),
            ("staining", "Staining", "staining", "Antibodies and dyes (with dilution and "
             "channel) of the stainings on this plate plan")]
NAV_STYLE = """
QPushButton#plannav { padding: 6px 14px 5px 10px; border: none; border-bottom: 2px solid
    transparent; border-radius: 0; font-weight: 600; color: #a9b1bf; background: transparent; }
QPushButton#plannav:hover { color: #ffffff; background: #2a2c31; }
QPushButton#plannav:checked { color: #ffffff; border-bottom: 2px solid #4f8fd8; }
"""


class PlanPage(QtWidgets.QWidget):
    """Plan mode: the experiment header, the sections (plates, protocol, staining, slides,
    lab notebook) and on the plates section the interactive plate with its tools."""
    sigChanged = Signal()

    def __init__(self, win, model):
        super().__init__()
        self.win = win
        self.model = model
        self.store = getattr(win, "labstore", None)
        if self.store is None:              # without a main window (tests): in memory only
            from .labstore import LabStore
            self.store = LabStore()
        self.layer = "s"
        self._clip = None
        self._syncing = False
        self.section = "plates"
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        # ---------------- experiment header + sections
        head = QtWidgets.QWidget()
        hv = QtWidgets.QVBoxLayout(head)
        hv.setContentsMargins(10, 8, 10, 0)
        hv.setSpacing(4)
        top = QtWidgets.QHBoxLayout()
        self.ed_title = QtWidgets.QLineEdit()
        self.ed_title.setPlaceholderText("Plate plan title (e.g. 'Drug A, cell line 1 vs 2')")
        self.ed_title.setObjectName("plantitle")
        self.ed_title.editingFinished.connect(self._title_done)
        top.addWidget(self.ed_title, 1)
        self.ed_id = QtWidgets.QLineEdit()
        self.ed_id.setPlaceholderText("ID (e.g. DL-E042)")
        self.ed_id.setToolTip("Experiment ID / number (optional)")
        self.ed_id.setMaximumWidth(120)
        self.ed_id.editingFinished.connect(self._title_done)
        top.addWidget(self.ed_id)
        self.ed_date = QtWidgets.QLineEdit()
        self.ed_date.setPlaceholderText("Date")
        self.ed_date.setMaximumWidth(110)
        self.ed_date.editingFinished.connect(self._title_done)
        top.addWidget(self.ed_date)
        self.ed_author = QtWidgets.QLineEdit()
        self.ed_author.setPlaceholderText("Author")
        self.ed_author.setToolTip("Who did the experiment – remembered for new experiments; "
                                  "its initials start the slide labels")
        self.ed_author.setMaximumWidth(170)
        self.ed_author.editingFinished.connect(self._title_done)
        top.addWidget(self.ed_author)
        hv.addLayout(top)
        nav = QtWidgets.QHBoxLayout()
        nav.setSpacing(2)
        navw = QtWidgets.QWidget()
        navw.setStyleSheet(NAV_STYLE)
        navw.setLayout(nav)
        nav.setContentsMargins(0, 0, 0, 0)
        self.nav_group = QtWidgets.QButtonGroup(self)
        self.b_nav = {}
        from .icons import icon
        for i, (code, text, ic, tip) in enumerate(SECTIONS):
            b = QtWidgets.QPushButton(icon(ic, 18), " " + text)
            b.setObjectName("plannav")
            b.setCheckable(True)
            b.setToolTip(f"{tip}  (Alt+{i + 1})")
            b.clicked.connect(lambda _=False, c=code: self.set_section(c))
            self.nav_group.addButton(b, i)
            self.b_nav[code] = b
            nav.addWidget(b)
        nav.addStretch(1)
        self.lbl_elab = QtWidgets.QLabel("")
        self.lbl_elab.setObjectName("hint")
        nav.addWidget(self.lbl_elab)
        nav.addSpacing(6)
        self.b_elab = QtWidgets.QPushButton(icon("notebook", 16), "  Copy for eLabFTW")
        self.b_elab.setObjectName("btn_pdf_side")
        self.b_elab.clicked.connect(self._elab_main)
        nav.addWidget(self.b_elab)
        self.b_elab_more = QtWidgets.QToolButton()
        self.b_elab_more.setText("▾")
        self.b_elab_more.setToolTip("eLabFTW: send, copy, open in the browser, settings")
        self.b_elab_more.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.b_elab_more.setMenu(QtWidgets.QMenu(self.b_elab_more))
        self.b_elab_more.menu().aboutToShow.connect(self._fill_elab_menu)
        nav.addWidget(self.b_elab_more)
        for w in (self.lbl_elab, self.b_elab, self.b_elab_more):     # no lab book any more
            w.setVisible(False)
        hv.addWidget(navw)
        outer.addWidget(head)
        line = QtWidgets.QFrame()
        line.setFrameShape(QtWidgets.QFrame.HLine)
        line.setStyleSheet("color: #33363c;")
        outer.addWidget(line)
        self.stack = CurrentStack()     # minimum width: shown page only
        outer.addWidget(self.stack, 1)
        plates_w = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(plates_w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.stack.addWidget(plates_w)
        # ---------------- centre
        center = QtWidgets.QWidget()
        cv = QtWidgets.QVBoxLayout(center)
        cv.setContentsMargins(10, 8, 10, 8)
        cv.setSpacing(6)
        tabs = QtWidgets.QHBoxLayout()
        self.tabbar = QtWidgets.QTabBar()
        self.tabbar.setExpanding(False)
        self.tabbar.setMovable(True)
        self.tabbar.setDocumentMode(True)
        self.tabbar.currentChanged.connect(self._on_tab)
        self.tabbar.tabBarDoubleClicked.connect(self.rename_plate)
        self.tabbar.tabMoved.connect(self._on_tab_moved)
        tabs.addWidget(self.tabbar, 1)
        self.cb_fmt = QtWidgets.QComboBox()
        for n in PLATE_FORMATS:
            self.cb_fmt.addItem(f"{n}-well", n)
        self.cb_fmt.setToolTip("Plate format of this plate")
        self.cb_fmt.activated.connect(self._on_format)
        tabs.addWidget(self.cb_fmt)
        for text, fn, tip in (("+ Plate", self.new_plate, "New plate"),
                              ("Duplicate", self.duplicate_plate,
                               "Copy this plate with its layout (e.g. the next replicate)"),
                              ("Delete", self.delete_plate, "Delete this plate")):
            b = QtWidgets.QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            tabs.addWidget(b)
        cv.addLayout(tabs)
        self.plateview = PlateView(self)
        self.plateview.selectionChanged.connect(self._on_selection)
        self.plateview.keyAssign.connect(self.assign_index)
        self.plateview.keyAction.connect(self._key_action)
        cv.addWidget(self.plateview, 1)
        vb = QtWidgets.QHBoxLayout()
        vb.addWidget(QtWidgets.QLabel("Show"))
        self.view_group = QtWidgets.QButtonGroup(self)
        for i, (code, text) in enumerate((("both", "All layers"), ("s", "Samples"),
                                          ("c", "Conditions"), ("t", "Stainings"))):
            b = QtWidgets.QToolButton()
            b.setText(text)
            b.setCheckable(True)
            b.setChecked(code == "both")
            b.setObjectName("viewtool")
            b.clicked.connect(lambda _=False, c=code: self.set_view(c))
            self.view_group.addButton(b, i)
            vb.addWidget(b)
        vb.addStretch(1)
        self.lbl_sel = QtWidgets.QLabel("")
        self.lbl_sel.setObjectName("hint")
        vb.addWidget(self.lbl_sel)
        self.b_cs = QtWidgets.QPushButton(icon("slides", 16), "  Coverslips from wells")
        self.b_cs.setToolTip("Makes one coverslip per selected well (or every filled well "
                             "without one) – they keep sample, condition and staining of "
                             "the well and wait on the Slides page to be mounted")
        self.b_cs.clicked.connect(lambda: self.make_coverslips())
        vb.addWidget(self.b_cs)
        cv.addLayout(vb)
        hint = QtWidgets.QLabel(
            "<b>Select</b> wells: drag · click a row letter / column number (drag across "
            "several) · Ctrl = add · Shift = extend · arrows (+Shift) · Ctrl+A. "
            "<b>Assign</b>: type a name + Enter · click an entry on the right · keys "
            "1–9 · Tab = next layer (samples → conditions → stainings) · Delete = remove · "
            "X = exclude · "
            "Ctrl+C / Ctrl+V = copy a block · Ctrl+Z = undo")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        cv.addWidget(hint)
        h.addWidget(center, 1)
        # ---------------- side panel
        side = QtWidgets.QWidget()
        side.setObjectName("rightpanel")
        sv = QtWidgets.QVBoxLayout(side)
        sv.setContentsMargins(10, 8, 10, 8)
        sv.setSpacing(6)
        lay = QtWidgets.QHBoxLayout()
        self.layer_group = QtWidgets.QButtonGroup(self)
        self.b_layer = {}
        for i, (code, text, tip) in enumerate((
                ("s", "Samples", "Layer 1: what is in the well (cell line, strain, "
                                 "donor …)"),
                ("c", "Conditions", "Layer 2 (above the samples): what is done to it "
                                    "(treatment, drug, concentration, infection …)"),
                ("t", "Staining", "Layer 3: the staining of the coverslip (antibodies and "
                                  "dyes are set on the Staining page)"))):
            b = QtWidgets.QPushButton(text)
            b.setCheckable(True)
            b.setToolTip(tip + "  –  Tab switches")
            b.setObjectName("layerbtn")
            b.clicked.connect(lambda _=False, c=code: self.set_layer(c))
            self.layer_group.addButton(b, i)
            self.b_layer[code] = b
            lay.addWidget(b)
        sv.addLayout(lay)
        self.ed_name = QtWidgets.QLineEdit()
        self.ed_name.returnPressed.connect(self.assign_typed)
        self.completer = QtWidgets.QCompleter([])
        self.completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.ed_name.setCompleter(self.completer)
        sv.addWidget(self.ed_name)
        self.lst = _EntryList(self)
        self.lst.itemClicked.connect(self._on_entry_click)
        self.lst.itemDoubleClicked.connect(lambda it: self.rename_entry(it.data(Qt.UserRole)))
        self.lst.customContextMenuRequested.connect(self._entry_menu)
        self.lst.setMinimumHeight(140)
        sv.addWidget(self.lst, 2)
        self.lbl_list = QtWidgets.QLabel("")
        self.lbl_list.setObjectName("hint")
        self.lbl_list.setWordWrap(True)
        sv.addWidget(self.lbl_list)
        row = QtWidgets.QGridLayout()
        row.setSpacing(4)
        for i, (text, fn, tip) in enumerate((("Remove", lambda: self._key_action("clear"),
                               "Remove the entry of this layer from the selected wells "
                               "(Delete)"),
                              ("Exclude", lambda: self._key_action("exclude"),
                               "Mark the selected wells as excluded / back (X)"),
                              ("Undo", self.undo, "Undo (Ctrl+Z)"),
                              ("Redo", self.redo, "Redo (Ctrl+Y)"))):
            b = QtWidgets.QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            row.addWidget(b, i // 2, i % 2)
        sv.addLayout(row)
        # quick fill
        self.box_fill = QtWidgets.QGroupBox("Quick fill")
        fv = QtWidgets.QVBoxLayout(self.box_fill)
        self.ed_fill = QtWidgets.QPlainTextEdit()
        self.ed_fill.setPlaceholderText("One name per line (or paste a column from Excel)")
        self.ed_fill.setFixedHeight(72)
        fv.addWidget(self.ed_fill)
        g = QtWidgets.QGridLayout()
        self.cb_fillmode = QtWidgets.QComboBox()
        self.cb_fillmode.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cb_fillmode.setMinimumContentsLength(12)
        for code, text in (("rows", "one name per row"), ("cols", "one name per column"),
                           ("rep_r", "n replicates side by side (row-wise)"),
                           ("rep_c", "n replicates one below the other (column-wise)")):
            self.cb_fillmode.addItem(text, code)
        self.sp_rep = QtWidgets.QSpinBox()
        self.sp_rep.setRange(1, 96)
        self.sp_rep.setValue(3)
        self.sp_rep.setPrefix("n = ")
        self.cb_fillmode.currentIndexChanged.connect(
            lambda *_: self.sp_rep.setEnabled(self.cb_fillmode.currentData().startswith("rep")))
        self.sp_rep.setEnabled(False)
        g.addWidget(self.cb_fillmode, 0, 0, 1, 2)
        g.addWidget(QtWidgets.QLabel("Replicates"), 1, 0)
        g.addWidget(self.sp_rep, 1, 1)
        b = QtWidgets.QPushButton("Fill selection")
        b.setObjectName("btn_pdf_side")
        b.setToolTip("Fills the selected wells (or the whole plate) with the names in order")
        b.clicked.connect(self.quick_fill)
        g.addWidget(b, 2, 0, 1, 2)
        fv.addLayout(g)
        self.box_fill.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
        sv.addWidget(self.box_fill)
        # dilution series
        self.box_dil = QtWidgets.QGroupBox("Dilution series")
        dg = QtWidgets.QGridLayout(self.box_dil)
        self.ed_dil = QtWidgets.QLineEdit()
        self.ed_dil.setPlaceholderText("Compound (e.g. OSW-1)")
        self.sp_dil_start = QtWidgets.QDoubleSpinBox()
        self.sp_dil_start.setRange(0, 1e9)
        self.sp_dil_start.setDecimals(4)
        self.sp_dil_start.setValue(10)
        self.ed_dil_unit = QtWidgets.QLineEdit("µM")
        self.ed_dil_unit.setMaximumWidth(56)
        self.sp_dil_f = QtWidgets.QDoubleSpinBox()
        self.sp_dil_f.setRange(1.01, 1000)
        self.sp_dil_f.setValue(2)
        self.sp_dil_f.setPrefix("1 : ")
        self.cb_dil_dir = QtWidgets.QComboBox()
        self.cb_dil_dir.addItem("along the columns →", "cols")
        self.cb_dil_dir.addItem("down the rows ↓", "rows")
        self.ck_dil_ctrl = QtWidgets.QCheckBox("last one = control (0)")
        self.ck_dil_ctrl.setChecked(True)
        dg.addWidget(self.ed_dil, 0, 0, 1, 3)
        dg.addWidget(QtWidgets.QLabel("Start"), 1, 0)
        dg.addWidget(self.sp_dil_start, 1, 1)
        dg.addWidget(self.ed_dil_unit, 1, 2)
        dg.addWidget(QtWidgets.QLabel("Steps"), 2, 0)
        dg.addWidget(self.sp_dil_f, 2, 1, 1, 2)
        dg.addWidget(self.cb_dil_dir, 3, 0, 1, 3)
        dg.addWidget(self.ck_dil_ctrl, 4, 0, 1, 3)
        b = QtWidgets.QPushButton("Apply to selection")
        b.setObjectName("btn_pdf_side")
        b.setToolTip("Every column (or row) of the selection gets the next concentration "
                     "(condition layer)")
        b.clicked.connect(self.dilution)
        dg.addWidget(b, 5, 0, 1, 3)
        self.box_dil.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
        sv.addWidget(self.box_dil)
        # summary
        sv.addWidget(QtWidgets.QLabel("Replicates (wells per sample · condition)"))
        self.tbl_sum = QtWidgets.QTableWidget(0, 0)
        self.tbl_sum.verticalHeader().setDefaultSectionSize(20)
        self.tbl_sum.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.tbl_sum.setMinimumHeight(110)
        self.tbl_sum.cellClicked.connect(self._on_sum_click)
        sv.addWidget(self.tbl_sum, 1)
        out = QtWidgets.QHBoxLayout()
        b_exp = QtWidgets.QToolButton()
        b_exp.setText("Export")
        b_exp.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        m = QtWidgets.QMenu(self)
        m.addAction("New plate plan", self.new_plan)
        m.addAction("Open plan file…", self.open_plan)
        m.addAction("Add plates from file…", self.load_template)
        m.addAction("Save plan as…", self.save_template)
        m.addSeparator()
        m.addAction("Export PDF (all plates)…", self.export_pdf)
        m.addAction("Export CSV (one row per well)…", self.export_csv)
        m.addAction("Copy plate as picture", self.copy_picture)
        b_exp.setMenu(m)
        b_exp.setText("File / Export")
        out.addWidget(b_exp)
        b_link = QtWidgets.QPushButton("Link images…")
        b_link.setToolTip("Use this plan for the images: sample + condition of every "
                          "series from its well (Samples & conditions)")
        b_link.clicked.connect(lambda: self.win.samples_dialog(link=True))
        out.addWidget(b_link, 1)
        sv.addLayout(out)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidget(side)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setFixedWidth(350)
        side.setMaximumWidth(334)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        h.addWidget(scroll)
        self.side = scroll
        # ---------------- the other sections (stack in the order of SECTIONS)
        from .labbook import StainingPage
        self.staining_page = StainingPage(self)
        # the lab book (notebook, protocol, results, eLabFTW) was removed in DOMA 3.23
        self.protocol_page = self.notebook_page = self.results_page = None
        pages = {"plates": plates_w, "staining": self.staining_page}
        self.stack.removeWidget(plates_w)
        for code, *_r in SECTIONS:
            self.stack.addWidget(pages[code])
        for i, (code, *_r) in enumerate(SECTIONS):
            sc = QtGui.QShortcut(QtGui.QKeySequence(f"Alt+{i + 1}"), self)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(lambda c=code: self.set_section(c))
        if self.store is not None:
            self.store.changed.connect(self._store_changed)
        self.b_nav[self.section].setChecked(True)
        self.stack.setCurrentIndex([c for c, *_r in SECTIONS].index(self.section))
        # shortcuts (only while the Plan page has the focus)
        for seq, fn in ((QtGui.QKeySequence.Undo, self.undo), (QtGui.QKeySequence.Redo, self.redo),
                        ("Ctrl+Y", self.redo)):
            sc = QtGui.QShortcut(QtGui.QKeySequence(seq), self)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)
        model.changed.connect(self.refresh)
        self.set_layer("s")
        self.refresh()

    # ---------------------------------------------------------------- sections
    def set_section(self, code):
        codes = [c for c, *_r in SECTIONS]
        if code == "slides":                # the slide storage is global (lab book page)
            lb = getattr(self.win, "labbook", None)
            if lb is not None:
                lb.show_slides()
            return
        if code not in codes:
            return
        lb = getattr(self.win, "labbook", None)
        if lb is not None and lb.view != "entry":
            lb.show_entry()
        if code == "plates" and not self.model.plates:
            self.ensure_plate()
        self.section = code
        self.b_nav[code].setChecked(True)
        self.stack.setCurrentIndex(codes.index(code))
        page = self.current_page()
        if hasattr(page, "refresh"):
            page.refresh()
        if code == "plates":
            self.plateview.setFocus()
        elif hasattr(page, "focus_main"):
            page.focus_main()

    def current_page(self):
        return self.stack.currentWidget()

    def keyPressEvent(self, ev):
        """Ctrl+Z / Ctrl+Y on the Slides page undo the slide storage, elsewhere the plan."""
        if ev.matches(QtGui.QKeySequence.Undo):
            self.undo()
            return
        if ev.matches(QtGui.QKeySequence.Redo) or (ev.key() == Qt.Key_Y and
                                                   ev.modifiers() & Qt.ControlModifier):
            self.redo()
            return
        super().keyPressEvent(ev)

    def marks(self):
        """{well: 'cs' | 'mounted'} of the plate shown (coverslips taken from it)."""
        if self.store is None or not self.plateview.uid:
            return {}
        return self.store.well_marks(self.model.uid, self.plateview.uid)

    def _store_changed(self):
        self.plateview.update()
        if self.section != "plates":
            page = self.current_page()
            if hasattr(page, "store_changed"):
                page.store_changed()

    def make_coverslips(self, wells=None, per_well=1):
        """One coverslip per selected well (no selection: every filled well that has none
        yet). They wait on the Slides page ('To mount')."""
        uid = self.current_uid()
        plate = self.model.plate(uid)
        if self.store is None or plate is None:
            return []
        if wells is None:
            wells = list(self.plateview.sel) or [w for w, v in plate["wells"].items()
                                                 if (v.get("s") or v.get("c") or v.get("t"))
                                                 and not v.get("x")]
        if not wells:
            self.win.status("Fill wells first (samples / conditions), then select the wells "
                            "the coverslips come from", "warn", 6000)
            return []
        self.store.checkpoint()
        made, skipped = self.store.make_coverslips(self.model, uid, wells, per_well)
        msg = f"{len(made)} coverslip{'s' if len(made) != 1 else ''} ready to mount"
        if skipped:
            msg += (f" · {len(skipped)} well{'s' if len(skipped) != 1 else ''} already had "
                    "one")
        if made:
            msg += "  →  Slide storage (toolbar 'Slides')"
            self.sigChanged.emit()          # saves the plan (its uid links the coverslips)
        self.win.status(msg, "ok" if made else "warn", 7000)
        self.plateview.update()
        return made

    # ---------------------------------------------------------------- state
    def current_uid(self):
        i = self.tabbar.currentIndex()
        return self.model.plates[i]["uid"] if 0 <= i < len(self.model.plates) else None

    def ensure_plate(self):
        if not self.model.plates:
            self.model.add_plate(96)

    # ---------------------------------------------------------------- eLabFTW
    def _elab_main(self):
        from . import elab
        if elab.has_settings() and self.win is not None:
            self._send_elab()
        else:
            self.notebook_page.copy_entry()

    def _send_elab(self):
        from . import elabui
        if self.win is not None:
            elabui.send_entry(self.win, self)

    def _fill_elab_menu(self):
        from . import elabui
        m = self.b_elab_more.menu()
        m.clear()
        src = elabui.elab_menu(self.win, self)
        for a in src.actions():
            a.setParent(m)
            m.addAction(a)

    def refresh_elab(self):
        if self.notebook_page is None:          # no lab book / eLabFTW any more
            return
        from . import elab, elabui
        on = elab.has_settings()
        linked = bool((self.model.elab or {}).get("id"))
        self.b_elab.setText("  Send to eLabFTW" if on else "  Copy for eLabFTW")
        self.b_elab.setToolTip(
            ("Creates the experiment in eLabFTW – or updates it, the DOMA part of its text "
             "is replaced, your own text stays  (Ctrl+Shift+U)") if on else
            "Copies the lab notebook entry (tables, colours) – paste it into an eLabFTW "
            "experiment with Ctrl+V. ▾ › eLabFTW settings: send it directly instead")
        self.lbl_elab.setText(elabui.status_text(self.model) if (on or linked) else "")

    def refresh(self):
        """Model -> widgets."""
        self.refresh_elab()
        self._syncing = True
        try:
            if self.ed_title.text() != self.model.title:
                self.ed_title.setText(self.model.title)
            if self.ed_date.text() != self.model.date:
                self.ed_date.setText(self.model.date)
            if self.ed_id.text() != self.model.exp_id:
                self.ed_id.setText(self.model.exp_id)
            if self.ed_author.text() != self.model.author:
                self.ed_author.setText(self.model.author)
            cur = self.plateview.uid
            names = [p["name"] for p in self.model.plates]
            while self.tabbar.count() > len(names):
                self.tabbar.removeTab(self.tabbar.count() - 1)
            for i, nm in enumerate(names):
                if i < self.tabbar.count():
                    self.tabbar.setTabText(i, nm)
                else:
                    self.tabbar.addTab(nm)
            uids = [p["uid"] for p in self.model.plates]
            idx = uids.index(cur) if cur in uids else (0 if uids else -1)
            if idx >= 0:
                self.tabbar.setCurrentIndex(idx)
            self.plateview.uid = uids[idx] if idx >= 0 else None
            plate = self.model.plate(self.plateview.uid)
            if plate:
                self.cb_fmt.setCurrentIndex(self.cb_fmt.findData(plate["fmt"]))
            self.plateview.set_selection(self.plateview.sel, emit=False)
            self._fill_entries()
            self._fill_summary()
        finally:
            self._syncing = False
        self.plateview.update()
        self._on_selection()
        if self.section != "plates":
            page = self.current_page()
            if hasattr(page, "refresh"):
                page.refresh()
        self.sigChanged.emit()

    def _fill_entries(self):
        layer = self.layer
        counts = self.model.counts(layer, self.plateview.uid)
        tot = self.model.counts(layer)
        cur = self.lst.currentItem().data(Qt.UserRole) if self.lst.currentItem() else None
        self.lst.clear()
        for i, e in enumerate(self.model.entries(layer)):
            n, nt = counts.get(e["name"], 0), tot.get(e["name"], 0)
            key = f"{i + 1}  " if i < 9 else "    "
            extra = f"   ({n} well{'s' if n != 1 else ''}" + \
                (f", {nt} in all plates)" if nt != n else ")")
            it = QtWidgets.QListWidgetItem(_swatch(e["color"], ring=layer == "c",
                                                   square=layer == "t"),
                                           key + e["name"] + extra)
            it.setData(Qt.UserRole, e["name"])
            it.setToolTip("Click: assign to the selected wells (no selection: select its "
                          "wells) · double-click: rename · right-click: colour, "
                          "delete …")
            self.lst.addItem(it)
            if e["name"] == cur:
                self.lst.setCurrentItem(it)
        self.completer.setModel(QtCore.QStringListModel([e["name"] for e in
                                                         self.model.entries(layer)]))
        self.lbl_list.setText("" if self.model.entries(layer) else
                              f"No {LAYERS[layer].lower()} yet: select wells, type a name and "
                              "press Enter.")

    def _fill_summary(self):
        groups = self.model.groups(self.plateview.uid)
        samples = [e["name"] for e in self.model.samples
                   if any(s == e["name"] for s, _ in groups)]
        if any(s == "" for s, _ in groups):
            samples.append("")
        conds = [e["name"] for e in self.model.conditions if any(c == e["name"] for _, c in groups)]
        if any(c == "" for _, c in groups):
            conds.append("")
        t = self.tbl_sum
        t.clear()
        t.setRowCount(len(samples))
        t.setColumnCount(len(conds))
        t.setHorizontalHeaderLabels([c or "(none)" for c in conds])
        t.setVerticalHeaderLabels([s or "(none)" for s in samples])
        for i, s in enumerate(samples):
            for j, c in enumerate(conds):
                ws = groups.get((s, c), [])
                it = QtWidgets.QTableWidgetItem(str(len(ws)) if ws else "")
                it.setTextAlignment(Qt.AlignCenter)
                it.setToolTip(", ".join(ws))
                it.setData(Qt.UserRole, ws)
                t.setItem(i, j, it)
        t.resizeColumnsToContents()

    def _on_sum_click(self, r, c):
        it = self.tbl_sum.item(r, c)
        if it and it.data(Qt.UserRole):
            self.plateview.set_selection(it.data(Qt.UserRole))

    def _on_selection(self):
        sel = self.plateview.sel
        if not sel:
            self.lbl_sel.setText("no wells selected")
        else:
            ws = sorted(sel, key=well_rc)
            self.lbl_sel.setText(f"{len(sel)} well{'s' if len(sel) != 1 else ''} selected"
                                 + (f"  ({ws[0]} – {ws[-1]})" if len(sel) > 1 else
                                    f"  ({ws[0]})"))
        self.ed_name.setPlaceholderText(
            f"{LAYERS[self.layer][:-1]} name + Enter → {len(sel)} selected well"
            f"{'s' if len(sel) != 1 else ''}" if sel else
            f"Select wells, then type a {LAYERS[self.layer][:-1].lower()} name + Enter")

    def set_layer(self, layer):
        self.layer = layer if layer in LAYER_ORDER else "s"
        layer = self.layer
        for code, b in self.b_layer.items():
            b.setChecked(code == layer)
        self.box_dil.setVisible(layer == "c")
        self._fill_entries()
        self._on_selection()

    def set_view(self, view):
        self.plateview.view = view
        for b in self.view_group.buttons():
            b.setChecked(b.text().lower().startswith({"both": "all", "s": "samp",
                                                      "c": "cond", "t": "stain"}[view]))
        self.plateview.update()

    def _title_done(self):
        if self._syncing:
            return
        vals = {"title": self.ed_title.text().strip(), "date": self.ed_date.text().strip(),
                "exp_id": self.ed_id.text().strip(), "author": self.ed_author.text().strip()}
        if any(getattr(self.model, k) != v for k, v in vals.items()):
            self.model.checkpoint()
            for k, v in vals.items():
                setattr(self.model, k, v)
            if self.store is not None and vals["author"] and \
                    self.store.settings.get("author") != vals["author"]:
                self.store.settings["author"] = vals["author"]
                self.store.changed.emit()
            self.model.changed.emit()

    # ---------------------------------------------------------------- plates
    def _on_tab(self, i):
        if self._syncing or not (0 <= i < len(self.model.plates)):
            return
        self.plateview.uid = self.model.plates[i]["uid"]
        self.plateview.set_selection([], emit=False)
        self.cb_fmt.setCurrentIndex(self.cb_fmt.findData(self.model.plates[i]["fmt"]))
        self._fill_entries()
        self._fill_summary()
        self.plateview.update()
        self._on_selection()

    def _on_tab_moved(self, a, b):
        self.model.plates.insert(b, self.model.plates.pop(a))
        self.sigChanged.emit()

    def new_plate(self):
        fmt = self.cb_fmt.currentData() or 96
        items = [f"{n}-well" for n in PLATE_FORMATS]
        cur = items.index(f"{fmt}-well") if f"{fmt}-well" in items else 4
        it, ok = QtWidgets.QInputDialog.getItem(self, "New plate", "Plate format:", items, cur,
                                                False)
        if not ok:
            return
        self.model.checkpoint()
        uid = self.model.add_plate(int(it.split("-")[0]))
        self.plateview.uid = uid
        self.refresh()
        self.plateview.setFocus()

    def duplicate_plate(self):
        uid = self.current_uid()
        if uid:
            self.model.checkpoint()
            self.plateview.uid = self.model.duplicate_plate(uid)
            self.refresh()

    def delete_plate(self):
        uid = self.current_uid()
        if not uid:
            return
        p = self.model.plate(uid)
        if p["wells"] and QtWidgets.QMessageBox.question(
                self, "Delete plate", f"Delete '{p['name']}' and its layout?") != \
                QtWidgets.QMessageBox.Yes:
            return
        self.model.checkpoint()
        self.model.delete_plate(uid)
        self.refresh()

    def rename_plate(self, i=None):
        i = self.tabbar.currentIndex() if i is None or i < 0 else i
        if not (0 <= i < len(self.model.plates)):
            return
        p = self.model.plates[i]
        name, ok = QtWidgets.QInputDialog.getText(self, "Rename plate", "Name:", text=p["name"])
        if ok and name.strip():
            self.model.checkpoint()
            p["name"] = name.strip()
            self.model.changed.emit()

    def _on_format(self, *_):
        uid = self.current_uid()
        if not uid:
            return
        fmt = self.cb_fmt.currentData()
        lost = self.model.lost_by_format(uid, fmt)
        if lost and QtWidgets.QMessageBox.question(
                self, "Plate format", f"{len(lost)} filled wells do not exist on a {fmt}-well "
                "plate and will be removed. Continue?") != QtWidgets.QMessageBox.Yes:
            self.refresh()
            return
        self.model.checkpoint()
        self.model.set_format(uid, fmt)

    # ---------------------------------------------------------------- assigning
    def _targets(self):
        return list(self.plateview.sel)

    def start_typing(self, text):
        self.ed_name.setFocus()
        self.ed_name.setText(text)

    def assign_typed(self):
        name = self.ed_name.text().strip()
        wells = self._targets()
        if not wells:
            self.win.status("Select wells first (drag over the plate)", "warn")
            return
        if not name:
            return
        self.assign(name)
        self.ed_name.clear()
        self.plateview.setFocus()

    def assign(self, name, wells=None):
        wells = self._targets() if wells is None else wells
        uid = self.current_uid()
        if not wells or not uid:
            return
        self.model.checkpoint()
        self.model.assign(uid, wells, self.layer, name)
        self.win.status(f"{LAYERS[self.layer][:-1]} '{name}' → {len(wells)} well"
                        f"{'s' if len(wells) != 1 else ''}", "ok", 3000)

    def assign_index(self, i):
        ents = self.model.entries(self.layer)
        if 0 <= i < len(ents):
            self.assign(ents[i]["name"])

    def _on_entry_click(self, it):
        name = it.data(Qt.UserRole)
        if self.plateview.sel:
            self.assign(name)
        else:
            plate = self.model.plate(self.current_uid()) or {"wells": {}}
            self.plateview.set_selection([w for w, v in plate["wells"].items()
                                          if v.get(self.layer) == name])
        self.plateview.setFocus()

    def _key_action(self, what):
        uid = self.current_uid()
        sel = self._targets()
        if what == "layer":
            self.set_layer(LAYER_ORDER[(LAYER_ORDER.index(self.layer) + 1) % len(LAYER_ORDER)])
        elif what == "name":
            self.ed_name.setFocus()
            self.ed_name.selectAll()
        elif what == "clear" and sel and uid:
            self.model.checkpoint()
            self.model.assign(uid, sel, self.layer, None)
        elif what == "exclude" and sel and uid:
            plate = self.model.plate(uid)
            on = not all(plate["wells"].get(w, {}).get("x") for w in sel)
            self.model.checkpoint()
            self.model.set_excluded(uid, sel, on)
        elif what == "copy" and sel and uid:
            plate = self.model.plate(uid)
            rcs = [well_rc(w) for w in sel]
            r0, c0 = min(r for r, _ in rcs), min(c for _, c in rcs)
            self._clip = [((r - r0, c - c0), copy.deepcopy(plate["wells"].get(well_name(r, c), {})))
                          for r, c in rcs]
            self.win.status(f"{len(sel)} wells copied – click the top-left well of the "
                            "target and press Ctrl+V", "info", 5000)
        elif what == "paste" and self._clip and uid:
            plate = self.model.plate(uid)
            rows, cols = PLATE_FORMATS[plate["fmt"]]
            r0, c0 = well_rc(self.plateview.cursor) or (0, 0)
            self.model.checkpoint()
            pasted = []
            for (dr, dc), v in self._clip:
                r, c = r0 + dr, c0 + dc
                if r < rows and c < cols:
                    w = well_name(r, c)
                    if v:
                        plate["wells"][w] = copy.deepcopy(v)
                    else:
                        plate["wells"].pop(w, None)
                    pasted.append(w)
            self.model.changed.emit()
            self.plateview.set_selection(pasted)

    def undo(self):
        if self.model.undo():
            self.win.status("Undone", "ok", 2000)

    def redo(self):
        if self.model.redo():
            self.win.status("Redone", "ok", 2000)

    # ---------------------------------------------------------------- entries
    def rename_entry(self, name):
        new, ok = QtWidgets.QInputDialog.getText(self, f"Rename {LAYERS[self.layer][:-1].lower()}",
                                                 "Name:", text=name)
        if ok and new.strip() and new.strip() != name:
            self.model.checkpoint()
            self.model.rename(self.layer, name, new)

    def _entry_menu(self, pos):
        it = self.lst.itemAt(pos)
        if it is None:
            return
        name = it.data(Qt.UserRole)
        m = QtWidgets.QMenu(self)
        m.addAction("Assign to the selected wells", lambda: self.assign(name))
        m.addAction("Select its wells", lambda: self.plateview.set_selection(
            [w for w, v in (self.model.plate(self.current_uid()) or {"wells": {}})["wells"].items()
             if v.get(self.layer) == name]))
        m.addSeparator()
        m.addAction("Rename…", lambda: self.rename_entry(name))
        m.addAction("Colour…", lambda: self._recolor(name))
        m.addAction("Move up", lambda: self.model.move_entry(self.layer, name, -1))
        m.addAction("Move down", lambda: self.model.move_entry(self.layer, name, 1))
        m.addSeparator()
        m.addAction("Delete (from all wells)", lambda: self._delete_entry(name))
        m.addAction("Remove all unused entries", self._prune)
        m.exec(self.lst.mapToGlobal(pos))

    def _prune(self):
        self.model.checkpoint()
        self.model.prune_entries()
        self.model.changed.emit()

    def _recolor(self, name):
        col = QtWidgets.QColorDialog.getColor(QtGui.QColor(self.model.color(self.layer, name)),
                                              self, f"Colour of '{name}'")
        if col.isValid():
            self.model.checkpoint()
            self.model.recolor(self.layer, name, col.name())

    def _delete_entry(self, name):
        self.model.checkpoint()
        self.model.delete_entry(self.layer, name)

    # ---------------------------------------------------------------- tools
    def _scope(self):
        """Selected wells, or the whole plate."""
        uid = self.current_uid()
        plate = self.model.plate(uid)
        if plate is None:
            return uid, []
        sel = self._targets()
        if not sel:
            rows, cols = PLATE_FORMATS[plate["fmt"]]
            sel = [well_name(r, c) for r in range(rows) for c in range(cols)]
        return uid, sel

    def quick_fill(self):
        names = [ln.split("\t")[0].strip() for ln in self.ed_fill.toPlainText().splitlines()
                 if ln.strip()]
        if not names:
            self.win.status("Type the names into 'Quick fill' first (one per line)", "warn")
            return
        uid, wells = self._scope()
        if not uid:
            return
        mode = self.cb_fillmode.currentData()
        mapping = quick_fill_map(wells, names, mode, self.sp_rep.value())
        self.model.checkpoint()
        self.model.assign_map(uid, mapping, self.layer)
        self.win.status(f"{len(mapping)} wells filled with {len(set(mapping.values()))} "
                        f"{LAYERS[self.layer].lower()}", "ok", 4000)

    def dilution(self):
        base = self.ed_dil.text().strip()
        uid, wells = self._scope()
        if not uid:
            return
        mapping, names = dilution_map(wells, base, self.sp_dil_start.value(), self.sp_dil_f.value(),
                                      self.ed_dil_unit.text().strip(), self.cb_dil_dir.currentData(),
                                      self.ck_dil_ctrl.isChecked())
        if not mapping:
            return
        self.model.checkpoint()
        # one colour family: strong -> light
        base_col = QtGui.QColor(COND_COLORS[len(self.model.conditions) % len(COND_COLORS)])
        for i, nm in enumerate(names):
            if self.model.entry("c", nm) is None:
                k = i / max(1, len(names) - 1)
                col = QtGui.QColor.fromHslF(base_col.hslHueF(), 0.85, 0.40 + 0.42 * k)
                self.model.ensure("c", nm, col.name())
        self.model.assign_map(uid, mapping, "c")
        self.set_layer("c")
        self.win.status(f"Dilution series: {len(names)} steps on {len(mapping)} wells", "ok", 4000)

    # ---------------------------------------------------------------- export
    def _default_dir(self):
        return str(self.win.out_dir or Path.home())

    def _safe_title(self):
        t = self.model.title.strip() or "Plate_plan"
        return "".join(ch if ch.isalnum() or ch in "-_ " else "_" for ch in t).strip()[:60]

    def export_pdf(self, path=None):
        if not self.model.plates:
            return None
        if path is None:
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self, "Export plate plan", str(Path(self._default_dir()) / f"{self._safe_title()}.pdf"),
                "PDF (*.pdf)")
            if not path:
                return None
        write_pdf(self.model, path)
        self.win.status(f"Plate plan saved: {path}", "ok", 8000)
        return path

    def export_csv(self, path=None):
        if path is None:
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self, "Export plate plan", str(Path(self._default_dir()) / f"{self._safe_title()}.csv"),
                "CSV (*.csv)")
            if not path:
                return None
        write_csv(self.model, path)
        self.win.status(f"Plate plan saved: {path}", "ok", 8000)
        return path

    def copy_picture(self):
        uid = self.current_uid()
        if not uid:
            return None
        img = plate_image(self.model, uid)
        QtWidgets.QApplication.clipboard().setImage(img)
        self.win.status("Plate copied to the clipboard – paste it into PowerPoint / Word",
                        "ok", 5000)
        return img

    def save_template(self, path=None):
        if not self.model.plates:
            return None
        if path is None:
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self, "Save plate plan as template",
                str(Path(self._default_dir()) / f"{self._safe_title()}{PLATE_EXT}"),
                f"DOMA plate plan (*{PLATE_EXT} *.json)")
            if not path:
                return None
        Path(path).write_text(json.dumps(self.model.to_dict(), indent=1), encoding="utf-8")
        self.win.status(f"Template saved: {path}", "ok", 6000)
        return path

    def new_plan(self, ask=True):
        if ask and not self.model.is_empty() and QtWidgets.QMessageBox.question(
                self, "New plan", "Start a new, empty plan? (The current one can be brought "
                "back with Undo, or save it first with 'Save plan as…'.)") != \
                QtWidgets.QMessageBox.Yes:
            return False
        self.model.checkpoint()
        author = self.model.author or (self.store.settings.get("author", "") if self.store
                                       else "")
        self.model.from_dict({"date": date.today().isoformat(), "author": author},
                             signal=False)
        self.plateview.uid = self.model.add_plate(96)
        self.model.changed.emit()
        return True

    def open_plan(self, path=None):
        """Replaces the current plan by the one in the file."""
        if path is None:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, "Open plate plan", self._default_dir(),
                f"DOMA plate plan (*{PLATE_EXT} *.json)")
            if not path:
                return False
        try:
            d = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as e:
            self.win.status(f"Could not read the plan: {e}", "err", 0)
            return False
        if "plates" not in d and isinstance(d.get("plan"), dict):
            d = d["plan"]                       # a DOMA project file
        self.model.checkpoint()
        self.model.from_dict(d, signal=False)
        self.plateview.uid = self.model.plates[0]["uid"] if self.model.plates else None
        self.model.changed.emit()
        self.win.status(f"Plan opened: {Path(path).name}", "ok", 5000)
        return True

    def load_template(self, path=None):
        if path is None:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, "Load plate plan", self._default_dir(),
                f"DOMA plate plan (*{PLATE_EXT} *.json)")
            if not path:
                return False
        try:
            d = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as e:
            self.win.status(f"Could not read the template: {e}", "err", 0)
            return False
        tmp = PlanModel()
        tmp.from_dict(d, signal=False)
        if not tmp.plates:
            self.win.status("No plates in this file", "warn")
            return False
        self.model.checkpoint()
        for e in tmp.samples:
            self.model.ensure("s", e["name"], e.get("color"))
        for e in tmp.conditions:
            self.model.ensure("c", e["name"], e.get("color"))
        names = {p["name"] for p in self.model.plates}
        for p in tmp.plates:
            p = copy.deepcopy(p)
            p["uid"] = uuid.uuid4().hex[:10]
            while p["name"] in names:
                p["name"] += " *"
            names.add(p["name"])
            self.model.plates.append(p)
        if not self.model.title:
            self.model.title = tmp.title
        self.plateview.uid = self.model.plates[-1]["uid"]
        self.model.changed.emit()
        self.win.status(f"{len(tmp.plates)} plate(s) loaded from {Path(path).name}", "ok", 6000)
        return True


# ==========================================================================
# tools (pure functions - also used by the tests)
# ==========================================================================
def quick_fill_map(wells, names, mode="rows", rep=1):
    """{well: name}. rows / cols: one name per row / column of the selection; rep_r / rep_c:
    the names one after the other, every name in `rep` neighbouring wells."""
    if not names or not wells:
        return {}
    rcs = sorted((well_rc(w) for w in wells if well_rc(w)))
    out = {}
    if mode in ("rows", "cols"):
        keyf = (lambda rc: rc[0]) if mode == "rows" else (lambda rc: rc[1])
        groups = sorted({keyf(rc) for rc in rcs})
        for gi, g in enumerate(groups):
            if gi >= len(names):
                break
            for rc in rcs:
                if keyf(rc) == g:
                    out[well_name(*rc)] = names[gi]
        return out
    order = sorted(rcs, key=(lambda t: (t[1], t[0])) if mode == "rep_c" else (lambda t: t))
    rep = max(1, int(rep))
    for i, rc in enumerate(order):
        k = i // rep
        if k >= len(names):
            break
        out[well_name(*rc)] = names[k]
    return out


def dilution_map(wells, base, start, factor, unit="", direction="cols", control=True):
    """{well: 'base 10 µM'} - every column (or row) of the selection one concentration step
    (start, start / factor, …), the last one optionally 0 (control)."""
    rcs = sorted(well_rc(w) for w in wells if well_rc(w))
    if not rcs:
        return {}, []
    idx = 1 if direction == "cols" else 0
    steps = sorted({rc[idx] for rc in rcs})
    names = []
    for i in range(len(steps)):
        if control and i == len(steps) - 1 and len(steps) > 1:
            v = 0.0
        else:
            v = start / (factor ** i)
        txt = f"{v:.4g}"
        names.append(" ".join(x for x in (base, txt, unit) if x))
    out = {}
    for rc in rcs:
        out[well_name(*rc)] = names[steps.index(rc[idx])]
    return out, names


def write_csv(model, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Plate", "Well", "Row", "Column", "Sample", "Condition", "Staining",
                    "Excluded"])
        for p in model.plates:
            rows, cols = PLATE_FORMATS[p["fmt"]]
            for r in range(rows):
                for c in range(cols):
                    wn = well_name(r, c)
                    v = p["wells"].get(wn, {})
                    if v:
                        w.writerow([p["name"], wn, chr(65 + r), c + 1, v.get("s", ""),
                                    v.get("c", ""), v.get("t", ""),
                                    "yes" if v.get("x") else ""])


def plate_image(model, uid, width=1800):
    """The plate with its legend as a picture (white background)."""
    plate = model.plate(uid)
    rows, cols = PLATE_FORMATS[plate["fmt"]]
    h = int(width * 0.52)
    img = QtGui.QImage(width, h, QtGui.QImage.Format_RGB32)
    img.fill(QtGui.QColor(255, 255, 255))
    p = QtGui.QPainter(img)
    f = QtGui.QFont()
    f.setPixelSize(int(width * 0.018))
    f.setBold(True)
    p.setFont(f)
    p.setPen(QtGui.QColor(30, 30, 34))
    title = " · ".join(x for x in (model.title, plate["name"], f"{plate['fmt']}-well") if x)
    p.drawText(QRectF(20, 10, width - 40, width * 0.03), Qt.AlignLeft | Qt.AlignVCenter, title)
    top = width * 0.045
    render_plate(p, QRectF(10, top, width * 0.72, h - top - 10), plate, model, "both",
                 dark=False)
    render_legend(p, QRectF(width * 0.75, top + 10, width * 0.23, h - top - 20), model, uid,
                  dark=False, title_size=int(width * 0.014))
    p.end()
    return img


def write_pdf(model, path):
    """One A4 landscape page per plate (map + legend) and a page with the replicates."""
    pdf = QtGui.QPdfWriter(str(path))
    pdf.setPageSize(QtGui.QPageSize(QtGui.QPageSize.A4))
    pdf.setPageOrientation(QtGui.QPageLayout.Landscape)
    pdf.setResolution(150)
    pdf.setTitle(model.title or "Plate plan")
    pdf.setCreator("DOMA")
    p = QtGui.QPainter(pdf)
    W, H = pdf.width(), pdf.height()
    for i, plate in enumerate(model.plates):
        if i:
            pdf.newPage()
        f = QtGui.QFont()
        f.setPixelSize(int(H * 0.035))
        f.setBold(True)
        p.setFont(f)
        p.setPen(QtGui.QColor(25, 25, 30))
        p.drawText(QRectF(0, 0, W, H * 0.06), Qt.AlignLeft | Qt.AlignVCenter,
                   model.title or "Plate plan")
        f.setBold(False)
        f.setPixelSize(int(H * 0.022))
        p.setFont(f)
        p.setPen(QtGui.QColor(90, 92, 100))
        sub = " · ".join(x for x in (plate["name"], f"{plate['fmt']}-well plate",
                                          model.date or date.today().isoformat()) if x)
        p.drawText(QRectF(0, H * 0.06, W, H * 0.04), Qt.AlignLeft | Qt.AlignVCenter, sub)
        render_plate(p, QRectF(0, H * 0.12, W * 0.72, H * 0.80), plate, model, "both",
                     dark=False)
        render_legend(p, QRectF(W * 0.75, H * 0.14, W * 0.25, H * 0.80), model, plate["uid"],
                      dark=False, title_size=int(H * 0.024))
        if model.notes or plate.get("notes"):
            p.setPen(QtGui.QColor(90, 92, 100))
            p.drawText(QRectF(0, H * 0.93, W, H * 0.07), Qt.AlignLeft | Qt.TextWordWrap,
                       (plate.get("notes") or model.notes)[:400])
    # replicates
    pdf.newPage()
    f = QtGui.QFont()
    f.setPixelSize(int(H * 0.03))
    f.setBold(True)
    p.setFont(f)
    p.setPen(QtGui.QColor(25, 25, 30))
    p.drawText(QRectF(0, 0, W, H * 0.06), Qt.AlignLeft | Qt.AlignVCenter,
               "Replicates: sample · condition → wells")
    f.setBold(False)
    f.setPixelSize(int(H * 0.019))
    p.setFont(f)
    fm = QtGui.QFontMetricsF(f)
    lh = fm.height() * 1.3
    y = H * 0.08
    cols_x = [0, W * 0.22, W * 0.44, W * 0.5]
    heads = ["Sample", "Condition", "n", "Wells"]
    p.setPen(QtGui.QColor(90, 92, 100))
    for x, t in zip(cols_x, heads):
        p.drawText(QRectF(x, y, W, lh), Qt.AlignLeft | Qt.AlignVCenter, t)
    y += lh
    p.setPen(QtGui.QColor(25, 25, 30))
    for (s, c), ws in model.groups().items():
        if y + lh > H:
            pdf.newPage()
            y = 0
        vals = [s or "–", c or "–", str(len(ws)), ", ".join(ws)]
        for k, (x, t) in enumerate(zip(cols_x, vals)):
            width = (cols_x[k + 1] - x - 10) if k + 1 < len(cols_x) else W - x
            p.drawText(QRectF(x, y, width, lh), Qt.AlignLeft | Qt.AlignVCenter,
                       fm.elidedText(t, Qt.ElideRight, width))
        y += lh
    p.end()
