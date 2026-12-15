"""Descriptive statistics and group comparisons (Prism-like)."""
from __future__ import annotations

import itertools
import math

import numpy as np
import pandas as pd
class _LazyScipyStats:
    """scipy.stats is imported on first use (saves ~1 s at program start)."""
    _mod = None

    def __getattr__(self, name):
        if _LazyScipyStats._mod is None:
            from scipy import stats as _st
            _LazyScipyStats._mod = _st
        return getattr(_LazyScipyStats._mod, name)


st = _LazyScipyStats()


DESC_COLUMNS = ["N", "Mean", "SD", "SEM", "Median", "Q1", "Q3", "IQR", "Min", "Max", "CV %",
                "95% CI low", "95% CI high", "Geo. mean", "Sum"]
DEFAULT_DESC = ["N", "Mean", "SD", "SEM", "Median", "Q1", "Q3", "Min", "Max", "CV %"]


def describe(values) -> dict:
    x = np.asarray(values, dtype=float)
    x = x[np.isfinite(x)]
    n = x.size
    out = dict.fromkeys(DESC_COLUMNS, np.nan)
    out["N"] = n
    if n == 0:
        out["Sum"] = 0.0
        return out
    mean = x.mean()
    sd = x.std(ddof=1) if n > 1 else np.nan
    sem = sd / math.sqrt(n) if n > 1 else np.nan
    q1, med, q3 = np.percentile(x, [25, 50, 75])
    out.update({"Mean": mean, "SD": sd, "SEM": sem, "Median": med, "Q1": q1, "Q3": q3, "IQR": q3 - q1,
                "Min": x.min(), "Max": x.max(), "Sum": x.sum(),
                "CV %": (sd / mean * 100) if (n > 1 and mean != 0) else np.nan})
    if n > 1:
        t = st.t.ppf(0.975, n - 1)
        out["95% CI low"] = mean - t * sem
        out["95% CI high"] = mean + t * sem
    if (x > 0).all():
        out["Geo. mean"] = float(np.exp(np.log(x).mean()))
    return out


# --------------------------------------------------------------------------- p values
def stars(p):
    if p is None or not np.isfinite(p):
        return ""
    if p < 0.0001:
        return "****"
    if p < 0.001:
        return "***"
    if p < 0.01:
        return "**"
    if p < 0.05:
        return "*"
    return "ns"


def fmt_p(p):
    if p is None or not np.isfinite(p):
        return "–"
    if p < 0.0001:
        return "<0.0001"
    return f"{p:.4f}"


def adjust(pvals, method):
    p = np.asarray(pvals, dtype=float)
    m = p.size
    if m == 0 or method in (None, "None"):
        return p
    if method == "Bonferroni":
        return np.minimum(p * m, 1.0)
    if method == "Holm-Šídák":
        order = np.argsort(p)
        adj = np.empty(m)
        run = 0.0
        for k, i in enumerate(order):
            v = 1 - (1 - p[i]) ** (m - k)
            run = max(run, v)
            adj[i] = min(run, 1.0)
        return adj
    if method == "Holm":
        order = np.argsort(p)
        adj = np.empty(m)
        run = 0.0
        for k, i in enumerate(order):
            run = max(run, (m - k) * p[i])
            adj[i] = min(run, 1.0)
        return adj
    if method == "Benjamini-Hochberg (FDR)":
        order = np.argsort(p)[::-1]
        adj = np.empty(m)
        run = 1.0
        for k, i in enumerate(order):
            rank = m - k
            run = min(run, p[i] * m / rank)
            adj[i] = run
        return adj
    raise ValueError(method)


CORRECTIONS = ["Holm-Šídák", "Holm", "Bonferroni", "Benjamini-Hochberg (FDR)", "None"]

