"""VS Code-style explorer: workspace folders (and single files) with their image files and
series. Folders are scanned and files are read in the background."""

import os
import threading
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

from .core import natural_key
from .icons import icon
from .readers import FORMAT_NAMES, is_supported, probe
from .sysutil import probe_isdir

SKIP_DIRS = {"__pycache__", "$recycle.bin", "system volume information"}


def is_cloud_only(path):
    """True for OneDrive 'online-only' placeholders (reading them would download the file)."""
    from .sysutil import is_cloud_only as _cloud
    return _cloud(path)


def norm(p):
    return os.path.normcase(os.path.abspath(str(p)))


class Workspace(QtCore.QObject):
    """Folders and files of the project.
    infos[path] = [SeriesInfo, ...] | "cloud" | Exception | None (not read yet)."""
    files_changed = Signal()
    infos_changed = Signal()
    busy_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.roots, self.loose, self.removed = [], [], set()
        self.offline = []               # folders of the project on a drive that is not there
        self.loose_missing = False      # single files of the project not reachable
        self.skip_dirs = set()          # e.g. the project output folder
        self.files = []
        self.root_of = {}
        self.infos = {}
        self._gen = 0
        self._lock = threading.Lock()
        self._sig_scanned.connect(self._on_scanned)
        self._sig_probed.connect(self._on_probed)
        self._probe_timer = QtCore.QTimer(self, singleShot=True, interval=150)
        self._probe_timer.timeout.connect(self.infos_changed.emit)

    _sig_scanned = Signal(int, object)
    _sig_probed = Signal(int, str, object, bool)

    # ---- persistence
    def to_dict(self):
        # folders on a drive that is not connected stay part of the project
        return {"roots": list(self.roots) + [r for r in self.offline if r not in self.roots],
                "loose": list(self.loose), "removed": sorted(self.removed)}

    def from_dict(self, d):
        roots = [str(r) for r in d.get("roots", [])]
        self.roots = [r for r in roots if probe_isdir(r) is True]   # never wait for a dead share
        self.offline = [r for r in roots if r not in self.roots]
        self.loose = [str(f) for f in d.get("loose", [])]
        self._loose_miss = set(self.missing_loose())
        self.loose_missing = bool(self._loose_miss)
        self.removed = set(d.get("removed", []))
        self.rescan()

    def missing_loose(self, plain=False, files=None):
        """The single files of the project that are not there. One check per folder first:
        a folder that is gone (drive not connected) needs no check of each of its files.
        plain=True: without time limit (for a background thread)."""
        files = self.loose if files is None else files
        by_dir = {}
        for f in files:
            by_dir.setdefault(os.path.dirname(f), []).append(f)
        out = []
        for d, fs in by_dir.items():
            ok = os.path.isdir(d) if plain else probe_isdir(d, 0.4) is True
            if not ok:
                out += fs
            else:
                out += [f for f in fs if not os.path.isfile(f)]
        return out

    def reconnect(self, found=None):
        """Folders / files of the project that are reachable again (drive connected).
        Returns the folders that came back (files: rescan only).
        found: answers of a background check ({"offline": {root: bool}, "loose": [...]})."""
        if found is not None:
            back = [r for r in self.offline if found.get("offline", {}).get(r)]
        else:
            back = [r for r in self.offline if probe_isdir(r, 0.4) is True]
        files_back = False
        if self.loose_missing and (found is None or found.get("loose") is not None):
            # only files that were missing at the last check and are there now - comparing
            # with self.files restarted the scan every few seconds while it was still running
            miss = set(self.missing_loose() if found is None else found["loose"])
            before = getattr(self, "_loose_miss", None)
            files_back = before is not None and bool(before - miss)
            self._loose_miss = miss
            self.loose_missing = bool(miss)
        if back:
            self.offline = [r for r in self.offline if r not in back]
            self.roots += back
        if back or files_back:
            self.rescan()
        return back

    def clear(self):
        self._gen += 1
        self.offline = []
        self.loose_missing = False
        self.roots, self.loose, self.removed = [], [], set()
        self.files, self.root_of, self.infos = [], {}, {}
        self.files_changed.emit()

    # ---- editing
    def add_folder(self, folder):
        folder = str(Path(folder).resolve())
        if any(norm(folder) == norm(r) or norm(folder).startswith(norm(r) + os.sep)
               for r in self.roots):
            return False                # already (part of) a workspace folder
        # an added parent folder replaces sub folders that were open before
        self.roots = [r for r in self.roots if not norm(r).startswith(norm(folder) + os.sep)]
        self.roots.append(folder)
        self.rescan()
        return True

    def add_files(self, files):
        n = 0
        for f in files:
            f = str(Path(f).resolve())
            if not is_supported(f):
                continue
            self.removed.discard(f)
            inside = any(norm(f).startswith(norm(r) + os.sep) for r in self.roots) and \
                not any(norm(f).startswith(norm(s) + os.sep) for s in self.skip_dirs)
            if not inside and f not in self.loose:
                self.loose.append(f)
                n += 1
            elif inside:
                n += 1
        self.rescan()
        return n

    def remove_root(self, root):
        self.roots = [r for r in self.roots if norm(r) != norm(root)]
        self.offline = [r for r in self.offline if norm(r) != norm(root)]
        self.removed = {f for f in self.removed if not norm(f).startswith(norm(root) + os.sep)}
        self.rescan()

    def remove_files(self, files):
        for f in files:
            if f in self.loose:
                self.loose.remove(f)
            else:
                self.removed.add(f)
        self.rescan()

    def restore_removed(self, root=None):
        if root is None:
            self.removed = set()
        else:
            self.removed = {f for f in self.removed if not norm(f).startswith(norm(root) + os.sep)}
        self.rescan()

    def removed_count(self, root):
        return sum(1 for f in self.removed if norm(f).startswith(norm(root) + os.sep))

    # ---- scanning (background)
    def rescan(self):
        self._gen += 1
        gen = self._gen
        roots, loose, removed = list(self.roots), list(self.loose), set(self.removed)
        skip = {norm(s) for s in self.skip_dirs}
        self.busy_changed.emit("Scanning folders …" if roots else "")

        def job():
            files, root_of = [], {}
            for r in roots:
                for f in self._walk(r, skip):
                    if f not in removed:
                        files.append(f)
                        root_of[f] = r
            for f in loose:
                if os.path.isfile(f) and f not in root_of:
                    files.append(f)
                    root_of[f] = None
            self._sig_scanned.emit(gen, (files, root_of))
        threading.Thread(target=job, daemon=True, name="scan").start()

    @staticmethod
    def _walk(root, skip):
        out = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted((d for d in dirnames if not d.startswith(".")
                                  and d.lower() not in SKIP_DIRS
                                  and norm(os.path.join(dirpath, d)) not in skip),
                                 key=natural_key)
            for fn in sorted(filenames, key=natural_key):
                if is_supported(fn) and not fn.startswith("~$"):
                    out.append(os.path.join(dirpath, fn))
        # folders first at every level (like VS Code)
        out.sort(key=lambda f: [(0, natural_key(p)) for p in Path(f).relative_to(root).parts[:-1]]
                 + [(1, natural_key(Path(f).name))])
        return out

    def _on_scanned(self, gen, result):
        if gen != self._gen:
            return
        self.files, self.root_of = result
        self.files_changed.emit()
        self._probe_all(gen)

    def _probe_all(self, gen):
        todo = [f for f in self.files if self.infos.get(f) is None]
        if not todo:
            self.busy_changed.emit("")
            return
        self.busy_changed.emit(f"Reading {len(todo)} file(s) …")

        def job():
            try:
                for k, f in enumerate(todo):
                    if gen != self._gen:
                        return
                    if is_cloud_only(f):
                        self._sig_probed.emit(gen, f, "cloud", k == len(todo) - 1)
                        continue
                    try:
                        res = probe(f)
                    except Exception as e:
                        res = e
                    self._sig_probed.emit(gen, f, res, k == len(todo) - 1)
            except RuntimeError:
                pass        # the project was closed while its files were read
        threading.Thread(target=job, daemon=True, name="probe").start()

    def _on_probed(self, gen, path, res, last):
        self.infos[path] = res
        self._probe_timer.start()
        if last:
            self.busy_changed.emit("")

    def probe_now(self, path):
        """Reads a file synchronously (e.g. a OneDrive placeholder the user clicked)."""
        try:
            self.infos[path] = probe(path)
        except Exception as e:
            self.infos[path] = e
        self.infos_changed.emit()
        return self.infos[path]

    # ---- helpers
    def series_infos(self, path):
        v = self.infos.get(path)
        return v if isinstance(v, list) else None

    def sample_default(self, path):
        """Sample name like the classification script: first sub folder below the
        workspace folder, otherwise the file name."""
        root = self.root_of.get(path)
        if root:
            rel = Path(path).relative_to(root)
            if len(rel.parts) > 1:
                return rel.parts[0]
        stem = Path(path).stem
        return stem[:-4] if stem.lower().endswith(".ome") else stem


