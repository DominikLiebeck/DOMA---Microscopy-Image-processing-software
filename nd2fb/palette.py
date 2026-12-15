"""Function search ('command palette'): find and run any function of DOMA by its name, its
description or a keyword (English or German), jump to settings sections and figures.
Opened with Ctrl+F / Ctrl+Shift+P or the magnifier in the toolbar."""

import re
import unicodedata

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from .icons import icon

FIGURE, CLASSIFY, ANALYZE = "figure", "classify", "analyze"
MODE_NAMES = {FIGURE: "Figure", CLASSIFY: "Classify", ANALYZE: "Analyze"}

# extra search words (German and English synonyms) per action key
KEYWORDS = {
    "mode_fig": "figure builder abbildung modus panels layout",
    "mode_cls": "klassifizieren klassifizierung scoring bewerten zählen kategorien modus",
    "mode_ana": "analyse analysieren auswerten quantifizieren modus",
    "mode_plan": "plan planen experiment platte plattenlayout well wells 96 24 384 "
                 "pipettierschema belegung layout konditionen proben",
    "samples": "proben probennamen konditionen bedingungen behandlung well zeitpunkt "
               "zuordnung series probe sample condition gruppen",
    "tour": "tutorial tour einführung hilfe erklärung lernen rundgang anleitung",
    "guide": "anleitung handbuch hilfe kapitel tutorial dokumentation erklärung",
    "new": "neues projekt neu anfangen",
    "open_folder": "ordner öffnen laden import dateien hinzufügen",
    "open_files": "dateien öffnen laden nd2 tif czi lif",
    "open_project": "projekt öffnen laden doma session",
    "save_project": "speichern sichern projekt",
    "save_project_as": "speichern unter version kopie doma",
    "check_updates": "update aktualisieren neue version",
    "remove_files": "entfernen löschen dateien projekt",
    "refresh": "aktualisieren neu einlesen scannen explorer",
    "collapse": "einklappen zuklappen explorer baum",
    "export": "pdf exportieren speichern abbildung drucken",
    "clip": "clip film video movie mp4 gif animation zeitraffer zeitreihe time lapse "
            "zeitstempel z-stack durchflug",
    "export_pptx": "powerpoint pptx präsentation folien slides exportieren vortrag",
    "layout": "layout editor frei anordnen seite journal spalte abbildung zusammenstellen "
              "panels verschieben figure",
    "open_pdf": "pdf öffnen anzeigen letzte",
    "open_out": "ausgabeordner öffnen output explorer",
    "change_out": "ausgabeordner ändern output speicherort",
    "quit": "beenden schließen exit",
    "add": "panel hinzufügen bild einfügen zeile",
    "add_next": "panel hinzufügen nächstes bild weiter",
    "replace": "panel ersetzen austauschen",
    "delete": "panel löschen entfernen",
    "fig_undo": "rückgängig zurück undo",
    "fig_redo": "wiederholen redo",
    "fig_new": "neue abbildung neues pdf figure anlegen",
    "fig_dup": "abbildung duplizieren kopieren figure",
    "fig_rename": "abbildung umbenennen name figure",
    "fig_clear": "abbildung leeren alles entfernen layout zurücksetzen sections löschen",
    "fig_delete": "abbildung löschen figure entfernen",
    "section": "abschnitt überschrift section gruppe",
    "auto": "autokontrast helligkeit kontrast automatisch",
    "range": "schieberegler bereich zurücksetzen kontrast",
    "fit": "ganzes bild einpassen zoom",
    "zoom_crop": "zoom ausschnitt crop",
    "actual": "100 prozent originalgröße pixel zoom",
    "zoom_in": "vergrößern hineinzoomen",
    "zoom_out": "verkleinern herauszoomen",
    "show_left": "explorer seitenleiste links ein ausblenden",
    "show_right": "einstellungen seitenleiste rechts ein ausblenden",
    "prev": "vorheriges bild zurück",
    "next": "nächstes bild weiter",
    "z_up": "ebene hoch z stack",
    "z_down": "ebene runter z stack",
    "mip": "maximumprojektion projektion max z",
    "zstart": "projektion start ebene bereich",
    "zend": "projektion ende ebene bereich",
    "crop": "ausschnitt zuschneiden crop",
    "crop_bigger": "ausschnitt größer",
    "crop_smaller": "ausschnitt kleiner",
    "exclude": "ausschließen weglassen bild",
    "cls_excl": "ausschließen bild klassifizierung",
    "cls_undo": "rückgängig letzte bewertung label",
    "cls_back": "zurück vorheriges bild",
    "cls_skip": "überspringen weiter",
    "cls_next": "nächstes bild weiter enter leertaste space next",
    "cls_merge": "merge overlay überlagerung zusammenführen panel oben anzeigen",
    "cls_display": "anzeige ansicht grau invertiert farbe lut display gray inverted wechseln",
    "cls_view_color": "anzeige ansicht farbe farbig color lut",
    "cls_view_gray": "anzeige ansicht grau graustufen gray grey",
    "cls_view_gray_inv": "anzeige ansicht invertiert grau weiß hintergrund inverted",
    "cls_view_color_inv": "anzeige ansicht invertiert farbe weiß hintergrund inverted",
    "cls_layout_auto": "anordnung layout raster grid panels automatisch ansicht",
    "cls_layout_row": "anordnung layout eine reihe zeile nebeneinander panels",
    "cls_layout_2": "anordnung layout raster grid 2x2 zwei spalten panels",
    "cls_layout_3": "anordnung layout raster grid drei spalten panels",
    "cls_multi": "mehrere kategorien mehrfach labels multi label pro bild mehrfachauswahl "
                 "mehrere klassen",
    "cls_names": "namen anzeigen ausblenden",
    "cls_report": "bericht pdf report bewertung kommentare klassifizierung zusammenfassung",
    "cls_comment": "kommentar notiz anmerkung bemerkung",
    "cls_import": "importieren alte ergebnisse csv",
    "cls_save": "zusammenfassung speichern csv klassifizierung",
    "cls_reset": "alle bewertungen zurücksetzen löschen labels",
    "ana_pan": "verschieben zoom bewegen hand",
    "ana_rect": "rechteck roi auswahl region",
    "ana_ellipse": "ellipse kreis roi auswahl region",
    "ana_poly": "polygon freihand roi auswahl region",
    "ana_line": "linie linienprofil intensitätsprofil profil",
    "ana_del": "roi löschen entfernen",
    "ana_clear": "alle rois löschen entfernen",
    "ana_copy": "rois kopieren alle bilder übertragen",
    "ana_coloc": "kolokalisation colocalisation pearson spearman manders überlappung korrelation",
    "ana_measure": "messen intensität fläche mittelwert integrierte dichte intden",
    "ana_objects": "objekte zählen partikel analyze particles anzahl größe",
    "ana_contacts": "kontaktstellen kontakt kontakte membrankontakte organellen überlappung "
                    "überlapp schnittmenge and maske fiji makro contact sites mcs 3d volumen",
    "ana_auto": "autokontrast helligkeit",
    **{f"sbmode_{c}": "massstab massstabsbalken scale bar skala gleich alle identisch "
                      "einheitlich abschnitt section panel" for c in ("panel", "section", "all")},
    "copy_view": "kopieren zwischenablage clipboard copy bild export powerpoint word "
                 "einfügen fiji q kanal merge",
    "copy_row": "kopieren zwischenablage clipboard alle kanäle panels reihe zeile merge",
    "copy_sb": "kopieren zwischenablage massstab scale bar",
    "auto_settings": "autokontrast auto contrast schwelle schwellenwert threshold hintergrund "
                     "rauschen einstellungen schwarzpunkt weisspunkt algorithmus",
    "ana_crop": "zuschneiden ausschnitt crop beschneiden bereich nur teil analysieren",
    "ana_crop_bigger": "crop grösser vergrössern ausschnitt zuschneiden",
    "ana_crop_smaller": "crop kleiner verkleinern ausschnitt zuschneiden",
    "ana_zoom_crop": "crop zoom ausschnitt vergrössern",
    "ana_uncrop": "crop entfernen ausschnitt löschen ganzes bild",
    "ana_rim": "rand anreicherung membran ring enrichment",
    "ana_profile": "linie linienprofil intensitaetsprofil profil",
    "ana_fit": "ganzes bild einpassen",
    "ana_batch": "stapel alle bilder batch automatisch csv auswertung",
    "ana_save": "ergebnisse speichern tabelle csv",
    "ana_mask": "maske speichern tiff binär",
    "view3d": "3d ansicht volumen rendering orthogonal schnitte gif",
    "pdf_preview": "pdf vorschau layout seite",
    "decon": "dekonvolution entfalten schärfen psf richardson lucy deblur",
    "tables": "tabellen ergebnisse csv anzeigen statistik daten",
    "exp_plane": "tiff export ebene speichern rohdaten",
    "exp_crop": "tiff export ausschnitt speichern",
    "exp_batch": "tiff export stapel alle bilder projektionen",
    "help": "hilfe tastenkürzel shortcuts tastatur",
    "about": "über version info",
    "search": "suche funktionen finden befehl",
    **{f"bg_{c}": "hintergrund rauschen autokontrast kontrast schwarz noise background "
                  "unterdrueckung" for c in ("off", "low", "medium", "high", "max")},
}

