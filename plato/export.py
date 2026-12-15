"""Excel report with all tables (one sheet each)."""
from __future__ import annotations

from datetime import datetime

import pandas as pd

from . import APP_FULL_NAME, APP_VERSION
from .incell import row_label
from .stats import DEFAULT_DESC


def layout_grid(project, ds) -> pd.DataFrame:
    data = {}
    for c in range(1, ds.cols + 1):
        col = []
        for r in range(ds.rows):
            w = f"{row_label(r)}{c:02d}"
            g = ds.layout.get(w, "")
            if w in ds.excluded_wells:
                g = f"({g or '–'}) excluded"
            elif w not in ds.imaged_wells:
                g = g or "·"
            col.append(g)
        data[str(c)] = col
    return pd.DataFrame(data, index=[row_label(r) for r in range(ds.rows)])


def export_excel(project, path, measure, stat_cols=None):
    stat_cols = stat_cols or DEFAULT_DESC
    ml = project.measure_label(measure)
    sheets = []
    info = [("Program", f"{APP_FULL_NAME} {APP_VERSION}"), ("Exported", datetime.now().strftime("%Y-%m-%d %H:%M")),
            ("Measure", ml), ("Control", project.control or "–"), ("", "")]
    for d in project.datasets:
        info += [(f"Data set '{d.name}'", d.source),
                 ("  included", "yes" if d.include else "no"), ("  divisor", d.divisor),
                 ("  fields per well", d.fields_per_well), ("  excluded wells", ", ".join(sorted(d.excluded_wells)) or "–")]
    info.append(("", ""))
    if project.filters:
        for f in project.filters:
            info.append(("Filter" + ("" if f.enabled else " (off)"), f.describe(project.measure_label(f.measure))))
    else:
        info.append(("Filters", "none"))
    sheets.append(("Info", pd.DataFrame(info, columns=["Item", "Value"]), False))
    for d in project.datasets:
        sheets.append((f"Layout {d.name}"[:31], layout_grid(project, d), True))
    tc = project.timecourse(measure)
    if len(tc):
        sheets.append(("Time course", tc.rename(columns={"Median": f"Median {ml}", "Mean": f"Mean {ml}"}), False))
    sheets.append(("Groups per data set", project.summary("Groups per data set", measure, stat_cols,
                                                          normalize=bool(project.control)), False))
    sheets.append(("Groups (pooled)", project.summary("Groups (all data sets)", measure, stat_cols), False))
    for kind in project.VALUE_KINDS:
        t = project.replicate_table(measure, kind)
        sheets.append((f"Rep {kind}"[:31], _with_summary(t), True))
        if project.control:
            t = project.replicate_table(measure, kind, normalize=True)
            sheets.append((f"Rep {kind} %ctrl"[:31], _with_summary(t), True))
    sheets.append(("Wells", project.summary("Wells", measure, stat_cols, normalize=bool(project.control)), False))
    sheets.append(("Fields", project.summary("Fields", measure, ["N", "Mean", "Median"]), False))
    sheets.append(("Prism objects", project.column_table("objects", measure), False))
    sheets.append(("Prism well medians", project.column_table("wells", measure, "Median"), False))
    sheets.append(("Prism objects per well", project.column_table("wells", measure, "Objects per well"), False))
    obj = project.summary("Objects", None, [])
    sheets.append(("Objects", obj, False))

    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        for name, df, index in sheets:
            df.to_excel(xw, sheet_name=name, index=index)
        _style(xw.book)


def _with_summary(t: pd.DataFrame) -> pd.DataFrame:
    if t.empty:
        return t
    s = pd.DataFrame({"Mean": t.mean(), "SD": t.std(ddof=1), "SEM": t.sem(ddof=1), "N": t.count()}).T
    return pd.concat([t, s])


def _style(wb):
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    head = Font(bold=True)
    fill = PatternFill("solid", fgColor="EEF2FA")
    for ws in wb.worksheets:
        for c in ws[1]:
            c.font = head
            c.fill = fill
        ws.freeze_panes = "B2" if ws.max_column > 1 else "A2"
        for i, col in enumerate(ws.iter_cols(min_row=1, max_row=min(ws.max_row, 200)), start=1):
            w = max((len(str(c.value)) for c in col if c.value is not None), default=6)
            ws.column_dimensions[get_column_letter(i)].width = min(max(w + 2, 8), 45)
