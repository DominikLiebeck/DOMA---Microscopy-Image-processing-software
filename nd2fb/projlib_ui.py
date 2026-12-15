"""Project Library dialog: every project of this computer in one list, with the state of the
drive its images are on."""

from datetime import datetime
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from .icons import icon
from .projlib import drive_text
from .sysutil import probe_exists

STATE_COLOR = {"ok": QtGui.QColor(110, 200, 120), "offline": QtGui.QColor(230, 160, 60),
               "moved": QtGui.QColor(120, 170, 255), "missing": QtGui.QColor(230, 90, 90),
               "checking": QtGui.QColor(140, 144, 152)}
STATE_DOT = {"ok": "●", "offline": "○", "moved": "◐", "missing": "◌", "checking": "·"}


def fmt_date(iso, with_time=False):
    try:
        d = datetime.fromisoformat(iso)
    except Exception:
        return iso or ""
    return d.strftime("%d.%m.%Y %H:%M" if with_time else "%d.%m.%Y")


def media_text(e):
    vols = e.get("media") or []
    return ", ".join(drive_text(v) for v in vols) if vols else ""


class LibraryDialog(QtWidgets.QDialog):
    def __init__(self, win, lib):
        super().__init__(win)
        self.win, self.lib = win, lib
        self.setWindowTitle("Project Library")
        self.resize(980, 560)
        v = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        intro = QtWidgets.QLabel(
            "Every project is also kept here, named by date and project name – open it "
            "without searching your drives. If the drive with the images is not connected, "
            "the project opens anyway (figure list, labels, results, lab book) and the images "
            "follow as soon as the drive is back.")
        intro.setWordWrap(True)
        intro.setObjectName("hint")
        top.addWidget(intro, 1)
        v.addLayout(top)
        self.ed_filter = QtWidgets.QLineEdit()
        self.ed_filter.setPlaceholderText("Filter by name, date or drive …")
        self.ed_filter.setClearButtonEnabled(True)
        self.ed_filter.textChanged.connect(self._filter)
        v.addWidget(self.ed_filter)
        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Project", "Created", "Last saved", "Images on",
                                              "Status", "Content"])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setSortingEnabled(True)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        for c in range(1, 6):
            hh.setSectionResizeMode(c, QtWidgets.QHeaderView.ResizeToContents)
        self.table.itemDoubleClicked.connect(lambda *_: self._open())
        self.table.itemSelectionChanged.connect(self._sel_changed)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        v.addWidget(self.table, 1)
        row = QtWidgets.QHBoxLayout()
        self.b_open = QtWidgets.QPushButton(icon("folder", 16), "Open")
        self.b_open.setDefault(True)
        self.b_open.clicked.connect(self._open)
        self.b_rename = QtWidgets.QPushButton("Rename …")
        self.b_rename.clicked.connect(self._rename)
        self.b_show = QtWidgets.QPushButton("Show image folder")
        self.b_show.setToolTip("Opens the folder with the images (and the working project)")
        self.b_show.clicked.connect(self._show_images)
        self.b_remove = QtWidgets.QPushButton("Remove from library")
        self.b_remove.setToolTip("Removes the copy from the library (it goes to the 'Removed' "
                                 "subfolder). The working project next to the images and the "
                                 "images themselves are not touched.")
        self.b_remove.clicked.connect(self._remove)
        for b in (self.b_open, self.b_rename, self.b_show, self.b_remove):
            row.addWidget(b)
        row.addStretch(1)
        self.b_refresh = QtWidgets.QPushButton("Check drives")
        self.b_refresh.setToolTip("Checks again which drives are connected")
        self.b_refresh.clicked.connect(self.refresh)
        row.addWidget(self.b_refresh)
        v.addLayout(row)
        foot = QtWidgets.QHBoxLayout()
        self.lbl_folder = QtWidgets.QLabel()
        self.lbl_folder.setObjectName("hint")
        self.lbl_folder.setTextInteractionFlags(Qt.TextSelectableByMouse)
        foot.addWidget(self.lbl_folder, 1)
        b = QtWidgets.QPushButton("Open library folder")
        b.clicked.connect(self._open_folder)
        foot.addWidget(b)
        b = QtWidgets.QPushButton("Change folder …")
        b.setToolTip("Keep the library somewhere else (e.g. in OneDrive to have it on every "
                     "computer); the projects move along")
        b.clicked.connect(self._change_folder)
        foot.addWidget(b)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        foot.addWidget(bb)
        v.addLayout(foot)
        self.refresh()

    def refresh(self):
        self.lib.load()
        self.lbl_folder.setText(f"Library: {self.lib.folder}")
        t = self.table
        t.setSortingEnabled(False)
        t.setRowCount(0)
        entries = self.lib.recent()
        for e in entries:
            st = self.lib.cached_status(e)
            state, text = (st[0], st[1]) if st else ("checking", "checking \u2026")
            r = t.rowCount()
            t.insertRow(r)
            it = QtWidgets.QTableWidgetItem(e.get("name", ""))
            it.setData(Qt.UserRole, e["file"])
            f = it.font()
            f.setBold(True)
            it.setFont(f)
            it.setToolTip(f"{e['file']}\nWorking project: {e.get('out_dir', '')}")
            t.setItem(r, 0, it)
            for c, (txt, key) in enumerate(((fmt_date(e.get("created", "")), e.get("created", "")),
                                            (fmt_date(e.get("saved", ""), True),
                                             e.get("saved", ""))), 1):
                ci = _SortItem(txt, key)
                t.setItem(r, c, ci)
            t.setItem(r, 3, QtWidgets.QTableWidgetItem(media_text(e)))
            si = QtWidgets.QTableWidgetItem(f"{STATE_DOT[state]}  {text}")
            si.setForeground(STATE_COLOR[state])
            si.setData(Qt.UserRole, state)
            t.setItem(r, 4, si)
            parts = []
            if e.get("n_images"):
                parts.append(f"{e['n_images']} files")
            if e.get("n_panels"):
                parts.append(f"{e['n_panels']} panels")
            if e.get("n_labels"):
                parts.append(f"{e['n_labels']} labels")
            if e.get("n_results"):
                parts.append(f"{e['n_results']} results")
            t.setItem(r, 5, QtWidgets.QTableWidgetItem(", ".join(parts)))
        t.setSortingEnabled(True)
        t.sortItems(2, Qt.DescendingOrder)
        if entries:
            if getattr(self, "_checker", None) is None:
                self._checker = self.lib.status_checker(self)
                self._checker.done.connect(self._on_status)
            self._checker.check(entries)
        if t.rowCount():
            t.selectRow(0)
        self._filter(self.ed_filter.text())
        self._sel_changed()

    def _filter(self, text):
        text = text.strip().lower()
        for r in range(self.table.rowCount()):
            row = " ".join(self.table.item(r, c).text().lower()
                           for c in range(self.table.columnCount()) if self.table.item(r, c))
            self.table.setRowHidden(r, bool(text) and text not in row)

    def _on_status(self, results):
        """States of the background check (drives that answer late or not at all)."""
        t = self.table
        for r in range(t.rowCount()):
            it = t.item(r, 0)
            st = results.get(it.data(Qt.UserRole)) if it is not None else None
            if st is None:
                continue
            si = t.item(r, 4)
            if si is None:
                continue
            si.setText(f"{STATE_DOT[st[0]]}  {st[1]}")
            si.setForeground(STATE_COLOR[st[0]])
            si.setData(Qt.UserRole, st[0])

    def _entry(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        f = self.table.item(rows[0].row(), 0).data(Qt.UserRole)
        return next((e for e in self.lib.entries if e["file"] == f), None)

    def _sel_changed(self):
        on = self._entry() is not None
        for b in (self.b_open, self.b_rename, self.b_show, self.b_remove):
            b.setEnabled(on)

    def _open(self):
        e = self._entry()
        if e is None:
            return
        self.accept()
        self.win.open_library_entry(e)

    def _rename(self):
        e = self._entry()
        if e is None:
            return
        name, ok = QtWidgets.QInputDialog.getText(self, "Rename project", "Name:",
                                                  text=e.get("name", ""))
        if ok and name.strip():
            self.lib.rename(e, name)
            self.refresh()

    def _show_images(self):
        e = self._entry()
        if e is None:
            return
        out = Path(e.get("out_dir") or "")
        target = out.parent if out.name.lower() == "figure_output" else out
        if probe_exists(target) is not True:
            QtWidgets.QMessageBox.information(
                self, "Project Library", f"{target}\n\nis not reachable right now "
                f"({self.lib.status(e)[1]}).")
            return
        from .sysutil import reveal
        reveal(str(target))

    def _remove(self):
        e = self._entry()
        if e is None:
            return
        r = QtWidgets.QMessageBox.question(
            self, "Remove from library",
            f"Remove '{e.get('name', '')}' from the library?\n\nOnly the copy in the library is "
            "removed (it goes to the 'Removed' subfolder). The working project next to the "
            "images is not touched – opening it again puts it back into the library.")
        if r == QtWidgets.QMessageBox.Yes:
            self.lib.remove(e)
            self.refresh()

    def _open_folder(self):
        from .widgets import open_path
        self.lib.folder.mkdir(parents=True, exist_ok=True)
        open_path(str(self.lib.folder))

    def _change_folder(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Folder for the project library",
                                                       str(self.lib.folder))
        if not d:
            return
        try:
            self.lib.set_folder(d, move=True)
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self, "Project Library", f"Could not move: {ex}")
            return
        self.win._set_library_folder(self.lib.folder)
        self.refresh()

    def _menu(self, pos):
        e = self._entry()
        if e is None:
            return
        m = QtWidgets.QMenu(self)
        m.addAction("Open", self._open)
        m.addAction("Rename …", self._rename)
        m.addAction("Show image folder", self._show_images)
        m.addAction("Show the library copy", lambda: _reveal(e["file"]))
        m.addSeparator()
        m.addAction("Remove from library", self._remove)
        m.exec(self.table.viewport().mapToGlobal(pos))


