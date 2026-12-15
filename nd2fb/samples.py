"""Sample, condition, well and time point of every image (series).

Shared by Classify and Analyze (tables, summaries and graphs use the sample names instead of
'file / series'). Filled by hand in the 'Samples & conditions' table, from the position
names (wells such as 'A01' of a plate acquisition), from the file names (time points such
as '24h', '48hpi', 'd3') or from a plate plan of the Plan mode."""

import re
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

FIELDS = ("sample", "condition", "well", "plate", "time")

# well names: A1, A01, B-3, "Well C04", "C04_0001" ... (rows A-P, columns 1-24)
_WELL_RE = re.compile(r"(?<![A-Za-z0-9])([A-Pa-p])\s*[-_]?\s*0?(\d{1,2})(?![0-9])")
# time points in file names: 24h, 24 h, 48hpi, 2.5h, 30min, d3, day 3, 3d, t2
_TIME_RES = [
    (re.compile(r"(?<![0-9.,])(\d+(?:[.,]\d+)?)\s*(?:h|hr|hrs|hour|hours|hpi|hpt|hpf)"
                r"(?![A-Za-z])", re.I), 1.0),
    (re.compile(r"(?<![0-9.,])(\d+(?:[.,]\d+)?)\s*(?:min|mins|minutes)(?![A-Za-z])",
                re.I), 1 / 60.0),
    (re.compile(r"(?<![A-Za-z0-9])(?:d|day)\s*[-_]?\s*(\d+(?:[.,]\d+)?)(?![0-9])", re.I), 24.0),
    (re.compile(r"(?<![A-Za-z0-9.])(\d+(?:[.,]\d+)?)\s*(?:d|days|dpi)(?![A-Za-z])", re.I), 24.0),
]
_TINDEX_RE = re.compile(r"(?<![A-Za-z0-9])t\s*[-_]?\s*(\d{1,4})(?![0-9])", re.I)


def key_of(path, p):
    return f"{path}|{int(p)}"


def well_name(r, c):
    return f"{chr(65 + int(r))}{int(c) + 1:02d}"


_WELL_PREFIX_RE = re.compile(r"well[\s_-]*([A-Pa-p])\s*[-_]?\s*0?(\d{1,2})(?![0-9])", re.I)


def parse_well(text, rows=16, cols=24):
    """'A1' / 'Well B03' / 'WellC01_x' / 'C04_0001' -> 'A01' (normalized) or ''."""
    for m in list(_WELL_PREFIX_RE.finditer(str(text or ""))) + \
            list(_WELL_RE.finditer(str(text or ""))):
        r = ord(m.group(1).upper()) - 65
        c = int(m.group(2)) - 1
        if 0 <= r < rows and 0 <= c < cols:
            return well_name(r, c)
    return ""


def well_rc(well):
    """'B03' -> (1, 2); None for anything else."""
    m = re.fullmatch(r"([A-Pa-p])0?(\d{1,2})", str(well or "").strip())
    if not m:
        return None
    return ord(m.group(1).upper()) - 65, int(m.group(2)) - 1


def parse_time(text):
    """Time point in hours from a file / folder name ('24h', '48hpi', '30min', 'd3' ...),
    or None."""
    s = str(text or "")
    for rx, f in _TIME_RES:
        m = rx.search(s)
        if m:
            try:
                return round(float(m.group(1).replace(",", ".")) * f, 4)
            except ValueError:
                pass
    return None


def parse_time_index(text):
    """'t2' / 'T_03' -> 2 / 3 (a time point number without unit), or None."""
    m = _TINDEX_RE.search(str(text or ""))
    return int(m.group(1)) if m else None


def strip_time(stem):
    """File name without its time token: 'Plate1_24h_R1' -> 'Plate1_R1' (files of the same
    plate at different time points then have the same name)."""
    s = str(stem)
    for rx, _ in _TIME_RES:
        s = rx.sub("", s)
    s = _TINDEX_RE.sub("", s)
    s = re.sub(r"[_\-\s.]{2,}", "_", s).strip("_- .")
    return s or "plate"