# settings sections: extra words
SECTION_KEYWORDS = {
    "contact sites": "kontaktstellen kontakt membrankontakte überlappung schwellenwert rolling ball",
    "colocalization": "kolokalisation pearson manders",
    "mask": "maske schwellenwert threshold otsu",
    "rim enrichment": "rand anreicherung membran ring",
    "measure": "messen intensität hintergrund",
    "intensity": "messen intensität hintergrund mittelwert intden",
    "objects": "objekte zählen partikel analyze particles",
    "line profile": "linienprofil profil linie",
    "counting over time": "zählen zeit zeitverlauf überleben überlebensrate survival zellen "
                          "wells zeitpunkte time course lebend tot dead stain zeitraffer",
    "region": "crop zuschneiden ausschnitt roi regionen bereich",
    "analysis": "analyse auswerten",
    "rois": "regionen auswahl",
    "display": "anzeige kanäle kontrast",
    "all images": "batch alle bilder stapel",
}


_CAPS = {"pdf": "PDF", "roi": "ROI", "rois": "ROIs", "tiff": "TIFF", "csv": "CSV", "3d": "3D",
         "z": "Z"}


def norm(text):
    """Lower case without accents / umlauts so that 'uberlappung', 'ueberlappung' and
    'Überlappung' all match."""
    t = (text or "").lower().replace("ß", "ss")
    t = t.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return t.replace("ae", "a").replace("oe", "o").replace("ue", "u")


