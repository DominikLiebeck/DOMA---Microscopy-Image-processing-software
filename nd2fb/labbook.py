"""Plan mode sections Protocol, Staining and Lab notebook, and the lab notebook entry
(HTML for eLabFTW's editor + Markdown for its Markdown mode / other ELNs)."""

import base64
import html
import uuid
from datetime import datetime
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from . import APP_NAME, APP_VERSION
from .labstore import STAIN_KINDS, fluor_color, natural_key, stain_text, wells_text
from .samples import well_name, well_rc

ROLE = Qt.UserRole
COMMON_REAGENTS = [   # quick-add rows of the staining table
    {"kind": "Dye", "target": "DNA", "reagent": "Hoechst 33342", "dilution": "1:1000",
     "fluor": "Hoechst"},
    {"kind": "Dye", "target": "DNA", "reagent": "DAPI", "dilution": "1:1000", "fluor": "DAPI"},
    {"kind": "Dye", "target": "F-actin", "reagent": "Phalloidin-Alexa 594", "dilution": "1:200",
     "fluor": "Alexa 594"},
    {"kind": "Primary antibody", "target": "α-Tubulin", "reagent": "anti-α-Tubulin", "host": "mouse",
     "dilution": "1:500"},
    {"kind": "Secondary antibody", "target": "mouse IgG", "reagent": "anti-mouse Alexa 647",
     "host": "goat", "dilution": "1:1000", "fluor": "Alexa 647"},
    {"kind": "Secondary antibody", "target": "rabbit IgG", "reagent": "anti-rabbit Alexa 488",
     "host": "goat", "dilution": "1:1000", "fluor": "Alexa 488"},
]
ITEM_COLS = [("kind", "Type"), ("target", "Target"), ("reagent", "Reagent / antibody"),
             ("host", "Host"), ("dilution", "Dilution"), ("fluor", "Fluorophore"),
             ("lot", "Lot / Cat. no.")]
SECTION_KEYS = [("overview", "Overview"), ("plates", "Plate layout (tables)"),
                ("picture", "Plate picture (image)"), ("replicates", "Replicates"),
                ("protocol", "Protocol"), ("staining", "Staining"),
                ("slides", "Coverslips → slides"), ("analyses", "Analyses (results, graphs)"),
                ("results", "Observations / results")]
DEFAULT_SECTIONS = {k: k != "picture" for k, _ in SECTION_KEYS}


def _now_iso():
    t = datetime.now()
    return t.replace(minute=t.minute - t.minute % 5, second=0, microsecond=0) \
        .isoformat(timespec="minutes")


def _fmt_when(iso):
    try:
        return datetime.fromisoformat(iso).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return str(iso or "")


def _plate_wells(plan, layer, name):
    """'A1–A3, B1' (with plate names if there are several plates)."""
    parts = []
    for p in plan.plates:
        ws = [w for w, v in p["wells"].items() if v.get(layer) == name and not v.get("x")]
        if ws:
            txt = wells_text(ws)
            parts.append(f"{p['name']}: {txt}" if len(plan.plates) > 1 else txt)
    return "; ".join(parts)


def auto_text(plan, store, auto, wells=None):
    """Text a protocol step gets from the experiment ('primary' -> the primary antibodies
    of the stainings, 'mount' -> the slides …)."""
    if auto in ("samples", "conditions"):
        layer = "s" if auto == "samples" else "c"
        out = [f"{e['name']} ({_plate_wells(plan, layer, e['name'])})"
               for e in plan.entries(layer) if _plate_wells(plan, layer, e["name"])]
        return "; ".join(out)
    if auto in ("primary", "secondary", "dye"):
        kinds = {"primary": ["Primary antibody"], "secondary": ["Secondary antibody"],
                 "dye": ["Dye"]}[auto]
        used = [e for e in plan.stainings if stain_text(e.get("items"), kinds)]
        if len(used) == 1:
            return stain_text(used[0]["items"], kinds)
        return "\n".join(f"{e['name']}: {stain_text(e['items'], kinds)}" for e in used)
    if auto == "mount" and store is not None:
        slides = []
        for c in store.for_experiment(plan.uid):
            s = store.slide(c.get("slide"))
            if s is not None and s not in slides:
                slides.append(s)
        if not slides:
            med = store.settings.get("medium", "")
            return f"Coverslips mounted with {med}" if med else ""
        meds = sorted({s.get("medium") for s in slides if s.get("medium")})
        labs = sorted((s["label"] for s in slides), key=natural_key)
        lab = labs[0] if len(labs) == 1 else f"{labs[0]} – {labs[-1]} ({len(labs)} slides)"
        return f"Mounted with {', '.join(meds) or '…'} on {lab}"
    return ""


# ==========================================================================
# the entry
# ==========================================================================
def _lum(col):
    c = QtGui.QColor(col)
    return 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()


def _cell(color):
    """Inline style for a coloured table cell. eLabFTW (HTMLPurifier) keeps the CSS
    properties background-color / color / font-*, but no bgcolor attribute and no <i>."""
    if not color:
        return ""
    tc = "#111111" if _lum(color) > 150 else "#ffffff"
    return f' style="background-color:{color};color:{tc}"'


TABLE = ('<table border="1" cellpadding="4" cellspacing="0" '
         'style="border-collapse:collapse;border:1px solid #999999">')
TH = '<th style="background-color:#eef1f5;text-align:left">'


def _e(text):
    return html.escape(str(text or "")).replace("\n", "<br>")


def _md(text):
    return str(text or "").replace("|", "\\|").replace("\n", "<br>")


