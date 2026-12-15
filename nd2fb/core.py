"""Core logic without any GUI: reading ND2 files, caching, rendering panels,
building the PDF and storing the session."""

import json
import os
import re
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")                     # PDF rendering only, never opens a window
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg

from . import APP_FULL_NAME, APP_NAME

# ---- Settings ---------------------------------------------------------------
AUTO_PCT = (0.1, 99.95)         # initial / auto contrast (percentiles)
AUTO_PCT_BF = (0.5, 99.5)       # brightfield
CACHE_MB = 1500                 # cache for full-resolution planes
PREFETCH_MAX = 80               # max. Z planes prefetched per image
NAV_BASE_MAX = 1600             # overview: max. pixels of the base view
PREVIEW_MAX_PX = 1200           # preview: max. pixels per panel
SB_EDGE_X = 0.04                # scale bar distance from the edge (fraction of image)
SB_EDGE_Y = 0.035
# PDF layout (inches)
PDF_MARGIN = 0.35
PDF_CAPTION_H = 0.27
PDF_COL_GAP = 0.04
PDF_ROW_GAP = 0.07
PDF_TITLE_H = 0.30              # space for the PDF title on every page
PDF_SECTION_H = 0.30            # space for a section heading (condition)
# Minimum resolution in the PDF: smaller crops are enlarged by exact pixel repetition
PDF_DPI_CHOICES = [(0, "Original pixels"), (300, "≥ 300 dpi"),
                   (600, "≥ 600 dpi"), (1200, "≥ 1200 dpi")]
SESSION_FILE = "figure_session.json"
SESSION_VERSION = 4
# -----------------------------------------------------------------------------

BF_KEYWORDS = ("bright", "bf", "dic", "phase", "trans", "tl", "td")
COLOR_CYCLE = [("Red", (1, 0, 0)), ("Green", (0, 1, 0)), ("Blue", (0, 0.4, 1)),
               ("Magenta", (1, 0, 1)), ("Cyan", (0, 1, 1)), ("Yellow", (1, 1, 0)),
               ("Gray", (1, 1, 1))]
GRAY_IDX = len(COLOR_CYCLE) - 1
SINGLE_MODES = [("color", "Channels in color"), ("gray", "Channels in gray"),
                ("gray_inv", "Channels inverted")]
SB_POS = [("lr", "↘ bottom right"), ("ll", "↙ bottom left"),
          ("ul", "↖ top left"), ("ur", "↗ top right")]
# columns of rows with different channels (images with different numbers of channels)
ALIGN_MODES = [("auto", "Automatic"), ("channels", "Same channel, same column"),
               ("merge_right", "Merge in the last column"), ("left", "Compact (left-aligned)")]


# --------------------------------------------------------------------------
# Reading files (ND2, LIF, CZI, TIFF - see readers.py)
# --------------------------------------------------------------------------
from .readers import is_supported, open_image   # noqa: E402


class ReaderPool:
    """Keeps recently used files open (at most max_open). Readers reopen themselves if
    they were closed in the meantime, so eviction is always safe."""
    reader_cls = None           # tests may set a fake reader class

    def __init__(self, max_open=16):
        self._r = OrderedDict()
        self._lock = threading.Lock()
        self.max_open = max_open

    def get(self, path):
        path = str(path)
        evict = []
        with self._lock:
            if path in self._r:
                self._r.move_to_end(path)
                return self._r[path]
            r = self.reader_cls(path) if self.reader_cls else open_image(path)
            self._r[path] = r
            while len(self._r) > self.max_open:
                evict.append(self._r.popitem(last=False)[1])
        for e in evict:
            e.close()
        return r

    def discard(self, path):
        """Close a file so Windows releases it (e.g. after removing it from the project)."""
        with self._lock:
            r = self._r.pop(str(path), None)
        if r is not None:
            r.close()

    def close(self):
        with self._lock:
            readers, self._r = list(self._r.values()), OrderedDict()
        for r in readers:
            r.close()


class SourceCache:
    """LRU cache limited in megabytes, thread-safe."""

    def __init__(self, max_mb):
        self.max_bytes = max_mb * 1e6
        self.d, self.size, self.lock = OrderedDict(), 0, threading.Lock()

    def get(self, key):
        with self.lock:
            if key in self.d:
                self.d.move_to_end(key)
                return self.d[key]
        return None

    def has(self, key):
        with self.lock:
            return key in self.d

    def put(self, key, val):
        with self.lock:
            if key in self.d:
                self.size -= self.d.pop(key).nbytes
            self.d[key] = val
            self.size += val.nbytes
            while self.size > self.max_bytes and len(self.d) > 1:
                _, v = self.d.popitem(last=False)
                self.size -= v.nbytes

    def drop_file(self, path):
        with self.lock:
            for k in [k for k in self.d if k[0] == str(path)]:
                self.size -= self.d.pop(k).nbytes

    def clear(self, keep=None):
        """Frees the cache (low memory); `keep` stays."""
        with self.lock:
            for k in [k for k in self.d if k != keep]:
                self.size -= self.d.pop(k).nbytes

    def set_budget(self, max_mb):
        with self.lock:
            self.max_bytes = max_mb * 1e6
            while self.size > self.max_bytes and len(self.d) > 1:
                _, v = self.d.popitem(last=False)
                self.size -= v.nbytes


def cache_budget_mb():
    """Image cache: 15 % of the memory of the computer (300 - 1500 MB)."""
    from .sysutil import mem_info
    tot, _a = mem_info()
    if not tot:
        return CACHE_MB
    return int(max(300, min(CACHE_MB, 0.15 * tot / 1e6)))


def get_plane_cached(cache, reader, path, p, z, t=0):
    key = (str(path), p, "plane", z) if not t else (str(path), p, "plane", z, "t", int(t))
    arr = cache.get(key) if cache is not None else None
    if arr is None:
        arr = reader.get_plane(p, z, int(t)) if t else reader.get_plane(p, z)
        if cache is not None:
            cache.put(key, arr)
    return arr