def _reveal(path):
    from .sysutil import reveal
    reveal(str(path))


class _SortItem(QtWidgets.QTableWidgetItem):
    def __init__(self, text, key):
        super().__init__(text)
        self.key = key

    def __lt__(self, other):
        return str(self.key) < str(getattr(other, "key", other.text()))


def ask_offline(win, e, state, text, fix):
    """The images of a project are not reachable. Returns 'retry' | 'open' | 'remap' | None."""
    box = QtWidgets.QMessageBox(win)
    box.setWindowTitle("Images not connected")
    box.setIcon(QtWidgets.QMessageBox.Information)
    name = e.get("name", "")
    if state == "moved":
        box.setText(f"<b>{name}</b><br><br>The images are on {text}.<br>Use the new drive "
                    "letter? DOMA updates the paths of the project.")
        b_fix = box.addButton("Use the new drive", QtWidgets.QMessageBox.AcceptRole)
        b_open = box.addButton("Open without images", QtWidgets.QMessageBox.ActionRole)
        box.addButton(QtWidgets.QMessageBox.Cancel)
        box.exec()
        c = box.clickedButton()
        return "remap" if c is b_fix else "open" if c is b_open else None
    if state == "offline":
        box.setText(f"<b>{name}</b><br><br>The images of this project are on "
                    f"{text.replace(' not connected', '')}, which is <b>not connected</b>."
                    "<br><br>Connect the drive and click <i>Try again</i> – or open the "
                    "project without images: figure list, labels, results, annotations and "
                    "the lab book are there, and the images appear as soon as the drive is "
                    "connected.")
    else:
        box.setText(f"<b>{name}</b><br><br>The image folder was not found:<br>"
                    f"{(e.get('paths') or [e.get('out_dir', '')])[0]}<br><br>It may have been "
                    "moved or renamed. Open the project without images, then add the folder "
                    "again with Open Folder.")
    b_retry = box.addButton("Try again", QtWidgets.QMessageBox.AcceptRole)
    b_open = box.addButton("Open without images", QtWidgets.QMessageBox.ActionRole)
    box.addButton(QtWidgets.QMessageBox.Cancel)
    box.exec()
    c = box.clickedButton()
    return "retry" if c is b_retry else "open" if c is b_open else None
