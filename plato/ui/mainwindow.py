"""PLATO main window."""
from __future__ import annotations

import contextlib
import json
import os
import re
import traceback
from pathlib import Path

import numpy as np
import pandas as pd
from PySide6 import QtCore, QtGui, QtWidgets

from .. import qsettings

from .. import APP_FULL_NAME, APP_NAME, APP_VERSION, PROJECT_EXT
from ..export import export_excel
from ..incell import read_incell, row_label, well_id
from ..model import PALETTE, STAT_LEVELS, UNASSIGNED, Project, timepoint_from_name
from ..stats import DEFAULT_DESC, DESC_COLUMNS
from .dialogs import DatasetDialog, FilterDialog, ImportDialog
from .plate import PlateWidget
from .statspanel import StatsPanel
from .tables import DataTable, frame_to_tsv

Qt = QtCore.Qt
DATA_FILTER = "IN Cell exports (*.xls *.xlsx *.XLS *.csv *.txt);;All files (*)"
MAX_RECENT = 8


def color_icon(color, size=12, star=False):
    pm = QtGui.QPixmap(size + (10 if star else 0), size)
    pm.fill(Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setBrush(QtGui.QColor(color))
    p.setPen(QtGui.QPen(QtGui.QColor(color).darker(130), 1))
    p.drawEllipse(1, 1, size - 2, size - 2)
    p.end()
    return QtGui.QIcon(pm)


def section(title, widget=None):
    gb = QtWidgets.QGroupBox(title)
    v = QtWidgets.QVBoxLayout(gb)
    v.setSpacing(6)
    if widget:
        v.addWidget(widget)
    return gb, v


# =============================================================================== project panel
class ProjectPanel(QtWidgets.QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.setObjectName("central")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 8)
        # workflow steps (navigation)
        gb, v = section("Workflow")
        self.nav = QtWidgets.QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFocusPolicy(Qt.NoFocus)
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setWhatsThis("<b>Workflow</b><br>At the top the three steps you go through in "
                              "order: ① import data, ② assign samples on the plate, ③ set the output "
                              "and copy / save it. Below, under <i>Advanced</i>, the "
                              "detailed views (single values, statistics, graphs …).")
        v.addWidget(self.nav)
        lay.addWidget(gb)
        # data sets (kept for compatibility, shown on the import page instead)
        gb, v = section("Data sets (plates / replicates)")
        self.ds_list = QtWidgets.QListWidget()
        self.ds_list.setToolTip("Tick = included in all results. Double-click for properties.")
        self.ds_list.setDragDropMode(QtWidgets.QAbstractItemView.InternalMove)
        self.ds_list.itemChanged.connect(self._ds_checked)
        self.ds_list.itemDoubleClicked.connect(lambda it: self.main.dataset_properties(it.data(Qt.UserRole)))
        self.ds_list.currentItemChanged.connect(self._ds_current)
        self.ds_list.model().rowsMoved.connect(self._ds_moved)
        v.addWidget(self.ds_list)
        h = QtWidgets.QHBoxLayout()
        for txt, tip, fn in (("+ Import", "Import IN Cell export(s)", main.import_files),
                             ("Properties", "Name, divisor, fields per well …",
                              lambda: self.main.dataset_properties(self.current_ds())),
                             ("Remove", "Remove data set from project", self._remove_ds)):
            b = QtWidgets.QPushButton(txt)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            h.addWidget(b)
        v.addLayout(h)
        lay.addWidget(gb)
        gb.setVisible(False)
        # samples
        gb, v = section("Samples")
        gb.setWhatsThis("<b>Samples</b><br>All sample names you assigned on the plate. "
                        "Tick = appears in the results. Drag = order in all tables. Double-click = "
                        "rename. <b>★ Control</b> = control for '% of control'. <b>Colour</b> = colour in "
                        "the plate view and graphs.")
        self.g_list = QtWidgets.QListWidget()
        self.g_list.setToolTip("Tick = shown in results and graphs. Drag to reorder. Double-click to rename.\n"
                               "★ = control (for '% of control' and 'vs. control' tests).")
        self.g_list.setDragDropMode(QtWidgets.QAbstractItemView.InternalMove)
        self.g_list.setEditTriggers(QtWidgets.QAbstractItemView.DoubleClicked |
                                    QtWidgets.QAbstractItemView.EditKeyPressed)
        self.g_list.itemChanged.connect(self._g_changed)
        self.g_list.model().rowsMoved.connect(self._g_moved)
        v.addWidget(self.g_list, 1)
        grid = QtWidgets.QGridLayout()
        btns = [("+ New", self._new_group, "New sample"), ("Colour…", self._color, "Change colour"),
                ("★ Control", self._control, "Set as control"), ("Remove", self._remove_group, "Remove sample"),
                ("▲", lambda: self._move(-1), "Move up"), ("▼", lambda: self._move(1), "Move down")]
        for i, (t, fn, tip) in enumerate(btns):
            b = QtWidgets.QPushButton(t)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            grid.addWidget(b, i // 3, i % 3)
        v.addLayout(grid)
        lay.addWidget(gb, 1)
        self._busy = False

    # ---------------------------------------------------------------- data sets
    def current_ds(self):
        it = self.ds_list.currentItem()
        return it.data(Qt.UserRole) if it else None

    def refresh(self):
        self._busy = True
        p = self.main.project
        cur = self.current_ds()
        self.ds_list.clear()
        for d in p.datasets:
            n = int(d.objects_raw["_n"].sum())
            tp = f"  ·  {d.timepoint}" if d.timepoint and d.timepoint not in d.name else ""
            it = QtWidgets.QListWidgetItem(f"{d.name}{tp}   ·  {n:,} objects")
            it.setData(Qt.UserRole, d.name)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsDragEnabled)
            it.setCheckState(Qt.Checked if d.include else Qt.Unchecked)
            it.setToolTip(d.source)
            self.ds_list.addItem(it)
            if d.name == cur:
                self.ds_list.setCurrentItem(it)
        if self.ds_list.currentItem() is None and self.ds_list.count():
            self.ds_list.setCurrentRow(0)
        curg = self.g_list.currentItem().data(Qt.UserRole) if self.g_list.currentItem() else None
        self.g_list.clear()
        used = {}
        for d in p.datasets:
            for w, g in d.layout.items():
                used[g] = used.get(g, 0) + 1
        for g in p.groups:
            star = "  ★" if g.name == p.control else ""
            it = QtWidgets.QListWidgetItem(color_icon(g.color), g.name)
            it.setData(Qt.UserRole, g.name)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEditable | Qt.ItemIsDragEnabled)
            it.setCheckState(Qt.Checked if g.include else Qt.Unchecked)
            it.setToolTip(f"{used.get(g.name, 0)} wells" + ("  (control)" if star else ""))
            if star:
                f = it.font()
                f.setBold(True)
                it.setFont(f)
                it.setText(g.name + star)
            self.g_list.addItem(it)
            if g.name == curg:
                self.g_list.setCurrentItem(it)
        self._busy = False

    def _ds_checked(self, it):
        if self._busy:
            return
        d = self.main.project.dataset(it.data(Qt.UserRole))
        if d and d.include != (it.checkState() == Qt.Checked):
            with self.main.edit():
                d.include = it.checkState() == Qt.Checked

    def _ds_current(self, cur, prev):
        if self._busy or cur is None:
            return
        self.main.layout_tab.set_dataset(cur.data(Qt.UserRole))

    def _ds_moved(self, *a):
        order = [self.ds_list.item(i).data(Qt.UserRole) for i in range(self.ds_list.count())]
        with self.main.edit():
            p = self.main.project
            p.datasets.sort(key=lambda d: order.index(d.name) if d.name in order else 999)

    def _remove_ds(self):
        name = self.current_ds()
        if not name:
            return
        if QtWidgets.QMessageBox.question(self, "Remove data set", f"Remove '{name}' from the project?\n"
                                          "(The original file is not touched; Undo is possible.)") != \
                QtWidgets.QMessageBox.Yes:
            return
        with self.main.edit():
            p = self.main.project
            p.datasets = [d for d in p.datasets if d.name != name]

    # ---------------------------------------------------------------- groups
    def current_group(self):
        it = self.g_list.currentItem()
        return it.data(Qt.UserRole) if it else None

    def _g_changed(self, it):
        if self._busy:
            return
        p = self.main.project
        old = it.data(Qt.UserRole)
        g = p.group(old)
        if g is None:
            return
        new = it.text().replace("★", "").strip()
        inc = it.checkState() == Qt.Checked
        if new != old:
            if p.group(new):
                QtWidgets.QMessageBox.warning(self, "Rename", f"A sample called '{new}' already exists.")
                self.refresh()
                return
            with self.main.edit():
                p.rename_group(old, new)
        elif g.include != inc:
            with self.main.edit():
                g.include = inc

    def _g_moved(self, *a):
        order = [self.g_list.item(i).data(Qt.UserRole) for i in range(self.g_list.count())]
        with self.main.edit():
            p = self.main.project
            p.groups.sort(key=lambda g: order.index(g.name) if g.name in order else 999)

    def _new_group(self):
        name, ok = QtWidgets.QInputDialog.getText(self, "New sample", "Name:")
        if ok and name.strip():
            with self.main.edit():
                self.main.project.ensure_group(name.strip())
            self.main.layout_tab.sample.setCurrentText(name.strip())

    def _color(self):
        g = self.main.project.group(self.current_group() or "")
        if not g:
            return
        c = QtWidgets.QColorDialog.getColor(QtGui.QColor(g.color), self, f"Colour of {g.name}")
        if c.isValid():
            with self.main.edit():
                g.color = c.name()

    def _control(self):
        name = self.current_group()
        if not name:
            return
        with self.main.edit():
            p = self.main.project
            p.control = None if p.control == name else name

    def _remove_group(self):
        name = self.current_group()
        if not name:
            return
        with self.main.edit():
            self.main.project.remove_group(name)

    def _move(self, d):
        name = self.current_group()
        p = self.main.project
        names = [g.name for g in p.groups]
        if name not in names:
            return
        i = names.index(name)
        j = i + d
        if 0 <= j < len(names):
            with self.main.edit():
                p.groups[i], p.groups[j] = p.groups[j], p.groups[i]


