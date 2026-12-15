"""PDF report of the classification (scoring): every image as it is shown in the Classify
mode, with its label (score) and comment, grouped by sample or category, plus the summary
per sample on the first page."""

import textwrap
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Qt, Signal

from .core import ReaderPool, block_mean, load_source, safe_name

MAX_PX = 640                    # images are reduced to this size (enough for ~2 in at 300 dpi)
PAGE = {"portrait": (8.27, 11.69), "landscape": (11.69, 8.27)}
MARGIN = 0.45
EXCL_COLOR = "#c9b26a"


class Cancelled(Exception):
    pass


# --------------------------------------------------------------------------- data
def load_card(reader, path, p, opts, zr=None, seen=None):
    """Panels of one image (rendered like the Classify view) -> list of (title, RGB).
    zr: projection range [z0, z1] (0-based) set in Classify, None = all planes.
    seen: how the image looked when it was labeled (display ranges, projection or plane,
    Z plane) - with contrast 'seen' the image is shown exactly like that."""
    from .classify import auto_range, render_panels
    info = reader.series(p)
    nz = info.n_z
    chans, shown, merge = opts["chans"], opts["shown"], opts["merge"]
    mode = opts.get("contrast", "seen")
    use_seen = mode == "seen" and isinstance(seen, dict)
    if use_seen and seen.get("zr"):
        zr = seen["zr"]
    mip_on = bool(seen.get("mip", opts["mip"])) if use_seen else opts["mip"]
    pflags = seen.get("plane") if use_seen else None

    def is_plane(c):
        flag = pflags[c] if (pflags and c < len(pflags)) else chans[c].get("plane")
        return bool(flag) or not mip_on or nz <= 1

    plane_ch = [c for c in shown if is_plane(c)]
    proj_ch = [c for c in shown if c not in plane_ch]
    zmid = nz // 2
    if use_seen and seen.get("z") is not None:
        zmid = int(np.clip(int(seen["z"]), 0, max(nz - 1, 0)))
    t = int(seen.get("t", 0)) if use_seen else 0
    t = int(np.clip(t, 0, max(1, int(getattr(info, "n_t", 1) or 1)) - 1))
    plane = reader.get_plane(p, zmid, t) if plane_ch else None
    z0, z1 = 0, nz - 1
    if zr and nz > 1:
        z0 = int(np.clip(zr[0], 0, nz - 1))
        z1 = int(np.clip(zr[1], z0, nz - 1))
    mip = load_source(reader, p, "mip", 0, z0, z1, t=t) if proj_ch else None
    f = int(np.ceil(max(info.h, info.w) / MAX_PX)) if max(info.h, info.w) > MAX_PX else 1
    srcs = {}
    if plane is not None:
        red = block_mean(np.asarray(plane), f)
        for c in plane_ch:
            srcs[c] = red[c]
    if mip is not None:
        red = block_mean(np.asarray(mip), f)
        for c in proj_ch:
            srcs[c] = red[c]
    rng = {}
    seen_rng = (seen.get("rng") or {}) if use_seen else {}
    skip = opts.get("auto_skip") or []
    for c in shown:
        fixed = opts["rng"].get(c)
        if str(c) in seen_rng:                      # exactly the range seen when labeling
            rng[c] = list(seen_rng[str(c)])
        elif mode == "auto":
            rng[c] = auto_range(srcs[c], c in plane_ch)
        elif mode == "fixed" and fixed:
            rng[c] = fixed
        elif fixed and (c < len(skip) and skip[c] or not opts.get("cls_auto", True)):
            rng[c] = fixed                          # set by hand / no auto contrast in Classify
        else:
            rng[c] = auto_range(srcs[c], c in plane_ch)    # what Classify's auto gave
    view = seen.get("view", opts.get("view", "color")) if use_seen else opts.get("view", "color")
    imgs = render_panels(srcs, shown, merge, chans, rng, view)
    names = opts["names"]
    titles = []
    for c in shown:
        mp = "max projection" if (z0, z1) == (0, nz - 1) else f"MIP Z {z0 + 1}\u2013{z1 + 1}/{nz}"
        what = "" if nz <= 1 else (f"Z {zmid + 1}/{nz}" if c in plane_ch else mp)
        titles.append(names[c] + (f" · {what}" if what else ""))
    if merge:
        titles.append(opts.get("merge_title") or "Merge")
    panels = list(zip(titles, imgs))
    if opts.get("merge_only") and merge:
        panels = panels[-1:]
    return panels


