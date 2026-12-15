"""Table viewer: shows the results of the current session (Analyze results, classification)
and every CSV file of the project folder (batch analysis, classification, line profiles …)
directly in DOMA - sortable, filterable, with column statistics and copy to Excel."""

import csv
import io
import os
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from .icons import icon

MAX_SCAN = 400              # CSV files listed from the project folder
SKIP_DIRS = {"Project_Backups", "__pycache__", ".git"}

LIVE_ANA = "live:analyze"
LIVE_CLS = "live:cls_images"
LIVE_SUM = "live:cls_summary"


# --------------------------------------------------------------------------- data
def _to_float(s):
    s = s.strip()
    if not s:
        return np.nan
    try:
        return float(s)
    except ValueError:
        pass
    if "," in s and "." not in s:           # German Excel: 1,23
        try:
            return float(s.replace(",", "."))
        except ValueError:
            pass
    if s.endswith("%"):
        try:
            return float(s[:-1].replace(",", "."))
        except ValueError:
            pass
    raise ValueError(s)


class _Semicolon(csv.excel):
    delimiter = ";"


def read_csv(path):
    """(columns, rows as lists of str). Handles BOM, ',', ';' and tab separated files."""
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = _Semicolon if sample.count(";") > sample.count(",") else csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return [], []
    cols = [c.strip() or f"Column {i + 1}" for i, c in enumerate(rows[0])]
    body = rows[1:]
    width = max([len(cols)] + [len(r) for r in body])
    cols += [f"Column {i + 1}" for i in range(len(cols), width)]
    body = [r + [""] * (width - len(r)) for r in body]
    return cols, body


class TableModel(QtCore.QAbstractTableModel):
    """Rows are kept as strings; numeric columns get a float array for sorting / statistics.
    Sorting and filtering only reorder an index array - fast for 100 000+ rows."""

    def __init__(self):
        super().__init__()
        self.cols, self.rows = [], []
        self.num = []                       # per column: float array or None
        self.idx = np.zeros(0, int)         # visible rows (sorted / filtered)
        self._search = None
        self.sort_col, self.sort_order = -1, Qt.AscendingOrder
        self.query, self.query_col = "", -1

    @staticmethod
    def _numeric(col):
        """float array if the column is numeric (<= 5 % unreadable cells), else None."""
        try:                                            # fast path: plain numbers
            return np.array([c or "nan" for c in col], dtype=float)
        except ValueError:
            pass
        filled = [c for c in col if c.strip()]
        if not filled:
            return None
        probe = filled[:400]
        bad = 0
        for c in probe:
            try:
                _to_float(c)
            except ValueError:
                bad += 1
        if bad > 0.05 * len(probe):
            return None
        vals = np.full(len(col), np.nan)
        ok = bad = 0
        for i, c in enumerate(col):
            if not c.strip():
                continue
            try:
                vals[i] = _to_float(c)
                ok += 1
            except ValueError:
                bad += 1
        return vals if ok and bad <= 0.05 * (ok + bad) else None

    def set_table(self, cols, rows, keep_view=False, strings=False):
        self.beginResetModel()
        self.cols = list(cols)
        self.rows = rows if strings else [[str(v) for v in r] for r in rows]
        n = len(self.cols)
        self.num = [self._numeric([r[j] if j < len(r) else "" for r in self.rows])
                    for j in range(n)]
        for j, v in enumerate(self.num):        # a column with only "nan" is not numeric
            if v is not None and not np.isfinite(v).any():
                self.num[j] = None
        self._search = None
        if not keep_view:
            self.sort_col, self.query, self.query_col = -1, "", -1
        if self.sort_col >= len(self.cols):
            self.sort_col = -1
        if self.query_col >= len(self.cols):
            self.query_col = -1
        self._apply()
        self.endResetModel()

    def is_numeric(self, j):
        return 0 <= j < len(self.num) and self.num[j] is not None

    def _apply(self):
        idx = np.arange(len(self.rows))
        q = self.query.strip().lower()
        if q:
            if self.query_col >= 0:
                j = self.query_col
                idx = np.array([i for i in idx if q in self.rows[i][j].lower()], int)
            else:
                if self._search is None:
                    self._search = ["\x1f".join(r).lower() for r in self.rows]
                idx = np.array([i for i in idx if q in self._search[i]], int)
        j = self.sort_col
        if 0 <= j < len(self.cols) and idx.size:
            if self.num[j] is not None:
                v = self.num[j][idx]
                order = np.argsort(np.where(np.isnan(v), np.inf, v), kind="stable")
                if self.sort_order == Qt.DescendingOrder:
                    fin = order[~np.isnan(v[order])][::-1]
                    order = np.concatenate([fin, order[np.isnan(v[order])]])
            else:
                keys = [self.rows[i][j].lower() for i in idx]
                order = np.array(sorted(range(len(keys)), key=keys.__getitem__,
                                        reverse=self.sort_order == Qt.DescendingOrder), int)
            idx = idx[order]
        self.idx = idx

    def set_filter(self, text, col=-1):
        self.beginResetModel()
        self.query, self.query_col = text, col
        self._apply()
        self.endResetModel()

    def sort(self, column, order=Qt.AscendingOrder):
        self.layoutAboutToBeChanged.emit()
        self.sort_col, self.sort_order = column, order
        self._apply()
        self.layoutChanged.emit()

    # Qt model interface
    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.idx)

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.cols)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        if role in (Qt.DisplayRole, Qt.ToolTipRole):
            r = self.rows[self.idx[index.row()]]
            j = index.column()
            return r[j] if j < len(r) else ""
        if role == Qt.TextAlignmentRole:
            return int((Qt.AlignRight if self.is_numeric(index.column()) else Qt.AlignLeft)
                       | Qt.AlignVCenter)
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            if orientation == Qt.Horizontal:
                return self.cols[section] if section < len(self.cols) else ""
            return str(int(self.idx[section]) + 1) if section < len(self.idx) else ""
        if role == Qt.ToolTipRole and orientation == Qt.Horizontal and section < len(self.cols):
            kind = "numeric" if self.is_numeric(section) else "text"
            return f"{self.cols[section]}  ({kind}) – click to sort"
        return None

    def row_values(self, view_row):
        return self.rows[self.idx[view_row]]

    def visible_table(self):
        return self.cols, [self.rows[i] for i in self.idx]