class ExplorerTree(QtWidgets.QTreeWidget):
    """Tree with workspace folders -> sub folders -> files -> series."""
    activated = Signal(str, int)
    context_requested = Signal(object, object)      # list of node data, global pos
    delete_pressed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(2)
        self.setHeaderHidden(True)
        self.setIndentation(12)
        self.setUniformRowHeights(True)
        self.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.setIconSize(QtCore.QSize(16, 16))
        self.setTextElideMode(Qt.ElideMiddle)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAnimated(False)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.setDragEnabled(True)
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragOnly)
        self.customContextMenuRequested.connect(
            lambda pos: self.context_requested.emit(self.selected_data(pos),
                                                    self.viewport().mapToGlobal(pos)))
        self.itemClicked.connect(self._on_click)
        self.itemActivated.connect(self._on_click)
        self.nodes = {}                 # (path, p) -> item ; ("file", path) -> item
        self._populating = False

    @staticmethod
    def data_of(it):
        return it.data(0, Qt.UserRole) if it is not None else None

    def selected_data(self, pos=None):
        if pos is not None:
            it = self.itemAt(pos)
            if it is not None and not it.isSelected():
                self.setCurrentItem(it)
        return [self.data_of(i) for i in self.selectedItems()]

    def _on_click(self, it, col=0):
        if self._populating:
            return
        d = self.data_of(it)
        if not d:
            return
        if d["kind"] == "series" or (d["kind"] == "file" and d.get("p") is not None):
            self.activated.emit(d["path"], d["p"])
        elif d["kind"] == "file":       # multi-series file: open its first series
            it.setExpanded(True)
            self.activated.emit(d["path"], 0)

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.delete_pressed.emit()
            return
        super().keyPressEvent(ev)

    def mimeData(self, items):
        md = QtCore.QMimeData()
        urls = []
        for it in items:
            d = self.data_of(it)
            if d and d.get("path"):
                urls.append(QtCore.QUrl.fromLocalFile(d["path"]))
        md.setUrls(urls)
        return md