def _subseq(q, text):
    """q is a subsequence of text starting at the beginning of a word ('clr fig' finds
    'Clear Figure')."""
    for m in re.finditer(r"(?:^|[^a-z0-9])" + re.escape(q[0]), text):
        rest = text[m.end():]
        if len(q) <= 4:                     # short words: only inside one word
            rest = re.split(r"[^a-z0-9]", rest, maxsplit=1)[0]
        it = iter(rest)
        if all(c in it for c in q[1:]):
            return True
    return False


class Entry:
    __slots__ = ("key", "title", "desc", "keywords", "mode", "shortcut", "icon", "run",
                 "available", "checked", "kind", "_t", "_k", "_h")

    def __init__(self, key, title, desc="", keywords="", mode=None, shortcut="", icon=None,
                 run=None, available=True, checked=None, kind="action"):
        self.key, self.title, self.desc, self.keywords = key, title, desc, keywords
        self.mode, self.shortcut, self.icon, self.run = mode, shortcut, icon, run
        self.available, self.checked, self.kind = available, checked, kind
        self._t = norm(title)
        self._k = norm(keywords)
        self._h = norm(" ".join((desc, MODE_NAMES.get(mode, ""), shortcut, kind)))

    def score(self, tokens):
        s = 0
        words = re.split(r"[^a-z0-9]+", self._t)
        for tok in tokens:
            if tok in self._t:
                s += 10
                if any(w.startswith(tok) for w in words):
                    s += 5
                if self._t.startswith(tok):
                    s += 4
            elif tok in self._k:
                s += 7 if any(w.startswith(tok) for w in self._k.split()) else 5
            elif tok in self._h:
                s += 3
            elif len(tok) > 2 and _subseq(tok, self._t):
                s += 1
            else:
                return None
        return s + (1 if self.available else 0)


