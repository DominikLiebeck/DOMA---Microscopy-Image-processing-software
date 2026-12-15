"""Restores the channel information of TIFF crops that older DOMA versions exported without it
(channel names, colours, dyes, wavelengths): every crop is matched to its original image by its
file name ("012_<section>_<file name>_S003.tif") and gets the original's channel information.
The pixel data stay exactly as they are."""

import os
import re
import threading
import traceback
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Qt

from .core import COLOR_CYCLE, DOMA_CH_TAG, channel_info, save_tiff

CROP_RE = re.compile(r"^\d{3}_(.+)_S(\d{3,})\.tiff?$", re.I)


def _stem(p):
    s = Path(p).stem
    return s[:-4] if s.lower().endswith(".ome") else s


def index_sources(folders, cancel=None):
    """stem (lower case) -> [paths] of every supported image below the folders (crops and
    '*_crops' folders left out)."""
    from .readers import is_supported
    out = {}
    for root in folders:
        for dirpath, dirnames, files in os.walk(root):
            if cancel is not None and cancel.is_set():
                return out
            dirnames[:] = [d for d in dirnames if not d.startswith(".")
                           and not d.lower().endswith("_crops")]
            for f in files:
                if is_supported(f) and not CROP_RE.match(f):
                    out.setdefault(_stem(f).lower(), []).append(os.path.join(dirpath, f))
    return out


def match(crop_name, index):
    """(source path, series 0-based) of a crop, or (None, reason)."""
    m = CROP_RE.match(Path(crop_name).name)
    if not m:
        return None, "name does not look like a DOMA crop"
    middle, series = m.group(1).lower(), int(m.group(2)) - 1
    hits = [s for s in index if middle == s or middle.endswith("_" + s)]
    if not hits:
        return None, "original image not found"
    best = max(hits, key=len)
    prefix = middle[:len(middle) - len(best)]

    def score(path):                    # same file name in several folders: the folder named
        parts = [x.lower() for x in Path(path).parent.parts[-3:]]     # in the crop name first
        return -sum(1 for x in parts if x and x in prefix)
    paths = sorted(index[best], key=score)
    return (paths, series), ""


def has_channel_info(path):
    import tifffile
    try:
        with tifffile.TiffFile(str(path)) as tf:
            info = str((tf.imagej_metadata or {}).get("Info") or "")
        return DOMA_CH_TAG.strip() in info
    except Exception:
        return False


def restore_one(crop, paths, series, pool):
    """Writes the channel information of the original into the crop. Returns '' or a reason."""
    import tifffile
    from .chcolors import auto_colors
    from .core import guess_bf
    info = None
    for src in paths:                       # several files of that name: the one that fits
        try:
            r = pool.get(src)
            if series < r.n_series:
                cand = r.series(series)
                info = cand if info is None else info
                break
        except Exception:
            continue
    if info is None:
        return "original has no such series"
    with tifffile.TiffFile(str(crop)) as tf:
        s = tf.series[0]
        data = s.asarray()
        axes = s.axes
        ij = tf.imagej_metadata or {}
        page = tf.pages[0]
        res = page.tags.get("XResolution"), page.tags.get("YResolution")
        vx = vy = None
        try:
            xr, yr = res[0].value, res[1].value
            vx, vy = xr[1] / xr[0], yr[1] / yr[0]
            if str(ij.get("unit", "")).lower() not in ("micron", "um", "µm", "\\u00b5m"):
                vx = vy = None
        except Exception:
            pass
        vz = ij.get("spacing")
    # to (C, Y, X) or (Z, C, Y, X)
    if axes == "YX":
        data = data[None]
    elif axes == "ZYX":
        data = data[:, None]
    elif axes not in ("CYX", "ZCYX"):
        return f"unexpected layout {axes}"
    n_ch = data.shape[1] if data.ndim == 4 else data.shape[0]
    if n_ch != info.n_ch:
        return f"{n_ch} channels in the crop, {info.n_ch} in the original"
    meta = (info.extra or {}).get("ch_meta")
    auto = auto_colors(list(info.names), meta, guess_bf(list(info.names)))
    colors = [COLOR_CYCLE[i][1] for i, _s in auto]
    tmp = Path(str(crop) + ".tmp.tif")
    save_tiff(tmp, data, vx, vy, vz, channels=channel_info(info, colors))
    for k in range(20):                 # Windows: the file can be busy for a moment (preview,
        try:                            # antivirus, Nextcloud / OneDrive)
            os.replace(tmp, crop)
            break
        except PermissionError:
            if k == 19:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                return "file in use by another program"
            import time
            time.sleep(0.25)
    return ""


