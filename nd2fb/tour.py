"""Interactive tour: dims the window, highlights one part after the other and explains it
(Back / Next, arrow keys, Esc). One tour per mode; it switches to the mode itself."""

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import QPoint, QRect, QRectF, Qt

FIGURE, CLASSIFY, ANALYZE, PLAN = "figure", "classify", "analyze", "plan"


def _tb(win, key):
    """Toolbar button of an action."""
    act = win.A.get(key)
    for b in win.findChildren(QtWidgets.QToolButton):
        if b.defaultAction() is act and b.isVisible():
            return b
    return None


def _modes(win):
    return [b for b in (_tb(win, k) for k in ("mode_fig", "mode_cls", "mode_ana", "mode_plan"))
            if b is not None]


def steps_for(win, mode):
    """[(title, text, target(s) or None, mode to switch to)]."""
    intro = [
        ("Welcome to DOMA",
         "This short tour shows the most important parts of the "
         f"<b>{ {FIGURE: 'Figure', CLASSIFY: 'Classify', ANALYZE: 'Analyze', PLAN: 'Plates & Slides'}[mode]}"
         "</b> mode. <br><br>Next: <b>→</b> or Enter · back: <b>←</b> · "
         "end: <b>Esc</b>.", None, mode),
        ("Modes",
         "DOMA has four modes: <b>Figure</b> (figure panels + PDF), <b>Classify</b> (label "
         "images with keys), <b>Analyze</b> (measurements, counting over time) and "
         "<b>Plan</b> (well plates, protocol, staining, slide storage, lab notebook). "
         "Switch at any time – the project stays the same.",
         lambda: _modes(win), mode),
    ]
    if mode == PLAN:
        p = win.plan_page

        def sec(code, target):
            def f():
                p.set_section(code)
                return target()
            return f
        return intro + [
            ("Plates & Slides", "Pages without images: the <b>plate plan</b>, the <b>slide "
             "storage</b> and the <b>staining library</b> (left).",
             lambda: [win.labbook.b_plan, win.labbook.b_slides, win.labbook.b_lib], PLAN),
            ("The plate plan", "Title, ID, date and author – and the sections (<b>Alt+1 / "
             "Alt+2</b>): <b>Plates</b> and <b>Staining</b>.",
             sec("plates", lambda: [p.ed_title, *p.b_nav.values()]), PLAN),
            ("The plate", "Your plate (section <b>Plates</b>). <b>Drag</b> over wells to select them, click a <b>row "
             "letter</b> or <b>column number</b> for a whole row / column (drag across "
             "several), <b>Ctrl</b> adds, <b>Shift</b> extends, arrows move (Shift+arrows: "
             "extend), Ctrl+A selects all.", sec("plates", lambda: p.plateview), PLAN),
            ("Plates", "Several plates per experiment (tabs; double-click renames). The format "
             "(6 – 384 wells) is chosen next to them; <i>Duplicate</i> copies a plate "
             "with its layout, e.g. for the next replicate.",
             sec("plates", lambda: [p.tabbar, p.cb_fmt]), PLAN),
            ("Three layers", "<b>Samples</b> (what is in the well: cell line, strain …), "
             "<b>Conditions</b> (what is done to it: drug, concentration, infection …) and "
             "<b>Staining</b> (antibodies / dyes of the coverslip). <b>Tab</b> switches. A well "
             "shows the sample as its filling, the condition as a coloured ring and the "
             "staining as a small square.", sec("plates", lambda: list(p.b_layer.values())), PLAN),
            ("Assigning", "With wells selected: <b>type a name + Enter</b> (just start typing "
             "on the plate). Or click an entry in the list, or press <b>1–9</b> for the "
             "first nine entries. <b>Delete</b> removes, <b>X</b> excludes a well, "
             "<b>Ctrl+Z</b> undoes.", sec("plates", lambda: [p.ed_name, p.lst]), PLAN),
            ("Quick fill", "Many names at once: paste them (one per line), choose <i>one name "
             "per row / column</i> or <i>n replicates</i>, and fill the selection.",
             sec("plates", lambda: p.box_fill), PLAN),
            ("Replicates", "How many wells every sample · condition has. Click a number to "
             "select those wells.", sec("plates", lambda: p.tbl_sum), PLAN),
            ("Print & link", "<i>File / Export</i>: PDF, CSV, a picture for PowerPoint, "
             "templates. <i>Link images…</i> later connects the plate with the images (by "
             "the well names of the positions, or in order) – Classify and Analyze then use "
             "the sample and condition names in tables and graphs.", sec("plates", lambda: p.side), PLAN),
            ("Coverslips", "Select wells and click <b>Coverslips from wells</b>: every well "
             "gives a coverslip that keeps its sample, condition and staining (also when you "
             "change the plate later). A small circle on the well shows it was taken.",
             sec("plates", lambda: p.b_cs), PLAN),
            ("Staining", "Antibodies and dyes of every staining with dilution and "
             "fluorophore (the fluorophore gives the colour of the channel). <i>Save to "
             "library</i> keeps a staining for the next experiment.",
             sec("staining", lambda: [p.staining_page.lst, p.staining_page.table]), PLAN),
            ("Slide storage", "Your boxes with the slides. Drag coverslips from <b>To mount</b> "
             "onto a slide (or an empty slot: new slide), or <i>Mount…</i> them all at "
             "once – n per slide, into the next free slots. Drag slides between slots or "
             "onto a box tab; <b>Find</b> searches samples, antibodies and labels in all "
             "boxes. Always reachable: <b>Slides</b> in the toolbar or <i>Slide storage</i> "
             "on the left.", sec("slides", lambda: [win.labbook.slides.inbox,
                                                        win.labbook.slides.view]), PLAN),
            ("New coverslips", "<b>+ Coverslips…</b> in the slide storage makes coverslips "
             "without a plate: sample, condition and the staining with all parameters "
             "(antibodies, dyes, host, dilution, fluorophore, lot) – from the staining library "
             "or typed in. Double-click a coverslip to change it.",
             sec("slides", lambda: [win.labbook.slides.b_new_cs]), PLAN),
            ("Staining library", "Antibodies and dyes with their parameters, reused for "
             "coverslips and plate plans.", lambda: [win.labbook.b_lib], PLAN),
        ]
    if mode == CLASSIFY:
        c = win.cls
        return intro + [
            ("Explorer", "Your folders and files. Every sub-folder is a sample by default. "
             "Right-click → <i>Samples & conditions</i> gives every series its own "
             "sample, condition and well.", lambda: win.explorer, CLASSIFY),
            ("The image", "All shown channels side by side – arranged automatically "
             "(e.g. 2 × 2) with the merge on top. Ctrl+wheel zooms all panels "
             "together, the wheel changes Z, <b>M</b> = projection, <b>I</b> = display "
             "(color / gray / inverted).", lambda: c.view.glw, CLASSIFY),
            ("Categories", "One key per image: <b>→ / 1</b> first category, <b>← / "
             "2</b> second, <b>3–9</b> more, <b>X</b> exclude, <b>U</b> undo. DOMA "
             "goes on to the next image by itself. With <i>Several categories per image</i>: "
             "keys switch on / off, <b>Enter</b> goes on.", lambda: list(c.view.buttons),
             CLASSIFY),
            ("Settings", "Categories (double-click renames), channels and colours, merge, "
             "display, panel layout, blind mode.", lambda: c.settings, CLASSIFY),
            ("Summary", "N and % per sample (and condition), updated after every key press "
             "and saved as CSV. <i>Report</i> makes a PDF of all images with their labels.",
             lambda: c.summary, CLASSIFY),
        ]
    if mode == ANALYZE:
        a = win.ana
        return intro + [
            ("Region", "1. <b>Where</b>: a square crop (<b>F</b>, size in µm) and / or "
             "ROIs (<b>R</b> rectangle, <b>E</b> ellipse, <b>G</b> polygon). Without them the "
             "whole image is analyzed.", lambda: a.summary, ANALYZE),
            ("Analyses", "2. <b>What</b>: click a tile – contact sites, colocalization, "
             "objects, intensity, rim enrichment, line profile or <b>counting over time</b> "
             "(objects per well and time point → survival). Every analysis guides you "
             "in numbered steps with a live preview on the image.", lambda: a.tiles, ANALYZE),
            ("The image", "The overlay shows what is measured (legend above the image). The "
             "source – plane, projection or the whole stack (3D) – is chosen above.",
             lambda: a.view.gview, ANALYZE),
            ("Results", "3. <i>Add to results</i> writes this image into the table; <i>All "
             "images…</i> analyzes the whole project and saves CSV files per image and per "
             "sample. <i>Tables</i> (toolbar) shows all of them, <i>Graph</i> plots them per "
             "sample / condition.", lambda: a.view.tabs, ANALYZE),
            ("Samples & conditions", "Which sample and condition every image (series) is, its "
             "well and time point – used by all tables and graphs (Analyze menu, or "
             "right-click in the Explorer).", lambda: _tb(win, "tables"), ANALYZE),
        ]
    return intro + [
        ("Explorer", "<i>Open</i> adds folders (or drag them in). Click an image to show it; "
         "every series of a file is listed.", lambda: win.explorer, FIGURE),
        ("The image", "Click to set the square <b>crop</b> (drag it, <b>+ / −</b> size), "
         "wheel = Z plane, <b>M</b> = maximum projection, <b>A</b> = auto contrast, <b>Q</b> "
         "copies to the clipboard.", lambda: win.center, FIGURE),
        ("Annotate", "Arrows, arrowheads, boxes, circles and text for the figure: pick a tool "
         "and draw on a panel of the preview below. They appear in every panel of the image, "
         "in the PDF and on the clipboard; right-click one to change it, <b>Del</b> deletes. The "
         "magnifier adds a <b>zoom panel</b> after the merge, framed in the merge.",
         lambda: win.annot_bar, FIGURE),
        ("Channels", "Colour, contrast and name of every channel, which go into the merge, "
         "scale bar, crop size and the PDF settings.", lambda: win.right_stack, FIGURE),
        ("Figure", "<b>Enter</b> adds the current image as a row (Shift+Enter: and go to the "
         "next). Rows are grouped into <i>sections</i> (one per condition); drag to reorder.",
         lambda: win.left_bottom, FIGURE),
        ("Export", "<b>Ctrl+E</b> writes the PDF (and the raw TIFF crops) to the output folder; "
         "the preview next to it shows the pages first.", lambda: _tb(win, "export"), FIGURE),
        ("Search", "Can't find something? <b>Ctrl+F</b> searches every function and setting "
         "(also in German). <b>F1</b> lists all keys, <i>Help › User guide</i> explains "
         "every mode.", lambda: _tb(win, "search"), FIGURE),
    ]


