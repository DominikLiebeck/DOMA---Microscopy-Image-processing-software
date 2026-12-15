"""The 'Plates & Slides' page (no images): the plate plan (samples, conditions, stainings of
the wells), the global slide storage and the staining library.

DOMA up to 3.22 had a lab book here (entries with notebook, protocol, results, eLabFTW);
it was removed in 3.23. Its files in OneDrive/DOMA/Labbook are left untouched; the plate
plan of the last open entry is taken over once."""

from datetime import date

from PySide6 import QtGui, QtWidgets
from PySide6.QtCore import Qt

from .icons import icon
from .widgets import CurrentStack

ROLE = Qt.UserRole
SIDE_STYLE = """
QWidget#lbside { background: #202226; }
QLabel#lbtitle { font-size: 14pt; font-weight: 700; color: #f0f2f5; }
QTreeWidget#lbtree { background: transparent; border: none; font-size: 10pt; }
QTreeWidget#lbtree::item { padding: 4px 2px; }
QTreeWidget#lbtree::item:selected { background: #2c5d8f; color: white; border-radius: 4px; }
QPushButton#lbnav { text-align: left; padding: 7px 10px; border: none; border-radius: 5px;
    font-weight: 600; color: #c9ced8; background: transparent; }
QPushButton#lbnav:hover { background: #2c2f35; }
QPushButton#lbnav:checked { background: #2c5d8f; color: white; }
"""


def _fmt_day(iso):
    try:
        return date.fromisoformat(str(iso)[:10]).strftime("%d.%m.")
    except ValueError:
        return ""


def _short_title(hd):
    """List text: a day entry with its default title shows only the weekday."""
    title = hd.get("title") or "(untitled)"
    if hd.get("kind") == "day":
        try:
            d = date.fromisoformat(str(hd.get("date"))[:10])
            if title == d.strftime("%A, %d %B %Y"):
                return f"{d.strftime('%A')} · day log"
        except ValueError:
            pass
    return title


def _month(iso):
    try:
        return date.fromisoformat(str(iso)[:10]).strftime("%B %Y")
    except ValueError:
        return "Without date"


# ==========================================================================
# library (global stainings + protocol steps)
# ==========================================================================
class _SignalProxy:
    """model.changed of the library = the 'changed' signal of the lab storage."""

    def __init__(self, sig):
        self.sig = sig

    def emit(self, *a):
        self.sig.emit()

    def connect(self, fn):
        self.sig.connect(fn)


class LibraryStainings:
    """The staining library with the interface of the plan model (layer 't') - so the
    staining editor works on it unchanged."""

    def __init__(self, store):
        self.store = store
        self.plates = []
        self.uid = ""
        self.changed = _SignalProxy(store.changed)

    @property
    def stainings(self):
        return self.store.library["stainings"]

    def entries(self, layer):
        return self.stainings if layer == "t" else []

    def entry(self, layer, name):
        return next((e for e in self.entries(layer) if e["name"] == name), None)

    def counts(self, layer, uid=None):
        return {}

    def color(self, layer, name):
        e = self.entry(layer, name)
        return e["color"] if e else "#888888"

    def ensure(self, layer, name, color=None):
        from .plate import STAIN_COLORS
        e = self.entry("t", name)
        if e is None:
            used = {x["color"] for x in self.stainings}
            col = color or next((c for c in STAIN_COLORS if c not in used), STAIN_COLORS[0])
            e = {"name": str(name).strip(), "color": col, "items": []}
            self.stainings.append(e)
        return e

    def rename(self, layer, old, new):
        e = self.entry("t", old)
        if e is not None and new and not self.entry("t", new):
            e["name"] = new
            self.store.changed.emit()

    def recolor(self, layer, name, color):
        e = self.entry("t", name)
        if e is not None:
            e["color"] = color
            self.store.changed.emit()

    def delete_entry(self, layer, name):
        self.store.library["stainings"] = [e for e in self.stainings if e["name"] != name]
        self.store.changed.emit()

    def checkpoint(self):
        self.store.checkpoint()


