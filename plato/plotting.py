"""Prism-style graphs rendered with matplotlib (used by the GUI and for export)."""
from __future__ import annotations

import numpy as np
import pandas as pd
from matplotlib import rcParams
from matplotlib.figure import Figure
from matplotlib.lines import Line2D

from . import stats as S
from .stats import st  # lazy scipy.stats

GRAPH_TYPES = ["Scatter dot plot", "Box & whiskers", "Violin", "Bar (mean ± error)", "SuperPlot",
               "Histogram", "Cumulative distribution"]
LEVELS = {"objects": "Single objects", "wells": "Well values", "replicates": "Replicate values (per data set)"}
CENTERS = ["Median", "Mean", "None"]
ERRORS = ["SD", "SEM", "95% CI", "Interquartile range", "Range", "None"]
WHISKERS = ["Tukey (1.5 × IQR)", "Min to max", "10–90 percentile", "5–95 percentile"]
REPLICATE_COLORS = ["#2B2D42", "#E07B39", "#3B6FB6", "#4C9A5B", "#C8443F", "#8E6BBF", "#B5A642", "#3FA7C4"]
REPLICATE_MARKERS = ["o", "s", "^", "D", "v", "P", "X", "*"]

DEFAULTS = {
    "type": "Scatter dot plot", "level": "objects", "kind": "Median", "normalize": False,
    "center": "Median", "error": "Interquartile range", "whiskers": "Tukey (1.5 × IQR)",
    "points": True, "point_size": 6.0, "alpha": 0.55, "spread": "Density (sina)", "jitter": 0.32,
    "color_by": "Sample", "show_outliers": True, "fill_alpha": 0.25,
    "log_y": False, "y_min": "", "y_max": "", "y_label": "", "x_rotate": 0, "title": "",
    "show_n": True, "font_size": 9.0, "width_cm": 12.0, "height_cm": 8.0, "font": "Arial",
    "sig_test": "none", "sig_mode": "control", "sig_correction": "Holm-Šídák", "sig_hide_ns": False,
    "bins": 40, "hist_norm": "Percent", "hist_style": "Step (outline)", "x_label": "",
    "group_width": 0.75,
}


def _font(settings):
    fam = settings.get("font", "Arial")
    return [fam, "Arial", "Liberation Sans", "DejaVu Sans"]


def _spread(values, width, mode, rng):
    n = values.size
    if n == 0:
        return np.array([])
    if mode == "None" or width <= 0:
        return np.zeros(n)
    if mode.startswith("Density") and n > 5 and np.ptp(values) > 0:
        try:
            kde = st.gaussian_kde(values)
            d = kde(values)
            d = d / d.max()
        except Exception:
            d = np.ones(n)
        return rng.uniform(-1, 1, n) * width * d
    return rng.uniform(-1, 1, n) * width


def _error(vals, center, kind):
    x = vals[np.isfinite(vals)]
    if x.size == 0:
        return np.nan, np.nan, np.nan
    c = np.median(x) if center == "Median" else x.mean()
    if kind == "SD" and x.size > 1:
        s = x.std(ddof=1)
        return c, c - s, c + s
    if kind == "SEM" and x.size > 1:
        s = x.std(ddof=1) / np.sqrt(x.size)
        return c, c - s, c + s
    if kind == "95% CI" and x.size > 1:
        h = st.t.ppf(0.975, x.size - 1) * x.std(ddof=1) / np.sqrt(x.size)
        m = x.mean()
        return c, m - h, m + h
    if kind == "Interquartile range":
        q1, q3 = np.percentile(x, [25, 75])
        return c, q1, q3
    if kind == "Range":
        return c, x.min(), x.max()
    return c, np.nan, np.nan


def _whisk(x, mode):
    q1, q3 = np.percentile(x, [25, 75])
    if mode.startswith("Tukey"):
        iqr = q3 - q1
        lo = x[x >= q1 - 1.5 * iqr].min()
        hi = x[x <= q3 + 1.5 * iqr].max()
    elif mode.startswith("Min"):
        lo, hi = x.min(), x.max()
    elif mode.startswith("10"):
        lo, hi = np.percentile(x, [10, 90])
    else:
        lo, hi = np.percentile(x, [5, 95])
    return lo, hi