def _md_table(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(_md(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def _slides_rows(plan, store):
    """[(slide, pos, coverslip)] of the experiment, in slide order; and the unmounted."""
    if store is None:
        return [], []
    cs = store.for_experiment(plan.uid)
    mounted = [c for c in cs if store.slide(c.get("slide"))]
    loose = [c for c in cs if not store.slide(c.get("slide"))]
    mounted.sort(key=lambda c: (natural_key(store.slide(c["slide"])["label"]),
                                int(c.get("pos") or 0)))
    return [(store.slide(c["slide"]), int(c["pos"]), c) for c in mounted], loose


def data_img(png, name, width):
    """<img> with the picture inside (for the clipboard / HTML file)."""
    b64 = base64.b64encode(png).decode()
    return f'<p><img src="data:image/png;base64,{b64}" width="{width}" alt="{_e(name)}"></p>'


def entry_parts(plan, store, sections=None, picture_png=None, images=True, img=None):
    """[(key, title, html, markdown)] of the lab notebook entry.
    img(png, name, width) -> html makes the pictures (default: embedded data)."""
    img = img or data_img
    sec = dict(DEFAULT_SECTIONS)
    sec.update(sections or {})
    parts = []
    # ---------------- overview
    if sec.get("overview"):
        rows = [("Experiment", plan.title), ("ID", plan.exp_id), ("Date", plan.date),
                ("Author", plan.author),
                ("Plates", ", ".join(f"{p['name']} ({p['fmt']}-well)" for p in plan.plates
                                     if p["wells"])),
                ("Samples", ", ".join(e["name"] for e in plan.samples)),
                ("Conditions", ", ".join(e["name"] for e in plan.conditions)),
                ("Stainings", ", ".join(e["name"] for e in plan.stainings)),
                ("Aim", plan.aim), ("Notes", plan.notes)]
        rows = [(k, v) for k, v in rows if str(v).strip()]
        if rows:
            h = TABLE + "".join(f"<tr>{TH}{_e(k)}</th><td>{_e(v)}</td></tr>" for k, v in rows) \
                + "</table>"
            md = _md_table(["", ""], rows)
            parts.append(("overview", "Overview", h, md))
    # ---------------- plates
    if sec.get("plates") or sec.get("picture"):
        h, md = "", ""
        from .plate import PLATE_FORMATS
        for p in plan.plates:
            if not p["wells"]:
                continue
            rows_n, cols_n = PLATE_FORMATS[p["fmt"]]
            used = [well_rc(w) for w in p["wells"]]
            if p["fmt"] > 96:       # big plates: only the rows / columns in use
                rr = range(min(r for r, _ in used), max(r for r, _ in used) + 1)
                cc = range(min(c for _, c in used), max(c for _, c in used) + 1)
            else:
                rr, cc = range(rows_n), range(cols_n)
            h += f"<p><b>{_e(p['name'])}</b> ({p['fmt']}-well plate)</p>"
            md += f"\n**{p['name']}** ({p['fmt']}-well plate)\n\n"
            if sec.get("picture") and picture_png and p["uid"] in picture_png:
                h += img(picture_png[p["uid"]], p["name"], 720)
            if sec.get("plates"):
                h += TABLE + "<tr>" + TH + "</th>" + "".join(f'{TH}{c + 1}</th>' for c in cc) + "</tr>"
                mrows = []
                for r in rr:
                    h += f"<tr>{TH}{chr(65 + r)}</th>"
                    mrow = [chr(65 + r)]
                    for c in cc:
                        v = p["wells"].get(well_name(r, c), {})
                        bits = [x for x in (v.get("s"), v.get("c"), v.get("t")) if x]
                        if v.get("x"):
                            h += '<td style="color:#999999">excluded</td>'
                            mrow.append("excluded")
                            continue
                        col = plan.color("s", v["s"]) if v.get("s") else ""
                        txt = ""
                        if v.get("s"):
                            txt += f"<b>{_e(v['s'])}</b>"
                        if v.get("c"):
                            txt += f"<br>{_e(v['c'])}" if txt else _e(v["c"])
                        if v.get("t"):
                            txt += f"<br><em>{_e(v['t'])}</em>" if txt else f"<em>{_e(v['t'])}</em>"
                        h += f"<td{_cell(col)}>{txt or '&nbsp;'}</td>"
                        mrow.append(" / ".join(bits))
                    h += "</tr>"
                    mrows.append(mrow)
                h += "</table>"
                md += _md_table([""] + [str(c + 1) for c in cc], mrows) + "\n"
        if sec.get("plates"):     # legend
            leg_h, leg_md = "", []
            for layer, title in (("s", "Sample"), ("c", "Condition"), ("t", "Staining")):
                for e in plan.entries(layer):
                    ws = _plate_wells(plan, layer, e["name"])
                    if not ws:
                        continue
                    leg_h += f"<tr><td{_cell(e['color'])}>&nbsp;&nbsp;&nbsp;</td><td>{title}" \
                             f"</td><td><b>{_e(e['name'])}</b></td><td>{_e(ws)}</td></tr>"
                    leg_md.append([title, e["name"], ws])
            if leg_h:
                h += "<p></p>" + TABLE + f"<tr>{TH}</th>{TH}Layer</th>{TH}Name</th>{TH}Wells</th>" \
                     "</tr>" + leg_h + "</table>"
                md += "\n" + _md_table(["Layer", "Name", "Wells"], leg_md) + "\n"
        if h:
            parts.append(("plates", "Plate layout", h, md.strip()))
    # ---------------- replicates
    if sec.get("replicates"):
        groups = plan.groups()
        if groups:
            def _wtxt(ws):
                per = {}
                for w in ws:
                    pl, _, wl = w.rpartition(":")
                    per.setdefault(pl, []).append(wl)
                if len(plan.plates) == 1:
                    return wells_text(next(iter(per.values())))
                return "; ".join(f"{pl}: {wells_text(v)}" for pl, v in per.items())
            rows = [(s or "–", c or "–", str(len(ws)), _wtxt(ws))
                    for (s, c), ws in groups.items()]
            h = TABLE + f"<tr>{TH}Sample</th>{TH}Condition</th>{TH}n</th>{TH}Wells</th></tr>" + \
                "".join("<tr>" + "".join(f"<td>{_e(x)}</td>" for x in r) + "</tr>" for r in rows) + \
                "</table>"
            parts.append(("replicates", "Replicates", h,
                          _md_table(["Sample", "Condition", "n", "Wells"], rows)))
    # ---------------- protocol
    if sec.get("protocol") and plan.steps:
        rows = []
        for st in sorted(plan.steps, key=lambda s: s.get("when") or ""):
            w = _fmt_when(st.get("when"))
            rows.append((w[:10], w[11:], st.get("title", ""), st.get("text", ""),
                         st.get("wells", "")))
        has_w = any(r[4] for r in rows)
        head = ["Date", "Time", "Step", "Details"] + (["Wells"] if has_w else [])
        h = TABLE + "<tr>" + "".join(f"{TH}{x}</th>" for x in head) + "</tr>"
        for r in rows:
            cells = list(r[:4]) + ([r[4]] if has_w else [])
            h += "<tr>" + "".join(
                f"<td>{'<b>' + _e(x) + '</b>' if i == 2 else _e(x)}</td>"
                for i, x in enumerate(cells)) + "</tr>"
        h += "</table>"
        parts.append(("protocol", "Protocol", h,
                      _md_table(head, [list(r[:4]) + ([r[4]] if has_w else []) for r in rows])))
    # ---------------- staining
    if sec.get("staining"):
        h, md = "", ""
        for e in plan.stainings:
            items = [i for i in e.get("items") or [] if any(i.get(k) for k, _ in ITEM_COLS[1:])]
            ws = _plate_wells(plan, "t", e["name"])
            if not items and not ws:
                continue
            h += f"<p><b>{_e(e['name'])}</b>" + (f" – wells {_e(ws)}" if ws else "") + "</p>"
            md += f"\n**{e['name']}**" + (f" – wells {ws}" if ws else "") + "\n\n"
            if items:
                cols = [(k, t) for k, t in ITEM_COLS if any(i.get(k) for i in items)]
                h += TABLE + "<tr>" + "".join(f"{TH}{t}</th>" for _, t in cols) + "</tr>"
                for it in items:
                    h += "<tr>" + "".join(
                        (f"<td{_cell(fluor_color(it.get('fluor')))}>" if k == "fluor" and
                         it.get("fluor") else "<td>") + _e(it.get(k, "")) + "</td>"
                        for k, _ in cols) + "</tr>"
                h += "</table>"
                md += _md_table([t for _, t in cols], [[it.get(k, "") for k, _ in cols]
                                                       for it in items]) + "\n"
        if h:
            parts.append(("staining", "Staining", h, md.strip()))
    # ---------------- slides
    if sec.get("slides") and store is not None:
        rows, loose = _slides_rows(plan, store)
        if rows or loose:
            h = ""
            mrows = []
            if rows:
                h += TABLE + "".join(f"{TH}{x}</th>" for x in (
                    "Slide", "Stored", "Pos.", "Coverslip", "Sample", "Condition", "Staining")) \
                    .join(("<tr>", "</tr>"))
                n_of = {}
                for s, _pos, _c in rows:
                    n_of[s["uid"]] = n_of.get(s["uid"], 0) + 1
                done = set()
                for s, pos, c in rows:
                    h += "<tr>"
                    if s["uid"] not in done:
                        done.add(s["uid"])
                        span = f' rowspan="{n_of[s["uid"]]}"' if n_of[s["uid"]] > 1 else ""
                        med = f"<br>{_e(s.get('medium'))}" if s.get("medium") else ""
                        h += f"<td{span}><b>{_e(s['label'])}</b>{med}</td>" \
                             f"<td{span}>{_e(store.where(s))}</td>"
                    h += f"<td>{pos + 1}</td><td>{_e(c.get('label'))}</td>" \
                         f"<td{_cell(c.get('s_color'))}>{_e(c.get('s'))}</td>" \
                         f"<td>{_e(c.get('c'))}</td><td>{_e(c.get('t'))}</td></tr>"
                    mrows.append([s["label"], store.where(s), str(pos + 1), c.get("label", ""),
                                  c.get("s", ""), c.get("c", ""), c.get("t", "")])
                h += "</table>"
            md = _md_table(["Slide", "Stored", "Pos.", "Coverslip", "Sample", "Condition",
                            "Staining"], mrows) if mrows else ""
            if loose:
                txt = "Not mounted yet: " + ", ".join(c.get("label", "") for c in loose)
                h += f"<p><em>{_e(txt)}</em></p>"
                md += f"\n\n*{txt}*"
            parts.append(("slides", "Coverslips → slides", h, md.strip()))
    # ---------------- analyses linked to the entry (counting over time, PLATO …)
    recs = [a for a in getattr(plan, "analyses", []) if a.get("include", True)]
    if sec.get("analyses") and recs:
        h, md = "", ""
        for a in recs:
            h += f"<p><b>{_e(a.get('title', 'Analysis'))}</b>" + \
                (f" – {_e(a.get('created', '')[:16].replace('T', ' '))}" if a.get("created")
                 else "") + "</p>"
            md += f"\n**{a.get('title', 'Analysis')}**\n\n"
            if a.get("text"):
                h += f"<p>{_e(a['text'])}</p>"
                md += a["text"] + "\n\n"
            tab = a.get("summary") or {}
            if tab.get("rows"):
                h += TABLE + "<tr>" + "".join(f"{TH}{_e(x)}</th>" for x in tab["head"]) + \
                    "</tr>" + "".join("<tr>" + "".join(f"<td>{_e(x)}</td>" for x in r) +
                                      "</tr>" for r in tab["rows"]) + "</table>"
                md += _md_table([str(x) for x in tab["head"]],
                                [[str(x) for x in r] for r in tab["rows"]]) + "\n"
            g = a.get("graph")
            if g and images and Path(g).exists():
                h += img(Path(g).read_bytes(), a.get("title") or "graph", 640)
            files = [Path(f).name for f in (a.get("files") or []) if f]
            if a.get("qc"):
                files.insert(0, Path(a["qc"]).name)
            if files:
                h += "<p><em>Files: " + _e(", ".join(files)) + "</em></p>"
                md += "*Files: " + ", ".join(files) + "*\n"
        parts.append(("analyses", "Analyses", h, md.strip()))
    # ---------------- results
    if sec.get("results") and plan.results.strip():
        parts.append(("results", "Observations / results", f"<p>{_e(plan.results)}</p>",
                      plan.results))
    return parts


def entry_html(plan, store, sections=None, picture_png=None, title=True, img=None):
    parts = entry_parts(plan, store, sections, picture_png, img=img)
    out = []
    if title:
        t = " ".join(x for x in (plan.exp_id, plan.title) if x) or "Experiment"
        out.append(f"<h2>{_e(t)}</h2>")
    for _k, head, h, _md_ in parts:
        out.append(f"<h3>{_e(head)}</h3>{h}")
    out.append(f'<p style="color:#888888;font-size:11px"><em>Created with {APP_NAME} '
               f'{APP_VERSION} · {datetime.now().strftime("%Y-%m-%d %H:%M")}</em></p>')
    return "\n".join(out)


def entry_markdown(plan, store, sections=None, title=True):
    parts = entry_parts(plan, store, sections, images=False)
    out = []
    if title:
        out.append("## " + (" ".join(x for x in (plan.exp_id, plan.title) if x) or "Experiment"))
    for _k, head, _h, md in parts:
        out.append(f"### {head}\n\n{md}")
    out.append(f"*Created with {APP_NAME} {APP_VERSION} · "
               f"{datetime.now().strftime('%Y-%m-%d %H:%M')}*")
    return "\n\n".join(out)


def plate_pngs(plan, width=1400):
    from .plate import plate_image
    out = {}
    for p in plan.plates:
        if p["wells"]:
            img = plate_image(plan, p["uid"], width)
            buf = QtCore.QBuffer()
            buf.open(QtCore.QIODevice.WriteOnly)
            img.save(buf, "PNG")
            out[p["uid"]] = bytes(buf.data())
    return out


# ==========================================================================
# Protocol
# ==========================================================================
class TemplatesDialog(QtWidgets.QDialog):
    """Edit the protocol step templates (name, default text, what is filled in)."""
    AUTOS = [("", "–"), ("samples", "samples + wells"), ("conditions", "conditions + wells"),
             ("primary", "primary antibodies"), ("secondary", "secondary antibodies"),
             ("dye", "dyes"), ("mount", "slides / medium")]

    def __init__(self, parent, steps):
        super().__init__(parent)
        self.setWindowTitle("Protocol step templates")
        self.resize(760, 480)
        v = QtWidgets.QVBoxLayout(self)
        lab = QtWidgets.QLabel("One button per template on the Protocol page. <i>Fill in</i> "
                               "adds text from the experiment (e.g. the primary antibodies "
                               "with dilutions from the Staining page).")
        lab.setWordWrap(True)
        lab.setObjectName("hint")
        v.addWidget(lab)
        self.t = QtWidgets.QTableWidget(0, 3)
        self.t.setHorizontalHeaderLabels(["Step", "Default text", "Fill in"])
        self.t.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.t.setColumnWidth(0, 170)
        self.t.setColumnWidth(2, 170)
        v.addWidget(self.t, 1)
        for st in steps:
            self._add(st)
        row = QtWidgets.QHBoxLayout()
        for text, fn in (("+ Step", lambda: self._add({})), ("Remove", self._remove),
                         ("Up", lambda: self._move(-1)), ("Down", lambda: self._move(1))):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok |
                                        QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        row.addWidget(bb)
        v.addLayout(row)

    def _add(self, st, row=None):
        r = self.t.rowCount() if row is None else row
        self.t.insertRow(r)
        self.t.setItem(r, 0, QtWidgets.QTableWidgetItem(st.get("name", "New step")))
        self.t.setItem(r, 1, QtWidgets.QTableWidgetItem(st.get("text", "")))
        cb = QtWidgets.QComboBox()
        for code, text in self.AUTOS:
            cb.addItem(text, code)
        cb.setCurrentIndex(max(0, cb.findData(st.get("auto", ""))))
        self.t.setCellWidget(r, 2, cb)

    def _row(self, r):
        return {"name": (self.t.item(r, 0).text() if self.t.item(r, 0) else "").strip(),
                "text": self.t.item(r, 1).text() if self.t.item(r, 1) else "",
                "auto": self.t.cellWidget(r, 2).currentData() or ""}

    def _remove(self):
        r = self.t.currentRow()
        if r >= 0:
            self.t.removeRow(r)

    def _move(self, d):
        r = self.t.currentRow()
        j = r + d
        if r < 0 or not (0 <= j < self.t.rowCount()):
            return
        a = self._row(r)
        self.t.removeRow(r)
        self._add(a, j)
        self.t.setCurrentCell(j, 0)

    def steps(self):
        return [s for s in (self._row(r) for r in range(self.t.rowCount())) if s["name"]]


class ProtocolPage(QtWidgets.QWidget):
    """What was done when: steps from templates (one click = now), sorted by time."""

    def __init__(self, page):
        super().__init__()
        self.page, self.model, self.store, self.win = page, page.model, page.store, page.win
        self._sync = False
        h = QtWidgets.QHBoxLayout(self)
        h.setContentsMargins(10, 8, 10, 8)
        h.setSpacing(10)
        # templates
        left = QtWidgets.QVBoxLayout()
        lab = QtWidgets.QLabel("<b>Add a step</b>")
        left.addWidget(lab)
        self.tpl_box = QtWidgets.QWidget()
        self.tpl_lay = QtWidgets.QVBoxLayout(self.tpl_box)
        self.tpl_lay.setContentsMargins(0, 0, 0, 0)
        self.tpl_lay.setSpacing(3)
        sc = QtWidgets.QScrollArea()
        sc.setWidget(self.tpl_box)
        sc.setWidgetResizable(True)
        sc.setFrameShape(QtWidgets.QFrame.NoFrame)
        left.addWidget(sc, 1)
        b = QtWidgets.QPushButton("Edit templates…")
        b.clicked.connect(self.edit_templates)
        left.addWidget(b)
        hint = QtWidgets.QLabel("A click adds the step <b>now</b> (time editable). Wells "
                                "selected on the plate are noted with the step.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        left.addWidget(hint)
        lw = QtWidgets.QWidget()
        lw.setLayout(left)
        lw.setFixedWidth(220)
        h.addWidget(lw)
        # timeline + editor
        mid = QtWidgets.QVBoxLayout()
        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["When", "Step", "Details", "Wells"])
        self.table.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.Stretch)
        self.table.setColumnWidth(0, 130)
        self.table.setColumnWidth(1, 170)
        self.table.setColumnWidth(3, 120)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setWordWrap(True)
        self.table.itemSelectionChanged.connect(self._on_row)
        mid.addWidget(self.table, 3)
        ed = QtWidgets.QGroupBox("Selected step")
        g = QtWidgets.QGridLayout(ed)
        self.ed_title = QtWidgets.QLineEdit()
        self.ed_when = QtWidgets.QDateTimeEdit()
        self.ed_when.setDisplayFormat("yyyy-MM-dd  HH:mm")
        self.ed_when.setCalendarPopup(True)
        self.ed_wells = QtWidgets.QLineEdit()
        self.ed_wells.setPlaceholderText("e.g. A1–A3")
        self.ed_text = QtWidgets.QPlainTextEdit()
        self.ed_text.setPlaceholderText("Details: concentrations, times, volumes, lot numbers …")
        self.ed_text.setFixedHeight(90)
        g.addWidget(QtWidgets.QLabel("Step"), 0, 0)
        g.addWidget(self.ed_title, 0, 1)
        g.addWidget(QtWidgets.QLabel("When"), 0, 2)
        g.addWidget(self.ed_when, 0, 3)
        b_now = QtWidgets.QToolButton()
        b_now.setText("Now")
        b_now.setToolTip("Set the time of this step to now")
        b_now.clicked.connect(lambda: self.ed_when.setDateTime(QtCore.QDateTime.currentDateTime()))
        g.addWidget(b_now, 0, 4)
        g.addWidget(QtWidgets.QLabel("Wells"), 0, 5)
        g.addWidget(self.ed_wells, 0, 6)
        g.addWidget(self.ed_text, 1, 0, 1, 7)
        row = QtWidgets.QHBoxLayout()
        for text, fn, tip in (("Fill in from experiment", self._fill_auto,
                               "Adds the text this template takes from the experiment "
                               "(antibodies, conditions, slides …)"),
                              ("Duplicate", self._duplicate, "Copy this step (e.g. the next "
                                                             "day)"),
                              ("Delete step", self._delete, "Remove this step")):
            b = QtWidgets.QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        g.addLayout(row, 2, 0, 1, 7)
        for w in (self.ed_title, self.ed_wells):
            w.editingFinished.connect(self._commit)
        self.ed_when.editingFinished.connect(self._commit)
        self.ed_text.installEventFilter(self)
        self.editor = ed
        mid.addWidget(ed)
        h.addLayout(mid, 1)
        self.build_templates()
        self.refresh()

    def eventFilter(self, obj, ev):
        if obj is self.ed_text and ev.type() == QtCore.QEvent.FocusOut:
            self._commit()
        return False

    def focus_main(self):
        self.table.setFocus()

    def templates(self):
        return self.store.library["steps"] if self.store is not None else []

    def build_templates(self):
        while self.tpl_lay.count():
            it = self.tpl_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for st in self.templates():
            b = QtWidgets.QPushButton(st["name"])
            b.setStyleSheet("text-align: left; padding: 4px 8px;")
            tip = st.get("text", "")
            if st.get("auto"):
                tip += ("\n" if tip else "") + f"+ fills in: {dict(TemplatesDialog.AUTOS)[st['auto']]}"
            b.setToolTip(tip or st["name"])
            b.clicked.connect(lambda _=False, s=st: self.add_step(s))
            self.tpl_lay.addWidget(b)
        self.tpl_lay.addStretch(1)

    def edit_templates(self):
        d = TemplatesDialog(self, self.templates())
        if d.exec() == QtWidgets.QDialog.Accepted and self.store is not None:
            self.store.checkpoint()
            self.store.library["steps"] = d.steps()
            self.store.changed.emit()
            self.build_templates()

    # ---------------------------------------------------------------- steps
    def _sel_wells(self):
        pv = self.page.plateview
        if not pv.sel:
            return ""
        txt = wells_text(pv.sel)
        if len(self.model.plates) > 1:
            txt = f"{self.model.plate_name(pv.uid)}: {txt}"
        return txt

    def add_step(self, tpl, when=None):
        auto = auto_text(self.model, self.store, tpl.get("auto", ""))
        text = "\n".join(x for x in (auto, tpl.get("text", "")) if x)
        st = {"uid": uuid.uuid4().hex[:10], "when": when or _now_iso(),
              "title": tpl.get("name", "Step"), "text": text, "wells": self._sel_wells(),
              "auto": tpl.get("auto", "")}
        self.model.checkpoint()
        self.model.steps.append(st)
        self.model.steps.sort(key=lambda s: s.get("when") or "")
        self.model.changed.emit()
        self.select(st["uid"])
        self.win.status(f"Step '{st['title']}' added ({_fmt_when(st['when'])})", "ok", 3000)
        return st

    def current(self):
        r = self.table.currentRow()
        it = self.table.item(r, 0) if r >= 0 else None
        uid = it.data(ROLE) if it else None
        return next((s for s in self.model.steps if s["uid"] == uid), None)

    def select(self, uid):
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0).data(ROLE) == uid:
                self.table.selectRow(r)
                return

    def refresh(self):
        cur = self.current()
        self._sync = True
        try:
            steps = sorted(self.model.steps, key=lambda s: s.get("when") or "")
            self.table.setRowCount(len(steps))
            last_day = None
            for r, st in enumerate(steps):
                w = _fmt_when(st.get("when"))
                day = w[:10]
                it = QtWidgets.QTableWidgetItem(w if day != last_day else "            " + w[11:])
                it.setToolTip(w)
                last_day = day
                it.setData(ROLE, st["uid"])
                self.table.setItem(r, 0, it)
                t = QtWidgets.QTableWidgetItem(st.get("title", ""))
                f = t.font()
                f.setBold(True)
                t.setFont(f)
                self.table.setItem(r, 1, t)
                self.table.setItem(r, 2, QtWidgets.QTableWidgetItem(
                    st.get("text", "").replace("\n", "  ·  ")))
                self.table.setItem(r, 3, QtWidgets.QTableWidgetItem(st.get("wells", "")))
            if cur is not None:
                self.select(cur["uid"])
            elif steps:
                self.table.selectRow(len(steps) - 1)
        finally:
            self._sync = False
        self._on_row()

    def _on_row(self):
        st = self.current()
        self.editor.setEnabled(st is not None)
        if self._sync and st is None:
            return
        blk = [self.ed_title, self.ed_when, self.ed_wells, self.ed_text]
        for w in blk:
            w.blockSignals(True)
        try:
            if st is None:
                self.ed_title.clear()
                self.ed_wells.clear()
                self.ed_text.clear()
                return
            self.ed_title.setText(st.get("title", ""))
            self.ed_wells.setText(st.get("wells", ""))
            if self.ed_text.toPlainText() != st.get("text", "") or not self.ed_text.hasFocus():
                self.ed_text.setPlainText(st.get("text", ""))
            dt = QtCore.QDateTime.fromString(st.get("when", ""), Qt.ISODate)
            self.ed_when.setDateTime(dt if dt.isValid() else QtCore.QDateTime.currentDateTime())
            self._shown = st["uid"]
        finally:
            for w in blk:
                w.blockSignals(False)

    def _commit(self):
        uid = getattr(self, "_shown", None)
        st = next((s for s in self.model.steps if s["uid"] == uid), None)
        if st is None:
            return
        new = {"title": self.ed_title.text().strip() or st.get("title", ""),
               "wells": self.ed_wells.text().strip(), "text": self.ed_text.toPlainText(),
               "when": self.ed_when.dateTime().toString("yyyy-MM-ddTHH:mm")}
        if all(st.get(k) == v for k, v in new.items()):
            return
        self.model.checkpoint()
        st.update(new)
        self.model.steps.sort(key=lambda s: s.get("when") or "")
        self.model.changed.emit()

    def _fill_auto(self):
        st = self.current()
        if st is None:
            return
        auto = st.get("auto") or next((t.get("auto") for t in self.templates()
                                       if t["name"] == st.get("title")), "")
        txt = auto_text(self.model, self.store, auto)
        if not txt:
            self.win.status("Nothing to fill in for this step (stainings, conditions or "
                            "slides are still empty)", "warn", 5000)
            return
        if txt in st.get("text", ""):
            return
        self.model.checkpoint()
        st["text"] = txt + ("\n" + st["text"] if st.get("text") else "")
        self.model.changed.emit()

    def _duplicate(self):
        st = self.current()
        if st is None:
            return
        new = dict(st, uid=uuid.uuid4().hex[:10], when=_now_iso())
        self.model.checkpoint()
        self.model.steps.append(new)
        self.model.steps.sort(key=lambda s: s.get("when") or "")
        self.model.changed.emit()
        self.select(new["uid"])

    def _delete(self):
        st = self.current()
        if st is None:
            return
        self.model.checkpoint()
        self.model.steps = [s for s in self.model.steps if s["uid"] != st["uid"]]
        self.model.changed.emit()

    def store_changed(self):
        pass


# ==========================================================================
# Staining
# ==========================================================================
class _CompleterDelegate(QtWidgets.QStyledItemDelegate):
    def __init__(self, page):
        super().__init__(page)
        self.page = page

    def createEditor(self, parent, option, index):
        ed = QtWidgets.QLineEdit(parent)
        key = ITEM_COLS[index.column()][0]
        comp = QtWidgets.QCompleter(self.page.known_values(key), ed)
        comp.setCaseSensitivity(Qt.CaseInsensitive)
        comp.setFilterMode(Qt.MatchContains)
        ed.setCompleter(comp)
        return ed


class StainingPage(QtWidgets.QWidget):
    """Staining sets of the experiment (layer 3 of the plate): antibodies / dyes with
    dilution and fluorophore; a library keeps them for the next experiments. With
    library=True it edits the library itself (model = lbmode.LibraryStainings)."""

    def __init__(self, page, model=None, library=False):
        super().__init__()
        self.page, self.store, self.win = page, page.store, page.win
        self.model = model if model is not None else page.model
        self.library = library
        self._sync = False
        h = QtWidgets.QHBoxLayout(self)
        h.setContentsMargins(10, 8, 10, 8)
        h.setSpacing(10)
        left = QtWidgets.QVBoxLayout()
        left.addWidget(QtWidgets.QLabel("<b>Staining library</b>" if library else
                                        "<b>Stainings of this experiment</b>"))
        self.lst = QtWidgets.QListWidget()
        self.lst.setIconSize(QtCore.QSize(16, 16))
        self.lst.currentItemChanged.connect(lambda *_: self._show())
        self.lst.itemDoubleClicked.connect(lambda *_: self.ed_name.setFocus())
        left.addWidget(self.lst, 1)
        g = QtWidgets.QGridLayout()
        b_new = QtWidgets.QPushButton("+ Staining")
        b_new.clicked.connect(lambda *_: self.new_staining())
        b_dup = QtWidgets.QPushButton("Duplicate")
        b_dup.clicked.connect(self.duplicate)
        b_del = QtWidgets.QPushButton("Delete")
        b_del.clicked.connect(self.delete)
        self.b_lib = QtWidgets.QPushButton("From library ▾")
        self.lib_menu = QtWidgets.QMenu(self)
        self.lib_menu.aboutToShow.connect(self._fill_lib_menu)
        self.b_lib.setMenu(self.lib_menu)
        b_save = QtWidgets.QPushButton("Save to library")
        b_save.setToolTip("Keep this staining for later experiments")
        b_save.clicked.connect(self.save_to_library)
        btns = (b_new, b_dup, b_del) if library else (b_new, b_dup, b_del, self.b_lib, b_save)
        for i, b in enumerate(btns):
            g.addWidget(b, i // 2, i % 2)
        if library:
            self.b_lib.hide()
            b_save.hide()
        left.addLayout(g)
        b_assign = QtWidgets.QPushButton("Assign to wells on the plate →")
        b_assign.setObjectName("btn_pdf_side")
        b_assign.setToolTip("Plates page, layer 'Staining': select wells and click the "
                            "staining (or press its number)")
        b_assign.clicked.connect(self.assign_on_plate)
        left.addWidget(b_assign)
        b_assign.setVisible(not library)
        lw = QtWidgets.QWidget()
        lw.setLayout(left)
        lw.setFixedWidth(260)
        h.addWidget(lw)
        right = QtWidgets.QVBoxLayout()
        top = QtWidgets.QHBoxLayout()
        self.ed_name = QtWidgets.QLineEdit()
        self.ed_name.setPlaceholderText("Name of the staining (e.g. 'Tubulin + Actin')")
        self.ed_name.editingFinished.connect(self._rename)
        top.addWidget(self.ed_name, 1)
        self.b_color = QtWidgets.QToolButton()
        self.b_color.setToolTip("Colour of the staining on the plate")
        self.b_color.clicked.connect(self._recolor)
        top.addWidget(self.b_color)
        self.lbl_wells = QtWidgets.QLabel("")
        self.lbl_wells.setObjectName("hint")
        top.addWidget(self.lbl_wells)
        right.addLayout(top)
        self.table = QtWidgets.QTableWidget(0, len(ITEM_COLS))
        self.table.setHorizontalHeaderLabels([t for _, t in ITEM_COLS])
        self.table.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.Stretch)
        for i, w in enumerate((150, 110, 0, 80, 80, 120, 110)):
            if w:
                self.table.setColumnWidth(i, w)
        self.table.verticalHeader().setVisible(False)
        self.table.setItemDelegate(_CompleterDelegate(self))
        self.table.itemChanged.connect(self._item_changed)
        right.addWidget(self.table, 1)
        row = QtWidgets.QHBoxLayout()
        b = QtWidgets.QPushButton("+ Row")
        b.clicked.connect(lambda: self.add_item({"kind": "Primary antibody"}))
        row.addWidget(b)
        b = QtWidgets.QPushButton("Common ▾")
        m = QtWidgets.QMenu(self)
        for it in COMMON_REAGENTS:
            m.addAction(f"{it['reagent']}  ({it['kind'].lower()}, {it.get('dilution', '')})",
                        lambda it=it: self.add_item(dict(it)))
        b.setMenu(m)
        row.addWidget(b)
        b = QtWidgets.QPushButton("Remove row")
        b.clicked.connect(self.remove_item)
        row.addWidget(b)
        for text, d in (("Up", -1), ("Down", 1)):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(lambda _=False, d=d: self.move_item(d))
            row.addWidget(b)
        row.addStretch(1)
        right.addLayout(row)
        hint = QtWidgets.QLabel("Type to fill the cells – reagents you used before are "
                                "suggested. The fluorophore sets the colour of the channel "
                                "(e.g. Alexa 488 → green) on the slides.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        right.addWidget(hint)
        h.addLayout(right, 1)
        self.refresh()

    def focus_main(self):
        self.lst.setFocus()

    def store_changed(self):
        pass

    def current(self):
        it = self.lst.currentItem()
        return self.model.entry("t", it.data(ROLE)) if it else None

    def known_values(self, key):
        vals = set()
        sets = list(self.model.stainings) + (self.store.library["stainings"] if self.store else [])
        for e in sets:
            for it in e.get("items") or []:
                if it.get(key):
                    vals.add(str(it[key]))
        for it in COMMON_REAGENTS:
            if it.get(key):
                vals.add(it[key])
        if key == "kind":
            vals |= set(STAIN_KINDS)
        return sorted(vals, key=str.lower)

    def refresh(self):
        from .plate import _swatch
        cur = self.lst.currentItem().data(ROLE) if self.lst.currentItem() else None
        self._sync = True
        try:
            self.lst.clear()
            counts = self.model.counts("t")
            for e in self.model.stainings:
                n = counts.get(e["name"], 0)
                txt = e["name"] if self.library else \
                    f"{e['name']}   ({n} well{'s' if n != 1 else ''})"
                it = QtWidgets.QListWidgetItem(_swatch(e["color"], square=True), txt)
                it.setData(ROLE, e["name"])
                self.lst.addItem(it)
                if e["name"] == cur:
                    self.lst.setCurrentItem(it)
            if self.lst.currentItem() is None and self.lst.count():
                self.lst.setCurrentRow(0)
        finally:
            self._sync = False
        self._show()

    def _show(self):
        e = self.current()
        self._sync = True
        try:
            on = e is not None
            for w in (self.ed_name, self.b_color, self.table):
                w.setEnabled(on)
            self.table.setRowCount(0)
            if not on:
                self.ed_name.clear()
                self.lbl_wells.setText("")
                return
            if not self.ed_name.hasFocus():
                self.ed_name.setText(e["name"])
            pm = QtGui.QPixmap(18, 18)
            pm.fill(QtGui.QColor(e["color"]))
            self.b_color.setIcon(QtGui.QIcon(pm))
            ws = _plate_wells(self.model, "t", e["name"])
            self.lbl_wells.setText("" if self.library else f"wells: {ws}" if ws else
                                   "not on the plate yet")
            for it in e.get("items") or []:
                r = self.table.rowCount()
                self.table.insertRow(r)
                for c, (k, _t) in enumerate(ITEM_COLS):
                    cell = QtWidgets.QTableWidgetItem(str(it.get(k, "")))
                    if k == "fluor" and it.get("fluor"):
                        cell.setBackground(QtGui.QColor(fluor_color(it["fluor"])))
                        cell.setForeground(QtGui.QColor(20, 20, 20))
                    self.table.setItem(r, c, cell)
        finally:
            self._sync = False

    def _item_changed(self, cell):
        e = self.current()
        if self._sync or e is None:
            return
        r, c = cell.row(), cell.column()
        items = e.setdefault("items", [])
        if r >= len(items):
            return
        key = ITEM_COLS[c][0]
        val = cell.text().strip()
        if items[r].get(key, "") == val:
            return
        self.model.checkpoint()
        items[r][key] = val
        self.model.changed.emit()

    def add_item(self, it):
        e = self.current()
        if e is None:
            e = self.new_staining()
            if e is None:
                return
        self.model.checkpoint()
        e.setdefault("items", []).append({k: it.get(k, "") for k, _ in ITEM_COLS})
        self.model.changed.emit()
        r = len(e["items"]) - 1
        self.table.setCurrentCell(r, 1)

    def remove_item(self):
        e = self.current()
        r = self.table.currentRow()
        if e is None or not (0 <= r < len(e.get("items", []))):
            return
        self.model.checkpoint()
        e["items"].pop(r)
        self.model.changed.emit()

    def move_item(self, d):
        e = self.current()
        r = self.table.currentRow()
        if e is None or not (0 <= r < len(e.get("items", []))):
            return
        j = r + d
        if not (0 <= j < len(e["items"])):
            return
        self.model.checkpoint()
        e["items"].insert(j, e["items"].pop(r))
        self.model.changed.emit()
        self.table.setCurrentCell(j, self.table.currentColumn())

    def _select(self, name):
        for i in range(self.lst.count()):
            if self.lst.item(i).data(ROLE) == name:
                self.lst.setCurrentRow(i)
                return

    def new_staining(self, name=None, items=None, color=None):
        if name is None:
            n = len(self.model.stainings) + 1
            name = f"Staining {n}"
            while self.model.entry("t", name):
                n += 1
                name = f"Staining {n}"
        self.model.checkpoint()
        e = self.model.ensure("t", name, color)
        if items:
            e["items"] = [dict(i) for i in items]
        self.model.changed.emit()
        self._select(name)
        self.ed_name.setFocus()
        self.ed_name.selectAll()
        return e

    def duplicate(self):
        e = self.current()
        if e is not None:
            self.new_staining(e["name"] + " (copy)", e.get("items"))

    def delete(self):
        e = self.current()
        if e is None:
            return
        n = self.model.counts("t").get(e["name"], 0)
        if n and QtWidgets.QMessageBox.question(
                self, "Delete staining", f"'{e['name']}' is set on {n} wells. Delete it "
                "(also from the wells)?") != QtWidgets.QMessageBox.Yes:
            return
        self.model.checkpoint()
        self.model.delete_entry("t", e["name"])

    def _rename(self):
        e = self.current()
        new = self.ed_name.text().strip()
        if e is None or not new or new == e["name"] or self._sync:
            return
        if self.model.entry("t", new):
            self.win.status(f"A staining '{new}' exists already", "warn", 4000)
            self.ed_name.setText(e["name"])
            return
        self.model.checkpoint()
        self.model.rename("t", e["name"], new)
        self._select(new)

    def _recolor(self):
        e = self.current()
        if e is None:
            return
        col = QtWidgets.QColorDialog.getColor(QtGui.QColor(e["color"]), self, "Colour")
        if col.isValid():
            self.model.checkpoint()
            self.model.recolor("t", e["name"], col.name())

    def _fill_lib_menu(self):
        m = self.lib_menu
        m.clear()
        lib = self.store.library["stainings"] if self.store else []
        if not lib:
            a = m.addAction("(empty – 'Save to library' keeps a staining)")
            a.setEnabled(False)
            return
        for e in lib:
            m.addAction(f"{e['name']}  –  {stain_text(e.get('items'))[:70]}",
                        lambda e=e: self.from_library(e))

    def from_library(self, e):
        name = e["name"]
        if self.model.entry("t", name):
            self._select(name)
            self.win.status(f"'{name}' is already in this experiment", "info", 4000)
            return
        self.new_staining(name, e.get("items"), e.get("color"))

    def save_to_library(self):
        e = self.current()
        if e is None or self.store is None:
            return
        self.store.checkpoint()
        lib = self.store.library["stainings"]
        old = next((x for x in lib if x["name"] == e["name"]), None)
        data = {"name": e["name"], "color": e["color"],
                "items": [dict(i) for i in e.get("items") or []]}
        if old is not None:
            old.update(data)
        else:
            lib.append(data)
        self.store.changed.emit()
        self.win.status(f"'{e['name']}' saved in the library", "ok", 4000)

    def assign_on_plate(self):
        e = self.current()
        self.page.set_section("plates")
        self.page.set_layer("t")
        if e is not None:
            for i in range(self.page.lst.count()):
                if self.page.lst.item(i).data(ROLE) == e["name"]:
                    self.page.lst.setCurrentRow(i)
        self.page.plateview.setFocus()


# ==========================================================================
# Lab notebook
# ==========================================================================
class NotebookPage(QtWidgets.QWidget):
    """The entry of this experiment: aim, results and everything DOMA knows (plate,
    protocol, staining, slides) - copied with one click for eLabFTW."""

    def __init__(self, page):
        super().__init__()
        self.page, self.model, self.store, self.win = page, page.model, page.store, page.win
        self._timer = QtCore.QTimer(self, singleShot=True, interval=350)
        self._timer.timeout.connect(self._render)
        h = QtWidgets.QHBoxLayout(self)
        h.setContentsMargins(10, 8, 10, 8)
        h.setSpacing(10)
        left = QtWidgets.QVBoxLayout()
        self.texts = {}
        for key, title, ph, hgt in (
                ("aim", "Aim", "What is the question of this experiment?", 70),
                ("results", "Observations / results", "What did you see? (can be added "
                 "later – the entry can be copied again)", 110),
                ("notes", "Notes", "Anything else (also printed on the plate PDF)", 60)):
            left.addWidget(QtWidgets.QLabel(f"<b>{title}</b>"))
            ed = QtWidgets.QPlainTextEdit()
            ed.setPlaceholderText(ph)
            ed.setFixedHeight(hgt)
            ed.textChanged.connect(lambda k=key: self._text_changed(k))
            left.addWidget(ed)
            self.texts[key] = ed
        left.addWidget(QtWidgets.QLabel("<b>Include</b>"))
        st = QtCore.QSettings()
        self.checks = {}
        grid = QtWidgets.QGridLayout()
        for i, (k, t) in enumerate(SECTION_KEYS):
            cb = QtWidgets.QCheckBox(t)
            val = st.value(f"notebook/{k}", DEFAULT_SECTIONS[k])
            cb.setChecked(str(val).lower() in ("true", "1"))
            cb.toggled.connect(lambda on, k=k: (QtCore.QSettings().setValue(f"notebook/{k}", on),
                                                self.schedule()))
            grid.addWidget(cb, i // 2, i % 2)
            self.checks[k] = cb
        left.addLayout(grid)
        self.b_copy = QtWidgets.QPushButton("  Copy for eLabFTW")
        from .icons import icon
        self.b_copy.setIcon(icon("notebook", 18))
        self.b_copy.setObjectName("btn_pdf_side")
        self.b_copy.setMinimumHeight(34)
        self.b_copy.setToolTip("Copies the entry with tables and colours. In eLabFTW: click "
                               "into the main text of the experiment and press Ctrl+V")
        self.b_copy.clicked.connect(self.copy_entry)
        left.addWidget(self.b_copy)
        self.b_send = QtWidgets.QPushButton("  Send to eLabFTW")
        self.b_send.setIcon(icon("refresh", 18))
        self.b_send.setMinimumHeight(30)
        self.b_send.setToolTip("Creates the experiment in eLabFTW, or updates it: only the DOMA "
                               "part of its text is replaced, pictures and result files are "
                               "uploaded  (Ctrl+Shift+U; set up once with your API key)")
        self.b_send.clicked.connect(lambda: self.page._send_elab())
        left.addWidget(self.b_send)
        g = QtWidgets.QGridLayout()
        for i, (text, fn, tip) in enumerate((
                ("Copy title", self.copy_title, "ID + title for eLabFTW's title field"),
                ("Copy as Markdown", self.copy_markdown, "For eLabFTW's Markdown editor or "
                                                         "other lab books"),
                ("Save as HTML…", self.save_html, "The entry as a web page (with the plate "
                                                  "pictures) – can be attached in eLabFTW"),
                ("Copy plate picture", lambda: self.page.copy_picture(),
                 "The current plate as a picture (paste it into eLabFTW with Ctrl+V)"))):
            b = QtWidgets.QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            g.addWidget(b, i // 2, i % 2)
        left.addLayout(g)
        hint = QtWidgets.QLabel("<b>Send to eLabFTW</b> creates and updates the experiment "
                                "directly (needs your API key once). Or by hand: in eLabFTW "
                                "<i>Create → Experiment</i>, paste the title, click into the "
                                "main text and press <b>Ctrl+V</b>.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        left.addWidget(hint)
        left.addStretch(1)
        lw = QtWidgets.QWidget()
        lw.setLayout(left)
        sc = QtWidgets.QScrollArea()
        sc.setWidget(lw)
        sc.setWidgetResizable(True)
        sc.setFrameShape(QtWidgets.QFrame.NoFrame)
        sc.setFixedWidth(380)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        h.addWidget(sc)
        self.preview = QtWidgets.QTextBrowser()
        self.preview.setOpenExternalLinks(False)
        self.preview.setStyleSheet("QTextBrowser { background: #ffffff; color: #1d1f23; "
                                   "border: 1px solid #3a3d45; border-radius: 6px; "
                                   "padding: 10px; }")
        h.addWidget(self.preview, 1)
        self.refresh()

    def focus_main(self):
        self.texts["aim"].setFocus()

    def sections(self):
        return {k: cb.isChecked() for k, cb in self.checks.items()}

    def _text_changed(self, key):
        val = self.texts[key].toPlainText()
        if getattr(self.model, key) != val:
            setattr(self.model, key, val)
            self.page.sigChanged.emit()         # autosave, no full refresh while typing
            self.schedule()

    def refresh(self):
        for key, ed in self.texts.items():
            val = getattr(self.model, key)
            if ed.toPlainText() != val and not ed.hasFocus():
                ed.blockSignals(True)
                ed.setPlainText(val)
                ed.blockSignals(False)
        self.schedule()

    def store_changed(self):
        self.schedule()

    def schedule(self):
        self._timer.start()

    def _render(self):
        if not self.isVisible():
            return
        sec = self.sections()
        pics = plate_pngs(self.model, 1100) if sec.get("picture") else None
        sb = self.preview.verticalScrollBar().value()
        self.preview.setHtml(entry_html(self.model, self.store, sec, pics, title=True))
        self.preview.verticalScrollBar().setValue(sb)

    def showEvent(self, ev):
        super().showEvent(ev)
        self.schedule()

    # ---------------------------------------------------------------- output
    def title_text(self):
        return " ".join(x for x in (self.model.exp_id, self.model.title) if x) or "Experiment"

    def copy_entry(self):
        sec = self.sections()
        pics = plate_pngs(self.model) if sec.get("picture") else None
        h = entry_html(self.model, self.store, sec, pics, title=False)
        md = entry_markdown(self.model, self.store, sec, title=False)
        mime = QtCore.QMimeData()
        mime.setHtml(h)
        mime.setText(md)
        QtWidgets.QApplication.clipboard().setMimeData(mime)
        self.win.status("Lab notebook entry copied – in eLabFTW click into the text and press "
                        "Ctrl+V (title: 'Copy title')", "ok", 8000)
        return h

    def copy_title(self):
        QtWidgets.QApplication.clipboard().setText(self.title_text())
        self.win.status(f"Title copied: {self.title_text()}", "ok", 4000)

    def copy_markdown(self):
        md = entry_markdown(self.model, self.store, self.sections(), title=False)
        QtWidgets.QApplication.clipboard().setText(md)
        self.win.status("Entry copied as Markdown", "ok", 4000)
        return md

    def save_html(self, path=None):
        if path is None:
            from pathlib import Path
            base = Path(str(self.win.out_dir or Path.home()))
            name = "".join(ch if ch.isalnum() or ch in "-_ " else "_" for ch in
                           self.title_text()).strip()[:60] or "lab_notebook_entry"
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self, "Save lab notebook entry", str(base / f"{name}.html"), "HTML (*.html)")
            if not path:
                return None
        sec = dict(self.sections(), picture=True)
        body = entry_html(self.model, self.store, sec, plate_pngs(self.model), title=True)
        doc = ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>"
               f"{html.escape(self.title_text())}</title><style>body{{font-family:"
               "Segoe UI,Arial,sans-serif;max-width:1100px;margin:24px auto;color:#1d1f23}"
               "td,th{font-size:13px;vertical-align:top}</style></head><body>"
               f"{body}</body></html>")
        with open(path, "w", encoding="utf-8") as f:
            f.write(doc)
        self.win.status(f"Entry saved: {path}", "ok", 6000)
        return path


# ==========================================================================
# Results (analyses linked to the entry)
# ==========================================================================
def add_analysis(plan, rec):
    """Adds (or replaces, same uid) a result record to the open entry."""
    rec = dict(rec)
    rec.setdefault("uid", uuid.uuid4().hex[:10])
    rec.setdefault("created", datetime.now().isoformat(timespec="minutes"))
    rec.setdefault("include", True)
    plan.checkpoint()
    plan.analyses = [a for a in plan.analyses if a.get("uid") != rec["uid"]] + [rec]
    plan.changed.emit()
    return rec["uid"]


class ResultsPage(QtWidgets.QWidget):
    """Results linked to this entry: counting over time, PLATO … with table, graph and QC
    report. They are part of the notebook entry (and of the eLabFTW upload)."""

    KIND_ICONS = {"counting": "analyze", "plato": "table"}

    def __init__(self, page):
        super().__init__()
        self.page, self.model, self.store, self.win = page, page.model, page.store, page.win
        self._sync = False
        h = QtWidgets.QHBoxLayout(self)
        h.setContentsMargins(10, 8, 10, 8)
        h.setSpacing(10)
        left = QtWidgets.QVBoxLayout()
        left.addWidget(QtWidgets.QLabel("<b>Results of this entry</b>"))
        self.lst = QtWidgets.QListWidget()
        self.lst.setIconSize(QtCore.QSize(18, 18))
        self.lst.currentRowChanged.connect(lambda *_: self._show())
        left.addWidget(self.lst, 1)
        g = QtWidgets.QGridLayout()
        self.b_qc = QtWidgets.QPushButton("QC report")
        self.b_qc.setToolTip("Opens the QC report (PDF with the counted objects of every "
                             "image)")
        self.b_qc.clicked.connect(self.open_qc)
        self.b_view = QtWidgets.QPushButton("Look at the masks")
        self.b_view.setToolTip("Browse the images with the counted objects (alive / dead)")
        self.b_view.clicked.connect(self.open_viewer)
        b_dir = QtWidgets.QPushButton("Open folder")
        b_dir.clicked.connect(self.open_folder)
        b_rm = QtWidgets.QPushButton("Remove")
        b_rm.setToolTip("Removes the result from this entry (the files stay)")
        b_rm.clicked.connect(self.remove)
        for i, b in enumerate((self.b_qc, self.b_view, b_dir, b_rm)):
            g.addWidget(b, i // 2, i % 2)
        left.addLayout(g)
        self.hint = QtWidgets.QLabel(
            "Results appear here when an analysis runs while this entry is open: "
            "<b>Analyze › Counting over time</b> or <b>Tools › PLATO</b> (IN Cell plates). "
            "Their result windows also have <i>Add to lab book</i>.")
        self.hint.setWordWrap(True)
        self.hint.setObjectName("hint")
        left.addWidget(self.hint)
        lw = QtWidgets.QWidget()
        lw.setLayout(left)
        lw.setFixedWidth(280)
        h.addWidget(lw)
        right = QtWidgets.QVBoxLayout()
        top = QtWidgets.QHBoxLayout()
        self.ed_title = QtWidgets.QLineEdit()
        self.ed_title.editingFinished.connect(self._commit)
        top.addWidget(self.ed_title, 1)
        self.ck_inc = QtWidgets.QCheckBox("In the notebook entry")
        self.ck_inc.toggled.connect(lambda *_: self._commit())
        top.addWidget(self.ck_inc)
        right.addLayout(top)
        self.ed_text = QtWidgets.QPlainTextEdit()
        self.ed_text.setPlaceholderText("Description / settings / interpretation")
        self.ed_text.setFixedHeight(70)
        self.ed_text.installEventFilter(self)
        right.addWidget(self.ed_text)
        split = QtWidgets.QSplitter(Qt.Vertical)
        self.table = QtWidgets.QTableWidget(0, 0)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        split.addWidget(self.table)
        self.graph = QtWidgets.QLabel()
        self.graph.setAlignment(Qt.AlignCenter)
        self.graph.setMinimumHeight(160)
        self.graph.setStyleSheet("background: #ffffff; border-radius: 6px;")
        split.addWidget(self.graph)
        right.addWidget(split, 1)
        self.lbl_files = QtWidgets.QLabel("")
        self.lbl_files.setObjectName("hint")
        self.lbl_files.setWordWrap(True)
        right.addWidget(self.lbl_files)
        self.detail = QtWidgets.QWidget()
        self.detail.setLayout(right)
        h.addWidget(self.detail, 1)
        self.refresh()

    def eventFilter(self, obj, ev):
        if obj is self.ed_text and ev.type() == QtCore.QEvent.FocusOut:
            self._commit()
        return False

    def focus_main(self):
        self.lst.setFocus()

    def store_changed(self):
        pass

    def select(self, uid):
        for i, a in enumerate(self.model.analyses):
            if a.get("uid") == uid:
                self.lst.setCurrentRow(i)
                return

    def current(self):
        i = self.lst.currentRow()
        recs = self.model.analyses
        return recs[i] if 0 <= i < len(recs) else None

    def refresh(self):
        from .icons import icon
        cur = self.current()
        self._sync = True
        try:
            self.lst.clear()
            for a in self.model.analyses:
                when = str(a.get("created", ""))[:16].replace("T", " ")
                it = QtWidgets.QListWidgetItem(icon(self.KIND_ICONS.get(a.get("kind"), "table"),
                                                    18), f"{a.get('title', 'Analysis')}\n{when}")
                self.lst.addItem(it)
            if self.model.analyses:
                i = self.model.analyses.index(cur) if cur in self.model.analyses else \
                    len(self.model.analyses) - 1
                self.lst.setCurrentRow(i)
        finally:
            self._sync = False
        self.hint.setVisible(not self.model.analyses)
        self._show()

    def _show(self):
        a = self.current()
        self.detail.setEnabled(a is not None)
        kind = (a or {}).get("kind")
        self.b_qc.setEnabled(bool(a and a.get("qc")))
        self.b_view.setText("Open in PLATO" if kind == "plato" else "Look at the masks")
        self.b_view.setToolTip("Opens PLATO with the project of this result" if kind == "plato"
                               else "Browse the images with the counted objects (alive / dead)")
        self.b_view.setEnabled(kind == "counting" or (kind == "plato" and bool(a.get("project"))))
        self._sync = True
        try:
            if a is None:
                self.ed_title.clear()
                self.ed_text.clear()
                self.table.setRowCount(0)
                self.table.setColumnCount(0)
                self.graph.clear()
                self.lbl_files.clear()
                return
            self.ed_title.setText(a.get("title", ""))
            self.ck_inc.setChecked(bool(a.get("include", True)))
            if not self.ed_text.hasFocus():
                self.ed_text.setPlainText(a.get("text", ""))
            tab = a.get("summary") or {}
            head, rows = tab.get("head") or [], tab.get("rows") or []
            self.table.setColumnCount(len(head))
            self.table.setHorizontalHeaderLabels([str(x) for x in head])
            self.table.setRowCount(len(rows))
            for r, row in enumerate(rows):
                for c, v in enumerate(row):
                    self.table.setItem(r, c, QtWidgets.QTableWidgetItem(str(v)))
            self.table.resizeColumnsToContents()
            g = a.get("graph")
            if g and Path(g).exists():
                pm = QtGui.QPixmap(g)
                self.graph.setPixmap(pm.scaled(max(200, self.graph.width() - 10),
                                               max(150, self.graph.height() - 10),
                                               Qt.KeepAspectRatio, Qt.SmoothTransformation))
            else:
                self.graph.setText("(no graph)")
            files = ([a["qc"]] if a.get("qc") else []) + list(a.get("files") or [])
            self.lbl_files.setText("<br>".join(html.escape(str(f)) for f in files))
        finally:
            self._sync = False

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self.current() is not None and self.current().get("graph"):
            QtCore.QTimer.singleShot(0, self._show)

    def _commit(self):
        a = self.current()
        if a is None or self._sync:
            return
        new = {"title": self.ed_title.text().strip() or a.get("title", ""),
               "text": self.ed_text.toPlainText(), "include": self.ck_inc.isChecked()}
        if all(a.get(k) == v for k, v in new.items()):
            return
        self.model.checkpoint()
        a.update(new)
        self.model.changed.emit()

    def remove(self):
        a = self.current()
        if a is None:
            return
        self.model.checkpoint()
        self.model.analyses = [x for x in self.model.analyses if x is not a]
        self.model.changed.emit()

    def open_qc(self):
        a = self.current()
        if a and a.get("qc"):
            from .sysutil import open_path
            open_path(a["qc"])

    def open_folder(self):
        a = self.current()
        if not a:
            return
        f = a.get("qc") or (a.get("files") or [None])[0] or a.get("graph")
        if f:
            from .sysutil import reveal
            reveal(f)

    def open_viewer(self):
        a = self.current()
        if a and a.get("kind") == "counting":
            from .counting import open_qc_viewer
            open_qc_viewer(self.win, a)
        elif a and a.get("kind") == "plato" and a.get("project"):
            from .platolink import open_plato
            open_plato(self.win, [a["project"]])
