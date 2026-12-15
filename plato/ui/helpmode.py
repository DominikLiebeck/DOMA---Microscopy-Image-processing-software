"""Help mode (click any element for an explanation), guided tour and the user guide."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from .. import qsettings

Qt = QtCore.Qt


# =============================================================================== help mode
class HelpMode(QtCore.QObject):
    """While active, a click on any element shows its explanation instead of triggering it."""
    toggled = QtCore.Signal(bool)

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.active = False

    def set_active(self, on):
        if on == self.active:
            return
        self.active = on
        app = QtWidgets.QApplication.instance()
        if on:
            app.installEventFilter(self)
            QtWidgets.QApplication.setOverrideCursor(Qt.WhatsThisCursor)
            self.main.status("Help mode: click any element to see what it does. "
                             "Esc or '? Help' again ends help mode.", 0)
        else:
            app.removeEventFilter(self)
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QWhatsThis.hideText()
            self.main.status("Help mode ended.", 3000)
        self.toggled.emit(on)

    def _text_for(self, w):
        while w is not None:
            t = w.whatsThis()
            if t:
                return t
            tip = w.toolTip()
            if tip:
                return f"<div style='max-width:380px'>{tip}</div>"
            if isinstance(w, QtWidgets.QAbstractButton) and w.text():
                pass
            w = w.parentWidget()
        return None

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QtCore.QEvent.KeyPress and ev.key() == Qt.Key_Escape:
            self.set_active(False)
            return True
        if t in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick) and isinstance(obj, QtWidgets.QWidget):
            if not obj.window() is self.main:
                return False
            gp = ev.globalPosition().toPoint()
            w = QtWidgets.QApplication.widgetAt(gp)
            # the toggle button itself must keep working
            if w is not None and w.property("helpToggle"):
                return False
            if isinstance(w, QtWidgets.QToolButton) and w.defaultAction() is not None:
                act = w.defaultAction()
                text = act.whatsThis() or act.toolTip()
                if text:
                    QtWidgets.QWhatsThis.showText(gp, f"<div style='max-width:380px'>{text}</div>", w)
                    return True
            text = self._text_for(w)
            if text:
                QtWidgets.QWhatsThis.showText(gp, text, w)
            else:
                QtWidgets.QWhatsThis.showText(gp, "There is no explanation for this element. "
                                                  "See Help ▸ Guide.", w)
            return True
        if t in (QtCore.QEvent.MouseButtonRelease,) and isinstance(obj, QtWidgets.QWidget) \
                and obj.window() is self.main:
            w = QtWidgets.QApplication.widgetAt(ev.globalPosition().toPoint())
            return not (w is not None and w.property("helpToggle"))
        return False


# =============================================================================== guided tour
class TourOverlay(QtWidgets.QWidget):
    """Darkens the window, highlights one element and explains it in a bubble (Next / Back / Close)."""

    def __init__(self, main, steps):
        super().__init__(main)
        self.main = main
        self.steps = steps
        self.i = 0
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.bubble = QtWidgets.QFrame(self)
        self.bubble.setObjectName("tourBubble")
        self.bubble.setStyleSheet(
            "QFrame#tourBubble { background: #2a2b2f; border: 2px solid #4f8fd8; border-radius: 10px; }"
            "QLabel { color: #e8eaee; } QLabel#tourTitle { font-size: 12pt; font-weight: 700; color: white; }"
            "QLabel#tourCount { color: #8fa3bf; }")
        bl = QtWidgets.QVBoxLayout(self.bubble)
        bl.setContentsMargins(16, 12, 16, 12)
        self.count = QtWidgets.QLabel("", objectName="tourCount")
        self.title = QtWidgets.QLabel("", objectName="tourTitle")
        self.title.setWordWrap(True)
        self.text = QtWidgets.QLabel("")
        self.text.setWordWrap(True)
        self.text.setTextFormat(Qt.RichText)
        bl.addWidget(self.count)
        bl.addWidget(self.title)
        bl.addWidget(self.text)
        h = QtWidgets.QHBoxLayout()
        self.b_close = QtWidgets.QPushButton("End tour")
        self.b_back = QtWidgets.QPushButton("← Back")
        self.b_next = QtWidgets.QPushButton("Next →")
        self.b_next.setObjectName("primary")
        self.b_close.clicked.connect(self.finish)
        self.b_back.clicked.connect(lambda: self.show_step(self.i - 1))
        self.b_next.clicked.connect(lambda: self.show_step(self.i + 1))
        h.addWidget(self.b_close)
        h.addStretch(1)
        h.addWidget(self.b_back)
        h.addWidget(self.b_next)
        bl.addLayout(h)
        self.bubble.setFixedWidth(430)
        main.installEventFilter(self)
        self.setGeometry(main.rect())
        self.hole = None
        self.show()
        self.raise_()
        self.setFocus()
        self.show_step(0)

    def eventFilter(self, obj, ev):
        if obj is self.main and ev.type() == QtCore.QEvent.Resize:
            self.setGeometry(self.main.rect())
            QtCore.QTimer.singleShot(0, lambda: self.show_step(self.i))
        return False

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Escape:
            self.finish()
        elif ev.key() in (Qt.Key_Right, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.show_step(self.i + 1)
        elif ev.key() == Qt.Key_Left:
            self.show_step(self.i - 1)

    def show_step(self, i):
        if i >= len(self.steps):
            self.finish()
            return
        self.i = max(0, i)
        st = self.steps[self.i]
        if st.get("before"):
            try:
                st["before"]()
            except Exception:
                pass
            QtWidgets.QApplication.processEvents()
        self.count.setText(f"Step {self.i + 1} of {len(self.steps)}")
        self.title.setText(st["title"])
        self.text.setText(st["text"])
        self.b_back.setEnabled(self.i > 0)
        self.b_next.setText("Done ✓" if self.i == len(self.steps) - 1 else "Next →")
        tgt = None
        try:
            tgt = st["target"]() if st.get("target") else None
        except Exception:
            tgt = None
        if tgt is not None and tgt.isVisible():
            tl = tgt.mapTo(self.main, QtCore.QPoint(0, 0))
            self.hole = QtCore.QRect(tl, tgt.size()).adjusted(-6, -6, 6, 6)
        else:
            self.hole = None
        self.bubble.adjustSize()
        self._place_bubble()
        self.update()
        self.setFocus()

    def _place_bubble(self):
        W, H = self.width(), self.height()
        bw, bh = self.bubble.width(), self.bubble.sizeHint().height()
        self.bubble.resize(bw, bh)
        if self.hole is None:
            self.bubble.move((W - bw) // 2, (H - bh) // 2)
            return
        r = self.hole
        cands = [(r.right() + 16, r.top()), (r.left() - bw - 16, r.top()),
                 (r.left(), r.bottom() + 16), (r.left(), r.top() - bh - 16)]
        for x, y in cands:
            x = min(max(x, 12), W - bw - 12) if (x, y) in cands[2:] else x
            y = min(max(y, 12), H - bh - 12)
            rect = QtCore.QRect(x, y, bw, bh)
            if x >= 8 and x + bw <= W - 8 and not rect.intersects(r):
                self.bubble.move(x, y)
                return
        self.bubble.move((W - bw) // 2, max(12, min(H - bh - 12, r.bottom() + 16)))

    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        path = QtGui.QPainterPath()
        path.addRect(QtCore.QRectF(self.rect()))
        if self.hole is not None:
            hole = QtGui.QPainterPath()
            hole.addRoundedRect(QtCore.QRectF(self.hole), 8, 8)
            path = path.subtracted(hole)
        p.fillPath(path, QtGui.QColor(0, 0, 0, 165))
        if self.hole is not None:
            p.setPen(QtGui.QPen(QtGui.QColor("#ffc35c"), 2.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QtCore.QRectF(self.hole), 8, 8)

    def mousePressEvent(self, ev):
        ev.accept()                                 # clicks outside the bubble do nothing

    def finish(self):
        qsettings().setValue("tutorial_done", True)
        self.main.removeEventFilter(self)
        self.hide()
        self.deleteLater()
        self.main.status("Tutorial ended – start it again any time with Help ▸ Tutorial.", 6000)


def tour_steps(m):
    """The tutorial, step by step (m = main window)."""
    lt = m.layout_tab
    op = m.output_page
    return [
        {"title": "Welcome to PLATO 👋",
         "text": "PLATO analyses the <b>raw data from IN Cell Developer</b>: for every detected object "
                 "(e.g. a cell) they contain the field, the well and measurements such as the area.<br><br>"
                 "In <b>three steps</b> PLATO turns them into finished tables: count and size "
                 "(median, mean …) per sample, per time point, per replicate or per well – ready for "
                 "Excel or Prism.<br><br>This tour takes about 2 minutes. Press <b>Esc</b> to end it at any "
                 "time; <i>Help ▸ Tutorial</i> starts it again."},
        {"title": "The three steps",
         "target": lambda: m.panel.nav,
         "text": "Work from top to bottom on the left: <b>① Import data</b>, <b>② Assign "
                 "samples</b>, <b>③ Output</b>. Finished steps get a ✓.<br><br>"
                 "<b>Advanced</b> holds the detailed views: time course, single values, statistics, "
                 "graphs … – you do not need them for the normal workflow."},
        {"title": "① Import files",
         "before": lambda: m.go_step(0),
         "target": lambda: m.import_page.findChild(QtWidgets.QPushButton, "dropzone"),
         "text": "Click here or simply drag the <b>.XLS raw data</b> onto the window. Several files "
                 "at once are possible (e.g. 48h and 65h).<br><br>Every file becomes a <b>data set</b> "
                 "(= one plate)."},
        {"title": "Check the data sets",
         "before": lambda: m.go_step(0),
         "target": lambda: m.import_page.table,
         "text": "Every row is an imported file. Double-click to change:<br>"
                 "• <b>Name</b> (e.g. R1 48h)<br>• <b>Time point</b> – data sets with the same time point are "
                 "combined; this gives e.g. 'Median · 48h' and 'Δ Count (65h − 48h)'<br>"
                 "• <b>Divide by</b> – IN Cell exports from a computer with German number format lose the "
                 "decimal point (197151 instead of 197.151 µm²). PLATO detects this and divides by "
                 "<b>1000</b>.<br>"
                 "• <b>Use</b> – unticked = the data set is ignored."},
        {"title": "② Assign samples on the plate",
         "before": lambda: m.go_step(1),
         "target": lambda: lt.plate,
         "text": "The plate shows all wells. <b>Drag</b> to select several wells, click a "
                 "<b>letter</b> or a <b>column number</b> to select the whole row / column, "
                 "<b>Ctrl</b> adds to the selection.<br><br>Hover over a well to see its count and median; "
                 "double-click shows its single values."},
        {"title": "Name the samples",
         "before": lambda: m.go_step(1),
         "target": lambda: lt.sample.parentWidget(),
         "text": "The selected wells get a <b>sample name</b> here: type the name and press <b>Enter</b>. "
                 "Wells with the same name are combined later.<br><br><b>Exclude</b> removes "
                 "bad wells (e.g. out of focus) from all results."},
        {"title": "Faster: Quick layout",
         "before": lambda: m.go_step(1),
         "target": lambda: lt.quick.parentWidget(),
         "text": "Is every sample in its own row (A, B, C …)? Then paste the names one below the other "
                 "and click <b>Apply to plate</b> – done.<br><br>The layout is taken over automatically when "
                 "more plates are imported ('Copy layout to all data sets' forces it)."},
        {"title": "The sample list",
         "target": lambda: m.panel.g_list,
         "text": "All samples with their colour. <b>Drag</b> = order in all tables, <b>double-click</b> = "
                 "rename, <b>tick</b> = show in the results.<br><br><b>★ Control</b> marks the "
                 "control (e.g. WT) – needed for values in '% of control'."},
        {"title": "Measure, control and filters",
         "target": lambda: m.measure_combo,
         "text": "In the toolbar at the top:<br>• <b>Measure</b>: the measurement used for median & co. "
                 "(usually Area µm²)<br>• <b>Control</b>: the control sample<br>• <b>Filters</b>: remove "
                 "objects outside a size range (e.g. debris below 30 µm²) – applies to all results."},
        {"title": "③ Output: what is one row?",
         "before": lambda: m.go_step(2),
         "target": lambda: op.rows.parentWidget(),
         "text": "Here you set the <b>shape of your table</b>: one row per sample, per sample and "
                 "time point, per replicate or per well.<br><br>With <b>One column per time point</b>, "
                 "48h and 65h are side by side; <b>Δ from … to …</b> sets which time points are compared."},
        {"title": "Which values as columns?",
         "before": lambda: m.go_step(2),
         "target": lambda: op.values,
         "text": "<b>Tick</b> = the column appears, <b>drag</b> = order, <b>double-click</b> = own "
                 "column name.<br><br>Count, count per well / field, median, mean, SD, SEM, quartiles, "
                 "% of control, and Δ and ratio between two time points."},
        {"title": "Number format",
         "before": lambda: m.go_step(2),
         "target": lambda: op.decimal.parentWidget(),
         "text": "<b>Comma or point</b>, number of decimals, unit in the column name, swap rows and "
                 "columns, text for missing values."},
        {"title": "Preview and output",
         "before": lambda: m.go_step(2),
         "target": lambda: op.preview,
         "text": "The preview shows the table <b>exactly</b> as it is output.<br><br>"
                 "<b>Copy for Excel</b> and <b>Ctrl+V</b> in Excel – or save as Excel / CSV. "
                 "Save good settings as a <b>template</b> at the top left."},
        {"title": "Help whenever you need it",
         "target": lambda: m.help_button,
         "text": "<b>? Help</b> switches help mode on: then <b>click any element</b> and "
                 "PLATO explains it (Esc ends it).<br><br><b>Help</b> also has the detailed "
                 "<b>Guide</b> (what exactly PLATO calculates) and this <b>Tutorial</b>. "
                 "Updates come with DOMA."},
        {"title": "Done! 🎉",
         "before": lambda: m.go_step(0) if not m.project.datasets else None,
         "text": "In short:<br><b>①</b> import the raw data and check the time points<br>"
                 "<b>②</b> select wells → sample name → Enter<br><b>③</b> choose the output → <b>Copy for "
                 "Excel</b><br><br>Save projects with <b>Ctrl+S</b> (.plato – contains all data); "
                 "everything can be undone with <b>Ctrl+Z</b>."},
    ]


# =============================================================================== user guide
GUIDE_HTML = """
<style>
 h2 { color:#ffffff; margin-bottom:4px; } h3 { color:#8fa3bf; margin-top:18px; margin-bottom:4px; }
 td { padding: 3px 8px; vertical-align: top; } code { color:#ffd75e; }
</style>
<h2>PLATO – Plate Analysis Tool</h2>
<p><b>What PLATO does:</b> IN Cell Developer detects objects (e.g. cells) in every image and exports one row
per object with well, field and measurements (area, intensity …). PLATO reads these raw data, assigns
the wells to your samples and calculates count and size from them – per sample, time point, replicate or well –
as a finished table for Excel or Prism.</p>

<h3>In three steps</h3>
<table>
<tr><td><b>①&nbsp;Import</b></td><td>Load the raw-data <code>.XLS</code> (click, or drag it onto the window). Every file = one
data set (one plate). Check the name and time point (read from the file name, e.g. <code>…_48hpi</code> → 48h).</td></tr>
<tr><td><b>②&nbsp;Samples</b></td><td>Select wells on the plate, type the sample name, Enter. Or <i>Quick layout</i>:
names one below the other → every row is one sample. Remove bad wells with <i>Exclude</i>.
Mark the control with <i>★ Control</i>.</td></tr>
<tr><td><b>③&nbsp;Output</b></td><td>Choose what a row is and which columns appear, set the number format, <i>Copy for Excel</i> and
paste into Excel – or save as .xlsx / .csv.</td></tr>
</table>

<h3>How PLATO calculates</h3>
<table>
<tr><td><b>Decimal point correction</b></td><td>Exports from a computer with German number format lose the decimal point
(197.151 µm² is stored as 197151 in the file). PLATO detects this from the <i>Well summary</i> (sum = 1000 × count) and divides
all measurements by 1000 (column <i>Divide by</i> in step 1).</td></tr>
<tr><td><b>Count</b></td><td>Sum of the objects of all wells of the group – after the filters, without excluded wells.</td></tr>
<tr><td><b>Count per well</b></td><td>Count ÷ number of wells (mean over the wells; wells without objects count as 0).</td></tr>
<tr><td><b>Count per field</b></td><td>Count ÷ (wells × fields per well). Fields per well = highest field number in the file,
can be changed in step 1.</td></tr>
<tr><td><b>Median, mean, SD, SEM, quartiles</b></td><td>calculated from <i>all single objects</i> of the group
(chosen measure, e.g. Area µm²).</td></tr>
<tr><td><b>Time points</b></td><td>Data sets with the same time point are combined (several plates at 48h →
one value '· 48h').</td></tr>
<tr><td><b>Δ and B/A</b></td><td>Change between two time points of the same sample: Δ = B − A,
B/A (%) = B ÷ A × 100 (e.g. A = 48h, B = 65h).</td></tr>
<tr><td><b>% of control</b></td><td>Value ÷ value of the control sample at the same time point or in the same data set × 100.</td></tr>
<tr><td><b>Mean intensity</b></td><td>DxA ÷ Area (derived measure); <b>Equivalent diameter</b> = 2·√(Area/π).</td></tr>
</table>

<h3>Adjust the output (step 3)</h3>
<ul>
<li><b>What is one row?</b> per sample · per sample and time point · per sample and data set (single replicates) · per well.</li>
<li><b>One column per time point</b>: values of 48h and 65h side by side; ordered by value or by time point.</li>
<li><b>Values</b>: tick = column, drag = order, double-click = own column name.</li>
<li><b>Number format</b>: comma or point, decimals, unit in the name,
swap rows / columns, text for missing values, header row yes / no.</li>
<li><b>Templates</b>: save your own settings (★) and reuse them in every project.</li>
<li><b>Copy for Excel</b> = clipboard (Ctrl+V in Excel). <b>.xlsx</b> contains real numbers;
<b>.csv</b> uses ';' as column separator with a decimal comma (opens correctly in German Excel).</li>
</ul>

<h3>Advanced (on the left under 'Advanced')</h3>
<table>
<tr><td><b>Time course</b></td><td>quick overview of median and count per time point with Δ.</td></tr>
<tr><td><b>Single values</b></td><td>every single object, filterable by data set, sample and wells (e.g. <code>A01, B03-B06</code>).</td></tr>
<tr><td><b>Summary</b></td><td>statistics per field, well, sample or data set.</td></tr>
<tr><td><b>Replicates</b></td><td>one value per data set × sample, ready for Prism.</td></tr>
<tr><td><b>Graph</b></td><td>scatter, box, violin, bar, SuperPlot, histogram; export as PNG / TIFF / SVG / PDF.</td></tr>
<tr><td><b>Statistics</b></td><td>Mann-Whitney, t-tests, Kruskal-Wallis + Dunn, ANOVA + Tukey / Dunnett, paired tests.
Note: single objects are pseudo-replicates – for publications, test well or replicate values.</td></tr>
</table>

<h3>Good to know</h3>
<ul>
<li><b>? Help</b> (top right) → click any element → explanation. Esc ends it.</li>
<li><b>Ctrl+Z</b> undoes every change. <b>Ctrl+S</b> saves the project (.plato) – it contains all
data; the raw files are no longer needed to open it.</li>
<li><b>Filters</b> (Ctrl+F) remove objects outside a size range from <i>all</i> results.</li>
<li>After a crash, PLATO offers the last session at the next start.</li>
<li><b>Updates</b>: PLATO is part of DOMA and is updated with DOMA (DOMA: <i>Help › Check for Updates</i>).</li>
</ul>
"""
