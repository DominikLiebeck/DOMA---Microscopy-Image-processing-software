"""Image information and the structured metadata view.

Tab 'Overview': what the file says about the image in plain words - microscope type
(confocal / spinning disk / widefield ...), objective, detector, pixel size, Z step,
channels. Tab 'All metadata': everything the file stores (ND2 metadata, text info,
experiment loops, frame metadata, all NIS-Elements values; Leica / ZEISS XML; TIFF tags,
ImageJ and OME-XML) as a searchable tree - copy single values or export everything as
JSON / text."""

import json
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

MAX_NODES = 150000          # the tree stops filling beyond (very large raw metadata)
MAX_VALUE = 4000            # characters shown of one value (copy gives everything)
LAZY = "… click to load"


def _is_xml(v):
    return hasattr(v, "tag") and hasattr(v, "attrib") and hasattr(v, "iter")


def _short(v):
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str) \
        if isinstance(v, (int, float, bool)) or v is None else str(v)
    return s if len(s) <= MAX_VALUE else s[:MAX_VALUE] + " …"


def to_jsonable(v):
    """Tree data (dicts, lists, XML elements, callables) -> JSON-able (callables: loaded)."""
    if callable(v) and not _is_xml(v):
        try:
            v = v()
        except Exception as e:
            return f"(not readable: {e})"
    if _is_xml(v):
        d = {"@" + k: val for k, val in v.attrib.items()}
        kids = list(v)
        if kids:
            for c in kids:
                d.setdefault(c.tag, []).append(to_jsonable(c))
            d = {k: (val[0] if isinstance(val, list) and len(val) == 1 else val)
                 for k, val in d.items()}
        txt = (v.text or "").strip()
        if txt:
            if d:
                d["#text"] = txt
            else:
                return txt
        return d
    if isinstance(v, dict):
        return {str(k): to_jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [to_jsonable(x) for x in v]
    if isinstance(v, np.generic):
        return v.item()
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    return str(v)


class MetadataTree(QtWidgets.QWidget):
    """Searchable key / value tree of nested metadata."""

    def __init__(self, data, parent=None):
        super().__init__(parent)
        self.data = data
        self._n = 0
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        self.ed = QtWidgets.QLineEdit()
        self.ed.setPlaceholderText("Search keys and values (e.g. NA, pinhole, camera, "
                                   "exposure, objective) …")
        self.ed.setClearButtonEnabled(True)
        self._timer = QtCore.QTimer(self, singleShot=True, interval=250)
        self._timer.timeout.connect(self._filter)
        self.ed.textChanged.connect(lambda *_: self._timer.start())
        row.addWidget(self.ed, 1)
        b = QtWidgets.QToolButton()
        b.setText("Expand all")
        b.clicked.connect(lambda: self.tree.expandAll())
        row.addWidget(b)
        b = QtWidgets.QToolButton()
        b.setText("Collapse")
        b.clicked.connect(lambda: self.tree.collapseAll())
        row.addWidget(b)
        v.addLayout(row)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(["Key", "Value"])
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.itemExpanded.connect(self._expanded)
        self.tree.header().setStretchLastSection(True)
        v.addWidget(self.tree, 1)
        self.lbl = QtWidgets.QLabel("")
        self.lbl.setObjectName("hint")
        v.addWidget(self.lbl)
        sc = QtGui.QShortcut(QtGui.QKeySequence.Copy, self.tree)
        sc.activated.connect(self.copy_selected)
        self._fill()

    # ---- building
    def _fill(self):
        self.tree.clear()
        self._n = 0
        self._add_children(self.tree.invisibleRootItem(), self.data)
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            f = it.font(0)
            f.setBold(True)
            it.setFont(0, f)
            if it.childCount() and it.childCount() < 60:
                it.setExpanded(True)
        self.tree.resizeColumnToContents(0)
        self.tree.setColumnWidth(0, min(max(self.tree.columnWidth(0), 220), 380))
        self.lbl.setText(f"{self._n:,} entries" + ("  (shortened – export for "
                                                   "everything)" if self._n >= MAX_NODES else ""))

    def _item(self, parent, key, value):
        self._n += 1
        it = QtWidgets.QTreeWidgetItem(parent, [str(key), ""])
        it.setData(0, Qt.UserRole, value)
        if callable(value) and not _is_xml(value):
            it.setText(1, LAZY)
            it.setForeground(1, QtGui.QColor(120, 170, 255))
            QtWidgets.QTreeWidgetItem(it, ["", ""])          # expandable placeholder
            return it
        if _is_xml(value):
            attrs = "  ".join(f'{k}="{v}"' for k, v in list(value.attrib.items())[:6])
            txt = (value.text or "").strip()
            it.setText(1, _short(txt if txt and not len(value) else attrs))
            if txt and len(value):
                it.setToolTip(1, txt[:2000])
            if self._n < MAX_NODES:
                for k, v in value.attrib.items():
                    c = self._item(it, "@" + k, v)
                    c.setForeground(0, QtGui.QColor(150, 160, 175))
                self._add_xml_children(it, value)
            return it
        if isinstance(value, dict):
            it.setText(1, f"{{{len(value)}}}")
            it.setForeground(1, QtGui.QColor(130, 135, 145))
            if self._n < MAX_NODES:
                self._add_children(it, value)
            return it
        if isinstance(value, (list, tuple)):
            if value and all(isinstance(x, (int, float, bool, str)) or x is None for x in value) \
                    and len(value) <= 16 and sum(len(str(x)) for x in value) < 200:
                it.setText(1, ", ".join(str(x) for x in value))
                return it
            it.setText(1, f"[{len(value)}]")
            it.setForeground(1, QtGui.QColor(130, 135, 145))
            if self._n < MAX_NODES:
                self._add_children(it, value)
            return it
        s = "" if value is None else str(value)
        it.setText(1, _short(s))
        if len(s) > 80:
            it.setToolTip(1, s[:3000])
        return it

    def _add_children(self, parent, value):
        if isinstance(value, dict):
            for k, v in value.items():
                if self._n >= MAX_NODES:
                    break
                self._item(parent, k, v)
        elif isinstance(value, (list, tuple)):
            for i, v in enumerate(value):
                if self._n >= MAX_NODES:
                    break
                self._item(parent, f"[{i}]", v)

    def _add_xml_children(self, parent, el):
        tags = [c.tag for c in el]
        for i, c in enumerate(el):
            if self._n >= MAX_NODES:
                break
            name = c.tag
            if tags.count(c.tag) > 1:
                ident = c.attrib.get("Name") or c.attrib.get("Id") or c.attrib.get("ID")
                name = f"{c.tag} [{ident}]" if ident else f"{c.tag} [{tags[:i].count(c.tag)}]"
            self._item(parent, name, c)

    def _expanded(self, it):
        v = it.data(0, Qt.UserRole)
        if callable(v) and not _is_xml(v) and it.text(1) == LAZY:
            QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                try:
                    data = v()
                except Exception as e:
                    data = f"(not readable: {e})"
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
            it.takeChildren()
            it.setData(0, Qt.UserRole, data)
            self._replace_parent_value(it, data)
            it.setForeground(1, QtGui.QColor(130, 135, 145))
            if isinstance(data, (dict, list, tuple)):
                it.setText(1, f"{{{len(data)}}}" if isinstance(data, dict) else f"[{len(data)}]")
                self._add_children(it, data)
            else:
                it.setText(1, _short(str(data)))
            self.lbl.setText(f"{self._n:,} entries")

    def _replace_parent_value(self, it, data):
        """Keep self.data in step so exports contain what was loaded."""
        key = it.text(0)
        if it.parent() is None and isinstance(self.data, dict) and key in self.data:
            self.data[key] = data

    def load_all(self):
        """Loads every lazy entry (used by search and export)."""
        if isinstance(self.data, dict):
            for k, v in list(self.data.items()):
                if callable(v) and not _is_xml(v):
                    for i in range(self.tree.topLevelItemCount()):
                        it = self.tree.topLevelItem(i)
                        if it.text(0) == k:
                            self._expanded(it)

    # ---- search
    def _filter(self):
        words = [w for w in self.ed.text().lower().split() if w]

        def walk(it):
            hit_self = all(w in (it.text(0) + " " + it.text(1)).lower() for w in words)
            any_child = False
            for i in range(it.childCount()):
                any_child |= walk(it.child(i))
            show = not words or hit_self or any_child
            it.setHidden(not show)
            if words and any_child:
                it.setExpanded(True)
            return show or False if words else True
        n = 0
        for i in range(self.tree.topLevelItemCount()):
            if walk(self.tree.topLevelItem(i)) and words:
                n += 1
        if words:
            self.lbl.setText(f"Search: “{self.ed.text()}”")
        else:
            self.lbl.setText(f"{self._n:,} entries")

    # ---- copy / export
    def _path(self, it):
        parts = []
        while it is not None:
            parts.insert(0, it.text(0))
            it = it.parent()
        return " › ".join(parts)

    def copy_selected(self):
        lines = []
        for it in self.tree.selectedItems():
            v = it.data(0, Qt.UserRole)
            if isinstance(v, (dict, list, tuple)) or _is_xml(v):
                val = json.dumps(to_jsonable(v), ensure_ascii=False, indent=1)
            else:
                val = "" if v is None else str(v)
            lines.append(f"{self._path(it)}\t{val}")
        QtWidgets.QApplication.clipboard().setText("\n".join(lines))

    def _menu(self, pos):
        it = self.tree.itemAt(pos)
        m = QtWidgets.QMenu(self)
        if it is not None:
            m.addAction("Copy value", lambda: QtWidgets.QApplication.clipboard().setText(
                str(it.data(0, Qt.UserRole)) if not isinstance(
                    it.data(0, Qt.UserRole), (dict, list, tuple)) else
                json.dumps(to_jsonable(it.data(0, Qt.UserRole)), ensure_ascii=False, indent=1)))
            m.addAction("Copy key › path", lambda: QtWidgets.QApplication.clipboard()
                        .setText(self._path(it)))
            m.addAction("Copy selected rows", self.copy_selected)
            m.addSeparator()
            m.addAction("Expand everything below", lambda: it.setExpanded(True) or
                        self.tree.expandRecursively(self.tree.indexFromItem(it)))
        m.addAction("Expand all", self.tree.expandAll)
        m.addAction("Collapse all", self.tree.collapseAll)
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def as_json(self):
        return json.dumps(to_jsonable(self.data), ensure_ascii=False, indent=2)

    def as_text(self):
        out = []

        def walk(k, v, depth):
            pad = "  " * depth
            if callable(v) and not _is_xml(v):
                try:
                    v = v()
                except Exception as e:
                    v = f"(not readable: {e})"
            if _is_xml(v):
                attrs = " ".join(f'{a}="{b}"' for a, b in v.attrib.items())
                txt = (v.text or "").strip()
                out.append(f"{pad}{k}: {attrs} {txt}".rstrip())
                for c in v:
                    walk(c.tag, c, depth + 1)
            elif isinstance(v, dict):
                out.append(f"{pad}{k}:")
                for a, b in v.items():
                    walk(a, b, depth + 1)
            elif isinstance(v, (list, tuple)) and not all(
                    isinstance(x, (int, float, str, bool)) or x is None for x in v):
                out.append(f"{pad}{k}:")
                for i, b in enumerate(v):
                    walk(f"[{i}]", b, depth + 1)
            else:
                out.append(f"{pad}{k}: {v}")
        for k, v in (self.data or {}).items():
            walk(k, v, 0)
        return "\n".join(out)


class ImageInfoDialog(QtWidgets.QDialog):
    """Overview (microscope type, objective, calibration, channels) + all metadata."""

    def __init__(self, win, path, p):
        super().__init__(win)
        self.win, self.path, self.p = win, Path(path), int(p)
        from .readers import FORMAT_NAMES
        r = win.pool.get(path)
        info = r.series(self.p)
        acq = win.acquisition_of(path, self.p)
        try:
            optics = r.optics(self.p) or {}
        except Exception:
            optics = {}
        self.setWindowTitle(f"Image Information – {self.path.name}")
        self.resize(860, 680)
        v = QtWidgets.QVBoxLayout(self)
        head = QtWidgets.QLabel(f"<b style='font-size:13pt'>{acq.get('label')}</b>"
                                f"<br><span style='color:#8a93a3'>{self.path.name}</span>"
                                if acq.get("known") else
                                f"<b>Microscope type not stored in the file</b><br>"
                                f"<span style='color:#8a93a3'>{self.path.name}</span>")
        head.setTextFormat(Qt.RichText)
        v.addWidget(head)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setDocumentMode(True)
        v.addWidget(self.tabs, 1)

        # ---------------- overview
        rows = []

        def sec(t):
            rows.append((t, None))

        def row(k, val):
            rows.append((k, "" if val is None else str(val)))
        sec("Microscope")
        row("Type", acq.get("label") or "Not stored in the file")
        for k, val in acq.get("details", []):
            row(k, val)
        if not acq.get("known"):
            row("Note", "The file does not say how it was recorded (e.g. a plain TIFF export). "
                        "ND2, LIF, CZI and OME-TIFF files usually do – see 'All metadata'.")
        sec("Image")
        row("Pixels", f"{info.w} × {info.h}")
        row("Pixel size", f"{info.px_um:.4f} µm" if info.calibrated else "not calibrated")
        if info.calibrated:
            row("Field of view", f"{info.w * info.px_um:.1f} × {info.h * info.px_um:.1f} "
                                 f"µm")
        row("Z planes", f"{info.n_z}" + (f", step {info.vz:.3g} µm"
                                         if info.vz and info.n_z > 1 else ""))
        if info.n_t > 1:
            row("Time points", f"{info.n_t}" + (f", {info.t_h[-1]:g} h in total"
                                                 if info.t_h else ""))
        row("Bit depth", str(np.dtype(info.dtype)))
        sec("Channels")
        chans = optics.get("channels") or []
        per = acq.get("channels") or []
        for c, nm in enumerate(info.names):
            bits = []
            if c < len(chans):
                ex, em = chans[c].get("ex"), chans[c].get("em")
                if ex:
                    bits.append(f"ex {ex:g} nm")
                if em:
                    bits.append(f"em {em:g} nm")
            if c < len(per):
                bits.append(per[c])
            row(f"{c + 1}  {nm}", ", ".join(bits) or "–")
        sec("File")
        row("Name", self.path.name)
        row("Folder", str(self.path.parent))
        row("Format", FORMAT_NAMES.get(self.path.suffix.lower(), r.fmt))
        try:
            row("Size on disk", f"{self.path.stat().st_size / 1e6:,.1f} MB")
        except OSError:
            pass
        if r.n_series > 1:
            row("Series", f"{self.p + 1} of {r.n_series}" +
                (f"  ({info.label})" if info.label else ""))
        if info.warning:
            sec("Warning")
            row("", info.warning)
        self.rows = rows
        tw = QtWidgets.QTreeWidget()
        tw.setColumnCount(2)
        tw.setHeaderHidden(True)
        tw.setRootIsDecorated(False)
        tw.setWordWrap(True)
        tw.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        bold = QtGui.QFont(tw.font())
        bold.setBold(True)
        for k, val in rows:
            it = QtWidgets.QTreeWidgetItem(tw, [k, "" if val is None else val])
            if val is None:
                it.setFont(0, bold)
                it.setForeground(0, QtGui.QColor(120, 170, 255))
                it.setFirstColumnSpanned(True)
            else:
                it.setToolTip(1, val)
        tw.setColumnWidth(0, 200)
        ov = QtWidgets.QWidget()
        ol = QtWidgets.QVBoxLayout(ov)
        ol.setContentsMargins(0, 6, 0, 0)
        ol.addWidget(tw, 1)
        if acq.get("source"):
            src = QtWidgets.QLabel(f"Microscope type from: {acq['source']}")
            src.setObjectName("hint")
            ol.addWidget(src)
        self.tabs.addTab(ov, "Overview")

        # ---------------- all metadata
        data = {"DOMA": {"Format": FORMAT_NAMES.get(self.path.suffix.lower(), r.fmt),
                         "Series": f"{self.p + 1} of {r.n_series}",
                         "Size": {"X": info.w, "Y": info.h, "Z": info.n_z, "C": info.n_ch,
                                  "T": info.n_t},
                         "Pixel size (µm)": info.vx, "Z step (µm)": info.vz,
                         "Channel names": list(info.names),
                         "Microscope type": acq.get("label"),
                         "Optics (as used for deconvolution)": optics}}
        QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            data.update(r.metadata_tree(self.p) or {})
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.meta = MetadataTree(data)
        self.tabs.addTab(self.meta, "All metadata")

        # ---------------- buttons
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        b_copy = bb.addButton("Copy Overview", QtWidgets.QDialogButtonBox.ActionRole)
        b_copy.setToolTip("The overview as text (e.g. for the methods section)")
        b_copy.clicked.connect(self.copy_overview)
        b_exp = bb.addButton("Export Metadata…", QtWidgets.QDialogButtonBox.ActionRole)
        b_exp.setToolTip("All metadata as JSON (structured) or text file")
        b_exp.clicked.connect(lambda *_: self.export())
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def overview_text(self):
        return "\n".join((f"\n{k}" if val is None else f"{k}\t{val}")
                         for k, val in self.rows).strip()

    def copy_overview(self):
        QtWidgets.QApplication.clipboard().setText(self.overview_text())
        self.win.status("Image information copied", "ok")

    def export(self, path=None):
        if path is None:
            base = self.path.with_name(self.path.stem + "_metadata.json")
            path, flt = QtWidgets.QFileDialog.getSaveFileName(
                self, "Export metadata", str(base), "JSON (*.json);;Text (*.txt)")
            if not path:
                return None
        self.meta.load_all()
        p = Path(path)
        text = self.meta.as_text() if p.suffix.lower() == ".txt" else self.meta.as_json()
        p.write_text(text, encoding="utf-8")
        self.win.status(f"Metadata saved: {p.name}", "ok", 0)
        return p
