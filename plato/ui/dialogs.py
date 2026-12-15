"""Import, data set properties and filter dialogs."""
from __future__ import annotations

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from ..incell import ImportResult
from ..model import timepoint_from_name

Qt = QtCore.Qt


class ImportDialog(QtWidgets.QDialog):
    """Shows what was detected in an IN Cell export and lets the user adjust it."""

    def __init__(self, res: ImportResult, default_name: str, remaining: int = 0, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Import – {res.path.name}")
        self.setMinimumWidth(520)
        lay = QtWidgets.QVBoxLayout(self)
        head = QtWidgets.QLabel(f"<b>{res.path.name}</b>")
        lay.addWidget(head)
        form = QtWidgets.QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.name = QtWidgets.QLineEdit(default_name)
        self.name.setToolTip("Name of this data set, e.g. the biological replicate (R1, R2 …).")
        form.addRow("Data set name", self.name)
        self.tp = QtWidgets.QLineEdit(timepoint_from_name(res.path.stem))
        self.tp.setPlaceholderText("e.g. 48h")
        self.tp.setToolTip("Time point of this plate (read from the file name). Data sets with the same time "
                           "point are pooled in the 'Time course' tab.")
        form.addRow("Time point", self.tp)
        self.objset = QtWidgets.QComboBox()
        self.objset.addItems(list(res.object_sets))
        form.addRow("Object table", self.objset)
        self.div = QtWidgets.QDoubleSpinBox(decimals=0, minimum=1, maximum=1e9, value=res.detected_divisor)
        self.div.setToolTip("All measurements are divided by this number.\n"
                            "IN Cell exports from a PC with German number format lose the decimal point "
                            "(197.151 → 197151); the divisor 1000 corrects that.")
        form.addRow("Divide values by", self.div)
        self.fields = QtWidgets.QSpinBox(minimum=1, maximum=10000, value=res.max_field)
        self.fields.setToolTip("Number of imaged fields per well (used for objects per field).")
        form.addRow("Fields per well", self.fields)
        lay.addLayout(form)
        rep = QtWidgets.QPlainTextEdit("\n".join("• " + r for r in res.report))
        rep.setReadOnly(True)
        rep.setMaximumHeight(130)
        lay.addWidget(QtWidgets.QLabel("Detected", objectName="hint"))
        lay.addWidget(rep)
        self.apply_all = QtWidgets.QCheckBox(f"Use divisor and fields for the remaining {remaining} file(s)")
        self.apply_all.setVisible(remaining > 0)
        lay.addWidget(self.apply_all)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Import")
        bb.button(QtWidgets.QDialogButtonBox.Ok).setObjectName("primary")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def values(self):
        return {"name": self.name.text().strip() or "Data set", "object_set": self.objset.currentText(),
                "timepoint": self.tp.text().strip(),
                "divisor": self.div.value(), "fields": self.fields.value()}


class DatasetDialog(QtWidgets.QDialog):
    def __init__(self, ds, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Data set – {ds.name}")
        self.setMinimumWidth(480)
        lay = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.name = QtWidgets.QLineEdit(ds.name)
        form.addRow("Name", self.name)
        self.tp = QtWidgets.QLineEdit(ds.timepoint)
        self.tp.setPlaceholderText("e.g. 48h")
        form.addRow("Time point", self.tp)
        src = QtWidgets.QLabel(ds.source)
        src.setWordWrap(True)
        src.setObjectName("hint")
        src.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow("Source file", src)
        form.addRow("Object table", QtWidgets.QLabel(ds.object_set))
        self.div = QtWidgets.QDoubleSpinBox(decimals=0, minimum=1, maximum=1e9, value=ds.divisor)
        self.div.setSuffix(f"   (detected: {ds.detected_divisor:g})")
        form.addRow("Divide values by", self.div)
        self.fields = QtWidgets.QSpinBox(minimum=1, maximum=10000, value=ds.fields_per_well)
        form.addRow("Fields per well", self.fields)
        self.rows = QtWidgets.QSpinBox(minimum=1, maximum=32, value=ds.rows)
        self.cols = QtWidgets.QSpinBox(minimum=1, maximum=48, value=ds.cols)
        h = QtWidgets.QHBoxLayout()
        h.addWidget(self.rows)
        h.addWidget(QtWidgets.QLabel("×"))
        h.addWidget(self.cols)
        h.addStretch(1)
        form.addRow("Plate (rows × columns)", h)
        n = int(ds.objects_raw["_n"].sum())
        form.addRow("Objects", QtWidgets.QLabel(f"{n:,}  in {ds.objects_raw['Well'].nunique()} wells "
                                                f"({len(ds.imaged_wells)} imaged)"))
        self.notes = QtWidgets.QPlainTextEdit(ds.notes)
        self.notes.setPlaceholderText("Notes (e.g. infection, MOI, fixation time …)")
        self.notes.setMaximumHeight(80)
        form.addRow("Notes", self.notes)
        lay.addLayout(form)
        rep = QtWidgets.QLabel("\n".join("• " + r for r in ds.report))
        rep.setWordWrap(True)
        rep.setObjectName("hint")
        lay.addWidget(rep)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class FilterDialog(QtWidgets.QDialog):
    """Object gates: keep objects with min ≤ value ≤ max (e.g. remove debris below 30 µm²)."""

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.setWindowTitle("Object filters")
        self.setMinimumSize(640, 360)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(QtWidgets.QLabel(
            "Objects are kept only if they pass <b>all</b> enabled rules. Leave min or max empty for no limit. "
            "Filtered objects are left out of counts, statistics and graphs."))
        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["On", "Measure", "Min", "Max", "Removed"])
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        lay.addWidget(self.table, 1)
        h = QtWidgets.QHBoxLayout()
        b_add = QtWidgets.QPushButton("+ Add rule")
        b_del = QtWidgets.QPushButton("Remove rule")
        b_add.clicked.connect(lambda: self._add_row(None))
        b_del.clicked.connect(self._remove)
        h.addWidget(b_add)
        h.addWidget(b_del)
        h.addStretch(1)
        self.total = QtWidgets.QLabel("", objectName="hint")
        h.addWidget(self.total)
        lay.addLayout(h)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._all = project.objects(include_filtered=True)
        for f in project.filters:
            self._add_row(f)
        self._update()

    def _add_row(self, f):
        r = self.table.rowCount()
        self.table.insertRow(r)
        cb = QtWidgets.QCheckBox()
        cb.setChecked(True if f is None else f.enabled)
        w = QtWidgets.QWidget()
        hl = QtWidgets.QHBoxLayout(w)
        hl.setContentsMargins(8, 0, 0, 0)
        hl.addWidget(cb)
        self.table.setCellWidget(r, 0, w)
        combo = QtWidgets.QComboBox()
        for m in self.project.measures():
            combo.addItem(m.label, m.key)
        if f is not None:
            i = combo.findData(f.measure)
            combo.setCurrentIndex(max(i, 0))
        self.table.setCellWidget(r, 1, combo)
        lo = QtWidgets.QLineEdit("" if f is None or f.lo is None else f"{f.lo:g}")
        hi = QtWidgets.QLineEdit("" if f is None or f.hi is None else f"{f.hi:g}")
        for e in (lo, hi):
            e.setValidator(QtGui.QRegularExpressionValidator(
                QtCore.QRegularExpression(r"^-?\d*[.,]?\d*([eE]-?\d+)?$")))
            e.setPlaceholderText("none")
            e.textChanged.connect(self._update)
        self.table.setCellWidget(r, 2, lo)
        self.table.setCellWidget(r, 3, hi)
        self.table.setItem(r, 4, QtWidgets.QTableWidgetItem(""))
        cb.toggled.connect(self._update)
        combo.currentIndexChanged.connect(self._update)
        self._update()

    def _remove(self):
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)
            self._update()

    def rules(self):
        from ..model import Filter
        out = []
        for r in range(self.table.rowCount()):
            cb = self.table.cellWidget(r, 0).findChild(QtWidgets.QCheckBox)
            m = self.table.cellWidget(r, 1).currentData()
            lo = _f(self.table.cellWidget(r, 2).text())
            hi = _f(self.table.cellWidget(r, 3).text())
            out.append(Filter(m, lo, hi, cb.isChecked()))
        return out

    def _update(self):
        df = self._all
        keep = np.ones(len(df), bool)
        for r, f in enumerate(self.rules()):
            if f.measure not in df:
                continue
            v = df[f.measure].to_numpy(float)
            k = np.ones(len(df), bool)
            if f.lo is not None:
                k &= v >= f.lo
            if f.hi is not None:
                k &= v <= f.hi
            it = self.table.item(r, 4)
            if it:
                it.setText(f"{int((~k).sum()):,}")
            if f.enabled:
                keep &= k
        self.total.setText(f"{int(keep.sum()):,} of {len(df):,} objects kept")


def _f(t):
    t = t.strip().replace(",", ".")
    if not t:
        return None
    try:
        return float(t)
    except ValueError:
        return None
