"""Graphs of results grouped by sample / condition (dot plots with mean ± SD, bars, time
courses) - shown in DOMA and saved as PNG / PDF / SVG. Prism-like look: white background,
every value as a dot, mean and error bars."""

import math
from collections import OrderedDict

import numpy as np
from PySide6 import QtWidgets

PALETTE = ["#4f8fd8", "#e2725b", "#5cb85c", "#d9a52a", "#9b6fd6", "#3fb8af", "#e05c9a",
           "#8c9c3a", "#c47b3d", "#6f86b8", "#b0566a", "#4aa36c"]


def _num(v):
    try:
        f = float(str(v).replace(",", "."))
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def stats_of(vals, err="sd"):
    v = np.asarray([x for x in vals if x is not None and np.isfinite(x)], float)
    if v.size == 0:
        return np.nan, np.nan, 0
    m = float(v.mean())
    if v.size < 2:
        return m, np.nan, int(v.size)
    sd = float(v.std(ddof=1))
    return m, (sd / math.sqrt(v.size) if err == "sem" else sd), int(v.size)


def style_axes(ax):
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.tick_params(labelsize=9)
    ax.yaxis.label.set_size(10)
    ax.xaxis.label.set_size(10)


def plot_groups(ax, groups, kind="dots", err="sd", ylabel="", colors=None, title=""):
    """groups: OrderedDict name -> [values]. kind: dots (mean ± error + every value),
    bars (bar = mean, error bar, dots) or box."""
    names = list(groups)
    colors = colors or {}
    rng = np.random.default_rng(3)
    for i, nm in enumerate(names):
        vals = [x for x in groups[nm] if x is not None and np.isfinite(x)]
        col = colors.get(nm, PALETTE[i % len(PALETTE)])
        m, e, n = stats_of(vals, err)
        if kind == "bars" and n:
            ax.bar(i, m, width=0.62, color=col, alpha=0.35, edgecolor=col, linewidth=1.2)
        if kind == "box" and n:
            bp = ax.boxplot([vals], positions=[i], widths=0.5, patch_artist=True,
                            showfliers=False, medianprops={"color": "black"})
            for b in bp["boxes"]:
                b.set_facecolor(col)
                b.set_alpha(0.35)
        if n:
            x = i + rng.uniform(-0.16, 0.16, n) if n > 1 else np.array([float(i)])
            ax.scatter(x, vals, s=22, color=col, edgecolor="white", linewidth=0.5, zorder=3)
        if kind != "box" and n:
            ax.hlines(m, i - 0.26, i + 0.26, color="black", linewidth=1.6, zorder=4)
            if np.isfinite(e):
                ax.errorbar(i, m, yerr=e, color="black", capsize=5, linewidth=1.2, zorder=4)
    ax.set_xticks(range(len(names)))
    ax.set_xticklabels(names, rotation=30 if len(names) > 4 or
                       max((len(n) for n in names), default=0) > 10 else 0,
                       ha="right" if len(names) > 4 else "center")
    ax.set_xlim(-0.6, len(names) - 0.4)
    ax.set_ylabel(ylabel)
    if title:
        ax.set_title(title, fontsize=11)
    style_axes(ax)


def plot_timecourse(ax, series, err="sd", ylabel="", xlabel="Time (h)", colors=None,
                    individual=None, title=""):
    """series: OrderedDict name -> {time: [values]}; individual: name -> [(times, values)]."""
    colors = colors or {}
    for i, (nm, by_t) in enumerate(series.items()):
        col = colors.get(nm, PALETTE[i % len(PALETTE)])
        ts = sorted(by_t)
        st = [stats_of(by_t[t], err) for t in ts]
        ms = [s[0] for s in st]
        es = [s[1] if np.isfinite(s[1]) else 0 for s in st]
        if individual and nm in individual:
            for tt, vv in individual[nm]:
                ax.plot(tt, vv, color=col, alpha=0.25, linewidth=0.8)
        ax.errorbar(ts, ms, yerr=es, color=col, marker="o", markersize=5, capsize=4,
                    linewidth=1.8, label=f"{nm}  (n = {max((s[2] for s in st), default=0)})")
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    if title:
        ax.set_title(title, fontsize=11)
    if series:
        ax.legend(fontsize=8, frameon=False, loc="best")
    style_axes(ax)


class GraphCanvas(QtWidgets.QWidget):
    """matplotlib figure inside a Qt widget (white, like the exported file)."""

    def __init__(self, parent=None, size=(6.4, 4.2)):
        super().__init__(parent)
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        self.fig = Figure(figsize=size, dpi=100, facecolor="white")
        self.canvas = FigureCanvasQTAgg(self.fig)
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self.canvas)

    def new_axes(self):
        self.fig.clear()
        return self.fig.add_subplot(111)

    def draw(self):
        try:
            self.fig.tight_layout()
        except Exception:
            pass
        self.canvas.draw_idle()

    def save(self, parent, default):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            parent, "Save graph", str(default), "PNG (*.png);;PDF (*.pdf);;SVG (*.svg)")
        if not path:
            return None
        self.fig.savefig(path, dpi=300, bbox_inches="tight", facecolor="white")
        return path

    def copy(self):
        import io
        from PySide6 import QtGui
        buf = io.BytesIO()
        self.fig.savefig(buf, format="png", dpi=200, bbox_inches="tight", facecolor="white")
        img = QtGui.QImage.fromData(buf.getvalue(), "PNG")
        QtWidgets.QApplication.clipboard().setImage(img)
        return img