def describe(vals):
    v = np.asarray(vals, float)
    v = v[np.isfinite(v)]
    if not v.size:
        return ""
    sd = float(np.std(v, ddof=1)) if v.size > 1 else 0.0
    parts = [f"n = {v.size}", f"mean = {np.mean(v):.4g}", f"SD = {sd:.3g}",
             f"SEM = {sd / np.sqrt(v.size):.3g}", f"median = {np.median(v):.4g}",
             f"min = {v.min():.4g}", f"max = {v.max():.4g}", f"sum = {v.sum():.4g}"]
    return "   ".join(parts)


# --------------------------------------------------------------------------- window
class TableView(QtWidgets.QTableView):
    sig_copy = QtCore.Signal()

    def keyPressEvent(self, ev):
        if ev.matches(QtGui.QKeySequence.Copy):
            self.sig_copy.emit()
            return
        super().keyPressEvent(ev)


class TableViewer(QtWidgets.QWidget):
    """One window per main window (MainWindow.open_tables)."""

    def __init__(self, win, select=None):
        super().__init__(win, Qt.Window)
        self.win = win
        self.setWindowTitle("Tables")
        self.setWindowIcon(icon("table"))
        self.resize(1250, 760)
        self.current = None             # source key: live:* or file path
        self.extra_files = []           # opened via "Open CSV…"
        self._live_dirty = set()
        self.watch = QtCore.QFileSystemWatcher(self)
        self.watch.fileChanged.connect(self._file_changed)
        self._reload_timer = QtCore.QTimer(self, singleShot=True, interval=600)
        self._reload_timer.timeout.connect(lambda: self.show_source(self.current, keep_view=True))
        self._filter_timer = QtCore.QTimer(self, singleShot=True, interval=200)
        self._filter_timer.timeout.connect(self._apply_filter)

        split = QtWidgets.QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.addWidget(split)

        # ---- left: sources
        left = QtWidgets.QWidget()
        lv = QtWidgets.QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(4)
        row = QtWidgets.QHBoxLayout()
        lab = QtWidgets.QLabel("TABLES")
        lab.setObjectName("sechead")
        row.addWidget(lab)
        row.addStretch(1)
        b = QtWidgets.QToolButton()
        b.setIcon(icon("refresh", 16))
        b.setAutoRaise(True)
        b.setToolTip("Search the project folder again (F5)")
        b.clicked.connect(lambda *_: self.refresh_sources())
        row.addWidget(b)
        b = QtWidgets.QToolButton()
        b.setIcon(icon("open_file", 16))
        b.setAutoRaise(True)
        b.setToolTip("Open any CSV file (Ctrl+O)")
        b.clicked.connect(self.open_file_dialog)
        row.addWidget(b)
        lv.addLayout(row)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setIndentation(14)
        self.tree.setUniformRowHeights(True)
        self.tree.currentItemChanged.connect(self._on_tree)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        lv.addWidget(self.tree, 1)
        split.addWidget(left)

        # ---- right: table
        right = QtWidgets.QWidget()
        rv = QtWidgets.QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(4)
        top = QtWidgets.QHBoxLayout()
        self.lbl_title = QtWidgets.QLabel("")
        self.lbl_title.setObjectName("sechead")
        self.lbl_title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        top.addWidget(self.lbl_title, 1)
        self.ed_filter = QtWidgets.QLineEdit()
        self.ed_filter.setPlaceholderText("Filter rows …  (Ctrl+F)")
        self.ed_filter.setClearButtonEnabled(True)
        self.ed_filter.setMinimumWidth(180)
        self.ed_filter.textChanged.connect(lambda *_: self._filter_timer.start())
        top.addWidget(self.ed_filter)
        self.cb_col = QtWidgets.QComboBox()
        self.cb_col.setToolTip("Search in all columns or in one column")
        self.cb_col.setMinimumContentsLength(10)
        self.cb_col.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cb_col.currentIndexChanged.connect(lambda *_: self._apply_filter())
        top.addWidget(self.cb_col)
        for text, ic, fn, tip in (
                ("Graph", "chart", self.graph, "Dot / bar plot of one column per sample "
                                               "(and condition) – mean ± SD, every "
                                               "value as a dot; save as PNG / PDF / SVG"),
                ("Copy", None, self.copy, "Copy the selected cells – or the whole table "
                                          "if nothing is selected – to paste into Excel / "
                                          "Prism (Ctrl+C)"),
                ("Save as…", None, self.save_as, "Save the visible rows as CSV"),
                ("Excel", None, self.open_external, "Open the file in Excel / the default program"),
                ("", "explorer", self.show_in_folder, "Show the file in Windows Explorer")):
            b = QtWidgets.QToolButton()
            if ic:
                b.setIcon(icon(ic, 16))
            if text:
                b.setText(text)
            if ic and text:
                b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            top.addWidget(b)
            if text == "Excel":
                self.b_excel = b
            elif ic == "explorer":
                self.b_folder = b
        rv.addLayout(top)

        self.model = TableModel()
        self.view = TableView()
        self.view.setModel(self.model)
        self.view.setSortingEnabled(False)
        hh = self.view.horizontalHeader()
        hh.setSectionsClickable(True)
        hh.setSortIndicatorShown(True)
        hh.setSectionsMovable(True)
        hh.setHighlightSections(False)
        hh.sectionClicked.connect(self._on_header)
        hh.setDefaultSectionSize(90)
        hh.setResizeContentsPrecision(250)
        vh = self.view.verticalHeader()
        vh.setDefaultSectionSize(20)
        vh.setSectionResizeMode(QtWidgets.QHeaderView.Fixed)
        vh.setResizeContentsPrecision(250)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.view.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectItems)
        self.view.setWordWrap(False)
        self.view.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.view.sig_copy.connect(self.copy)
        self.view.doubleClicked.connect(self._on_double)
        self.view.selectionModel().selectionChanged.connect(lambda *_: self._update_stats())
        self.view.selectionModel().currentChanged.connect(lambda *_: self._update_stats())
        rv.addWidget(self.view, 1)
        self.placeholder = QtWidgets.QLabel("")
        self.placeholder.setAlignment(Qt.AlignCenter)
        self.placeholder.setWordWrap(True)
        self.placeholder.setStyleSheet("color: #8a8d93; font-size: 13px;")
        rv.addWidget(self.placeholder, 1)
        self.lbl_stats = QtWidgets.QLabel("")
        self.lbl_stats.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_stats.setStyleSheet("color: #bfc3c9;")
        self.lbl_stats.setWordWrap(True)
        rv.addWidget(self.lbl_stats)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([320, 930])

        for seq, fn in (("Ctrl+F", lambda: (self.ed_filter.setFocus(), self.ed_filter.selectAll())),
                        ("F5", self.refresh_sources), ("Ctrl+O", self.open_file_dialog),
                        ("Ctrl+W", self.close), ("Escape", self._escape)):
            sc = QtGui.QShortcut(QtGui.QKeySequence(seq), self)
            sc.activated.connect(fn)
        from .sysutil import fix_texts
        fix_texts(self)
        self.refresh_sources(select)

    # ------------------------------------------------------------------ sources
    def _project_dir(self):
        return Path(self.win.out_dir) if self.win.out_dir else None

    def _scan(self, root):
        found = []
        if root is None or not root.is_dir():
            return found
        for dp, dns, fns in os.walk(root):
            dns[:] = sorted(d for d in dns if d not in SKIP_DIRS and not d.startswith("."))
            for fn in fns:
                if fn.lower().endswith((".csv", ".tsv")):
                    found.append(Path(dp) / fn)
            if len(found) >= MAX_SCAN:
                break
        try:
            found.sort(key=lambda f: f.stat().st_mtime, reverse=True)
        except OSError:
            pass
        return found[:MAX_SCAN]

    def live_sources(self):
        out = []
        ana = getattr(self.win, "ana", None)
        if ana is not None:
            out.append((LIVE_ANA, f"Analyze results  ({len(ana.results)})",
                        "Results table of the Analyze mode (this session)"))
        cls = getattr(self.win, "cls", None)
        if cls is not None and (cls.labels or cls.order):
            out.append((LIVE_CLS, f"Classification – per image  ({len(cls.labels)})",
                        "Label of every image (classification_results.csv)"))
            out.append((LIVE_SUM, "Classification – per sample",
                        "Counts and percentages per sample (classification_summary.csv)"))
        return out

    def refresh_sources(self, select=None):
        """Rebuilds the list of tables and shows `select` (default: the current table)."""
        cur = select or self.current
        self.tree.blockSignals(True)
        self.tree.clear()
        bold = self.font()
        bold.setBold(True)

        def group(text, tip=""):
            g = QtWidgets.QTreeWidgetItem([text])
            g.setFlags(Qt.ItemIsEnabled)
            g.setFont(0, bold)
            g.setToolTip(0, tip)
            self.tree.addTopLevelItem(g)
            g.setExpanded(True)
            return g

        def leaf(parent, text, key, tip, ic):
            it = QtWidgets.QTreeWidgetItem([text])
            it.setData(0, Qt.UserRole, key)
            it.setToolTip(0, tip)
            it.setIcon(0, icon(ic, 16))
            parent.addChild(it)
            return it

        g = group("This session", "Tables that DOMA keeps up to date while you work")
        for key, text, tip in self.live_sources():
            leaf(g, text, key, tip, "table")
        root = self._project_dir()
        files = self._scan(root)
        if root is not None:
            g = group(f"Project folder", str(root))
            if not files:
                it = QtWidgets.QTreeWidgetItem(["(no CSV files yet)"])
                it.setFlags(Qt.NoItemFlags)
                g.addChild(it)
            by_dir = {}
            for f in files:
                try:
                    rel = f.parent.relative_to(root)
                except ValueError:
                    rel = f.parent
                by_dir.setdefault(str(rel), []).append(f)
            for d in sorted(by_dir, key=lambda s: (s != ".", s.lower())):
                parent = g if d == "." else QtWidgets.QTreeWidgetItem([d])
                if parent is not g:
                    parent.setFlags(Qt.ItemIsEnabled)
                    parent.setIcon(0, icon("folder", 16))
                    g.addChild(parent)
                    parent.setExpanded(len(by_dir) <= 6)
                for f in by_dir[d]:
                    try:
                        st = f.stat()
                        tip = (f"{f}\n{datetime.fromtimestamp(st.st_mtime):%d.%m.%Y %H:%M}"
                               f"  ·  {st.st_size / 1024:.0f} KB")
                    except OSError:
                        tip = str(f)
                    leaf(parent, f.name, str(f), tip, "table")
        extra = [f for f in self.extra_files if root is None or Path(f).resolve().parent != root]
        if extra:
            g = group("Opened files")
            for f in extra:
                leaf(g, Path(f).name, str(f), str(f), "table")
        self.tree.blockSignals(False)
        if cur is not None and self._select(cur):
            return
        if select and not select.startswith("live:") and Path(select).is_file() \
                and select not in self.extra_files:
            self.extra_files.append(select)         # a CSV outside the project folder
            return self.refresh_sources(select)
        self._select(LIVE_ANA if not files or self.win.ana.results else str(files[0]))

    def _items(self):
        it = QtWidgets.QTreeWidgetItemIterator(self.tree)
        while it.value():
            yield it.value()
            it += 1

    def _select(self, key):
        """Selects and shows a table (keeps sorting / filter if it is already shown)."""
        for it in self._items():
            if it.data(0, Qt.UserRole) == key:
                self.tree.blockSignals(True)
                self.tree.setCurrentItem(it)
                self.tree.blockSignals(False)
                self.show_source(key, keep_view=key == self.current)
                return True
        return False

    def _on_tree(self, it, _prev=None):
        if it is None:
            return
        key = it.data(0, Qt.UserRole)
        if key:
            self.show_source(key)

    def _tree_menu(self, pos):
        it = self.tree.itemAt(pos)
        key = it.data(0, Qt.UserRole) if it else None
        if not key or key.startswith("live:"):
            return
        m = QtWidgets.QMenu(self)
        m.addAction("Open in Excel / default program", lambda: _open(key))
        m.addAction(icon("explorer", 16), "Show in folder", lambda: _reveal(key))
        m.addAction("Copy path", lambda: QtWidgets.QApplication.clipboard().setText(key))
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def open_file_dialog(self):
        start = str(self._project_dir() or Path.home())
        fs, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "Open table", start,
                                                       "Tables (*.csv *.tsv *.txt);;All files (*)")
        for f in fs:
            self.open_file(f)

    def open_file(self, f):
        self.refresh_sources(select=str(Path(f)))

    # ------------------------------------------------------------------ showing
    def _live_table(self, key):
        if key == LIVE_ANA:
            return self.win.ana._table_rows()
        if key == LIVE_CLS:
            return self.win.cls.results_table()
        if key == LIVE_SUM:
            return self.win.cls.summary_table()
        return [], []

    def show_source(self, key, keep_view=False):
        if key is None:
            return
        same = key == self.current
        self.current = key
        for f in self.watch.files():
            if f != key:
                self.watch.removePath(f)
        empty = ""
        try:
            if key.startswith("live:"):
                cols, rows = self._live_table(key)
                title = {LIVE_ANA: "Analyze results", LIVE_CLS: "Classification per image",
                         LIVE_SUM: "Classification per sample"}[key]
                if not rows:
                    empty = {LIVE_ANA: "No results yet.\n\nIn Analyze mode, press "
                                       "Colocalization (C), Measure (Ctrl+M) or Count Objects – "
                                       "every result appears here.",
                             LIVE_CLS: "No image has been labeled yet.",
                             LIVE_SUM: "No image has been labeled yet."}[key]
            else:
                p = Path(key)
                QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
                try:
                    cols, rows = read_csv(p)
                finally:
                    QtWidgets.QApplication.restoreOverrideCursor()
                title = p.name
                if key not in self.watch.files():
                    self.watch.addPath(key)
                if not rows:
                    empty = "This file contains no rows."
        except Exception as e:
            cols, rows, title = [], [], Path(key).name
            empty = f"Could not read the table:\n{e}"
        keep = keep_view and same
        hh = self.view.horizontalHeader()
        state = hh.saveState() if keep else None
        vpos = self.view.verticalScrollBar().value() if keep else 0
        self.model.set_table(cols, rows, keep_view=keep, strings=not key.startswith("live:"))
        if not keep:
            self.cb_col.blockSignals(True)
            self.cb_col.clear()
            self.cb_col.addItem("All columns", -1)
            for j, c in enumerate(cols):
                self.cb_col.addItem(c, j)
            self.cb_col.blockSignals(False)
            self.ed_filter.blockSignals(True)
            self.ed_filter.clear()
            self.ed_filter.blockSignals(False)
            hh.setSortIndicator(-1, Qt.AscendingOrder)
            self._fit_columns()
        else:
            if state is not None and len(cols) == hh.count():
                hh.restoreState(state)
            self.view.verticalScrollBar().setValue(vpos)
        self.view.setVisible(bool(cols) and not (empty and not rows and not cols))
        self.placeholder.setVisible(bool(empty) and not rows)
        self.placeholder.setText(empty)
        if empty and not rows:
            self.view.setVisible(False)
        is_file = not key.startswith("live:")
        self.b_excel.setEnabled(is_file)
        self.b_folder.setEnabled(is_file)
        self._title = title
        self._update_title()
        self._update_stats()

    def _fit_columns(self):
        self.view.resizeColumnsToContents()
        hh = self.view.horizontalHeader()
        for j in range(hh.count()):
            hh.resizeSection(j, int(np.clip(hh.sectionSize(j), 50, 320)))

    def _update_title(self):
        n, m = len(self.model.rows), len(self.model.idx)
        rows = f"{n} row{'s' if n != 1 else ''}" if n == m else f"{m} of {n} rows"
        self.lbl_title.setText(f"{self._title}   ·   {rows}, {len(self.model.cols)} columns")
        self.setWindowTitle(f"Tables – {self._title}")

    def _apply_filter(self):
        self.model.set_filter(self.ed_filter.text(), self.cb_col.currentData()
                              if self.cb_col.currentData() is not None else -1)
        self._update_title()
        self._update_stats()

    def _on_header(self, j):
        if self.model.sort_col == j:
            if self.model.sort_order == Qt.AscendingOrder:
                order = Qt.DescendingOrder
            else:                               # third click: original order
                self.model.sort(-1)
                self.view.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
                return
        else:
            order = Qt.AscendingOrder
        self.model.sort(j, order)
        self.view.horizontalHeader().setSortIndicator(j, order)

    def _escape(self):
        if self.ed_filter.text():
            self.ed_filter.clear()
        else:
            self.view.clearSelection()

    def _file_changed(self, f):
        if f == self.current:
            self._reload_timer.start()
            if f not in self.watch.files() and Path(f).exists():
                self.watch.addPath(f)

    def live_changed(self):
        """Called by the controllers whenever their results change."""
        if not self.isVisible():
            return
        if self.current and self.current.startswith("live:"):
            self.show_source(self.current, keep_view=True)
        # update counts in the source list
        labels = {k: t for k, t, _ in self.live_sources()}
        for it in self._items():
            k = it.data(0, Qt.UserRole)
            if k in labels:
                it.setText(0, labels[k])
        if self.win.cls.labels and not any(it.data(0, Qt.UserRole) == LIVE_CLS
                                           for it in self._items()):
            self.refresh_sources()

    # ------------------------------------------------------------------ stats / copy
    def _selected(self):
        return self.view.selectionModel().selectedIndexes()

    def _update_stats(self):
        m = self.model
        sel = self._selected()
        if len(sel) > 1:
            vals = []
            cols = set()
            for ix in sel:
                cols.add(ix.column())
                if m.is_numeric(ix.column()):
                    vals.append(m.num[ix.column()][m.idx[ix.row()]])
            name = m.cols[next(iter(cols))] if len(cols) == 1 else f"{len(sel)} cells"
            d = describe(vals)
            self.lbl_stats.setText(f"<b>{name}</b> (selection):   {d}" if d else
                                   f"{len(sel)} cells selected")
            return
        cur = self.view.currentIndex()
        j = cur.column() if cur.isValid() else -1
        if j >= 0 and m.is_numeric(j) and len(m.idx):
            d = describe(m.num[j][m.idx])
            filt = " (visible rows)" if len(m.idx) != len(m.rows) else ""
            self.lbl_stats.setText(f"<b>{m.cols[j]}</b>{filt}:   {d}")
        else:
            self.lbl_stats.setText("Click a numeric column for its statistics · select cells "
                                   "for statistics of the selection · double-click a row to "
                                   "open its image")

    def _as_text(self):
        m = self.model
        sel = self._selected()
        hh = self.view.horizontalHeader()
        if len(sel) > 1:
            rows = sorted({ix.row() for ix in sel})
            cols = sorted({ix.column() for ix in sel}, key=hh.visualIndex)
            have = {(ix.row(), ix.column()) for ix in sel}
            lines = ["\t".join(m.cols[c] for c in cols)]
            for r in rows:
                vals = m.row_values(r)
                lines.append("\t".join(vals[c] if (r, c) in have else "" for c in cols))
            return "\n".join(lines), len(rows)
        cols = sorted(range(len(m.cols)), key=hh.visualIndex)
        lines = ["\t".join(m.cols[c] for c in cols)]
        for i in m.idx:
            lines.append("\t".join(m.rows[i][c] for c in cols))
        return "\n".join(lines), len(m.idx)

    def graph(self):
        cols, rows = self.model.visible_table()
        if not cols or not rows:
            self.win.status("This table is empty", "warn")
            return None
        from .graphs import TableGraphDialog
        title = (self.lbl_title.text() or "Table").split("·")[0].strip()
        if title.lower().endswith(".csv"):
            title = title[:-4]
        d = TableGraphDialog(self, cols, rows, title, str(self._project_dir() or ""))
        d.show()
        self._graph_dlg = d
        return d

    def copy(self):
        if not self.model.cols:
            return
        text, n = self._as_text()
        QtWidgets.QApplication.clipboard().setText(text)
        self.lbl_stats.setText(f"{n} row{'s' if n != 1 else ''} copied – paste them into "
                               "Excel or Prism")

    def save_as(self):
        if not self.model.cols:
            return
        if self.current and not self.current.startswith("live:"):
            start = str(Path(self.current).with_name(Path(self.current).stem + "_filtered.csv"))
        else:
            d = self._project_dir() or Path.home()
            start = str(d / f"{self._title.replace(' ', '_')}_{datetime.now():%Y%m%d_%H%M%S}.csv")
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save table", start, "CSV (*.csv)")
        if not f:
            return
        cols, rows = self.model.visible_table()
        try:
            with open(f, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.writer(fh)
                w.writerow(cols)
                w.writerows(rows)
        except PermissionError:
            QtWidgets.QMessageBox.warning(self, "Save table",
                                          "The file is open in another program (Excel?).")
            return
        self.lbl_stats.setText(f"Saved {len(rows)} rows: {f}")
        if self._project_dir() and Path(f).resolve().is_relative_to(self._project_dir().resolve()):
            self.refresh_sources()

    def open_external(self):
        if self.current and not self.current.startswith("live:"):
            _open(self.current)

    def show_in_folder(self):
        if self.current and not self.current.startswith("live:"):
            _reveal(self.current)

    # ------------------------------------------------------------------ jump to image
    def _on_double(self, ix):
        m = self.model
        low = [c.lower() for c in m.cols]
        jf = next((low.index(k) for k in ("file", "filename", "image") if k in low), -1)
        if jf < 0:
            return
        js = next((low.index(k) for k in ("series", "s") if k in low), -1)
        vals = m.row_values(ix.row())
        name = vals[jf].replace("\\", "/").strip()
        try:
            p = int(float(vals[js])) - 1 if js >= 0 and vals[js].strip() else 0
        except ValueError:
            p = 0
        hit = None
        for path, q in self.win.items:
            sp = str(path).replace("\\", "/")
            if (sp.endswith("/" + name) or Path(sp).name == Path(name).name) and q == p:
                hit = (path, q)
                if sp.endswith("/" + name):
                    break
        if hit is None:
            self.lbl_stats.setText(f"{name} is not part of the current project")
            return
        self.win._on_explorer_open(*hit)
        self.win.raise_()
        self.win.activateWindow()


def _open(path):
    from .widgets import open_path
    open_path(path)


def _reveal(path):
    from .sysutil import reveal
    reveal(path)
