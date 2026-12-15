"""Graph tab: live matplotlib preview + Prism-like options panel."""
from __future__ import annotations

import io

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6 import QtCore, QtGui, QtWidgets

from .. import qsettings

from .. import plotting
from ..stats import CORRECTIONS, TESTS
from .tables import frame_to_tsv

Qt = QtCore.Qt

GRAPH_TESTS = [("None", "none")] + [(v, k) for k, v in TESTS.items()]

SPEC = [
    ("Graph", [
        ("type", "Graph type", "combo", [(t, t) for t in plotting.GRAPH_TYPES]),
        ("level", "Data points", "combo", [(v, k) for k, v in plotting.LEVELS.items()]),
        ("kind", "Value per point", "combo",
         [(k, k) for k in ["Median", "Mean", "Objects per well", "Objects per field", "Total objects"]]),
        ("normalize", "% of control", "check", None),
    ]),
    ("Center && error", [
        ("center", "Center line", "combo", [(c, c) for c in plotting.CENTERS]),
        ("error", "Error bars", "combo", [(e, e) for e in plotting.ERRORS]),
        ("whiskers", "Whiskers", "combo", [(w, w) for w in plotting.WHISKERS]),
        ("show_outliers", "Show outliers", "check", None),
    ]),
    ("Points", [
        ("points", "Show individual points", "check", None),
        ("color_by", "Point colour", "combo", [("Sample", "Sample"), ("Data set (replicate)", "Data set")]),
        ("spread", "Spread", "combo", [(x, x) for x in ["Density (sina)", "Random jitter", "None"]]),
        ("jitter", "Spread width", "dspin", (0.0, 1.0, 0.05, 2)),
        ("point_size", "Point size", "dspin", (0.5, 80.0, 0.5, 1)),
        ("alpha", "Opacity", "dspin", (0.05, 1.0, 0.05, 2)),
        ("fill_alpha", "Fill opacity", "dspin", (0.0, 1.0, 0.05, 2)),
        ("group_width", "Column width", "dspin", (0.2, 1.0, 0.05, 2)),
    ]),
    ("Histogram", [
        ("bins", "Bins", "spin", (5, 400, 1, 0)),
        ("hist_norm", "Y axis", "combo", [(x, x) for x in ["Percent", "Count", "Density"]]),
        ("hist_style", "Style", "combo", [(x, x) for x in ["Step (outline)", "Filled"]]),
    ]),
    ("Axes && labels", [
        ("title", "Title", "text", None),
        ("y_label", "Y axis title", "text", "automatic"),
        ("x_label", "X axis title", "text", None),
        ("log_y", "Logarithmic value axis", "check", None),
        ("y_min", "Value axis min", "text", "auto"),
        ("y_max", "Value axis max", "text", "auto"),
        ("x_rotate", "Label angle (0 = auto)", "spin", (0, 90, 15, 0)),
        ("show_n", "Show n under groups", "check", None),
    ]),
    ("Significance", [
        ("sig_test", "Test", "combo", GRAPH_TESTS),
        ("sig_mode", "Compare", "combo", [("Each vs. control", "control"), ("All pairs", "all")]),
        ("sig_correction", "Correction", "combo", [(c, c) for c in CORRECTIONS]),
        ("sig_hide_ns", "Hide 'ns'", "check", None),
    ]),
    ("Size & font", [
        ("width_cm", "Width (cm)", "dspin", (3.0, 40.0, 0.5, 1)),
        ("height_cm", "Height (cm)", "dspin", (3.0, 40.0, 0.5, 1)),
        ("font_size", "Font size (pt)", "dspin", (5.0, 24.0, 0.5, 1)),
        ("font", "Font", "combo", [(f, f) for f in ["Arial", "Helvetica", "Calibri", "Times New Roman", "DejaVu Sans"]]),
    ]),
]

COLUMN_TYPES = ("Scatter dot plot", "Box & whiskers", "Violin", "Bar (mean ± error)", "SuperPlot")