class TableGraphDialog(QtWidgets.QDialog):
    """A graph of any result table: one value column, grouped by sample / condition / …"""

    def __init__(self, parent, cols, rows, title="Graph", default_dir=""):
        super().__init__(parent)
        self.setWindowTitle(f"Graph – {title}")
        self.resize(900, 620)
        self.cols, self.rows = list(cols), rows
        self.default_dir = default_dir
        self.title = title
        v = QtWidgets.QVBoxLayout(self)
        bar = QtWidgets.QHBoxLayout()
        self.cb_y = QtWidgets.QComboBox()
        self.cb_g = QtWidgets.QComboBox()
        self.cb_g2 = QtWidgets.QComboBox()
        num = [c for j, c in enumerate(self.cols) if self._numeric(j)]
        txt = [c for j, c in enumerate(self.cols) if not self._numeric(j)]
        for c in num:
            self.cb_y.addItem(c)
        for c in txt:
            self.cb_g.addItem(c)
        self.cb_g2.addItem("–")
        for c in txt:
            self.cb_g2.addItem(c)
        for pref in ("sample", "Sample", "group", "Group"):
            i = self.cb_g.findText(pref)
            if i >= 0:
                self.cb_g.setCurrentIndex(i)
                break
        for pref in ("condition", "Condition"):
            i = self.cb_g2.findText(pref)
            if i >= 0:
                self.cb_g2.setCurrentIndex(i)
        for pref in ("mean", "n_objects", "N", "pearson"):
            hit = [i for i in range(self.cb_y.count()) if pref.lower() in self.cb_y.itemText(i).lower()]
            if hit:
                self.cb_y.setCurrentIndex(hit[0])
                break
        self.cb_kind = QtWidgets.QComboBox()
        for code, t in (("dots", "Dots + mean"), ("bars", "Bars + dots"), ("box", "Box + dots")):
            self.cb_kind.addItem(t, code)
        self.cb_err = QtWidgets.QComboBox()
        self.cb_err.addItem("± SD", "sd")
        self.cb_err.addItem("± SEM", "sem")
        for lab, w in (("Value", self.cb_y), ("Group by", self.cb_g), ("and", self.cb_g2),
                       ("", self.cb_kind), ("", self.cb_err)):
            if lab:
                bar.addWidget(QtWidgets.QLabel(lab))
            bar.addWidget(w)
            w.currentIndexChanged.connect(self.redraw)
        bar.addStretch(1)
        v.addLayout(bar)
        self.graph = GraphCanvas(self)
        v.addWidget(self.graph, 1)
        self.lbl = QtWidgets.QLabel("")
        self.lbl.setObjectName("hint")
        self.lbl.setWordWrap(True)
        v.addWidget(self.lbl)
        bb = QtWidgets.QHBoxLayout()
        for text, fn in (("Copy", self._copy), ("Save…", self._save)):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(fn)
            bb.addWidget(b)
        bb.addStretch(1)
        close = QtWidgets.QPushButton("Close")
        close.clicked.connect(self.accept)
        bb.addWidget(close)
        v.addLayout(bb)
        if not num or not txt:
            self.lbl.setText("This table has no numeric column or no column to group by.")
        self.redraw()

    def _numeric(self, j):
        vals = [r[j] for r in self.rows if j < len(r) and str(r[j]).strip() != ""]
        return bool(vals) and all(_num(v) is not None for v in vals)

    def groups(self):
        y, g, g2 = self.cb_y.currentText(), self.cb_g.currentText(), self.cb_g2.currentText()
        if not y or not g or y not in self.cols or g not in self.cols:
            return OrderedDict()
        jy, jg = self.cols.index(y), self.cols.index(g)
        jg2 = self.cols.index(g2) if g2 in self.cols else None
        out = OrderedDict()
        for r in self.rows:
            if jy >= len(r):
                continue
            name = str(r[jg]) if jg < len(r) else ""
            if jg2 is not None and jg2 < len(r) and str(r[jg2]).strip():
                name += f" · {r[jg2]}"
            out.setdefault(name, []).append(_num(r[jy]))
        return out

    def redraw(self):
        grp = self.groups()
        ax = self.graph.new_axes()
        if grp:
            plot_groups(ax, grp, self.cb_kind.currentData(), self.cb_err.currentData(),
                        self.cb_y.currentText(), title=self.title)
            n = sum(len([x for x in v if x is not None]) for v in grp.values())
            self.lbl.setText(f"{len(grp)} groups, {n} values. Every dot is one row of the "
                             "table; line = mean, error bar = " +
                             ("standard deviation." if self.cb_err.currentData() == "sd" else
                              "standard error of the mean."))
        self.graph.draw()

    def _copy(self):
        self.graph.copy()

    def _save(self):
        from pathlib import Path
        self.graph.save(self, Path(self.default_dir or ".") / f"{self.title}_graph.png")
