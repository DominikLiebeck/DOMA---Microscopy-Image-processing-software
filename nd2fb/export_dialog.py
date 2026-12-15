"""Dialog for exporting planes / projections / stacks of one or many images as TIFF."""

from pathlib import Path

from PySide6 import QtWidgets

MODES = [("mip", "Maximum projection (one TIFF per image)"),
         ("plane", "Single Z plane"),
         ("all_planes", "Every Z plane as its own TIFF"),
         ("stack", "Whole Z-stack as one multi-plane TIFF")]


class ExportDialog(QtWidgets.QDialog):
    def __init__(self, parent, n_current, n_selected, n_all, has_crop, crop_text, out_dir,
                 settings=None):
        super().__init__(parent)
        self.setWindowTitle("Export TIFF")
        self.setMinimumWidth(460)
        st = settings or {}
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(10)

        def box(title):
            g = QtWidgets.QGroupBox(title)
            v = QtWidgets.QVBoxLayout(g)
            v.setSpacing(4)
            lay.addWidget(g)
            return v

        v = box("Images")
        self.rb_cur = QtWidgets.QRadioButton("Current image")
        self.rb_sel = QtWidgets.QRadioButton(f"Selected in the Explorer  ({n_selected})")
        self.rb_all = QtWidgets.QRadioButton(f"All images of the project  ({n_all})")
        self.rb_sel.setEnabled(n_selected > 0)
        self.rb_cur.setEnabled(n_current > 0)
        src = st.get("source", "current")
        {"current": self.rb_cur, "selected": self.rb_sel, "all": self.rb_all}.get(
            src, self.rb_cur).setChecked(True)
        if not self.rb_cur.isEnabled() and self.rb_cur.isChecked():
            self.rb_all.setChecked(True)
        if src == "selected" and not n_selected:
            self.rb_cur.setChecked(True)
        self.ck_skip = QtWidgets.QCheckBox("Skip images excluded from the figure")
        self.ck_skip.setChecked(st.get("skip_excluded", True))
        for w in (self.rb_cur, self.rb_sel, self.rb_all, self.ck_skip):
            v.addWidget(w)

        v = box("What")
        self.cb_mode = QtWidgets.QComboBox()
        for code, lab in MODES:
            self.cb_mode.addItem(lab, code)
        self.cb_mode.setCurrentIndex(max(0, self.cb_mode.findData(st.get("mode", "mip"))))
        v.addWidget(self.cb_mode)
        # Z range (projection / stack / every plane)
        self.w_range = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(self.w_range)
        h.setContentsMargins(0, 0, 0, 0)
        self.rb_zall = QtWidgets.QRadioButton("All planes")
        self.rb_zsub = QtWidgets.QRadioButton("Planes")
        self.sp_z0, self.sp_z1 = QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        for sp in (self.sp_z0, self.sp_z1):
            sp.setRange(1, 9999)
        self.sp_z0.setValue(st.get("z0", 1))
        self.sp_z1.setValue(st.get("z1", 10))
        (self.rb_zsub if st.get("zsub") else self.rb_zall).setChecked(True)
        for w in (self.rb_zall, self.rb_zsub, self.sp_z0, QtWidgets.QLabel("to"), self.sp_z1):
            h.addWidget(w)
        h.addStretch(1)
        v.addWidget(self.w_range)
        # single plane
        self.w_plane = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(self.w_plane)
        h.setContentsMargins(0, 0, 0, 0)
        self.rb_pcur = QtWidgets.QRadioButton("Current plane")
        self.rb_pmid = QtWidgets.QRadioButton("Middle plane")
        self.rb_pnum = QtWidgets.QRadioButton("Plane")
        self.sp_pnum = QtWidgets.QSpinBox()
        self.sp_pnum.setRange(1, 9999)
        self.sp_pnum.setValue(st.get("pnum", 1))
        {"current": self.rb_pcur, "middle": self.rb_pmid, "number": self.rb_pnum}.get(
            st.get("plane", "current"), self.rb_pcur).setChecked(True)
        for w in (self.rb_pcur, self.rb_pmid, self.rb_pnum, self.sp_pnum):
            h.addWidget(w)
        h.addStretch(1)
        v.addWidget(self.w_plane)
        hint = QtWidgets.QLabel("Raw data at full resolution, all channels (like the ND2 "
                                "exporter). Planes beyond the last plane of an image are ignored.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)

        v = box("Area")
        self.rb_whole = QtWidgets.QRadioButton("Whole image")
        self.rb_crop = QtWidgets.QRadioButton(f"Current crop  ({crop_text})" if has_crop else
                                              "Current crop  (no crop set)")
        self.rb_crop.setEnabled(has_crop)
        (self.rb_crop if has_crop and st.get("crop") else self.rb_whole).setChecked(True)
        v.addWidget(self.rb_whole)
        v.addWidget(self.rb_crop)
        self.ck_display = QtWidgets.QCheckBox("Also store display settings (min/max, colors) "
                                              "for Fiji")
        self.ck_display.setChecked(st.get("display", False))
        self.ck_display.setToolTip("Off (default): pure raw data, Fiji opens it with its own "
                                   "default display.")
        v.addWidget(self.ck_display)

        v = box("Save to")
        self.cb_dest = QtWidgets.QComboBox()
        self.out_dir = out_dir
        self.custom_dir = st.get("custom_dir", "")
        self.cb_dest.addItem(f"Project output folder › TIFF_Export", "project")
        self.cb_dest.addItem("Next to each source file  (<name>_Export)", "source")
        self.cb_dest.addItem("Choose folder …", "custom")
        self.cb_dest.setCurrentIndex(max(0, self.cb_dest.findData(st.get("dest", "project"))))
        self.cb_dest.activated.connect(self._on_dest)
        self.lbl_dest = QtWidgets.QLabel()
        self.lbl_dest.setObjectName("hint")
        self.lbl_dest.setWordWrap(True)
        v.addWidget(self.cb_dest)
        v.addWidget(self.lbl_dest)

        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok |
                                        QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Export")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.cb_mode.currentIndexChanged.connect(self._update)
        self._update()

    def _on_dest(self, *_):
        if self.cb_dest.currentData() == "custom":
            d = QtWidgets.QFileDialog.getExistingDirectory(self, "Export folder",
                                                           self.custom_dir or str(self.out_dir or ""))
            if d:
                self.custom_dir = d
            elif not self.custom_dir:
                self.cb_dest.setCurrentIndex(0)
        self._update()

    def _update(self, *_):
        mode = self.cb_mode.currentData()
        self.w_range.setVisible(mode in ("mip", "stack", "all_planes"))
        self.w_plane.setVisible(mode == "plane")
        dest = self.cb_dest.currentData()
        if dest == "project":
            self.lbl_dest.setText(str(Path(self.out_dir) / "TIFF_Export") if self.out_dir else
                                  "(the project output folder)")
        elif dest == "source":
            self.lbl_dest.setText("e.g.  …\\Data\\Sample_A_Export\\")
        else:
            self.lbl_dest.setText(self.custom_dir or "(no folder chosen)")
        self.adjustSize()

    def result_settings(self):
        return {
            "source": "current" if self.rb_cur.isChecked() else
                      "selected" if self.rb_sel.isChecked() else "all",
            "skip_excluded": self.ck_skip.isChecked(),
            "mode": self.cb_mode.currentData(),
            "zsub": self.rb_zsub.isChecked(), "z0": self.sp_z0.value(), "z1": self.sp_z1.value(),
            "plane": "current" if self.rb_pcur.isChecked() else
                     "middle" if self.rb_pmid.isChecked() else "number",
            "pnum": self.sp_pnum.value(),
            "crop": self.rb_crop.isChecked(),
            "display": self.ck_display.isChecked(),
            "dest": self.cb_dest.currentData(), "custom_dir": self.custom_dir,
        }