def load_source(reader, p, mode, z, zmin, zmax, cache=None, t=0):
    """Source (C, Y, X): a single plane or a maximum projection (streamed, low memory),
    of time point t (time-lapse files)."""
    if mode == "mip":
        out = None
        for zz in range(zmin, zmax + 1):
            pl = get_plane_cached(cache, reader, reader.path, p, zz, t)
            out = pl.copy() if out is None else np.maximum(out, pl, out=out)
        return out
    return get_plane_cached(cache, reader, reader.path, p, z, t)


def time_text(info, t):
    """'T 3/25 · 1.5 h' (time of the time point if the file knows it)."""
    n_t = max(1, int(getattr(info, "n_t", 1) or 1))
    s = f"T {int(t) + 1}/{n_t}"
    th = getattr(info, "t_h", None)
    if th and int(t) < len(th) and th[int(t)] is not None:
        h = float(th[int(t)])
        s += f" \u00b7 {h * 60:.0f} min" if abs(h) < 1 else f" \u00b7 {h:.1f} h"
    return s


# --------------------------------------------------------------------------
# Rendering panels (preview and PDF use the same functions)
# --------------------------------------------------------------------------
def roi_to_box(roi, px_um, W, H):
    if roi is None:
        return 0, W, 0, H
    side = int(min(max(2, round(roi["side_um"] / px_um)), W, H))
    x0 = int(np.clip(round(roi["cx"] - side / 2), 0, W - side))
    y0 = int(np.clip(round(roi["cy"] - side / 2), 0, H - side))
    return x0, x0 + side, y0, y0 + side


