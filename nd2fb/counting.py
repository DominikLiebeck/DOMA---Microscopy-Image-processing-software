"""Counting over time: objects (e.g. cells) per well and time point -> survival.

Every well (series / position) is followed over the time points - either the T axis of a
time-lapse file or one file per time point ('Plate_24h.nd2', 'Plate_48h.nd2', or the time
given in 'Samples & conditions'). In every image the objects of one channel are found
(threshold + size, optionally touching objects split); optionally an object only counts as
alive when it is negative in a second channel (dead stain). Results: count per well and
time point, survival = count / count at the first time point of that well, means per
sample · condition, graphs and a plate heat map."""

import csv
import json
import math
import threading
import traceback
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

from . import analysis as A
from .samples import (group_label, key_of, parse_time, parse_well, resolve, strip_time,
                      well_rc)

DEFAULTS = {"cnt_ch": 0, "cnt_method": "otsu", "cnt_value": 0.0, "cnt_smooth": 1.0,
            "cnt_bg_um": 0.0, "cnt_min_um2": 4.0, "cnt_max_um2": 0.0, "cnt_split": False,
            "cnt_dead": False, "cnt_dead_ch": 1, "cnt_dead_method": "otsu",
            "cnt_dead_value": 0.0, "cnt_t": 0}
MEASURES = [("survival", "Survival (% of first time point)"), ("alive", "Count (alive)"),
            ("count", "Count (all objects)"), ("pct_alive", "% alive (dead stain)"),
            ("mean_area", "Mean area (µm²)")]
COUNT_ALIVE = (60, 220, 120)
COUNT_DEAD = (255, 80, 80)