TESTS = {
    "auto": "Automatic (Mann-Whitney / Kruskal-Wallis + Dunn's)",
    "mwu": "Mann-Whitney U test (pairwise)",
    "welch": "Welch's t-test (pairwise)",
    "student": "Unpaired t-test (pairwise)",
    "kw": "Kruskal-Wallis + Dunn's multiple comparisons",
    "anova": "One-way ANOVA + Tukey (all pairs) / Dunnett (vs. control)",
    "paired": "Paired t-test (replicates matched by data set)",
    "ratio_paired": "Ratio paired t-test (replicates matched, log scale)",
}


def _pairs(names, mode, control):
    if mode == "control" and control in names:
        return [(control, n) for n in names if n != control]
    return list(itertools.combinations(names, 2))


def dunn(groups: dict[str, np.ndarray], pairs):
    allv = np.concatenate(list(groups.values()))
    N = allv.size
    ranks = st.rankdata(allv)
    _, cnt = np.unique(allv, return_counts=True)
    tie = (cnt ** 3 - cnt).sum() / (12 * (N - 1)) if N > 1 else 0
    mean_rank, idx = {}, 0
    for k, v in groups.items():
        mean_rank[k] = ranks[idx: idx + v.size].mean() if v.size else np.nan
        idx += v.size
    out = []
    for a, b in pairs:
        na, nb = groups[a].size, groups[b].size
        se = math.sqrt((N * (N + 1) / 12 - tie) * (1 / na + 1 / nb))
        z = (mean_rank[a] - mean_rank[b]) / se if se > 0 else np.nan
        p = 2 * st.norm.sf(abs(z)) if np.isfinite(z) else np.nan
        out.append((z, p, mean_rank[a] - mean_rank[b]))
    return out