def build_entries(win):
    """All searchable entries of the main window."""
    out = []
    fig_keys = set(win.FIG_ONLY) | {"fig_new", "fig_dup", "fig_rename", "fig_clear",
                                     "fig_delete", "section", "exp_crop"}
    cls_keys = set(win.CLS_ONLY) | {"cls_import", "cls_save", "cls_reset"}
    ana_keys = set(win.ANA_ONLY)
    has_imgs = bool(getattr(win, "all_items", None) or win.items)
    skip = {"search", "update_now"}
    for key, act in win.A.items():
        if key in skip or key.startswith("cat"):
            continue
        title = act.property("palette_title") or act.text()
        title = title.replace("&&", "\x00").replace("&", "").replace("\x00", "&")
        title = title.replace("…", "").strip()
        if not title:
            continue
        mode = FIGURE if key in fig_keys else CLASSIFY if key in cls_keys else \
            ANALYZE if key in ana_keys else None
        sc = ", ".join(s.toString(QtGui.QKeySequence.NativeText) for s in act.shortcuts())
        desc = re.sub(r"\s*\([^()]*\)\s*$", "", act.toolTip() or "")
        if norm(desc) == norm(title):
            desc = ""
        if act.isEnabled():
            avail = True
        elif mode is not None and mode != win.mode:
            avail = has_imgs and (key != "export" or bool(win.specs or any(
                f.get("specs") for f in win.figures)))
        else:
            avail = False
        out.append(Entry(key, title, desc, KEYWORDS.get(key, ""), mode, sc, act.icon(),
                         (lambda a=act, m=mode: win.palette_run(a, m)), avail,
                         act.isChecked() if act.isCheckable() else None))
    # classification categories
    cls = getattr(win, "cls", None)
    if cls is not None:
        for i, cat in enumerate(getattr(cls, "categories", [])[:9]):
            act = win.A.get(f"cat{i}")
            name = cat if isinstance(cat, str) else str(cat)
            out.append(Entry(f"cat{i}", f"Label: {name}", f"Classify the current image as "
                             f"'{name}'", "klassifizieren bewerten label kategorie", CLASSIFY,
                             act.shortcuts()[0].toString() if act and act.shortcuts() else "",
                             icon("classify"), (lambda a=act: win.palette_run(a, CLASSIFY)),
                             has_imgs, kind="label"))
    # figures
    for i, f in enumerate(getattr(win, "figures", [])):
        name = f.get("name") or f"Figure {i + 1}"
        cur = i == getattr(win, "fig_cur", 0)
        out.append(Entry(f"figure:{i}", f"Figure: {name}", "current figure" if cur else
                         "switch to this figure (PDF)", "abbildung wechseln figure pdf",
                         FIGURE, "", icon("figure"),
                         (lambda i=i: win.palette_figure(i)), True, cur, kind="figure"))
    # sections of the Plan mode
    if getattr(win, "plan_page", None) is not None:
        from .plate import SECTIONS
        kw = {"plates": "platte plattenlayout wells proben konditionen pipettierschema",
              "staining": "färbung färben antikörper verdünnung farbstoff hoechst dapi primär "
                          "sekundär fluorophor bibliothek",
              "slides": "objektträger slide storage lagerung box kasten deckgläschen coverslip "
                        "eindeckeln mounting einbetten lagerort suchen wo",
}
        for i, (code, text, ic, tip) in enumerate(SECTIONS):
            out.append(Entry(f"plan:{code}", f"Plate plan: {text}", tip, kw.get(code, "") +
                             " plan plattenplan", None, f"Alt+{i + 1}", icon(ic),
                             (lambda c=code: win.palette_plan(c)), True))
        out.append(Entry("plan:slides", "Slide storage", "Your slide boxes – coverslips, "
                         "slides and where they are", kw["slides"], None, "", icon("slides"),
                         (lambda: win.palette_plan("slides")), True))
        out.append(Entry("plan:cs", "New coverslips (slide storage)", "Sample, condition and "
                         "staining with its parameters for new coverslips", kw["slides"] +
                         " neu deckgläschen anlegen färbung", None, "", icon("slides"),
                         (lambda: win.palette_plan("coverslips")), True))
        out.append(Entry("plan:library", "Staining library", "Antibodies and dyes with host, "
                         "dilution, fluorophore and lot", "bibliothek antikörper färbungen "
                         "farbstoffe verdünnung", None, "", icon("staining"),
                         (lambda: win.palette_plan("library")), True))
        out.append(Entry("plan:new", "New plate plan", "", "neu plattenplan platte plan",
                         None, "", icon("plate"), (lambda: win.palette_plan("new")), True))
        out.append(Entry("plan:plato", "PLATO – IN Cell plate analysis", "Object exports of IN "
                         "Cell Developer per well", "plato incell in "
                         "cell platte xls statistik", None, "", icon("chart"),
                         (lambda: win.open_plato()), True))
    # analyses of the Analyze mode: open the guided page (settings step by step)
    ana_tasks = getattr(getattr(win, "ana", None), "TASK_LIST", ())
    for key, label, ic, tip in ana_tasks:
        kw = SECTION_KEYWORDS.get(label.lower(), "")
        out.append(Entry(f"task:{key}", f"{label} settings", "Analyze: step-by-step page "
                         "with live preview", kw + " einstellungen settings schritte analyse "
                         "analysis", ANALYZE, "", icon(ic),
                         (lambda k=key: win.palette_task(k)), True, kind="settings"))
    # settings sections of the side panels
    for mode, scroll in win.palette_panels():
        inner = scroll.widget()
        if inner is None:
            continue
        for lab in inner.findChildren(QtWidgets.QLabel, "sechead"):
            text = lab.text().strip()
            if not text or "<" in text:
                continue
            title = re.sub(r"\s*\(\d+\)\s*$", "", text).strip().capitalize()
            title = " ".join(_CAPS.get(t.lower(), t) for t in title.split(" "))
            kw = SECTION_KEYWORDS.get(title.lower(), "")
            out.append(Entry(f"section:{mode}:{title}", f"{title} settings",
                             f"{MODE_NAMES[mode]} side panel", kw + " einstellungen settings",
                             mode, "", icon("panel_right"),
                             (lambda m=mode, s=scroll, l=lab: win.palette_section(m, s, l)),
                             True, kind="settings"))
    return out