# --------------------------------------------------------------------------- layout
def _label_style(label, cats, colors):
    if not label:
        return "not labeled", "#d0d3d8"
    if label == "Excluded":
        return label, EXCL_COLOR
    if label in cats:
        return label, colors[cats.index(label) % len(colors)]
    first = label.split(" + ")[0]           # several categories: colour of the first one
    if first in cats:
        return label, colors[cats.index(first) % len(colors)]
    return label, "#d0d3d8"


def build_report(out_pdf, cards, groups, summary, meta, opts, progress=None, cancel=None):
    """cards: [{"key", "sample", "file", "series", "label", "comment", "panels"}] (panels may
    be None if loading failed); groups: [(title, subtitle, [card indices])];
    summary: (columns, rows); meta: {"title", "cats", "colors", "version", "project"}."""
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.figure import Figure
    from matplotlib.lines import Line2D
    from matplotlib.patches import FancyBboxPatch

    W, H = PAGE["landscape" if opts.get("landscape") else "portrait"]
    usable_w = W - 2 * MARGIN
    top = H - MARGIN - 0.42                    # below the page header
    bottom = MARGIN + 0.25                     # above the footer
    cats, colors = meta["cats"], meta["colors"]
    n_pan = max([len(c["panels"]) for c in cards if c.get("panels")] + [1])
    gap = 0.22
    target = 1.6                                # wanted edge length of an image (inch)
    n_cols = max(1, int((usable_w + gap) // (n_pan * (target + 0.04) + gap)))
    cw = (usable_w - (n_cols - 1) * gap) / n_cols
    side = min((cw - (n_pan - 1) * 0.04) / n_pan, 2.2)
    chars = max(20, int(cw * 72 / (7.0 * 0.5)))

    def card_h(c):
        lines = textwrap.wrap(c.get("comment") or "", chars) if c.get("comment") else []
        return 0.22 + 0.13 + side + (0.08 + 0.13 * len(lines) if lines else 0) + 0.2, lines

    pages = []                                  # finished page figures
    state = {"fig": None, "y": top, "page": 0}

    def fx(x):
        return x / W

    def fy(y):
        return y / H

    def new_page():
        if state["fig"] is not None:
            pages.append(state["fig"])
        fig = Figure(figsize=(W, H))
        state["fig"], state["y"] = fig, top
        state["page"] += 1
        fig.text(fx(MARGIN), fy(H - MARGIN), meta["title"], fontsize=12, fontweight="bold",
                 va="top", ha="left")
        fig.text(fx(W - MARGIN), fy(H - MARGIN), datetime.now().strftime("%d.%m.%Y"),
                 fontsize=7, va="top", ha="right", color="0.4")
        fig.add_artist(Line2D([fx(MARGIN), fx(W - MARGIN)], [fy(H - MARGIN - 0.3)] * 2,
                              transform=fig.transFigure, lw=0.6, color="0.6"))
        return fig

    def need(h):
        if state["fig"] is None or state["y"] - h < bottom:
            new_page()

    def badge(fig, x_right, y_top, text, color):
        t = fig.text(fx(x_right - 0.06), fy(y_top - 0.11), text, fontsize=7.5, fontweight="bold",
                     ha="right", va="center", color="black",
                     bbox=dict(boxstyle="round,pad=0.28", fc=color, ec="none"))
        return t

    # ---- summary page part
    new_page()
    fig = state["fig"]
    y = state["y"]
    info = (f"{meta.get('project', '')}  ·  categories: {', '.join(cats)}  ·  "
            f"{len(cards)} image{'s' if len(cards) != 1 else ''} in this report  ·  "
            + ("several categories per image (% can add up to more than 100)  ·  "
               if meta.get("multi") else "") +
            f"DOMA {meta.get('version', '')}")
    fig.text(fx(MARGIN), fy(y), info, fontsize=7, va="top", color="0.35")
    y -= 0.3
    cols, rows = summary
    tot = next((r for r in rows if r and r[0] == "All images"), None)
    rows = [r for r in rows if r is not tot]
    if tot is None and len(rows) == 1:
        tot = rows[0]
    if tot is not None:                 # all images together, above the table
        n_c = len(cats)
        n_img = tot[1]
        fig.text(fx(MARGIN), fy(y), "All images", fontsize=9, fontweight="bold", va="top")
        y -= 0.25
        parts = [f"N = {n_img}"] + [
            f"{c}: {tot[2 + k]}" + (f"  ({tot[2 + n_c + k]} %)" if tot[2 + n_c + k] != "" else "")
            for k, c in enumerate(cats)] + [f"excluded: {tot[2 + 2 * n_c]}",
                                             f"not labeled: {tot[3 + 2 * n_c]}"]
        for k, txt in enumerate(parts):
            col = colors[cats.index(cats[k - 1]) % len(colors)] if 1 <= k <= n_c else "0.15"
            fig.text(fx(MARGIN + 0.1), fy(y), txt, fontsize=8.5, va="top",
                     color=col if isinstance(col, str) and col.startswith("#") else "0.15",
                     fontweight="bold" if 1 <= k <= n_c else "normal")
            y -= 0.19
        y -= 0.15
    singles = bool(rows) and all(str(r[1]).isdigit() and int(r[1]) <= 1 for r in rows)
    if tot is not None and singles and len(rows) > 1 and not meta.get("folders"):
        fig.text(fx(MARGIN), fy(y), "Every sample has a single image, so the table per sample "
                 "is left out. To get one row per condition, choose 'Samples: One per image "
                 "folder' in the Classify options (or set samples in 'Samples & conditions').",
                 fontsize=7, va="top", color="0.35", wrap=True)
        y -= 0.35
    tables = []
    if meta.get("folders"):
        tables.append(("Summary per folder",) + tuple(meta["folders"]))
    if not (tot is not None and singles and len(rows) > 1) and \
            (len(rows) > 1 or (rows and tot is not rows[0])):
        tables.append(("Summary per sample", cols, rows))
    for t_title, cols, rows in tables:
        fig.text(fx(MARGIN), fy(y), t_title, fontsize=9, fontweight="bold", va="top")
        y -= 0.25
        n = len(cols)
        first_w = max(1.2, min(2.2, usable_w * 0.3, usable_w - (n - 1) * 0.75))
        rest_w = (usable_w - first_w) / max(n - 1, 1)
        xs = [MARGIN] + [MARGIN + first_w + k * rest_w for k in range(n - 1)]
        heads = [str(c) if k == 0 else "\n".join(
            textwrap.wrap(str(c), max(4, int(rest_w * 17)), break_long_words=True) or [""])
            for k, c in enumerate(cols)]
        for k, c in enumerate(heads):
            fig.text(fx(xs[k] + (0 if k == 0 else rest_w - 0.05)), fy(y), c, fontsize=6.5,
                     fontweight="bold", va="top", ha="left" if k == 0 else "right",
                     linespacing=1.1)
        y -= 0.17 + 0.11 * (max(h.count("\n") for h in heads))
        fig.add_artist(Line2D([fx(MARGIN), fx(W - MARGIN)], [fy(y + 0.03)] * 2,
                              transform=fig.transFigure, lw=0.4, color="0.6"))
        for r in rows:
            if y < bottom + 0.2:
                new_page()
                fig, y = state["fig"], state["y"]
            for k, v in enumerate(r):
                fig.text(fx(xs[k] + (0 if k == 0 else rest_w - 0.05)), fy(y), str(v),
                         fontsize=6.5, va="top", ha="left" if k == 0 else "right")
            y -= 0.16
        y -= 0.2
    state["y"] = y

    # ---- cards
    total = len(cards)
    done = 0
    for title, subtitle, idx in groups:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        first_h = max([card_h(cards[i])[0] for i in idx[:n_cols]] + [0.5])
        need(0.45 + first_h)
        fig = state["fig"]
        y = state["y"]
        fig.text(fx(MARGIN), fy(y), title, fontsize=10, fontweight="bold", va="top")
        if subtitle:
            fig.text(fx(W - MARGIN), fy(y - 0.02), subtitle, fontsize=7, va="top", ha="right",
                     color="0.3")
        fig.add_artist(Line2D([fx(MARGIN), fx(W - MARGIN)], [fy(y - 0.22)] * 2,
                              transform=fig.transFigure, lw=0.6, color="0.35"))
        state["y"] = y - 0.32
        for r0 in range(0, len(idx), n_cols):
            row = idx[r0:r0 + n_cols]
            hs = [card_h(cards[i]) for i in row]
            rh = max(h for h, _ in hs)
            need(rh)
            fig = state["fig"]
            y = state["y"]
            for col, (i, (h, lines)) in enumerate(zip(row, hs)):
                c = cards[i]
                x0 = MARGIN + col * (cw + gap)
                name = c["file"] + (f"  ·  series {c['series']}" if c.get("multi") else "")
                t = fig.text(fx(x0), fy(y - 0.11), name, fontsize=7, va="center", ha="left",
                             color="0.15")
                lab, colr = _label_style(c.get("label"), cats, colors)
                badge(fig, x0 + cw, y, lab, colr)
                yy = y - 0.22
                if c.get("panels"):
                    for k, (pt, rgb) in enumerate(c["panels"]):
                        px = x0 + k * (side + 0.04)
                        ax = fig.add_axes([fx(px), fy(yy - 0.13 - side), fx(side), fy(side)])
                        ax.imshow(rgb, interpolation="nearest")
                        ax.set_axis_off()
                        fig.text(fx(px), fy(yy - 0.02), pt, fontsize=5.5, va="top", ha="left",
                                 color="0.3")
                else:
                    fig.text(fx(x0), fy(yy - 0.13 - side / 2), "image could not be read",
                             fontsize=7, color="#c0392b")
                yy -= 0.13 + side
                if lines:
                    yy -= 0.08
                    fig.add_artist(FancyBboxPatch(
                        (fx(x0), fy(yy - 0.13 * len(lines) - 0.02)), fx(cw - 0.02),
                        fy(0.13 * len(lines) + 0.06), boxstyle="round,pad=0.002",
                        transform=fig.transFigure, fc="#f3f4f6", ec="#d0d3d8", lw=0.4))
                    for ln in lines:
                        fig.text(fx(x0 + 0.05), fy(yy), ln, fontsize=7, va="top", ha="left",
                                 style="italic", color="0.1")
                        yy -= 0.13
                del t
                done += 1
                if progress:
                    progress(0.8 + 0.2 * done / max(total, 1), "")
            state["y"] = y - rh
    if state["fig"] is not None:
        pages.append(state["fig"])
    n_pages = len(pages)
    tmp = Path(str(out_pdf) + ".part")
    try:
        with PdfPages(str(tmp), metadata={"Title": meta["title"],
                                          "Creator": f"DOMA {meta.get('version', '')}"}) as pdf:
            for k, f in enumerate(pages, 1):
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                f.text(0.5, fy(MARGIN * 0.6), f"{k}/{n_pages}", fontsize=6, ha="center",
                       color="0.5")
                pdf.savefig(f, dpi=300)
        tmp.replace(out_pdf)
    finally:
        if tmp.exists():
            tmp.unlink()
    return n_pages


# --------------------------------------------------------------------------- dialog / runner
class ReportDialog(QtWidgets.QDialog):
    def __init__(self, win, cls, opts):
        super().__init__(win)
        self.setWindowTitle("Classification report (PDF)")
        self.setMinimumWidth(460)
        v = QtWidgets.QFormLayout(self)
        self.ed_title = QtWidgets.QLineEdit(opts.get("title") or
                                            f"{win._project_name()} – classification")
        v.addRow("Title", self.ed_title)
        self.cb_which = QtWidgets.QComboBox()
        n_lab = sum(1 for k in cls.order if k in cls.labels)
        n_com = sum(1 for k in cls.order if cls.comments.get(k))
        for d, t in (("labeled", f"Labeled images ({n_lab})"),
                     ("all", f"All images ({len(cls.order)})"),
                     ("commented", f"Images with a comment ({n_com})")):
            self.cb_which.addItem(t, d)
        self.cb_which.setCurrentIndex(max(0, self.cb_which.findData(opts.get("which", "labeled"))))
        v.addRow("Images", self.cb_which)
        self.ck_excl = QtWidgets.QCheckBox("Include excluded images")
        self.ck_excl.setChecked(bool(opts.get("excluded", True)))
        v.addRow("", self.ck_excl)
        self.cb_group = QtWidgets.QComboBox()
        self.cb_group.addItem("Sample", "sample")
        self.cb_group.addItem("Folder", "folder")
        self.cb_group.addItem("Label (category)", "label")
        self.cb_group.setCurrentIndex(max(0, self.cb_group.findData(opts.get("group", "sample"))))
        v.addRow("Group by", self.cb_group)
        self.cb_pan = QtWidgets.QComboBox()
        self.cb_pan.addItem("As in Classify (channels + merge)", "all")
        self.cb_pan.addItem("Merge only (more images per page)", "merge")
        self.cb_pan.setCurrentIndex(max(0, self.cb_pan.findData(opts.get("panels", "all"))))
        self.cb_pan.setEnabled(cls.show_merge and len(cls.shown()) > 1)
        v.addRow("Images", self.cb_pan)
        self.cb_con = QtWidgets.QComboBox()
        self.cb_con.addItem("As seen while classifying (recommended)", "seen")
        self.cb_con.addItem("Same display range for all (current Classify sliders)", "fixed")
        self.cb_con.addItem("Auto contrast for every image (enhances weak signal!)", "auto")
        self.cb_con.setToolTip(
            "As seen while classifying: every image with exactly the display range, projection "
            "and Z plane it had when you labeled it.\nSame display range: the current sliders "
            "for all images.\nAuto contrast: every image stretched on its own - weak or no "
            "signal then looks bright; not for judging intensities.")
        self.cb_con.setCurrentIndex(max(0, self.cb_con.findData(opts.get("contrast2", "seen"))))
        v.addRow("Contrast", self.cb_con)
        self.ck_land = QtWidgets.QCheckBox("Landscape")
        self.ck_land.setChecked(bool(opts.get("landscape", False)))
        v.addRow("", self.ck_land)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok |
                                        QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Create PDF")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addRow(bb)

    def options(self):
        return {"title": self.ed_title.text().strip(), "which": self.cb_which.currentData(),
                "excluded": self.ck_excl.isChecked(), "group": self.cb_group.currentData(),
                "panels": self.cb_pan.currentData(), "contrast": self.cb_con.currentData(),
                "contrast2": self.cb_con.currentData(),
                "landscape": self.ck_land.isChecked()}


class ReportRunner(QtCore.QObject):
    sig_progress = Signal(float, str)
    sig_done = Signal(object)

    def __init__(self, win, job, on_done):
        super().__init__(win)
        self.job, self.on_done = job, on_done
        self.cancel = threading.Event()
        self.sig_progress.connect(self._progress)
        self.sig_done.connect(self._done)
        dlg = QtWidgets.QProgressDialog("Creating the report …", "Cancel", 0, 1000, win)
        dlg.setWindowTitle("Classification report")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(300)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.canceled.connect(self._cancel)
        self.dlg = dlg
        self._finished = False

    def _cancel(self):
        if not self._finished:
            self.cancel.set()

    def start(self):
        def run():
            res = {}
            try:
                res = self.job(lambda f, t: self.sig_progress.emit(f, t), self.cancel)
            except Cancelled:
                res = {"cancelled": True}
            except Exception as e:
                traceback.print_exc()
                res = {"error": str(e)}
            self.sig_done.emit(res)
        threading.Thread(target=run, daemon=True, name="classify-report").start()

    def _progress(self, f, text):
        if self.dlg is not None and not self._finished:
            if text:
                self.dlg.setLabelText(f"Creating the report …\n{text}")
            self.dlg.setValue(min(999, int(f * 1000)))

    def _done(self, res):
        self._finished = True
        dlg, self.dlg = self.dlg, None
        if dlg is not None:
            dlg.canceled.disconnect(self._cancel)
            dlg.close()
            dlg.deleteLater()
        self.on_done(res)


def _titles(cls, win, path, p):
    """Channel titles of one image (its own channel names / the labels given in DOMA)."""
    try:
        infos = win.ws.series_infos(path) or []
        if p < len(infos):
            return cls.channel_titles(path, list(infos[p].names))
    except Exception:
        traceback.print_exc()
    return None


def make_job(win, cls, opts):
    """Collects everything in the GUI thread and returns the background job."""
    from . import APP_VERSION
    from .classify import CAT_COLORS, EXCLUDED, key_of, label_text, split_key
    keys = list(cls.order)
    if cls.blind:                                   # report in project order, not shuffled
        known = set(keys)
        keys = [k for k in (key_of(p, s) for p, s in win.items) if k in known] or keys
    which = opts["which"]
    sel = []
    for k in keys:
        lab = cls.labels.get(k)
        if which == "labeled" and not lab:
            continue
        if which == "commented" and not cls.comments.get(k):
            continue
        if lab == EXCLUDED and not opts["excluded"]:
            continue
        sel.append(k)
    shown, merge = cls._panels()
    names = list(win.main_names())
    copt = {"chans": [dict(c) for c in cls.chans], "shown": shown, "merge": merge,
            "rng": {c: list(r) for c, r in cls.rng.items()}, "auto": opts["contrast"] == "auto",
            "contrast": opts.get("contrast", "seen"), "cls_auto": bool(cls.auto_contrast),
            "auto_skip": [win.auto_skipped(c, len(cls.chans)) for c in range(len(cls.chans))],
            "mip": cls.start_mip, "names": names, "merge_only": opts["panels"] == "merge",
            "view": getattr(cls, "view_mode", "color")}
    cards = []
    for k in sel:
        path, p = split_key(k)
        n_ser = len(win.ws.series_infos(path) or [1])
        cards.append({"key": k, "path": path, "p": p, "sample": cls.group_of(path, p),
                      "file": Path(path).name, "series": p + 1, "multi": n_ser > 1,
                      "label": label_text(cls.labels.get(k, "")),
                      "comment": cls.comments.get(k, ""),
                      "zr": cls.zrange_all if cls.zrange_all is not None else cls.zranges.get(k),
                      "seen": cls.seen.get(k), "names": _titles(cls, win, path, p)})
    cats = list(cls.categories)
    groups = []
    if opts["group"] == "label":
        combos = sorted({c["label"] for c in cards if c["label"] and c["label"] != EXCLUDED
                         and c["label"] not in cats},
                        key=lambda t: [cats.index(x) if x in cats else len(cats)
                                       for x in t.split(" + ")])
        order = cats + combos + [EXCLUDED, ""]     # combinations of several categories too
        for lab in order:
            idx = [i for i, c in enumerate(cards) if (c["label"] or "") == lab]
            if idx:
                groups.append((lab or "Not labeled", f"{len(idx)} image"
                               f"{'s' if len(idx) != 1 else ''}", idx))
    elif opts["group"] == "folder":
        fs = cls.stats(cls.folder_of)
        for c in cards:
            c["folder"] = cls.folder_of(c["path"], c["p"])
        for folder in dict.fromkeys(c["folder"] for c in cards):
            idx = [i for i, c in enumerate(cards) if c["folder"] == folder]
            s = fs.get(folder, {})
            sub = ""
            if s.get("n"):
                sub = f"N = {s['n']}  ·  " + "  ·  ".join(
                    f"{c} {100 * s.get(c, 0) / s['n']:.1f} %" for c in cats)
            groups.append((folder, sub, idx))
    else:
        st = cls.stats()
        for sample in dict.fromkeys(c["sample"] for c in cards):
            idx = [i for i, c in enumerate(cards) if c["sample"] == sample]
            s = st.get(sample, {})
            sub = ""
            if s.get("n"):
                sub = f"N = {s['n']}  ·  " + "  ·  ".join(
                    f"{c} {100 * s.get(c, 0) / s['n']:.1f} %" for c in cats)
            groups.append((sample, sub, idx))
    summary = cls.summary_table()
    meta = {"title": opts["title"] or "Classification", "cats": cats, "colors": CAT_COLORS,
            "multi": bool(getattr(cls, "multi", False)),
            "folders": cls.folder_table(),
            "project": win._project_name(), "version": APP_VERSION}
    out_dir = win.out_path("classify") if win.out_dir else Path.home()
    stem = safe_name(opts["title"] or "Classification_report", 100) + \
        f"_{datetime.now():%Y%m%d_%H%M%S}"
    out, k = out_dir / f"{stem}.pdf", 2
    while out.exists():
        out, k = out_dir / f"{stem}_{k}.pdf", k + 1

    def job(progress, cancel):
        pool = ReaderPool(max_open=4)
        try:
            def one(i):
                if cancel.is_set():
                    raise Cancelled()
                c = cards[i]
                try:
                    o = dict(copt, names=c["names"]) if c.get("names") else copt
                    return load_card(pool.get(c["path"]), c["path"], c["p"], o, c.get("zr"),
                                     c.get("seen"))
                except Cancelled:
                    raise
                except Exception:
                    traceback.print_exc()
                    return None
            with ThreadPoolExecutor(max_workers=2) as ex:
                futs = [ex.submit(one, i) for i in range(len(cards))]
                for i, f in enumerate(futs):
                    cards[i]["panels"] = f.result()
                    progress(0.8 * (i + 1) / max(len(cards), 1), cards[i]["file"])
            out.parent.mkdir(parents=True, exist_ok=True)
            n_pages = build_report(out, cards, groups, summary, meta, opts, progress, cancel)
            return {"file": str(out), "pages": n_pages, "images": len(cards),
                    "failed": sum(1 for c in cards if c.get("panels") is None)}
        finally:
            pool.close()
    return job, len(cards)
