"""Configurable output tables ("Output builder").

A configuration (plain dict, saved as preset) decides
  * what one row is      : sample | sample x time point | sample x data set | well
  * which values appear  : ordered list, each with an optional own column name
  * time points          : optionally one column per time point, plus change between two time points
  * number format        : decimal separator, number of decimals, empty cells
The result is a DataFrame of numbers (build_table) that is turned into text (format_table) for the preview,
the clipboard and CSV, or written to Excel with real numbers (write_excel).
"""
from __future__ import annotations

import copy
import math

import numpy as np
import pandas as pd

from .model import UNASSIGNED

# id: (column name, needs measure, kind)
#   kind: "count" | "size" | "pct" | "delta"
VALUES = {
    "count":          ("Count",                         False, "count"),
    "count_well":     ("Count per well",                False, "count"),
    "count_field":    ("Count per field",               False, "count"),
    "wells":          ("Wells",                         False, "count"),
    "datasets":       ("Data sets",                     False, "count"),
    "median":         ("Median",                        True,  "size"),
    "mean":           ("Mean",                          True,  "size"),
    "sd":             ("SD",                            True,  "size"),
    "sem":            ("SEM",                           True,  "size"),
    "cv":             ("CV %",                          True,  "size"),
    "min":            ("Min",                           True,  "size"),
    "q1":             ("Q1 (25 %)",                     True,  "size"),
    "q3":             ("Q3 (75 %)",                     True,  "size"),
    "max":            ("Max",                           True,  "size"),
    "pct_median":     ("Median (% of control)",         True,  "pct"),
    "pct_count_well": ("Count per well (% of control)", False, "pct"),
    "pct_count":      ("Count (% of control)",          False, "pct"),
    "d_count":        ("Δ Count",                       False, "delta"),
    "d_count_well":   ("Δ Count per well",              False, "delta"),
    "r_count":        ("Count B/A (%)",                 False, "delta"),
    "d_median":       ("Δ Median",                      True,  "delta"),
    "r_median":       ("Median B/A (%)",                True,  "delta"),
}

ROWS = {
    "sample":    "One row per sample",
    "sample_tp": "One row per sample and time point",
    "sample_ds": "One row per sample and data set",
    "well":      "One row per well",
}

# rows = sample x data set: order of the rows
ORDER = {
    "sample":  "Sample by sample (A·R1, A·R2, B·R1 …)",
    "dataset": "Replicate by replicate (R1: all samples, R2 …)",
}
# rows = sample x data set or well: one table per replicate (data set)
SPLIT = {
    "off":   "All replicates in one table",
    "below": "One table per replicate – below each other",
    "side":  "One table per replicate – side by side",
}

DEFAULT = {
    "name": "Standard",
    "rows": "sample",
    "tp_columns": True,          # rows = sample: one column per time point
    "tp_order": "value",         # "value": Median 48h, Median 65h, Count 48h ... | "timepoint": 48h block, 65h block
    "tp_a": "", "tp_b": "",      # change B - A (empty = first / last time point)
    "values": [{"id": "median", "label": ""}, {"id": "count", "label": ""}, {"id": "d_count", "label": ""}],
    "samples": [],               # empty = all included samples
    "unit_in_header": True,
    "decimal": ",",
    "decimals": -1,              # -1 = automatic
    "empty": "",
    "transpose": False,
    "header": True,
    "order": "sample",           # rows = sample x data set: "sample" | "dataset"
    "split": "off",              # rows = sample x data set / well: "off" | "below" | "side"
}

# built-in templates; projects and saved templates may still carry the former German names
PRESET_RENAMED = {
    "Median + Anzahl pro Zeitpunkt + Δ": "Median + count per time point + Δ",
    "Median + Anzahl pro Well (je Zeitpunkt)": "Median + count per well (per time point)",
    "Replikate einzeln (Probe × Datensatz)": "Single replicates (sample × data set)",
    "Replikate nacheinander (R1, R2 … je eine Tabelle)": "Replicates one after another (R1, R2 … one table each)",
    "Größenstatistik komplett": "Full size statistics",
    "Pro Well (Kontrolle von Ausreißern)": "Per well (to check for outliers)",
}