class ExplorerPanel(QtWidgets.QWidget):
    """Explorer header (buttons, filter) + tree + status line."""

    def __init__(self, workspace, actions, parent=None):
        super().__init__(parent)
        self.ws = workspace
        self.badge = lambda path, p: ("", None)       # set by the main window
        self.file_badge = lambda path: ("", None)
        self.is_compatible = lambda path, p: True
        self.incompatible_text = lambda path, p: "incompatible"
        self.current = None
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        head = QtWidgets.QHBoxLayout()
        head.setSpacing(0)
        lab = QtWidgets.QLabel("EXPLORER")
        lab.setObjectName("sechead")
        head.addWidget(lab)
        head.addStretch(1)
        for a in actions:
            b = QtWidgets.QToolButton()
            b.setDefaultAction(a)
            b.setAutoRaise(True)
            b.setIconSize(QtCore.QSize(16, 16))
            b.setFocusPolicy(Qt.NoFocus)
            head.addWidget(b)
        lay.addLayout(head)
        self.ed_filter = QtWidgets.QLineEdit()
        self.ed_filter.setPlaceholderText("Filter files …")
        self.ed_filter.setClearButtonEnabled(True)
        self.ed_filter.textChanged.connect(self._apply_filter)
        lay.addWidget(self.ed_filter)
        self.tree = ExplorerTree()
        lay.addWidget(self.tree, 1)
        self.lbl_status = QtWidgets.QLabel()
        self.lbl_status.setObjectName("hint")
        self.lbl_status.setMinimumWidth(10)
        self.lbl_status.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        lay.addWidget(self.lbl_status)
        self.empty_hint = QtWidgets.QLabel("No folder opened.\nUse  ‘Open Folder’  or drag "
                                           "folders and files here.")
        self.empty_hint.setObjectName("hint")
        self.empty_hint.setAlignment(Qt.AlignCenter)
        self.empty_hint.setWordWrap(True)
        lay.addWidget(self.empty_hint)
        self._busy = ""
        workspace.busy_changed.connect(self._on_busy)

    def _on_busy(self, text):
        self._busy = text
        self._update_status()

    def _update_status(self):
        n_files = len(self.ws.files)
        txt = self._busy or (f"{n_files} file{'s' if n_files != 1 else ''}" if n_files else "")
        self.lbl_status.setText(txt)

    # ---- building
    def rebuild(self):
        t = self.tree
        expanded = {self._key(t.data_of(it)) for it in self._all_items() if it.isExpanded()}
        first_build = t.topLevelItemCount() == 0
        scroll = t.verticalScrollBar().value()
        t.setUpdatesEnabled(False)
        t._populating = True
        t.clear()
        t.nodes = {}
        bold = QtGui.QFont(t.font())
        bold.setBold(True)
        gray = QtGui.QColor(125, 128, 135)
        for root in self.ws.roots:
            rit = QtWidgets.QTreeWidgetItem([Path(root).name or root, ""])
            rit.setIcon(0, icon("folder", 16))
            rit.setFont(0, bold)
            rit.setToolTip(0, root)
            rit.setData(0, Qt.UserRole, {"kind": "root", "path": root})
            n_rem = self.ws.removed_count(root)
            if n_rem:
                rit.setText(1, f"{n_rem} hidden")
                rit.setForeground(1, gray)
            t.addTopLevelItem(rit)
            folders = {(): rit}
            for f in self.ws.files:
                if self.ws.root_of.get(f) != root:
                    continue
                parts = Path(f).relative_to(root).parts
                parent = rit
                for i in range(1, len(parts)):
                    key = parts[:i]
                    if key not in folders:
                        fit = QtWidgets.QTreeWidgetItem([parts[i - 1], ""])
                        fit.setIcon(0, icon("folder", 16))
                        fp = str(Path(root).joinpath(*key))
                        fit.setToolTip(0, fp)
                        fit.setData(0, Qt.UserRole, {"kind": "folder", "path": fp})
                        folders[key[:-1]].addChild(fit)
                        folders[key] = fit
                    parent = folders[key]
                parent.addChild(self._file_item(f))
            if first_build or self._key(rit.data(0, Qt.UserRole)) in expanded:
                rit.setExpanded(True)
        for root in self.ws.offline:             # drive not connected
            rit = QtWidgets.QTreeWidgetItem([Path(root).name or root, "not connected"])
            rit.setIcon(0, icon("folder", 16))
            rit.setForeground(0, gray)
            rit.setForeground(1, QtGui.QColor(230, 160, 60))
            rit.setToolTip(0, f"{root}\nThe drive with this folder is not connected. Connect "
                              "it \u2013 DOMA picks the images up automatically.")
            rit.setToolTip(1, rit.toolTip(0))
            rit.setData(0, Qt.UserRole, {"kind": "offline", "path": root})
            t.addTopLevelItem(rit)
        loose = [f for f in self.ws.files if self.ws.root_of.get(f) is None]
        if loose:
            lit = QtWidgets.QTreeWidgetItem(["Open files", ""])
            lit.setFont(0, bold)
            lit.setIcon(0, icon("file", 16))
            lit.setData(0, Qt.UserRole, {"kind": "loose_root", "path": ""})
            t.addTopLevelItem(lit)
            for f in loose:
                lit.addChild(self._file_item(f))
            lit.setExpanded(True)
        for it in self._all_items():
            d = t.data_of(it)
            if d["kind"] in ("folder", "file") and self._key(d) in expanded:
                it.setExpanded(True)
        if first_build:          # expand sub folders of a freshly opened folder one level
            for i in range(t.topLevelItemCount()):
                top = t.topLevelItem(i)
                for k in range(top.childCount()):
                    if t.data_of(top.child(k))["kind"] == "folder":
                        top.child(k).setExpanded(True)
        t._populating = False
        self.refresh_badges()
        self._apply_filter(self.ed_filter.text())
        has = bool(self.ws.roots or self.ws.loose or self.ws.offline)
        self.empty_hint.setVisible(not has)
        self._update_status()
        if self.current:
            # mark it again, but leave folders and the scroll position as the user had them
            self.set_current(*self.current, reveal=first_build)
        if not first_build:
            t.verticalScrollBar().setValue(scroll)
        t.setUpdatesEnabled(True)

    def _file_item(self, f):
        infos = self.ws.series_infos(f)
        raw = self.ws.infos.get(f)
        it = QtWidgets.QTreeWidgetItem([Path(f).name, ""])
        it.setIcon(0, icon("file", 16))
        ext = Path(f).suffix.lower()
        tip = f"{f}\n{FORMAT_NAMES.get(ext, ext)}"
        if infos is None:
            single = True
            if raw == "cloud":
                tip += "\nStored online only (OneDrive) – click to download and open"
                it.setText(1, "☁")
            elif isinstance(raw, Exception):
                tip += f"\nCannot be read: {raw}"
                it.setText(1, "error")
                it.setForeground(0, QtGui.QColor(255, 120, 120))
            else:
                it.setText(1, "…")
        else:
            single = len(infos) == 1
            i0 = infos[0]
            tip += (f"\n{len(infos)} series  ·  {i0.n_ch} channels  ·  Z {i0.n_z}  ·  "
                    f"{i0.w}×{i0.h} px")
            if i0.warning:              # e.g. an ND2 file NIS-Elements did not finish
                it.setIcon(0, icon("warning", 16))
                tip += "\n\n⚠ " + i0.warning
        it.setToolTip(0, tip)
        it.setData(0, Qt.UserRole, {"kind": "file", "path": f, "p": 0 if single else None})
        self.tree.nodes[("file", f)] = it
        if single:
            self.tree.nodes[(f, 0)] = it
        else:
            for p, si in enumerate(infos):
                lab = f"Series {p + 1}"
                if si.label and si.label not in (f"Position {p + 1}", f"Scene {p + 1}"):
                    lab += f"  ·  {si.label}"
                ch = QtWidgets.QTreeWidgetItem([lab, ""])
                ch.setIcon(0, icon("series", 16))
                ch.setToolTip(0, f"{Path(f).name}  ·  {lab}\n{si.n_ch} channels  ·  "
                                 f"Z {si.n_z}  ·  {si.w}×{si.h} px")
                ch.setData(0, Qt.UserRole, {"kind": "series", "path": f, "p": p})
                it.addChild(ch)
                self.tree.nodes[(f, p)] = ch
        return it

    @staticmethod
    def _key(d):
        return (d["kind"], d.get("path"), d.get("p")) if d else None

    def _all_items(self):
        out = []
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            it = stack.pop()
            out.append(it)
            stack.extend(it.child(k) for k in range(it.childCount()))
        return out

    # ---- state
    def refresh_badges(self):
        gray = QtGui.QColor(125, 128, 135)
        for key, it in self.tree.nodes.items():
            if key[0] == "file":
                d = self.tree.data_of(it)
                if d.get("p") is not None:
                    continue            # single-series file: handled as series below
                txt, col = self.file_badge(key[1])
            else:
                path, p = key
                raw = self.ws.infos.get(path)
                if raw == "cloud" or isinstance(raw, Exception) or raw is None:
                    continue
                if not self.is_compatible(path, p):
                    txt, col = self.incompatible_text(path, p), gray
                    it.setForeground(0, gray)
                    it.setToolTip(1, "Used in Figure mode. Classify / Analyze work on the "
                                     "images of one channel set \u2013 double-click to switch.")
                else:
                    txt, col = self.badge(path, p)
                    it.setData(0, Qt.ForegroundRole, None)
                    it.setToolTip(1, "")
            raw = self.ws.infos.get(key[1] if key[0] == "file" else key[0])
            if raw == "cloud" or isinstance(raw, Exception) or raw is None:
                continue
            it.setText(1, txt)
            if col is not None:
                it.setForeground(1, col)

    def set_current(self, path, p, reveal=None):
        """Marks the image shown now. reveal: open its folders and scroll to it - by default
        only when another image is shown (a folder the user closed stays closed)."""
        if reveal is None:
            reveal = self.current != (path, p)
        self.current = (path, p)
        bold = QtGui.QFont(self.tree.font())
        bold.setBold(True)
        normal = QtGui.QFont(self.tree.font())
        for key, it in self.tree.nodes.items():
            if key[0] != "file" or self.tree.data_of(it).get("p") is not None:
                it.setFont(0, normal)
        it = self.tree.nodes.get((path, p))
        if it is not None:
            it.setFont(0, bold)
            self.tree._populating = True
            if reveal:
                parent = it.parent()
                while parent is not None:
                    parent.setExpanded(True)
                    parent = parent.parent()
                self.tree.setCurrentItem(it)
                self.tree.scrollToItem(it)
            self.tree._populating = False

    def _apply_filter(self, text):
        text = text.strip().lower()

        def walk(it):
            d = self.tree.data_of(it)
            vis_children = False
            for k in range(it.childCount()):
                vis_children |= walk(it.child(k))
            if d["kind"] in ("file", "series"):
                own = not text or text in Path(d["path"]).name.lower() or \
                    (d["kind"] == "series" and text in it.text(0).lower())
                vis = own or vis_children
                if d["kind"] == "file" and own:
                    for k in range(it.childCount()):
                        it.child(k).setHidden(False)
                    vis = True
            else:
                vis = vis_children or not text or d["kind"] in ("root", "loose_root", "offline")
            it.setHidden(not vis)
            return vis and d["kind"] not in ("root", "loose_root")
        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))
