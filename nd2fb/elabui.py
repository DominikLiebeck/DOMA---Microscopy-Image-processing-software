"""eLabFTW in the lab book: settings dialog and 'Send to eLabFTW' (see elab.py)."""

import threading
import webbrowser
from datetime import datetime
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

from . import elab


class SettingsDialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("eLabFTW connection")
        self.setMinimumWidth(520)
        s = elab.load_settings()
        f = QtWidgets.QFormLayout(self)
        intro = QtWidgets.QLabel(
            "DOMA can create the experiment in eLabFTW and update it whenever you send the "
            "entry again. You need a personal <b>API key</b>: in eLabFTW click your name › "
            "<i>Settings</i> › <i>API keys</i>, create a key with <b>Read/Write</b> access and "
            "paste it here. It is stored encrypted for your Windows user.")
        intro.setWordWrap(True)
        f.addRow(intro)
        self.ed_url = QtWidgets.QLineEdit(s["url"])
        self.ed_url.setPlaceholderText("https://elabftw.your-institute.de")
        f.addRow("Address", self.ed_url)
        row = QtWidgets.QHBoxLayout()
        self.ed_key = QtWidgets.QLineEdit(s["key"])
        self.ed_key.setEchoMode(QtWidgets.QLineEdit.Password)
        self.ed_key.setPlaceholderText("e.g. 3-a1b2c3…")
        row.addWidget(self.ed_key, 1)
        ck = QtWidgets.QToolButton()
        ck.setText("Show")
        ck.setCheckable(True)
        ck.toggled.connect(lambda on: self.ed_key.setEchoMode(
            QtWidgets.QLineEdit.Normal if on else QtWidgets.QLineEdit.Password))
        row.addWidget(ck)
        f.addRow("API key", row)
        self.ck_attach = QtWidgets.QCheckBox("Attach result files (QC reports, Excel, CSV)")
        self.ck_attach.setChecked(s["attach"])
        f.addRow(self.ck_attach)
        self.ck_verify = QtWidgets.QCheckBox("Check the server certificate (recommended)")
        self.ck_verify.setChecked(s["verify"])
        f.addRow(self.ck_verify)
        self.result = QtWidgets.QLabel("")
        self.result.setWordWrap(True)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save |
                                        QtWidgets.QDialogButtonBox.Cancel)
        b_test = bb.addButton("Test connection", QtWidgets.QDialogButtonBox.ActionRole)
        b_test.clicked.connect(self.test)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        f.addRow(self.result)
        f.addRow(bb)

    def client(self):
        return elab.Client(self.ed_url.text(), self.ed_key.text(), self.ck_verify.isChecked(),
                           timeout=20)

    def test(self):
        if not self.ed_url.text().strip() or not self.ed_key.text().strip():
            self.result.setText("<span style='color:#ffb454'>Address and API key are "
                                "needed.</span>")
            return False
        QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            me = self.client().me() or {}
        except elab.ElabError as e:
            self.result.setText(f"<span style='color:#ff7b72'>{e}</span>")
            return False
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        name = me.get("fullname") or " ".join(x for x in (me.get("firstname"), me.get("lastname"))
                                              if x) or "?"
        team = me.get("team_name") or ""
        self.result.setText(f"<span style='color:#7ee787'>Connected as <b>{name}</b>"
                            f"{(' · ' + team) if team else ''}.</span>")
        return True

    def save(self):
        elab.save_settings(self.ed_url.text(), self.ed_key.text(), self.ck_verify.isChecked(),
                           self.ck_attach.isChecked())
        self.accept()


class _Bridge(QtCore.QObject):
    log = Signal(str)
    done = Signal(object, object)          # state, error


def entry_files(model):
    """Result files of the entry that are attached in eLabFTW."""
    out = []
    for a in model.analyses:
        if not a.get("include", True):
            continue
        for f in ([a.get("qc")] if a.get("qc") else []) + list(a.get("files") or []):
            if f and Path(f).suffix.lower() in (".pdf", ".xlsx", ".csv", ".png", ".tif",
                                                ".tiff", ".json", ".txt", ".plato"):
                out.append(f)
    return out


