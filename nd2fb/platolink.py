"""PLATO (IN Cell Developer plate analysis) inside DOMA, linked with the plate plan.

PLATO keeps its own window, projects and settings (so a PLATO installation's settings and
recent files carry over). DOMA adds a "Plate Plan" menu to it:
  * Samples from Plate Plan … – the wells of a plate of the plate plan name the PLATO
    samples (excluded wells are excluded in PLATO too).
(The lab book with 'Add Results to Lab Book Entry' was removed in DOMA 3.23.)"""

import importlib.util
from pathlib import Path

from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Qt

NEEDS = ("pandas", "xlrd", "openpyxl", "matplotlib", "scipy")
STATS = ["N", "Median", "Mean", "SD", "SEM"]


def missing():
    return [m for m in NEEDS if importlib.util.find_spec(m) is None]


def install_packages(win, miss):
    """Offers to pip-install what PLATO needs into the Python DOMA runs with (its venv)."""
    import sys
    if getattr(sys, "frozen", False):
        QtWidgets.QMessageBox.warning(
            win, "PLATO", "PLATO needs the Python packages " + ", ".join(miss) + ".\n\n"
            "Run the DOMA installer once more – it adds them.")
        return False
    r = QtWidgets.QMessageBox.question(
        win, "PLATO", "PLATO needs these Python packages: <b>" + ", ".join(miss) + "</b>.<br><br>"
        "Install them now into the Python environment DOMA runs with?<br>"
        f"<small>{sys.executable}</small><br><br>(pip, needs internet, about a minute)")
    if r != QtWidgets.QMessageBox.Yes:
        return False
    proc = QtCore.QProcess(win)
    proc.setProcessChannelMode(QtCore.QProcess.MergedChannels)
    out = []
    proc.readyRead.connect(lambda: out.append(bytes(proc.readAll()).decode("utf-8", "replace")))
    dlg = QtWidgets.QProgressDialog("Installing " + ", ".join(miss) + " …", "Cancel", 0, 0, win)
    dlg.setWindowTitle("PLATO")
    dlg.setMinimumDuration(0)
    dlg.setWindowModality(Qt.WindowModal)
    loop = QtCore.QEventLoop()
    proc.finished.connect(loop.quit)
    dlg.canceled.connect(proc.kill)
    py = sys.executable
    if py.lower().endswith("pythonw.exe"):          # pip prints – use the console python
        alt = py[:-len("pythonw.exe")] + "python.exe"
        py = alt if Path(alt).exists() else py
    proc.start(py, ["-m", "pip", "install", "--disable-pip-version-check", *miss])
    if proc.state() != QtCore.QProcess.NotRunning:
        loop.exec()
    dlg.close()
    importlib.invalidate_caches()
    left = missing()
    if left:
        QtWidgets.QMessageBox.warning(win, "PLATO", "Installing did not work:\n\n" +
                                      "".join(out)[-1500:])
        return False
    return True


def _alive(w):
    if w is None:
        return False
    try:
        w.isVisible()
        return True
    except RuntimeError:            # deleted on the C++ side
        return False


def open_plato(win, files=None):
    """PLATO as a mode of the DOMA window (one page next to Plates & Slides), optionally
    opening files / projects. Nothing to install: PLATO is part of DOMA."""
    w = getattr(win, "_plato", None)
    if not _alive(w):
        miss = missing()
        if miss and not install_packages(win, miss):
            _uncheck(win)
            return None
        QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            from plato.main import resource
            from plato.ui.mainwindow import MainWindow
            from plato.ui.style import dark_palette, qss
            w = MainWindow([])
            w.setWindowFlags(Qt.Widget)          # a page of the DOMA window, not a window
            w.setPalette(dark_palette())
            w.setStyleSheet(qss(resource("x").parent))
            _add_menu(win, w)
            w.statusBar().setSizeGripEnabled(False)   # the window has its own corner
            compact(w)
            # the page never makes the DOMA window larger than the screen: if a screen is
            # really small, the page scrolls instead
            holder = QtWidgets.QScrollArea()
            holder.setObjectName("plato_holder")
            holder.setWidgetResizable(True)
            holder.setFrameShape(QtWidgets.QFrame.NoFrame)
            holder.setWidget(w)
            win.central.addWidget(holder)
            win._plato_holder = holder
        except Exception as e:
            from . import crashlog
            crashlog.log_exception(type(e), e, e.__traceback__)
            QtWidgets.QMessageBox.warning(win, "PLATO", f"PLATO could not start:\n\n{e}")
            _uncheck(win)
            return None
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        win._plato = w
    win.set_plan(True, page="plato")
    if files:
        w.open_paths([str(f) for f in files])
    if win.isMinimized():
        win.showNormal()
    return w