PRESETS = [
    dict(DEFAULT, name="Median + count per time point + Δ"),
    dict(DEFAULT, name="Median + count per well (per time point)",
         values=[{"id": "median", "label": ""}, {"id": "count_well", "label": ""}, {"id": "d_count_well", "label": ""}]),
    dict(DEFAULT, name="Single replicates (sample × data set)", rows="sample_ds", tp_columns=False,
         values=[{"id": "median", "label": ""}, {"id": "count", "label": ""}, {"id": "count_well", "label": ""},
                 {"id": "wells", "label": ""}]),
    dict(DEFAULT, name="Replicates one after another (R1, R2 … one table each)", rows="sample_ds",
         tp_columns=False, order="dataset", split="below",
         values=[{"id": "median", "label": ""}, {"id": "count", "label": ""}, {"id": "count_well", "label": ""},
                 {"id": "wells", "label": ""}]),
    dict(DEFAULT, name="Full size statistics", rows="sample_tp", tp_columns=False,
         values=[{"id": v, "label": ""} for v in ("median", "mean", "sd", "sem", "q1", "q3", "min", "max", "count")]),
    dict(DEFAULT, name="Per well (to check for outliers)", rows="well", tp_columns=False,
         values=[{"id": "count", "label": ""}, {"id": "count_field", "label": ""}, {"id": "median", "label": ""}]),
]


def normalize(cfg: dict | None) -> dict:
    out = copy.deepcopy(DEFAULT)
    out.update(copy.deepcopy(cfg or {}))
    out.pop("lang", None)        # column names are always English (older projects: German)
    out["name"] = PRESET_RENAMED.get(out.get("name"), out.get("name"))
    out["values"] = [v for v in out["values"] if v.get("id") in VALUES]
    return out


def value_label(vid, cfg, measure_label="", tp_a="", tp_b=""):
    lab, needs_m, kind = VALUES[vid]
    if kind == "delta" and tp_a and tp_b:
        if lab.startswith("Δ"):
            lab = f"{lab} ({tp_b} − {tp_a})"
        else:
            lab = lab.replace("B/A", f"{tp_b}/{tp_a}")
    if needs_m and cfg.get("unit_in_header") and measure_label and kind in ("size", "delta") \
            and vid not in ("cv", "r_median"):
        lab = f"{lab} {measure_label}"
    return lab


def split_available(cfg) -> bool:
    return cfg.get("rows") in ("sample_ds", "well")


def splitting(cfg) -> bool:
    return split_available(cfg) and cfg.get("split", "off") in ("below", "side")


def available(vid, cfg) -> bool:
    """Δ values need rows = sample (they compare time points of the same sample)."""
    return VALUES[vid][2] != "delta" or cfg.get("rows") == "sample"


# ----------------------------------------------------------------------------------- computation
def _metrics(W: pd.DataFrame, vals: np.ndarray) -> dict:
    v = vals[np.isfinite(vals)] if vals.size else vals
    n = len(W)
    cnt = float(W["Objects"].sum()) if n else 0.0
    fields = float(W["Fields"].sum()) if n else 0.0
    m = {"count": cnt, "count_well": cnt / n if n else np.nan,
         "count_field": cnt / fields if fields else np.nan, "wells": float(n),
         "datasets": float(W["Data set"].nunique()) if n else 0.0}
    if v.size:
        q1, med, q3 = np.percentile(v, [25, 50, 75])
        mean = float(v.mean())
        sd = float(v.std(ddof=1)) if v.size > 1 else np.nan
        m.update({"median": float(med), "mean": mean, "sd": sd,
                  "sem": sd / math.sqrt(v.size) if v.size > 1 else np.nan,
                  "cv": sd / mean * 100 if (v.size > 1 and mean) else np.nan,
                  "min": float(v.min()), "max": float(v.max()), "q1": float(q1), "q3": float(q3)})
    else:
        m.update(dict.fromkeys(["median", "mean", "sd", "sem", "cv", "min", "max", "q1", "q3"], np.nan))
    return m


