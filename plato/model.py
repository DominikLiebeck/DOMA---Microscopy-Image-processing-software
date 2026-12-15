"""Project model: data sets (plates), plate layout (well -> sample), filters and all summaries."""
from __future__ import annotations

import base64
import copy
import gzip
import io
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from . import APP_VERSION
from .incell import ImportResult, read_incell, row_label, well_id
from .stats import describe

PALETTE = ["#3B6FB6", "#E07B39", "#4C9A5B", "#C8443F", "#8E6BBF", "#8C6D5A", "#D77FB3", "#7F7F7F",
           "#B5A642", "#3FA7C4", "#1B3A6B", "#F2B134", "#2E7D32", "#7B1F1F", "#5E35B1", "#00897B"]
UNASSIGNED = ""


# --------------------------------------------------------------------------- measures
@dataclass
class Measure:
    key: str            # column name in the assembled object table
    label: str          # display label incl. unit
    raw: str | None     # raw column (None for derived)
    scaled: bool = True # affected by the decimal divisor
    derived: str = ""   # formula id for derived measures


def pretty_label(raw: str) -> str:
    s = raw.strip()
    m = re.match(r"^(.*?)\s+-\s+(.+)$", s)
    unit = None
    if m:
        s, unit = m.group(1).strip(), m.group(2).strip()
    unit_s = None
    if unit:
        unit_s = (unit.replace("µm2", "µm²").replace("um2", "µm²").replace("µm3", "µm³")
                  .replace("Levels x ", "levels·").replace("levels x ", "levels·"))
    return f"{s} ({unit_s})" if unit_s else s


def unit_of(label: str) -> str:
    m = re.search(r"\(([^()]*)\)\s*$", label)
    return m.group(1) if m else ""


# --------------------------------------------------------------------------- data set
@dataclass
class Dataset:
    name: str
    source: str
    objects_raw: pd.DataFrame           # Row, Col, Well, Field, Target, _n, raw measures
    measures_raw: list[str]
    duplicates: dict[str, str]
    object_set: str
    rows: int = 8
    cols: int = 12
    divisor: float = 1.0
    detected_divisor: float = 1.0
    fields_per_well: int = 1
    imaged_wells: list[str] = field(default_factory=list)
    well_summary: pd.DataFrame | None = None
    include: bool = True
    layout: dict[str, str] = field(default_factory=dict)       # well -> group
    excluded_wells: set[str] = field(default_factory=set)
    notes: str = ""
    report: list[str] = field(default_factory=list)
    other_object_sets: list[str] = field(default_factory=list)
    timepoint: str = ""                 # e.g. "48h" (parsed from the file name, editable)

    @classmethod
    def from_import(cls, res: ImportResult, object_set: str | None = None, name: str | None = None):
        osn = object_set or next(iter(res.object_sets))
        o = res.object_sets[osn]
        wells = set(o.data["Well"])
        if res.well_summary is not None:
            wells |= set(res.well_summary["Well"])
        if res.block_summary is not None:
            wells |= set(res.block_summary["Well"])
        return cls(name=name or res.path.stem, source=str(res.path), objects_raw=o.data.copy(),
                   measures_raw=list(o.measures), duplicates=dict(o.duplicates), object_set=osn,
                   rows=res.rows, cols=res.cols, divisor=res.detected_divisor,
                   detected_divisor=res.detected_divisor, fields_per_well=res.max_field,
                   imaged_wells=sorted(wells, key=_well_sort_key), well_summary=res.well_summary,
                   report=list(res.report), other_object_sets=[k for k in res.object_sets if k != osn],
                   timepoint=timepoint_from_name(res.path.stem))

    def group_of(self, well):
        return self.layout.get(well, UNASSIGNED)


def timepoint_from_name(stem: str) -> str:
    """'20261012_R1_48hpi' -> '48h', 'R2_65h' -> '65h', 'day3' -> 'd3'."""
    m = re.search(r"(?<![A-Za-z0-9])(\d+(?:[.,]\d+)?)\s*h(?:pi|rs?|ours?)?(?![A-Za-z])", stem, re.I)
    if m:
        return m.group(1).replace(",", ".") + "h"
    m = re.search(r"(?<![A-Za-z])(?:d|day)\s*(\d+)(?![0-9])", stem, re.I)
    return f"d{m.group(1)}" if m else ""