def reduce_mean(a, f):
    """Block average of a 2D array by the integer factor f (-> float32)."""
    h, w = a.shape
    hh, ww = (h // f) * f, (w // f) * f
    a = a[:hh, :ww]
    if f <= 1:
        return a.astype(np.float32)
    if a.dtype in (np.uint8, np.uint16):
        x = a.reshape(hh // f, f, ww).sum(axis=1, dtype=np.uint32)
        x = x.reshape(hh // f, ww // f, f).sum(axis=2, dtype=np.uint32)
        return x.astype(np.float32) / float(f * f)
    return a.astype(np.float32).reshape(hh // f, f, ww // f, f).mean(axis=(1, 3))


def block_mean(a, f):
    return np.stack([reduce_mean(a[c], f) for c in range(a.shape[0])])


def norm_img(img, lo, hi):
    return np.clip((img - np.float32(lo)) / np.float32(max(hi - lo, 1e-6)), 0, 1)


def screen_blend(norms, colors, flags):
    """Merge via 'screen' blending of the selected channels (like Fiji merge, no clipping)."""
    ref = next(n for n in norms if n is not None)
    h, w = ref.shape
    res = np.ones((h, w, 3), dtype=np.float32)
    for n, col, on in zip(norms, colors, flags):
        if on and n is not None:
            res *= 1 - n[..., None] * np.asarray(col, dtype=np.float32)
    return 1 - res


def to_u8(x):
    return (x * 255 + 0.5).astype(np.uint8)


def channel_rgb(norm, col, mode):
    if mode == "gray_inv":                    # inverted gray (dark signal on white)
        g = to_u8(1 - norm)
        return np.repeat(g[..., None], 3, axis=2)
    col = col if mode == "color" else (1, 1, 1)
    return to_u8(norm[..., None] * np.asarray(col, np.float32))


def single_mode_of(spec):
    return spec.get("single_mode") or ("gray" if spec.get("single_gray") else "color")


def shown_channels(spec):
    """Channels that get their own panel (the merge may contain more)."""
    n = len(spec["names"])
    single = spec.get("single") or [True] * n
    return [c for c in range(n) if c < len(single) and single[c]]


def n_panels_of(spec):
    return len(shown_channels(spec)) + (1 if any(spec["comp"]) else 0) + \
        (1 if spec.get("zoom") else 0)


# ---- zoom panel: an enlarged part of the merge, framed in the merge -----------------------
ZOOM_COLORS = ["white", "yellow", "cyan", "magenta", "red", "green", "orange", "black"]


def zoom_box(zoom, px_um, W, H):
    """(x0, x1, y0, y1) of the zoom region in image pixels (square, inside the image)."""
    side = int(round(float(zoom.get("side_um", 1.0)) / max(float(px_um), 1e-12)))
    side = max(4, min(side, W, H))
    x0 = int(round(float(zoom.get("cx", W / 2)) - side / 2))
    y0 = int(round(float(zoom.get("cy", H / 2)) - side / 2))
    x0 = max(0, min(x0, W - side))
    y0 = max(0, min(y0, H - side))
    return x0, x0 + side, y0, y0 + side


def zoom_factor(spec, W, H):
    if not spec.get("zoom"):
        return 1.0
    x0, x1, y0, y1 = roi_to_box(spec["roi"], spec["px_um"], W, H)
    zx0, zx1, _zy0, _zy1 = zoom_box(spec["zoom"], spec["px_um"], W, H)
    return max(x1 - x0, y1 - y0) / max(zx1 - zx0, 1)


def zoom_title(spec, W, H):
    f = zoom_factor(spec, W, H)
    t = (spec["zoom"].get("title") or "").strip() or "Zoom"
    return f"{t} ({f:.1f}\u00d7)".replace(".0\u00d7", "\u00d7") if f > 1.05 else t


def zoom_panel(src, spec, max_px=None):
    """(title, RGB, px_eff, box) of the zoom panel: the merge of the zoom region (the shown
    channels if no channel is in the merge); None without zoom."""
    z = spec.get("zoom")
    if not z:
        return None
    C, H, W = src.shape
    box = zoom_box(z, spec["px_um"], W, H)
    x0, x1, y0, y1 = box
    raw = src[:, y0:y1, x0:x1]
    f = 1
    if max_px and max(raw.shape[1:]) > max_px:
        f = int(np.ceil(max(raw.shape[1:]) / max_px))
    raw = block_mean(raw, f)
    flags = list(spec["comp"]) if any(spec["comp"]) else \
        [c in shown_channels(spec) for c in range(C)]
    colors = [tuple(c) for c in spec["colors"]]
    norms = [norm_img(raw[c], *spec["ranges"][c]) if flags[c] else None for c in range(C)]
    if not any(n is not None for n in norms):
        return None
    rgb = to_u8(screen_blend(norms, colors, flags))
    return zoom_title(spec, W, H), rgb, spec["px_um"] * f, box


def zoom_scalebar(sb, w_um):
    """Scale bar of the zoom panel: the figure's length if it fits, else a round shorter one."""
    if not sb or not sb.get("on"):
        return sb
    um = float(sb.get("um", 10))
    if um <= 0.45 * w_um:
        return sb
    lim = 0.3 * w_um
    best = None
    for e in range(-3, 5):
        for m in (1, 2, 5):
            v = m * 10.0 ** e
            if v <= lim:
                best = v
    return dict(sb, um=round(best, 6)) if best else dict(sb, on=False)


def comp_title_of(spec):
    return (spec.get("comp_title") or "").strip() or "Merge"


def column_layout(specs, align="auto"):
    """Column of every panel of every row. Returns (n_columns, [[column per panel], ...]).
    align: "channels"    - channels with the same name share a column, merge in the last one
           "merge_right" - channels from the left, merge always in the last column
           "left"        - every row from the left (compact)
           "auto"        - "channels" if that needs no extra columns, else "merge_right"
    Rows with all channels shown in the same order look identical in every mode."""
    if not specs:
        return 1, []
    npan = [n_panels_of(sp) for sp in specs]
    if align == "left":
        return max(1, max(npan)), [list(range(n)) for n in npan]
    any_merge = any(any(sp["comp"]) for sp in specs)
    cols, keys_per = [], []
    for sp in specs:
        seen, keys = {}, []
        for c in shown_channels(sp):
            nm = str(sp["names"][c]).strip().lower()
            keys.append((nm, seen.get(nm, 0)))
            seen[nm] = keys[-1][1] + 1
        keys_per.append(keys)
        prev = None                     # column of the previous channel of this row
        for i, k in enumerate(keys):
            if k in cols:
                prev = cols.index(k)
                continue
            if prev is None:            # before the first known channel of this row
                nxt = next((cols.index(q) for q in keys[i + 1:] if q in cols), len(cols))
                cols.insert(nxt, k)
                prev = nxt
            else:                       # right after the previous channel of this row
                prev += 1
                cols.insert(prev, k)
    any_zoom = any(sp.get("zoom") for sp in specs)
    nz = 1 if any_zoom else 0
    n_right = max(len(k) for k in keys_per) + (1 if any_merge else 0) + nz
    n_named = len(cols) + (1 if any_merge else 0) + nz
    if align == "auto":
        align = "channels" if n_named <= n_right else "merge_right"
    out = []
    if align == "channels":
        for sp, keys in zip(specs, keys_per):
            out.append([cols.index(k) for k in keys] + ([len(cols)] if any(sp["comp"]) else [])
                       + ([n_named - 1] if sp.get("zoom") else []))
        return max(1, n_named), out
    for sp, keys in zip(specs, keys_per):            # merge_right
        out.append(list(range(len(keys))) + ([n_right - 1 - nz] if any(sp["comp"]) else [])
                   + ([n_right - 1] if sp.get("zoom") else []))
    return max(1, n_right), out


def panels_from_crop(crop, spec):
    C = crop.shape[0]
    colors = [tuple(c) for c in spec["colors"]]
    shown = shown_channels(spec)
    need = set(shown) | {c for c in range(C) if spec["comp"][c]}
    norms = [norm_img(crop[c], *spec["ranges"][c]) if c in need else None for c in range(C)]
    mode = single_mode_of(spec)
    panels = [(spec["names"][c], channel_rgb(norms[c], colors[c], mode)) for c in shown]
    if any(spec["comp"]):
        panels.append((comp_title_of(spec), to_u8(screen_blend(norms, colors, spec["comp"]))))
    return panels


def title_colors(spec, n_panels=None):
    """Title color per panel (same order as panels_from_crop): channel color or None (black).
    White/gray would disappear on white paper -> black; the merge title stays black."""
    shown = shown_channels(spec)
    out = [None] * (len(shown) + (1 if any(spec["comp"]) else 0) + (1 if spec.get("zoom") else 0))
    if spec.get("title_color"):
        for k, c in enumerate(shown):
            col = tuple(float(v) for v in spec["colors"][c])
            if not (min(col) > 0.9):
                out[k] = col
    return out


def fit_text(t, max_in, renderer, dpi, min_fs=4.5):
    """Shrink (down to min_fs) and then shorten a text so it is at most max_in inches wide."""
    def width():
        return t.get_window_extent(renderer=renderer).width / dpi
    fs = t.get_fontsize()
    while width() > max_in and fs > min_fs:
        fs -= 0.25
        t.set_fontsize(fs)
    s = t.get_text()
    while width() > max_in and len(s) > 1:
        s = s[:-1]
        t.set_text(s.rstrip() + "…")


def make_panels(src, spec, max_px=None):
    """Returns ([(title, RGB uint8), ...], panel px_um, raw crop)."""
    C, H, W = src.shape
    x0, x1, y0, y1 = roi_to_box(spec["roi"], spec["px_um"], W, H)
    raw = src[:, y0:y1, x0:x1]
    f = 1
    if max_px and max(raw.shape[1:]) > max_px:
        f = int(np.ceil(max(raw.shape[1:]) / max_px))
    crop = block_mean(raw, f)
    return panels_from_crop(crop, spec), spec["px_um"] * f, raw


def nav_rgb(red, spec, mode):
    """Color the overview: merge or a single channel."""
    colors, rng = spec["colors"], spec["ranges"]
    if mode == "comp":
        flags = spec["comp"]
        if not any(flags):
            return np.zeros(red[0].shape + (3,), np.uint8)
        norms = [norm_img(red[c], *rng[c]) if flags[c] else None for c in range(len(red))]
        return to_u8(screen_blend(norms, colors, flags))
    c = int(mode)
    return channel_rgb(norm_img(red[c], *rng[c]), colors[c], single_mode_of(spec))


# Auto contrast (View > Auto Contrast Settings...).  Algorithm:
#   method "noise":      black = background level + k x background noise
#                        (background = most frequent intensity, noise = robust SD of the
#                        pixels darker than it), at most cap % of the way from the darkest
#                        (lo_p) to the brightest (hi_p) percentile, never below lo_p
#   method "percentile": black = lo_p-th percentile (classic, background stays grey)
#   white = hi_p-th percentile (100 - hi_p % of the pixels are saturated)
# Brightfield channels always use percentiles.
AUTO_DEFAULTS = {"method": "noise", "k": 1.0, "lo_p": 0.1, "hi_p": 99.95, "cap": 70.0}
AUTO = dict(AUTO_DEFAULTS)      # set from the user's settings (MainWindow)
# presets: (code, label, k or None = percentiles)
BG_LEVELS = [("off", "Off", None), ("low", "Low", 0.0), ("medium", "Medium", 1.0),
             ("high", "High", 2.0), ("max", "Very high", 3.0)]


def auto_preset(settings=None):
    """Preset code of the auto contrast settings ('custom' if none matches)."""
    st = settings or AUTO
    if st.get("method") == "percentile":
        return "off"
    for code, _, k in BG_LEVELS:
        if k is not None and abs(float(st.get("k", 0)) - k) < 1e-9:
            return code
    return "custom"


def auto_short(settings=None):
    """Short description: 'Off', 'Medium (1σ)', '1.5σ' ..."""
    st = settings or AUTO
    code = auto_preset(st)
    if code == "off":
        return "Off"
    k = f"{float(st.get('k', 0)):g}\u03c3"
    lab = dict((c, l) for c, l, _ in BG_LEVELS).get(code)
    return f"{lab} ({k})" if lab else k


def background_noise(v):
    """Background level (most frequent intensity) and its noise (standard deviation, from
    the spread of the pixels darker than the background - robust against the signal)."""
    v = np.asarray(v, np.float64)
    v = v[np.isfinite(v)]
    if v.size < 16:
        return (float(v.mean()) if v.size else 0.0), 0.0
    lo, hi = np.percentile(v, (0.2, 99.0))
    if hi <= lo:
        return float(lo), 0.0
    bins = int(min(512, max(16, hi - lo + 1))) if np.allclose(v[:1000], np.round(v[:1000])) \
        else 512
    h, e = np.histogram(v, bins=bins, range=(lo, hi))
    h = np.convolve(h, np.array([1, 2, 3, 2, 1], float), mode="same")
    k = int(np.argmax(h))
    mode = float((e[k] + e[k + 1]) / 2)
    below = mode - v[v <= mode]
    if below.size < 16:
        below = np.abs(v - mode)
    sd = 1.4826 * float(np.median(below))
    return mode, sd


def auto_levels(a, strength=None, brightfield=False, lo_p=None, hi_p=None, info=False,
                settings=None):
    """Display range (black, white, slider maximum) of an image for the auto contrast.
    strength: a preset code ('off', 'low', 'medium', 'high', 'max') instead of the settings;
    lo_p / hi_p: percentiles instead of the settings (brightfield);
    info=True: also returns a dict that says how black and white were found."""
    st = dict(AUTO)
    st.update(settings or {})
    if strength is not None:
        k = dict((c, f) for c, _, f in BG_LEVELS).get(strength)
        if k is None:
            st["method"] = "percentile"
        else:
            st.update(method="noise", k=k)
    lo_p = float(st["lo_p"] if lo_p is None else lo_p)
    hi_p = float(st["hi_p"] if hi_p is None else hi_p)
    d = {"method": "percentile" if brightfield else st["method"], "k": float(st["k"]),
         "lo_p": lo_p, "hi_p": hi_p, "cap": float(st["cap"]), "bg": None, "sd": None,
         "noise_black": None, "limit": None, "brightfield": bool(brightfield)}
    a = np.asarray(a)
    step = max(1, int(np.sqrt(a.size / 1_000_000)))
    v = (a[..., ::step, ::step] if a.ndim >= 2 else a).astype(np.float32).ravel()
    v = v[np.isfinite(v)]
    if v.size == 0:
        d.update(black=0.0, white=1.0)
        return (0.0, 1.0, 1.0, d) if info else (0.0, 1.0, 1.0)
    lo, hi, top = (float(x) for x in np.percentile(v, (lo_p, hi_p, 99.95)))
    d["pct_black"] = lo
    if d["method"] == "noise":
        bg, sd = background_noise(v)
        black = bg + d["k"] * sd
        d.update(bg=bg, sd=sd, noise_black=black)
        # keep at least (100 - cap) % of the range for the signal (dim images)
        cap = lo + d["cap"] / 100.0 * (hi - lo)
        if hi > lo and black > cap:
            black = cap
            d["limit"] = "cap"
        if black < lo:
            d["limit"] = "floor"            # the lo_p percentile is higher
        lo = max(lo, black)
    if hi <= lo:
        hi = lo + 1
    d.update(black=lo, white=hi)
    out = (lo, hi, max(top * 1.5, hi * 1.1))
    return out + (d,) if info else out


def auto_explain(d, html=False):
    """How black and white were found, in words (for tooltips and the settings dialog)."""
    def f(x):
        return "\u2013" if x is None else (f"{x:.0f}" if abs(x) >= 100 else f"{x:.3g}")
    b = (lambda t: f"<b>{t}</b>") if html else (lambda t: t)
    if d.get("brightfield"):
        black = f"black {b(f(d['black']))} = darkest {d['lo_p']:g} % (brightfield: percentiles)"
    elif d["method"] == "noise":
        black = (f"black {b(f(d['black']))} = background {f(d['bg'])} + {d['k']:g} \u00d7 "
                 f"noise {f(d['sd'])}")
        if d.get("limit") == "cap":
            black = (f"black {b(f(d['black']))} (background {f(d['bg'])} + {d['k']:g} \u00d7 "
                     f"noise {f(d['sd'])} = {f(d['noise_black'])}, limited to {d['cap']:g} % "
                     f"of the range: dim image)")
        elif d.get("limit") == "floor":
            black = (f"black {b(f(d['black']))} = darkest {d['lo_p']:g} % (background + "
                     f"{d['k']:g} \u00d7 noise = {f(d['noise_black'])} is lower)")
    else:
        black = f"black {b(f(d['black']))} = darkest {d['lo_p']:g} % of the pixels"
    white = f"white {b(f(d['white']))} = brightest {100 - d['hi_p']:.3g} % saturated"
    return f"{black}  \u00b7  {white}"


def compute_stats(src, bf):
    out = []
    for c in range(src.shape[0]):
        lo_p, hi_p = AUTO_PCT_BF if c == bf else (None, None)     # None: the settings
        lo, hi, r = auto_levels(src[c][::2, ::2], brightfield=(c == bf), lo_p=lo_p, hi_p=hi_p)
        out.append((float(lo), float(hi), float(r)))
    return out


def base_factor(W, H):
    return max(1, int(np.ceil(max(W, H) / NAV_BASE_MAX)))


def scalebar_geom(w, h, px_eff, sb):
    """Scale bar geometry in image pixels (shared by preview and PDF), or None."""
    if not sb.get("on") or px_eff <= 0:
        return None
    L = sb["um"] / px_eff
    if L < 1 or L > 0.9 * w:
        return None
    m = SB_EDGE_X * min(w, h)
    pos = sb.get("pos", "lr")
    x0, x1 = (w - m - L, w - m) if pos[1] == "r" else (m, m + L)
    if pos[0] == "l":       # lower
        yb, ty, below = h - SB_EDGE_Y * h, h - SB_EDGE_Y * h - 0.015 * h, False
    else:                   # upper
        yb, ty, below = SB_EDGE_Y * h, SB_EDGE_Y * h + 0.015 * h, True
    return x0, x1, yb, ty, below


def draw_scalebar(ax, w, h, px_eff, sb, fontsize=7, lw=2.0):
    g = scalebar_geom(w, h, px_eff, sb)
    if g is None:
        return False
    x0, x1, yb, ty, below = g
    col = sb.get("color", "white")
    ax.set_autoscale_on(False)
    ax.plot([x0, x1], [yb, yb], color=col, lw=lw, solid_capstyle="butt")
    ax.text((x0 + x1) / 2, ty, f"{sb['um']:g} µm", color=col, ha="center",
            va="top" if below else "bottom", fontsize=fontsize)
    return True


def natural_key(s):
    """Sort key so that 'Pos2' comes before 'Pos10'."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(s))]


def guess_bf(names):
    for i, nm in enumerate(names):
        if any(k in nm.lower() for k in BF_KEYWORDS):
            return i
    return None


def collect_files(inputs):
    """Expands files and folders (recursively) into a list of supported image paths."""
    files = []
    for s in inputs:
        p = Path(s).expanduser()
        if p.is_dir():
            files += sorted((f for f in p.rglob("*") if f.is_file() and is_supported(f)),
                            key=lambda f: natural_key(str(f)))
        elif p.is_file() and is_supported(p):
            files.append(p)
    out, seen = [], set()
    for f in files:
        r = f.resolve()
        if str(r) not in seen:
            seen.add(str(r))
            out.append(r)
    return out


# --------------------------------------------------------------------------
# TIFF (raw data of the crop)
# --------------------------------------------------------------------------
DOMA_CH_TAG = "DOMA channels: "


def channel_info(info, colors=None):
    """What a TIFF written by DOMA keeps about every channel of an image: its name in the
    original file, dye, wavelengths and display colour (0-255) - so that DOMA (channel colours,
    titles) and Fiji (LUTs, labels) know the channels again."""
    names = [str(x) for x in getattr(info, "names", [])]
    meta = list(((getattr(info, "extra", None) or {}).get("ch_meta")) or [])
    out = []
    for c, nm in enumerate(names):
        m = meta[c] if c < len(meta) and isinstance(meta[c], dict) else {}
        rgb = None
        if colors is not None and c < len(colors) and colors[c] is not None:
            col = [float(v) for v in colors[c]][:3]
            rgb = [int(round(v * 255)) if max(col) <= 1.0 else int(v) for v in col]
        elif m.get("rgb"):
            rgb = [int(v) for v in m["rgb"][:3]]
        out.append({"name": nm, "rgb": rgb, "em": m.get("em"), "ex": m.get("ex"),
                    "dye": m.get("dye") or ""})
    return out


def add_channel_tags(meta, channels, n_ch, n_z=1):
    """ImageJ metadata of a TIFF: channel names (Labels), colours (LUTs) and the full channel
    information as JSON in 'Info' (read again by readers.TIFFReader)."""
    if not channels or len(channels) != n_ch:
        return meta
    meta["Labels"] = [str(ch.get("name") or f"Channel {c + 1}")
                      for _z in range(max(1, int(n_z))) for c, ch in enumerate(channels)]
    ramp = np.arange(256, dtype=np.float32) / 255.0
    luts = []
    for ch in channels:
        rgb = ch.get("rgb") or [255, 255, 255]
        luts.append(np.stack([(ramp * float(v)).astype(np.uint8) for v in rgb[:3]]))
    meta["LUTs"] = luts
    meta["Info"] = DOMA_CH_TAG + json.dumps(channels)
    return meta


def save_tiff(path, data, vx=None, vy=None, vz=None, channels=None):
    """data: (C, Y, X) or (Z, C, Y, X) (ImageJ hyperstack). channels: channel_info()."""
    import tifffile
    d = data
    if d.dtype not in (np.uint8, np.uint16, np.float32):
        d = d.astype(np.float32)
    if d.ndim == 4:
        meta = {"axes": "ZCYX" if d.shape[1] > 1 else "ZYX"}
        if d.shape[1] > 1:
            meta["mode"] = "composite"
        else:
            d = d[:, 0]
        if vz:
            meta["spacing"] = vz
    else:
        meta = {"axes": "CYX" if d.shape[0] > 1 else "YX"}
        if d.shape[0] > 1:
            meta["mode"] = "composite"
        else:
            d = d[0]
    n_ch = data.shape[1] if data.ndim == 4 else data.shape[0]
    add_channel_tags(meta, channels, n_ch, data.shape[0] if data.ndim == 4 else 1)
    kwargs = {}
    if vx and vy:
        meta["unit"] = "micron"
        kwargs["resolution"] = (1.0 / vx, 1.0 / vy)
    tifffile.imwrite(str(path), d, imagej=True, metadata=meta, **kwargs)


# --------------------------------------------------------------------------
# PDF
# --------------------------------------------------------------------------
def safe_name(text, maxlen=80):
    """Text usable as a Windows file or folder name."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text or "").strip(" .")[:maxlen]


def build_pdf(entries, pool, out_pdf, rows_per_page=0, landscape=False, smooth=False,
              sb_all=False, workers=2, crops_dir=None, progress=None, cache=None, title="",
              min_dpi=0, section_new_page=False, _inspect=None, page_sink=None, preview_px=None,
              align="auto"):
    """Compact layout: panels side by side with minimal gaps, rows tightly stacked.
    entries: panel specs in PDF order, with section headings in between as
             {"_section": "Name"}.
    rows_per_page = 0 -> as many rows as fit on the page.
    title: heading on every page (and the PDF 'Title' property); empty = none.
    section_new_page: every section starts on a new page.
    page_sink: instead of writing a PDF, call page_sink(page_no, total, fig) for every page
               (layout preview); preview_px: reduce panels to this size for speed.
    align: column arrangement of rows with different channels (see column_layout)."""
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.lines import Line2D
    W_in, H_in = (11.69, 8.27) if landscape else (8.27, 11.69)
    margin, cap_h, col_gap, row_gap = PDF_MARGIN, PDF_CAPTION_H, PDF_COL_GAP, PDF_ROW_GAP
    pdf_title = (title or "").strip()
    title_h = PDF_TITLE_H if pdf_title else 0.0
    sec_h = PDF_SECTION_H

    specs = [e for e in entries if "_section" not in e]
    if not specs:
        raise ValueError("no panels")
    ncols, colpos = column_layout(specs, align)
    side = (W_in - 2 * margin - (ncols - 1) * col_gap) / ncols
    rowh = side + cap_h + row_gap
    avail = H_in - 2 * margin - title_h + row_gap
    rows_limit = rows_per_page if rows_per_page and rows_per_page > 0 else 10 ** 6

    # ---- plan pages: [("sec", title) | ("pan", panel index)] per page
    pages, cur, used, nrows, cur_sec = [], [], 0.0, 0, None

    def new_page(continued=True):
        nonlocal cur, used, nrows
        if cur:
            pages.append(cur)
        cur, used, nrows = [], 0.0, 0
        if continued and cur_sec:            # running section: repeat its heading
            cur.append(("sec", f"{cur_sec} (continued)"))
            used += sec_h

    pi = 0
    for e in entries:
        if "_section" in e:
            cur_sec = e["_section"]
            if cur and (section_new_page and any(t == "pan" for t, _ in cur)
                        or used + sec_h + rowh > avail):
                new_page(continued=False)
            cur.append(("sec", cur_sec))
            used += sec_h
        else:
            if cur and any(t == "pan" for t, _ in cur) and \
                    (used + rowh > avail or nrows >= rows_limit):
                new_page()
            cur.append(("pan", pi))
            used += rowh
            nrows += 1
            pi += 1
    if cur:
        pages.append(cur)
    total_pages = len(pages)

    # crops: one sub folder per section ("01_Section name"), in the order of the PDF
    crop_sub, k_sec, cur_dir = [], 0, None
    for e in entries:
        if "_section" in e:
            k_sec += 1
            cur_dir = f"{k_sec:02d}_{safe_name(e['_section'], 60) or 'Section'}"
        else:
            crop_sub.append(cur_dir)

    def render(i):
        spec = specs[i]
        reader = pool.get(spec["file"])
        src = load_source(reader, spec["series"], spec["z_mode"], spec["z"],
                          spec["zmin"], spec["zmax"], cache=cache, t=int(spec.get("t", 0) or 0))
        panels, px_eff, raw = make_panels(src, spec, max_px=preview_px if page_sink else None)
        box = roi_to_box(spec["roi"], spec["px_um"], src.shape[2], src.shape[1])
        zp = zoom_panel(src, spec, max_px=preview_px if page_sink else None)
        if page_sink is not None:
            return panels, px_eff, box, zp
        if crops_dir:
            d = Path(crops_dir) / crop_sub[i] if crop_sub[i] else Path(crops_dir)
            d.mkdir(parents=True, exist_ok=True)
            name = f"{i + 1:03d}_{reader.stem}_S{spec['series'] + 1:03d}.tif"
            info = reader.series(spec["series"])
            save_tiff(d / name, raw, info.vx if info.calibrated else None,
                      info.vy if info.calibrated else None,
                      channels=channel_info(info, spec.get("colors")))
        f = pixel_repeat_factor(raw.shape[1:], side, min_dpi) if not smooth else 1
        if f > 1:   # copy every pixel f x f exactly: sharp, no new values
            panels = [(t, np.repeat(np.repeat(rgb, f, axis=0), f, axis=1)) for t, rgb in panels]
            px_eff = px_eff / f
        if zp is not None and not smooth:
            fz = pixel_repeat_factor(zp[1].shape[:2], side, min_dpi)
            if fz > 1:
                zp = (zp[0], np.repeat(np.repeat(zp[1], fz, axis=0), fz, axis=1), zp[2] / fz,
                      zp[3])
        return panels, px_eff, box, zp

    page_panels = [[i for t, i in pg if t == "pan"] for pg in pages]
    futures = {}
    meta = {"Creator": f"{APP_NAME} - {APP_FULL_NAME}"}
    if pdf_title:
        meta["Title"] = pdf_title
    from contextlib import ExitStack
    with ExitStack() as stack:
        pdf = None if page_sink is not None else \
            stack.enter_context(PdfPages(str(out_pdf), metadata=meta))
        ex = stack.enter_context(ThreadPoolExecutor(max_workers=max(1, workers)))
        for page_no, pg in enumerate(pages, 1):
            for ahead in page_panels[page_no - 1:page_no + 1]:      # render 2 pages ahead
                for i in ahead:
                    if i not in futures:
                        futures[i] = ex.submit(render, i)

            fig = Figure(figsize=(W_in, H_in))
            rend = FigureCanvasAgg(fig).get_renderer()     # only used to measure text
            full_w = W_in - 2 * margin
            if pdf_title:
                t = fig.text(margin / W_in, (H_in - margin + 0.05) / H_in, pdf_title,
                             fontsize=11, fontweight="bold", va="top", ha="left")
                fit_text(t, full_w, rend, fig.dpi)
            y = H_in - margin - title_h               # top edge of the next element
            for kind, val in pg:
                if kind == "sec":
                    t = fig.text(margin / W_in, (y - 0.04) / H_in, val, fontsize=9,
                                 fontweight="bold", va="top", ha="left")
                    fit_text(t, full_w, rend, fig.dpi)
                    yl = (y - 0.22) / H_in
                    fig.add_artist(Line2D([margin / W_in, 1 - margin / W_in], [yl, yl],
                                          transform=fig.transFigure, lw=0.6, color="0.35"))
                    y -= sec_h
                    continue
                spec = specs[val]
                panels, px_eff, box, zp = futures.pop(val).result()
                n_main = len(panels)
                boxes = [box] * n_main
                pxs = [px_eff] * n_main
                if zp is not None:
                    panels = panels + [(zp[0], zp[1])]
                    boxes.append(zp[3])
                    pxs.append(zp[2])
                from .annotate import draw_mpl, panel_kinds, with_zoom
                annots = with_zoom(spec.get("annots") or [], spec, zp[3] if zp else None)
                kinds = panel_kinds(spec)
                t = fig.text(margin / W_in, (y - 0.02) / H_in, spec["caption"],
                             fontsize=7, va="top", ha="left")
                fit_text(t, full_w, rend, fig.dpi)
                tcols = title_colors(spec)
                for k, (ptitle, rgb) in enumerate(panels):
                    col = colpos[val][k]
                    ax = fig.add_axes([(margin + col * (side + col_gap)) / W_in,
                                       (y - cap_h - side) / H_in,
                                       side / W_in, side / H_in])
                    # for exporters that rebuild the page (PowerPoint): what this axes shows
                    ax._doma = {"spec": val, "k": k, "zoom": k >= n_main, "title": ptitle,
                                "px_um": pxs[k], "side_in": side, "col_gap": col_gap}
                    h, w = rgb.shape[:2]
                    # "none" = embed the original pixels unchanged (no resampling)
                    ax.imshow(rgb, interpolation="bilinear" if smooth else "none",
                              aspect="equal")
                    if tcols[k] is not None:
                        t = ax.set_title(ptitle, fontsize=6, pad=1.5, color=tcols[k],
                                         fontweight="bold")
                    else:
                        t = ax.set_title(ptitle, fontsize=6, pad=1.5)
                    # long channel names must not run into the neighbouring panel
                    fit_text(t, side + col_gap * 0.6, rend, fig.dpi)
                    ax.axis("off")
                    if annots:
                        draw_mpl(ax, annots, boxes[k], w, h,
                                 kinds[k] if k < len(kinds) else "comp", side, spec.get("roi"))
                    if k >= n_main:                       # zoom panel: its own scale bar
                        draw_scalebar(ax, w, h, pxs[k],
                                      zoom_scalebar(spec["scalebar"], w * pxs[k]))
                    elif sb_all or k == n_main - 1:
                        draw_scalebar(ax, w, h, px_eff, spec["scalebar"])
                    ax.set_xlim(-0.5, w - 0.5)
                    ax.set_ylim(h - 0.5, -0.5)
                y -= rowh
            fig.text(0.5, 0.008, f"{page_no}/{total_pages}", fontsize=6, ha="center", color="gray")
            if _inspect:
                _inspect(fig, rend)
            if page_sink is not None:
                if page_sink(page_no, total_pages, fig) is False:
                    break
                continue
            pdf.savefig(fig, dpi=600 if smooth else 300)
            if progress:
                progress(page_no, total_pages)


def render_spec_panels(spec, pool, cache=None, max_px=None, sb_all=False):
    """Every panel of one figure row as it appears in the PDF, for free layouts:
    [{"title", "rgb", "px_um", "box", "kind", "zoom", "title_color", "scalebar"}, ...].
    kind: channel index or 'comp' / 'zoom' (for the annotations); scalebar: the scale bar
    settings the panel shows by default (PDF rule: merge / last panel, zoom panel)."""
    from .annotate import panel_kinds, with_zoom
    reader = pool.get(spec["file"])
    src = load_source(reader, spec["series"], spec["z_mode"], spec["z"], spec["zmin"],
                      spec["zmax"], cache=cache, t=int(spec.get("t", 0) or 0))
    panels, px_eff, _raw = make_panels(src, spec, max_px=max_px)
    box = roi_to_box(spec["roi"], spec["px_um"], src.shape[2], src.shape[1])
    zp = zoom_panel(src, spec, max_px=max_px)
    kinds = panel_kinds(spec)
    tcols = title_colors(spec)
    sb = spec.get("scalebar") or {"on": False}
    annots = with_zoom(spec.get("annots") or [], spec, zp[3] if zp else None)
    out = []
    n_main = len(panels)
    for k, (t, rgb) in enumerate(panels):
        out.append({"title": t, "rgb": rgb, "px_um": px_eff, "box": box,
                    "kind": kinds[k] if k < len(kinds) else "comp", "zoom": False,
                    "title_color": tcols[k] if k < len(tcols) else None, "annots": annots,
                    "scalebar": dict(sb) if (sb_all or k == n_main - 1) else dict(sb, on=False)})
    if zp is not None:
        h, w = zp[1].shape[:2]
        out.append({"title": zp[0], "rgb": zp[1], "px_um": zp[2], "box": zp[3], "kind": "zoom",
                    "zoom": True, "title_color": None, "annots": annots,
                    "scalebar": zoom_scalebar(sb, w * zp[2]) or {"on": False}})
    return out


def pdf_panel_inches(n_panels, landscape):
    """Edge length of a panel in the PDF in inches (same layout as build_pdf)."""
    W_in = 11.69 if landscape else 8.27
    return (W_in - 2 * PDF_MARGIN - (n_panels - 1) * PDF_COL_GAP) / max(n_panels, 1)


def pixel_repeat_factor(shape_hw, side_in, min_dpi):
    n_px = max(shape_hw)
    if not min_dpi or n_px <= 0:
        return 1
    return max(1, int(np.ceil(min_dpi * side_in / n_px - 1e-9)))


def pdf_out_path(out_dir, title):
    """File name from the title (Windows-safe). If the file exists (e.g. still open in a
    PDF reader), ' (2)', ' (3)' ... is appended."""
    name = safe_name(title, 120)
    if not name:
        return Path(out_dir) / f"Figure_{datetime.now():%Y%m%d_%H%M%S}.pdf"
    out, k = Path(out_dir) / f"{name}.pdf", 2
    while out.exists():
        out, k = Path(out_dir) / f"{name} ({k}).pdf", k + 1
    return out


# --------------------------------------------------------------------------
# Session (= project): saved automatically next to the output
# --------------------------------------------------------------------------
def save_session(path, files, specs, excluded=(), channel_names=None, ui=None, sections=None,
                 workspace=None, classify=None, analyze=None, figures=None, figure_current=0,
                 meta=None, plan=None):
    tmp = Path(str(path) + ".tmp")
    data = {"version": SESSION_VERSION, "files": [str(f) for f in files],
            "specs": specs, "sections": sections or [],
            "excluded": [[f, int(p)] for f, p in sorted(excluded)],
            "channel_names": {str(k): v for k, v in (channel_names or {}).items()},
            "ui": ui or {}, "workspace": workspace or {}, "classify": classify or {},
            "analyze": analyze or {}, "figures": figures or [],
            "figure_current": int(figure_current), "meta": meta or {}, "plan": plan or {}}
    tmp.write_text(json.dumps(data, indent=1, default=float), encoding="utf-8")
    tmp.replace(path)


# ---- OneDrive on several computers: the same file has another path on each of them
# (e.g. C:/Users/anna/OneDrive/... and D:/OneDrive/...). Paths of a project that point into a
# OneDrive folder which does not exist here are rewritten to the local OneDrive folder of the
# same name ("OneDrive", "OneDrive - Company", "OneDrive-Personal" ...).
_OD_CACHE = {}


def _onedrive_prefix(s):
    parts = s.replace("\\", "/").split("/")
    for i, c in enumerate(parts[:10]):
        if i > 0 and c.lower().startswith("onedrive"):
            return "/".join(parts[:i + 1]), c
    return None


def _local_onedrive(comp):
    cands = [os.environ.get(k) for k in ("OneDriveConsumer", "OneDrive", "OneDriveCommercial")]
    cands += [str(Path.home() / comp), str(Path.home() / "Library" / "CloudStorage" / comp)]
    for c in cands:
        try:
            if c and Path(c).name.lower() == comp.lower() and Path(c).is_dir():
                return c
        except OSError:
            pass
    return None


def localize_path(s):
    """A path into another computer's OneDrive folder as the same path in this one's."""
    if not isinstance(s, str) or "onedrive" not in s.lower():
        return s
    r = _onedrive_prefix(s)
    if r is None:
        return s
    prefix, comp = r
    key = prefix.lower()
    if key not in _OD_CACHE:
        new = None
        try:
            if not Path(prefix).exists():
                loc = _local_onedrive(comp)
                if loc and os.path.normcase(loc.replace("\\", "/").rstrip("/")) != \
                        os.path.normcase(prefix.rstrip("/")):
                    new = loc
        except OSError:
            pass
        _OD_CACHE[key] = new
    new = _OD_CACHE[key]
    if not new:
        return s
    return new.rstrip("/\\") + s[len(prefix):]


def localize(obj):
    """localize_path for every string (values and keys) of a project."""
    if isinstance(obj, dict):
        return {localize_path(k) if isinstance(k, str) else k: localize(v)
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [localize(v) for v in obj]
    if isinstance(obj, str):
        return localize_path(obj)
    return obj


def load_session(path):
    """Returns a dict with files, specs, excluded, channel_names, ui, sections."""
    empty = {"files": [], "specs": [], "excluded": set(), "channel_names": {}, "ui": {},
             "sections": [], "workspace": {}, "classify": {}, "analyze": {}, "figures": [],
             "figure_current": 0, "meta": {}, "plan": {}}
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return empty
    try:
        d = localize(d)                 # OneDrive paths of another computer
    except Exception:
        pass
    files = d.get("files") or []
    if not files:      # older sessions did not store the file list
        files = sorted({s["file"] for s in d.get("specs", []) if "file" in s})
    return {"files": files, "specs": d.get("specs", []),
            "excluded": {(f, int(p)) for f, p in d.get("excluded", [])},
            "channel_names": {int(k): v for k, v in d.get("channel_names", {}).items()},
            "ui": d.get("ui", {}), "sections": d.get("sections", []),
            "workspace": d.get("workspace") or {}, "classify": d.get("classify") or {},
            "analyze": d.get("analyze") or {}, "figures": d.get("figures") or [],
            "figure_current": int(d.get("figure_current") or 0),
            "meta": d.get("meta") or {}, "plan": d.get("plan") or {}}


def default_output_dir(first_file):
    return Path(first_file).parent / "Figure_Output"