def _base(project, measure):
    """Well table and object values with Sample / Time point columns (filters and exclusions applied)."""
    tp_of = {d.name: (d.timepoint or d.name) for d in project.active_datasets()}
    W = project.summary("Wells", None, [])
    if len(W):
        W = W.rename(columns={"Group": "Sample"})
        W["Time point"] = W["Data set"].map(tp_of)
    else:
        W = pd.DataFrame(columns=["Data set", "Well", "Sample", "Fields", "Objects", "Time point"])
    O = project.objects()
    if len(O) and measure in O:
        O = pd.DataFrame({"Data set": O["Data set"].to_numpy(), "Well": O["Well"].to_numpy(),
                          "Sample": O["Group"].to_numpy(), "v": O[measure].to_numpy(float)})
        O["Time point"] = O["Data set"].map(tp_of)
    else:
        O = pd.DataFrame(columns=["Data set", "Well", "Sample", "v", "Time point"])
    return W, O


def _agg(W, O, keys):
    """{key tuple: metrics} for the grouping keys."""
    out = {}
    if not len(W):
        return out
    ogroups = {k if isinstance(k, tuple) else (k,): g["v"].to_numpy(float)
               for k, g in O.groupby(keys, sort=False)} if len(O) else {}
    for k, w in W.groupby(keys, sort=False):
        k = k if isinstance(k, tuple) else (k,)
        out[k] = _metrics(w, ogroups.get(k, np.array([])))
    return out