class StepsEditor(QtWidgets.QWidget):
    """Protocol step templates (the buttons of the Protocol page), edited in place."""

    def __init__(self, store):
        super().__init__()
        from .labbook import TemplatesDialog
        self.store = store
        self.autos = TemplatesDialog.AUTOS
        v = QtWidgets.QVBoxLayout(self)
        lab = QtWidgets.QLabel("One button per step on the <b>Protocol</b> page of every entry. "
                               "<i>Fills in</i> adds text from the entry (antibodies with "
                               "dilutions, conditions, slides).")
        lab.setObjectName("hint")
        lab.setWordWrap(True)
        v.addWidget(lab)
        self.t = QtWidgets.QTableWidget(0, 3)
        self.t.setHorizontalHeaderLabels(["Step", "Default text", "Fills in"])
        self.t.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.t.setColumnWidth(0, 190)
        self.t.setColumnWidth(2, 190)
        self.t.verticalHeader().setVisible(False)
        self.t.itemChanged.connect(self._save)
        v.addWidget(self.t, 1)
        row = QtWidgets.QHBoxLayout()
        for text, fn in (("+ Step", self._add_row), ("Remove", self._remove),
                         ("Up", lambda: self._move(-1)), ("Down", lambda: self._move(1))):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        self._sync = False
        self.refresh()

    def refresh(self):
        self._sync = True
        try:
            self.t.setRowCount(0)
            for st in self.store.library["steps"]:
                self._insert(st)
        finally:
            self._sync = False

    def _insert(self, st, row=None):
        r = self.t.rowCount() if row is None else row
        self.t.insertRow(r)
        self.t.setItem(r, 0, QtWidgets.QTableWidgetItem(st.get("name", "")))
        self.t.setItem(r, 1, QtWidgets.QTableWidgetItem(st.get("text", "")))
        cb = QtWidgets.QComboBox()
        for code, text in self.autos:
            cb.addItem(text, code)
        cb.setCurrentIndex(max(0, cb.findData(st.get("auto", ""))))
        cb.currentIndexChanged.connect(lambda *_: self._save())
        self.t.setCellWidget(r, 2, cb)

    def steps(self):
        out = []
        for r in range(self.t.rowCount()):
            name = (self.t.item(r, 0).text() if self.t.item(r, 0) else "").strip()
            if name:
                out.append({"name": name, "text": self.t.item(r, 1).text() if self.t.item(r, 1)
                            else "", "auto": self.t.cellWidget(r, 2).currentData() or ""})
        return out

    def _save(self, *_):
        if self._sync:
            return
        new = self.steps()
        if new != self.store.library["steps"]:
            self.store.checkpoint()
            self.store.library["steps"] = new
            self.store.changed.emit()

    def _add_row(self):
        self._sync = True
        self._insert({"name": "New step"})
        self._sync = False
        self._save()
        self.t.setCurrentCell(self.t.rowCount() - 1, 0)
        self.t.editItem(self.t.item(self.t.rowCount() - 1, 0))

    def _remove(self):
        r = self.t.currentRow()
        if r >= 0:
            self.t.removeRow(r)
            self._save()

    def _move(self, d):
        r = self.t.currentRow()
        st = self.steps()
        j = r + d
        if r < 0 or not (0 <= j < len(st)):
            return
        st.insert(j, st.pop(r))
        self.store.checkpoint()
        self.store.library["steps"] = st
        self.store.changed.emit()
        self.refresh()
        self.t.setCurrentCell(j, 0)


class LibraryPage(QtWidgets.QWidget):
    def __init__(self, lb):
        super().__init__()
        from .labbook import StainingPage
        self.lb = lb
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 8)
        t = QtWidgets.QLabel("<b>Staining library</b> \u2013 antibodies and dyes with their "
                             "parameters, for coverslips and plate plans")
        t.setObjectName("lbtitle")
        t.setWordWrap(True)
        v.addWidget(t)
        self.lib_model = LibraryStainings(lb.store)
        self.stainings = StainingPage(lb.page, model=self.lib_model, library=True)
        v.addWidget(self.stainings, 1)
        self.lib_model.changed.connect(self._changed)

    def _changed(self):
        if self.isVisible():
            self.stainings.refresh()

    def refresh(self):
        self.stainings.refresh()

    def focus_main(self):
        self.stainings.focus_main()