def render(fig: Figure, project, measure: str, settings: dict, stat_cfg: dict | None = None) -> dict:
    """Draw the graph into fig. Returns info dict (n per group, test notes...)."""
    s = dict(DEFAULTS)
    s.update(settings or {})
    fig.clear()
    rc = {"font.family": "sans-serif", "font.sans-serif": _font(s), "font.size": s["font_size"],
          "axes.linewidth": 1.0, "xtick.major.width": 1.0, "ytick.major.width": 1.0,
          "xtick.direction": "out", "ytick.direction": "out", "svg.fonttype": "none", "pdf.fonttype": 42}
    info = {"notes": []}
    with rcParams_context(rc):
        ax = fig.add_subplot(111)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        typ = s["type"]
        groups = project.group_order()
        if not groups or not measure:
            ax.text(0.5, 0.5, "No data yet\n\nImport an IN Cell export and assign wells to samples\n"
                    "in the 'Plate layout' tab.", ha="center", va="center", transform=ax.transAxes,
                    color="#888", fontsize=10)
            ax.set_axis_off()
            return info
        level = "replicates" if typ == "SuperPlot" else s["level"]
        kind = s["kind"]
        if typ in ("Histogram", "Cumulative distribution"):
            level = s["level"] if s["level"] != "replicates" else "wells"
        data = project.values(level, measure, kind, s["normalize"])
        ylab = s["y_label"] or _auto_label(project, measure, level, kind, s["normalize"])
        if typ in ("Histogram", "Cumulative distribution"):
            _dist(ax, project, data, groups, s, typ, ylab)
            info["n"] = data.groupby("Group").size().to_dict()
        else:
            rng = np.random.default_rng(1)
            pos = {g: i for i, g in enumerate(groups)}
            if typ == "SuperPlot":
                obj = project.values("objects", measure, kind, s["normalize"])
                _superplot(ax, project, obj, data, groups, pos, s, rng, kind)
                vals_for_n = data
            else:
                _columns(ax, project, data, groups, pos, s, rng, typ)
                vals_for_n = data
            ax.set_xticks(range(len(groups)))
            labels = []
            for g in groups:
                n = int(vals_for_n.loc[vals_for_n["Group"] == g, "Value"].notna().sum())
                if typ == "SuperPlot":
                    no = int(project.values("objects", measure).query("Group == @g")["Value"].notna().sum())
                    labels.append(f"{g}\nn={no}" if s["show_n"] else g)
                else:
                    labels.append(f"{g}\nn={n}" if s["show_n"] else g)
            rot = s["x_rotate"]
            if not rot:                     # automatic: rotate when labels would overlap
                per_group = (s["width_cm"] / 2.54 * 0.78) / max(len(groups), 1)
                longest = max(max(len(x) for x in lab.split("\n")) for lab in labels)
                if longest * s["font_size"] * 0.58 / 72 > per_group:
                    rot = 45
            if rot:
                labels = [lab.replace("\n", " (") + ")" if "\n" in lab else lab for lab in labels]
            ax.set_xticklabels(labels, rotation=rot, ha="right" if rot else "center",
                               rotation_mode="anchor" if rot else "default")
            ax.set_xlim(-0.6, len(groups) - 0.4)
            ax.set_ylabel(ylab)
            if s["log_y"]:
                ax.set_yscale("log")
            _limits(ax, s)
            if s["sig_test"] != "none":
                _significance(ax, project, measure, data, groups, pos, s, info, typ)
            if s["x_label"]:
                ax.set_xlabel(s["x_label"])
        if s["title"]:
            ax.set_title(s["title"], fontsize=s["font_size"] + 1, fontweight="bold")
        fig.set_size_inches(s["width_cm"] / 2.54, s["height_cm"] / 2.54)
        try:
            fig.set_layout_engine("constrained", w_pad=0.04, h_pad=0.04)
        except Exception:
            fig.tight_layout(pad=0.6)
    return info


class rcParams_context:
    def __init__(self, rc):
        self.rc = rc

    def __enter__(self):
        self.old = {k: rcParams[k] for k in self.rc}
        rcParams.update(self.rc)

    def __exit__(self, *a):
        rcParams.update(self.old)