def build_table(project, cfg: dict, measure: str | None) -> pd.DataFrame:
    """Numbers (float) and key columns (text); column names already final."""
    cfg = normalize(cfg)
    groups = [g for g in project.group_order()]
    if cfg["samples"]:
        groups = [g for g in groups if g in cfg["samples"]]
    tps = project.timepoints()
    tp_a = cfg["tp_a"] if cfg["tp_a"] in tps else (tps[0] if tps else "")
    tp_b = cfg["tp_b"] if cfg["tp_b"] in tps else (tps[-1] if tps else "")
    W, O = _base(project, measure)
    W = W[W["Sample"].isin(groups)] if len(W) else W
    O_all = O
    O = O[O["Sample"].isin(groups)] if len(O) else O
    mlabel = project.measure_label(measure) if measure else ""
    K = (lambda k: k)               # names of the key columns (Sample, Time point …)
    vals = [v for v in cfg["values"] if available(v["id"], cfg)
            and not (VALUES[v["id"]][2] == "delta" and (not tp_a or tp_a == tp_b))]   # Δ needs 2 time points
    ctrl = project.control

    def lab(v, tp=None):
        base = v.get("label") or value_label(v["id"], cfg, mlabel, tp_a, tp_b)
        return f"{base} · {tp}" if tp else base

    # control values for "% of control", per context
    W_ctrl = W_all = _base(project, measure)[0]
    def ctrl_metrics(keys, ctx):
        if not ctrl:
            return {}
        w = W_all[W_all["Sample"] == ctrl]
        o = O_all[O_all["Sample"] == ctrl]
        for k, val in zip(keys, ctx):
            w = w[w[k] == val]
            o = o[o[k] == val] if len(o) else o
        return _metrics(w, o["v"].to_numpy(float) if len(o) else np.array([]))

    def pct(vid, m, cm):
        base = {"pct_median": "median", "pct_count_well": "count_well", "pct_count": "count"}[vid]
        a, b = m.get(base, np.nan), cm.get(base, np.nan)
        return a / b * 100 if (b and np.isfinite(a) and np.isfinite(b)) else np.nan

    rows = cfg["rows"]
    records = []
    if rows == "sample":
        per_tp = _agg(W, O, ["Sample", "Time point"])
        pooled = _agg(W, O, ["Sample"])
        ctrl_tp = {tp: ctrl_metrics(["Time point"], [tp]) for tp in tps} if ctrl else {}
        ctrl_pool = ctrl_metrics([], []) if ctrl else {}
        wide = cfg["tp_columns"] and len(tps) > 0
        for g in groups:
            rec = {K("Sample"): g}
            plain = [v for v in vals if VALUES[v["id"]][2] != "delta"]
            if wide:
                order = ([(v, tp) for v in plain for tp in tps] if cfg["tp_order"] == "value"
                         else [(v, tp) for tp in tps for v in plain])
                for v, tp in order:
                    m = per_tp.get((g, tp))
                    if m is None:
                        rec[lab(v, tp)] = np.nan
                    elif VALUES[v["id"]][2] == "pct":
                        rec[lab(v, tp)] = pct(v["id"], m, ctrl_tp.get(tp, {}))
                    else:
                        rec[lab(v, tp)] = m[v["id"]]
            else:
                m = pooled.get((g,), {})
                for v in plain:
                    rec[lab(v)] = pct(v["id"], m, ctrl_pool) if VALUES[v["id"]][2] == "pct" else m.get(v["id"], np.nan)
            ma, mb = per_tp.get((g, tp_a), {}), per_tp.get((g, tp_b), {})
            for v in vals:
                vid = v["id"]
                if VALUES[vid][2] != "delta":
                    continue
                if vid == "d_count":
                    x = mb.get("count", np.nan) - ma.get("count", np.nan)
                elif vid == "d_count_well":
                    x = mb.get("count_well", np.nan) - ma.get("count_well", np.nan)
                elif vid == "d_median":
                    x = mb.get("median", np.nan) - ma.get("median", np.nan)
                elif vid == "r_count":
                    a = ma.get("count", np.nan)
                    x = mb.get("count", np.nan) / a * 100 if a else np.nan
                else:
                    a = ma.get("median", np.nan)
                    x = mb.get("median", np.nan) / a * 100 if a else np.nan
                rec[lab(v)] = x
            records.append(rec)
    else:
        if rows == "sample_tp":
            keys, kcols = ["Sample", "Time point"], ["Sample", "Time point"]
            cctx = ["Time point"]
        elif rows == "sample_ds":
            keys, kcols = ["Sample", "Data set"], ["Sample", "Data set", "Time point"]
            cctx = ["Data set"]
        else:
            keys, kcols = ["Data set", "Well"], ["Data set", "Time point", "Well", "Sample"]
            cctx = ["Data set"]
        agg = _agg(W, O, keys)
        info = W.drop_duplicates(keys).set_index(keys) if len(W) else None
        cache = {}
        order_ds = {d.name: i for i, d in enumerate(project.datasets)}
        order_g = {g: i for i, g in enumerate(groups)}
        order_tp = {t: i for i, t in enumerate(tps)}
        items = list(agg.items())

        def sortkey(item):
            k = dict(zip(keys, item[0]))
            r = info.loc[item[0]] if info is not None else {}
            s = k.get("Sample", r.get("Sample", ""))
            if rows == "sample_ds" and (cfg.get("order") == "dataset" or splitting(cfg)):
                return (order_ds.get(k.get("Data set"), 999), order_g.get(s, 999), 0, "")
            return (order_g.get(s, 999) if rows != "well" else order_ds.get(k.get("Data set"), 999),
                    order_tp.get(k.get("Time point", r.get("Time point", "")), 999)
                    if rows != "well" else order_g.get(s, 999),
                    order_ds.get(k.get("Data set"), 0), str(k.get("Well", "")))
        items.sort(key=sortkey)
        for k, m in items:
            kd = dict(zip(keys, k))
            r = info.loc[k] if info is not None else {}
            rec = {}
            for c in kcols:
                rec[K(c)] = kd.get(c, r.get(c, ""))
            ctx = [kd.get(c, r.get(c, "")) for c in cctx]
            for v in vals:
                if VALUES[v["id"]][2] == "pct":
                    ck = tuple(ctx)
                    if ck not in cache:
                        cache[ck] = ctrl_metrics(cctx, ctx)
                    rec[lab(v)] = pct(v["id"], m, cache[ck])
                else:
                    rec[lab(v)] = m.get(v["id"], np.nan)
            records.append(rec)
    df = pd.DataFrame.from_records(records)
    if splitting(cfg) and len(df):
        return _split(df, cfg, K, project)
    if cfg["transpose"] and len(df):
        df = _transpose(df)
    return df