def send_entry(win, page=None):
    """Creates / updates the eLabFTW experiment of the open lab book entry."""
    page = page or win.plan_page
    nb = page.notebook_page
    model = page.model
    s = elab.load_settings()
    if not elab.configured(s):
        dlg = SettingsDialog(win)
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return None
        s = elab.load_settings()
        if not elab.configured(s):
            return None
    win.labbook.current_entry()
    from .labbook import entry_html, plate_pngs
    sec = nb.sections()
    col = elab.Collector()
    QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        pics = plate_pngs(model) if sec.get("picture") else None
        body = entry_html(model, page.store, sec, pics, title=False, img=col)
    finally:
        QtWidgets.QApplication.restoreOverrideCursor()
    title = nb.title_text()
    files = entry_files(model)
    client = elab.Client(s["url"], s["key"], s["verify"])
    state0 = dict(model.elab or {})
    dlg = QtWidgets.QProgressDialog("Connecting to eLabFTW …", None, 0, 0, win)
    dlg.setWindowTitle("Send to eLabFTW")
    dlg.setMinimumDuration(0)
    dlg.setWindowModality(Qt.WindowModal)
    dlg.setMinimumWidth(420)
    br = _Bridge()
    br.log.connect(dlg.setLabelText)
    res = {}
    loop = QtCore.QEventLoop()

    def finished(state, err):
        res["state"], res["err"] = state, err
        loop.quit()
    br.done.connect(finished)

    def work():
        try:
            st = elab.sync(client, state0, title, body, col.images, files, model.date,
                           log=br.log.emit, attach=s["attach"])
            br.done.emit(st, None)
        except Exception as e:           # network errors are shown, never crash DOMA
            br.done.emit(None, e)
    threading.Thread(target=work, daemon=True, name="elab-sync").start()
    dlg.show()
    loop.exec()
    dlg.close()
    err = res.get("err")
    if err is not None:
        if not isinstance(err, elab.ElabError):
            from . import crashlog
            crashlog.log_exception(type(err), err, err.__traceback__)
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Warning, "Send to eLabFTW",
                                    f"The entry could not be sent:\n\n{err}", parent=win)
        b_set = box.addButton("Settings…", QtWidgets.QMessageBox.ActionRole)
        box.addButton(QtWidgets.QMessageBox.Close)
        box.exec()
        if box.clickedButton() is b_set:
            SettingsDialog(win).exec()
        return None
    st = res["state"]
    first = not state0.get("id") or state0.get("id") != st.get("id")
    model.elab = st
    win.labbook.save_current()
    page.refresh_elab()
    win.status(f"Sent to eLabFTW: experiment {st['id']}", "ok", 8000)
    box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Information, "Send to eLabFTW",
                                ("The experiment was created in eLabFTW." if first else
                                 "The experiment in eLabFTW was updated.") +
                                "\n\nSend again whenever something changed – only the DOMA "
                                "part of the text is replaced.", parent=win)
    b_open = box.addButton("Open in the browser", QtWidgets.QMessageBox.AcceptRole)
    box.addButton(QtWidgets.QMessageBox.Close)
    box.exec()
    if box.clickedButton() is b_open:
        webbrowser.open(st["url"])
    return st


def open_in_browser(model):
    url = (model.elab or {}).get("url")
    if url:
        webbrowser.open(url)
        return True
    return False


def unlink(win, page=None):
    page = page or win.plan_page
    if not (page.model.elab or {}).get("id"):
        return
    r = QtWidgets.QMessageBox.question(
        win, "eLabFTW", "Unlink this entry from its eLabFTW experiment? The next 'Send' "
        "creates a new experiment (the old one stays in eLabFTW).")
    if r == QtWidgets.QMessageBox.Yes:
        page.model.elab = {}
        win.labbook.save_current()
        page.refresh_elab()


def status_text(model):
    e = model.elab or {}
    if not e.get("id"):
        return "Not in eLabFTW yet"
    when = str(e.get("synced", ""))[:16].replace("T", " ")
    try:
        d = datetime.fromisoformat(e.get("synced", ""))
        if d.date() == datetime.now().date():
            when = "today " + d.strftime("%H:%M")
    except (TypeError, ValueError):
        pass
    return f"eLabFTW experiment {e['id']} · sent {when}"


def elab_menu(win, page, parent=None):
    m = QtWidgets.QMenu(parent)
    model = page.model
    a = m.addAction("Send to eLabFTW (create / update)", lambda: send_entry(win, page))
    a.setShortcut(QtGui.QKeySequence("Ctrl+Shift+U"))
    m.addAction("Copy for eLabFTW (paste with Ctrl+V)", lambda: page.notebook_page.copy_entry())
    a = m.addAction("Open the experiment in the browser", lambda: open_in_browser(model))
    a.setEnabled(bool((model.elab or {}).get("url")))
    a = m.addAction("Unlink from the eLabFTW experiment", lambda: unlink(win, page))
    a.setEnabled(bool((model.elab or {}).get("id")))
    m.addSeparator()
    m.addAction("eLabFTW settings…", lambda: (SettingsDialog(win).exec(), page.refresh_elab()))
    return m