class TourOverlay(QtWidgets.QWidget):
    def __init__(self, win, steps):
        super().__init__(win)
        self.win = win
        self.steps = steps
        self.i = -1
        self.hole = QRect()
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setFocusPolicy(Qt.StrongFocus)
        self.bubble = QtWidgets.QFrame(self)
        self.bubble.setObjectName("tourbubble")
        self.bubble.setStyleSheet(
            "QFrame#tourbubble { background: #2b2e35; border: 1px solid #4f8fd8; "
            "border-radius: 10px; } QLabel { background: transparent; }")
        bv = QtWidgets.QVBoxLayout(self.bubble)
        bv.setContentsMargins(16, 12, 16, 12)
        self.lbl_title = QtWidgets.QLabel()
        self.lbl_title.setStyleSheet("font-size: 12.5pt; font-weight: 700; color: white;")
        self.lbl_text = QtWidgets.QLabel()
        self.lbl_text.setWordWrap(True)
        self.lbl_text.setTextFormat(Qt.RichText)
        self.lbl_text.setStyleSheet("color: #d6dae2; font-size: 10pt;")
        self.lbl_step = QtWidgets.QLabel()
        self.lbl_step.setStyleSheet("color: #8fa3bf; font-size: 9pt;")
        bv.addWidget(self.lbl_title)
        bv.addWidget(self.lbl_text)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.lbl_step)
        row.addStretch(1)
        self.b_skip = QtWidgets.QPushButton("End tour")
        self.b_back = QtWidgets.QPushButton("‹ Back")
        self.b_next = QtWidgets.QPushButton("Next ›")
        self.b_next.setObjectName("btn_pdf_side")
        for b in (self.b_skip, self.b_back, self.b_next):
            b.setFocusPolicy(Qt.NoFocus)
            row.addWidget(b)
        bv.addLayout(row)
        self.b_skip.clicked.connect(self.finish)
        self.b_back.clicked.connect(lambda: self.go(self.i - 1))
        self.b_next.clicked.connect(lambda: self.go(self.i + 1))
        self.bubble.setFixedWidth(400)
        win.installEventFilter(self)
        self.setGeometry(win.rect())
        self.show()
        self.raise_()
        self.setFocus()
        self.go(0)

    # ---------------------------------------------------------------- steps
    def go(self, i):
        if i >= len(self.steps):
            self.finish()
            return
        i = max(0, i)
        self.i = i
        title, text, target, mode = self.steps[i]
        self._switch(mode)
        QtWidgets.QApplication.processEvents()
        self.lbl_title.setText(title)
        self.lbl_text.setText(text)
        self.lbl_step.setText(f"{i + 1} / {len(self.steps)}")
        self.b_back.setEnabled(i > 0)
        self.b_next.setText("Finish" if i == len(self.steps) - 1 else "Next ›")
        self.hole = self._rect_of(target() if callable(target) else target)
        self._place()
        self.update()

    def _switch(self, mode):
        win = self.win
        if mode == PLAN:
            if not win.planning:
                win.set_plan(True)
        elif mode and (win.planning or win.mode != mode):
            win.switch_mode(mode)
        self.raise_()

    def _rect_of(self, target):
        ws = target if isinstance(target, (list, tuple)) else [target]
        r = QRect()
        for w in ws:
            if w is None or not isinstance(w, QtWidgets.QWidget) or not w.isVisible():
                continue
            tl = w.mapTo(self.win, QPoint(0, 0))
            r = r.united(QRect(tl, w.size()))
        return r.adjusted(-6, -6, 6, 6) if not r.isNull() else QRect()

    def _place(self):
        """Bubble next to the highlighted part: right, left, below or above - wherever it
        fits without covering it."""
        self.bubble.adjustSize()
        bw, bh = self.bubble.width(), self.bubble.sizeHint().height()
        W, H = self.width(), self.height()
        h = self.hole
        pos = None
        if not h.isNull():
            def clamp_y(y):
                return min(max(8, y), H - bh - 8)

            def clamp_x(x):
                return min(max(8, x), W - bw - 8)
            for x, y in ((h.right() + 16, clamp_y(h.top())),
                         (h.left() - bw - 16, clamp_y(h.top())),
                         (clamp_x(h.left()), h.bottom() + 16),
                         (clamp_x(h.left()), h.top() - bh - 16)):
                r = QRect(x, y, bw, bh)
                if 0 <= x and x + bw <= W and 0 <= y and y + bh <= H and not r.intersects(h):
                    pos = (x, y)
                    break
            if pos is None:                 # large part: inside it, at the bottom
                pos = (clamp_x(h.center().x() - bw // 2), clamp_y(h.bottom() - bh - 20))
        if pos is None:
            pos = ((W - bw) // 2, (H - bh) // 2)
        self.bubble.setGeometry(pos[0], pos[1], bw, bh)

    def finish(self):
        self.win.removeEventFilter(self)
        self.hide()
        self.deleteLater()
        self.win._tour = None
        self.win.status("Tour finished – Help › Interactive Tour starts it again, "
                        "Help › User Guide explains everything in detail", "info", 6000)

    # ---------------------------------------------------------------- events
    def eventFilter(self, obj, ev):
        if obj is self.win and ev.type() == QtCore.QEvent.Resize:
            self.setGeometry(self.win.rect())
            if 0 <= self.i < len(self.steps):
                QtCore.QTimer.singleShot(0, lambda: self.go(self.i))
        return False

    def keyPressEvent(self, ev):
        k = ev.key()
        if k in (Qt.Key_Right, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_PageDown):
            self.go(self.i + 1)
        elif k in (Qt.Key_Left, Qt.Key_Backspace, Qt.Key_PageUp):
            self.go(self.i - 1)
        elif k == Qt.Key_Escape:
            self.finish()

    def mousePressEvent(self, ev):
        ev.accept()                     # the window behind is not clickable during the tour

    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        path = QtGui.QPainterPath()
        path.addRect(QRectF(self.rect()))
        if not self.hole.isNull():
            hole = QtGui.QPainterPath()
            hole.addRoundedRect(QRectF(self.hole), 8, 8)
            path = path.subtracted(hole)
        p.fillPath(path, QtGui.QColor(10, 12, 16, 170))
        if not self.hole.isNull():
            p.setPen(QtGui.QPen(QtGui.QColor(79, 143, 216), 2.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(self.hole), 8, 8)


def start_tour(win, mode=None):
    if getattr(win, "_tour", None) is not None:
        win._tour.finish()
    if mode is None:
        mode = PLAN if win.planning else win.mode
    win._tour = TourOverlay(win, steps_for(win, mode))
    return win._tour