def timepoint_key(tp: str):
    m = re.match(r"^\s*(d(?:ay)?\s*)?(\d+(?:\.\d+)?)\s*(h|d)?", tp or "", re.I)
    if not m:
        return (1, 0.0, tp or "")
    days = bool(m.group(1)) or (m.group(3) or "").lower() == "d"
    v = float(m.group(2)) * (24 if days else 1)
    return (0, v, tp)


def _well_sort_key(w):
    m = re.match(r"([A-Z]+)(\d+)", w)
    return (len(m.group(1)), m.group(1), int(m.group(2))) if m else (9, w, 0)


@dataclass
class Group:
    name: str
    color: str
    include: bool = True


@dataclass
class Filter:
    measure: str
    lo: float | None = None
    hi: float | None = None
    enabled: bool = True

    def describe(self, label):
        a = "−∞" if self.lo is None else f"{self.lo:g}"
        b = "∞" if self.hi is None else f"{self.hi:g}"
        return f"{a} ≤ {label} ≤ {b}"


# --------------------------------------------------------------------------- project
STAT_LEVELS = ["Objects", "Fields", "Wells", "Groups per data set", "Groups (all data sets)", "Data sets"]


class Project:
    def __init__(self):
        self.datasets: list[Dataset] = []
        self.groups: list[Group] = []
        self.control: str | None = None
        self.filters: list[Filter] = []
        self.hide_duplicates = True
        self.derived_enabled = True
        self.path: Path | None = None
        self.graph_settings: dict = {}
        self.ui: dict = {}
        self._version = 0
        self._cache = {}

    # ------------------------------------------------------------- change tracking
    def touch(self):
        self._version += 1
        self._cache.clear()

    @property
    def version(self):
        return self._version

    # ------------------------------------------------------------- data sets
    def add_import(self, res: ImportResult, object_set=None, name=None) -> Dataset:
        ds = Dataset.from_import(res, object_set, name)
        base, k = ds.name, 2
        while any(d.name == ds.name for d in self.datasets):
            ds.name = f"{base} ({k})"
            k += 1
        self.datasets.append(ds)
        self.touch()
        return ds

    def add_file(self, path, object_set=None, name=None) -> Dataset:
        return self.add_import(read_incell(path), object_set, name)

    def dataset(self, name) -> Dataset | None:
        for d in self.datasets:
            if d.name == name:
                return d
        return None

    def active_datasets(self):
        return [d for d in self.datasets if d.include]

    # ------------------------------------------------------------- groups
    def group(self, name) -> Group | None:
        for g in self.groups:
            if g.name == name:
                return g
        return None

    def ensure_group(self, name) -> Group:
        g = self.group(name)
        if g is None:
            used = {x.color for x in self.groups}
            color = next((c for c in PALETTE if c not in used), PALETTE[len(self.groups) % len(PALETTE)])
            g = Group(name, color)
            self.groups.append(g)
            self.touch()
        return g

    def rename_group(self, old, new):
        g = self.group(old)
        if g is None or not new or (new != old and self.group(new)):
            return False
        g.name = new
        for d in self.datasets:
            for w, v in list(d.layout.items()):
                if v == old:
                    d.layout[w] = new
        if self.control == old:
            self.control = new
        self.touch()
        return True

    def remove_group(self, name):
        self.groups = [g for g in self.groups if g.name != name]
        for d in self.datasets:
            d.layout = {w: v for w, v in d.layout.items() if v != name}
        if self.control == name:
            self.control = None
        self.touch()

    def group_order(self, only_included=True, with_data=True):
        used = set()
        if with_data:
            for d in self.active_datasets():
                used |= set(d.layout.values())
        return [g.name for g in self.groups
                if (g.include or not only_included) and (not with_data or g.name in used)]

    def color(self, name):
        g = self.group(name)
        return g.color if g else "#999999"

    def assign(self, ds: Dataset, wells, group):
        if group:
            self.ensure_group(group)
        for w in wells:
            if group:
                ds.layout[w] = group
            else:
                ds.layout.pop(w, None)
        self.touch()

    def cleanup_groups(self):
        """Remove groups that are used nowhere."""
        used = set()
        for d in self.datasets:
            used |= set(d.layout.values())
        self.groups = [g for g in self.groups if g.name in used]
        self.touch()

    # ------------------------------------------------------------- measures
    def measures(self) -> list[Measure]:
        if "measures" in self._cache:
            return self._cache["measures"]
        seen, out = set(), []
        for d in self.datasets:
            for m in d.measures_raw:
                if m in seen:
                    continue
                seen.add(m)
                if self.hide_duplicates and m in d.duplicates:
                    continue
                out.append(Measure(key=m, label=pretty_label(m), raw=m))
        if self.derived_enabled:
            raws = [m.raw for m in out]
            dxa = next((r for r in raws if "dxa" in r.lower()), None)
            area = next((r for r in raws if r.lower().startswith("area")), None)
            if dxa and area:
                out.append(Measure(key="Mean intensity (DxA/Area)", label="Mean intensity (levels)",
                                   raw=None, derived="dxa/area"))
            if area:
                out.append(Measure(key="Equivalent diameter", label="Equivalent diameter (µm)", raw=None,
                                   derived="eqdiam"))
        self._cache["measures"] = out
        return out

    def measure(self, key) -> Measure | None:
        for m in self.measures():
            if m.key == key:
                return m
        return None

    def measure_label(self, key):
        m = self.measure(key)
        return m.label if m else key

    def default_measure(self):
        ms = self.measures()
        for m in ms:
            if m.raw and m.raw.lower().startswith("area"):
                return m.key
        return ms[0].key if ms else None

    # ------------------------------------------------------------- assembled objects
    def objects(self, include_filtered=False) -> pd.DataFrame:
        """All objects of the included data sets with scaled measures, group and status."""
        key = ("objects", include_filtered)
        if key in self._cache:
            return self._cache[key]
        ms = self.measures()
        frames = []
        for d in self.active_datasets():
            o = d.objects_raw
            df = pd.DataFrame({
                "Data set": d.name, "Well": o["Well"].to_numpy(), "Row": o["Row"].to_numpy(),
                "Col": o["Col"].to_numpy(), "Field": o["Field"].to_numpy(), "Object": o["Target"].to_numpy(),
            })
            df["Group"] = df["Well"].map(lambda w, d=d: d.layout.get(w, UNASSIGNED))
            df["Well excluded"] = df["Well"].isin(d.excluded_wells)
            df["_n"] = o["_n"].to_numpy()
            div = d.divisor or 1.0
            for m in ms:
                if m.raw:
                    df[m.key] = (o[m.raw].to_numpy(dtype=float) / div) if m.raw in o else np.nan
            area = next((m.raw for m in ms if m.raw and m.raw.lower().startswith("area")), None)
            for m in ms:
                if m.derived == "dxa/area":
                    dxa = next(x.raw for x in ms if x.raw and "dxa" in x.raw.lower())
                    with np.errstate(divide="ignore", invalid="ignore"):
                        df[m.key] = o[dxa].to_numpy(float) / o[area].to_numpy(float)
                elif m.derived == "eqdiam":
                    df[m.key] = 2 * np.sqrt(np.clip(o[area].to_numpy(float) / div, 0, None) / math.pi)
            frames.append(df)
        if frames:
            df = pd.concat(frames, ignore_index=True)
        else:
            df = pd.DataFrame(columns=["Data set", "Well", "Row", "Col", "Field", "Object", "Group",
                                       "Well excluded", "_n"] + [m.key for m in ms])
        passed = np.ones(len(df), bool)
        for f in self.filters:
            if not f.enabled or f.measure not in df:
                continue
            v = df[f.measure].to_numpy(float)
            if f.lo is not None:
                passed &= v >= f.lo
            if f.hi is not None:
                passed &= v <= f.hi
        df["Passes filter"] = passed
        if not include_filtered:
            df = df[passed & ~df["Well excluded"].to_numpy(bool)].reset_index(drop=True)
        self._cache[key] = df
        return df

    def well_index(self) -> pd.DataFrame:
        """Every imaged well of every included data set (also wells without objects)."""
        recs = []
        for d in self.active_datasets():
            for w in d.imaged_wells:
                m = re.match(r"([A-Z]+)(\d+)", w)
                recs.append({"Data set": d.name, "Well": w, "Group": d.layout.get(w, UNASSIGNED),
                             "Excluded": w in d.excluded_wells, "Fields": d.fields_per_well,
                             "Row": _row_num(m.group(1)), "Col": int(m.group(2))})
        return pd.DataFrame(recs, columns=["Data set", "Well", "Group", "Excluded", "Fields", "Row", "Col"])

    # ------------------------------------------------------------- summaries
    def summary(self, level: str, measure: str | None, stat_cols, normalize=False) -> pd.DataFrame:
        """Summary table at the requested level (see STAT_LEVELS)."""
        obj = self.objects()
        mcol = measure if (measure and measure in obj) else None

        def stats_for(vals):
            d = describe(vals)
            return {k: d[k] for k in stat_cols}

        def prefix(rec):
            return {f"{k}": v for k, v in rec.items()}

        if level == "Objects":
            cols = ["Data set", "Well", "Group", "Field", "Object"] + [m.key for m in self.measures()]
            return obj[cols].copy()

        wells = self.well_index()
        wells = wells[~wells["Excluded"]]
        n_by_well = obj.groupby(["Data set", "Well"])["_n"].sum()

        if level == "Fields":
            recs = []
            g = {k: v for k, v in obj.groupby(["Data set", "Well", "Field"])} if len(obj) else {}
            for _, w in wells.iterrows():
                for f in range(1, int(w["Fields"]) + 1):
                    sub = g.get((w["Data set"], w["Well"], f))
                    vals = sub[mcol].to_numpy() if (sub is not None and mcol) else []
                    rec = {"Data set": w["Data set"], "Well": w["Well"], "Group": w["Group"], "Field": f,
                           "Objects": float(sub["_n"].sum()) if sub is not None else 0.0}
                    if mcol:
                        rec.update(stats_for(vals))
                    recs.append(rec)
            return _frame(recs)

        if level == "Wells":
            recs = []
            g = {k: v for k, v in obj.groupby(["Data set", "Well"])} if len(obj) else {}
            for _, w in wells.iterrows():
                sub = g.get((w["Data set"], w["Well"]))
                n = float(sub["_n"].sum()) if sub is not None else 0.0
                rec = {"Data set": w["Data set"], "Well": w["Well"], "Group": w["Group"],
                       "Fields": int(w["Fields"]), "Objects": n,
                       "Objects / field": n / w["Fields"] if w["Fields"] else np.nan}
                if mcol:
                    rec.update(stats_for(sub[mcol].to_numpy() if sub is not None else []))
                recs.append(rec)
            df = _frame(recs)
            if normalize and self.control and len(df):
                self._normalize(df, ["Data set"], ["Objects", "Objects / field"] +
                                [c for c in ("Mean", "Median") if c in df])
            return df

        if level in ("Groups per data set", "Groups (all data sets)", "Data sets"):
            wl = self.summary("Wells", mcol, ["Median", "Mean"] if mcol else [])
            if level == "Groups per data set":
                keys = ["Data set", "Group"]
            elif level == "Groups (all data sets)":
                keys = ["Group"]
            else:
                keys = ["Data set"]
            wl_use = wl if level == "Data sets" else wl[wl["Group"] != UNASSIGNED]
            ob_use = obj if level == "Data sets" else obj[obj["Group"] != UNASSIGNED]
            ob_groups = {k if isinstance(k, tuple) else (k,): v for k, v in ob_use.groupby(keys)} if len(ob_use) else {}
            recs = []
            for k, sub_w in wl_use.groupby(keys, sort=False):
                k = k if isinstance(k, tuple) else (k,)
                sub_o = ob_groups.get(k)
                rec = dict(zip(keys, k))
                if level == "Groups (all data sets)":
                    rec["Data sets"] = sub_w["Data set"].nunique()
                rec["Wells"] = len(sub_w)
                rec["Objects"] = float(sub_w["Objects"].sum())
                rec["Objects / well (mean)"] = sub_w["Objects"].mean()
                rec["Objects / well (SD)"] = sub_w["Objects"].std(ddof=1) if len(sub_w) > 1 else np.nan
                rec["Objects / field"] = sub_w["Objects"].sum() / sub_w["Fields"].sum() if sub_w["Fields"].sum() else np.nan
                if mcol:
                    rec.update(stats_for(sub_o[mcol].to_numpy() if sub_o is not None else []))
                    rec["Mean of well medians"] = sub_w["Median"].mean()
                    rec["SD of well medians"] = sub_w["Median"].std(ddof=1) if sub_w["Median"].notna().sum() > 1 else np.nan
                    if level == "Groups (all data sets)":
                        rep = []
                        if sub_o is not None:
                            rep = sub_o.groupby("Data set")[mcol].median().to_numpy()
                        rec["Mean of replicate medians"] = np.mean(rep) if len(rep) else np.nan
                        rec["SEM of replicate medians"] = (np.std(rep, ddof=1) / math.sqrt(len(rep))
                                                           if len(rep) > 1 else np.nan)
                recs.append(rec)
            df = _frame(recs)
            if len(df) and "Group" in df:
                order = {g.name: i for i, g in enumerate(self.groups)}
                df["_o"] = df["Group"].map(lambda x: order.get(x, 999))
                sort = ["_o"] if "Data set" not in df else ["Data set", "_o"]
                if "Data set" in df:
                    dorder = {d.name: i for i, d in enumerate(self.datasets)}
                    df["_d"] = df["Data set"].map(dorder)
                    sort = ["_d", "_o"]
                df = df.sort_values(sort).drop(columns=[c for c in ("_o", "_d") if c in df]).reset_index(drop=True)
                df = df[df["Group"].map(lambda x: (self.group(x).include if self.group(x) else True))]
            if normalize and self.control and level == "Groups per data set" and len(df):
                self._normalize(df, ["Data set"], ["Objects / well (mean)", "Objects / field"] +
                                [c for c in ("Mean", "Median", "Mean of well medians") if c in df])
            return df.reset_index(drop=True)
        raise ValueError(level)

    def _normalize(self, df, by, cols):
        for c in cols:
            if c not in df:
                continue
            ref = df[df["Group"] == self.control].groupby(by)[c].mean()
            key = df[by[0]] if len(by) == 1 else list(zip(*[df[b] for b in by]))
            refv = pd.Series(key).map(ref).to_numpy(float)
            with np.errstate(divide="ignore", invalid="ignore"):
                df[f"{c} (% of {self.control})"] = df[c].to_numpy(float) / refv * 100

    # ------------------------------------------------------------- replicate / graph values
    VALUE_KINDS = ["Median", "Mean", "Objects per well", "Objects per field", "Total objects"]

    def values(self, level: str, measure: str | None, kind: str = "Median", normalize=False) -> pd.DataFrame:
        """Long table of values for graphs / tests.

        level 'objects'    one row per object (value = measure)
              'wells'      one row per well   (value = kind of the well)
              'replicates' one row per data set x group (value = kind of the group in that data set)
        Columns: Data set, Group, Well (if any), Value
        """
        groups = self.group_order()
        if level == "objects":
            o = self.objects()
            o = o[o["Group"].isin(groups)]
            df = pd.DataFrame({"Data set": o["Data set"], "Group": o["Group"], "Well": o["Well"],
                               "Value": o[measure] if measure in o else np.nan})
        elif level == "wells":
            w = self.summary("Wells", measure, ["Median", "Mean"])
            w = w[w["Group"].isin(groups)]
            col = {"Median": "Median", "Mean": "Mean", "Objects per well": "Objects",
                   "Objects per field": "Objects / field", "Total objects": "Objects"}[kind]
            df = pd.DataFrame({"Data set": w["Data set"], "Group": w["Group"], "Well": w["Well"],
                               "Value": w[col] if col in w else np.nan})
        elif level == "replicates":
            if kind in ("Median", "Mean"):
                o = self.objects()
                o = o[o["Group"].isin(groups)]
                agg = o.groupby(["Data set", "Group"])[measure].agg("median" if kind == "Median" else "mean")
                df = agg.rename("Value").reset_index()
            else:
                w = self.summary("Wells", None, [])
                w = w[w["Group"].isin(groups)]
                if kind == "Objects per well":
                    agg = w.groupby(["Data set", "Group"])["Objects"].mean()
                elif kind == "Total objects":
                    agg = w.groupby(["Data set", "Group"])["Objects"].sum()
                else:
                    s = w.groupby(["Data set", "Group"])[["Objects", "Fields"]].sum()
                    agg = s["Objects"] / s["Fields"].replace(0, np.nan)
                df = agg.rename("Value").reset_index()
            df["Well"] = ""
        else:
            raise ValueError(level)
        df = df.reset_index(drop=True)
        if normalize and self.control:
            if level == "objects":
                ref = df[df["Group"] == self.control].groupby("Data set")["Value"].median()
            else:
                ref = df[df["Group"] == self.control].groupby("Data set")["Value"].mean()
            with np.errstate(divide="ignore", invalid="ignore"):
                df["Value"] = df["Value"].to_numpy(float) / df["Data set"].map(ref).to_numpy(float) * 100
        order = {g: i for i, g in enumerate(groups)}
        dorder = {d.name: i for i, d in enumerate(self.datasets)}
        df["_g"] = df["Group"].map(order)
        df["_d"] = df["Data set"].map(dorder)
        return df.sort_values(["_g", "_d"], kind="stable").drop(columns=["_g", "_d"]).reset_index(drop=True)

    def timepoints(self):
        tps = {d.timepoint or d.name for d in self.active_datasets()}
        return sorted(tps, key=timepoint_key)

    def timecourse(self, measure) -> pd.DataFrame:
        """One row per sample x time point (data sets of the same time point are pooled).
        Columns: Sample, Time point, Data sets, Wells, Objects, Objects / well, Median, Mean"""
        obj = self.objects()
        wl = self.summary("Wells", None, [])
        recs = []
        tp_of = {d.name: (d.timepoint or d.name) for d in self.active_datasets()}
        if len(wl):
            wl = wl[wl["Group"] != UNASSIGNED].copy()
            wl["TP"] = wl["Data set"].map(tp_of)
        if len(obj):
            obj = obj[obj["Group"] != UNASSIGNED].copy()
            obj["TP"] = obj["Data set"].map(tp_of)
        for g in self.group_order():
            for tp in self.timepoints():
                w = wl[(wl["Group"] == g) & (wl["TP"] == tp)] if len(wl) else wl
                if not len(w):
                    continue
                o = obj[(obj["Group"] == g) & (obj["TP"] == tp)] if len(obj) else obj
                v = o[measure].to_numpy(float) if (measure and len(o)) else np.array([])
                v = v[np.isfinite(v)]
                recs.append({"Sample": g, "Time point": tp, "Data sets": w["Data set"].nunique(),
                             "Wells": len(w), "Objects": float(w["Objects"].sum()),
                             "Objects / well": float(w["Objects"].mean()),
                             "Median": float(np.median(v)) if v.size else np.nan,
                             "Mean": float(v.mean()) if v.size else np.nan})
        return pd.DataFrame(recs, columns=["Sample", "Time point", "Data sets", "Wells", "Objects",
                                           "Objects / well", "Median", "Mean"])

    def replicate_table(self, measure, kind, normalize=False) -> pd.DataFrame:
        v = self.values("replicates", measure, kind, normalize)
        groups = [g for g in self.group_order() if g in set(v["Group"])]
        t = v.pivot_table(index="Data set", columns="Group", values="Value", aggfunc="first")
        t = t.reindex(columns=groups)
        t = t.reindex([d.name for d in self.active_datasets() if d.name in t.index])
        return t

    def column_table(self, level, measure, kind="Median", normalize=False,
                     by_dataset=False) -> pd.DataFrame:
        """Prism 'column' table: one column per group with all individual values.
        by_dataset: one column per data set x group, replicate by replicate
        (R1 · A, R1 · B …, R2 · A, R2 · B …)."""
        v = self.values(level, measure, kind, normalize)
        cols = {}
        if by_dataset and "Data set" in v:
            for d in [d.name for d in self.active_datasets()]:
                for g in self.group_order():
                    sel = v.loc[(v["Data set"] == d) & (v["Group"] == g), "Value"]
                    if len(sel):
                        cols[f"{d} · {g}"] = sel.reset_index(drop=True)
            return pd.DataFrame(cols)
        for g in self.group_order():
            cols[g] = v.loc[v["Group"] == g, "Value"].reset_index(drop=True)
        return pd.DataFrame(cols)

    # ------------------------------------------------------------- persistence
    def state(self, with_data=True) -> dict:
        ds = []
        for d in self.datasets:
            rec = {"name": d.name, "source": d.source, "measures_raw": d.measures_raw,
                   "duplicates": d.duplicates, "object_set": d.object_set, "rows": d.rows, "cols": d.cols,
                   "divisor": d.divisor, "detected_divisor": d.detected_divisor,
                   "fields_per_well": d.fields_per_well, "imaged_wells": d.imaged_wells, "include": d.include,
                   "layout": d.layout, "excluded_wells": sorted(d.excluded_wells), "notes": d.notes,
                   "report": d.report, "other_object_sets": d.other_object_sets, "timepoint": d.timepoint}
            if with_data:
                rec["objects"] = _df_to_b64(d.objects_raw)
                rec["well_summary"] = _df_to_b64(d.well_summary) if d.well_summary is not None else None
            ds.append(rec)
        return {"app": "PLATO", "version": APP_VERSION, "datasets": ds,
                "groups": [{"name": g.name, "color": g.color, "include": g.include} for g in self.groups],
                "control": self.control,
                "filters": [{"measure": f.measure, "lo": f.lo, "hi": f.hi, "enabled": f.enabled} for f in self.filters],
                "hide_duplicates": self.hide_duplicates, "derived_enabled": self.derived_enabled,
                "graph": self.graph_settings, "ui": self.ui}

    def data_map(self):
        """References to the (immutable) object tables, used by undo snapshots."""
        return {d.name: (d.objects_raw, d.well_summary) for d in self.datasets}

    def apply_state(self, s: dict, data_map: dict | None = None):
        """Restore a state. Without embedded data (undo snapshots) the object tables come from data_map
        (name -> (objects, well_summary)) or from the current data sets."""
        old = {d.name: (d.objects_raw, d.well_summary) for d in self.datasets}
        old_by_source = {}
        for d in self.datasets:
            old_by_source.setdefault((d.source, d.object_set), (d.objects_raw, d.well_summary))
        if data_map:
            old.update(data_map)
        dss = []
        for r in s.get("datasets", []):
            if "objects" in r and r["objects"] is not None:
                objs = _b64_to_df(r["objects"])
                ws = _b64_to_df(r["well_summary"]) if r.get("well_summary") else None
            else:
                src = old.get(r["name"]) or old_by_source.get((r["source"], r["object_set"]))
                if src is None:
                    continue
                objs, ws = src
            dss.append(Dataset(name=r["name"], source=r["source"], objects_raw=objs,
                               measures_raw=r["measures_raw"], duplicates=r.get("duplicates", {}),
                               object_set=r["object_set"], rows=r["rows"], cols=r["cols"],
                               divisor=r["divisor"], detected_divisor=r.get("detected_divisor", r["divisor"]),
                               fields_per_well=r["fields_per_well"], imaged_wells=r["imaged_wells"],
                               well_summary=ws, include=r.get("include", True), layout=dict(r.get("layout", {})),
                               excluded_wells=set(r.get("excluded_wells", [])), notes=r.get("notes", ""),
                               report=r.get("report", []), other_object_sets=r.get("other_object_sets", []),
                               timepoint=r.get("timepoint", "")))
        self.datasets = dss
        self.groups = [Group(g["name"], g["color"], g.get("include", True)) for g in s.get("groups", [])]
        self.control = s.get("control")
        self.filters = [Filter(f["measure"], f.get("lo"), f.get("hi"), f.get("enabled", True))
                        for f in s.get("filters", [])]
        self.hide_duplicates = s.get("hide_duplicates", True)
        self.derived_enabled = s.get("derived_enabled", True)
        self.graph_settings = s.get("graph", {})
        self.ui = s.get("ui", {})
        self.touch()

    def save(self, path):
        path = Path(path)
        data = json.dumps(self.state(True), ensure_ascii=False).encode("utf-8")
        tmp = path.with_suffix(path.suffix + ".tmp")
        with gzip.open(tmp, "wb", compresslevel=6) as f:
            f.write(data)
        tmp.replace(path)
        self.path = path

    @classmethod
    def load(cls, path):
        path = Path(path)
        raw = path.read_bytes()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        p = cls()
        p.apply_state(json.loads(raw.decode("utf-8")))
        p.path = path
        return p

    # ------------------------------------------------------------- layout templates
    def layout_template(self, ds: Dataset) -> dict:
        return {"plato_layout": 1, "rows": ds.rows, "cols": ds.cols, "layout": ds.layout,
                "excluded_wells": sorted(ds.excluded_wells),
                "groups": [{"name": g.name, "color": g.color} for g in self.groups if g.name in set(ds.layout.values())]}

    def apply_template(self, ds: Dataset, t: dict):
        for g in t.get("groups", []):
            gg = self.ensure_group(g["name"])
            gg.color = g.get("color", gg.color)
        ds.layout = dict(t.get("layout", {}))
        ds.excluded_wells = set(t.get("excluded_wells", []))
        self.touch()


def _row_num(letters):
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _frame(recs):
    return pd.DataFrame.from_records(recs) if recs else pd.DataFrame()


def _df_to_b64(df):
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return base64.b64encode(gzip.compress(buf.getvalue().encode("utf-8"))).decode("ascii")


def _b64_to_df(s):
    return pd.read_csv(io.BytesIO(gzip.decompress(base64.b64decode(s))))