def _transpose(df):
    first = df.columns[0]
    key_cols = [c for c in df.columns if not pd.api.types.is_numeric_dtype(df[c])]
    idx = df[key_cols].astype(str).agg(" · ".join, axis=1) if len(key_cols) > 1 else df[first].astype(str)
    df = df.drop(columns=key_cols)
    df.index = idx
    return df.T.reset_index().rename(columns={"index": ""})


def _split(df, cfg, K, project):
    """One table per replicate (data set), below each other or side by side, as one sheet.
    The tables themselves are in df.attrs["blocks"] = [(title, table)] (Excel: one sheet each)."""
    ds_col, tp_col = K("Data set"), K("Time point")
    order = [d.name for d in project.datasets]
    names = list(dict.fromkeys(df[ds_col].tolist()))
    names.sort(key=lambda n: order.index(n) if n in order else 999)
    blocks = []
    for n in names:
        b = df[df[ds_col] == n]
        tp = str(b[tp_col].iloc[0]) if tp_col in b and len(b) else ""
        b = b.drop(columns=[c for c in (ds_col, tp_col) if c in b]).reset_index(drop=True)
        if cfg["transpose"] and len(b):
            b = _transpose(b)
        blocks.append((f"{n} · {tp}" if tp and tp != n else str(n), b))
    rows, bold = [], set()
    head = bool(cfg.get("header", True))
    if cfg.get("split") == "side":
        width = [len(b.columns) for _, b in blocks]
        height = max(len(b) for _, b in blocks) + (2 if head else 1)
        rows = [[] for _ in range(height)]
        for bi, (title, b) in enumerate(blocks):
            part = [[title] + [""] * (len(b.columns) - 1)]
            if head:
                part.append([str(c) for c in b.columns])
            part += [list(r) for r in b.itertuples(index=False)]
            part += [[""] * len(b.columns)] * (height - len(part))
            for i, r in enumerate(part):
                rows[i] += r + ([""] if bi < len(blocks) - 1 else [])
        bold = {0, 1} if head else {0}
        ncol = sum(width) + len(blocks) - 1
    else:
        for bi, (title, b) in enumerate(blocks):
            if bi:
                rows.append([])
            bold.add(len(rows))
            rows.append([title])
            if head:
                bold.add(len(rows))
                rows.append([str(c) for c in b.columns])
            rows += [list(r) for r in b.itertuples(index=False)]
        ncol = max(len(r) for r in rows)
    rows = [r + [""] * (ncol - len(r)) for r in rows]
    cols = [_col_name(i) for i in range(ncol)]
    out = pd.DataFrame(rows, columns=cols).astype(object)
    out.attrs.update(grid=True, blocks=blocks, bold_rows=sorted(bold))
    return out