def _auto_label(project, measure, level, kind, normalize):
    lab = project.measure_label(measure)
    if level != "objects":
        if kind in ("Median", "Mean"):
            lab = f"{kind} {lab[0].lower() + lab[1:]}" if lab else kind
        else:
            lab = kind
    if normalize:
        lab = f"{lab.split(' (')[0]} (% of {project.control})"
    return lab


def _limits(ax, s):
    lo, hi = ax.get_ylim()
    try:
        lo = float(s["y_min"]) if str(s["y_min"]).strip() else lo
    except ValueError:
        pass
    try:
        hi = float(s["y_max"]) if str(s["y_max"]).strip() else hi
    except ValueError:
        pass
    if not s["log_y"] and not str(s["y_min"]).strip():
        vals = [l.get_ydata() for l in ax.lines]
        lo = 0 if lo > 0 else lo
    ax.set_ylim(lo, hi)


def _columns(ax, project, data, groups, pos, s, rng, typ):
    w = s["group_width"]
    if s["level"] != "objects":                      # few values -> larger, opaque points
        s = dict(s, point_size=s["point_size"] * 5, alpha=max(s["alpha"], 0.85))
    for g in groups:
        x0 = pos[g]
        vals = data.loc[data["Group"] == g, "Value"].to_numpy(float)
        vals = vals[np.isfinite(vals)]
        col = project.color(g)
        if vals.size == 0:
            continue
        if typ == "Box & whiskers":
            q1, med, q3 = np.percentile(vals, [25, 50, 75])
            lo, hi = _whisk(vals, s["whiskers"])
            ax.add_patch(_rect(x0 - w / 2, q1, w, q3 - q1, col, s["fill_alpha"]))
            ax.plot([x0 - w / 2, x0 + w / 2], [med, med], color="black", lw=1.6, zorder=4)
            ax.plot([x0, x0], [hi, q3], color="black", lw=1, zorder=3)
            ax.plot([x0, x0], [q1, lo], color="black", lw=1, zorder=3)
            for yy in (lo, hi):
                ax.plot([x0 - w / 6, x0 + w / 6], [yy, yy], color="black", lw=1, zorder=3)
            if s["show_outliers"] and not s["points"]:
                out = vals[(vals < lo) | (vals > hi)]
                ax.scatter(np.full(out.size, x0), out, s=s["point_size"], facecolors="none",
                           edgecolors=col, linewidths=0.8, zorder=3)
        elif typ == "Violin":
            if vals.size > 2 and np.ptp(vals) > 0:
                kde = st.gaussian_kde(vals)
                yy = np.linspace(vals.min(), vals.max(), 200)
                d = kde(yy)
                d = d / d.max() * w / 2
                ax.fill_betweenx(yy, x0 - d, x0 + d, facecolor=_alpha(col, s["fill_alpha"]),
                                 edgecolor="black", lw=1, zorder=2)
            q1, med, q3 = np.percentile(vals, [25, 50, 75])
            ax.plot([x0 - w / 4, x0 + w / 4], [med, med], color="black", lw=1.6, zorder=4)
            ax.plot([x0 - w / 6, x0 + w / 6], [q1, q1], color="black", lw=0.9, ls="--", zorder=4)
            ax.plot([x0 - w / 6, x0 + w / 6], [q3, q3], color="black", lw=0.9, ls="--", zorder=4)
        elif typ == "Bar (mean ± error)":
            c, lo, hi = _error(vals, "Mean", s["error"] if s["error"] != "Interquartile range" else "SD")
            ax.bar(x0, c, width=w, color=_alpha(col, max(s["fill_alpha"], 0.6)), edgecolor="black", lw=1, zorder=2)
            if np.isfinite(lo):
                ax.errorbar(x0, c, yerr=[[c - lo], [hi - c]], color="black", capsize=4, lw=1, capthick=1, zorder=4)
        if s["points"] or typ == "Scatter dot plot":
            if s["points"]:
                dx = _spread(vals, w / 2 * s["jitter"] / 0.5, s["spread"], rng)
                if s["color_by"] == "Data set":
                    dsv = data.loc[data["Group"] == g, ["Data set", "Value"]]
                    dsv = dsv[np.isfinite(dsv["Value"].to_numpy(float))]
                    names = [d.name for d in project.datasets]
                    cols = [REPLICATE_COLORS[names.index(n) % len(REPLICATE_COLORS)] if n in names else "#666"
                            for n in dsv["Data set"]]
                    ax.scatter(x0 + dx, vals, s=s["point_size"], c=cols, alpha=s["alpha"], lw=0, zorder=3)
                else:
                    ax.scatter(x0 + dx, vals, s=s["point_size"], color=col, alpha=s["alpha"], lw=0, zorder=3)
            if typ == "Scatter dot plot" and s["center"] != "None":
                c, lo, hi = _error(vals, s["center"], s["error"])
                ax.plot([x0 - w / 2.4, x0 + w / 2.4], [c, c], color="black", lw=1.8, zorder=5)
                if np.isfinite(lo):
                    ax.plot([x0, x0], [lo, hi], color="black", lw=1.2, zorder=5)
                    for yy in (lo, hi):
                        ax.plot([x0 - w / 6, x0 + w / 6], [yy, yy], color="black", lw=1.2, zorder=5)
    if s["color_by"] == "Data set" and s["points"]:
        names = [d.name for d in project.active_datasets()]
        h = [Line2D([], [], ls="", marker="o", ms=5, color=REPLICATE_COLORS[i % len(REPLICATE_COLORS)], label=n)
             for i, n in enumerate(names)]
        ax.legend(handles=h, frameon=False, fontsize=s["font_size"] - 1, loc="best")