# =============================================================================== plate layout tab
class LayoutTab(QtWidgets.QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.ds_name = None
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        left = QtWidgets.QWidget()
        lv = QtWidgets.QVBoxLayout(left)
        lv.setContentsMargins(14, 10, 14, 10)
        top = QtWidgets.QHBoxLayout()
        self.ds = QtWidgets.QComboBox()
        self.ds.setMinimumWidth(160)
        self.ds.currentIndexChanged.connect(lambda: self.set_dataset(self.ds.currentData(), from_combo=True))
        self.colorby = QtWidgets.QComboBox()
        self.colorby.addItems(["Sample", "Objects", "Objects / field", "Median", "Mean"])
        self.colorby.currentIndexChanged.connect(self.refresh)
        self.labels = QtWidgets.QComboBox()
        self.labels.addItems(["No labels", "Sample", "Objects", "Median"])
        self.labels.setCurrentIndex(2)
        self.labels.currentIndexChanged.connect(self.refresh)
        for lab, w in (("Data set", self.ds), ("Colour", self.colorby), ("Label", self.labels)):
            top.addWidget(QtWidgets.QLabel(lab, objectName="hint"))
            top.addWidget(w)
        top.addStretch(1)
        self.hover = QtWidgets.QLabel("", objectName="hint")
        top.addWidget(self.hover)
        lv.addLayout(top)
        self.plate = PlateWidget()
        self.plate.selectionChanged.connect(self._sel_changed)
        self.plate.contextRequested.connect(self._context)
        self.plate.wellHovered.connect(self._hovered)
        self.plate.wellDoubleClicked.connect(self._dbl)
        lv.addWidget(self.plate, 1)
        hint = QtWidgets.QLabel("Drag to select wells · Ctrl/Shift = add · click a row letter or column number "
                                "for the whole row/column · right-click for options · Esc clears",
                                objectName="hint")
        lv.addWidget(hint)
        lay.addWidget(left, 1)
        # right panel
        right = QtWidgets.QWidget()
        right.setObjectName("central")
        rv = QtWidgets.QVBoxLayout(right)
        rv.setContentsMargins(10, 8, 10, 8)
        gb, v = section("Assign selected wells")
        self.sel_info = QtWidgets.QLabel("No wells selected", objectName="hint")
        self.sel_info.setWordWrap(True)
        v.addWidget(self.sel_info)
        self.sample = QtWidgets.QComboBox()
        self.sample.setEditable(True)
        self.sample.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        self.sample.lineEdit().setPlaceholderText("Sample name, e.g. WT")
        self.sample.lineEdit().returnPressed.connect(self.assign)
        v.addWidget(self.sample)
        h = QtWidgets.QHBoxLayout()
        b = QtWidgets.QPushButton("Assign", objectName="primary")
        b.setToolTip("Assign the selected wells to this sample (Enter)")
        b.clicked.connect(self.assign)
        h.addWidget(b)
        b = QtWidgets.QPushButton("Unassign")
        b.clicked.connect(lambda: self._assign(""))
        h.addWidget(b)
        v.addLayout(h)
        h = QtWidgets.QHBoxLayout()
        b = QtWidgets.QPushButton("Exclude")
        b.setToolTip("Exclude the selected wells from all results (e.g. bad staining, focus problems)")
        b.clicked.connect(lambda: self._exclude(True))
        h.addWidget(b)
        b = QtWidgets.QPushButton("Include")
        b.clicked.connect(lambda: self._exclude(False))
        h.addWidget(b)
        v.addLayout(h)
        rv.addWidget(gb)

        gb, v = section("Quick layout")
        v.addWidget(QtWidgets.QLabel("Sample names, one per line (or comma separated):", objectName="hint"))
        self.quick = QtWidgets.QPlainTextEdit()
        self.quick.setPlaceholderText("DC-WT\nVAP-DKO\nVD+16\n…")
        self.quick.setMaximumHeight(110)
        v.addWidget(self.quick)
        fl = QtWidgets.QFormLayout()
        self.q_dir = QtWidgets.QComboBox()
        self.q_dir.addItems(["Rows (A, B, C …)", "Columns (1, 2, 3 …)"])
        self.q_n = QtWidgets.QSpinBox(minimum=1, maximum=48, value=1)
        self.q_n.setToolTip("How many rows/columns each sample occupies")
        self.q_start = QtWidgets.QSpinBox(minimum=1, maximum=48, value=1)
        self.q_start.setToolTip("First row (1 = A) or column to fill")
        fl.addRow("Each sample", self.q_dir)
        fl.addRow("Rows/cols each", self.q_n)
        fl.addRow("Start at", self.q_start)
        v.addLayout(fl)
        b = QtWidgets.QPushButton("Apply to plate")
        b.clicked.connect(self.quick_layout)
        v.addWidget(b)
        rv.addWidget(gb)

        gb, v = section("Layout")
        for txt, fn, tip in (("Copy layout to all data sets", self.copy_to_all,
                              "Use this plate map for every other data set (same plate design)"),
                             ("Save layout template…", self.save_template, "Save plate map as .json"),
                             ("Load layout template…", self.load_template, "Load a saved plate map"),
                             ("Clear layout", self.clear_layout, "Unassign all wells of this data set")):
            b = QtWidgets.QPushButton(txt)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            v.addWidget(b)
        rv.addWidget(gb)
        rv.addStretch(1)
        for cb in right.findChildren(QtWidgets.QComboBox):
            cb.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(8)
        for lb in right.findChildren(QtWidgets.QLabel):
            lb.setWordWrap(True)
        sc = QtWidgets.QScrollArea()
        sc.setWidget(right)
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setFixedWidth(310)
        lay.addWidget(sc)

    def dataset(self):
        return self.main.project.dataset(self.ds_name) if self.ds_name else None

    def set_dataset(self, name, from_combo=False):
        if not name or name == self.ds_name:
            return
        self.ds_name = name
        self.plate.selected = set()
        if not from_combo:
            i = self.ds.findData(name)
            if i >= 0:
                self.ds.blockSignals(True)
                self.ds.setCurrentIndex(i)
                self.ds.blockSignals(False)
        self.refresh()

    def refresh(self):
        p = self.main.project
        self.ds.blockSignals(True)
        self.ds.clear()
        for d in p.datasets:
            self.ds.addItem(d.name, d.name)
        if self.ds_name not in [d.name for d in p.datasets]:
            self.ds_name = p.datasets[0].name if p.datasets else None
        i = self.ds.findData(self.ds_name)
        self.ds.setCurrentIndex(max(i, 0))
        self.ds.blockSignals(False)
        cur = self.sample.currentText()
        self.sample.blockSignals(True)
        self.sample.clear()
        for g in p.groups:
            self.sample.addItem(color_icon(g.color), g.name)
        self.sample.setCurrentText(cur)
        self.sample.blockSignals(False)
        d = self.dataset()
        pl = self.plate
        if d is None:
            pl.rows, pl.cols, pl.imaged, pl.colors, pl.labels = 8, 12, set(), {}, {}
            pl.excluded, pl.legend, pl.heat, pl.tooltips = set(), [], None, {}
            pl.update()
            return
        pl.rows, pl.cols = d.rows, d.cols
        pl.imaged = set(d.imaged_wells)
        pl.excluded = set(d.excluded_wells)
        ws = self.main.well_stats().get(d.name, {})
        mode = self.colorby.currentText()
        if mode == "Sample":
            pl.colors = {w: p.color(g) for w, g in d.layout.items()}
            pl.heat = None
            used = []
            for g in p.groups:
                if g.name in set(d.layout.values()):
                    used.append((g.color, g.name + (" ★" if g.name == p.control else "")))
            pl.legend = used
        else:
            key = {"Objects": "Objects", "Objects / field": "Objects / field", "Median": "Median", "Mean": "Mean"}[mode]
            vals = {w: r.get(key, np.nan) for w, r in ws.items() if w not in d.excluded_wells}
            lab = key if key.startswith("Objects") else f"{key} {p.measure_label(self.main.current_measure())}"
            pl.heat_colors(vals, "viridis", lab)
            pl.legend = []
        lm = self.labels.currentText()
        if lm == "Sample":
            pl.labels = {w: _short(g) for w, g in d.layout.items()}
        elif lm == "Objects":
            pl.labels = {w: f"{int(r['Objects'])}" for w, r in ws.items()}
        elif lm == "Median":
            from .tables import fmt
            pl.labels = {w: fmt(round(r["Median"], 1)) for w, r in ws.items() if np.isfinite(r.get("Median", np.nan))}
        else:
            pl.labels = {}
        tips = {}
        from .tables import fmt
        for w in pl.all_wells():
            r = ws.get(w, {})
            g = d.layout.get(w, "–")
            t = f"<b>{w}</b> · {g}"
            if w in d.excluded_wells:
                t += " · <span style='color:#ff8a80'>excluded</span>"
            if w not in d.imaged_wells:
                t += "<br>not imaged"
            elif r:
                t += f"<br>{int(r['Objects'])} objects ({fmt(r['Objects / field'])} / field)"
                if np.isfinite(r.get("Median", np.nan)):
                    t += f"<br>Median {fmt(r['Median'])} · Mean {fmt(r['Mean'])}"
            tips[w] = t
        pl.tooltips = tips
        pl.update()
        self._sel_changed()

    def _hovered(self, w):
        d = self.dataset()
        if d:
            self.hover.setText(f"{w}  ·  {d.layout.get(w, 'unassigned')}")

    def _dbl(self, w):
        d = self.dataset()
        if d:
            self.main.show_objects(d.name, w)

    def _sel_changed(self):
        sel = sorted(self.plate.selected, key=lambda w: (len(w), w))
        d = self.dataset()
        if not sel or d is None:
            self.sel_info.setText("No wells selected")
            return
        ws = self.main.well_stats().get(d.name, {})
        n = sum(ws.get(w, {}).get("Objects", 0) for w in sel)
        groups = sorted({d.layout.get(w, "–") for w in sel})
        txt = f"<b>{len(sel)} wells</b> · {int(n):,} objects"
        txt += f"<br>{', '.join(groups[:4])}{' …' if len(groups) > 4 else ''}"
        self.sel_info.setText(txt)
        if len(groups) == 1 and groups[0] != "–":
            self.sample.setCurrentText(groups[0])

    def _context(self, gpos):
        d = self.dataset()
        if not d or not self.plate.selected:
            return
        m = QtWidgets.QMenu(self)
        sub = m.addMenu("Assign to sample")
        for g in self.main.project.groups:
            sub.addAction(color_icon(g.color), g.name, lambda g=g.name: self._assign(g))
        sub.addSeparator()
        sub.addAction("New sample…", self._assign_new)
        m.addAction("Unassign", lambda: self._assign(""))
        m.addSeparator()
        m.addAction("Exclude wells", lambda: self._exclude(True))
        m.addAction("Include wells", lambda: self._exclude(False))
        m.addSeparator()
        m.addAction("Show objects of these wells", lambda: self.main.show_objects(d.name, sorted(self.plate.selected)))
        m.exec(gpos)

    def _assign_new(self):
        name, ok = QtWidgets.QInputDialog.getText(self, "New sample", "Name:")
        if ok and name.strip():
            self._assign(name.strip())

    def assign(self):
        name = self.sample.currentText().strip()
        if not name:
            self.sample.setFocus()
            return
        self._assign(name)

    def _assign(self, name):
        d = self.dataset()
        if not d or not self.plate.selected:
            self.main.status("Select wells on the plate first.")
            return
        with self.main.edit():
            self.main.project.assign(d, self.plate.selected, name)
            if not name:
                self.main.project.cleanup_groups()
        self.main.status(f"{len(self.plate.selected)} wells → {name or 'unassigned'}")

    def _exclude(self, flag):
        d = self.dataset()
        if not d or not self.plate.selected:
            return
        with self.main.edit():
            if flag:
                d.excluded_wells |= self.plate.selected
            else:
                d.excluded_wells -= self.plate.selected

    def quick_layout(self):
        d = self.dataset()
        if not d:
            return
        names = [x.strip() for x in re.split(r"[\n,;\t]+", self.quick.toPlainText()) if x.strip()]
        if not names:
            self.main.status("Enter sample names first.")
            return
        rows = self.q_dir.currentIndex() == 0
        n, start = self.q_n.value(), self.q_start.value() - 1
        with self.main.edit():
            p = self.main.project
            for i, nm in enumerate(names):
                lines = range(start + i * n, start + (i + 1) * n)
                if rows:
                    wells = [well_id(r, c) for r in lines if r < d.rows for c in range(1, d.cols + 1)]
                else:
                    wells = [well_id(r, c + 1) for c in lines if c < d.cols for r in range(d.rows)]
                wells = [w for w in wells if w in set(d.imaged_wells)] or wells
                p.assign(d, wells, nm)
        self.main.status(f"Layout applied: {len(names)} samples.")

    def copy_to_all(self):
        d = self.dataset()
        if not d:
            return
        with self.main.edit():
            p = self.main.project
            t = p.layout_template(d)
            for o in p.datasets:
                if o is not d:
                    p.apply_template(o, t)
        self.main.status("Layout copied to all data sets.")

    def save_template(self):
        d = self.dataset()
        if not d:
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save layout template",
                                                        str(self.main.last_dir() / "plate_layout.json"),
                                                        "Layout template (*.json)")
        if path:
            Path(path).write_text(json.dumps(self.main.project.layout_template(d), indent=1), encoding="utf-8")
            self.main.remember_dir(path)

    def load_template(self):
        d = self.dataset()
        if not d:
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Load layout template", str(self.main.last_dir()),
                                                        "Layout template (*.json)")
        if not path:
            return
        t = json.loads(Path(path).read_text(encoding="utf-8"))
        with self.main.edit():
            self.main.project.apply_template(d, t)

    def clear_layout(self):
        d = self.dataset()
        if d:
            with self.main.edit():
                d.layout = {}
                d.excluded_wells = set()
                self.main.project.cleanup_groups()