def _col_name(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


# ----------------------------------------------------------------------------------- formatting
def format_number(x, cfg) -> str:
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return cfg.get("empty", "")
    if not isinstance(x, (int, float, np.integer, np.floating)) or isinstance(x, bool):
        return str(x)
    x = float(x)
    if not math.isfinite(x):
        return cfg.get("empty", "")
    d = cfg.get("decimals", -1)
    if d is None or d < 0:
        if x.is_integer() and abs(x) < 1e15:
            s = str(int(x))
        else:
            a = abs(x)
            s = (f"{x:.1f}" if a >= 1e5 else f"{x:.3f}" if a >= 100 else f"{x:.4f}" if a >= 1 else f"{x:.4g}")
            if "e" not in s and "." in s:
                s = s.rstrip("0").rstrip(".")
    else:
        s = f"{x:.{d}f}"
    return s.replace(".", ",") if cfg.get("decimal", ",") == "," else s


def format_table(df: pd.DataFrame, cfg) -> pd.DataFrame:
    cfg = normalize(cfg)
    out = df.copy().astype(object)
    for c in out.columns:
        out[c] = [format_number(x, cfg) for x in df[c]]
    return out


def to_clipboard_text(df: pd.DataFrame, cfg) -> str:
    cfg = normalize(cfg)
    f = format_table(df, cfg)
    lines = []
    if cfg["header"] and not df.attrs.get("grid"):
        lines.append("\t".join(str(c) for c in f.columns))
    grid = bool(df.attrs.get("grid"))
    for row in f.itertuples(index=False):
        line = "\t".join(str(x) for x in row)
        lines.append(line.rstrip("\t") if grid else line)
    return "\n".join(lines)


def write_csv(df: pd.DataFrame, cfg, path):
    cfg = normalize(cfg)
    f = format_table(df, cfg)
    sep = ";" if cfg["decimal"] == "," else ","
    f.to_csv(path, index=False, header=cfg["header"] and not df.attrs.get("grid"), sep=sep,
             encoding="utf-8-sig")


def write_excel(df: pd.DataFrame, cfg, path, sheet="PLATO"):
    """Real numbers in Excel; the number of decimals is applied as cell format (values stay exact)."""
    cfg = normalize(cfg)
    if df.attrs.get("blocks"):
        # one sheet per replicate (real tables for Excel / Prism), plus the overview sheet
        sheets = [(sheet, df, False)]
        used = {sheet[:31].lower()}
        for title, b in df.attrs["blocks"]:
            name = "".join(ch for ch in str(title) if ch not in '[]:*?/\\')[:31] or "Replicate"
            base, i = name, 2
            while name.lower() in used:
                name = f"{base[:28]} {i}"
                i += 1
            used.add(name.lower())
            sheets.append((name, b, True))
    else:
        sheets = [(sheet, df, True)]
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        for name, frame, real in sheets:
            _excel_sheet(xw, frame, cfg, name[:31], header=cfg["header"] and real,
                         bold_rows=() if real else frame.attrs.get("bold_rows", ()))


def _excel_sheet(xw, df, cfg, sheet, header, bold_rows=()):
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    if df.attrs.get("grid"):
        df = df.replace("", None)
    df.to_excel(xw, sheet_name=sheet, index=False, header=header)
    ws = xw.book[sheet]
    for r in bold_rows:
        for c in ws[r + 1]:
            c.font = Font(bold=True)
    d = cfg.get("decimals", -1)
    fmt = "General" if d is None or d < 0 else ("0" if d == 0 else "0." + "0" * d)
    for col in ws.iter_cols(min_row=2 if header else 1):
        for c in col:
            if isinstance(c.value, (int, float)):
                c.number_format = fmt
    if header:
        for c in ws[1]:
            c.font = Font(bold=True)
            c.fill = PatternFill("solid", fgColor="EEF2FA")
        ws.freeze_panes = "B2"
    for i, col in enumerate(ws.iter_cols(min_row=1, max_row=min(ws.max_row, 100)), start=1):
        w = max((len(str(c.value)) for c in col if c.value is not None), default=6)
        ws.column_dimensions[get_column_letter(i)].width = min(max(w + 2, 8), 50)