def fmt_time(h):
    if h is None or h == "":
        return ""
    try:
        h = float(h)
    except (TypeError, ValueError):
        return str(h)
    return f"{h:g} h"


class SampleMeta:
    """key 'path|series' -> {"sample", "condition", "well", "plate", "time"} (only what was
    set; everything else falls back to the plate plan / the folder name)."""

    def __init__(self):
        self.d = {}

    def get(self, key, field, default=""):
        return self.d.get(key, {}).get(field, default)

    def entry(self, key):
        return dict(self.d.get(key, {}))

    def set(self, key, field, value):
        if isinstance(value, str):
            value = value.strip()
        e = self.d.setdefault(key, {})
        if value in (None, ""):
            e.pop(field, None)
        else:
            e[field] = value
        if not e:
            self.d.pop(key, None)

    def clear(self, keys=None, fields=FIELDS):
        for k in list(self.d if keys is None else keys):
            for f in fields:
                self.set(k, f, None)

    def to_dict(self):
        return {k: dict(v) for k, v in self.d.items() if v}

    def from_dict(self, d):
        self.d = {}
        for k, v in (d or {}).items():
            if isinstance(v, dict):
                e = {f: v[f] for f in FIELDS if v.get(f) not in (None, "")}
                if e:
                    self.d[str(k)] = e


def resolve(win, path, p):
    """Everything known about one image: sample, condition, well, plate (name), time (h).
    Order: set in the table > plate plan (via plate + well) > sample name of the file /
    folder (explorer) > folder name."""
    k = key_of(path, p)
    e = win.meta.entry(k)
    well, plate = e.get("well", ""), e.get("plate", "")
    ps = pc = ""
    plan = getattr(win, "plan", None)
    if plan is not None and well and plate:
        info = plan.well_info(plate, well)
        if info:
            ps, pc = info.get("s", ""), info.get("c", "")
    sample = e.get("sample") or ps or win.cls.path_sample(path)
    return {"sample": sample, "condition": e.get("condition") or pc, "well": well,
            "plate": plan.plate_name(plate) if (plan is not None and plate) else "",
            "plate_uid": plate, "time": e.get("time", ""),
            "explicit": bool(e.get("sample") or ps)}


def group_label(info):
    """'Sample' or 'Sample · Condition' (for summaries and graphs)."""
    s, c = info.get("sample", ""), info.get("condition", "")
    return f"{s} · {c}" if c else s


# ==========================================================================
# the table
# ==========================================================================
COLS = ["File", "Series", "Position", "T", "Sample", "Condition", "Well", "Plate", "Time (h)"]
C_SAMPLE, C_COND, C_WELL, C_PLATE, C_TIME = 4, 5, 6, 7, 8
EDIT_FIELD = {C_SAMPLE: "sample", C_COND: "condition", C_WELL: "well", C_TIME: "time"}


class _Table(QtWidgets.QTableWidget):
    """Excel-like: typing into a cell with several rows selected fills all of them,
    Ctrl+V pastes a column of names, Delete empties the selected cells."""

    def __init__(self, dlg):
        super().__init__(0, len(COLS))
        self.dlg = dlg
        self.setHorizontalHeaderLabels(COLS)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectItems)
        self.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(22)
        self.horizontalHeader().setStretchLastSection(True)
        self.setEditTriggers(QtWidgets.QAbstractItemView.DoubleClicked |
                             QtWidgets.QAbstractItemView.EditKeyPressed |
                             QtWidgets.QAbstractItemView.AnyKeyPressed)
        self.setAlternatingRowColors(True)

    def keyPressEvent(self, ev):
        if ev.matches(QtGui.QKeySequence.Paste):
            self.dlg.paste()
            return
        if ev.matches(QtGui.QKeySequence.Copy):
            self.dlg.copy()
            return
        if ev.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.state() != \
                QtWidgets.QAbstractItemView.EditingState:
            self.dlg.clear_cells()
            return
        super().keyPressEvent(ev)