def visible(key, s):
    t = s.get("type")
    dist = t in ("Histogram", "Cumulative distribution")
    if key == "level":
        return t != "SuperPlot"
    if key == "kind":
        return t == "SuperPlot" or s.get("level") != "objects"
    if key in ("center",):
        return t == "Scatter dot plot"
    if key == "error":
        return t in ("Scatter dot plot", "Bar (mean ± error)", "SuperPlot")
    if key in ("whiskers", "show_outliers"):
        return t == "Box & whiskers"
    if key in ("points", "color_by", "spread", "jitter", "point_size", "alpha"):
        if key == "color_by" and t == "SuperPlot":
            return False
        return not dist
    if key in ("fill_alpha",):
        return t in ("Box & whiskers", "Violin", "Bar (mean ± error)")
    if key == "group_width":
        return not dist
    if key in ("bins", "hist_norm", "hist_style"):
        return t == "Histogram"
    if key in ("x_rotate", "show_n") or key.startswith("sig_") or key in ("y_min", "y_max"):
        return not dist
    return True


class GraphPanel(QtWidgets.QWidget):
    changed = QtCore.Signal()

    def __init__(self, main, parent=None):
        super().__init__(parent)
        self.main = main
        self.settings = dict(plotting.DEFAULTS)
        self.widgets = {}
        self.rows = {}
        self.info = {}
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        # ---- preview
        left = QtWidgets.QWidget()
        lv = QtWidgets.QVBoxLayout(left)
        lv.setContentsMargins(14, 10, 14, 10)
        top = QtWidgets.QHBoxLayout()
        self.title = QtWidgets.QLabel("Graph", objectName="h2")
        top.addWidget(self.title)
        top.addStretch(1)
        self.zoom = QtWidgets.QComboBox()
        self.zoom.addItems(["75 %", "100 %", "125 %", "150 %", "200 %"])
        self.zoom.setCurrentIndex(2)
        self.zoom.currentIndexChanged.connect(self.schedule)
        top.addWidget(QtWidgets.QLabel("Zoom", objectName="hint"))
        top.addWidget(self.zoom)
        lv.addLayout(top)
        self.fig = Figure(facecolor="white")
        self.canvas = FigureCanvasQTAgg(self.fig)
        holder = QtWidgets.QWidget()
        holder.setStyleSheet("background:#1c1d20;")
        hl = QtWidgets.QGridLayout(holder)
        hl.addWidget(self.canvas, 0, 0, Qt.AlignCenter)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidget(holder)
        self.scroll.setWidgetResizable(True)
        lv.addWidget(self.scroll, 1)
        self.note = QtWidgets.QLabel("", objectName="hint")
        self.note.setWordWrap(True)
        lv.addWidget(self.note)
        ex = QtWidgets.QHBoxLayout()
        for txt, fmt_ in (("PNG", "png"), ("TIFF", "tiff"), ("SVG", "svg"), ("PDF", "pdf")):
            b = QtWidgets.QPushButton(f"Export {txt}")
            b.clicked.connect(lambda _=False, f=fmt_: self.export(f))
            ex.addWidget(b)
        self.dpi = QtWidgets.QSpinBox(minimum=72, maximum=1200, value=600, suffix=" dpi")
        ex.addWidget(self.dpi)
        ex.addStretch(1)
        b = QtWidgets.QPushButton("Copy image")
        b.clicked.connect(self.copy_image)
        ex.addWidget(b)
        b = QtWidgets.QPushButton("Copy data (Prism)")
        b.setToolTip("Copies the plotted values as a column table (one column per sample) – paste into Prism/Excel.")
        b.clicked.connect(self.copy_data)
        ex.addWidget(b)
        lv.addLayout(ex)
        lay.addWidget(left, 1)
        # ---- options
        opt = QtWidgets.QWidget()
        opt.setObjectName("central")
        ov = QtWidgets.QVBoxLayout(opt)
        ov.setContentsMargins(10, 8, 10, 8)
        for sec, items in SPEC:
            gb = QtWidgets.QGroupBox(sec)
            fl = QtWidgets.QFormLayout(gb)
            fl.setLabelAlignment(Qt.AlignRight)
            fl.setRowWrapPolicy(QtWidgets.QFormLayout.DontWrapRows)
            fl.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
            for key, label, typ, arg in items:
                w = self._make(key, typ, arg)
                self.widgets[key] = w
                if typ == "check":
                    fl.addRow("", w)
                    w.setText(label)
                    self.rows[key] = (gb, fl, w, None)
                else:
                    lab = QtWidgets.QLabel(label)
                    fl.addRow(lab, w)
                    self.rows[key] = (gb, fl, w, lab)
            ov.addWidget(gb)
            self.rows[f"__sec_{sec}"] = gb
        hb = QtWidgets.QHBoxLayout()
        b = QtWidgets.QPushButton("Reset style")
        b.clicked.connect(self.reset)
        hb.addWidget(b)
        b = QtWidgets.QPushButton("Save as default")
        b.setToolTip("New projects start with these graph settings.")
        b.clicked.connect(self.save_default)
        hb.addWidget(b)
        ov.addLayout(hb)
        ov.addStretch(1)
        sc = QtWidgets.QScrollArea()
        sc.setWidget(opt)
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setFixedWidth(392)
        sc.setFrameShape(QtWidgets.QFrame.NoFrame)
        lay.addWidget(sc)
        self.timer = QtCore.QTimer(self, singleShot=True, interval=150, timeout=self.render)
        self._loading = False
        self.load(self.settings)

    def _make(self, key, typ, arg):
        if typ == "combo":
            w = QtWidgets.QComboBox()
            w.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            w.setMinimumContentsLength(10)
            for t, v in arg:
                w.addItem(t, v)
            w.currentIndexChanged.connect(self._ui_changed)
        elif typ == "check":
            w = QtWidgets.QCheckBox()
            w.toggled.connect(self._ui_changed)
        elif typ in ("spin", "dspin"):
            lo, hi, step, dec = arg
            w = QtWidgets.QSpinBox() if typ == "spin" else QtWidgets.QDoubleSpinBox(decimals=dec)
            w.setRange(lo, hi)
            w.setSingleStep(step)
            w.valueChanged.connect(self._ui_changed)
        else:
            w = QtWidgets.QLineEdit()
            if arg:
                w.setPlaceholderText(arg)
            w.textChanged.connect(self._ui_changed)
        return w

    def load(self, s):
        self._loading = True
        merged = dict(plotting.DEFAULTS)
        merged.update(s or {})
        self.settings = merged
        for k, w in self.widgets.items():
            v = merged.get(k)
            if isinstance(w, QtWidgets.QComboBox):
                i = w.findData(v)
                w.setCurrentIndex(max(i, 0))
            elif isinstance(w, QtWidgets.QCheckBox):
                w.setChecked(bool(v))
            elif isinstance(w, (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox)):
                w.setValue(v)
            else:
                w.setText(str(v or ""))
        self._loading = False
        self._update_visibility()
        self.schedule()

    def read(self):
        for k, w in self.widgets.items():
            if isinstance(w, QtWidgets.QComboBox):
                self.settings[k] = w.currentData()
            elif isinstance(w, QtWidgets.QCheckBox):
                self.settings[k] = w.isChecked()
            elif isinstance(w, (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox)):
                self.settings[k] = w.value()
            else:
                self.settings[k] = w.text()
        return self.settings

    def _ui_changed(self, *a):
        if self._loading:
            return
        old_type = self.settings.get("type")
        self.read()
        if self.settings["type"] != old_type:
            self._type_defaults(self.settings["type"])
        self._update_visibility()
        self.schedule()
        self.changed.emit()

    def _type_defaults(self, t):
        """Sensible defaults when switching the graph type (Prism behaviour)."""
        upd = {}
        if t == "Bar (mean ± error)":
            upd = {"error": "SD"}
        elif t == "SuperPlot":
            upd = {"error": "SEM", "kind": "Median", "sig_test": "paired"
                   if self.settings.get("sig_test") != "none" else "none"}
        elif t == "Scatter dot plot":
            upd = {"error": "Interquartile range", "center": "Median"}
        if upd:
            s = dict(self.settings)
            s.update(upd)
            self.load(s)

    def _update_visibility(self):
        for k, row in self.rows.items():
            if k.startswith("__sec_"):
                continue
            gb, fl, w, lab = row
            v = visible(k, self.settings)
            w.setVisible(v)
            if lab:
                lab.setVisible(v)
        for sec, items in SPEC:
            gb = self.rows[f"__sec_{sec}"]
            gb.setVisible(any(visible(k, self.settings) for k, *_ in items))

    def schedule(self):
        self.timer.start()

    def reset(self):
        self.load(dict(plotting.DEFAULTS, type=self.settings.get("type", "Scatter dot plot")))
        self.changed.emit()

    def save_default(self):
        import json
        qsettings().setValue("graph_default", json.dumps(self.read()))
        self.main.status("Graph settings saved as default for new projects.")

    # ------------------------------------------------------------------ render / export
    def render(self):
        p = self.main.project
        m = self.main.current_measure()
        try:
            self.info = plotting.render(self.fig, p, m, self.read())
            notes = []
            if "test" in self.info:
                omni, df, nn = self.info["test"]
                if omni:
                    from ..stats import fmt_p
                    notes.append(f"{omni['Test']}: {omni['Statistic']}, P = {fmt_p(omni['P'])}.")
                notes += nn
            if self.settings.get("normalize") and not p.control:
                notes.append("Choose a control sample (★ in the sample list) to normalize.")
            self.note.setText("  ".join(notes))
        except Exception as e:     # never crash the UI because of a plotting problem
            self.fig.clear()
            ax = self.fig.add_subplot(111)
            ax.text(0.5, 0.5, f"Could not draw the graph:\n{e}", ha="center", va="center", color="#B3261E")
            ax.set_axis_off()
            self.note.setText("")
        z = [0.75, 1.0, 1.25, 1.5, 2.0][self.zoom.currentIndex()]
        dpi = self.logicalDpiX() * z
        self.fig.set_dpi(dpi)
        w, h = self.fig.get_size_inches()
        self.canvas.setFixedSize(int(w * dpi), int(h * dpi))
        self.canvas.draw_idle()
        self.title.setText(f"{self.settings['type']}  ·  {p.measure_label(m) if m else ''}")

    def _export_fig(self):
        f = Figure(facecolor="white")
        plotting.render(f, self.main.project, self.main.current_measure(), self.read())
        return f

    def export(self, fmt_):
        name = self.settings["type"].split(" ")[0].lower()
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export graph",
                                                        str(self.main.last_dir() / f"graph_{name}.{fmt_}"),
                                                        f"{fmt_.upper()} (*.{fmt_})")
        if not path:
            return
        f = self._export_fig()
        kw = {"dpi": self.dpi.value(), "facecolor": "white"}
        if fmt_ == "tiff":
            kw["pil_kwargs"] = {"compression": "tiff_lzw"}
        f.savefig(path, **kw)
        self.main.remember_dir(path)
        self.main.status(f"Graph exported: {path}")

    def copy_image(self):
        f = self._export_fig()
        buf = io.BytesIO()
        f.savefig(buf, format="png", dpi=300, facecolor="white")
        img = QtGui.QImage.fromData(buf.getvalue(), "PNG")
        QtWidgets.QApplication.clipboard().setImage(img)
        self.main.status("Graph copied to the clipboard (300 dpi).")

    def copy_data(self):
        s = self.read()
        lvl = "replicates" if s["type"] == "SuperPlot" else s["level"]
        df = self.main.project.column_table(lvl, self.main.current_measure(), s["kind"], s["normalize"])
        QtWidgets.QApplication.clipboard().setText(frame_to_tsv(df))
        self.main.status(f"{len(df.columns)} columns copied – paste into a Prism column table.")