def compare(groups: dict[str, np.ndarray], test="auto", mode="all", control=None, correction="Holm-Šídák",
            matched: dict[str, pd.Series] | None = None):
    """Compare groups. Returns (omnibus: dict | None, pairs: DataFrame, notes: list[str]).

    groups   name -> values (NaN removed)
    mode     'all' (all pairs) | 'control' (each vs. control)
    matched  for paired tests: name -> Series indexed by data set
    """
    groups = {k: np.asarray(v, float)[np.isfinite(np.asarray(v, float))] for k, v in groups.items()}
    groups = {k: v for k, v in groups.items() if v.size > 0}
    names = list(groups)
    notes = []
    cols = ["Comparison", "Group A", "Group B", "n A", "n B", "Difference", "Statistic", "P (raw)",
            "P (adjusted)", "Summary", "Significant?"]
    if len(names) < 2:
        return None, pd.DataFrame(columns=cols), ["At least two groups with data are needed."]
    if test == "auto":
        test = "mwu" if len(names) == 2 else "kw"
    pairs = _pairs(names, mode, control)
    if mode == "control" and control not in names:
        notes.append("Control group has no data - all pairs compared instead.")
    omni = None
    rows = []

    def row(a, b, diff, stat, p, padj):
        rows.append({"Comparison": f"{a} vs. {b}", "Group A": a, "Group B": b, "n A": groups[a].size,
                     "n B": groups[b].size, "Difference": diff, "Statistic": stat, "P (raw)": p,
                     "P (adjusted)": padj})

    if test in ("mwu", "welch", "student"):
        raw = []
        for a, b in pairs:
            x, y = groups[a], groups[b]
            if test == "mwu":
                r = st.mannwhitneyu(x, y, alternative="two-sided")
                raw.append((np.median(y) - np.median(x), r.statistic, r.pvalue))
            else:
                r = st.ttest_ind(x, y, equal_var=(test == "student"))
                raw.append((y.mean() - x.mean(), r.statistic, r.pvalue))
        padj = adjust([r[2] for r in raw], correction) if len(pairs) > 1 else [r[2] for r in raw]
        for (a, b), r, pa in zip(pairs, raw, padj):
            row(a, b, r[0], r[1], r[2], pa)
        if len(pairs) > 1:
            notes.append(f"Multiple comparisons corrected with {correction}.")
        notes.append("Difference = B − A (" + ("medians" if test == "mwu" else "means") + ").")
    elif test == "kw":
        h = st.kruskal(*groups.values())
        omni = {"Test": "Kruskal-Wallis", "Statistic": f"H = {h.statistic:.3f}", "df": len(names) - 1,
                "P": h.pvalue}
        res = dunn(groups, pairs)
        corr = correction if correction != "Holm-Šídák" else "Holm-Šídák"
        padj = adjust([r[1] for r in res], corr)
        for (a, b), r, pa in zip(pairs, res, padj):
            row(a, b, -r[2], r[0], r[1], pa)
        notes.append(f"Dunn's test, P adjusted with {corr}. Difference = mean rank B − A.")
    elif test == "anova":
        f = st.f_oneway(*groups.values())
        k, N = len(names), sum(v.size for v in groups.values())
        omni = {"Test": "One-way ANOVA", "Statistic": f"F({k - 1}, {N - k}) = {f.statistic:.3f}",
                "df": f"{k - 1}, {N - k}", "P": f.pvalue}
        if mode == "control" and control in names and hasattr(st, "dunnett"):
            others = [n for n in names if n != control]
            d = st.dunnett(*[groups[n] for n in others], control=groups[control])
            for n, s, p in zip(others, d.statistic, d.pvalue):
                row(control, n, groups[n].mean() - groups[control].mean(), s, np.nan, p)
            notes.append("Dunnett's multiple comparisons vs. control (P already adjusted).")
        else:
            t = st.tukey_hsd(*[groups[n] for n in names])
            ix = {n: i for i, n in enumerate(names)}
            for a, b in pairs:
                row(a, b, groups[b].mean() - groups[a].mean(), t.statistic[ix[b], ix[a]], np.nan,
                    t.pvalue[ix[a], ix[b]])
            notes.append("Tukey's multiple comparisons (P already adjusted).")
    elif test in ("paired", "ratio_paired"):
        if not matched:
            return None, pd.DataFrame(columns=cols), ["Paired tests need replicate-level data."]
        raw = []
        for a, b in pairs:
            s = pd.concat([matched[a], matched[b]], axis=1, keys=["a", "b"]).dropna()
            if test == "ratio_paired":
                s = s[(s > 0).all(axis=1)]
                x, y = np.log(s["a"].to_numpy()), np.log(s["b"].to_numpy())
            else:
                x, y = s["a"].to_numpy(), s["b"].to_numpy()
            if len(s) < 2:
                raw.append((np.nan, np.nan, np.nan, len(s)))
                continue
            r = st.ttest_rel(x, y)
            diff = (np.exp((y - x).mean()) if test == "ratio_paired" else (y - x).mean())
            raw.append((diff, r.statistic, r.pvalue, len(s)))
        padj = adjust([r[2] for r in raw], correction) if len(pairs) > 1 else [r[2] for r in raw]
        for (a, b), r, pa in zip(pairs, raw, padj):
            row(a, b, r[0], r[1], r[2], pa)
            rows[-1]["n A"] = rows[-1]["n B"] = r[3]
        notes.append("Pairs matched by data set (replicate). " +
                     ("Difference = geometric mean ratio B/A." if test == "ratio_paired" else "Difference = mean of B − A."))
        if len(pairs) > 1:
            notes.append(f"Multiple comparisons corrected with {correction}.")
    else:
        raise ValueError(test)
    df = pd.DataFrame(rows, columns=cols[:9])
    df["Summary"] = [stars(p) for p in df["P (adjusted)"]]
    df["Significant?"] = ["Yes" if (np.isfinite(p) and p < 0.05) else "No" for p in df["P (adjusted)"]]
    return omni, df, notes


def normality(values):
    x = np.asarray(values, float)
    x = x[np.isfinite(x)]
    if x.size < 3:
        return np.nan, "n < 3"
    if x.size <= 5000:
        p = st.shapiro(x).pvalue
        return p, "Shapiro-Wilk"
    p = st.normaltest(x).pvalue
    return p, "D'Agostino-Pearson"