class SamplesDialog(QtWidgets.QDialog):
    """Sample, condition, well and time point of every image - one row per series."""

    def __init__(self, win, keys=None):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Samples & conditions")
        self.resize(1080, 640)
        self.meta = SampleMeta()
        self.meta.from_dict(win.meta.to_dict())
        items = list(dict.fromkeys(win.all_items))
        if keys:
            sel = set(keys)
            items = [it for it in items if key_of(*it) in sel] or items
        self.items = items
        v = QtWidgets.QVBoxLayout(self)
        intro = QtWidgets.QLabel(
            "Give every image (series) a <b>sample</b> name and optionally a <b>condition</b> "
            "(treatment), its <b>well</b> and <b>time point</b>. Tables, summaries and graphs "
            "of Classify and Analyze then use these names instead of file / series. "
            "<br><b>Fast:</b> select several cells and type – the value goes into all of "
            "them (Enter). <b>Ctrl+V</b> pastes a column from Excel. Grey = automatic (from "
            "the folder name or the plate plan).")
        intro.setWordWrap(True)
        intro.setObjectName("hint")
        v.addWidget(intro)
        bar = QtWidgets.QHBoxLayout()
        self.ed_filter = QtWidgets.QLineEdit()
        self.ed_filter.setPlaceholderText("Filter (file, sample, well …)")
        self.ed_filter.setClearButtonEnabled(True)
        self.ed_filter.textChanged.connect(self._apply_filter)
        bar.addWidget(self.ed_filter, 1)
        for text, fn, tip in (
                ("Wells from position names", self.wells_from_positions,
                 "Reads the well (A01, B3 …) from the position / series names of the files "
                 "(plate acquisitions of NIS-Elements store them)"),
                ("Times from file names", self.times_from_names,
                 "Reads the time point from the file name: 24h, 48hpi, 30min, d3 …"),
                ("Link to plate plan…", self.link_plate,
                 "Takes sample and condition from a plate of the plate plan (well by well)"),
                ("Clear", self.clear_cells, "Empties the selected cells (Delete)")):
            b = QtWidgets.QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            bar.addWidget(b)
        v.addLayout(bar)
        self.table = _Table(self)
        self.table.itemChanged.connect(self._on_item)
        v.addWidget(self.table, 1)
        self.lbl_info = QtWidgets.QLabel("")
        self.lbl_info.setObjectName("hint")
        v.addWidget(self.lbl_info)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok |
                                        QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self._filling = False
        self.fill()

    # ---------------------------------------------------------------- data
    def _info(self, path, p):
        infos = self.win.ws.series_infos(path) or []
        return infos[p] if p < len(infos) else None

    def _rel(self, path):
        root = self.win.ws.root_of.get(path) if hasattr(self.win.ws, "root_of") else None
        try:
            return str(Path(path).relative_to(root)) if root else Path(path).name
        except ValueError:
            return Path(path).name

    def _resolved(self, path, p):
        real = self.win.meta
        self.win.meta = self.meta
        try:
            return resolve(self.win, path, p)
        finally:
            self.win.meta = real

    def fill(self):
        self._filling = True
        t = self.table
        t.setRowCount(len(self.items))
        grey = QtGui.QColor(130, 135, 145)
        for r, (path, p) in enumerate(self.items):
            k = key_of(path, p)
            info = self._info(path, p)
            res = self._resolved(path, p)
            vals = [self._rel(path), str(p + 1), info.label if info else "",
                    str(info.n_t) if info and info.n_t > 1 else ""]
            for c, val in enumerate(vals):
                it = QtWidgets.QTableWidgetItem(val)
                it.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                it.setData(Qt.UserRole, k)
                t.setItem(r, c, it)
            for c, field in EDIT_FIELD.items():
                own = self.meta.get(k, field)
                if field == "time":
                    own = "" if own in ("", None) else f"{float(own):g}"
                shown = own
                auto = False
                if not own and field == "sample":
                    shown, auto = res["sample"], True
                elif not own and field == "condition" and res["condition"]:
                    shown, auto = res["condition"], True
                it = QtWidgets.QTableWidgetItem(str(shown))
                it.setData(Qt.UserRole, k)
                if auto:
                    it.setForeground(grey)
                    f = it.font()
                    f.setItalic(True)
                    it.setFont(f)
                t.setItem(r, c, it)
            it = QtWidgets.QTableWidgetItem(res["plate"])
            it.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
            t.setItem(r, C_PLATE, it)
        t.resizeColumnsToContents()
        for c in range(t.columnCount()):
            t.setColumnWidth(c, min(max(t.columnWidth(c), 60), 320))
        self._filling = False
        self._apply_filter()
        self._update_info()

    def _update_info(self):
        n = len(self.items)
        named = sum(1 for path, p in self.items if self.meta.get(key_of(path, p), "sample")
                    or self._resolved(path, p)["explicit"])
        groups = {group_label(self._resolved(path, p)) for path, p in self.items}
        self.lbl_info.setText(f"{n} images · {named} with an own sample name · "
                              f"{len(groups)} groups (sample · condition)")

    def _apply_filter(self):
        f = self.ed_filter.text().strip().lower()
        for r in range(self.table.rowCount()):
            text = " ".join(self.table.item(r, c).text().lower()
                            for c in range(self.table.columnCount()) if self.table.item(r, c))
            self.table.setRowHidden(r, bool(f) and f not in text)

    def _rows_selected(self, col=None):
        rows = sorted({ix.row() for ix in self.table.selectedIndexes()
                       if col is None or ix.column() == col})
        return [r for r in rows if not self.table.isRowHidden(r)]

    def _set(self, row, col, value):
        k = self.table.item(row, 0).data(Qt.UserRole)
        field = EDIT_FIELD.get(col)
        if field is None:
            return
        value = str(value or "").strip()
        if field == "well" and value:
            value = parse_well(value) or value.upper()
        if field == "time" and value:
            try:
                value = float(value.replace(",", ".").rstrip("hH "))
            except ValueError:
                value = parse_time(value)
        self.meta.set(k, field, value)

    def _on_item(self, it):
        if self._filling:
            return
        col = it.column()
        if col not in EDIT_FIELD:
            return
        rows = self._rows_selected(col)
        if it.row() not in rows:
            rows = [it.row()]
        for r in rows:
            self._set(r, col, it.text())
        QtCore.QTimer.singleShot(0, self.fill)

    # ---------------------------------------------------------------- editing helpers
    def paste(self):
        text = QtWidgets.QApplication.clipboard().text()
        if not text.strip():
            return
        lines = [ln.split("\t") for ln in text.rstrip("\n").split("\n")]
        cur = self.table.currentIndex()
        if not cur.isValid():
            return
        rows = [r for r in range(cur.row(), self.table.rowCount()) if not self.table.isRowHidden(r)]
        sel = self._rows_selected()
        if len(lines) == 1 and len(sel) > 1:      # one value -> all selected rows
            rows, lines = sel, lines * len(sel)
        for r, parts in zip(rows, lines):
            for j, val in enumerate(parts):
                col = cur.column() + j
                if col in EDIT_FIELD:
                    self._set(r, col, val)
        self.fill()

    def copy(self):
        ixs = sorted(self.table.selectedIndexes(), key=lambda i: (i.row(), i.column()))
        if not ixs:
            return
        rows = {}
        for ix in ixs:
            rows.setdefault(ix.row(), []).append(self.table.item(ix.row(), ix.column()).text())
        QtWidgets.QApplication.clipboard().setText("\n".join("\t".join(v) for v in rows.values()))

    def clear_cells(self):
        for ix in self.table.selectedIndexes():
            if ix.column() in EDIT_FIELD:
                self._set(ix.row(), ix.column(), "")
        self.fill()

    def _target_rows(self):
        sel = self._rows_selected()
        return sel if len(sel) > 1 else [r for r in range(self.table.rowCount())
                                         if not self.table.isRowHidden(r)]

    def wells_from_positions(self):
        n = 0
        for r in self._target_rows():
            path, p = self.items[r]
            info = self._info(path, p)
            w = parse_well(info.label if info else "") or parse_well(Path(path).stem)
            if w:
                self.meta.set(key_of(path, p), "well", w)
                n += 1
        self.fill()
        self.lbl_info.setText(f"Wells found for {n} images" if n else
                              "No well names (A01, B3 …) found in the position or file names "
                              "– use 'Link to plate plan…' with 'in order' instead")

    def times_from_names(self):
        n = 0
        for r in self._target_rows():
            path, p = self.items[r]
            h = parse_time(Path(path).stem)
            if h is None:
                h = parse_time(Path(path).parent.name)
            if h is not None:
                self.meta.set(key_of(path, p), "time", h)
                n += 1
        self.fill()
        self.lbl_info.setText(f"Time points found for {n} images" if n else
                              "No time point (24h, 48hpi, 30min, d3 …) in the file names")

    def link_plate(self):
        plan = getattr(self.win, "plan", None)
        if plan is None or not plan.plates:
            QtWidgets.QMessageBox.information(
                self, "Link to plate plan", "The plate plan has no plate yet. Open "
                "Plates & Slides (toolbar: Plates) and lay out the plate first.")
            return
        d = LinkPlateDialog(self, plan)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return
        uid, how, order, per_file = d.values()
        rows = self._target_rows()
        plate = plan.plate(uid)
        n = link_items_to_plate(self.meta, [self.items[r] for r in rows], self._info, plan,
                                uid, how, order, per_file)
        self.fill()
        self.lbl_info.setText(f"{n} images linked to '{plate['name']}'" +
                              ("" if n else " – no matching wells"))

    def accept(self):
        self.win.meta.from_dict(self.meta.to_dict())
        super().accept()