# ==========================================================================
# the page
# ==========================================================================
class LabbookPage(QtWidgets.QWidget):
    """Plates & Slides (the class keeps its old name for the code paths using it)."""

    def __init__(self, win, page):
        super().__init__()
        self.win, self.page = win, page
        self.model, self.store = page.model, page.store
        self.entries = getattr(win, "entries", None)       # old lab book: read only
        self.view = "entry"
        self.setStyleSheet(SIDE_STYLE)
        h = QtWidgets.QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        # ---------------- sidebar
        side = QtWidgets.QWidget()
        side.setObjectName("lbside")
        side.setFixedWidth(220)
        sv = QtWidgets.QVBoxLayout(side)
        sv.setContentsMargins(10, 10, 10, 10)
        sv.setSpacing(6)
        t = QtWidgets.QLabel("Plates & Slides")
        t.setObjectName("lbtitle")
        sv.addWidget(t)
        self.nav = QtWidgets.QButtonGroup(self)
        self.nav.setExclusive(True)
        self.b_plan = QtWidgets.QPushButton(icon("plate", 18), "  Plate plan")
        self.b_plan.setToolTip("Plate layout: samples, conditions and stainings of the wells "
                               "\u2013 names the images (Samples), PLATO and the counting")
        self.b_plan.clicked.connect(self.show_entry)
        self.b_slides = QtWidgets.QPushButton(icon("slides", 18), "  Slide storage")
        self.b_slides.setToolTip("All your slide boxes: which coverslip (sample, condition, "
                                 "staining) is on which slide, and where")
        self.b_slides.clicked.connect(self.show_slides)
        self.b_lib = QtWidgets.QPushButton(icon("staining", 18), "  Staining library")
        self.b_lib.setToolTip("Antibodies and dyes with host, dilution, fluorophore and lot "
                              "\u2013 reused for coverslips and plate plans")
        self.b_lib.clicked.connect(self.show_library)
        for b in (self.b_plan, self.b_slides, self.b_lib):
            b.setObjectName("lbnav")
            b.setCheckable(True)
            self.nav.addButton(b)
            sv.addWidget(b)
        sv.addStretch(1)
        h.addWidget(side)
        # ---------------- right
        from .slides import SlidesPage
        self.stack = CurrentStack()     # minimum width: shown page only
        self.stack.addWidget(page)
        self.slides = SlidesPage(page)
        self.stack.addWidget(self.slides)
        self.library = LibraryPage(self)
        self.stack.addWidget(self.library)
        h.addWidget(self.stack, 1)
        page.slides_page = self.slides          # older code paths
        self.store.changed.connect(self._store_changed)
        self._set_view("entry")

    # ---------------------------------------------------------------- views
    def _set_view(self, view):
        self.view = view
        self.stack.setCurrentIndex({"entry": 0, "slides": 1, "library": 2}[view])
        self.b_plan.setChecked(view == "entry")
        self.b_slides.setChecked(view == "slides")
        self.b_lib.setChecked(view == "library")

    def show_entry(self):
        self._set_view("entry")
        self.page.set_section(self.page.section if self.page.section in ("plates", "staining")
                              else "plates")

    def show_slides(self):
        self._set_view("slides")
        self.slides.refresh()
        self.slides.focus_main()

    def show_library(self):
        self._set_view("library")
        self.library.refresh()

    def _store_changed(self):
        if self.view == "slides":
            self.slides.store_changed()

    def keyPressEvent(self, ev):
        """Ctrl+Z / Ctrl+Y in the slide storage and the library undo there."""
        if self.view != "entry" and (ev.matches(QtGui.QKeySequence.Undo) or
                                     ev.matches(QtGui.QKeySequence.Redo) or
                                     (ev.key() == Qt.Key_Y and
                                      ev.modifiers() & Qt.ControlModifier)):
            redo = not ev.matches(QtGui.QKeySequence.Undo)
            if (self.store.redo() if redo else self.store.undo()):
                self.win.status("Redone" if redo else "Undone", "ok", 2000)
            return
        super().keyPressEvent(ev)

    # ---------------------------------------------------------------- no lab book any more
    def refresh_list(self):
        pass

    def save_current(self):
        """The plate plan is saved with the project and in the app folder (autosave);
        nothing is written to the old lab book."""
        return False

    def open_entry(self, uid, section=None):
        """Old projects: takes over the plate plan of a lab book entry (read only)."""
        try:
            if self.entries is not None and self.entries.exists(uid) and uid != self.model.uid:
                self.model.from_dict(self.entries.load(uid), signal=False)
                self.model._undo.clear()
                self.model._redo.clear()
                self.page.plateview.uid = self.model.plates[0]["uid"] if self.model.plates \
                    else None
                self.model.changed.emit()
        except Exception as e:
            self.win.status(f"Could not read the old plate plan: {e}", "err", 0)
            return False
        self.show_entry()
        return True

    def new_entry(self, kind="experiment", title=""):
        """A new, empty plate plan."""
        self.show_entry()
        return self.page.new_plan()

    def ensure_entry(self):
        if not self.model.plates:
            self.page.ensure_plate()

    def current_entry(self, create=True):
        return None

    def add_result(self, rec, show=False):
        return None