def _short(name, n=6):
    return name if len(name) <= n else name[:n - 1] + "…"


# =============================================================================== data / summary / replicate tabs
class ObjectsTab(QtWidgets.QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        bar = QtWidgets.QHBoxLayout()
        self.ds = QtWidgets.QComboBox()
        self.grp = QtWidgets.QComboBox()
        self.well = QtWidgets.QLineEdit(placeholderText="Wells, e.g. A01, B03-B06")
        self.well.setMaximumWidth(200)
        self.all = QtWidgets.QCheckBox("Include filtered / excluded objects")
        for lab, w in (("Data set", self.ds), ("Sample", self.grp), ("Wells", self.well)):
            bar.addWidget(QtWidgets.QLabel(lab, objectName="hint"))
            bar.addWidget(w)
        bar.addWidget(self.all)
        bar.addStretch(1)
        lay.addLayout(bar)
        self.table = DataTable(title="Single measurements")
        lay.addWidget(self.table, 1)
        self.ds.currentIndexChanged.connect(self.refresh)
        self.grp.currentIndexChanged.connect(self.refresh)
        self.well.editingFinished.connect(self.refresh)
        self.all.toggled.connect(self.refresh)

    def _combos(self):
        p = self.main.project
        for combo, items in ((self.ds, [d.name for d in p.datasets]), (self.grp, [g.name for g in p.groups] + ["(unassigned)"])):
            cur = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("All")
            combo.addItems(items)
            i = combo.findText(cur)
            combo.setCurrentIndex(max(i, 0))
            combo.blockSignals(False)

    def refresh(self):
        self._combos()
        p = self.main.project
        df = p.objects(include_filtered=self.all.isChecked())
        if self.ds.currentText() != "All":
            df = df[df["Data set"] == self.ds.currentText()]
        g = self.grp.currentText()
        if g == "(unassigned)":
            df = df[df["Group"] == UNASSIGNED]
        elif g != "All":
            df = df[df["Group"] == g]
        wells = parse_wells(self.well.text())
        if wells:
            df = df[df["Well"].isin(wells)]
        cols = ["Data set", "Well", "Group", "Field", "Object"] + [m.key for m in p.measures()]
        if self.all.isChecked():
            cols += ["Passes filter", "Well excluded"]
        out = df[cols].rename(columns={"Group": "Sample", **{m.key: m.label for m in p.measures()}})
        self.table.model.color_col = "Sample"
        self.table.model.color_fn = p.color
        self.table.set_frame(out)


def parse_wells(text):
    out = set()
    for tok in re.split(r"[,;\s]+", text.strip().upper()):
        if not tok:
            continue
        m = re.match(r"^([A-Z]+)(\d+)(?:-([A-Z]+)(\d+))?$", tok)
        if not m:
            continue
        if m.group(3):
            r1, r2 = sorted((_rn(m.group(1)), _rn(m.group(3))))
            c1, c2 = sorted((int(m.group(2)), int(m.group(4))))
            out |= {well_id(r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)}
        else:
            out.add(well_id(_rn(m.group(1)), int(m.group(2))))
    return out


def _rn(letters):
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


class TimecourseTab(QtWidgets.QWidget):
    """Median size and count per sample and time point, plus the change between two time points."""

    def __init__(self, main):
        super().__init__()
        self.main = main
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        bar = QtWidgets.QHBoxLayout()
        self.sample = QtWidgets.QComboBox()
        self.sample.setMinimumWidth(150)
        self.tp_a = QtWidgets.QComboBox()
        self.tp_b = QtWidgets.QComboBox()
        self.per_well = QtWidgets.QCheckBox("Counts per well")
        self.per_well.setToolTip("Show the count as mean objects per well instead of the total of all wells")
        for lab, w in (("Sample", self.sample), ("Change from", self.tp_a), ("to", self.tp_b)):
            bar.addWidget(QtWidgets.QLabel(lab, objectName="hint"))
            bar.addWidget(w)
        bar.addWidget(self.per_well)
        bar.addStretch(1)
        b = QtWidgets.QPushButton("Copy table", objectName="primary")
        b.clicked.connect(lambda: self.table.copy_all())
        bar.addWidget(b)
        b = QtWidgets.QPushButton("Export…")
        b.clicked.connect(lambda: self.table.export())
        bar.addWidget(b)
        lay.addLayout(bar)
        self.table = DataTable(search=False, title="Time course")
        lay.addWidget(self.table, 1)
        self.hint = QtWidgets.QLabel("", objectName="hint")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        for w in (self.sample, self.tp_a, self.tp_b):
            w.currentIndexChanged.connect(self.refresh)
        self.per_well.toggled.connect(self.refresh)

    def _fill(self, combo, items, default):
        cur = combo.currentText() or default
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(items)
        i = combo.findText(cur)
        combo.setCurrentIndex(i if i >= 0 else max(combo.findText(default), 0))
        combo.blockSignals(False)

    def refresh(self):
        p = self.main.project
        m = self.main.current_measure()
        tps = p.timepoints()
        self._fill(self.sample, ["All samples"] + p.group_order(), "All samples")
        self._fill(self.tp_a, tps, tps[0] if tps else "")
        self._fill(self.tp_b, tps, tps[-1] if tps else "")
        if not tps or not p.group_order():
            self.table.set_frame(pd.DataFrame())
            self.hint.setText("Import the plates of all time points and assign the wells to samples "
                              "(Plate layout). Each data set needs a time point (double-click it to edit).")
            return
        tc = p.timecourse(m)
        if self.sample.currentText() != "All samples":
            tc = tc[tc["Sample"] == self.sample.currentText()]
        unit = p.measure_label(m)
        cnt = "Objects / well" if self.per_well.isChecked() else "Objects"
        cnt_lab = "Count / well" if self.per_well.isChecked() else "Count"
        rows = []
        a, b = self.tp_a.currentText(), self.tp_b.currentText()
        for g, sub in tc.groupby("Sample", sort=False):
            r = {"Sample": g}
            by = sub.set_index("Time point")
            for tp in tps:
                r[f"Median {unit} · {tp}"] = by["Median"].get(tp, np.nan)
            for tp in tps:
                r[f"{cnt_lab} · {tp}"] = by[cnt].get(tp, np.nan)
            if a and b and a != b:
                ca, cb = by[cnt].get(a, np.nan), by[cnt].get(b, np.nan)
                r[f"Δ {cnt_lab} ({b} − {a})"] = cb - ca
                r[f"{cnt_lab} {b} / {a} (%)"] = cb / ca * 100 if ca else np.nan
                ma, mb = by["Median"].get(a, np.nan), by["Median"].get(b, np.nan)
                r[f"Δ Median ({b} − {a})"] = mb - ma
            r["Wells"] = " / ".join(str(int(by["Wells"].get(tp, 0))) for tp in tps)
            rows.append(r)
        df = pd.DataFrame(rows)
        self.table.model.color_col = "Sample"
        self.table.model.color_fn = p.color
        self.table.title.setText(f"Time course · {', '.join(tps)}")
        self.table.set_frame(df)
        multi = tc.groupby("Time point")["Data sets"].max()
        pooled = [tp for tp, n in multi.items() if n > 1]
        txt = ("Median = median of all objects of the sample at that time point. Count = objects after filters "
               "and without excluded wells" + (" (mean per well)." if self.per_well.isChecked() else " (sum of all wells)."))
        txt += f" Wells per time point: {' / '.join(tps)}."
        if pooled:
            txt += f" Several data sets pooled at: {', '.join(pooled)}."
        self.hint.setText(txt)


class SummaryTab(QtWidgets.QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        bar = QtWidgets.QHBoxLayout()
        self.level = QtWidgets.QComboBox()
        self.level.addItems(STAT_LEVELS[1:])
        self.level.setCurrentText("Groups per data set")
        self.stats_btn = QtWidgets.QToolButton()
        self.stats_btn.setText("Statistics ▾")
        self.stats_btn.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        menu = QtWidgets.QMenu(self)
        self.stat_actions = {}
        for c in DESC_COLUMNS:
            a = menu.addAction(c)
            a.setCheckable(True)
            a.setChecked(c in DEFAULT_DESC)
            a.toggled.connect(self.refresh)
            self.stat_actions[c] = a
        self.stats_btn.setMenu(menu)
        self.norm = QtWidgets.QCheckBox("% of control")
        self.norm.setToolTip("Adds columns normalized to the control sample of the same data set")
        bar.addWidget(QtWidgets.QLabel("Rows", objectName="hint"))
        bar.addWidget(self.level)
        bar.addWidget(self.stats_btn)
        bar.addWidget(self.norm)
        bar.addStretch(1)
        b = QtWidgets.QPushButton("Copy table")
        b.clicked.connect(lambda: self.table.copy_all())
        bar.addWidget(b)
        b = QtWidgets.QPushButton("Export…")
        b.clicked.connect(lambda: self.table.export())
        bar.addWidget(b)
        lay.addLayout(bar)
        self.table = DataTable(title="Summary")
        lay.addWidget(self.table, 1)
        self.level.currentIndexChanged.connect(self.refresh)
        self.norm.toggled.connect(self.refresh)

    def stat_cols(self):
        return [c for c, a in self.stat_actions.items() if a.isChecked()]

    def refresh(self):
        p = self.main.project
        m = self.main.current_measure()
        try:
            df = p.summary(self.level.currentText(), m, self.stat_cols(), normalize=self.norm.isChecked())
        except Exception as e:
            traceback.print_exc()
            df = pd.DataFrame({"Error": [str(e)]})
        if "Group" in df:
            df = df.rename(columns={"Group": "Sample"})
            df["Sample"] = df["Sample"].replace({UNASSIGNED: "(unassigned)"})
        self.table.model.color_col = "Sample"
        self.table.model.color_fn = p.color
        self.table.title.setText(
            f"{self.level.currentText()}  ·  statistics of {p.measure_label(m) if m else '–'}")
        self.table.set_frame(df)


class ReplicatesTab(QtWidgets.QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        bar = QtWidgets.QHBoxLayout()
        self.view = QtWidgets.QComboBox()
        self.view.addItems(["Replicate table (data set × sample)", "Individual values (Prism column table)"])
        self.kind = QtWidgets.QComboBox()
        self.kind.addItems(Project.VALUE_KINDS)
        self.level = QtWidgets.QComboBox()
        self.level.addItem("Single objects", "objects")
        self.level.addItem("Well values", "wells")
        self.level.addItem("Replicate values", "replicates")
        self.norm = QtWidgets.QCheckBox("% of control")
        self.transpose = QtWidgets.QCheckBox("Transpose")
        self.by_ds = QtWidgets.QCheckBox("Replicate by replicate")
        self.by_ds.setToolTip("One column per replicate and sample: first R1 with all samples, "
                              "then R2 with all samples …")
        self.level_lab = QtWidgets.QLabel("Points", objectName="hint")
        for lab, w in (("View", self.view), ("Value", self.kind)):
            bar.addWidget(QtWidgets.QLabel(lab, objectName="hint"))
            bar.addWidget(w)
        bar.addWidget(self.level_lab)
        bar.addWidget(self.level)
        bar.addWidget(self.norm)
        bar.addWidget(self.transpose)
        bar.addWidget(self.by_ds)
        bar.addStretch(1)
        b = QtWidgets.QPushButton("Copy for Prism", objectName="primary")
        b.setToolTip("Copies the table with headers – paste into a Prism data table (or Excel)")
        b.clicked.connect(self.copy)
        bar.addWidget(b)
        lay.addLayout(bar)
        self.table = DataTable(search=False, title="")
        lay.addWidget(self.table, 1)
        self.hint = QtWidgets.QLabel("", objectName="hint")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        for w in (self.view, self.kind, self.level):
            w.currentIndexChanged.connect(self.refresh)
        self.norm.toggled.connect(self.refresh)
        self.transpose.toggled.connect(self.refresh)
        self.by_ds.toggled.connect(self.refresh)

    def refresh(self):
        p = self.main.project
        m = self.main.current_measure()
        rep = self.view.currentIndex() == 0
        self.level.setVisible(not rep)
        self.level_lab.setVisible(not rep)
        self.transpose.setVisible(rep)
        self.by_ds.setVisible(not rep and self.level.currentData() != "replicates")
        self.kind.setEnabled(rep or self.level.currentData() != "objects")
        if not m or not p.group_order():
            self.table.set_frame(pd.DataFrame())
            self.hint.setText("Assign wells to samples first.")
            return
        norm = self.norm.isChecked()
        if rep:
            t = p.replicate_table(m, self.kind.currentText(), norm)
            if not t.empty:
                s = pd.DataFrame({"Mean": t.mean(), "SD": t.std(ddof=1), "SEM": t.sem(ddof=1),
                                  "N": t.count()}).T
                t = pd.concat([t, s])
            if self.transpose.isChecked():
                t = t.T
            df = t.reset_index().rename(columns={"index": "" if not self.transpose.isChecked() else "Sample"})
            if self.transpose.isChecked():
                df = df.rename(columns={df.columns[0]: "Sample"})
            else:
                df = df.rename(columns={df.columns[0]: "Data set"})
            self.table.model.bold_rows = set(range(len(df) - 4, len(df))) if not self.transpose.isChecked() else set()
            kind = self.kind.currentText()
            what = f"{kind} of {p.measure_label(m)}" if kind in ("Median", "Mean") else kind
            self.table.title.setText(what + (f"  (% of {p.control})" if norm and p.control else ""))
            self.hint.setText("Each data set = one biological replicate. Median/Mean = of all objects of the "
                              "sample in that data set; Objects per well = mean over its wells. "
                              "Paste into a Prism column or grouped table.")
        else:
            split = self.by_ds.isChecked() and self.level.currentData() != "replicates"
            df = p.column_table(self.level.currentData(), m, self.kind.currentText(), norm,
                                by_dataset=split)
            self.table.model.bold_rows = set()
            self.table.title.setText(f"Individual values · {self.level.currentText()}"
                                     + ("  ·  replicate by replicate" if split else ""))
            self.hint.setText("One column per replicate and sample: first R1 with all samples, then R2 …"
                              if split else
                              "One column per sample with every value – the format of a Prism column table.")
        if norm and not p.control:
            self.hint.setText("Select a control sample (★ in the sample list) to normalize.")
        self.table.set_frame(df)

    def copy(self):
        df = self.table.model.frame()
        QtWidgets.QApplication.clipboard().setText(frame_to_tsv(df))
        self.main.status("Table copied – paste into Prism or Excel.")


# =============================================================================== main window
class LazyGraph(QtWidgets.QWidget):
    """Placeholder for the Graph tab: matplotlib and the graph panel are only loaded when the tab
    is opened for the first time (keeps the program start fast)."""
    changed = QtCore.Signal()

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.panel = None
        self._pending = {}
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self._lay = lay

    def ensure(self):
        if self.panel is None:
            QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                from .graphpanel import GraphPanel
                self.panel = GraphPanel(self.main)
                self._lay.addWidget(self.panel)
                self.panel.changed.connect(self.changed)
                if self._pending:
                    self.panel.load(self._pending)
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
        return self.panel

    def showEvent(self, ev):
        super().showEvent(ev)
        if self.panel is None:
            QtCore.QTimer.singleShot(0, lambda: self.ensure().schedule())

    @property
    def settings(self):
        return self.panel.settings if self.panel else dict(self._pending)

    def load(self, s):
        if self.panel:
            self.panel.load(s)
        else:
            self._pending = dict(s or {})

    def read(self):
        return self.panel.read() if self.panel else dict(self._pending)

    def schedule(self):
        if self.panel:
            self.panel.schedule()


class MainWindow(QtWidgets.QMainWindow):
    sig_update = QtCore.Signal(object, bool)
    EMBEDDED = True        # part of DOMA: DOMA updates itself, PLATO has no updater of its own

    def __init__(self, files=None):
        super().__init__()
        self.project = Project()
        self.undo_stack, self.redo_stack = [], []
        self.dirty = False
        self._well_stats = (None, None)
        self._editing = 0
        self.qs = qsettings()
        self.setWindowTitle(APP_FULL_NAME)
        self.setAcceptDrops(True)
        self.resize(1440, 900)
        self._build()
        g = self.qs.value("geometry")
        if g is not None:
            self.restoreGeometry(g)
        s = self.qs.value("winstate")
        if s is not None:
            self.restoreState(s)
        try:
            gd = self.qs.value("graph_default")
            if gd:
                self.graph.load(json.loads(gd))
        except Exception:
            pass
        dec = self.qs.value("decimal", "")
        if dec not in (",", "."):
            dec = ","                      # German Excel / Prism; switch under Edit > Decimal separator
        self.set_decimal(dec, announce=False)
        self.autosave_timer = QtCore.QTimer(self, singleShot=True, interval=2500, timeout=self._autosave)
        self.refresh_all()
        if files:
            QtCore.QTimer.singleShot(50, lambda: self.open_paths(files))
        else:
            QtCore.QTimer.singleShot(50, self._offer_restore)
            QtCore.QTimer.singleShot(900, self._first_start)

    # ---------------------------------------------------------------- UI construction
    def _build(self):
        tb = QtWidgets.QToolBar("Main")
        tb.setObjectName("maintb")
        tb.setMovable(False)
        tb.setIconSize(QtCore.QSize(18, 18))
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.addToolBar(tb)
        st = self.style()
        A = {}

        def act(key, text, slot, shortcut=None, tip=None, icon=None):
            a = QtGui.QAction(text, self)
            if shortcut:
                a.setShortcut(shortcut)
            if tip:
                a.setToolTip(tip + (f"  ({QtGui.QKeySequence(shortcut).toString()})" if shortcut else ""))
            a.triggered.connect(slot)
            A[key] = a
            return a

        act("new", "New project", self.new_project, QtGui.QKeySequence.New)
        act("open", "Open…", self.open_dialog, QtGui.QKeySequence.Open, "Open a project or IN Cell export")
        act("save", "Save", self.save, QtGui.QKeySequence.Save, "Save project")
        act("saveas", "Save as…", self.save_as, QtGui.QKeySequence("Ctrl+Shift+S"))
        act("import", "Import data…", self.import_files, QtGui.QKeySequence("Ctrl+I"),
            "Import IN Cell export(s) – .xls, .xlsx, .csv")
        act("export", "Export Excel…", self.export_excel, QtGui.QKeySequence("Ctrl+E"),
            "Excel report with all tables")
        act("undo", "Undo", self.undo, QtGui.QKeySequence.Undo)
        act("redo", "Redo", self.redo, QtGui.QKeySequence.Redo)
        act("filters", "Filters", self.edit_filters, QtGui.QKeySequence("Ctrl+F"), "Object filters / size gates")
        act("help", "Guide", self.show_help, QtGui.QKeySequence.HelpContents,
            "Guide: what PLATO does and how it calculates")
        act("tutorial", "Tutorial", self.start_tour, None, "Guided tour through PLATO (2 minutes)")
        act("helpmode", "Help mode – click any element", lambda: self.help_button.toggle(),
            QtGui.QKeySequence("Shift+F1"))
        act("restore", "Restore last session", self.restore_autosave)
        act("quit", "Quit", self.close, QtGui.QKeySequence.Quit)
        self.A = A
        for k in ("import", "open", "save"):
            tb.addAction(A[k])
        tb.addSeparator()
        tb.addAction(A["undo"])
        tb.addAction(A["redo"])
        tb.addSeparator()
        tb.addWidget(QtWidgets.QLabel("Measure"))
        self.measure_combo = QtWidgets.QComboBox()
        self.measure_combo.setMinimumWidth(210)
        self.measure_combo.setToolTip("Measurement used by summaries, graphs and statistics")
        self.measure_combo.currentIndexChanged.connect(self._measure_changed)
        tb.addWidget(self.measure_combo)
        tb.addSeparator()
        tb.addWidget(QtWidgets.QLabel("Control"))
        self.control_combo = QtWidgets.QComboBox()
        self.control_combo.setMinimumWidth(120)
        self.control_combo.setToolTip("Control sample: reference for '% of control' and 'vs. control' tests")
        self.control_combo.currentIndexChanged.connect(self._control_changed)
        tb.addWidget(self.control_combo)
        tb.addSeparator()
        tb.addAction(A["filters"])
        tb.addAction(A["export"])
        sp = QtWidgets.QWidget()
        sp.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        tb.addWidget(sp)
        from .helpmode import HelpMode
        self.helpmode = HelpMode(self)
        self.help_button = QtWidgets.QToolButton()
        self.help_button.setText("?  Help")
        self.help_button.setCheckable(True)
        self.help_button.setProperty("helpToggle", True)
        self.help_button.setToolTip("Help mode: then click any element (Shift+F1)")
        self.help_button.toggled.connect(self.helpmode.set_active)
        self.helpmode.toggled.connect(lambda on: (self.help_button.blockSignals(True),
                                                   self.help_button.setChecked(on),
                                                   self.help_button.blockSignals(False)))
        tb.addWidget(self.help_button)
        tb.addAction(A["tutorial"])
        tb.addAction(A["help"])

        mb = self.menuBar()
        m = mb.addMenu("&File")
        for k in ("new", "open"):
            m.addAction(A[k])
        self.recent_menu = m.addMenu("Recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        m.addSeparator()
        for k in ("save", "saveas"):
            m.addAction(A[k])
        m.addSeparator()
        m.addAction(A["import"])
        m.addAction(A["export"])
        m.addSeparator()
        m.addAction(A["restore"])
        m.addSeparator()
        m.addAction(A["quit"])
        m = mb.addMenu("&Edit")
        m.addAction(A["undo"])
        m.addAction(A["redo"])
        m.addSeparator()
        m.addAction(A["filters"])
        self.a_dups = m.addAction("Hide identical measure columns")
        self.a_dups.setCheckable(True)
        self.a_dups.setChecked(True)
        self.a_dups.toggled.connect(self._toggle_dups)
        dm = m.addMenu("Decimal separator")
        self.dec_group = QtGui.QActionGroup(self)
        for sep, label in ((",", "Comma  (209,199)  – German Excel / Prism"), (".", "Point  (209.199)")):
            a = dm.addAction(label)
            a.setCheckable(True)
            a.setData(sep)
            self.dec_group.addAction(a)
        self.dec_group.triggered.connect(lambda a: self.set_decimal(a.data()))
        m.addSeparator()
        self.a_derived = m.addAction("Derived measures (mean intensity, diameter)")
        self.a_derived.setCheckable(True)
        self.a_derived.setChecked(True)
        self.a_derived.toggled.connect(self._toggle_derived)
        m = mb.addMenu("&View")
        self.view_menu = m
        m = mb.addMenu("&Help")
        m.addAction(A["help"])
        m.addAction(A["tutorial"])
        m.addAction(A["helpmode"])
        m.addAction("Show page explanations again", self._reset_banners)
        m.addSeparator()
        m.addAction("About", self.about)

        # project dock
        self.panel = ProjectPanel(self)
        dock = QtWidgets.QDockWidget("Project", self)
        dock.setObjectName("projectdock")
        dock.setWidget(self.panel)
        dock.setFeatures(QtWidgets.QDockWidget.DockWidgetMovable | QtWidgets.QDockWidget.DockWidgetClosable)
        dock.setMinimumWidth(270)
        self.addDockWidget(Qt.LeftDockWidgetArea, dock)
        self.view_menu.addAction(dock.toggleViewAction())

        # tabs
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().hide()                      # navigation = workflow list on the left
        from .pages import ImportPage, OutputPage
        self.import_page = ImportPage(self)
        self.output_page = OutputPage(self)
        self.layout_tab = LayoutTab(self)
        self.objects_tab = ObjectsTab(self)
        self.time_tab = TimecourseTab(self)
        self.summary_tab = SummaryTab(self)
        self.rep_tab = ReplicatesTab(self)
        self.graph = LazyGraph(self)
        self.stats = StatsPanel(self)
        self.steps = [(self.import_page, "①  Import data"), (self.layout_tab, "②  Assign samples"),
                      (self.output_page, "③  Output")]
        self.advanced = [(self.time_tab, "Time course"), (self.objects_tab, "Single values"),
                         (self.summary_tab, "Summary"), (self.rep_tab, "Replicates"), (self.graph, "Graph"),
                         (self.stats, "Statistics")]
        for w, t in self.steps + self.advanced:
            self.tabs.addTab(w, t)
        self._build_nav()
        for i in range(self.tabs.count()):
            a = self.view_menu.addAction(self.tabs.tabText(i), lambda i=i: self.tabs.setCurrentIndex(i))
            a.setShortcut(QtGui.QKeySequence(f"Ctrl+{i + 1}"))
        self.tabs.currentChanged.connect(self._tab_changed)
        self.tabs.currentChanged.connect(self._sync_nav)
        self.graph.changed.connect(self._graph_changed)
        central = QtWidgets.QWidget(objectName="central")
        cl = QtWidgets.QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addWidget(self.tabs)
        self.setCentralWidget(central)
        self.empty = QtWidgets.QLabel()
        self.sb_info = QtWidgets.QLabel("")
        self.statusBar().addPermanentWidget(self.sb_info)
        self._update_btn = QtWidgets.QToolButton()
        self._update_btn.setObjectName("tb_update")
        self._update_btn.setText("⬆  Update available")
        self._update_btn.setToolTip("A new PLATO version is in the source folder – click to install it")
        self._update_btn.setFocusPolicy(Qt.NoFocus)
        self._update_btn.clicked.connect(lambda: self.check_updates(manual=True))
        self._update_btn.setVisible(False)
        self.statusBar().addPermanentWidget(self._update_btn)
        self.sig_update.connect(self._on_update_check)
        # look for a new version in the background: at start and every 15 minutes
        self._upd_timer = QtCore.QTimer(self, interval=15 * 60 * 1000,
                                        timeout=lambda: self.check_updates(manual=False))
        if not self.EMBEDDED:
            self._upd_timer.start()
        self._dirty_tabs = set()
        self._install_help()

    # ---------------------------------------------------------------- help texts
    def _install_help(self):
        """Explanations for the help mode ('? Help' + click) – short and concrete."""
        from .pages import help_text as H
        A = self.A
        texts = {
            "import": "<b>Import data</b> (Ctrl+I)<br>Load IN Cell raw data (.XLS / .xlsx / .csv). Every file "
                      "becomes a data set = one plate. Then check the name and time point in step ①.",
            "open": "<b>Open</b><br>Open a saved PLATO project (.plato) – or import raw data.",
            "save": "<b>Save</b> (Ctrl+S)<br>Saves the project as a .plato file. It contains all data, the "
                    "plate layout, filters and output settings.",
            "undo": "<b>Undo</b> (Ctrl+Z) – undo the last change.",
            "redo": "<b>Redo</b> (Ctrl+Y) – redo what was undone.",
            "filters": "<b>Filters</b> (Ctrl+F)<br>Keep objects only if a value lies within a range – "
                       "e.g. Area ≥ 30 µm² to remove debris. Applies to <i>all</i> results; the number in "
                       "brackets shows how many rules are active.",
            "export": "<b>Export Excel</b><br>Large report with all tables (layout, time course, wells, "
                      "replicates, single values …) in one Excel file. For a lean table of your own, use "
                      "step ③ Output.",
            "help": "<b>Guide</b><br>Detailed guide: what PLATO does and how every value is calculated.",
            "tutorial": "<b>Tutorial</b><br>Guided tour through all steps (about 2 minutes).",
        }
        for k, t in texts.items():
            A[k].setWhatsThis(t)
        H(self.measure_combo, "<b>Measure</b><br>The measurement for median, mean, SD … in all views, "
                              "e.g. <i>Area (µm²)</i>. <i>Mean intensity</i> = DxA ÷ Area, <i>Equivalent "
                              "diameter</i> = 2·√(Area/π).")
        H(self.control_combo, "<b>Control</b><br>The control sample (e.g. WT). Needed for values in "
                              "'% of control' and for tests 'vs. control'. Same as ★ in the "
                              "sample list.")
        lt = self.layout_tab
        H(lt.plate, "<b>Plate</b><br>• <b>Drag</b>: select several wells<br>• <b>Ctrl / Shift</b>: add to the "
                    "selection<br>• Click a <b>letter / number</b>: whole row / column<br>• Click the "
                    "<b>corner</b>: all wells<br>• <b>Right-click</b>: assign, exclude, show single values<br>"
                    "• <b>Double-click</b>: single values of the well<br>• Hover over a well: count and median"
                    "<br>Red, crossed out = excluded; dashed = not imaged.")
        H(lt.ds, "<b>Data set</b><br>Which plate is shown. Every plate can have its own layout.")
        H(lt.colorby, "<b>Colour</b><br>'Sample' colours by sample. 'Objects', 'Median' … show a heat map – "
                      "useful to find edge effects or outlier wells.")
        H(lt.labels, "<b>Label</b><br>What is written in the wells: nothing, sample name, count or median.")
        H(lt.sample, "<b>Sample name</b><br>Type a name (or choose one) and press <b>Enter</b> – the selected "
                     "wells then belong to this sample.")
        H(lt.quick, "<b>Quick layout</b><br>Enter the sample names one below the other (or separated by commas) "
                    "and click 'Apply to plate': first sample = row A, second = row B … (or columns).")
        for w, t in ((lt.q_dir, "Whether every sample takes a row (A, B, C …) or a column (1, 2, 3 …)."),
                     (lt.q_n, "How many rows / columns one sample takes (e.g. 2 = A+B for sample 1)."),
                     (lt.q_start, "The row / column to start at (1 = A or column 1).")):
            H(w, t)
        for b in lt.findChildren(QtWidgets.QPushButton):
            t = {"Assign": "Assign the selected wells to the sample typed in (like Enter).",
                 "Unassign": "Remove the assignment of the selected wells.",
                 "Exclude": "Exclude the selected wells from <i>all</i> results (they stay in the file).",
                 "Include": "Include excluded wells again.",
                 "Apply to plate": "Apply the quick layout.",
                 "Copy layout to all data sets": "Use this plate layout for all other plates.",
                 "Save layout template…": "Save the layout as a template (.json).",
                 "Load layout template…": "Load a saved layout template.",
                 "Clear layout": "Delete all assignments of this plate."}.get(b.text())
            if t:
                H(b, t)
        pn = self.panel
        H(pn.g_list, "<b>Samples</b><br>Tick = show in the results · drag = order · double-click = "
                     "rename · ★ = control.")
        for b in pn.findChildren(QtWidgets.QPushButton):
            t = {"+ New": "Add a new sample.", "Colour…": "Change the colour of the selected sample.",
                 "★ Control": "Make the selected sample the control (click again to unset).",
                 "Remove": "Delete the sample (its wells become 'unassigned').",
                 "▲": "Move the sample up.", "▼": "Move the sample down."}.get(b.text())
            if t:
                H(b, t)
        H(self.time_tab, "<b>Time course</b><br>Median and count per sample and time point with Δ – a quick "
                         "overview. Fully configurable in step ③ Output.")
        H(self.objects_tab, "<b>Single values</b><br>Every single object with all its measurements.")
        H(self.summary_tab, "<b>Summary</b><br>Statistics per field, well, sample or data set.")
        H(self.rep_tab, "<b>Replicates</b><br>One value per data set × sample, can be copied as a Prism table.")
        H(self.stats, "<b>Statistics</b><br>Descriptive statistics and group comparisons with correction for "
                      "multiple comparisons.")
        H(self.graph, "<b>Graph</b><br>Prism-style graphs, export as PNG / TIFF / SVG / PDF.")

    # ---------------------------------------------------------------- navigation
    def _build_nav(self):
        nav = self.panel.nav
        nav.clear()
        for w, t in self.steps:
            it = QtWidgets.QListWidgetItem(t)
            it.setData(Qt.UserRole, self.tabs.indexOf(w))
            f = it.font()
            f.setPointSizeF(f.pointSizeF() + 1)
            f.setBold(True)
            it.setFont(f)
            it.setSizeHint(QtCore.QSize(0, 34))
            nav.addItem(it)
        head = QtWidgets.QListWidgetItem("ADVANCED")
        head.setFlags(Qt.NoItemFlags)
        head.setForeground(QtGui.QBrush(QtGui.QColor("#8fa3bf")))
        f = head.font()
        f.setPointSizeF(f.pointSizeF() - 1.5)
        f.setBold(True)
        head.setFont(f)
        head.setSizeHint(QtCore.QSize(0, 30))
        nav.addItem(head)
        for w, t in self.advanced:
            it = QtWidgets.QListWidgetItem("      " + t)
            it.setData(Qt.UserRole, self.tabs.indexOf(w))
            nav.addItem(it)
        nav.setFixedHeight(sum(nav.sizeHintForRow(i) for i in range(nav.count())) + 8)
        nav.currentRowChanged.connect(self._nav_clicked)

    def _nav_clicked(self, row):
        it = self.panel.nav.item(row)
        if it is not None and it.data(Qt.UserRole) is not None:
            self.tabs.setCurrentIndex(it.data(Qt.UserRole))

    def _sync_nav(self, idx):
        nav = self.panel.nav
        for r in range(nav.count()):
            if nav.item(r).data(Qt.UserRole) == idx:
                nav.blockSignals(True)
                nav.setCurrentRow(r)
                nav.blockSignals(False)
                break

    def _update_steps(self):
        """Tick the finished steps."""
        p = self.project
        done = [bool(p.datasets), bool(p.group_order(only_included=False)), False]
        nav = self.panel.nav
        for i, (w, t) in enumerate(self.steps):
            it = nav.item(i)
            it.setText(t + ("   ✓" if done[i] else ""))

    def go_step(self, i):
        self.tabs.setCurrentWidget(self.steps[i][0])

    def decimal_sep(self):
        from . import tables
        return tables.DECIMAL

    # ---------------------------------------------------------------- helpers
    def status(self, msg, ms=6000):
        self.statusBar().showMessage(msg, ms)

    def last_dir(self) -> Path:
        d = self.qs.value("last_dir", "")
        return Path(d) if d and Path(d).exists() else Path.home()

    def remember_dir(self, path):
        self.qs.setValue("last_dir", str(Path(path).parent))

    def current_measure(self):
        return self.measure_combo.currentData()

    def well_stats(self):
        """{data set: {well: {Objects, Objects / field, Median, Mean}}} cached per project version."""
        key = (self.project.version, self.current_measure())
        if self._well_stats[0] == key:
            return self._well_stats[1]
        out = {}
        try:
            df = self.project.summary("Wells", self.current_measure(), ["Median", "Mean"])
            if len(df):
                for ds, sub in df.groupby("Data set"):
                    out[ds] = {r["Well"]: r for r in sub.to_dict("records")}
        except Exception:
            traceback.print_exc()
        # wells of excluded data sets are not in the summary – compute counts directly
        self._well_stats = (key, out)
        return out

    @contextlib.contextmanager
    def edit(self):
        """Wrap every change of the project: undo snapshot before, refresh after."""
        outer = self._editing == 0
        if outer:
            snap = (self.project.state(with_data=False), self.project.data_map())
        self._editing += 1
        try:
            yield
        finally:
            self._editing -= 1
        if outer:
            self.undo_stack.append(snap)
            del self.undo_stack[:-80]
            self.redo_stack.clear()
            self.project.touch()
            self.set_dirty(True)
            self.refresh_all()

    def set_dirty(self, d):
        self.dirty = d
        name = self.project.path.name if self.project.path else "Untitled"
        self.setWindowTitle(f"{'• ' if d else ''}{name} – {APP_FULL_NAME}")
        if d:
            self.autosave_timer.start()

    def undo(self):
        if not self.undo_stack:
            return
        self.redo_stack.append((self.project.state(with_data=False), self.project.data_map()))
        s, dm = self.undo_stack.pop()
        self.project.apply_state(s, dm)
        self.set_dirty(True)
        self.refresh_all()
        self.status("Undo")

    def redo(self):
        if not self.redo_stack:
            return
        self.undo_stack.append((self.project.state(with_data=False), self.project.data_map()))
        s, dm = self.redo_stack.pop()
        self.project.apply_state(s, dm)
        self.set_dirty(True)
        self.refresh_all()
        self.status("Redo")

    # ---------------------------------------------------------------- refresh
    def refresh_all(self):
        p = self.project
        cur = self.current_measure() or p.ui.get("measure")
        self.measure_combo.blockSignals(True)
        self.measure_combo.clear()
        for m in p.measures():
            self.measure_combo.addItem(m.label, m.key)
        i = self.measure_combo.findData(cur)
        if i < 0:
            i = self.measure_combo.findData(p.default_measure())
        self.measure_combo.setCurrentIndex(max(i, 0))
        self.measure_combo.blockSignals(False)
        self.control_combo.blockSignals(True)
        self.control_combo.clear()
        self.control_combo.addItem("–", None)
        for g in p.groups:
            self.control_combo.addItem(color_icon(g.color), g.name, g.name)
        i = self.control_combo.findData(p.control)
        self.control_combo.setCurrentIndex(max(i, 0))
        self.control_combo.blockSignals(False)
        self.panel.refresh()
        self._update_steps()
        nf = sum(1 for f in p.filters if f.enabled)
        self.A["filters"].setText(f"Filters ({nf})" if nf else "Filters")
        self.A["undo"].setEnabled(bool(self.undo_stack))
        self.A["redo"].setEnabled(bool(self.redo_stack))
        self._dirty_tabs = set(range(self.tabs.count()))
        self._refresh_tab(self.tabs.currentIndex())
        self._update_info()

    def _update_info(self):
        p = self.project
        if not p.datasets:
            self.sb_info.setText("No data – Import an IN Cell export (Ctrl+I) or drop files on the window")
            return
        try:
            allo = p.objects(include_filtered=True)
            kept = p.objects()
            n_ex = len(allo) - len(kept)
            txt = f"{len(p.active_datasets())}/{len(p.datasets)} data sets · {len(kept):,} objects"
            if n_ex:
                txt += f" · {n_ex:,} removed by filters / excluded wells"
            self.sb_info.setText(txt)
        except Exception:
            self.sb_info.setText("")

    def _refresh_tab(self, i):
        if i not in self._dirty_tabs:
            return
        self._dirty_tabs.discard(i)
        w = self.tabs.widget(i)
        try:
            QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
            if w is self.graph:
                w.schedule()
            else:
                w.refresh()
        except Exception as e:
            traceback.print_exc()
            self.status(f"Error: {e}", 10000)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

    def _tab_changed(self, i):
        self._refresh_tab(i)

    def _measure_changed(self):
        self.project.ui["measure"] = self.current_measure()
        self._dirty_tabs = set(range(self.tabs.count()))
        self._refresh_tab(self.tabs.currentIndex())

    def _control_changed(self):
        c = self.control_combo.currentData()
        if c != self.project.control:
            with self.edit():
                self.project.control = c

    def _graph_changed(self):
        self.project.graph_settings = dict(self.graph.settings)
        self.set_dirty(True)

    def set_decimal(self, sep, announce=True):
        from . import tables
        tables.set_decimal(sep)
        self.qs.setValue("decimal", sep)
        for a in self.dec_group.actions():
            a.setChecked(a.data() == sep)
        self.refresh_all()
        if announce:
            self.status(f"Decimal separator: '{sep}' – used for tables, copying and CSV export.")

    def _toggle_dups(self, v):
        with self.edit():
            self.project.hide_duplicates = v

    def _toggle_derived(self, v):
        with self.edit():
            self.project.derived_enabled = v

    def show_objects(self, ds, wells):
        if isinstance(wells, str):
            wells = [wells]
        t = self.objects_tab
        t._combos()
        t.ds.setCurrentText(ds)
        t.grp.setCurrentIndex(0)
        t.well.setText(", ".join(wells))
        t.refresh()
        self.tabs.setCurrentWidget(t)

    # ---------------------------------------------------------------- import / files
    def import_files(self):
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "Import IN Cell export(s)", str(self.last_dir()),
                                                          DATA_FILTER)
        if paths:
            self.remember_dir(paths[0])
            self.import_paths(paths)

    def import_paths(self, paths):
        shared = None
        added = []
        for k, path in enumerate(paths):
            try:
                QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
                res = read_incell(path)
            except Exception as e:
                QtWidgets.QApplication.restoreOverrideCursor()
                QtWidgets.QMessageBox.warning(self, "Import", f"Could not read\n{path}\n\n{e}")
                continue
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
            name = _suggest_name(Path(path).stem, [d.name for d in self.project.datasets] + [a for a in added])
            if shared is None:
                dlg = ImportDialog(res, name, remaining=len(paths) - k - 1, parent=self)
                if dlg.exec() != QtWidgets.QDialog.Accepted:
                    continue
                v = dlg.values()
                if dlg.apply_all.isChecked():
                    shared = {"divisor": v["divisor"], "fields": v["fields"]}
            else:
                v = {"name": name, "object_set": next(iter(res.object_sets)),
                     "timepoint": timepoint_from_name(Path(path).stem), **shared}
            with self.edit():
                d = self.project.add_import(res, v["object_set"], v["name"])
                d.divisor = v["divisor"]
                d.fields_per_well = v["fields"]
                d.timepoint = v.get("timepoint", d.timepoint)
                if len(self.project.datasets) > 1 and not d.layout:
                    first = next(x for x in self.project.datasets if x is not d)
                    if first.layout and (first.rows, first.cols) == (d.rows, d.cols):
                        self.project.apply_template(d, self.project.layout_template(first))
                        self.status(f"Plate layout of '{first.name}' applied to '{d.name}' "
                                    "(change it in 'Plate layout').", 9000)
                added.append(d.name)
        if added:
            self.layout_tab.set_dataset(added[-1])
            self.tabs.setCurrentWidget(self.layout_tab)

    def open_dialog(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Open", str(self.last_dir()),
            f"PLATO project or IN Cell export (*{PROJECT_EXT} *.xls *.xlsx *.XLS *.csv *.txt);;All files (*)")
        if path:
            self.remember_dir(path)
            self.open_paths([path])

    def open_paths(self, paths):
        proj = [p for p in paths if str(p).lower().endswith(PROJECT_EXT)]
        data = [p for p in paths if not str(p).lower().endswith(PROJECT_EXT)]
        if proj:
            self.open_project(proj[0])
        if data:
            self.import_paths(data)

    def maybe_save(self):
        if not self.dirty or not self.project.datasets:
            return True
        r = QtWidgets.QMessageBox.question(self, APP_NAME, "Save changes to the current project?",
                                           QtWidgets.QMessageBox.Save | QtWidgets.QMessageBox.Discard |
                                           QtWidgets.QMessageBox.Cancel)
        if r == QtWidgets.QMessageBox.Cancel:
            return False
        if r == QtWidgets.QMessageBox.Save:
            return self.save()
        return True

    def new_project(self):
        if not self.maybe_save():
            return
        self._set_project(Project())

    def _set_project(self, p):
        self.project = p
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.layout_tab.ds_name = None
        if p.graph_settings:
            self.graph.load(p.graph_settings)
        self.stats.set_state(p.ui.get("stats"))
        self.set_dirty(False)
        self.refresh_all()

    def open_project(self, path):
        if not self.maybe_save():
            return
        try:
            p = Project.load(path)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Open", f"Could not open\n{path}\n\n{e}")
            return
        self._set_project(p)
        self._add_recent(path)
        self.status(f"Opened {path}")

    def save(self):
        if not self.project.path:
            return self.save_as()
        return self._save_to(self.project.path)

    def save_as(self):
        start = self.project.path or (self.last_dir() / ((self.project.datasets[0].name if self.project.datasets
                                                          else "experiment") + PROJECT_EXT))
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save project", str(start),
                                                        f"PLATO project (*{PROJECT_EXT})")
        if not path:
            return False
        if not path.lower().endswith(PROJECT_EXT):
            path += PROJECT_EXT
        self.remember_dir(path)
        return self._save_to(Path(path))

    def _save_to(self, path):
        self.project.graph_settings = dict(self.graph.read())
        self.project.ui["stats"] = self.stats.state()
        self.project.ui["measure"] = self.current_measure()
        try:
            self.project.save(path)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Save", f"Could not save\n{path}\n\n{e}")
            return False
        self._add_recent(path)
        self.set_dirty(False)
        self.status(f"Saved {path}")
        return True

    def _add_recent(self, path):
        rec = [r for r in (self.qs.value("recent", []) or []) if r != str(path)]
        rec.insert(0, str(path))
        self.qs.setValue("recent", rec[:MAX_RECENT])

    def _fill_recent(self):
        self.recent_menu.clear()
        rec = self.qs.value("recent", []) or []
        if isinstance(rec, str):
            rec = [rec]
        for r in rec:
            a = self.recent_menu.addAction(Path(r).name, lambda r=r: self.open_project(r))
            a.setToolTip(r)
            a.setEnabled(Path(r).exists())
        if not rec:
            self.recent_menu.addAction("(empty)").setEnabled(False)

    # ---------------------------------------------------------------- autosave
    def _autosave_path(self):
        base = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.AppDataLocation)
        Path(base).mkdir(parents=True, exist_ok=True)
        return Path(base) / f"autosave{PROJECT_EXT}"

    def _autosave(self):
        if not self.project.datasets:
            return
        try:
            keep = self.project.path
            self.project.graph_settings = dict(self.graph.read())
            self.project.save(self._autosave_path())
            self.project.path = keep
            self.qs.setValue("autosave_clean", False)
        except Exception:
            traceback.print_exc()

    def _offer_restore(self):
        p = self._autosave_path()
        if p.exists() and self.qs.value("autosave_clean", True) in (False, "false"):
            r = QtWidgets.QMessageBox.question(self, APP_NAME, "PLATO was closed with unsaved changes last time.\n"
                                               "Restore the last session?")
            if r == QtWidgets.QMessageBox.Yes:
                self.restore_autosave()
        self.qs.setValue("autosave_clean", True)

    def restore_autosave(self):
        p = self._autosave_path()
        if not p.exists():
            self.status("No autosaved session found.")
            return
        try:
            proj = Project.load(p)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, APP_NAME, f"Could not restore: {e}")
            return
        proj.path = None
        self._set_project(proj)
        self.set_dirty(True)

    # ---------------------------------------------------------------- dialogs / exports
    def dataset_properties(self, name):
        d = self.project.dataset(name or "")
        if not d:
            return
        dlg = DatasetDialog(d, self)
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        new = dlg.name.text().strip() or d.name
        if new != d.name and self.project.dataset(new):
            QtWidgets.QMessageBox.warning(self, "Rename", f"A data set called '{new}' already exists.")
            return
        with self.edit():
            if self.layout_tab.ds_name == d.name:
                self.layout_tab.ds_name = new
            d.name = new
            d.divisor = dlg.div.value()
            d.fields_per_well = dlg.fields.value()
            d.rows, d.cols = dlg.rows.value(), dlg.cols.value()
            d.notes = dlg.notes.toPlainText()
            d.timepoint = dlg.tp.text().strip()

    def edit_filters(self):
        if not self.project.datasets:
            self.status("Import data first.")
            return
        dlg = FilterDialog(self.project, self)
        if dlg.exec() == QtWidgets.QDialog.Accepted:
            with self.edit():
                self.project.filters = dlg.rules()

    def export_excel(self):
        if not self.project.datasets:
            self.status("Nothing to export yet.")
            return
        base = self.project.path.stem if self.project.path else self.project.datasets[0].name
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export Excel report",
                                                        str(self.last_dir() / f"{base}_PLATO.xlsx"), "Excel (*.xlsx)")
        if not path:
            return
        self.remember_dir(path)
        try:
            QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
            export_excel(self.project, path, self.current_measure(), self.summary_tab.stat_cols())
        except PermissionError:
            QtWidgets.QMessageBox.warning(self, "Export", "The file is open in Excel – close it and try again.")
            return
        except Exception as e:
            traceback.print_exc()
            QtWidgets.QMessageBox.warning(self, "Export", f"Export failed:\n{e}")
            return
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.status(f"Exported {path}")
        if QtWidgets.QMessageBox.question(self, "Export", "Report saved. Open it now?") == QtWidgets.QMessageBox.Yes:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(path))

    def show_help(self):
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("PLATO – Guide")
        dlg.resize(720, 640)
        v = QtWidgets.QVBoxLayout(dlg)
        t = QtWidgets.QTextBrowser()
        t.setOpenExternalLinks(True)
        from .helpmode import GUIDE_HTML
        t.setHtml(GUIDE_HTML)
        v.addWidget(t)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        dlg.exec()

    def check_updates(self, manual=False):
        """PLATO is part of DOMA: DOMA's update (Help > Check for Updates) updates it too."""
        if manual:
            QtWidgets.QMessageBox.information(self, "Updates", "PLATO is part of DOMA – it is "
                                              "updated together with DOMA (DOMA: Help › Check "
                                              "for Updates).")
        return
        from .. import updater  # noqa: F401 (not used inside DOMA)
        if not manual:
            import threading

            def work():
                try:
                    res = updater.check()
                except Exception as e:
                    res = {"status": "missing", "error": str(e)}
                self.sig_update.emit(res, False)
            threading.Thread(target=work, daemon=True).start()
            return
        try:
            QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
            res = updater.check()
        except Exception as e:
            res = {"status": "missing", "source": str(e)}
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self._on_update_check(res, True)

    def _on_update_check(self, res, manual):
        if self.EMBEDDED:
            return
        from .. import updater
        st = res.get("status")
        self._update_btn.setVisible(st == "update")
        if st == "update" and not manual:
            self.status(f"A new PLATO version is available ({res.get('available', '?')}) – click "
                        "'Update available' at the bottom right.", 15000)
            return
        if not manual:
            return
        if st == "update":
            box = QtWidgets.QMessageBox(self)
            box.setWindowTitle("Update PLATO")
            box.setText(f"<b>A new version is available.</b><br><br>Installed: {res.get('installed', '?')}<br>"
                        f"Available: {res.get('available', '?')}<br>From: <code>{res['source']}</code><br><br>"
                        "PLATO asks to save your project, closes and installs the new version "
                        "(1–3 minutes in a separate window), then starts again.")
            b_now = box.addButton("Update now", QtWidgets.QMessageBox.AcceptRole)
            box.addButton("Later", QtWidgets.QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is b_now and self.maybe_save():
                try:
                    updater.launch_update(res["source"])
                except Exception as e:
                    QtWidgets.QMessageBox.warning(self, "Update", f"Could not start the update:\n{e}")
                    return
                self.dirty = False
                self.close()
            return
        msgs = {"current": f"PLATO {res.get('installed', '')} is up to date.<br><br>Source folder: "
                           f"<code>{res.get('source', '')}</code>",
                "source": "PLATO runs from its source files – they are always current. Run "
                          "<code>install_windows.bat</code> to update the installed program.",
                "unknown": "This installation does not know its source folder. Run <code>install_windows.bat</code> "
                           "once in the PLATO folder.",
                "missing": f"The PLATO source folder was not found:<br><code>{res.get('source', '')}</code><br><br>"
                           "Run <code>install_windows.bat</code> from the folder you want to update from."}
        QtWidgets.QMessageBox.information(self, "Updates", msgs.get(st, str(res)))

    def start_tour(self):
        from .helpmode import TourOverlay, tour_steps
        if self.helpmode.active:
            self.helpmode.set_active(False)
        if getattr(self, "_tour", None) is not None:
            try:
                self._tour.finish()
            except RuntimeError:
                pass
        self._tour = TourOverlay(self, tour_steps(self))

    def _reset_banners(self):
        from .pages import InfoBanner
        self.qs.remove("banner_hidden")
        for b in self.findChildren(InfoBanner):
            b.show()

    def _first_start(self):
        if self.qs.value("tutorial_done", False) in (True, "true"):
            return
        if not self.isVisible():
            return
        self.start_tour()

    def about(self):
        header = (f"<b>{APP_FULL_NAME}</b><br>Version {APP_VERSION} (part of DOMA)<br><br>"
                  "Analysis of IN Cell Developer object measurements: plate layouts, "
                  "per-well and per-sample statistics, Prism-style graphs and tests.")
        try:
            from nd2fb import legal
            legal.show_about(self, header)
        except Exception:
            QtWidgets.QMessageBox.about(self, "About", header + "<br><br>Provided without "
                                        "warranty; check every result yourself.")

    # ---------------------------------------------------------------- window events
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.open_paths(paths)

    def closeEvent(self, e):
        if not self.maybe_save():
            e.ignore()
            return
        self.qs.setValue("geometry", self.saveGeometry())
        self.qs.setValue("winstate", self.saveState())
        self.qs.setValue("autosave_clean", True)
        e.accept()


def _suggest_name(stem, existing):
    m = re.search(r"(?:^|[_\-\s])(R\d+)(?:[_\-\s]|$)", stem, re.I)
    tp = timepoint_from_name(stem)
    name = (m.group(1).upper() + (f" {tp}" if tp else "")) if m else stem
    base, k = name, 2
    while name in existing:
        name = f"{base} ({k})"
        k += 1
    return name


HELP_HTML = """
<h2>PLATO – Plate Analysis Tool</h2>
<p>Analyses object exports of <b>IN Cell Developer</b> (e.g. object size per field and well).</p>
<h3>1 · Import</h3>
<p><b>Import data</b> (Ctrl+I) or drag the raw <code>.XLS</code> files onto the window. Each file becomes a
<i>data set</i> (= one plate / biological replicate). Name them R1, R2 … – the name is suggested from the file name.</p>
<p>IN Cell exports from a PC with German number format lose the decimal point (197.151 µm² → 197151).
PLATO detects this from the <i>Well summary</i> (Sum = 1000 × object count) and divides all values by 1000.
The divisor can be changed per data set (double-click the data set).</p>
<h3>2 · Plate layout</h3>
<ul>
<li>Select wells by dragging; Ctrl/Shift adds; click a row letter / column number for a whole row/column.</li>
<li>Type a sample name and press <b>Enter</b> (or <i>Assign</i>). Right-click for more options.</li>
<li><b>Quick layout</b>: paste sample names (one per line) → each row (or column) becomes one sample.</li>
<li><b>Exclude</b> bad wells – they are left out everywhere (but kept in the file).</li>
<li>When a second data set is imported, the layout of the first one is applied automatically;
<i>Copy layout to all data sets</i> and <i>templates</i> do the same on demand.</li>
<li>Colour the plate by objects, objects per field, median or mean to spot edge effects (heat map).</li>
</ul>
<h3>3 · Results</h3>
<ul>
<li><b>Single values</b> – every object, filterable by data set, sample and wells (e.g. <code>A01, B03-B06</code>).</li>
<li><b>Summary</b> – statistics per field, well, sample (per data set or pooled) or data set; choose the
statistics in the <i>Statistics ▾</i> menu; <i>% of control</i> adds normalized columns.</li>
<li><b>Replicates</b> – one value per data set × sample (median, mean, objects per well/field, total) with
mean/SD/SEM, or the individual values as a Prism column table. <i>Copy for Prism</i> and paste.</li>
<li><b>Graph</b> – scatter dot plot, box, violin, bar, SuperPlot, histogram, cumulative distribution;
significance stars; export PNG/TIFF/SVG/PDF at any dpi or copy to the clipboard.</li>
<li><b>Statistics</b> – descriptive statistics, normality test, Mann-Whitney, t-tests, Kruskal-Wallis + Dunn,
ANOVA + Tukey/Dunnett, paired tests across replicates, with multiple-comparison correction.</li>
</ul>
<h3>Tips</h3>
<ul>
<li><b>Measure</b> (toolbar) selects the measurement for all tabs. <b>Control</b> sets the reference sample.</li>
<li><b>Filters</b> (Ctrl+F) remove objects outside a size range (debris, clumps) from all results.</li>
<li>Single objects are pseudo-replicates: for statistics prefer well or replicate values (or a SuperPlot).</li>
<li>Everything is undoable (Ctrl+Z). Projects (<code>.plato</code>) contain the data – the raw files are not needed
to reopen them. <b>Export Excel</b> writes every table into one workbook.</li>
</ul>
"""