def compact(root):
    """PLATO's tool rows are full of wide combo boxes: as one page of the DOMA window they
    would make the window wider than the screen. Combos show a shorter text (their list
    still shows the whole entries) and long hints wrap."""
    for cb in root.findChildren(QtWidgets.QComboBox):
        if cb.property("doma_compact"):
            continue
        full = cb.sizeHint().width()
        cb.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        cb.setMinimumContentsLength(9)
        cb.view().setMinimumWidth(full)
        cb.setProperty("doma_compact", True)
    for lab in root.findChildren(QtWidgets.QLabel):
        if lab.wordWrap() or lab.minimumSizeHint().width() <= 360:
            continue
        p, in_bar = lab.parentWidget(), False
        while p is not None and p is not root:
            if isinstance(p, (QtWidgets.QStatusBar, QtWidgets.QToolBar)):
                in_bar = True
                break
            p = p.parentWidget()
        if not in_bar:                       # a bar keeps one line: the text is cut instead
            lab.setWordWrap(True)
        lab.setMinimumWidth(0)
        lab.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
    # lists whose height was measured before DOMA's style applied: measure again
    for lw in root.findChildren(QtWidgets.QListWidget):
        if lw.minimumHeight() == lw.maximumHeight() and lw.count():
            lw.setFixedHeight(sum(lw.sizeHintForRow(i) for i in range(lw.count())) + 8)
    for tw in root.findChildren(QtWidgets.QTabWidget):
        tw.setSizePolicy(QtWidgets.QSizePolicy.Ignored, tw.sizePolicy().verticalPolicy())


def _uncheck(win):
    a = getattr(win, "A", {}).get("mode_plato")
    if a is not None:
        a.blockSignals(True)
        a.setChecked(False)
        a.blockSignals(False)


def _add_menu(win, pw):
    mb = pw.menuBar()
    help_act = next((a for a in mb.actions() if a.text().replace("&", "") == "Help"), None)
    m = QtWidgets.QMenu("Plate &Plan", mb)
    m.addAction("&Samples from Plate Plan…", lambda: samples_from_plate(win, pw))
    m.addSeparator()
    m.addAction("Show the Plate Plan", lambda: _show_doma(win))
    if help_act is not None:
        mb.insertMenu(help_act, m)
    else:
        mb.addMenu(m)
    pw._doma_menu = m


def _show_doma(win):
    win.set_plan(True)
    win.labbook.show_entry()
    if win.isMinimized():
        win.showNormal()
    win.raise_()
    win.activateWindow()


# ------------------------------------------------------------------ samples from the plate plan
def well_label(v, mode):
    """Name of the PLATO sample for a plate plan well ({"s", "c", "x"})."""
    s, c = (v or {}).get("s", ""), (v or {}).get("c", "")
    if mode == "s":
        return s or c
    if mode == "c":
        return c or s
    return " · ".join(x for x in (s, c) if x)


