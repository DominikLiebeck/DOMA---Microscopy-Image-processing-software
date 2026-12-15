"""Auto contrast settings: how DOMA sets the black and white point (all modes), with the
values of the image that is shown - transparent and adjustable."""

import numpy as np
from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Qt

from . import core as _core
from .analyze_ui import HistRange

ALGORITHM = (
    "<b>How the auto contrast (A / Auto) sets black and white</b><br>"
    "<b>Background + noise</b> (fluorescence, default): the <i>background level</i> is the most "
    "frequent intensity of the channel (peak of the smoothed histogram, dashed line); its "
    "<i>noise</i> is the spread of the pixels darker than it (robust standard deviation = "
    "1.4826 × median distance). <b>Black = background + k × noise</b>: with k = 0 the "
    "background is half black, with k = 2 nearly all of it. The black point never goes below "
    "the darkest-pixels percentile and never above the given share of the range (so that dim "
    "images keep their signal).<br>"
    "<b>Percentiles</b> (classic): black = the darkest x % of the pixels.<br>"
    "<b>White</b> = the brightest x % of the pixels are saturated (as in Fiji). Brightfield "
    "channels always use percentiles.")


class AutoContrastDialog(QtWidgets.QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Auto Contrast Settings")
        self.setModal(False)
        self.resize(660, 640)
        v = QtWidgets.QVBoxLayout(self)
        v.setSpacing(8)
        expl = QtWidgets.QLabel(ALGORITHM)
        expl.setWordWrap(True)
        expl.setTextFormat(Qt.RichText)
        expl.setObjectName("hint")
        v.addWidget(expl)

        # presets
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Background suppression:"))
        self.presets = QtWidgets.QButtonGroup(self)
        self.preset_buttons = {}
        for code, label, k in _core.BG_LEVELS:
            b = QtWidgets.QToolButton()
            b.setObjectName("viewtool")
            b.setText(label)
            b.setCheckable(True)
            b.setToolTip("Classic percentiles" if k is None else
                         f"Black = background + {k:g} × noise")
            b.clicked.connect(lambda _=False, c=code: self._preset(c))
            self.presets.addButton(b)
            row.addWidget(b)
            self.preset_buttons[code] = b
        row.addStretch(1)
        v.addLayout(row)

        g = QtWidgets.QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(6)
        self.cb_method = QtWidgets.QComboBox()
        self.cb_method.addItem("Background + k × noise (recommended for fluorescence)",
                               "noise")
        self.cb_method.addItem("Percentiles (classic: background stays grey)", "percentile")
        self.cb_method.currentIndexChanged.connect(self._changed)
        g.addWidget(QtWidgets.QLabel("Method"), 0, 0)
        g.addWidget(self.cb_method, 0, 1, 1, 2)

        self.sl_k = QtWidgets.QSlider(Qt.Horizontal)
        self.sl_k.setRange(0, 40)                  # 0 ... 10 in steps of 0.25
        self.sl_k.valueChanged.connect(lambda i: self.sp_k.setValue(i / 4))
        self.sp_k = QtWidgets.QDoubleSpinBox()
        self.sp_k.setRange(0, 20)
        self.sp_k.setDecimals(2)
        self.sp_k.setSingleStep(0.25)
        self.sp_k.setToolTip("How many noise standard deviations above the background the black "
                             "point lies.\nSmaller = less is cut away (more dim signal stays "
                             "visible), larger = blacker background.")
        self.sp_k.valueChanged.connect(self._k_changed)
        self.lbl_k = QtWidgets.QLabel("k (noise SDs above the background)")
        g.addWidget(self.lbl_k, 1, 0)
        g.addWidget(self.sl_k, 1, 1)
        g.addWidget(self.sp_k, 1, 2)

        self.sp_lo = QtWidgets.QDoubleSpinBox()
        self.sp_lo.setRange(0, 50)
        self.sp_lo.setDecimals(2)
        self.sp_lo.setSingleStep(0.05)
        self.sp_lo.setSuffix(" %")
        self.sp_lo.setToolTip("Percentiles: this share of the darkest pixels is black.\n"
                              "Background + noise: the black point is never lower than this.")
        self.sp_lo.valueChanged.connect(self._changed)
        g.addWidget(QtWidgets.QLabel("Darkest pixels black (minimum)"), 2, 0)
        g.addWidget(self.sp_lo, 2, 2)

        self.sp_sat = QtWidgets.QDoubleSpinBox()
        self.sp_sat.setRange(0, 20)
        self.sp_sat.setDecimals(3)
        self.sp_sat.setSingleStep(0.01)
        self.sp_sat.setSuffix(" %")
        self.sp_sat.setToolTip("Share of the brightest pixels that are white (saturated), like "
                               "'Saturated pixels' in Fiji's Enhance Contrast")
        self.sp_sat.valueChanged.connect(self._changed)
        g.addWidget(QtWidgets.QLabel("Brightest pixels white (saturated)"), 3, 0)
        g.addWidget(self.sp_sat, 3, 2)

        self.sp_cap = QtWidgets.QDoubleSpinBox()
        self.sp_cap.setRange(0, 100)
        self.sp_cap.setDecimals(0)
        self.sp_cap.setSingleStep(5)
        self.sp_cap.setSuffix(" %")
        self.sp_cap.setToolTip("Background + noise: the black point is at most this far from the "
                               "darkest to the brightest pixels.\nProtects dim images, in which "
                               "the 'background' is already most of the signal.")
        self.sp_cap.valueChanged.connect(self._changed)
        self.lbl_cap = QtWidgets.QLabel("Black point at most (share of the range)")
        g.addWidget(self.lbl_cap, 4, 0)
        g.addWidget(self.sp_cap, 4, 2)
        g.setColumnStretch(1, 1)
        v.addLayout(g)

        # values of the image that is shown
        self.lbl_img = QtWidgets.QLabel()
        self.lbl_img.setObjectName("sechead")
        v.addWidget(self.lbl_img)
        self.rows_box = QtWidgets.QWidget()
        self.rows = QtWidgets.QGridLayout(self.rows_box)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setHorizontalSpacing(8)
        self.rows.setVerticalSpacing(4)
        self.rows.setColumnStretch(1, 1)
        self.rows.setColumnStretch(2, 2)
        v.addWidget(self.rows_box)
        self.row_widgets = []
        v.addStretch(1)

        bb = QtWidgets.QHBoxLayout()
        b_def = QtWidgets.QPushButton("Defaults")
        b_def.setToolTip("Background + 1 × noise, darkest 0.1 %, brightest 0.05 %, "
                         "at most 70 %")
        b_def.clicked.connect(self._defaults)
        bb.addWidget(b_def)
        bb.addStretch(1)
        note = QtWidgets.QLabel("Changes apply to the image shown at once, to other images "
                                "with A / Auto.")
        note.setObjectName("hint")
        bb.addWidget(note)
        b_close = QtWidgets.QPushButton("Close")
        b_close.clicked.connect(self.close)
        bb.addWidget(b_close)
        v.addLayout(bb)

        self._apply_timer = QtCore.QTimer(self, singleShot=True, interval=250)
        self._apply_timer.timeout.connect(self._apply)
        self._watch = QtCore.QTimer(self, interval=1200)
        self._watch.timeout.connect(self._check_image)
        self._sig = None
        self._quiet = False

    # ---------------------------------------------------------------- settings <-> widgets
    def values(self):
        return {"method": self.cb_method.currentData(), "k": float(self.sp_k.value()),
                "lo_p": float(self.sp_lo.value()), "hi_p": 100.0 - float(self.sp_sat.value()),
                "cap": float(self.sp_cap.value())}

    def sync_from_settings(self):
        st = _core.AUTO
        self._quiet = True
        try:
            self.cb_method.setCurrentIndex(max(0, self.cb_method.findData(st["method"])))
            self.sp_k.setValue(float(st["k"]))
            self.sl_k.blockSignals(True)
            self.sl_k.setValue(int(round(float(st["k"]) * 4)))
            self.sl_k.blockSignals(False)
            self.sp_lo.setValue(float(st["lo_p"]))
            self.sp_sat.setValue(round(100.0 - float(st["hi_p"]), 4))
            self.sp_cap.setValue(float(st["cap"]))
        finally:
            self._quiet = False
        self._enable()
        code = _core.auto_preset(st)
        for c, b in self.preset_buttons.items():
            b.setChecked(c == code)
        if code == "custom":
            self.presets.setExclusive(False)
            for b in self.preset_buttons.values():
                b.setChecked(False)
            self.presets.setExclusive(True)
        self.refresh_values()

    def _enable(self):
        noise = self.cb_method.currentData() == "noise"
        for w in (self.sl_k, self.sp_k, self.lbl_k, self.sp_cap, self.lbl_cap):
            w.setEnabled(noise)

    def _preset(self, code):
        k = dict((c, f) for c, _, f in _core.BG_LEVELS).get(code)
        self._apply_timer.stop()
        self.win.set_auto_settings({"method": "percentile"} if k is None else
                                   {"method": "noise", "k": k})

    def _k_changed(self, val):
        if self._quiet:
            return
        self.sl_k.blockSignals(True)
        self.sl_k.setValue(int(round(val * 4)))
        self.sl_k.blockSignals(False)
        self._changed()

    def _changed(self, *_):
        if self._quiet:
            return
        self._enable()
        self.refresh_values(self.values())
        self._apply_timer.start()

    def _apply(self):
        self.win.set_auto_settings(self.values())

    def _defaults(self):
        self._apply_timer.stop()
        self.win.set_auto_settings(dict(_core.AUTO_DEFAULTS))

    # ---------------------------------------------------------------- values of the image
    def _signature(self):
        w = self.win
        try:
            if w.mode == "figure":
                return ("f", w._src_key(), w.cache.has(w._src_key()) if w.cur else False)
            if w.mode == "classify":
                return ("c", id(w.cls.data), w.cls.z)
            return ("a", id(w.ana.res), w.ana.z, w.ana._crop_rect())
        except Exception:
            return None

    def _check_image(self):
        sig = self._signature()
        if sig != self._sig:
            self.refresh_values()

    def refresh_values(self, settings=None):
        """Background, noise, black and white of every channel of the image shown."""
        self._sig = self._signature()
        samples = self.win.auto_contrast_samples()
        mode = {"figure": "Figure", "classify": "Classify", "analyze": "Analyze"}.get(
            self.win.mode, "")
        self.lbl_img.setText(f"THIS IMAGE ({mode.upper()} MODE)" if samples else
                             "THIS IMAGE – open an image to see its values")
        while len(self.row_widgets) > len(samples):
            for w in self.row_widgets.pop():
                w.hide()
                w.setParent(None)
                w.deleteLater()
        for i, (name, a, bf, lp, hp, col) in enumerate(samples):
            if i >= len(self.row_widgets):
                lab = QtWidgets.QLabel()
                hist = HistRange(col, interactive=False)
                hist.setMinimumWidth(160)
                txt = QtWidgets.QLabel()
                txt.setWordWrap(True)
                txt.setTextFormat(Qt.RichText)
                txt.setObjectName("hint")
                self.rows.addWidget(lab, i, 0)
                self.rows.addWidget(hist, i, 1)
                self.rows.addWidget(txt, i, 2)
                self.row_widgets.append((lab, hist, txt))
            lab, hist, txt = self.row_widgets[i]
            lab.setText(name)
            hist.set_color(col)
            lo, hi, _top, d = _core.auto_levels(a, brightfield=bf, lo_p=lp, hi_p=hp, info=True,
                                                settings=settings)
            v = np.asarray(a)
            step = max(1, int(np.sqrt(v.size / 200_000)))
            hist.set_data(v[::step, ::step] if v.ndim == 2 else v, lo, hi)
            hist.set_marker(d.get("bg"))
            txt.setText(_core.auto_explain(d, html=True).replace("  ·  ", "<br>"))

    def showEvent(self, ev):
        super().showEvent(ev)
        self._watch.start()

    def hideEvent(self, ev):
        self._watch.stop()
        super().hideEvent(ev)