class _Delegate(QtWidgets.QStyledItemDelegate):
    H = 46

    def sizeHint(self, option, index):
        return QtCore.QSize(option.rect.width(), self.H)

    def paint(self, p, option, index):
        e = index.data(Qt.UserRole)
        if e is None:
            return super().paint(p, option, index)
        p.save()
        r = option.rect
        pal = option.palette
        sel = option.state & QtWidgets.QStyle.State_Selected
        if sel:
            p.fillRect(r, pal.highlight())
        elif option.state & QtWidgets.QStyle.State_MouseOver:
            c = QtGui.QColor(pal.highlight().color())
            c.setAlpha(60)
            p.fillRect(r, c)
        fg = pal.highlightedText().color() if sel else pal.text().color()
        dim = QtGui.QColor(fg)
        dim.setAlpha(150 if e.available else 90)
        if not e.available:
            fg = QtGui.QColor(fg)
            fg.setAlpha(120)
        x = r.left() + 10
        if e.icon is not None and not e.icon.isNull():
            e.icon.paint(p, QtCore.QRect(x, r.top() + 13, 20, 20),
                         mode=QtGui.QIcon.Normal if e.available else QtGui.QIcon.Disabled)
        x += 30
        right = r.right() - 10
        f = QtGui.QFont(option.font)
        fs = QtGui.QFont(option.font)
        fs.setPointSizeF(max(7.0, option.font.pointSizeF() * 0.86))
        # shortcut and mode chip on the right
        if e.shortcut:
            p.setFont(fs)
            fm = QtGui.QFontMetrics(fs)
            txt = e.shortcut.split(", ")[0]
            w = fm.horizontalAdvance(txt) + 12
            box = QtCore.QRect(right - w, r.top() + 8, w, fm.height() + 4)
            c = QtGui.QColor(dim)
            c.setAlpha(70)
            p.setPen(c)
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(box, 4, 4)
            p.setPen(dim)
            p.drawText(box, Qt.AlignCenter, txt)
            right = box.left() - 8
        if e.mode:
            p.setFont(fs)
            fm = QtGui.QFontMetrics(fs)
            txt = MODE_NAMES[e.mode]
            w = fm.horizontalAdvance(txt) + 12
            box = QtCore.QRect(right - w, r.top() + 8, w, fm.height() + 4)
            col = {FIGURE: QtGui.QColor(90, 160, 255), CLASSIFY: QtGui.QColor(110, 205, 140),
                   ANALYZE: QtGui.QColor(255, 160, 80)}[e.mode]
            bg = QtGui.QColor(col)
            bg.setAlpha(55)
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(box, 4, 4)
            p.setPen(col if not sel else fg)
            p.drawText(box, Qt.AlignCenter, txt)
            right = box.left() - 8
        # title + description
        title = e.title + ("  ✓" if e.checked else "")
        if not e.available:
            title += "  – not available now"
        f.setBold(True)
        p.setFont(f)
        fm = QtGui.QFontMetrics(f)
        p.setPen(fg)
        p.drawText(QtCore.QRect(x, r.top() + 5, right - x, fm.height() + 2),
                   Qt.AlignLeft | Qt.AlignVCenter, fm.elidedText(title, Qt.ElideRight, right - x))
        if e.desc:
            p.setFont(fs)
            fm2 = QtGui.QFontMetrics(fs)
            p.setPen(dim)
            w = r.right() - 10 - x
            p.drawText(QtCore.QRect(x, r.top() + 7 + fm.height(), w, fm2.height() + 2),
                       Qt.AlignLeft | Qt.AlignVCenter, fm2.elidedText(e.desc, Qt.ElideRight, w))
        p.restore()