class SamplesDialog(QtWidgets.QDialog):
    def __init__(self, parent, model, project):
        super().__init__(parent)
        self.setWindowTitle("Samples from the plate plan")
        self.model, self.project = model, project
        f = QtWidgets.QFormLayout(self)
        title = model.title or "(untitled entry)"
        f.addRow(QtWidgets.QLabel(f"Lab book entry: <b>{title}</b>"))
        self.plate = QtWidgets.QComboBox()
        for p in model.plates:
            n = sum(1 for v in p["wells"].values() if v.get("s") or v.get("c"))
            self.plate.addItem(f"{p['name']}  ({n} wells, {p.get('fmt', '')})", p["uid"])
        f.addRow("Plate", self.plate)
        self.mode = QtWidgets.QComboBox()
        for code, text in (("sc", "Sample · Condition"), ("s", "Sample"), ("c", "Condition")):
            self.mode.addItem(text, code)
        f.addRow("PLATO sample =", self.mode)
        self.lst = QtWidgets.QListWidget()
        self.lst.setMaximumHeight(140)
        for d in project.datasets:
            it = QtWidgets.QListWidgetItem(f"{d.name}  ({len(d.imaged_wells)} wells)")
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked)
            self.lst.addItem(it)
        f.addRow("Data sets", self.lst)
        self.ck_x = QtWidgets.QCheckBox("Exclude the wells that are excluded in the plate plan")
        self.ck_x.setChecked(True)
        f.addRow(self.ck_x)
        self.ck_clear = QtWidgets.QCheckBox("Unassign wells without a sample in the plate plan")
        self.ck_clear.setChecked(True)
        f.addRow(self.ck_clear)
        self.preview = QtWidgets.QLabel()
        self.preview.setObjectName("hint")
        self.preview.setWordWrap(True)
        f.addRow(self.preview)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok |
                                        QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)
        self.plate.currentIndexChanged.connect(self._preview)
        self.mode.currentIndexChanged.connect(self._preview)
        self._preview()

    def datasets(self):
        return [d for i, d in enumerate(self.project.datasets)
                if self.lst.item(i).checkState() == Qt.Checked]

    def _preview(self):
        p = self.model.plate(self.plate.currentData())
        if p is None:
            return
        names = {}
        for w, v in p["wells"].items():
            lab = well_label(v, self.mode.currentData())
            if lab and not v.get("x"):
                names[lab] = names.get(lab, 0) + 1
        imaged = set()
        for d in self.project.datasets:
            imaged |= set(d.imaged_wells)
        hit = sum(1 for w in imaged if well_label(p["wells"].get(w), self.mode.currentData()))
        txt = ", ".join(f"{k} ({n})" for k, n in list(names.items())[:12])
        self.preview.setText(f"{len(names)} samples: {txt or '–'}<br>{hit} of {len(imaged)} "
                             "imaged wells have a sample on this plate.")


def samples_from_plate(win, pw):
    model = win.plan_page.model
    if not model.plates:
        QtWidgets.QMessageBox.information(
            pw, "Samples from the plate plan", "The plate plan has no plate yet.\n\n"
            "In DOMA: Plates & Slides › Plate plan – draw the plate with its samples, then "
            "try again.")
        return
    if not pw.project.datasets:
        QtWidgets.QMessageBox.information(pw, "Samples from the plate plan",
                                          "Import the IN Cell data first (File › Import).")
        return
    dlg = SamplesDialog(pw, model, pw.project)
    if dlg.exec() != QtWidgets.QDialog.Accepted:
        return
    plate = model.plate(dlg.plate.currentData())
    mode = dlg.mode.currentData()
    n_wells = n_x = 0
    sets = dlg.datasets()
    with pw.edit():
        for d in sets:
            for w in d.imaged_wells:
                v = plate["wells"].get(w) or {}
                lab = well_label(v, mode)
                if lab:
                    pw.project.assign(d, [w], lab)
                    n_wells += 1
                elif dlg.ck_clear.isChecked():
                    pw.project.assign(d, [w], None)
                if dlg.ck_x.isChecked():
                    if v.get("x"):
                        d.excluded_wells.add(w)
                        n_x += 1
                    else:
                        d.excluded_wells.discard(w)
        # colours of the plate plan (sample or condition layer)
        if mode in ("s", "c"):
            for g in pw.project.groups:
                col = _layer_color(model, mode, g.name)
                if col:
                    g.color = col
        pw.project.cleanup_groups()
    pw.project.ui["labbook"] = {"entry": model.uid, "plate": plate["uid"], "mode": mode}
    pw.status(f"Samples from '{plate['name']}': {n_wells} wells in {len(sets)} data set(s)"
              + (f", {n_x} excluded" if n_x else "") + ".", 10000)


def _layer_color(model, layer, name):
    try:
        if model.entry(layer, name) is None:
            return None
        return model.color(layer, name)
    except Exception:
        return None
