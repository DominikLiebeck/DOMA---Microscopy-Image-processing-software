"""pandas DataFrame table view with sorting, text filter, copy (Excel/Prism-ready)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
from PySide6 import QtCore, QtGui, QtWidgets

Qt = QtCore.Qt

# Decimal separator for display, clipboard and CSV: "," (German Excel / Prism) or "."
DECIMAL = ","


def set_decimal(sep):
    global DECIMAL
    DECIMAL = "," if sep == "," else "."


def loc(text: str) -> str:
    """Apply the chosen decimal separator to a number written with a point."""
    return text.replace(".", ",") if DECIMAL == "," else text


def fmt(v):
    return loc(_fmt(v)) if isinstance(v, (float, np.floating)) else _fmt(v)


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, (bool, np.bool_)):
        return "yes" if v else ""
    if isinstance(v, (int, np.integer)):
        return str(int(v))
    if isinstance(v, (float, np.floating)):
        if not math.isfinite(v):
            return ""
        if float(v).is_integer() and abs(v) < 1e12:
            return str(int(v))
        a = abs(v)
        if a >= 1e5:
            return f"{v:.1f}"
        if a >= 100:
            return f"{v:.3f}".rstrip("0").rstrip(".")
        if a >= 1:
            return f"{v:.4f}".rstrip("0").rstrip(".")
        return f"{v:.4g}"
    return str(v)


def clip_text(v):
    """Full precision text for the clipboard, with the chosen decimal separator (see DECIMAL)."""
    if v is None:
        return ""
    if isinstance(v, (float, np.floating)):
        if not math.isfinite(v):
            return ""
        return loc(repr(float(v))) if not float(v).is_integer() else str(int(v))
    if isinstance(v, (bool, np.bool_)):
        return "TRUE" if v else "FALSE"
    return str(v)


class DataFrameModel(QtCore.QAbstractTableModel):
    def __init__(self, df: pd.DataFrame | None = None, parent=None):
        super().__init__(parent)
        self._df = pd.DataFrame()
        self._vals = np.empty((0, 0), object)
        self.color_col = None          # column whose cell gets a color chip
        self.color_fn = None
        self.bold_rows = set()
        if df is not None:
            self.set_frame(df)

    def set_frame(self, df: pd.DataFrame):
        self.beginResetModel()
        self._df = df.reset_index(drop=True) if df is not None else pd.DataFrame()
        self._vals = self._df.to_numpy(dtype=object) if len(self._df.columns) else np.empty((0, 0), object)
        self.endResetModel()

    def frame(self):
        return self._df

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else self._vals.shape[0]

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else self._vals.shape[1] if self._vals.ndim == 2 else 0

    def data(self, idx, role=Qt.DisplayRole):
        if not idx.isValid():
            return None
        v = self._vals[idx.row(), idx.column()]
        if role == Qt.DisplayRole:
            return fmt(v)
        if role == Qt.UserRole:
            return v
        if role == Qt.TextAlignmentRole:
            if isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, (bool, np.bool_)):
                return int(Qt.AlignRight | Qt.AlignVCenter)
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        if role == Qt.DecorationRole and self.color_fn and self._df.columns[idx.column()] == self.color_col:
            c = self.color_fn(v)
            if c:
                pm = QtGui.QPixmap(10, 10)
                pm.fill(QtGui.QColor(c))
                return pm
        if role == Qt.FontRole and idx.row() in self.bold_rows:
            f = QtGui.QFont()
            f.setBold(True)
            return f
        return None

    def headerData(self, section, orient, role=Qt.DisplayRole):
        if role != Qt.DisplayRole:
            return None
        if orient == Qt.Horizontal:
            return str(self._df.columns[section]) if section < len(self._df.columns) else None
        return str(section + 1)


class SortProxy(QtCore.QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.setFilterKeyColumn(-1)
        self._text = ""

    def set_text(self, t):
        self._text = t.strip().lower()
        self.invalidateFilter()

    def filterAcceptsRow(self, r, parent):
        if not self._text:
            return True
        m = self.sourceModel()
        for c in range(m.columnCount()):
            if self._text in str(m.data(m.index(r, c), Qt.DisplayRole)).lower():
                return True
        return False

    def lessThan(self, a, b):
        va = self.sourceModel().data(a, Qt.UserRole)
        vb = self.sourceModel().data(b, Qt.UserRole)
        try:
            fa = float(va)
            fb = float(vb)
            if math.isnan(fa):
                return False
            if math.isnan(fb):
                return True
            return fa < fb
        except (TypeError, ValueError):
            return str(va) < str(vb)


class DataTable(QtWidgets.QWidget):
    """Table + search field + copy/export buttons."""

    def __init__(self, parent=None, search=True, title=None):
        super().__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.bar = QtWidgets.QHBoxLayout()
        self.bar.setSpacing(6)
        self.search = QtWidgets.QLineEdit(placeholderText="Search…")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(240)
        self.count = QtWidgets.QLabel("", objectName="hint")
        self.title = QtWidgets.QLabel(title or "", objectName="h2")
        self.bar.addWidget(self.title)
        self.bar.addStretch(1)
        self.bar.addWidget(self.count)
        if search:
            self.bar.addWidget(self.search)
        lay.addLayout(self.bar)
        self.model = DataFrameModel()
        self.proxy = SortProxy()
        self.proxy.setSourceModel(self.model)
        self.view = QtWidgets.QTableView()
        self.view.setModel(self.proxy)
        self.view.setSortingEnabled(True)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectItems)
        self.view.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.view.verticalHeader().setDefaultSectionSize(24)
        self.view.verticalHeader().setVisible(False)
        self.view.horizontalHeader().setHighlightSections(False)
        self.view.horizontalHeader().setStretchLastSection(False)
        self.view.setWordWrap(False)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.view, 1)
        self.search.textChanged.connect(self._filter)
        QtGui.QShortcut(QtGui.QKeySequence.Copy, self.view, activated=self.copy_selection)

    def set_frame(self, df: pd.DataFrame, autosize=True):
        sort_col = self.view.horizontalHeader().sortIndicatorSection()
        sort_ord = self.view.horizontalHeader().sortIndicatorOrder()
        old_cols = list(self.model.frame().columns)
        self.model.set_frame(df)
        if old_cols != list(df.columns):
            self.view.sortByColumn(-1, Qt.AscendingOrder)
            self.proxy.sort(-1)
            if autosize:
                self._autosize()
        elif 0 <= sort_col < len(df.columns):
            self.view.sortByColumn(sort_col, sort_ord)
        self._update_count()

    def _autosize(self):
        h = self.view.horizontalHeader()
        fm = self.view.fontMetrics()
        df = self.model.frame()
        for c, name in enumerate(df.columns):
            w = fm.horizontalAdvance(str(name)) + 26
            extra = 18 if name == self.model.color_col else 0
            sample = df.iloc[:200, c]
            for v in sample:
                w = max(w, fm.horizontalAdvance(fmt(v)) + 18 + extra)
            h.resizeSection(c, min(max(w, 54), 280))

    def _filter(self, t):
        self.proxy.set_text(t)
        self._update_count()

    def _update_count(self):
        n, tot = self.proxy.rowCount(), self.model.rowCount()
        self.count.setText(f"{n:,} rows" if n == tot else f"{n:,} of {tot:,} rows")

    def visible_frame(self) -> pd.DataFrame:
        df = self.model.frame()
        rows = [self.proxy.mapToSource(self.proxy.index(r, 0)).row() for r in range(self.proxy.rowCount())]
        return df.iloc[rows] if len(df.columns) else df

    def copy_selection(self):
        sel = self.view.selectionModel().selectedIndexes()
        if not sel or len(sel) == 1 and False:
            return self.copy_all()
        rows = sorted({i.row() for i in sel})
        cols = sorted({i.column() for i in sel})
        ss = {(i.row(), i.column()) for i in sel}
        lines = []
        if len(rows) > 1 or len(cols) > 1:
            lines.append("\t".join(str(self.proxy.headerData(c, Qt.Horizontal)) for c in cols))
        for r in rows:
            lines.append("\t".join(clip_text(self.proxy.data(self.proxy.index(r, c), Qt.UserRole))
                                   if (r, c) in ss else "" for c in cols))
        QtWidgets.QApplication.clipboard().setText("\n".join(lines))

    def copy_all(self):
        QtWidgets.QApplication.clipboard().setText(frame_to_tsv(self.visible_frame()))

    def _menu(self, pos):
        m = QtWidgets.QMenu(self)
        m.addAction("Copy selection", self.copy_selection)
        m.addAction("Copy whole table", self.copy_all)
        m.addSeparator()
        m.addAction("Export table…", self.export)
        m.exec(self.view.viewport().mapToGlobal(pos))

    def export(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export table", "table.xlsx",
                                                        "Excel (*.xlsx);;CSV (*.csv)")
        if not path:
            return
        df = self.visible_frame()
        if path.lower().endswith(".csv"):
            # German Excel expects ";" between columns when "," is the decimal separator
            df.to_csv(path, index=False, sep=";" if DECIMAL == "," else ",", decimal=DECIMAL,
                      encoding="utf-8-sig")
        else:
            df.to_excel(path, index=False)


def frame_to_tsv(df: pd.DataFrame, index=False) -> str:
    lines = []
    head = ([df.index.name or ""] if index else []) + [str(c) for c in df.columns]
    lines.append("\t".join(head))
    for idx, row in zip(df.index, df.itertuples(index=False)):
        cells = ([str(idx)] if index else []) + [clip_text(v) for v in row]
        lines.append("\t".join(cells))
    return "\n".join(lines)
