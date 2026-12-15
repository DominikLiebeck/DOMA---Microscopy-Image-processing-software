"""Statistics tab: descriptive statistics, normality and group comparisons."""
from __future__ import annotations

import numpy as np
import pandas as pd
from PySide6 import QtCore, QtWidgets

from .. import stats as S
from .tables import DataTable, frame_to_tsv, loc

Qt = QtCore.Qt


class StatsPanel(QtWidgets.QWidget):
    def __init__(self, main, parent=None):
        super().__init__(parent)
        self.main = main
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.level = QtWidgets.QComboBox()
        self.level.addItem("Single objects", "objects")
        self.level.addItem("Well values", "wells")
        self.level.addItem("Replicate values (per data set)", "replicates")
        self.kind = QtWidgets.QComboBox()
        self.kind.addItems(["Median", "Mean", "Objects per well", "Objects per field", "Total objects"])
        self.test = QtWidgets.QComboBox()
        for k, v in S.TESTS.items():
            self.test.addItem(v, k)
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem("Each vs. control", "control")
        self.mode.addItem("All pairs", "all")
        self.corr = QtWidgets.QComboBox()
        self.corr.addItems(S.CORRECTIONS)
        self.norm = QtWidgets.QCheckBox("% of control")
        for lab, w in (("Data", self.level), ("Value", self.kind), ("Test", self.test), ("Compare", self.mode),
                       ("Correction", self.corr)):
            bar.addWidget(QtWidgets.QLabel(lab, objectName="hint"))
            bar.addWidget(w)
        bar.addWidget(self.norm)
        bar.addStretch(1)
        b = QtWidgets.QPushButton("Copy report")
        b.clicked.connect(self.copy_report)
        bar.addWidget(b)
        lay.addLayout(bar)
        self.kind_lab = bar.itemAt(2).widget()
        self.omni = QtWidgets.QLabel("", objectName="h2")
        self.omni.setWordWrap(True)
        self.omni.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.omni)
        split = QtWidgets.QSplitter(Qt.Vertical)
        self.desc = DataTable(search=False, title="Descriptive statistics")
        self.pairs = DataTable(search=False, title="Multiple comparisons")
        split.addWidget(self.desc)
        split.addWidget(self.pairs)
        split.setSizes([300, 300])
        lay.addWidget(split, 1)
        self.notes = QtWidgets.QLabel("", objectName="hint")
        self.notes.setWordWrap(True)
        lay.addWidget(self.notes)
        for w in (self.level, self.kind, self.test, self.mode, self.corr):
            w.currentIndexChanged.connect(self._changed)
        self.norm.toggled.connect(self._changed)
        self.test.setCurrentIndex(0)
        self.corr.setCurrentText("Holm-Šídák")
        self._sync()

    def _changed(self, *a):
        self._sync()
        self.refresh()

    def _sync(self):
        lvl = self.level.currentData()
        self.kind.setEnabled(lvl != "objects")
        t = self.test.currentData()
        self.corr.setEnabled(t not in ("anova",))

    def state(self):
        return {"level": self.level.currentData(), "kind": self.kind.currentText(), "test": self.test.currentData(),
                "mode": self.mode.currentData(), "corr": self.corr.currentText(), "norm": self.norm.isChecked()}

    def set_state(self, s):
        if not s:
            return
        for w, k in ((self.level, "level"), (self.test, "test"), (self.mode, "mode")):
            i = w.findData(s.get(k))
            if i >= 0:
                w.setCurrentIndex(i)
        if s.get("kind"):
            self.kind.setCurrentText(s["kind"])
        if s.get("corr"):
            self.corr.setCurrentText(s["corr"])
        self.norm.setChecked(bool(s.get("norm")))

    def refresh(self):
        p = self.main.project
        m = self.main.current_measure()
        st = self.state()
        groups = p.group_order()
        if not groups or not m:
            self.omni.setText("Assign wells to samples in the 'Plate layout' tab to compare groups.")
            self.desc.set_frame(pd.DataFrame())
            self.pairs.set_frame(pd.DataFrame())
            self.notes.setText("")
            return
        data = p.values(st["level"], m, st["kind"], st["norm"])
        gv = {g: data.loc[data["Group"] == g, "Value"].to_numpy(float) for g in groups}
        recs = []
        for g, v in gv.items():
            d = S.describe(v)
            pn, tn = S.normality(v)
            rec = {"Sample": g}
            rec.update({k: d[k] for k in ["N", "Mean", "SD", "SEM", "Median", "Q1", "Q3", "Min", "Max",
                                           "95% CI low", "95% CI high", "CV %"]})
            rec["Normality P"] = pn
            rec["Normal?"] = "" if not np.isfinite(pn) else ("Yes" if pn >= 0.05 else "No")
            recs.append(rec)
        desc = pd.DataFrame(recs)
        self.desc.model.color_col = "Sample"
        self.desc.model.color_fn = p.color
        self.desc.set_frame(desc)
        matched = None
        if st["test"] in ("paired", "ratio_paired"):
            rep = p.values("replicates", m, st["kind"] if st["level"] != "objects" else "Median", st["norm"])
            matched = {g: rep[rep["Group"] == g].set_index("Data set")["Value"] for g in groups}
        try:
            omni, df, notes = S.compare(gv, st["test"], st["mode"], p.control, st["corr"], matched)
        except Exception as e:
            omni, df, notes = None, pd.DataFrame(), [f"Test failed: {e}"]
        show = df.copy()
        for c in ("P (raw)", "P (adjusted)"):
            if c in show:
                show[c] = [loc(S.fmt_p(x)) for x in show[c]]
        self.pairs.set_frame(show.drop(columns=[c for c in ("Group A", "Group B") if c in show]))
        lvl_txt = {"objects": "single objects", "wells": "well values", "replicates": "replicate values"}[st["level"]]
        txt = f"{p.measure_label(m) if st['level'] == 'objects' or st['kind'] in ('Median', 'Mean') else st['kind']}" \
              f" — {lvl_txt}"
        if st["level"] != "objects":
            txt = f"{st['kind']} per {'well' if st['level'] == 'wells' else 'data set'} of {p.measure_label(m)}" \
                if st["kind"] in ("Median", "Mean") else f"{st['kind']} ({lvl_txt})"
        if omni:
            txt += f"<br><span style='font-weight:400'>{omni['Test']}: {omni['Statistic']}, " \
                   f"P = {S.fmt_p(omni['P'])} ({S.stars(omni['P'])})</span>"
        self.omni.setText(txt)
        if st["mode"] == "control" and not p.control:
            notes = ["No control selected (★ in the sample list) – all pairs were compared."] + notes
        if st["level"] == "objects":
            notes.append("Note: single objects are pseudo-replicates; for publication compare well or "
                         "replicate values (or use a SuperPlot).")
        self.notes.setText("  ".join(notes))
        self._report = (txt.replace("<br>", "\n").replace("<span style='font-weight:400'>", "")
                        .replace("</span>", ""), desc, df, notes)

    def copy_report(self):
        if not getattr(self, "_report", None):
            return
        txt, desc, df, notes = self._report
        out = [txt, "", "Descriptive statistics", frame_to_tsv(desc), "", "Multiple comparisons",
               frame_to_tsv(df.drop(columns=[c for c in ("Group A", "Group B") if c in df])), ""] + notes
        QtWidgets.QApplication.clipboard().setText("\n".join(out))
        self.main.status("Statistics report copied.")
