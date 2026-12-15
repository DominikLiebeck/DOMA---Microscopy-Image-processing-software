"""PDF layout preview: renders the pages exactly as the PDF export lays them out."""

import threading
import traceback

import numpy as np
from PySide6 import QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

from .core import build_pdf
from .icons import icon

PREVIEW_DPI = 110


def fig_to_qimage(fig, dpi=PREVIEW_DPI):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    fig.set_dpi(dpi)
    canvas = FigureCanvasAgg(fig)
    canvas.draw()
    buf = np.asarray(canvas.buffer_rgba()).copy()
    h, w = buf.shape[:2]
    img = QtGui.QImage(buf.data, w, h, 4 * w, QtGui.QImage.Format_RGBA8888)
    return img.copy()


class LayoutPreview(QtWidgets.QDialog):
    sig_page = Signal(int, int, object)
    sig_done = Signal(str)

    def __init__(self, win, entries, opts, title, sb_all, cache=None):
        super().__init__(win, Qt.Window)
        self.win = win
        self.setWindowTitle("PDF layout preview")
        self.resize(900, 1000)
        self.pages = []
        self._cancel = threading.Event()
        v = QtWidgets.QVBoxLayout(self)
        row = QtWidgets.QHBoxLayout()
        self.lbl = QtWidgets.QLabel("Rendering …")
        self.cb_zoom = QtWidgets.QComboBox()
        for lab, z in (("Fit width", 0), ("50 %", 0.5), ("75 %", 0.75), ("100 %", 1.0), ("150 %", 1.5)):
            self.cb_zoom.addItem(lab, z)
        self.cb_zoom.currentIndexChanged.connect(lambda *_: self._layout())
        b_pdf = QtWidgets.QPushButton(icon("export_pdf", 16), " Export PDF")
        b_pdf.setObjectName("btn_pdf_side")
        b_pdf.clicked.connect(self._export)
        row.addWidget(self.lbl, 1)
        row.addWidget(QtWidgets.QLabel("Zoom"))
        row.addWidget(self.cb_zoom)
        row.addWidget(b_pdf)
        v.addLayout(row)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet("QScrollArea { background: #3a3c42; }")
        self.inner = QtWidgets.QWidget()
        self.inner.setStyleSheet("background: #3a3c42;")
        self.vbox = QtWidgets.QVBoxLayout(self.inner)
        self.vbox.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.vbox.setSpacing(14)
        self.scroll.setWidget(self.inner)
        v.addWidget(self.scroll, 1)
        self.sig_page.connect(self._on_page)
        self.sig_done.connect(self._on_done)
        cancel = self._cancel

        def sink(page_no, total, fig):
            if cancel.is_set():
                return False
            self.sig_page.emit(page_no, total, fig_to_qimage(fig))
            return True

        def job():
            try:
                build_pdf(entries, win.pool, None, rows_per_page=int(opts["rows"] or 0),
                          landscape=bool(opts["landscape"]), smooth=bool(opts["smooth"]),
                          sb_all=sb_all, workers=2, cache=cache, title=title,
                          section_new_page=bool(opts.get("section_page")),
                          page_sink=sink, preview_px=700, align=opts.get("align", "auto"))
                self.sig_done.emit("")
            except Exception as e:
                traceback.print_exc()
                self.sig_done.emit(str(e))
        threading.Thread(target=job, daemon=True, name="pdf-preview").start()

    def _on_page(self, no, total, img):
        self.pages.append(img)
        lab = QtWidgets.QLabel()
        lab.setStyleSheet("background: white; border: 1px solid #222;")
        self.vbox.addWidget(lab, 0, Qt.AlignHCenter)
        self.lbl.setText(f"Page {no} / {total} …" if no < total else
                         f"{total} page{'s' if total != 1 else ''}  ·  "
                         "exact layout of the PDF (images shown at reduced resolution)")
        self._layout()

    def _on_done(self, err):
        if err:
            self.lbl.setText(f"Preview failed: {err}")

    def _layout(self):
        z = self.cb_zoom.currentData()
        avail = self.scroll.viewport().width() - 40
        for k, img in enumerate(self.pages):
            lab = self.vbox.itemAt(k).widget()
            w = avail if not z else int(img.width() * z)
            pm = QtGui.QPixmap.fromImage(img).scaledToWidth(max(100, w), Qt.SmoothTransformation)
            lab.setPixmap(pm)
            lab.setFixedSize(pm.size())

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self.cb_zoom.currentData() == 0:
            self._layout()

    def _export(self):
        self.close()
        self.win.export_pdf()

    def closeEvent(self, ev):
        self._cancel.set()
        super().closeEvent(ev)