def link_items_to_plate(meta, items, info_fn, plan, uid, how, order, per_file,
                        take_names=False):
    """Links images to the wells of a plate of the plate plan (sample and condition then come
    from the plate). how: "names" (well name in the position / file name) or "order"
    (series 1, 2 … -> the planned wells). take_names: names typed for these images are
    removed, so the plate's names are used. Returns the number of linked images."""
    used = plan.used_wells(uid, order)
    n, counters = 0, {}
    for path, p in items:
        k = key_of(path, p)
        if how == "names":
            info = info_fn(path, p)
            w = meta.get(k, "well") or parse_well(info.label if info else "") or \
                parse_well(Path(path).stem)
        else:
            grp = path if per_file else ""
            i = counters.get(grp, 0)
            counters[grp] = i + 1
            w = used[i] if i < len(used) else ""
        if w:
            meta.set(k, "well", w)
            meta.set(k, "plate", uid)
            if take_names:
                meta.set(k, "sample", None)
                meta.set(k, "condition", None)
            n += 1
    return n


class LinkPlateDialog(QtWidgets.QDialog):
    def __init__(self, parent, plan):
        super().__init__(parent)
        self.setWindowTitle("Link to plate plan")
        self.plan = plan
        f = QtWidgets.QFormLayout(self)
        self.cb_plate = QtWidgets.QComboBox()
        for p in plan.plates:
            self.cb_plate.addItem(f"{p['name']}  ({p['fmt']} wells)", p["uid"])
        f.addRow("Plate", self.cb_plate)
        self.rb_names = QtWidgets.QRadioButton("By well name (A01 …) in the position / file names")
        self.rb_order = QtWidgets.QRadioButton("In order: series 1, 2, 3 … → the planned wells")
        self.rb_names.setChecked(True)
        f.addRow(self.rb_names)
        f.addRow(self.rb_order)
        self.cb_order = QtWidgets.QComboBox()
        self.cb_order.addItem("row by row (A01, A02 … A12, B01 …)", "rows")
        self.cb_order.addItem("column by column (A01, B01 … H01, A02 …)", "cols")
        self.cb_order.addItem("serpentine rows (A01 … A12, B12 … B01)", "snake")
        f.addRow("Order", self.cb_order)
        self.ck_file = QtWidgets.QCheckBox("Start again for every file (one file = the whole "
                                           "plate, e.g. one per time point)")
        self.ck_file.setChecked(True)
        f.addRow(self.ck_file)
        for w in (self.cb_order, self.ck_file):
            w.setEnabled(False)
        self.rb_order.toggled.connect(lambda on: [w.setEnabled(on) for w in (self.cb_order,
                                                                             self.ck_file)])
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok |
                                        QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def values(self):
        return (self.cb_plate.currentData(), "names" if self.rb_names.isChecked() else "order",
                self.cb_order.currentData(), self.ck_file.isChecked())
