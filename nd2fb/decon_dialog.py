"""Deconvolution dialog: settings (pre-filled from the file metadata), preview on a small
region with the PSF, batch run in the background, report. Methods: see deconv.py."""

import threading
import traceback
from dataclasses import asdict
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

from . import deconv as D
from .readers import open_image

IMMERSION = [("Oil", 1.515), ("Silicone oil", 1.406), ("Glycerol", 1.47), ("Water", 1.333),
             ("Air", 1.0)]
SAMPLE_RI = [("Aqueous: live cells, PBS", 1.33), ("Glycerol mountant (e.g. Vectashield)", 1.45),
             ("Hardening mountant, cured (e.g. ProLong Gold)", 1.46),
             ("High-index mountant (e.g. ProLong Glass)", 1.52)]
PREVIEW_PX = 160
SETTINGS_KEY = "decon/settings"


def _gray(a, lo=None, hi=None):
    a = np.asarray(a, np.float32)
    if lo is None:
        lo, hi = np.percentile(a, (0.5, 99.8))
    hi = hi if hi > lo else lo + 1
    u8 = (np.clip((a - lo) / (hi - lo), 0, 1) * 255).astype(np.uint8)
    h, w = u8.shape
    return QtGui.QImage(np.ascontiguousarray(u8).data, w, h, w,
                        QtGui.QImage.Format_Grayscale8).copy()


class _Signals(QtCore.QObject):
    progress = Signal(float, str)
    preview = Signal(object)
    done = Signal(object)