class CommandPalette(QtWidgets.QFrame):
    """Search field with a result list, shown at the top of the main window."""
    MAX_ROWS = 10

    def __init__(self, win):
        super().__init__(win, Qt.Popup | Qt.FramelessWindowHint)
        self.win = win
        self.setObjectName("palette")
        self.setFrameShape(QtWidgets.QFrame.StyledPanel)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(8, 8, 8, 8)
        v.setSpacing(6)
        self.ed = QtWidgets.QLineEdit()
        self.ed.setPlaceholderText("Search functions …  (e.g. contact sites, Kolokalisation, "
                                   "PDF, Dekonvolution, ROI)")
        self.ed.setClearButtonEnabled(True)
        self.ed.addAction(icon("search", 16), QtWidgets.QLineEdit.LeadingPosition)
        self.ed.textChanged.connect(self._filter)
        self.ed.installEventFilter(self)
        v.addWidget(self.ed)
        self.list = QtWidgets.QListWidget()
        self.list.setItemDelegate(_Delegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setUniformItemSizes(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.itemClicked.connect(lambda it: self._run(it))
        v.addWidget(self.list)
        self.lbl = QtWidgets.QLabel()
        self.lbl.setObjectName("hint")
        v.addWidget(self.lbl)
        self.entries = []

    # ---------------------------------------------------------------- open / filter
    def open(self):
        self.entries = build_entries(self.win)
        self.ed.blockSignals(True)
        self.ed.clear()
        self.ed.blockSignals(False)
        self._filter("")
        w = min(720, max(460, self.win.width() - 80))
        top = self.win.mapToGlobal(QtCore.QPoint((self.win.width() - w) // 2, 56))
        self.setFixedWidth(w)
        self.move(top)
        self.show()
        self.raise_()
        self.activateWindow()
        self.ed.setFocus()

    def _recent(self):
        try:
            v = self.win.settings_value("palette_recent", [])
            return [str(x) for x in (v if isinstance(v, (list, tuple)) else [v]) if x]
        except Exception:
            return []

    def _filter(self, text):
        q = norm(text).strip()
        tokens = [t for t in re.split(r"\s+", q) if t]
        recent = self._recent()
        res = []
        if not tokens:
            # recently used first, then the functions of the current mode
            rank = {k: i for i, k in enumerate(recent)}
            for n, e in enumerate(self.entries):
                if e.kind != "action":
                    continue
                if e.key in rank:
                    res.append((-1000 + rank[e.key], e))
                elif e.mode == self.win.mode and e.available:
                    res.append((n, e))
            res.sort(key=lambda t: t[0])
            res = [e for _, e in res]
            self.lbl.setText("Type to search all functions, settings and figures  ·  "
                             "↑ ↓ choose  ·  Enter run  ·  Esc close")
        else:
            scored = []
            for e in self.entries:
                s = e.score(tokens)
                if s is not None:
                    if e.key in recent:
                        s += 2
                    if e.mode in (None, self.win.mode):
                        s += 1
                    scored.append((-s, e.title.lower(), e))
            scored.sort(key=lambda t: (t[0], t[1]))
            res = [e for _, _, e in scored]
            self.lbl.setText(f"{len(res)} result{'s' if len(res) != 1 else ''}  ·  "
                             "Enter run  ·  Esc close" if res else
                             "Nothing found – try another word (English or German)")
        self.list.clear()
        for e in res[:60]:
            it = QtWidgets.QListWidgetItem()
            it.setData(Qt.UserRole, e)
            it.setToolTip(e.desc or e.title)
            self.list.addItem(it)
        if self.list.count():
            self.list.setCurrentRow(0)
        rows = max(1, min(self.list.count(), self.MAX_ROWS))
        self.list.setFixedHeight(rows * _Delegate.H + 4)
        self.list.setVisible(self.list.count() > 0)
        self.adjustSize()

    # ---------------------------------------------------------------- keys / run
    def eventFilter(self, obj, ev):
        if obj is self.ed and ev.type() == QtCore.QEvent.KeyPress:
            k = ev.key()
            n = self.list.count()
            if k in (Qt.Key_Down, Qt.Key_Up, Qt.Key_PageDown, Qt.Key_PageUp) and n:
                step = {Qt.Key_Down: 1, Qt.Key_Up: -1, Qt.Key_PageDown: self.MAX_ROWS,
                        Qt.Key_PageUp: -self.MAX_ROWS}[k]
                self.list.setCurrentRow(max(0, min(n - 1, self.list.currentRow() + step)))
                return True
            if k in (Qt.Key_Return, Qt.Key_Enter):
                self._run(self.list.currentItem())
                return True
            if k == Qt.Key_Escape:
                self.hide()
                return True
        return super().eventFilter(obj, ev)

    def _run(self, item):
        if item is None:
            return
        e = item.data(Qt.UserRole)
        self.hide()
        if e.kind == "action":
            rec = [k for k in self._recent() if k != e.key]
            try:
                self.win.set_settings_value("palette_recent", [e.key] + rec[:7])
            except Exception:
                pass
        QtCore.QTimer.singleShot(0, e.run)