def run(crops, folders, progress=None, cancel=None, force=False):
    """Returns {"done": [...], "skipped": [...], "failed": [(path, reason)]}."""
    from .core import ReaderPool
    out = {"done": [], "skipped": [], "failed": []}
    index = index_sources(folders, cancel)
    pool = ReaderPool(max_open=4)
    try:
        for k, c in enumerate(crops):
            if cancel is not None and cancel.is_set():
                break
            if progress:
                progress(k, len(crops), Path(c).name)
            if not force and has_channel_info(c):
                out["skipped"].append(c)
                continue
            hit, why = match(c, index)
            if hit is None:
                out["failed"].append((c, why))
                continue
            try:
                err = restore_one(c, hit[0], hit[1], pool)
            except Exception as e:
                traceback.print_exc()
                err = str(e)
            if err:
                out["failed"].append((c, err))
            else:
                out["done"].append(c)
    finally:
        pool.close()
    return out


def dialog(win):
    """Tools › Restore Channel Info of TIFF Crops…"""
    start = str(win.out_dir or Path.home())
    crops_dir = QtWidgets.QFileDialog.getExistingDirectory(
        win, "1/2 · Folder with the TIFF crops (sub folders included)", start)
    if not crops_dir:
        return
    src_dir = QtWidgets.QFileDialog.getExistingDirectory(
        win, "2/2 · Folder with the original images (.nd2, .czi, .lif … sub folders included)",
        str(Path(crops_dir).parent))
    if not src_dir:
        return
    crops = sorted(str(p) for p in Path(crops_dir).rglob("*")
                   if p.suffix.lower() in (".tif", ".tiff") and CROP_RE.match(p.name)
                   and not p.name.endswith(".tmp.tif"))
    if not crops:
        QtWidgets.QMessageBox.information(win, "Restore channel info",
                                          "No DOMA crops (e.g. 001_…_S001.tif) in this folder.")
        return
    r = QtWidgets.QMessageBox.question(
        win, "Restore channel info",
        f"{len(crops)} crops in\n{crops_dir}\n\nget the channel names, colours and dyes of "
        f"their originals in\n{src_dir}\n\nThe pixel data stay unchanged. Continue?")
    if r != QtWidgets.QMessageBox.Yes:
        return
    for p in crops:                     # Windows: files DOMA has open cannot be replaced
        try:
            win.pool.discard(p)
        except Exception:
            pass
    dlg = QtWidgets.QProgressDialog("Looking for the original images …", "Cancel", 0,
                                    len(crops), win)
    dlg.setWindowTitle("Restore channel info")
    dlg.setWindowModality(Qt.WindowModal)
    dlg.setMinimumDuration(0)
    cancel = threading.Event()
    dlg.canceled.connect(cancel.set)
    state = {"res": None, "prog": (0, len(crops), "")}

    def job():
        try:
            state["res"] = run(crops, [src_dir],
                               lambda a, b, t: state.__setitem__("prog", (a, b, t)), cancel)
        except Exception as e:
            traceback.print_exc()
            state["res"] = {"error": str(e)}
    th = threading.Thread(target=job, daemon=True, name="croptags")
    th.start()
    while th.is_alive():
        a, b, t = state["prog"]
        dlg.setValue(a)
        if t:
            dlg.setLabelText(f"{a + 1} / {b}  ·  {t}")
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 50)
        th.join(0.05)
    dlg.close()
    res = state["res"] or {}
    if "error" in res:
        QtWidgets.QMessageBox.warning(win, "Restore channel info", res["error"])
        return
    done, skipped, failed = res.get("done", []), res.get("skipped", []), res.get("failed", [])
    for p in done:                              # DOMA reads these files again
        try:
            win.pool.discard(p)
            if p in getattr(win.ws, "infos", {}):
                win.ws.probe_now(p)
        except Exception:
            pass
    msg = f"Channel info restored: {len(done)} crop(s)."
    if skipped:
        msg += f"\nAlready had it: {len(skipped)}."
    if failed:
        msg += f"\nNot possible: {len(failed)}\n" + "\n".join(
            f"  {Path(p).name}: {why}" for p, why in failed[:12])
        if len(failed) > 12:
            msg += f"\n  … and {len(failed) - 12} more"
    QtWidgets.QMessageBox.information(win, "Restore channel info", msg)
    try:
        win.status(f"Channel info restored for {len(done)} crop(s)", "ok", 8000)
        if done and win.mode == "classify":
            win.cls.data = None
            win.cls.show_current()
        elif done and win.cur:
            win.open_item(win.items.index(win.cur)) if win.cur in win.items else None
    except Exception:
        traceback.print_exc()