def _superplot(ax, project, obj, rep, groups, pos, s, rng, kind):
    w = s["group_width"]
    names = [d.name for d in project.active_datasets()]
    for g in groups:
        x0 = pos[g]
        sub = obj[obj["Group"] == g]
        vals = sub["Value"].to_numpy(float)
        ok = np.isfinite(vals)
        dx = _spread(vals[ok], w / 2 * s["jitter"] / 0.5, s["spread"], rng)
        cols = np.array([REPLICATE_COLORS[names.index(n) % len(REPLICATE_COLORS)] for n in sub["Data set"][ok]])
        order = rng.permutation(cols.size)          # mix replicates so none hides the others
        ax.scatter((x0 + dx)[order], vals[ok][order], s=s["point_size"], c=cols[order],
                   alpha=s["alpha"] * 0.8, lw=0, zorder=2)
        r = rep[rep["Group"] == g]
        rv = r["Value"].to_numpy(float)
        for i, (n, v) in enumerate(zip(r["Data set"], rv)):
            k = names.index(n)
            ax.scatter([x0 + (k - (len(names) - 1) / 2) * w * 0.12], [v], s=55,
                       color=REPLICATE_COLORS[k % len(REPLICATE_COLORS)], edgecolor="black", lw=0.8,
                       marker=REPLICATE_MARKERS[k % len(REPLICATE_MARKERS)], zorder=5)
        rv = rv[np.isfinite(rv)]
        if rv.size:
            m = rv.mean()
            ax.plot([x0 - w / 2.4, x0 + w / 2.4], [m, m], color="black", lw=1.8, zorder=6)
            if rv.size > 1:
                e = rv.std(ddof=1) if s["error"] == "SD" else rv.std(ddof=1) / np.sqrt(rv.size)
                ax.errorbar(x0, m, yerr=e, color="black", capsize=4, lw=1.2, capthick=1.2, zorder=6)
    h = [Line2D([], [], ls="", marker=REPLICATE_MARKERS[i % len(REPLICATE_MARKERS)], ms=6, mec="black",
                color=REPLICATE_COLORS[i % len(REPLICATE_COLORS)], label=n) for i, n in enumerate(names)]
    ax.legend(handles=h, frameon=False, fontsize=s["font_size"] - 1,
              title=f"Replicates (N={len(names)})\n{kind} per replicate",
              title_fontsize=s["font_size"] - 1, loc="upper left", bbox_to_anchor=(1.0, 1.0))


