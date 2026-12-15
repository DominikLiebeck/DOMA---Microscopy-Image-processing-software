"""Guided pages: step 1 (import) and step 3 (output builder)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pandas as pd
from PySide6 import QtCore, QtGui, QtWidgets

from .. import qsettings

from .. import output as OUT
from .tables import DataTable

Qt = QtCore.Qt


# =============================================================================== helpers
class InfoBanner(QtWidgets.QFrame):
    """Short explanation at the top of a page ("what happens here?"). Can be hidden."""

    def __init__(self, key, title, html, parent=None):
        super().__init__(parent)
        self.key = key
        self.setObjectName("banner")
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 8, 8)
        ico = QtWidgets.QLabel("ℹ")
        ico.setObjectName("bannerIcon")
        ico.setAlignment(Qt.AlignTop)
        lay.addWidget(ico)
        txt = QtWidgets.QLabel(f"<b>{title}</b><br>{html}")
        txt.setWordWrap(True)
        txt.setTextFormat(Qt.RichText)
        lay.addWidget(txt, 1)
        close = QtWidgets.QToolButton()
        close.setText("✕")
        close.setToolTip("Hide this explanation (Help ▸ Show page explanations brings it back)")
        close.setAutoRaise(True)
        close.clicked.connect(self.dismiss)
        lay.addWidget(close, 0, Qt.AlignTop)
        self.setVisible(qsettings().value(f"banner_hidden/{key}", "false") not in (True, "true"))

    def dismiss(self):
        qsettings().setValue(f"banner_hidden/{self.key}", "true")
        self.hide()


def help_text(widget, text):
    """Text for the help mode ("?" button / Shift+F1) and as tooltip."""
    widget.setWhatsThis(f"<div style='max-width:380px'>{text}</div>")
    if not widget.toolTip():
        widget.setToolTip(QtGui.QTextDocumentFragment.fromHtml(text).toPlainText()[:220])
    return widget


def step_button(text, primary=False):
    b = QtWidgets.QPushButton(text)
    if primary:
        b.setObjectName("primary")
    b.setMinimumHeight(32)
    return b


# =============================================================================== step 1: import
class ImportPage(QtWidgets.QWidget):
    COLS = ["Use", "Name", "Time point", "Divide by", "Fields / well", "Objects", "Wells", "File"]

    def __init__(self, main):
        super().__init__()
        self.main = main
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(10)
        lay.addWidget(InfoBanner(
            "import", "Step 1 – Import data",
            "Load the <i>raw data</i> from IN Cell Developer (.XLS, also .xlsx / .csv). Every file is one "
            "<b>data set</b> = one plate. Check <b>Name</b> and <b>Time point</b> in the table "
            "(e.g. 48h, 65h – read from the file name). PLATO detects the missing decimal point "
            "(197151 instead of 197.151 µm²) automatically: column <i>Divide by</i> = 1000."))
        drop = QtWidgets.QPushButton("⬇   Click here to import IN Cell files – or drop them anywhere on the window")
        drop.setObjectName("dropzone")
        drop.setMinimumHeight(70)
        drop.clicked.connect(main.import_files)
        help_text(drop, "<b>Import</b><br>Opens the file dialog. You can choose several files at once "
                        "(e.g. all plates of an experiment). Or simply drag the files onto the "
                        "PLATO window.")
        lay.addWidget(drop)
        self.table = QtWidgets.QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(len(self.COLS) - 1, QtWidgets.QHeaderView.Stretch)
        self.table.itemChanged.connect(self._changed)
        help_text(self.table, "<b>Data sets</b><br>One row per imported file.<br>"
                              "• <b>Use</b>: unticked = the data set is ignored everywhere.<br>"
                              "• <b>Name</b> and <b>Time point</b>: double-click to change. Same time point "
                              "= the data sets are combined (e.g. two plates at 48h).<br>"
                              "• <b>Divide by</b>: all measurements are divided by this number (1000 corrects "
                              "the export error).<br>• <b>Fields / well</b>: number of imaged fields per well "
                              "(for 'Count per field').")
        lay.addWidget(self.table, 1)
        bar = QtWidgets.QHBoxLayout()
        rm = QtWidgets.QPushButton("Remove selected")
        rm.clicked.connect(self._remove)
        bar.addWidget(rm)
        bar.addStretch(1)
        nxt = step_button("Next: assign samples  →", primary=True)
        nxt.clicked.connect(lambda: main.go_step(1))
        bar.addWidget(nxt)
        lay.addLayout(bar)
        self._busy = False

    def refresh(self):
        self._busy = True
        p = self.main.project
        self.table.setRowCount(len(p.datasets))
        for r, d in enumerate(p.datasets):
            vals = ["", d.name, d.timepoint, f"{d.divisor:g}", str(d.fields_per_well),
                    f"{int(d.objects_raw['_n'].sum()):,}".replace(",", "."), str(len(d.imaged_wells)),
                    Path(d.source).name]
            for c, v in enumerate(vals):
                it = QtWidgets.QTableWidgetItem(v)
                if c == 0:
                    it.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    it.setCheckState(Qt.Checked if d.include else Qt.Unchecked)
                elif c in (1, 2, 3, 4):
                    it.setFlags(Qt.ItemIsEditable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                else:
                    it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                if c == 7:
                    it.setToolTip(d.source)
                it.setData(Qt.UserRole, d.name)
                self.table.setItem(r, c, it)
        self._busy = False

    def _changed(self, it):
        if self._busy:
            return
        p = self.main.project
        d = p.dataset(it.data(Qt.UserRole))
        if d is None:
            return
        c, t = it.column(), it.text().strip()
        try:
            with self.main.edit():
                if c == 0:
                    d.include = it.checkState() == Qt.Checked
                elif c == 1 and t and t != d.name:
                    if p.dataset(t):
                        raise ValueError(f"A data set called '{t}' already exists.")
                    if self.main.layout_tab.ds_name == d.name:
                        self.main.layout_tab.ds_name = t
                    d.name = t
                elif c == 2:
                    d.timepoint = t
                elif c == 3:
                    d.divisor = max(float(t.replace(",", ".")), 1e-12)
                elif c == 4:
                    d.fields_per_well = max(int(float(t.replace(",", "."))), 1)
        except ValueError as e:
            QtWidgets.QMessageBox.warning(self, "Data set", str(e) or "Please enter a number.")
            QtCore.QTimer.singleShot(0, self.refresh)

    def _remove(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        names = [self.table.item(r, 1).data(Qt.UserRole) for r in rows]
        if not names:
            return
        if QtWidgets.QMessageBox.question(self, "Remove", f"Remove {', '.join(names)} from the project?\n"
                                          "(The files are not touched; Ctrl+Z undoes it.)") != QtWidgets.QMessageBox.Yes:
            return
        with self.main.edit():
            p = self.main.project
            p.datasets = [d for d in p.datasets if d.name not in names]


# =============================================================================== step 3: output builder
VALUE_HELP = {
    "count": "Number of objects – sum over all wells of the group, after the filters and without "
             "excluded wells.",
    "count_well": "Mean number of objects per well (sum ÷ number of wells). Fairer than the sum when wells "
                  "were excluded.",
    "count_field": "Objects per imaged field (sum ÷ fields of all wells).",
    "wells": "Number of wells that go into the value.",
    "datasets": "Number of data sets (plates) that were combined.",
    "median": "Median size (chosen measure) of all single objects of the group.",
    "mean": "Mean size of all single objects.",
    "sd": "Standard deviation of the single objects.",
    "sem": "Standard error of the mean (SD ÷ √n).",
    "cv": "Coefficient of variation in % (SD ÷ mean × 100).",
    "min": "Smallest value.", "max": "Largest value.",
    "q1": "25 % quartile.", "q3": "75 % quartile.",
    "pct_median": "Median relative to the control sample (★) at the same time point / in the same data set, in %.",
    "pct_count_well": "Count per well relative to the control sample, in %.",
    "pct_count": "Count relative to the control sample, in %.",
    "d_count": "Difference of the count between time point B and A (B − A). Only with 'One row per sample'.",
    "d_count_well": "Difference of the count per well (B − A).",
    "r_count": "Count B in % of A (B ÷ A × 100).",
    "d_median": "Difference of the medians (B − A).",
    "r_median": "Median B in % of A.",
}


class OutputPage(QtWidgets.QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self._loading = False
        self.cfg = OUT.normalize(None)
        outer = QtWidgets.QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ------------------------------------------------ left: configuration
        cfgw = QtWidgets.QWidget()
        cv = QtWidgets.QVBoxLayout(cfgw)
        cv.setContentsMargins(12, 10, 10, 10)
        cv.setSpacing(8)

        gb = QtWidgets.QGroupBox("TEMPLATE")
        g = QtWidgets.QVBoxLayout(gb)
        self.preset = QtWidgets.QComboBox()
        help_text(self.preset, "<b>Template</b><br>Built-in or saved output settings. "
                               "Choose a template and adjust it as you like.")
        g.addWidget(self.preset)
        h = QtWidgets.QHBoxLayout()
        b_save = QtWidgets.QPushButton("Save as template…")
        b_save.clicked.connect(self.save_preset)
        help_text(b_save, "Saves the current settings under a name – they are then available in every "
                          "project.")
        b_del = QtWidgets.QPushButton("Delete")
        b_del.clicked.connect(self.delete_preset)
        h.addWidget(b_save, 1)
        h.addWidget(b_del)
        g.addLayout(h)
        cv.addWidget(gb)

        gb = QtWidgets.QGroupBox("WHAT IS ONE ROW?")
        g = QtWidgets.QFormLayout(gb)
        self.rows = QtWidgets.QComboBox()
        for k, label in OUT.ROWS.items():
            self.rows.addItem(label, k)
        help_text(self.rows, "<b>Rows</b><br>• <b>Per sample</b>: all plates of the same sample together; "
                             "time points as separate columns possible, Δ between time points.<br>"
                             "• <b>Per sample and time point</b>: one row per time point.<br>"
                             "• <b>Per sample and data set</b>: every plate (replicate) separately – "
                             "order and one table per replicate can be chosen below.<br>"
                             "• <b>Per well</b>: to check single wells.")
        g.addRow(self.rows)
        self.tp_cols = QtWidgets.QCheckBox("One column per time point")
        help_text(self.tp_cols, "Every value appears once per time point, side by side "
                                "(e.g. 'Median · 48h', 'Median · 65h').")
        g.addRow(self.tp_cols)
        self.tp_order = QtWidgets.QComboBox()
        self.tp_order.addItem("Order: by value (Median 48h, 65h …)", "value")
        self.tp_order.addItem("Order: by time point (48h: Median, Count …)", "timepoint")
        help_text(self.tp_order, "Order of the time point columns.")
        g.addRow(self.tp_order)
        h = QtWidgets.QHBoxLayout()
        self.tp_a = QtWidgets.QComboBox()
        self.tp_b = QtWidgets.QComboBox()
        h.addWidget(QtWidgets.QLabel("Δ from"))
        h.addWidget(self.tp_a, 1)
        h.addWidget(QtWidgets.QLabel("to"))
        h.addWidget(self.tp_b, 1)
        self.tp_box = QtWidgets.QWidget()
        self.tp_box.setLayout(h)
        h.setContentsMargins(0, 0, 0, 0)
        help_text(self.tp_box, "<b>Change between two time points</b><br>For the Δ and B/A values: "
                               "B − A or B ÷ A. Example: from 48h to 65h.")
        g.addRow(self.tp_box)
        self.rep_order = QtWidgets.QComboBox()
        for k, label in OUT.ORDER.items():
            self.rep_order.addItem(label, k)
        help_text(self.rep_order, "<b>Order of the replicates</b><br>• <b>Sample by sample</b>: "
                                  "A·R1, A·R2, B·R1, B·R2 …<br>• <b>Replicate by replicate</b>: first R1 with "
                                  "all samples, then R2 with all samples – so the replicates can be "
                                  "processed one after another.")
        g.addRow("Order", self.rep_order)
        self.split = QtWidgets.QComboBox()
        for k, label in OUT.SPLIT.items():
            self.split.addItem(label, k)
        help_text(self.split, "<b>One table per replicate</b><br>Every replicate (data set) as its own "
                              "table with all samples – below each other or side by side, each with a "
                              "heading. In an Excel file every replicate also gets its own "
                              "sheet.")
        g.addRow("Replicates", self.split)
        cv.addWidget(gb)

        gb = QtWidgets.QGroupBox("WHICH VALUES?")
        g = QtWidgets.QVBoxLayout(gb)
        hint = QtWidgets.QLabel("Tick = column · drag = order · double-click = own name", objectName="hint")
        hint.setWordWrap(True)
        g.addWidget(hint)
        h = QtWidgets.QHBoxLayout()
        h.addWidget(QtWidgets.QLabel("Size measure"))
        self.measure = QtWidgets.QComboBox()
        help_text(self.measure, "Measurement for median, mean, SD … (e.g. Area in µm²).")
        h.addWidget(self.measure, 1)
        g.addLayout(h)
        self.values = QtWidgets.QListWidget()
        self.values.setDragDropMode(QtWidgets.QAbstractItemView.InternalMove)
        self.values.setMinimumHeight(250)
        help_text(self.values, "<b>Columns</b><br>Tick = the column appears. Drag = change the order. "
                               "Double-click = own column name (leave empty for the default name). "
                               "Grey entries need another row setting (Δ only with 'per sample').")
        g.addWidget(self.values)
        cv.addWidget(gb)

        gb = QtWidgets.QGroupBox("SAMPLES")
        g = QtWidgets.QVBoxLayout(gb)
        self.samples = QtWidgets.QListWidget()
        self.samples.setMaximumHeight(140)
        help_text(self.samples, "Which samples appear in the output. Order = order in the "
                                "sample list on the left (change it there by dragging).")
        g.addWidget(self.samples)
        cv.addWidget(gb)

        gb = QtWidgets.QGroupBox("NUMBER FORMAT")
        g = QtWidgets.QFormLayout(gb)
        self.decimal = QtWidgets.QComboBox()
        self.decimal.addItem("Comma  –  209,199  (German Excel)", ",")
        self.decimal.addItem("Point  –  209.199", ".")
        help_text(self.decimal, "<b>Decimal separator</b><br>Comma for German Excel / Prism. "
                                "Applies to copying and CSV. Excel files (.xlsx) always contain real numbers.")
        g.addRow("Decimal separator", self.decimal)
        self.decimals = QtWidgets.QSpinBox(minimum=-1, maximum=8)
        self.decimals.setSpecialValueText("Automatic")
        help_text(self.decimals, "Number of decimals. 'Automatic' = as many as useful.")
        g.addRow("Decimals", self.decimals)
        self.unit = QtWidgets.QCheckBox("Measure and unit in column names")
        help_text(self.unit, "e.g. 'Median Area (µm²)' instead of just 'Median'.")
        g.addRow(self.unit)
        self.header = QtWidgets.QCheckBox("Header row")
        help_text(self.header, "Copy / save the first row with the column names too.")
        g.addRow(self.header)
        self.transpose = QtWidgets.QCheckBox("Swap rows and columns")
        help_text(self.transpose, "Samples as columns instead of rows (e.g. for Prism column tables).")
        g.addRow(self.transpose)
        self.empty = QtWidgets.QLineEdit()
        self.empty.setPlaceholderText("(empty)")
        self.empty.setMaximumWidth(120)
        help_text(self.empty, "Text for missing values, e.g. empty, 'NA' or '-'.")
        g.addRow("Missing values", self.empty)
        cv.addWidget(gb)
        cv.addStretch(1)

        sc = QtWidgets.QScrollArea()
        sc.setWidget(cfgw)
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setFixedWidth(440)
        outer.addWidget(sc)

        # ------------------------------------------------ right: preview + output
        right = QtWidgets.QWidget()
        rv = QtWidgets.QVBoxLayout(right)
        rv.setContentsMargins(14, 10, 14, 10)
        rv.addWidget(InfoBanner(
            "output", "Step 3 – Set the output",
            "On the left you set <b>what one row is</b> and <b>which values</b> appear as columns; "
            "on the right you see the result at once, exactly as it is copied or saved. "
            "<b>Copy for Excel</b> and paste it in Excel with Ctrl+V. Save good settings as a template."))
        self.preview = DataTable(search=False, title="Preview")
        help_text(self.preview, "<b>Preview</b><br>Exactly this table is copied or saved.")
        rv.addWidget(self.preview, 1)
        self.note = QtWidgets.QLabel("", objectName="hint")
        self.note.setWordWrap(True)
        rv.addWidget(self.note)
        bar = QtWidgets.QHBoxLayout()
        b = step_button("⧉  Copy for Excel", primary=True)
        b.clicked.connect(self.copy)
        help_text(b, "Copies the table to the clipboard – paste it in Excel or Prism with Ctrl+V.")
        bar.addWidget(b)
        b = step_button("Save as Excel (.xlsx)…")
        b.clicked.connect(lambda: self.save("xlsx"))
        help_text(b, "Saves as an Excel file with real numbers (decimals as cell format).")
        bar.addWidget(b)
        b = step_button("Save as CSV…")
        b.clicked.connect(lambda: self.save("csv"))
        help_text(b, "Text file; with a decimal comma the columns are separated by ';' "
                     "(so German Excel opens it correctly right away).")
        bar.addWidget(b)
        bar.addStretch(1)
        rv.addLayout(bar)
        outer.addWidget(right, 1)

        for cb in cfgw.findChildren(QtWidgets.QComboBox):
            cb.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(6)
        # signals
        for w in (self.rows, self.tp_order, self.tp_a, self.tp_b, self.measure, self.decimal,
                  self.rep_order, self.split):
            w.currentIndexChanged.connect(self._ui_changed)
        for w in (self.tp_cols, self.unit, self.header, self.transpose):
            w.toggled.connect(self._ui_changed)
        self.decimals.valueChanged.connect(self._ui_changed)
        self.empty.textChanged.connect(self._ui_changed)
        self.values.itemChanged.connect(self._ui_changed)
        self.values.model().rowsMoved.connect(self._ui_changed)
        self.values.itemDoubleClicked.connect(self._rename)
        self.samples.itemChanged.connect(self._ui_changed)
        self.preset.activated.connect(self._preset_chosen)
        self.timer = QtCore.QTimer(self, singleShot=True, interval=120, timeout=self.update_preview)

    # ------------------------------------------------------------------ presets
    def _user_presets(self):
        try:
            return json.loads(qsettings().value("output_presets", "[]") or "[]")
        except Exception:
            return []

    def _fill_presets(self, current=None):
        self.preset.blockSignals(True)
        self.preset.clear()
        self.preset.addItem("— current settings —", None)
        for p in OUT.PRESETS:
            self.preset.addItem(p["name"], ("builtin", p["name"]))
        for p in self._user_presets():
            self.preset.addItem("★ " + p["name"], ("user", p["name"]))
        i = self.preset.findText(current) if current else 0
        self.preset.setCurrentIndex(max(i, 0))
        self.preset.blockSignals(False)

    def _preset_chosen(self, i):
        d = self.preset.itemData(i)
        if not d:
            return
        src = OUT.PRESETS if d[0] == "builtin" else self._user_presets()
        p = next((x for x in src if x["name"] == d[1]), None)
        if p:
            keep = {k: self.cfg.get(k) for k in ("decimal",)} if d[0] == "builtin" else {}
            cfg = OUT.normalize(p)
            cfg.update({k: v for k, v in keep.items() if v})
            self.load(cfg)
            self._store()
            self.update_preview()

    def save_preset(self):
        name, ok = QtWidgets.QInputDialog.getText(self, "Save template", "Name of the template:",
                                                  text=self.cfg.get("name", ""))
        if not ok or not name.strip():
            return
        cfg = dict(self.read(), name=name.strip())
        lst = [p for p in self._user_presets() if p["name"] != cfg["name"]] + [cfg]
        qsettings().setValue("output_presets", json.dumps(lst))
        self._fill_presets("★ " + cfg["name"])
        self.main.status(f"Template '{cfg['name']}' saved.")

    def delete_preset(self):
        d = self.preset.currentData()
        if not d or d[0] != "user":
            self.main.status("Only your own templates (★) can be deleted.")
            return
        lst = [p for p in self._user_presets() if p["name"] != d[1]]
        qsettings().setValue("output_presets", json.dumps(lst))
        self._fill_presets()

    # ------------------------------------------------------------------ config <-> UI
    def load(self, cfg):
        self._loading = True
        self.cfg = OUT.normalize(cfg)
        c = self.cfg
        p = self.main.project
        self.rows.setCurrentIndex(max(self.rows.findData(c["rows"]), 0))
        self.tp_cols.setChecked(c["tp_columns"])
        self.tp_order.setCurrentIndex(max(self.tp_order.findData(c["tp_order"]), 0))
        self.rep_order.setCurrentIndex(max(self.rep_order.findData(c.get("order", "sample")), 0))
        self.split.setCurrentIndex(max(self.split.findData(c.get("split", "off")), 0))
        tps = p.timepoints()
        for combo, val, default in ((self.tp_a, c["tp_a"], tps[0] if tps else ""),
                                    (self.tp_b, c["tp_b"], tps[-1] if tps else "")):
            combo.clear()
            combo.addItems(tps)
            i = combo.findText(val or default)
            combo.setCurrentIndex(i if i >= 0 else max(combo.findText(default), 0))
        self.measure.clear()
        self.measure.addItem("same as toolbar", "")
        for m in p.measures():
            self.measure.addItem(m.label, m.key)
        self.measure.setCurrentIndex(max(self.measure.findData(c.get("measure", "")), 0))
        self.values.clear()
        chosen = {v["id"]: v for v in c["values"]}
        order = [v["id"] for v in c["values"]] + [k for k in OUT.VALUES if k not in chosen]
        for vid in order:
            v = chosen.get(vid, {"id": vid, "label": ""})
            it = QtWidgets.QListWidgetItem()
            it.setData(Qt.UserRole, vid)
            it.setData(Qt.UserRole + 1, v.get("label", ""))
            it.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled)
            it.setCheckState(Qt.Checked if vid in chosen else Qt.Unchecked)
            it.setToolTip(VALUE_HELP.get(vid, ""))
            self.values.addItem(it)
        self._label_items()
        self.samples.clear()
        sel = set(c["samples"])
        for g in p.group_order():
            it = QtWidgets.QListWidgetItem(g)
            it.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            it.setCheckState(Qt.Checked if (not sel or g in sel) else Qt.Unchecked)
            from .mainwindow import color_icon
            it.setIcon(color_icon(p.color(g)))
            self.samples.addItem(it)
        self.decimal.setCurrentIndex(max(self.decimal.findData(c["decimal"]), 0))
        self.decimals.setValue(c["decimals"])
        self.unit.setChecked(c["unit_in_header"])
        self.header.setChecked(c["header"])
        self.transpose.setChecked(c["transpose"])
        self.empty.setText(c["empty"])
        self._loading = False
        self._sync()

    def _label_items(self):
        c = self.cfg
        p = self.main.project
        m = c.get("measure") or self.main.current_measure()
        ml = p.measure_label(m) if m else ""
        tps = p.timepoints()
        a = self.tp_a.currentText() or (tps[0] if tps else "A")
        b = self.tp_b.currentText() or (tps[-1] if tps else "B")
        self.values.blockSignals(True)
        for i in range(self.values.count()):
            it = self.values.item(i)
            vid = it.data(Qt.UserRole)
            own = it.data(Qt.UserRole + 1)
            std = OUT.value_label(vid, c, ml, a, b)
            it.setText(f"{own}   ← {std}" if own else std)
            ok = OUT.available(vid, c)
            f = it.font()
            f.setItalic(not ok)
            it.setFont(f)
            it.setForeground(QtGui.QBrush(QtGui.QColor("#e1e1e1" if ok else "#777777")))
        self.values.blockSignals(False)

    def read(self):
        vals = []
        for i in range(self.values.count()):
            it = self.values.item(i)
            if it.checkState() == Qt.Checked:
                vals.append({"id": it.data(Qt.UserRole), "label": it.data(Qt.UserRole + 1) or ""})
        samples = [self.samples.item(i).text() for i in range(self.samples.count())
                   if self.samples.item(i).checkState() == Qt.Checked]
        if len(samples) == self.samples.count():
            samples = []
        self.cfg.update({
            "rows": self.rows.currentData(), "tp_columns": self.tp_cols.isChecked(),
            "tp_order": self.tp_order.currentData(), "tp_a": self.tp_a.currentText(),
            "tp_b": self.tp_b.currentText(), "measure": self.measure.currentData() or "",
            "values": vals, "samples": samples, "decimal": self.decimal.currentData(),
            "decimals": self.decimals.value(),
            "unit_in_header": self.unit.isChecked(), "header": self.header.isChecked(),
            "transpose": self.transpose.isChecked(), "empty": self.empty.text(),
            "order": self.rep_order.currentData(), "split": self.split.currentData()})
        return copy.deepcopy(self.cfg)

    def _sync(self):
        sample_rows = self.rows.currentData() == "sample"
        n_tp = len(self.main.project.timepoints())
        self.tp_cols.setEnabled(sample_rows)
        self.tp_order.setEnabled(sample_rows and self.tp_cols.isChecked() and n_tp > 1)
        self.tp_box.setEnabled(sample_rows and n_tp > 1)
        rows = self.rows.currentData()
        self.split.setEnabled(rows in ("sample_ds", "well"))
        self.rep_order.setEnabled(rows == "sample_ds" and self.split.currentData() == "off")
        for w in (self.split, self.rep_order):
            w.setToolTip("" if w.isEnabled() else "Only with 'one row per sample and data set'"
                         + (" or 'one row per well'" if w is self.split else ""))

    def _ui_changed(self, *a):
        if self._loading:
            return
        self.read()
        self._sync()
        self._label_items()
        if self.preset.currentIndex() != 0:
            self.preset.blockSignals(True)
            self.preset.setCurrentIndex(0)
            self.preset.blockSignals(False)
        self._store()
        self.timer.start()

    def _rename(self, it):
        vid = it.data(Qt.UserRole)
        old = it.data(Qt.UserRole + 1) or ""
        p = self.main.project
        m = self.cfg.get("measure") or self.main.current_measure()
        std = OUT.value_label(vid, self.cfg, p.measure_label(m) if m else "")
        name, ok = QtWidgets.QInputDialog.getText(self, "Column name",
                                                  f"Own name for '{std}' (empty = standard name):", text=old)
        if ok:
            it.setData(Qt.UserRole + 1, name.strip())
            it.setCheckState(Qt.Checked)
            self._ui_changed()

    def _store(self):
        self.main.project.ui["output"] = copy.deepcopy(self.cfg)
        self.main.set_dirty(True)

    # ------------------------------------------------------------------ refresh / output
    def refresh(self):
        self._fill_presets(self.preset.currentText() if self.preset.count() else None)
        cfg = self.main.project.ui.get("output")
        if not cfg:
            cfg = OUT.normalize(OUT.PRESETS[0])
            cfg["decimal"] = self.main.decimal_sep()
        self.load(cfg)
        self.update_preview()

    def _table(self):
        cfg = self.read()
        m = cfg.get("measure") or self.main.current_measure()
        return OUT.build_table(self.main.project, cfg, m), cfg

    def update_preview(self):
        p = self.main.project
        if not p.datasets:
            self.preview.set_frame(pd.DataFrame())
            self.note.setText("No data yet – step 1: import IN Cell files.")
            return
        if not p.group_order():
            self.preview.set_frame(pd.DataFrame())
            self.note.setText("No samples yet – step 2: assign wells to samples on the plate.")
            return
        try:
            df, cfg = self._table()
            self.preview.model.bold_rows = set(df.attrs.get("bold_rows", ()))
            self.preview.set_frame(OUT.format_table(df, cfg))
            tps = p.timepoints()
            blocks = df.attrs.get("blocks")
            notes = ([f"{len(blocks)} replicates, one table each "
                      f"({'side by side' if cfg.get('split') == 'side' else 'below each other'}"
                      "; Excel: one sheet per replicate)."] if blocks else
                     [f"{len(df)} rows × {len(df.columns)} columns."])
            if any(OUT.VALUES[v['id']][2] == 'pct' for v in cfg["values"]) and not p.control:
                notes.append("'% of control' needs a control sample (toolbar ▸ Control).")
            if any(OUT.VALUES[v['id']][2] == 'delta' for v in cfg["values"]):
                if cfg["rows"] != "sample":
                    notes.append("Δ values are only shown with 'one row per sample'.")
                elif len(tps) < 2:
                    notes.append("Δ values need two time points (step 1: column 'Time point').")
            if p.filters and any(f.enabled for f in p.filters):
                notes.append("Object filters are active (toolbar ▸ Filters).")
            self.note.setText("  ".join(notes))
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.preview.set_frame(pd.DataFrame({"Error": [str(e)]}))

    def copy(self):
        df, cfg = self._table()
        QtWidgets.QApplication.clipboard().setText(OUT.to_clipboard_text(df, cfg))
        blocks = df.attrs.get("blocks")
        self.main.status(f"Copied {len(blocks)} replicate tables – paste into Excel with Ctrl+V."
                         if blocks else f"Copied {len(df)} rows – paste into Excel with Ctrl+V.")

    def save(self, kind):
        df, cfg = self._table()
        base = self.main.project.path.stem if self.main.project.path else "PLATO_output"
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Save output", str(self.main.last_dir() / f"{base}.{kind}"),
            "Excel (*.xlsx)" if kind == "xlsx" else "CSV (*.csv)")
        if not path:
            return
        self.main.remember_dir(path)
        try:
            if kind == "xlsx":
                OUT.write_excel(df, cfg, path)
            else:
                OUT.write_csv(df, cfg, path)
        except PermissionError:
            QtWidgets.QMessageBox.warning(self, "Save", "The file is open in Excel – close it and try again.")
            return
        self.main.status(f"Saved {path}")
        if QtWidgets.QMessageBox.question(self, "Saved", "Open the file now?") == QtWidgets.QMessageBox.Yes:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(path))
