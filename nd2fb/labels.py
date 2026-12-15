"""Channel labels in preview and PDF.

A panel title is taken from the most specific level that has a label:
    section  >  file  >  all images with this number of channels  >  name stored in the file
Section and file labels are keyed by the channel's original name (from the image file), so
the same channel gets the same label in every row of a section, even if the images have a
different number or order of channels."""

from PySide6 import QtWidgets
from PySide6.QtCore import Qt

MERGE_KEY = "__merge__"
LEVELS = ("section", "file", "set", "orig")
LEVEL_TEXT = {"section": "section", "file": "file", "set": "all images with this number of "
              "channels", "orig": "image file"}


def channel_keys(names):
    """Stable key per channel: its original name (lower case); repeated names get '#2' ..."""
    seen, out = {}, []
    for nm in names:
        k = str(nm).strip().lower()
        seen[k] = seen.get(k, 0) + 1
        out.append(k if seen[k] == 1 else f"{k}#{seen[k]}")
    return out


def pick(chain, below=None):
    """Label of a chain {level: label or None}; below = only levels below this one."""
    order = LEVELS if below is None else LEVELS[LEVELS.index(below) + 1:]
    for lv in order:
        if chain.get(lv):
            return chain[lv]
    return chain.get("orig") or ""


class LabelsDialog(QtWidgets.QDialog):
    """Table of channels with an editable label each.
    rows: [{"key", "channel", "info", "label", "inherited", "warn"}]"""

    def __init__(self, parent, title, intro, rows, merge=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(560)
        self.rows = rows + ([merge] if merge else [])
        v = QtWidgets.QVBoxLayout(self)
        lab = QtWidgets.QLabel(intro)
        lab.setWordWrap(True)
        lab.setTextFormat(Qt.RichText)
        v.addWidget(lab)
        g = QtWidgets.QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(5)
        for col, text in enumerate(("Channel in the file", "Label", "")):
            h = QtWidgets.QLabel(text)
            h.setObjectName("sechead")
            g.addWidget(h, 0, col)
        self.edits = {}
        for r, row in enumerate(self.rows, 1):
            name = QtWidgets.QLabel(row["channel"])
            name.setToolTip(row.get("info", ""))
            ed = QtWidgets.QLineEdit(row.get("label") or "")
            ed.setPlaceholderText(row.get("inherited") or "")
            ed.setClearButtonEnabled(True)
            ed.setMinimumWidth(200)
            ed.setToolTip("Empty = use the label shown in gray")
            info = QtWidgets.QLabel(row.get("info", ""))
            info.setObjectName("hint")
            info.setWordWrap(True)
            if row.get("warn"):
                info.setText(row["warn"])
                info.setStyleSheet("color: #ffb454;")

                def upd(text, info=info, warn=row["warn"]):
                    ok = bool(text.strip())
                    info.setText("\u2713 one label for all rows" if ok else warn)
                    info.setStyleSheet("color: #7bd88f;" if ok else "color: #ffb454;")
                ed.textChanged.connect(upd)
                upd(ed.text())
            g.addWidget(name, r, 0)
            g.addWidget(ed, r, 1)
            g.addWidget(info, r, 2)
            self.edits[row["key"]] = ed
            ed.setProperty("differs", bool(row.get("warn")))
        g.setColumnStretch(1, 1)
        g.setColumnStretch(2, 1)
        v.addLayout(g)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok |
                                        QtWidgets.QDialogButtonBox.Cancel)
        b_clear = bb.addButton("Clear all", QtWidgets.QDialogButtonBox.ResetRole)
        b_clear.setToolTip("Remove all labels of this level (the gray labels are used again)")
        b_clear.clicked.connect(lambda: [e.clear() for e in self.edits.values()])
        b_fill = bb.addButton("Fill in", QtWidgets.QDialogButtonBox.ActionRole)
        b_fill.setToolTip("Copy the gray labels into the fields, to fix them for this level")
        b_fill.clicked.connect(self._fill)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def _fill(self):
        for ed in self.edits.values():
            if not ed.text().strip() and not ed.property("differs"):
                ed.setText(ed.placeholderText())

    def result_labels(self):
        return {k: ed.text().strip() for k, ed in self.edits.items() if ed.text().strip()}
