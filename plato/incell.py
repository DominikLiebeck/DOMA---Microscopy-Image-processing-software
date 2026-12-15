"""Reader for IN Cell Developer / IN Cell Analyzer exports (.xls, .xlsx, .csv, tab text).

Typical layout of an export workbook
------------------------------------
* "Well summary"   Section | Target Set | Sum           (one row per well,   "A - 1")
* "Block summary"  Section | Target Set | Sum           (one row per field,  "A - 1 (fld 3)")
* "<Target set>"   Section | Target | <measure> ...     (one row per object, e.g. "Cells")
  The row above the header holds the channel of every measure column ("Ch 1").

Known export quirk
------------------
When the export runs on a PC with German number format, the decimal point of values
written with three decimals is lost: 197.151 µm² arrives as 197151. The quirk is detected
from the summary sheets (Sum = 1000 x object count) and corrected by a divisor (default 1000)
that the user can change per data set.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

SECTION_RE = re.compile(r"^\s*([A-Za-z]{1,2})\s*-\s*(\d{1,3})\s*(?:\(\s*fld\s*(\d+)\s*\))?\s*$")
ROW_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def row_index(letters: str) -> int:
    """'A' -> 0, 'P' -> 15, 'AA' -> 26."""
    letters = letters.upper()
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def row_label(i: int) -> str:
    s = ""
    i += 1
    while i > 0:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def well_id(row: int, col: int) -> str:
    return f"{row_label(row)}{col:02d}"


def parse_section(text):
    """'A - 1 (fld 3)' -> (row=0, col=1, field=3); returns None if not a section."""
    if text is None:
        return None
    m = SECTION_RE.match(str(text))
    if not m:
        return None
    fld = int(m.group(3)) if m.group(3) else None
    return row_index(m.group(1)), int(m.group(2)), fld


# --------------------------------------------------------------------------- raw sheets
def _cell(v):
    if v is None:
        return None
    if isinstance(v, float) and np.isnan(v):
        return None
    if isinstance(v, str):
        v = v.strip()
        return v if v else None
    return v


def _read_sheets(path: Path) -> dict[str, list[list]]:
    """Return {sheet name: rows (lists of cell values)} for xls / xlsx / csv / txt."""
    suf = path.suffix.lower()
    if suf in (".xls", ".xlsx", ".xlsm"):
        head = path.read_bytes()[:8]
        if head.startswith(b"\xd0\xcf\x11\xe0"):            # real BIFF .xls (OLE container)
            import xlrd
            book = xlrd.open_workbook(str(path), on_demand=True)
            out = {}
            for sh in book.sheets():
                out[sh.name] = [[_cell(v) for v in sh.row_values(r)] for r in range(sh.nrows)]
            return out
        if head.startswith(b"PK"):                            # xlsx (zip)
            import openpyxl
            wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
            out = {}
            for ws in wb.worksheets:
                out[ws.title] = [[_cell(v) for v in row] for row in ws.iter_rows(values_only=True)]
            wb.close()
            return out
        # some instruments write tab separated text with an .xls extension
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    sample = text[:5000]
    delim = "\t" if sample.count("\t") >= sample.count(";") and sample.count("\t") >= sample.count(",") else (
        ";" if sample.count(";") >= sample.count(",") else ",")
    rows = []
    for r in csv.reader(io.StringIO(text), delimiter=delim):
        rows.append([_cell(_num(v)) for v in r])
    return {path.stem: rows}


def _num(v):
    if v is None:
        return None
    s = str(v).strip()
    if s == "":
        return None
    try:
        return float(s)
    except ValueError:
        try:
            return float(s.replace(",", "."))
        except ValueError:
            return s


def _find_header(rows, first_label="Section"):
    for i, r in enumerate(rows[:30]):
        for j, v in enumerate(r):
            if isinstance(v, str) and v.strip().lower() == first_label.lower():
                return i, j
    return None


# --------------------------------------------------------------------------- result types
@dataclass
class ObjectSet:
    name: str                       # e.g. "Cells"
    data: pd.DataFrame              # Row, Col, Well, Field, Target + raw measure columns
    measures: list[str]             # raw measure column names
    channels: dict[str, str] = field(default_factory=dict)
    count_col: str | None = None    # "Count" column, if present
    duplicates: dict[str, str] = field(default_factory=dict)   # measure -> identical measure


@dataclass
class ImportResult:
    path: Path
    object_sets: dict[str, ObjectSet]
    well_summary: pd.DataFrame | None      # Well, Row, Col, Sum (raw)
    block_summary: pd.DataFrame | None     # Well, Row, Col, Field, Sum (raw)
    detected_divisor: float
    max_field: int
    rows: int
    cols: int
    report: list[str]


def _sheet_to_objects(name, rows):
    hdr = _find_header(rows)
    if hdr is None:
        return None
    hi, hj = hdr
    header = rows[hi]
    # contiguous header block
    cols = []
    for j in range(hj, len(header)):
        h = header[j]
        if h is None:
            break
        cols.append((j, str(h).strip()))
    if not any(h.lower() == "target" for _, h in cols):
        return None
    chan_row = rows[hi - 1] if hi > 0 else []
    recs = []
    for r in rows[hi + 1:]:
        if hj >= len(r):
            continue
        sec = parse_section(r[hj])
        if sec is None:
            continue
        rec = {"_row": sec[0], "_col": sec[1], "_fld": sec[2] or 1}
        for j, h in cols[1:]:
            rec[h] = r[j] if j < len(r) else None
        recs.append(rec)
    if not recs:
        return None
    df = pd.DataFrame.from_records(recs)
    measures, channels, count_col = [], {}, None
    for j, h in cols[1:]:
        if h.lower() == "target":
            continue
        s = pd.to_numeric(df[h], errors="coerce")
        df[h] = s
        if s.notna().sum() == 0:
            continue                                        # empty column (e.g. target set name)
        if h.lower() in ("line", "column", "row", "col", "well", "field"):
            continue                                        # helper columns of edited files
        if h.lower() == "count":
            count_col = h
            continue
        measures.append(h)
        if j < len(chan_row) and chan_row[j] is not None:
            channels[h] = str(chan_row[j])
    tgt = [h for _, h in cols if h.lower() == "target"][0]
    out = pd.DataFrame({
        "Row": df["_row"].astype(int),
        "Col": df["_col"].astype(int),
        "Field": df["_fld"].astype(int),
        "Target": pd.to_numeric(df[tgt], errors="coerce").fillna(0).astype(int),
    })
    out.insert(2, "Well", [well_id(a, b) for a, b in zip(out["Row"], out["Col"])])
    for m in measures:
        out[m] = df[m].astype(float).to_numpy()
    out["_n"] = df[count_col].fillna(1).astype(float).to_numpy() if count_col else 1.0
    dups = {}
    for i, a in enumerate(measures):
        for b in measures[:i]:
            if b not in dups and np.allclose(out[a].to_numpy(), out[b].to_numpy(), equal_nan=True):
                dups[a] = b
                break
    return ObjectSet(name=name, data=out, measures=measures, channels=channels,
                     count_col=count_col, duplicates=dups)


def _sheet_to_summary(rows):
    hdr = _find_header(rows)
    if hdr is None:
        return None
    hi, hj = hdr
    header = rows[hi]
    if hj + 1 >= len(header) or str(header[hj + 1]).strip().lower() != "target set":
        return None
    sum_j = None
    for j in range(hj + 2, len(header)):
        if header[j] is not None:
            sum_j = j
            break
    if sum_j is None:
        return None
    recs = []
    for r in rows[hi + 1:]:
        sec = parse_section(r[hj] if hj < len(r) else None)
        if sec is None:
            continue
        v = r[sum_j] if sum_j < len(r) else None
        recs.append({"Row": sec[0], "Col": sec[1], "Field": sec[2], "Sum": _num(v)})
    if not recs:
        return None
    df = pd.DataFrame.from_records(recs)
    df["Sum"] = pd.to_numeric(df["Sum"], errors="coerce")
    df.insert(2, "Well", [well_id(a, b) for a, b in zip(df["Row"], df["Col"])])
    return df


def read_incell(path) -> ImportResult:
    path = Path(path)
    sheets = _read_sheets(path)
    object_sets, well_sum, block_sum, report = {}, None, None, []
    for name, rows in sheets.items():
        if not rows:
            continue
        osd = _sheet_to_objects(name, rows)
        if osd is not None:
            object_sets[name] = osd
            continue
        sm = _sheet_to_summary(rows)
        if sm is not None:
            if sm["Field"].notna().any():
                block_sum = sm
            else:
                well_sum = sm.drop(columns=["Field"])
    if not object_sets:
        raise ValueError(
            "No object table found.\nExpected a sheet with the columns 'Section' and 'Target' "
            "(IN Cell Developer object export).")

    # ---- decimal quirk detection (Sum == divisor x object count)
    divisor = 1.0
    first = next(iter(object_sets.values()))
    counts = first.data.groupby("Well")["_n"].sum()
    for sm, lvl in ((well_sum, "Well"), (block_sum, "Block")):
        if sm is None:
            continue
        if lvl == "Well":
            s = sm.set_index("Well")["Sum"]
            c = counts.reindex(s.index).fillna(0)
        else:
            s = sm.set_index(["Well", "Field"])["Sum"]
            c = first.data.groupby(["Well", "Field"])["_n"].sum().reindex(s.index).fillna(0)
        ok = (c > 0) & s.notna()
        if ok.sum() == 0:
            continue
        ratio = (s[ok] / c[ok]).round(6)
        if (ratio == 1000).mean() > 0.95:
            divisor = 1000.0
            report.append(f"{lvl} summary: Sum = 1000 x object count -> export lost the decimal point; "
                          "values are divided by 1000.")
            break
        if (ratio == 1).mean() > 0.95:
            report.append(f"{lvl} summary matches the object counts (no correction needed).")
            break
    else:
        if well_sum is None and block_sum is None:
            report.append("No summary sheet found - decimal correction could not be verified.")

    all_rows = [d.data["Row"] for d in object_sets.values()]
    all_cols = [d.data["Col"] for d in object_sets.values()]
    all_flds = [d.data["Field"] for d in object_sets.values()]
    for sm in (well_sum, block_sum):
        if sm is not None:
            all_rows.append(sm["Row"])
            all_cols.append(sm["Col"])
    if block_sum is not None:
        all_flds.append(block_sum["Field"].dropna())
    maxr = int(pd.concat(all_rows).max()) + 1
    maxc = int(pd.concat(all_cols).max())
    maxf = int(pd.concat(all_flds).max())
    rows, cols = plate_format(maxr, maxc)
    for nm, o in object_sets.items():
        txt = f"Object set '{nm}': {int(o.data['_n'].sum())} objects, {o.data['Well'].nunique()} wells, " \
              f"{len(o.measures)} measures"
        if o.duplicates:
            txt += " (identical columns: " + ", ".join(f"'{a}' = '{b}'" for a, b in o.duplicates.items()) + ")"
        report.append(txt)
    report.append(f"Plate format {rows * cols} wells ({rows} x {cols}); up to {maxf} fields per well.")
    return ImportResult(path=path, object_sets=object_sets, well_summary=well_sum, block_summary=block_sum,
                        detected_divisor=divisor, max_field=maxf, rows=rows, cols=cols, report=report)


def plate_format(nrows, ncols):
    for r, c in ((2, 3), (3, 4), (4, 6), (6, 8), (8, 12), (16, 24), (32, 48)):
        if nrows <= r and ncols <= c:
            return r, c
    return nrows, ncols