# ==========================================================================
# detection in one image
# ==========================================================================
def _split_touching(mask, min_px):
    """Splits touching round objects (distance transform + watershed). Only clumps that are
    large enough to hold two objects are processed, each in its own small box (fast, little
    memory even for 50-megapixel images). Every pixel of the mask stays in an object."""
    from scipy import ndimage as ndi
    lab, n = ndi.label(mask)
    if n == 0:
        return lab
    r = max(2, int(round(math.sqrt(max(min_px, 4) / math.pi))))
    sizes = np.bincount(lab.ravel(), minlength=n + 1)
    cand = np.nonzero(sizes[1:] >= max(2 * max(min_px, 4), 2 * math.pi * r * r * 0.8))[0] + 1
    if not len(cand):
        return lab
    slices = ndi.find_objects(lab)
    nxt = n + 1
    for i in cand:
        sl = slices[i - 1]
        if sl is None:
            continue
        sl = tuple(slice(max(0, s.start - 1), s.stop + 1) for s in sl)
        sub = lab[sl] == i
        dist = ndi.distance_transform_edt(sub)
        peaks = (dist == ndi.maximum_filter(dist, size=2 * r + 1)) & \
            (dist >= max(1.0, r * 0.6)) & sub
        markers, k = ndi.label(peaks)
        if k < 2:
            continue
        # every pixel goes to the object whose edge is closest: distance to the centre minus
        # its radius (touching discs of different size are split where they touch)
        idx = np.arange(1, k + 1)
        cy, cx = np.asarray(ndi.center_of_mass(peaks, markers, idx), float).T
        rad = np.asarray(ndi.maximum(dist, markers, idx), float)
        yy, xx = np.nonzero(sub)
        own = np.empty(len(yy), np.int64)
        step = max(1, int(4e6 // k))
        for a in range(0, len(yy), step):          # in chunks: little memory for big clumps
            d = np.hypot(yy[a:a + step, None] - cy[None, :],
                         xx[a:a + step, None] - cx[None, :]) - rad[None, :]
            own[a:a + step] = np.argmin(d, axis=1)
        view = lab[sl]
        for j in range(1, k):                       # object 0 keeps the old number
            sel = own == j
            view[yy[sel], xx[sel]] = nxt
            nxt += 1
    return lab


def subtract_background(a, radius_px):
    """Removes structures larger than the radius (uneven illumination, autofluorescent
    haze): grey opening (= rolling ball for flat balls) on a reduced image, smoothed."""
    from scipy import ndimage as ndi
    r = max(1.0, float(radius_px))
    f = max(1, int(r // 8))                 # work on a reduced copy (speed)
    small = a[::f, ::f]
    k = max(3, int(2 * r / f) | 1)
    # odd reflection continues gradients linearly -> no bright rim at the image border
    pad = min(k, small.shape[0] - 1, small.shape[1] - 1)
    big = np.pad(small, pad, mode="reflect", reflect_type="odd") if pad > 0 else small
    bg = ndi.grey_opening(big, size=(k, k))
    bg = ndi.gaussian_filter(bg, max(0.5, k / 10))
    if pad > 0:
        bg = bg[pad:-pad, pad:-pad]
    if f > 1:
        bg = ndi.zoom(bg, (a.shape[0] / bg.shape[0], a.shape[1] / bg.shape[1]), order=1,
                      mode="nearest")[:a.shape[0], :a.shape[1]]
    return np.maximum(a - bg, 0)


def detect(data, cfg, px_um):
    """data: (C, Y, X). Returns {"labels", "n", "alive" (bool per object), "area" (µm²),
    "thr", "thr_dead"} - object k has label k + 1."""
    from scipy import ndimage as ndi
    c = int(min(cfg["cnt_ch"], data.shape[0] - 1))
    a = np.asarray(data[c], np.float32)
    px_um = px_um or 1.0
    if cfg.get("cnt_bg_um", 0) > 0:          # uneven background: like a rolling ball
        a = subtract_background(a, cfg["cnt_bg_um"] / px_um)
    if cfg.get("cnt_smooth", 0) > 0:
        a = ndi.gaussian_filter(a, cfg["cnt_smooth"])
    method = cfg.get("cnt_method", "otsu")
    thr = A.threshold(a, method, cfg.get("cnt_value") if method in ("manual", "percentile")
                      else None)
    m = ndi.binary_fill_holes(a > thr)
    px_area = px_um * px_um
    min_px = max(1, int(round(cfg.get("cnt_min_um2", 0) / px_area)))
    if cfg.get("cnt_split"):
        lab = _split_touching(m, min_px)
    else:
        lab = ndi.label(m)[0]
    n0 = int(lab.max())
    if n0:
        sizes = np.bincount(lab.ravel(), minlength=n0 + 1)
        keep = sizes >= min_px
        mx = cfg.get("cnt_max_um2", 0)
        if mx and mx > 0:
            keep &= sizes <= mx / px_area
        keep[0] = False
        new = np.zeros(n0 + 1, np.int32)
        new[keep] = np.arange(1, int(keep.sum()) + 1)
        lab = new[lab]
        areas = sizes[keep] * px_area
    else:
        areas = np.zeros(0)
    n = int(lab.max())
    alive = np.ones(n, bool)
    thr_d = None
    if cfg.get("cnt_dead") and n and data.shape[0] > 1:
        d = int(min(cfg["cnt_dead_ch"], data.shape[0] - 1))
        b = np.asarray(data[d], np.float32)
        dm = cfg.get("cnt_dead_method", "otsu")
        thr_d = A.threshold(b, dm, cfg.get("cnt_dead_value") if dm in ("manual", "percentile")
                            else None)
        means = np.asarray(ndi.mean(b, lab, index=np.arange(1, n + 1)), float)
        alive = means <= thr_d
    return {"labels": lab, "n": n, "alive": alive, "area": np.asarray(areas, float),
            "thr": float(thr), "thr_dead": None if thr_d is None else float(thr_d)}


def overlay_rgba(res, step=1, region=None):
    """Alive objects green, dead red (filled, outlined)."""
    from scipy import ndimage as ndi
    lab = res["labels"]
    if region is not None:
        y0, y1, x0, x1 = region
        lab = lab[y0:y1, x0:x1]
    lab = lab[::step, ::step]
    pal = np.zeros((res["n"] + 1, 4), np.uint8)
    if res["n"]:
        al = res["alive"]
        pal[1:][al] = COUNT_ALIVE + (110,)
        pal[1:][~al] = COUNT_DEAD + (130,)
    rgba = pal[lab]
    m = lab > 0
    edge = m & ~ndi.binary_erosion(m, iterations=max(1, int(max(lab.shape) / 1200)))
    rgba[edge, 3] = 255
    return rgba


_RINGS = {}


def _ring(r):
    """Pixel offsets of a 2 px wide circle of radius r."""
    if r not in _RINGS:
        yy, xx = np.mgrid[-r - 1:r + 2, -r - 1:r + 2]
        d = np.hypot(yy, xx)
        m = (d <= r + 0.5) & (d >= r - 1.5)
        _RINGS[r] = (yy[m], xx[m])
    return _RINGS[r]


def qc_image(data, res, cfg, max_side=1000):
    """RGB uint8 picture for the QC report: the counted channel (grey) with a circle around
    every counted object - green alive, red dead. Small objects stay visible because the
    circles are drawn after shrinking the image."""
    from scipy import ndimage as ndi
    c = int(min(cfg.get("cnt_ch", 0), data.shape[0] - 1))
    a = np.asarray(data[c])
    h, w = a.shape
    step = max(1, int(math.ceil(max(h, w) / max_side)))
    g = a[::step, ::step].astype(np.float32)
    sub = g[::4, ::4] if g.size > 1e6 else g
    lo, hi = np.percentile(sub, (0.5, 99.8))
    g8 = np.clip((g - lo) * (255.0 / max(hi - lo, 1e-6)), 0, 255).astype(np.uint8)
    rgb = np.repeat(g8[..., None], 3, axis=2)
    H, W = g8.shape
    if res["n"]:
        alive = res["alive"]
        for k, sl in enumerate(ndi.find_objects(res["labels"])):
            if sl is None or k >= len(alive):
                continue
            cy = (sl[0].start + sl[0].stop - 1) / 2 / step
            cx = (sl[1].start + sl[1].stop - 1) / 2 / step
            half = max(sl[0].stop - sl[0].start, sl[1].stop - sl[1].start) / 2 / step
            r = int(min(60, max(3, round(half + 2))))
            dy, dx = _ring(r)
            yy = np.round(cy).astype(int) + dy
            xx = np.round(cx).astype(int) + dx
            ok = (yy >= 0) & (yy < H) & (xx >= 0) & (xx < W)
            rgb[yy[ok], xx[ok]] = COUNT_ALIVE if alive[k] else COUNT_DEAD
    return rgb


def save_qc_image(rgb, path):
    from PIL import Image
    Image.fromarray(rgb).save(str(path), quality=88)
    return str(path)


def summary_text(res, calibrated=True):
    n, al = res["n"], int(res["alive"].sum()) if res["n"] else 0
    unit = "µm²" if calibrated else "px"
    s = f"<b>{n} objects</b>"
    if res.get("thr_dead") is not None:
        s += f": <span style='color:#3cdc78'><b>{al} alive</b></span>, " \
             f"<span style='color:#ff5050'><b>{n - al} dead</b></span>"
    if n:
        s += f" &nbsp;·&nbsp; mean area {np.mean(res['area']):.1f} {unit}"
    return s


# ==========================================================================
# time course: which image is which well at which time
# ==========================================================================
def plan_timecourse(win, items):
    """-> (wells, notes). wells: [{"plate", "well", "sample", "condition", "group",
    "points": [{"time", "path", "p", "t", "label"}]}] sorted by plate / well; times in
    hours (None when unknown -> time point number)."""
    wells = OrderedDict()
    no_time = []
    for path, p in items:
        infos = win.ws.series_infos(path) or []
        info = infos[p] if p < len(infos) else None
        if info is None:
            continue
        meta = resolve(win, path, p)
        stem = Path(path).stem
        if stem.lower().endswith(".ome"):
            stem = stem[:-4]
        well = meta["well"] or parse_well(info.label) or (f"S{p + 1:02d}" if len(infos) > 1
                                                          else "")
        if info.n_t > 1:
            plate = meta["plate"] or stem
            times = list(info.t_h) if info.t_h and len(info.t_h) == info.n_t else None
            pts = [{"time": times[t] if times else None, "path": path, "p": p, "t": t,
                    "label": f"T{t + 1}"} for t in range(info.n_t)]
        else:
            h = meta["time"]
            h = float(h) if h not in ("", None) else None
            from_stem = parse_time(stem)
            if h is None:
                h = from_stem
            if h is None:
                h = parse_time(Path(path).parent.name)
            plate = meta["plate"] or (strip_time(stem) if from_stem is not None else stem)
            if h is None:
                no_time.append(Path(path).name)
            pts = [{"time": h, "path": path, "p": p, "t": 0, "label": Path(path).name}]
        if not well:
            well = "–"
        k = (plate, well)
        e = wells.get(k)
        if e is None:
            e = wells[k] = {"plate": plate, "well": well, "sample": meta["sample"],
                            "condition": meta["condition"], "group": group_label(meta),
                            "points": []}
        e["points"] += pts
    notes = []
    for e in wells.values():
        known = [x for x in e["points"] if x["time"] is not None]
        if len(known) == len(e["points"]):
            e["points"].sort(key=lambda x: x["time"])
        else:                       # unknown times: order of the T axis / of the files
            e["points"].sort(key=lambda x: (x["path"], x["t"]))
    if no_time:
        notes.append(f"{len(no_time)} file(s) without a time point in the name "
                     f"(e.g. {no_time[0]}) – set it in Samples & conditions")
    return list(wells.values()), notes


def describe(wells):
    if not wells:
        return "No images."
    times = sorted({pt["time"] for e in wells for pt in e["points"] if pt["time"] is not None})
    n_pts = max(len(e["points"]) for e in wells)
    plates = sorted({e["plate"] for e in wells})
    groups = sorted({e["group"] for e in wells})
    tt = ", ".join(f"{t:g}" for t in times[:8]) + (" …" if len(times) > 8 else "")
    return (f"<b>{len(wells)} wells</b> on {len(plates)} plate{'s' if len(plates) != 1 else ''} "
            f"× <b>{n_pts} time point{'s' if n_pts != 1 else ''}</b>"
            + (f" ({tt} h)" if times else " (times unknown – numbered)")
            + f" · {len(groups)} sample / condition group{'s' if len(groups) != 1 else ''}")


# ==========================================================================
# running
# ==========================================================================
def load_image(pool, path, p, t, source):
    """(C, Y, X) of time point t: max projection, mean or the middle plane."""
    r = pool.get(path)
    info = r.series(p)
    if source == "plane" or info.n_z == 1:
        return np.asarray(r.get_plane(p, info.n_z // 2, t)), info
    acc = None
    for z in range(info.n_z):
        pl = np.asarray(r.get_plane(p, z, t))
        if source == "avg":
            acc = pl.astype(np.float32) if acc is None else acc + pl
        else:
            acc = pl.copy() if acc is None else np.maximum(acc, pl, out=acc)
    if source == "avg":
        acc = acc / np.float32(info.n_z)
    return acc, info


def _safe(text):
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in str(text))[:40]


def run(pool, wells, cfg, source, cancel=None, progress=None, qc_dir=None):
    """-> {"rows": per well and time point, "groups": per sample · condition and time}.
    qc_dir: a picture of every image with the counted objects is saved there (QC)."""
    rows = []
    if qc_dir is not None:
        Path(qc_dir).mkdir(parents=True, exist_ok=True)
    todo = [(e, pt) for e in wells for pt in e["points"]]
    for k, (e, pt) in enumerate(todo):
        if cancel is not None and cancel.is_set():
            break
        if progress:
            progress(k, len(todo), f"{e['plate']} {e['well']}  {pt['label']}")
        row = {"plate": e["plate"], "well": e["well"], "sample": e["sample"],
               "condition": e["condition"], "time_h": pt["time"],
               "time_point": e["points"].index(pt) + 1, "file": Path(pt["path"]).name,
               "series": pt["p"] + 1, "t": pt["t"] + 1}
        try:
            data, info = load_image(pool, pt["path"], pt["p"], pt["t"], source)
            res = detect(data, cfg, info.px_um)
            n = res["n"]
            al = int(res["alive"].sum()) if n else 0
            row.update(count=n, alive=al, dead=n - al,
                       pct_alive=100.0 * al / n if n else np.nan,
                       mean_area=float(np.mean(res["area"])) if n else np.nan,
                       median_area=float(np.median(res["area"])) if n else np.nan,
                       total_area=float(np.sum(res["area"])),
                       threshold=res["thr"], threshold_dead=res["thr_dead"])
            if qc_dir is not None:
                try:
                    name = f"{k + 1:04d}_{_safe(e['plate'])}_{_safe(e['well'])}_" \
                           f"T{row['time_point']}.jpg"
                    row["qc_image"] = save_qc_image(qc_image(data, res, cfg),
                                                    Path(qc_dir) / name)
                except Exception as ex:          # the QC picture never stops the counting
                    traceback.print_exc()
                    row["qc_error"] = str(ex)
            del data, res
        except Exception as ex:
            traceback.print_exc()
            row["error"] = str(ex)
        rows.append(row)
    # survival: alive / alive at the first time point of the same well
    first = {}
    for r in rows:
        if "alive" not in r:
            continue
        k = (r["plate"], r["well"])
        if k not in first:
            first[k] = r["alive"]
        r["survival"] = 100.0 * r["alive"] / first[k] if first[k] else np.nan
    out = {"rows": rows, "groups": aggregate(rows)}
    if qc_dir is not None:
        out["qc_dir"] = str(qc_dir)
        for r, (e, pt) in zip(rows, todo):
            r["_path"], r["_p"] = pt["path"], pt["p"]
    return out


def time_key(r):
    """Rows of different wells belong to the same time when their time in hours is equal
    (time-lapse and 'one file per time point' can be mixed); unknown times: the number."""
    return (0, round(float(r["time_h"]), 3)) if r.get("time_h") is not None else \
        (1, int(r["time_point"]))


def time_text(k):
    return f"{k[1]:g} h" if k[0] == 0 else f"time point {k[1]}"


def aggregate(rows, err="sd"):
    out = OrderedDict()
    for r in sorted((r for r in rows if "alive" in r), key=time_key):
        k = (r["sample"], r["condition"], time_key(r))
        out.setdefault(k, []).append(r)
    res = []
    for (s, c, tk), rs in sorted(out.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
        row = {"sample": s, "condition": c,
               "time_h": tk[1] if tk[0] == 0 else None,
               "time_point": tk[1] if tk[0] == 1 else rs[0]["time_point"], "wells": len(rs)}
        for key in ("alive", "count", "survival", "pct_alive", "mean_area"):
            v = np.array([r.get(key) for r in rs if r.get(key) is not None], float)
            v = v[np.isfinite(v)]
            row[f"{key} mean"] = float(v.mean()) if v.size else np.nan
            row[f"{key} SD"] = float(v.std(ddof=1)) if v.size > 1 else np.nan
            row[f"{key} SEM"] = float(v.std(ddof=1) / math.sqrt(v.size)) if v.size > 1 else np.nan
        res.append(row)
    return res


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, (float, np.floating)):
        return "" if not np.isfinite(v) else f"{float(v):.6g}"
    return str(v)


def write_csv(rows, path):
    if not rows:
        return None
    cols = []
    for r in rows:
        for k in r:
            if k not in cols and not k.startswith("_"):
                cols.append(k)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in rows:
            w.writerow([_fmt(r.get(c)) for c in cols])
    return str(path)


def save_results(result, out_dir, stamp=None):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = stamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    files = [write_csv(result["rows"], out_dir / f"Counting_per_well_{stamp}.csv"),
             write_csv(result["groups"], out_dir / f"Counting_per_sample_{stamp}.csv")]
    return [f for f in files if f]


# ==========================================================================
# QC report: every image with the counted objects
# ==========================================================================
def qc_entries(result):
    """Images with a QC picture, ordered by sample · condition, well, time."""
    out = []
    for r in result["rows"]:
        if not r.get("qc_image"):
            continue
        out.append({k: (None if isinstance(v, float) and not np.isfinite(v) else v)
                    for k, v in r.items()
                    if k in ("plate", "well", "sample", "condition", "time_h", "time_point",
                             "file", "series", "t", "count", "alive", "dead", "survival",
                             "qc_image", "_path", "_p", "error")})
    out.sort(key=lambda e: (group_label(e), str(e["plate"]), str(e["well"]),
                            e["time_point"]))
    return out


def qc_caption(e):
    tm = f"{e['time_h']:g} h" if e.get("time_h") is not None else f"T{e['time_point']}"
    n = f"{e.get('alive', 0)} alive" + (f" / {e['dead']} dead" if e.get("dead") else "")
    return (f"{e['plate']} {e['well']} · {tm} · {n}", group_label(e) or "(no sample)")


def write_qc(result, out_dir, stamp, cfg_text="", title="", progress=None):
    """Writes Counting_QC_<stamp>.pdf (6 images per page) and .json (index for the viewer).
    Returns (pdf, index)."""
    from PySide6 import QtGui
    ents = qc_entries(result)
    out_dir = Path(out_dir)
    idx = out_dir / f"Counting_QC_{stamp}.json"
    idx.write_text(json.dumps({"title": title, "settings": cfg_text, "images": ents},
                              indent=1, ensure_ascii=False), encoding="utf-8")
    pdf = out_dir / f"Counting_QC_{stamp}.pdf"
    wr = QtGui.QPdfWriter(str(pdf))
    wr.setPageSize(QtGui.QPageSize(QtGui.QPageSize.A4))
    wr.setPageOrientation(QtGui.QPageLayout.Landscape)
    wr.setResolution(150)
    wr.setTitle(f"Counting QC {title}".strip())
    wr.setCreator("DOMA")
    p = QtGui.QPainter(wr)
    try:
        W, H = wr.width(), wr.height()
        cols, rows_ = 3, 2
        head = 70
        cw, ch = W / cols, (H - head) / rows_
        per = cols * rows_
        pages = max(1, math.ceil(len(ents) / per))
        f_head = QtGui.QFont("Arial", 11, QtGui.QFont.Bold)
        f_cap = QtGui.QFont("Arial", 8)
        import re as _re
        plain = _re.sub(r"<[^>]+>", "", cfg_text or "")
        for pg in range(pages):
            if pg:
                wr.newPage()
            p.setPen(QtGui.QColor("#1d1f23"))
            p.setFont(f_head)
            p.drawText(QtCore.QRectF(0, 0, W, 26), Qt.AlignLeft | Qt.AlignVCenter,
                       f"Counting QC – {title}".rstrip(" –") + f"   (page {pg + 1} / {pages})")
            p.setFont(f_cap)
            p.setPen(QtGui.QColor("#555a62"))
            p.drawText(QtCore.QRectF(0, 26, W, 40), Qt.AlignLeft | Qt.TextWordWrap,
                       plain + "   ·   circles: green = counted (alive), red = dead")
            for j, e in enumerate(ents[pg * per:(pg + 1) * per]):
                if progress:
                    progress(pg * per + j, len(ents))
                x = (j % cols) * cw
                y = head + (j // cols) * ch
                img = QtGui.QImage(e["qc_image"])
                box = QtCore.QRectF(x + 6, y + 4, cw - 12, ch - 46)
                if not img.isNull():
                    img = img.scaled(int(box.width()), int(box.height()), Qt.KeepAspectRatio,
                                     Qt.SmoothTransformation)
                    p.drawImage(QtCore.QPointF(box.x() + (box.width() - img.width()) / 2,
                                               box.y() + (box.height() - img.height()) / 2), img)
                l1, l2 = qc_caption(e)
                p.setPen(QtGui.QColor("#1d1f23"))
                p.drawText(QtCore.QRectF(x + 6, y + ch - 40, cw - 12, 18),
                           Qt.AlignHCenter | Qt.AlignVCenter, l1)
                p.setPen(QtGui.QColor("#555a62"))
                p.drawText(QtCore.QRectF(x + 6, y + ch - 22, cw - 12, 18),
                           Qt.AlignHCenter | Qt.AlignVCenter, l2)
    finally:
        p.end()
    return str(pdf), str(idx)


# ==========================================================================
# results window: graphs, tables, plate heat map
# ==========================================================================
class CountResultsWindow(QtWidgets.QDialog):
    def __init__(self, win, result, files=(), cfg_text="", qc=None):
        super().__init__(win)
        from .graphs import GraphCanvas
        self.win = win
        self.result = result
        self.files = list(files)
        self.cfg_text = cfg_text
        self.qc_pdf, self.qc_index = qc if qc else (None, None)
        self.colors = group_colors(win, self._groups())
        self.setWindowTitle("Counting over time – results")
        self.resize(1100, 760)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        v = QtWidgets.QVBoxLayout(self)
        bar = QtWidgets.QHBoxLayout()
        self.cb_meas = QtWidgets.QComboBox()
        has_dead = any(r.get("threshold_dead") is not None for r in result["rows"])
        for code, text in MEASURES:
            if code == "pct_alive" and not has_dead:
                continue
            self.cb_meas.addItem(text, code)
        self.cb_err = QtWidgets.QComboBox()
        self.cb_err.addItem("± SD", "sd")
        self.cb_err.addItem("± SEM", "sem")
        self.ck_ind = QtWidgets.QCheckBox("single wells")
        self.cb_time = QtWidgets.QComboBox()
        for tk in sorted({time_key(r) for r in result["rows"] if "alive" in r}):
            self.cb_time.addItem(time_text(tk), tk)
        if self.cb_time.count():
            self.cb_time.setCurrentIndex(self.cb_time.count() - 1)
        for lab, w in (("Show", self.cb_meas), ("", self.cb_err), ("", self.ck_ind),
                       ("Time point (bars / plate)", self.cb_time)):
            if lab:
                bar.addWidget(QtWidgets.QLabel(lab))
            bar.addWidget(w)
            (w.toggled if isinstance(w, QtWidgets.QCheckBox) else
             w.currentIndexChanged).connect(self.redraw)
        bar.addStretch(1)
        v.addLayout(bar)
        self.tabs = QtWidgets.QTabWidget()
        self.g_curve = GraphCanvas(self)
        self.g_bars = GraphCanvas(self)
        self.g_plate = GraphCanvas(self)
        self.tabs.addTab(self.g_curve, "Time course")
        self.tabs.addTab(self.g_bars, "At one time point")
        self.tabs.addTab(self.g_plate, "Plate")
        self.tbl = QtWidgets.QTableWidget()
        self.tbl.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.tabs.addTab(self.tbl, "Per sample")
        self.tbl_w = QtWidgets.QTableWidget()
        self.tbl_w.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.tabs.addTab(self.tbl_w, "Per well")
        v.addWidget(self.tabs, 1)
        info = QtWidgets.QLabel(cfg_text + ("<br>Saved: " + " · ".join(
            Path(f).name for f in self.files) if self.files else ""))
        info.setObjectName("hint")
        info.setWordWrap(True)
        v.addWidget(info)
        bb = QtWidgets.QHBoxLayout()
        for text, fn in (("Copy graph", self.copy_graph), ("Save graph…", self.save_graph),
                         ("Open in Tables", self.open_tables)):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(fn)
            bb.addWidget(b)
        bb.addSpacing(14)
        self.b_qc = QtWidgets.QPushButton("QC: check the images")
        self.b_qc.setToolTip("Every image with its counted objects (green alive, red dead) – "
                             "find wrong thresholds, debris or empty images")
        self.b_qc.clicked.connect(self.show_qc)
        self.b_qc.setEnabled(bool(self.qc_index))
        bb.addWidget(self.b_qc)
        b = QtWidgets.QPushButton("QC report (PDF)")
        b.clicked.connect(self.open_qc_pdf)
        b.setEnabled(bool(self.qc_pdf))
        bb.addWidget(b)
        bb.addStretch(1)
        close = QtWidgets.QPushButton("Close")
        close.clicked.connect(self.accept)
        bb.addWidget(close)
        v.addLayout(bb)
        self.tabs.currentChanged.connect(lambda *_: self.redraw())
        self._fill_tables()
        self.redraw()

    # ---------------------------------------------------------------- data
    def _rows(self):
        return [r for r in self.result["rows"] if "alive" in r]

    def _groups(self):
        names = OrderedDict()
        for r in self._rows():
            names.setdefault(group_label(r), None)
        return list(names)

    def _xlabel(self):
        return "Time (h)" if all(r["time_h"] is not None for r in self._rows()) else "Time point"

    def _x(self, r):
        return r["time_h"] if r["time_h"] is not None else r["time_point"]

    def redraw(self):
        from .graphs import plot_groups, plot_timecourse
        key = self.cb_meas.currentData() or "survival"
        label = self.cb_meas.currentText()
        err = self.cb_err.currentData()
        rows = self._rows()
        i = self.tabs.currentIndex()
        if i == 0:
            series, indiv = OrderedDict(), {}
            for g in self._groups():
                by_t = OrderedDict()
                wells = OrderedDict()
                for r in rows:
                    if group_label(r) != g:
                        continue
                    by_t.setdefault(self._x(r), []).append(r.get(key))
                    wells.setdefault((r["plate"], r["well"]), []).append((self._x(r), r.get(key)))
                series[g] = by_t
                indiv[g] = [([a for a, _ in pts], [b for _, b in pts]) for pts in wells.values()]
            ax = self.g_curve.new_axes()
            plot_timecourse(ax, series, err, label, self._xlabel(), colors=self.colors,
                            individual=indiv if self.ck_ind.isChecked() else None)
            if key == "survival":
                ax.axhline(100, color="#999999", linewidth=0.8, linestyle="--")
            self.g_curve.draw()
        elif i == 1:
            tk = self.cb_time.currentData()
            grp = OrderedDict((g, []) for g in self._groups())
            for r in rows:
                if time_key(r) == tk:
                    grp[group_label(r)].append(r.get(key))
            ax = self.g_bars.new_axes()
            plot_groups(ax, OrderedDict((k, v) for k, v in grp.items() if v), "bars", err,
                        label, title=self.cb_time.currentText(), colors=self.colors)
            self.g_bars.draw()
        elif i == 2:
            self._draw_plate(key, label)

    def _draw_plate(self, key, label):
        tk = self.cb_time.currentData()
        rows = [r for r in self._rows() if time_key(r) == tk and well_rc(r["well"])]
        fig = self.g_plate.fig
        fig.clear()
        plates = list(OrderedDict((r["plate"], None) for r in rows))
        if not plates:
            ax = fig.add_subplot(111)
            ax.text(0.5, 0.5, "The wells have no plate positions (A01 …) – set them in "
                    "Samples & conditions", ha="center", va="center", fontsize=10,
                    transform=ax.transAxes)
            ax.axis("off")
            self.g_plate.draw()
            return
        n = len(plates)
        for k, pl in enumerate(plates):
            ax = fig.add_subplot(1, n, k + 1)
            rs = [r for r in rows if r["plate"] == pl]
            nr = max(well_rc(r["well"])[0] for r in rs) + 1
            nc = max(well_rc(r["well"])[1] for r in rs) + 1
            nr, nc = (max(nr, 2), max(nc, 3))
            for fr, fc in ((2, 3), (3, 4), (4, 6), (6, 8), (8, 12), (16, 24)):
                if nr <= fr and nc <= fc:
                    nr, nc = fr, fc
                    break
            grid = np.full((nr, nc), np.nan)
            for r in rs:
                rr, cc = well_rc(r["well"])
                v = r.get(key)
                grid[rr, cc] = v if v is not None else np.nan
            im = ax.imshow(grid, cmap="viridis", aspect="equal")
            ax.set_xticks(range(nc))
            ax.set_xticklabels([str(c + 1) for c in range(nc)], fontsize=7)
            ax.set_yticks(range(nr))
            ax.set_yticklabels([chr(65 + r) for r in range(nr)], fontsize=7)
            ax.set_title(f"{pl} – {self.cb_time.currentText()}", fontsize=9)
            for r in rs:
                rr, cc = well_rc(r["well"])
                v = r.get(key)
                if v is not None and np.isfinite(v) and nc <= 12:
                    ax.text(cc, rr, f"{v:.0f}", ha="center", va="center", fontsize=6.5,
                            color="white" if v < np.nanmean(grid) else "black")
            fig.colorbar(im, ax=ax, shrink=0.7, label=label)
        self.g_plate.draw()

    def _fill_tables(self):
        def fill(t, rows):
            cols = []
            for r in rows:
                for k in r:
                    if k not in cols and not k.startswith("_"):
                        cols.append(k)
            t.setColumnCount(len(cols))
            t.setRowCount(len(rows))
            t.setHorizontalHeaderLabels(cols)
            for i, r in enumerate(rows):
                for j, c in enumerate(cols):
                    t.setItem(i, j, QtWidgets.QTableWidgetItem(_fmt(r.get(c))))
            t.resizeColumnsToContents()
        fill(self.tbl, self.result["groups"])
        fill(self.tbl_w, self.result["rows"])

    def _graph(self):
        return {0: self.g_curve, 1: self.g_bars, 2: self.g_plate}.get(self.tabs.currentIndex(),
                                                                       self.g_curve)

    def copy_graph(self):
        self._graph().copy()
        self.win.status("Graph copied to the clipboard", "ok", 4000)

    def save_graph(self):
        d = Path(self.files[0]).parent if self.files else Path(self.win.out_dir or ".")
        p = self._graph().save(self, d / "Counting_graph.png")
        if p:
            self.win.status(f"Graph saved: {p}", "ok", 6000)

    def open_tables(self):
        csvs = [f for f in self.files if str(f).lower().endswith(".csv")]
        if csvs:
            self.win.open_tables(csvs[-1])

    def show_qc(self):
        if self.qc_index:
            self._qc = QCViewer(self.win, self.qc_index, self.qc_pdf, self.windowTitle())
            self._qc.show()

    def open_qc_pdf(self):
        if self.qc_pdf and Path(self.qc_pdf).exists():
            from .sysutil import open_path
            open_path(self.qc_pdf)

    def curve_png(self, path):
        """The time course (survival, or what is shown) as a picture for the lab book."""
        if self.tabs.currentIndex() != 0:
            keep = self.tabs.currentIndex()
            self.tabs.setCurrentIndex(0)          # draws the curve
            self.g_curve.fig.savefig(path, dpi=150, bbox_inches="tight", facecolor="white")
            self.tabs.setCurrentIndex(keep)
        else:
            self.g_curve.fig.savefig(path, dpi=150, bbox_inches="tight", facecolor="white")
        return str(path)


# ==========================================================================
# background job with a progress dialog
# ==========================================================================
class CountJob(QtCore.QObject):
    progress = Signal(int, int, str)
    finished = Signal(object)

    def __init__(self, win, wells, cfg, source, qc_dir=None):
        super().__init__(win)
        self.win = win
        self.cancel = threading.Event()
        from .core import ReaderPool
        self.pool = ReaderPool(max_open=4)
        n = sum(len(e["points"]) for e in wells)
        self.dlg = QtWidgets.QProgressDialog("Counting …", "Cancel", 0, max(n, 1), win)
        self.dlg.setWindowTitle("Counting over time")
        self.dlg.setWindowModality(Qt.WindowModal)
        self.dlg.setMinimumDuration(200)
        self.dlg.canceled.connect(self.cancel.set)
        self.progress.connect(self._on_progress)

        def job():
            try:
                res = run(self.pool, wells, cfg, source, self.cancel,
                          lambda k, n, t: self.progress.emit(k, n, t), qc_dir=qc_dir)
            except Exception as e:
                traceback.print_exc()
                res = {"error": str(e)}
            finally:
                try:
                    self.pool.close()
                except Exception:
                    pass
            self.finished.emit(res)
        self.thread = threading.Thread(target=job, daemon=True, name="counting")
        self.thread.start()

    def _on_progress(self, k, n, text):
        self.dlg.setMaximum(n)
        self.dlg.setValue(k)
        self.dlg.setLabelText(f"Counting {k + 1} / {n}\n{text}")


# ==========================================================================
# QC viewer: browse the images with the counted objects
# ==========================================================================
def open_in_analyze(win, path, p, t=0):
    """Shows one image of the counting in Analyze (Counting task, that time point)."""
    from .mainwindow import ANALYZE
    if not Path(path).exists():
        win.status(f"The image file is not reachable: {path}", "err", 0)
        return False
    if (path, p) not in getattr(win, "all_items", []):
        win.add_files([path])
    win.set_mode(ANALYZE)
    win.ana.set_task("count")
    win.ana.show(path, p)
    if t:
        win.ana.set_time(t)
    win.raise_()
    win.activateWindow()
    return True


class QCViewer(QtWidgets.QDialog):
    def __init__(self, win, index, pdf=None, title=""):
        super().__init__(win)
        self.win, self.pdf = win, pdf
        if isinstance(index, (str, Path)):
            d = json.loads(Path(index).read_text(encoding="utf-8"))
            self.ents, settings = d.get("images", []), d.get("settings", "")
            title = title or d.get("title", "")
        else:
            self.ents, settings = list(index), ""
        self.setWindowTitle(f"Counting QC – {title}".rstrip(" –"))
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.resize(1200, 820)
        v = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        self.cb_grp = QtWidgets.QComboBox()
        self.cb_grp.addItem("All samples", None)
        for g in OrderedDict((group_label(e) or "(no sample)", None) for e in self.ents):
            self.cb_grp.addItem(g, g)
        self.cb_grp.currentIndexChanged.connect(self.fill)
        top.addWidget(QtWidgets.QLabel("Show"))
        top.addWidget(self.cb_grp)
        self.ck_low = QtWidgets.QCheckBox("only images with 0 objects or errors")
        self.ck_low.toggled.connect(self.fill)
        top.addWidget(self.ck_low)
        top.addStretch(1)
        lg = QtWidgets.QLabel("<span style='color:#3cdc78'>●</span> counted (alive) "
                              "&nbsp; <span style='color:#ff5050'>●</span> dead")
        top.addWidget(lg)
        v.addLayout(top)
        split = QtWidgets.QSplitter()
        self.lst = QtWidgets.QListWidget()
        self.lst.setMinimumWidth(280)
        self.lst.currentRowChanged.connect(self._show)
        split.addWidget(self.lst)
        right = QtWidgets.QWidget()
        rv = QtWidgets.QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        self.img = QtWidgets.QLabel()
        self.img.setAlignment(Qt.AlignCenter)
        self.img.setMinimumSize(400, 300)
        self.img.setStyleSheet("background: #111214; border-radius: 6px;")
        self.img.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)
        rv.addWidget(self.img, 1)
        self.cap = QtWidgets.QLabel("")
        self.cap.setWordWrap(True)
        rv.addWidget(self.cap)
        bb = QtWidgets.QHBoxLayout()
        for text, fn, tip in (("◀ Previous", lambda: self.step(-1), "Left arrow"),
                              ("Next ▶", lambda: self.step(1), "Right arrow"),
                              ("Open in Analyze", self.analyze, "Shows the full image with "
                               "the counting settings – to check or adjust the threshold"),
                              ("Open PDF report", self.open_pdf, "All images on A4 pages")):
            b = QtWidgets.QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            bb.addWidget(b)
            if text.startswith("Open PDF"):
                b.setEnabled(bool(pdf and Path(pdf).exists()))
        bb.addStretch(1)
        rv.addLayout(bb)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([300, 900])
        v.addWidget(split, 1)
        if settings:
            hint = QtWidgets.QLabel(settings)
            hint.setObjectName("hint")
            hint.setWordWrap(True)
            v.addWidget(hint)
        self.shown = []
        self._pm = None
        self.fill()

    def fill(self):
        g = self.cb_grp.currentData()
        low = self.ck_low.isChecked()
        self.lst.blockSignals(True)
        self.lst.clear()
        self.shown = []
        for e in self.ents:
            if g is not None and (group_label(e) or "(no sample)") != g:
                continue
            if low and e.get("count") and not e.get("error"):
                continue
            l1, l2 = qc_caption(e)
            it = QtWidgets.QListWidgetItem(f"{l1}\n{l2}")
            if not e.get("count"):
                it.setForeground(QtGui.QColor("#ffb454"))
            self.lst.addItem(it)
            self.shown.append(e)
        self.lst.blockSignals(False)
        if self.shown:
            self.lst.setCurrentRow(0)
        else:
            self._show(-1)

    def current(self):
        i = self.lst.currentRow()
        return self.shown[i] if 0 <= i < len(self.shown) else None

    def _show(self, i):
        e = self.current()
        if e is None:
            self._pm = None
            self.img.setText("No images")
            self.cap.setText("")
            return
        self._pm = QtGui.QPixmap(e["qc_image"])
        self._scale()
        l1, l2 = qc_caption(e)
        extra = f" · survival {e['survival']:.0f} %" if e.get("survival") is not None else ""
        self.cap.setText(f"<b>{l1}</b>{extra} &nbsp;·&nbsp; {l2} &nbsp;·&nbsp; "
                         f"<span style='color:#9aa0a6'>{e.get('file', '')}"
                         f"{', series ' + str(e['series']) if e.get('series') else ''}</span>")

    def _scale(self):
        if self._pm is None or self._pm.isNull():
            self.img.setText("(picture missing)")
            return
        self.img.setPixmap(self._pm.scaled(self.img.size(), Qt.KeepAspectRatio,
                                           Qt.SmoothTransformation))

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._scale()

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key_Right, Qt.Key_Space):
            self.step(1)
        elif ev.key() == Qt.Key_Left:
            self.step(-1)
        else:
            super().keyPressEvent(ev)

    def step(self, d):
        n = self.lst.count()
        if n:
            self.lst.setCurrentRow(max(0, min(n - 1, self.lst.currentRow() + d)))

    def analyze(self):
        e = self.current()
        if e and e.get("_path"):
            open_in_analyze(self.win, e["_path"], int(e.get("_p", 0)), int(e.get("t", 1)) - 1)

    def open_pdf(self):
        if self.pdf and Path(self.pdf).exists():
            from .sysutil import open_path
            open_path(self.pdf)


def open_qc_viewer(win, rec):
    """From a lab book result record (or a counting result)."""
    idx = rec.get("qc_index")
    if not idx or not Path(idx).exists():
        win.status("The QC pictures of this result are not available (moved or deleted?)",
                   "warn", 8000)
        return None
    dlg = QCViewer(win, idx, rec.get("qc"), rec.get("title", ""))
    dlg.show()
    return dlg


# ==========================================================================
# lab book
# ==========================================================================
def group_colors(win, names):
    """Graph colours of the lab book (sample colour) when every group has its own."""
    plan = getattr(win, "plan", None)
    if plan is None:
        return {}
    out = {}
    for g in names:
        s = g.split(" · ")[0]
        try:
            if plan.entry("s", s) is not None:
                out[g] = plan.color("s", s)
        except Exception:
            pass
    if len(set(out.values())) < len(out):          # same sample, different conditions
        return {}
    return out


def lab_record(result, files, cfg_text, graph_png=None, qc=None, qc_index=None):
    rows = [r for r in result["groups"]]
    head = ["Sample", "Condition", "Time", "Wells", "Alive (mean)", "Survival % (mean ± SD)"]
    tab = []
    for r in rows:
        tm = f"{r['time_h']:g} h" if r.get("time_h") is not None else f"T{r['time_point']}"
        sv, sd = r.get("survival mean"), r.get("survival SD")
        svt = "" if sv is None or not np.isfinite(sv) else f"{sv:.1f}" + (
            f" ± {sd:.1f}" if sd is not None and np.isfinite(sd) else "")
        al = r.get("alive mean")
        tab.append([r["sample"], r["condition"], tm, str(r["wells"]),
                    "" if al is None or not np.isfinite(al) else f"{al:.1f}", svt])
    n_img = len([r for r in result["rows"] if "alive" in r])
    wells = len({(r["plate"], r["well"]) for r in result["rows"]})
    import re as _re
    text = f"{wells} wells, {n_img} images. " + _re.sub(r"<[^>]+>", "", cfg_text or "")
    rec = {"kind": "counting", "title": "Counting over time", "text": text,
           "summary": {"head": head, "rows": tab}, "files": [f for f in files if f]}
    if graph_png:
        rec["graph"] = str(graph_png)
    if qc:
        rec["qc"] = str(qc)
    if qc_index:
        rec["qc_index"] = str(qc_index)
    return rec


# ==========================================================================
# counting step "Samples": which sample / condition is in which well
# ==========================================================================
class WellSamples(QtWidgets.QWidget):
    """The wells that will be counted with their sample and condition - the names the
    graphs show. Type into a cell (with several rows selected: all of them), paste a column
    from Excel (Ctrl+V), or take them from a plate of the lab book."""

    changed = Signal()
    COLS = ["Well", "Sample", "Condition", "Images"]

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.wells = []
        self._sync = False
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(5)
        self.tbl = QtWidgets.QTableWidget(0, len(self.COLS))
        self.tbl.setHorizontalHeaderLabels(self.COLS)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.verticalHeader().setDefaultSectionSize(22)
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        hh.setSectionResizeMode(2, QtWidgets.QHeaderView.Stretch)
        hh.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeToContents)
        self.tbl.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectItems)
        self.tbl.setEditTriggers(QtWidgets.QAbstractItemView.DoubleClicked |
                                 QtWidgets.QAbstractItemView.EditKeyPressed |
                                 QtWidgets.QAbstractItemView.AnyKeyPressed)
        self.tbl.setMinimumHeight(180)
        self.tbl.itemChanged.connect(self._edited)
        self.tbl.installEventFilter(self)
        v.addWidget(self.tbl, 1)
        g = QtWidgets.QGridLayout()
        g.setSpacing(4)
        for i, (text, fn, tip) in enumerate((
                ("From plate plan…", self.from_plate,
                 "Sample and condition of every well from a plate of the plate plan "
                 "(wells by name A01 … or in the order of the series)"),
                ("Wells from names", self.wells_from_names,
                 "Finds the well (A01, B3 …) in the position or file names"),
                ("All images…", lambda: self.win.samples_dialog(),
                 "The full table: every image with sample, condition, well, plate and time"),
                ("Refresh", self.refresh, "Reads the images again"))):
            b = QtWidgets.QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            g.addWidget(b, i // 2, i % 2)
        v.addLayout(g)
        self.lbl = QtWidgets.QLabel("")
        self.lbl.setObjectName("hint")
        self.lbl.setWordWrap(True)
        v.addWidget(self.lbl)

    def refresh(self):
        items = list(getattr(self.win, "items", []) or [])
        try:
            self.wells = plan_timecourse(self.win, items)[0] if items else []
        except Exception:
            traceback.print_exc()
            self.wells = []
        from .graphs import PALETTE
        names = list(OrderedDict((e["group"], None) for e in self.wells))
        cols = group_colors(self.win, names)
        col = {g: cols.get(g, PALETTE[i % len(PALETTE)]) for i, g in enumerate(names)}
        many = len({e["plate"] for e in self.wells}) > 1
        self._sync = True
        try:
            self.tbl.setRowCount(len(self.wells))
            for r, e in enumerate(self.wells):
                well = f"{e['plate']} · {e['well']}" if many else e["well"]
                vals = [well, e["sample"], e["condition"], str(len(e["points"]))]
                for c, val in enumerate(vals):
                    it = self.tbl.item(r, c)
                    if it is None:
                        it = QtWidgets.QTableWidgetItem()
                        self.tbl.setItem(r, c, it)
                    it.setText(val or "")
                    fl = Qt.ItemIsEnabled | Qt.ItemIsSelectable
                    if c in (1, 2):
                        fl |= Qt.ItemIsEditable
                    it.setFlags(fl)
                    if c == 0:
                        it.setIcon(_dot(col.get(e["group"], "#888888")) if e["group"] else
                                   QtGui.QIcon())
                        it.setToolTip(f"{e['plate']} {e['well']} – "
                                      f"{len(e['points'])} images / time points")
        finally:
            self._sync = False
        miss = sum(1 for e in self.wells if not e["sample"])
        if not self.wells:
            self.lbl.setText("Open the images first (Explorer).")
        else:
            self.lbl.setText(
                f"{len(self.wells)} wells, {len(names)} groups in the graphs"
                + (f" · <span style='color:#ffb454'>{miss} wells without a sample</span>"
                   if miss else "")
                + ". Type into a cell (several rows selected: all of them) or paste a column "
                  "(Ctrl+V).")
        self.changed.emit()

    # ---------------------------------------------------------------- editing
    def _rows_for(self, row, col):
        sel = sorted({i.row() for i in self.tbl.selectedIndexes() if i.column() == col})
        return sel if row in sel and len(sel) > 1 else [row]

    def _set(self, rows, field, value):
        for r in rows:
            if 0 <= r < len(self.wells):
                for pt in self.wells[r]["points"]:
                    self.win.meta.set(key_of(pt["path"], pt["p"]), field, value)
        if hasattr(self.win, "_save"):
            self.win._save()
        QtCore.QTimer.singleShot(0, self.refresh)

    def _edited(self, it):
        if self._sync or it.column() not in (1, 2):
            return
        field = "sample" if it.column() == 1 else "condition"
        self._set(self._rows_for(it.row(), it.column()), field, it.text().strip())

    def eventFilter(self, obj, ev):
        if obj is self.tbl and ev.type() == QtCore.QEvent.KeyPress:
            if ev.matches(QtGui.QKeySequence.Paste):
                self.paste()
                return True
            if ev.key() in (Qt.Key_Delete, Qt.Key_Backspace) and \
                    self.tbl.state() != QtWidgets.QAbstractItemView.EditingState:
                for c, field in ((1, "sample"), (2, "condition")):
                    rows = sorted({i.row() for i in self.tbl.selectedIndexes()
                                   if i.column() == c})
                    if rows:
                        self._set(rows, field, None)
                return True
        return False

    def paste(self):
        text = QtWidgets.QApplication.clipboard().text()
        lines = [ln for ln in text.replace("\r", "").split("\n")]
        while lines and not lines[-1].strip():
            lines.pop()
        if not lines:
            return
        r0, c0 = self.tbl.currentRow(), max(1, self.tbl.currentColumn())
        if r0 < 0:
            r0 = 0
        for k, ln in enumerate(lines):
            cells = ln.split("\t")
            for j, val in enumerate(cells[:2]):
                c = c0 + j
                if c in (1, 2) and r0 + k < len(self.wells):
                    field = "sample" if c == 1 else "condition"
                    for pt in self.wells[r0 + k]["points"]:
                        self.win.meta.set(key_of(pt["path"], pt["p"]), field, val.strip())
        if hasattr(self.win, "_save"):
            self.win._save()
        self.refresh()

    # ---------------------------------------------------------------- helpers
    def _info(self, path, p):
        infos = self.win.ws.series_infos(path) or []
        return infos[p] if p < len(infos) else None

    def wells_from_names(self):
        n = 0
        for path, p in self.win.items:
            info = self._info(path, p)
            w = parse_well(info.label if info else "") or parse_well(Path(path).stem)
            if w:
                self.win.meta.set(key_of(path, p), "well", w)
                n += 1
        if hasattr(self.win, "_save"):
            self.win._save()
        self.refresh()
        self.win.status(f"Wells found for {n} images" if n else
                        "No well names (A01, B3 …) in the position or file names – use "
                        "'From plate plan…' (in order)", "ok" if n else "warn", 8000)

    def from_plate(self):
        from .samples import LinkPlateDialog, link_items_to_plate
        plan = getattr(self.win, "plan", None)
        if plan is None or not plan.plates:
            QtWidgets.QMessageBox.information(
                self, "From the plate plan", "The plate plan has no plate yet.\n\n"
                "Plates & Slides › Plate plan: draw the plate with its samples and conditions, then "
                "come back here.")
            return
        d = LinkPlateDialog(self, plan)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return
        uid, how, order, per_file = d.values()
        n = link_items_to_plate(self.win.meta, list(self.win.items), self._info, plan, uid,
                                how, order, per_file, take_names=True)
        if hasattr(self.win, "_save"):
            self.win._save()
        self.refresh()
        self.win.status(f"{n} images linked to '{plan.plate_name(uid)}'" if n else
                        "No image could be linked – no well names found (try 'in order')",
                        "ok" if n else "warn", 8000)


def _dot(color):
    pm = QtGui.QPixmap(12, 12)
    pm.fill(Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setBrush(QtGui.QColor(color))
    p.setPen(Qt.NoPen)
    p.drawEllipse(1, 1, 10, 10)
    p.end()
    return QtGui.QIcon(pm)