def _dist(ax, project, data, groups, s, typ, label):
    allv = data["Value"].to_numpy(float)
    allv = allv[np.isfinite(allv)]
    if allv.size == 0:
        return
    if s["log_y"]:
        pos = allv[allv > 0]
        bins = np.logspace(np.log10(pos.min()), np.log10(pos.max()), int(s["bins"]) + 1) if pos.size else 10
        ax.set_xscale("log")
    else:
        bins = np.linspace(allv.min(), allv.max(), int(s["bins"]) + 1)
    for g in groups:
        v = data.loc[data["Group"] == g, "Value"].to_numpy(float)
        v = v[np.isfinite(v)]
        if v.size == 0:
            continue
        col = project.color(g)
        if typ == "Histogram":
            wts = None
            if s["hist_norm"] == "Percent":
                wts = np.full(v.size, 100.0 / v.size)
            dens = s["hist_norm"] == "Density"
            if s["hist_style"].startswith("Step"):
                ax.hist(v, bins=bins, weights=wts, density=dens, histtype="step", color=col, lw=1.6, label=g)
            else:
                ax.hist(v, bins=bins, weights=wts, density=dens, histtype="stepfilled",
                        color=_alpha(col, 0.35), edgecolor=col, lw=1, label=g)
        else:
            x = np.sort(v)
            y = np.arange(1, x.size + 1) / x.size * 100
            ax.step(x, y, where="post", color=col, lw=1.6, label=g)
    ax.set_xlabel(s["x_label"] or label)
    if typ == "Histogram":
        ax.set_ylabel({"Percent": "Frequency (%)", "Density": "Density", "Count": "Count"}[s["hist_norm"]])
    else:
        ax.set_ylabel("Cumulative frequency (%)")
    ax.legend(frameon=False, fontsize=s["font_size"] - 1)


def _rect(x, y, w, h, col, a):
    from matplotlib.patches import Rectangle
    return Rectangle((x, y), w, h, facecolor=_alpha(col, a), edgecolor="black", lw=1, zorder=2)


def _alpha(hexcol, a):
    from matplotlib.colors import to_rgba
    r, g, b, _ = to_rgba(hexcol)
    return (r, g, b, a)


def _significance(ax, project, measure, data, groups, pos, s, info, typ):
    test = s["sig_test"]
    lvl_data = data
    matched = None
    if test in ("paired", "ratio_paired") or typ == "SuperPlot":
        rep = data if typ == "SuperPlot" else project.values("replicates", measure, s["kind"], s["normalize"])
        matched = {g: rep[rep["Group"] == g].set_index("Data set")["Value"] for g in groups}
        if typ == "SuperPlot":
            lvl_data = rep
    gv = {g: lvl_data.loc[lvl_data["Group"] == g, "Value"].to_numpy(float) for g in groups}
    omni, df, notes = S.compare(gv, test, s["sig_mode"], project.control, s["sig_correction"], matched)
    info["test"] = (omni, df, notes)
    if df.empty:
        return
    lo, hi = ax.get_ylim()
    log = ax.get_yscale() == "log"
    top = max((np.nanmax(v) for v in gv.values() if v.size), default=hi)
    step_frac = 0.075
    bars = []
    for _, r in df.iterrows():
        lab = r["Summary"]
        if s["sig_hide_ns"] and lab == "ns":
            continue
        bars.append((pos[r["Group A"]], pos[r["Group B"]], lab))
    bars.sort(key=lambda b: abs(b[1] - b[0]))
    levels = []
    for a, b, lab in bars:
        x1, x2 = sorted((a, b))
        k = 0
        while any(not (x2 < l1 or x1 > l2) for l1, l2, kk in levels if kk == k):
            k += 1
        levels.append((x1, x2, k))
        if log:
            y = top * (10 ** ((np.log10(hi) - np.log10(lo)) * step_frac * (k + 1)))
            h = y * (10 ** ((np.log10(hi) - np.log10(lo)) * 0.015))
        else:
            span = hi - lo
            y = top + span * step_frac * (k + 0.6)
            h = span * 0.015
        ax.plot([x1, x1, x2, x2], [y, y + h, y + h, y], color="black", lw=0.9, clip_on=False)
        ax.text((x1 + x2) / 2, y + h, lab, ha="center", va="bottom",
                fontsize=s["font_size"] - (1 if lab != "ns" else 1.5))
    if levels:
        kmax = max(l[2] for l in levels)
        if log:
            newhi = top * (10 ** ((np.log10(hi) - np.log10(lo)) * step_frac * (kmax + 2.2)))
        else:
            newhi = top + (hi - lo) * step_frac * (kmax + 1.9)
        if not str(s["y_max"]).strip():
            ax.set_ylim(top=max(hi, newhi))