class DeconDialog(QtWidgets.QDialog):
    def __init__(self, win, current, selected, same_n, stored=None, names=None):
        """current: (path, series); selected / same_n: lists of (path, series);
        stored: settings of the last run (dict); names: channel labels shown in DOMA."""
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Deconvolution")
        self.resize(1180, 760)
        self.current = current
        self.lists = {"current": [current] if current else [], "selected": selected,
                      "all": same_n}
        self.sig = _Signals()
        self.sig.preview.connect(self._on_preview)
        self.sig.progress.connect(self._on_preview_progress)
        self._prev_cancel = None
        r = win.pool.get(current[0])
        self.info = r.series(current[1])
        self.meta = r.optics(current[1])
        self.names = list(names) if names and len(names) == self.info.n_ch \
            else list(self.info.names)
        stored = stored or {}
        self._build(stored)
        self._fill(stored)
        self._update_hints()

    # ------------------------------------------------------------------ layout
    def _build(self, stored):
        outer = QtWidgets.QHBoxLayout(self)
        left = QtWidgets.QVBoxLayout()
        outer.addLayout(left, 3)
        right = QtWidgets.QVBoxLayout()
        outer.addLayout(right, 2)

        def group(title):
            g = QtWidgets.QGroupBox(title)
            lay = QtWidgets.QGridLayout(g)
            lay.setHorizontalSpacing(8)
            lay.setVerticalSpacing(5)
            left.addWidget(g)
            return lay

        # ---- images
        g = group("Images")
        self.rb = {}
        n_sel, n_all = len(self.lists["selected"]), len(self.lists["all"])
        for row, (key, text) in enumerate((
                ("current", f"Current image: {Path(self.current[0]).name}"
                            + (f" (series {self.current[1] + 1})" if self.info and
                               len(self.win.ws.series_infos(self.current[0]) or [1]) > 1 else "")),
                ("selected", f"Images selected in the Explorer ({n_sel})"),
                ("all", f"All images with {self.info.n_ch} channel"
                        f"{'s' if self.info.n_ch != 1 else ''} in the project ({n_all})"))):
            rb = QtWidgets.QRadioButton(text)
            rb.setEnabled(bool(self.lists[key]))
            self.rb[key] = rb
            g.addWidget(rb, row, 0, 1, 4)
        (self.rb["selected"] if n_sel > 1 else self.rb["current"]).setChecked(True)

        # ---- microscope
        g = group("Microscope (point spread function)")
        self.cb_mod = QtWidgets.QComboBox()
        for v, t in D.MODALITIES:
            self.cb_mod.addItem(t, v)
        self.cb_mod.currentIndexChanged.connect(self._update_hints)
        self.sp_na = self._dspin(0.1, 1.7, 2, 0.05, "Numerical aperture of the objective")
        self.cb_imm = QtWidgets.QComboBox()
        for t, v in IMMERSION:
            self.cb_imm.addItem(f"{t}  ({v:g})", v)
        self.cb_imm.addItem("Other", None)
        self.sp_ni = self._dspin(1.0, 1.8, 3, 0.001, "Refractive index of the immersion medium")
        self.cb_imm.currentIndexChanged.connect(
            lambda i: self.cb_imm.itemData(i) and self.sp_ni.setValue(self.cb_imm.itemData(i)))
        self.cb_smp = QtWidgets.QComboBox()
        for t, v in SAMPLE_RI:
            self.cb_smp.addItem(f"{t}  ({v:g})", v)
        self.cb_smp.addItem("Other", None)
        self.sp_ns = self._dspin(1.0, 1.8, 3, 0.01,
                                 "Refractive index of the sample / mounting medium. A mismatch "
                                 "to the immersion medium causes depth-dependent spherical "
                                 "aberration, which the Gibson–Lanni model includes.")
        self.cb_smp.currentIndexChanged.connect(
            lambda i: self.cb_smp.itemData(i) and self.sp_ns.setValue(self.cb_smp.itemData(i)))
        self.sp_depth = self._dspin(0, 500, 1, 1, "Distance of the imaged region from the "
                                    "coverslip (µm). Matters when the refractive indices "
                                    "of immersion and sample differ.")
        self.sp_depth.setSuffix(" µm")
        self.sp_pin = self._dspin(0.05, 10, 2, 0.1,
                                  "Pinhole diameter in Airy units (shown in the acquisition "
                                  "software; 1 AU is typical). Spinning disk: pinhole diameter "
                                  "/ (magnification × 1.22 λ / NA).")
        self.sp_pin.setSuffix(" AU")
        for w in (self.sp_na, self.sp_ni, self.sp_ns, self.sp_depth, self.sp_pin):
            w.valueChanged.connect(self._update_hints)
        g.addWidget(QtWidgets.QLabel("Microscope"), 0, 0)
        g.addWidget(self.cb_mod, 0, 1)
        g.addWidget(QtWidgets.QLabel("Pinhole"), 0, 2)
        g.addWidget(self.sp_pin, 0, 3)
        g.addWidget(QtWidgets.QLabel("NA"), 1, 0)
        g.addWidget(self.sp_na, 1, 1)
        g.addWidget(QtWidgets.QLabel("Immersion"), 2, 0)
        g.addWidget(self.cb_imm, 2, 1)
        g.addWidget(QtWidgets.QLabel("n"), 2, 2)
        g.addWidget(self.sp_ni, 2, 3)
        g.addWidget(QtWidgets.QLabel("Sample"), 3, 0)
        g.addWidget(self.cb_smp, 3, 1)
        g.addWidget(QtWidgets.QLabel("n"), 3, 2)
        g.addWidget(self.sp_ns, 3, 3)
        g.addWidget(QtWidgets.QLabel("Depth"), 4, 0)
        g.addWidget(self.sp_depth, 4, 1)
        self.ck_meta = QtWidgets.QCheckBox("Use each file's own metadata where stored")
        self.ck_meta.setToolTip("NA, immersion index, microscope type, pinhole and wavelengths "
                                "are taken from every file if stored there; the values here "
                                "are used for files without them. The report lists the values "
                                "used for every image.")
        g.addWidget(self.ck_meta, 5, 0, 1, 4)
        self.lbl_meta = QtWidgets.QLabel()
        self.lbl_meta.setWordWrap(True)
        self.lbl_meta.setObjectName("hint")
        g.addWidget(self.lbl_meta, 6, 0, 1, 4)
        g.setColumnStretch(1, 1)

        # ---- channels
        g = group("Channels")
        self.tbl = QtWidgets.QTableWidget(self.info.n_ch, 5)
        self.tbl.setHorizontalHeaderLabels(["", "Channel", "Emission", "Excitation", "PSF"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.tbl.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.tbl.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.rows = []
        for c, nm in enumerate(self.names):
            ck = QtWidgets.QCheckBox()
            ck.setToolTip("Deconvolve this channel (others are copied unchanged, e.g. "
                          "brightfield / DIC)")
            em = QtWidgets.QSpinBox()
            ex = QtWidgets.QSpinBox()
            for sp in (em, ex):
                sp.setRange(300, 1100)
                sp.setSuffix(" nm")
                sp.valueChanged.connect(self._update_hints)
            em.setToolTip("Emission wavelength (centre of the detection band)")
            ex.setToolTip("Excitation wavelength (confocal only)")
            psf = QtWidgets.QComboBox()
            psf.addItem("Theoretical", "")
            psf.addItem("Measured (TIFF)…", "pick")
            psf.setToolTip("Theoretical Gibson–Lanni PSF, or a measured PSF: a Z-stack of "
                           "a sub-resolution bead (one channel, ideally averaged over several "
                           "beads), recorded with the same objective and settings.")
            psf.activated.connect(lambda i, c=c: self._pick_psf(c, i))
            self.tbl.setCellWidget(c, 0, self._center(ck))
            it = QtWidgets.QTableWidgetItem(nm)
            it.setToolTip(f"{nm}  (stored in the file: {self.info.names[c]})")
            self.tbl.setItem(c, 1, it)
            self.tbl.setCellWidget(c, 2, em)
            self.tbl.setCellWidget(c, 3, ex)
            self.tbl.setCellWidget(c, 4, psf)
            self.rows.append({"ck": ck, "em": em, "ex": ex, "psf": psf, "file": ""})
        self.tbl.resizeColumnsToContents()
        self.tbl.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        h = self.tbl.horizontalHeader().height() + sum(self.tbl.rowHeight(i)
                                                       for i in range(self.info.n_ch)) + 6
        self.tbl.setFixedHeight(min(h, 220))
        g.addWidget(self.tbl, 0, 0)

        # ---- algorithm
        g = group("Algorithm")
        self.cb_alg = QtWidgets.QComboBox()
        for v, t in D.ALGORITHMS:
            self.cb_alg.addItem(t, v)
        self.cb_alg.setToolTip(
            "Richardson–Lucy: maximum-likelihood deconvolution for Poisson noise "
            "(Richardson 1972, Lucy 1974).\nWith total variation (Dey et al. 2006): the same "
            "with a regularisation that suppresses noise amplification at high iteration "
            "numbers.")
        self.cb_alg.currentIndexChanged.connect(self._update_hints)
        self.sp_it = QtWidgets.QSpinBox()
        self.sp_it.setRange(1, 500)
        self.sp_it.setToolTip("More iterations: sharper, but also more noise (RL). "
                              "Typical: 20–40 (confocal), 30–100 (widefield).")
        self.sp_lam = self._dspin(0.0001, 0.05, 4, 0.0005,
                                  "Regularisation weight λ of the total variation "
                                  "(Dey et al. 2006 used 0.002). Larger = smoother, small "
                                  "structures are lost.")
        self.cb_bg = QtWidgets.QComboBox()
        self.cb_bg.addItem("Automatic", "auto")
        self.cb_bg.addItem("Fixed value", "manual")
        self.cb_bg.addItem("None (0)", "none")
        self.cb_bg.setToolTip("Constant background in the image model (camera offset, dark "
                              "signal). Automatic: 5th percentile of the mean intensities of "
                              "8 × 8-pixel blocks of each stack.")
        self.cb_bg.currentIndexChanged.connect(self._update_hints)
        self.sp_bg = self._dspin(0, 1e6, 1, 10, "Background (raw intensity units)")
        g.addWidget(QtWidgets.QLabel("Method"), 0, 0)
        g.addWidget(self.cb_alg, 0, 1, 1, 3)
        g.addWidget(QtWidgets.QLabel("Iterations"), 1, 0)
        g.addWidget(self.sp_it, 1, 1)
        self.lbl_lam = QtWidgets.QLabel("λ (TV)")
        g.addWidget(self.lbl_lam, 1, 2)
        g.addWidget(self.sp_lam, 1, 3)
        g.addWidget(QtWidgets.QLabel("Background"), 2, 0)
        g.addWidget(self.cb_bg, 2, 1)
        g.addWidget(self.sp_bg, 2, 3)
        g.setColumnStretch(1, 1)

        # ---- output
        g = group("Output")
        self.ed_out = QtWidgets.QLineEdit()
        self.ed_out.setToolTip("32-bit OME-TIFF files (all channels, calibrated), the PSFs used "
                               "and a report with all parameters and a methods text")
        b = QtWidgets.QToolButton()
        b.setText("…")
        b.clicked.connect(self._pick_out)
        self.ck_add = QtWidgets.QCheckBox("Add the results to the project")
        self.ck_add.setToolTip("The deconvolved images appear in the Explorer (same sample as "
                               "the original) and can be used for figures, classification and "
                               "analysis.")
        g.addWidget(self.ed_out, 0, 0)
        g.addWidget(b, 0, 1)
        g.addWidget(self.ck_add, 1, 0, 1, 2)
        left.addStretch(1)

        # ---- right: preview
        head = QtWidgets.QHBoxLayout()
        lab = QtWidgets.QLabel("PREVIEW")
        lab.setObjectName("sechead")
        head.addWidget(lab)
        head.addStretch(1)
        self.cb_pch = QtWidgets.QComboBox()
        for c, nm in enumerate(self.names):
            self.cb_pch.addItem(nm, c)
        self.b_prev = QtWidgets.QPushButton("Preview")
        self.b_prev.setToolTip(f"Deconvolve a {PREVIEW_PX} × {PREVIEW_PX}-pixel region "
                               "(all Z planes) of the current image with these settings")
        self.b_prev.clicked.connect(self.preview)
        head.addWidget(self.cb_pch)
        head.addWidget(self.b_prev)
        right.addLayout(head)
        self.pbar = QtWidgets.QProgressBar()
        self.pbar.setMaximumHeight(14)
        self.pbar.setTextVisible(False)
        self.pbar.setVisible(False)
        right.addWidget(self.pbar)
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(6)
        self.views = {}
        for col, t in enumerate(("Raw", "Deconvolved", "PSF")):
            h = QtWidgets.QLabel(t)
            h.setAlignment(Qt.AlignCenter)
            grid.addWidget(h, 0, col)
            for row, kind in ((1, "xy"), (2, "xz")):
                v = QtWidgets.QLabel()
                v.setAlignment(Qt.AlignCenter)
                v.setMinimumSize(140, 60 if kind == "xz" else 140)
                v.setStyleSheet("background: #111; border: 1px solid #333;")
                grid.addWidget(v, row, col)
                self.views[(t, kind)] = v
        grid.setRowStretch(1, 3)
        grid.setRowStretch(2, 2)
        right.addLayout(grid, 1)
        self.lbl_prev = QtWidgets.QLabel("XY: maximum projection  ·  XZ: side view "
                                         "(maximum over Y)")
        self.lbl_prev.setObjectName("hint")
        self.lbl_prev.setWordWrap(True)
        right.addWidget(self.lbl_prev)
        self.lbl_hint = QtWidgets.QLabel()
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setTextFormat(Qt.RichText)
        right.addWidget(self.lbl_hint)
        bb = QtWidgets.QDialogButtonBox()
        self.b_run = bb.addButton("Deconvolve", QtWidgets.QDialogButtonBox.AcceptRole)
        bb.addButton(QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        right.addWidget(bb)

    def _dspin(self, lo, hi, dec, step, tip):
        sp = QtWidgets.QDoubleSpinBox()
        sp.setRange(lo, hi)
        sp.setDecimals(dec)
        sp.setSingleStep(step)
        sp.setToolTip(tip)
        sp.setKeyboardTracking(False)
        return sp

    @staticmethod
    def _center(w):
        box = QtWidgets.QWidget()
        lay = QtWidgets.QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setAlignment(Qt.AlignCenter)
        lay.addWidget(w)
        return box

    # ------------------------------------------------------------------ values
    def _fill(self, st):
        m = self.meta
        o = st.get("optics", {})
        mod = m.get("modality") or o.get("modality", "widefield")
        self.cb_mod.setCurrentIndex(max(0, self.cb_mod.findData(mod)))
        self.sp_na.setValue(m.get("na") or o.get("na", 1.4))
        ni = m.get("ni") or o.get("ni", 1.515)
        self.sp_ni.setValue(ni)
        k = next((i for i, (_, v) in enumerate(IMMERSION) if abs(v - ni) < 0.012), len(IMMERSION))
        self.cb_imm.blockSignals(True)
        self.cb_imm.setCurrentIndex(k)
        self.cb_imm.blockSignals(False)
        ns = o.get("ns", 1.33)
        self.sp_ns.setValue(ns)
        k = next((i for i, (_, v) in enumerate(SAMPLE_RI) if abs(v - ns) < 0.005), len(SAMPLE_RI))
        self.cb_smp.blockSignals(True)
        self.cb_smp.setCurrentIndex(k)
        self.cb_smp.blockSignals(False)
        self.sp_depth.setValue(o.get("depth_um", 5.0))
        pin = m.get("pinhole_au") or o.get("pinhole_au", 1.0)
        if mod == "spinning" and not m.get("pinhole_au") and m.get("pinhole_um") and \
                m.get("mag") and m.get("na"):
            em0 = ((m.get("channels") or [{}])[0].get("em") or 520) / 1000
            pin = m["pinhole_um"] / (m["mag"] * 1.22 * em0 / m["na"])
        self.sp_pin.setValue(pin)
        self.ck_meta.setChecked(st.get("use_meta", True))
        p = st.get("params", {})
        self.cb_alg.setCurrentIndex(max(0, self.cb_alg.findData(p.get("algorithm", "rltv"))))
        self.sp_it.setValue(int(p.get("iterations", 30)))
        self.sp_lam.setValue(float(p.get("reg", 0.002)))
        self.cb_bg.setCurrentIndex(max(0, self.cb_bg.findData(p.get("background", "auto"))))
        self.sp_bg.setValue(float(p.get("bg_value", 0)))
        chans = st.get("channels", {})
        meta_ch = m.get("channels") or []
        bf = {i for i, nm in enumerate(self.info.names)
              if any(k in nm.lower() for k in ("bright", "dic", "phase", "trans", "bf"))}
        for c, row in enumerate(self.rows):
            nm = self.info.names[c]
            mc = meta_ch[c] if c < len(meta_ch) else {}
            sc = chans.get(nm, {})
            guess = D.guess_wavelengths(nm) or D.guess_wavelengths(self.names[c]) or (520, 488)
            row["em"].setValue(int(mc.get("em") or sc.get("em") or guess[0]))
            row["ex"].setValue(int(mc.get("ex") or sc.get("ex") or guess[1]))
            row["ck"].setChecked(sc.get("on", c not in bf))
            row["src"] = "file metadata" if mc.get("em") else ("last settings" if sc.get("em")
                                                              else "guessed from the name")
            row["em"].setToolTip(f"Emission wavelength – {row['src']}")
        self.ed_out.setText(st.get("out_dir_custom") or str(self.default_out()))
        self.ck_add.setChecked(st.get("add", True))

    def default_out(self):
        base = Path(self.win.out_dir) if self.win.out_dir else Path(self.current[0]).parent
        return base / "Deconvolution"

    def optics(self):
        return D.Optics(self.cb_mod.currentData(), self.sp_na.value(), self.sp_ni.value(),
                        self.sp_ns.value(), self.sp_depth.value(), self.sp_pin.value())

    def params(self):
        return D.Params(self.cb_alg.currentData(), self.sp_it.value(), self.sp_lam.value(),
                        self.cb_bg.currentData(), self.sp_bg.value())

    def table(self):
        return [{"on": r["ck"].isChecked(), "em": r["em"].value(), "ex": r["ex"].value(),
                 "psf_file": r["file"]} for r in self.rows]

    def settings_dict(self):
        out = self.ed_out.text().strip()
        return {"optics": asdict(self.optics()), "params": asdict(self.params()),
                "use_meta": self.ck_meta.isChecked(), "add": self.ck_add.isChecked(),
                "out_dir_custom": out if out != str(self.default_out()) else "",
                "channels": {self.info.names[c]: {"on": r["ck"].isChecked(),
                                                  "em": r["em"].value(), "ex": r["ex"].value()}
                             for c, r in enumerate(self.rows)}}

    def selection(self):
        key = next(k for k, rb in self.rb.items() if rb.isChecked())
        return self.lists[key]

    # ------------------------------------------------------------------ hints
    def _update_hints(self, *_):
        o = self.optics()
        conf = o.confocal
        self.sp_pin.setEnabled(conf)
        rltv = self.cb_alg.currentData() == "rltv"
        self.sp_lam.setEnabled(rltv)
        self.lbl_lam.setEnabled(rltv)
        self.sp_bg.setEnabled(self.cb_bg.currentData() == "manual")
        for r in getattr(self, "rows", []):
            r["ex"].setEnabled(conf)
        m = self.meta
        known = [t for k, t in (("na", "NA"), ("ni", "immersion"), ("modality", "microscope type"),
                                ("pinhole_au", "pinhole"), ("channels", "wavelengths"))
                 if m.get(k)]
        if known:
            self.lbl_meta.setText("From the file metadata: " + ", ".join(known)
                                  + ". Please check sample refractive index and depth.")
            self.lbl_meta.setStyleSheet("color: #7bd88f;")
        else:
            self.lbl_meta.setText("No optics stored in this file – please enter NA, "
                                  "immersion and wavelengths.")
            self.lbl_meta.setStyleSheet("color: #ffb454;")
        if o.na >= max(o.ni, 1.0) + 0.001:
            self.lbl_meta.setText(f"NA {o.na:g} is larger than the refractive index of the "
                                  f"immersion medium ({o.ni:g}) – please check.")
            self.lbl_meta.setStyleSheet("color: #ff6b6b;")
        # sampling (Nyquist) and 2D notes
        info = self.info
        notes = []
        if info.calibrated and getattr(self, "rows", None):
            em = min((r["em"].value() for r in self.rows if r["ck"].isChecked()), default=520)
            lam = em / 1000
            ny_xy = lam / (4 * o.na) if not conf else lam / (5.6 * o.na)
            n = min(o.ni, o.ns)
            ny_z = lam / (2 * max(n - np.sqrt(max(n * n - min(o.na, 0.999 * n) ** 2, 0)), 1e-3))
            if conf:
                ny_z /= 1.4
            if info.px_um > 1.5 * ny_xy:
                notes.append(f"Pixel size {info.px_um * 1000:.0f} nm is coarser than the "
                             f"Nyquist sampling (≈{ny_xy * 1000:.0f} nm) – the gain "
                             "in lateral resolution is limited.")
            if info.n_z > 1 and info.vz and info.vz > 1.5 * ny_z:
                notes.append(f"Z step {info.vz * 1000:.0f} nm is coarser than the Nyquist "
                             f"sampling (≈{ny_z * 1000:.0f} nm) – axial gain is "
                             "limited.")
        if info.n_z == 1:
            notes.append("Single plane: 2D deconvolution with the in-focus PSF"
                         + (" – out-of-focus light from other planes cannot be removed."
                            if not conf else "."))
        if info.n_z > 1 and not info.vz:
            notes.append("<span style='color:#ff6b6b'>The Z step is not stored in this file "
                         "– a theoretical PSF cannot be computed.</span>")
        if not info.calibrated:
            notes.append("<span style='color:#ff6b6b'>No pixel size stored – only a "
                         "measured PSF can be used.</span>")
        self.lbl_hint.setText("<br>".join(f"• {t}" for t in notes))
        self.lbl_hint.setStyleSheet("color: #ffb454;")

    # ------------------------------------------------------------------ actions
    def _pick_psf(self, c, i):
        row = self.rows[c]
        cb = row["psf"]
        if cb.itemData(i) != "pick":
            row["file"] = ""
            return
        start = row["file"] or str(Path(self.current[0]).parent)
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Measured PSF (bead Z-stack)", start,
                                                     "TIFF (*.tif *.tiff)")
        if not f:
            cb.setCurrentIndex(0 if not row["file"] else 2)
            return
        try:
            psf = D.measured_psf(f, self.info.px_um, self.info.z_um, self.info.n_z)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Measured PSF", f"Cannot use this file:\n{e}")
            cb.setCurrentIndex(0)
            return
        row["file"] = f
        while cb.count() > 2:
            cb.removeItem(2)
        lat, ax = D.fwhm_of_psf(psf, self.info.px_um, self.info.z_um)
        cb.addItem(Path(f).name, "file")
        cb.setItemData(2, f"{f}\nFWHM lateral {lat * 1000:.0f} nm, axial {ax * 1000:.0f} nm",
                       Qt.ToolTipRole)
        cb.setCurrentIndex(2)

    def _pick_out(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Output folder", self.ed_out.text())
        if d:
            self.ed_out.setText(d)

    def preview(self):
        if self._prev_cancel is not None:
            self._prev_cancel.set()
        c = self.cb_pch.currentData()
        row = self.table()[c]
        optics = self.optics()
        params = self.params()
        info, path, p = self.info, self.current[0], self.current[1]
        win = self.win
        cx, cy = info.w // 2, info.h // 2
        if win.cur == tuple(self.current) and win.roi_on:
            cx, cy = int(win.roi_cx), int(win.roi_cy)
        hs = PREVIEW_PX // 2
        x0, y0 = int(np.clip(cx - hs, 0, max(0, info.w - PREVIEW_PX))), \
            int(np.clip(cy - hs, 0, max(0, info.h - PREVIEW_PX)))
        x1, y1 = min(info.w, x0 + PREVIEW_PX), min(info.h, y0 + PREVIEW_PX)
        cancel = threading.Event()
        self._prev_cancel = cancel
        self.pbar.setRange(0, 100)
        self.pbar.setValue(0)
        self.pbar.setVisible(True)
        self.b_prev.setText("Computing …")
        sig = self.sig

        def job():
            try:
                r = open_image(path)
                try:
                    g = np.stack([r.get_plane(p, z)[c, y0:y1, x0:x1]
                                  for z in range(info.n_z)]).astype(np.float32)
                finally:
                    r.close()
                dxy, dz = info.px_um, info.z_um
                if row["psf_file"]:
                    psf = D.measured_psf(row["psf_file"], dxy, dz, info.n_z)
                else:
                    if not info.calibrated or (info.n_z > 1 and not info.vz):
                        raise ValueError("pixel size / Z step not stored in the file")
                    rz, rxy = D.psf_halfsize(info.n_z, dxy, dz, row["em"] / 1000, optics)
                    psf = D.model_psf((2 * rz + 1, 2 * rxy + 1, 2 * rxy + 1), dxy, dz, optics,
                                      row["em"], row["ex"])
                bg = D.estimate_background(g, params)
                res = D.deconvolve_block(g, psf, params, bg,
                                         lambda f: sig.progress.emit(f, ""), cancel)
                sig.preview.emit({"raw": g, "res": res, "psf": psf, "bg": bg, "dxy": dxy,
                                  "dz": dz, "cancel": cancel})
            except D.Cancelled:
                pass
            except Exception as e:
                traceback.print_exc()
                sig.preview.emit({"error": str(e), "cancel": cancel})
        threading.Thread(target=job, daemon=True, name="decon-preview").start()

    def _on_preview_progress(self, f, _):
        self.pbar.setValue(int(f * 100))

    def _on_preview(self, d):
        if d.get("cancel") is not self._prev_cancel:
            return
        self._prev_cancel = None
        self.pbar.setVisible(False)
        self.b_prev.setText("Preview")
        if "error" in d:
            self.lbl_prev.setText(f"<span style='color:#ff6b6b'>Preview failed: {d['error']}"
                                  "</span>")
            return
        raw, res, psf = d["raw"] - d["bg"], d["res"], d["psf"]
        asp = d["dz"] / d["dxy"] if raw.shape[0] > 1 else 1
        lo, hi = np.percentile(raw.max(axis=0), (0.5, 99.8))
        for name, vol, rng in (("Raw", raw, (lo, hi)), ("Deconvolved", res, None)):
            xy = vol.max(axis=0)
            if rng is None:
                rng = tuple(np.percentile(xy, (0.5, 99.8)))
            self._show(self.views[(name, "xy")], _gray(xy, *rng))
            if vol.shape[0] > 1:
                self._show(self.views[(name, "xz")], _gray(vol.max(axis=1), *rng), asp)
            else:
                self.views[(name, "xz")].clear()
        cz, cy = psf.shape[0] // 2, psf.shape[1] // 2
        g = np.sqrt(psf / psf.max())                 # gamma 0.5: rings stay visible
        self._show(self.views[("PSF", "xy")], _gray(g[cz], 0, 1))
        if psf.shape[0] > 1:
            self._show(self.views[("PSF", "xz")], _gray(g[:, cy, :], 0, 1), asp)
        lat, ax = D.fwhm_of_psf(psf, d["dxy"], d["dz"])
        txt = (f"XY: maximum projection  ·  XZ: side view  ·  PSF FWHM lateral "
               f"{lat * 1000:.0f} nm" + (f", axial {ax * 1000:.0f} nm" if ax == ax else "")
               + f"  ·  background {d['bg']:.4g}  ·  flux ratio "
               f"{res.sum() / max(np.maximum(raw, 0).sum(), 1e-9):.3f}")
        self.lbl_prev.setText(txt)

    @staticmethod
    def _show(label, img, aspect=1.0):
        w = max(label.width() - 4, 60)
        h = max(label.height() - 4, 40)
        iw, ih = img.width(), img.height() * aspect
        s = min(w / iw, h / ih)
        pm = QtGui.QPixmap.fromImage(img).scaled(max(1, int(iw * s)), max(1, int(ih * s)),
                                                 Qt.IgnoreAspectRatio, Qt.FastTransformation)
        label.setPixmap(pm)

    def done(self, r):
        if self._prev_cancel is not None:
            self._prev_cancel.set()
        super().done(r)


class DeconRunner(QtCore.QObject):
    """Runs a DeconJob in a thread with a progress dialog; calls on_done(job) at the end."""
    sig_progress = Signal(float, str)
    sig_done = Signal()

    def __init__(self, win, job, on_done):
        super().__init__(win)
        self.win, self.job, self.on_done = win, job, on_done
        job.progress = lambda f, t: self.sig_progress.emit(f, t)
        self.sig_progress.connect(self._progress)
        self.sig_done.connect(self._done)
        dlg = QtWidgets.QProgressDialog("Deconvolution …", "Cancel", 0, 1000, win)
        dlg.setWindowTitle("Deconvolution")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setMinimumWidth(460)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.canceled.connect(self._cancel)
        self.dlg = dlg
        self._finished = False

    def _cancel(self):
        if not self._finished:              # closing the dialog at the end also emits this
            self.job.cancel.set()

    def start(self):
        self.dlg.show()

        def run():
            try:
                self.job.run(open_image)
            except Exception as e:
                traceback.print_exc()
                self.job.errors.append(str(e))
            self.sig_done.emit()
        threading.Thread(target=run, daemon=True, name="deconvolution").start()

    def _progress(self, f, text):
        dlg = self.dlg
        if dlg is None or self._finished:
            return
        if text:
            dlg.setLabelText(f"Deconvolution …\n{text}")
        dlg.setValue(min(999, int(f * 1000)))

    def _done(self):
        self._finished = True
        dlg, self.dlg = self.dlg, None
        if dlg is not None:
            dlg.canceled.disconnect(self._cancel)
            dlg.close()
            dlg.deleteLater()
        self.on_done(self.job)
