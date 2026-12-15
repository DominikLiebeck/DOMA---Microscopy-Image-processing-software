"""Image file readers with one common interface.

Supported: Nikon ND2, Leica LIF, Zeiss CZI and TIFF (plain, ImageJ hyperstack, OME-TIFF).

Every reader exposes
    n_series                      number of series / positions / scenes / images
    series(p) -> SeriesInfo       size, channels, Z, pixel size ... of series p
    get_plane(p, z, t=0) -> (C, Y, X)  one Z plane (of time point t), all channels
    close()
Only the requested plane is read from disk, never the whole file.
"""

import os
import re
import struct
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

SUPPORTED_EXTS = (".nd2", ".lif", ".czi", ".tif", ".tiff")
FORMAT_NAMES = {".nd2": "Nikon ND2", ".lif": "Leica LIF", ".czi": "Zeiss CZI",
                ".tif": "TIFF", ".tiff": "TIFF"}


def is_supported(path):
    name = os.path.basename(str(path))
    # '._name.nd2': macOS metadata files on USB / network drives, not images
    return not name.startswith("._") and name.lower().endswith(SUPPORTED_EXTS)


@dataclass
class SeriesInfo:
    n_z: int
    n_ch: int
    h: int
    w: int
    dtype: object
    names: list
    vx: float = None            # µm per pixel (None = not calibrated)
    vy: float = None
    label: str = ""             # e.g. LIF image name or CZI scene name
    extra: dict = field(default_factory=dict)
    vz: float = None            # µm between Z planes (None = unknown)
    n_t: int = 1                # time points (T axis of a time-lapse)
    t_h: list = None            # time of every time point in hours (None = unknown)

    @property
    def calibrated(self):
        return bool(self.vx and self.vx > 0)

    @property
    def warning(self):
        """Problem with the file the user should know about (e.g. an unfinished ND2)."""
        return str(self.extra.get("warning", "") or "")

    @property
    def z_um(self):
        """Z step in µm (falls back to the pixel size, i.e. isotropic voxels)."""
        return self.vz if self.vz and self.vz > 0 else self.px_um

    @property
    def px_um(self):
        return self.vx if self.calibrated else 1.0

    @property
    def plane_bytes(self):
        return self.n_ch * self.h * self.w * np.dtype(self.dtype).itemsize


def _default_names(n):
    return [f"Channel {i + 1}" for i in range(n)]


# --------------------------------------------------------------------------
# Z order: plane 1 = at the glass, the cells above it – whatever way the stack was recorded
# --------------------------------------------------------------------------
# set by the main window (project settings): per-file overrides ("flipped" / "recorded"),
# automatic correction on / off, upright microscope (the glass is above the cells there)
Z_ORDER = {"overrides": {}, "auto": True, "upright": False}


def z_key(path):
    return os.path.normcase(os.path.normpath(str(path)))


def z_flipped(path, p, info):
    """Are the planes of this series shown in reverse order (so plane 1 is at the glass)?"""
    if info is None or info.n_z < 2:
        return False
    ov = Z_ORDER["overrides"].get(z_key(path))
    if ov == "flipped":
        return True
    if ov == "recorded":
        return False
    return z_auto_flip(info)


def z_auto_flip(info):
    """What the file says: recorded from the top down -> reverse (on an upright microscope
    the other way round)."""
    if not Z_ORDER["auto"] or info is None or info.n_z < 2:
        return False
    d = (info.extra or {}).get("z_dir")
    if not d:
        return False
    return d > 0 if Z_ORDER["upright"] else d < 0


def z_direction_text(info):
    d = (info.extra or {}).get("z_dir") if info is not None else None
    src = (info.extra or {}).get("z_src", "") if info is not None else ""
    if not d:
        return "the file does not say in which direction the stack was recorded"
    way = "from the bottom up" if d > 0 else "from the top down"
    return f"recorded {way}" + (f" ({src})" if src else "")


def _hex_rgb(txt):
    """'#FF00FF00' (ZEN: AARRGGBB) or '#00FF00' -> (r, g, b)."""
    t = str(txt or "").strip().lstrip("#")
    if len(t) == 8:
        t = t[2:]
    if len(t) != 6:
        return None
    try:
        return tuple(int(t[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return None


def _ome_rgb(val):
    """OME Color: signed 32-bit RGBA integer -> (r, g, b)."""
    try:
        v = int(val) & 0xFFFFFFFF
    except (TypeError, ValueError):
        return None
    return (v >> 24 & 255, v >> 16 & 255, v >> 8 & 255)


def _ch_meta_ok(meta, n_ch):
    """Channel colour hints, only if there is one per channel and they say something."""
    if not meta or len(meta) != n_ch:
        return None
    if not any(m.get("rgb") or m.get("em") or m.get("ex") or m.get("dye") for m in meta):
        return None
    return meta


# ---- drives that go away (standby, unplugged SSD) ------------------------------------------
# Some readers (ND2) map the file into memory. If the drive disappears - also only for a
# moment during standby - touching that memory kills the process ("page error"), which no
# exception handler can catch. Therefore:
#   * every plane is copied into RAM right after reading (nothing keeps pointing at the file),
#   * before every read the file must be reachable, else FileNotFoundError (catchable),
#   * after standby or a drive change (media_changed) every open file is reopened before it is
#     read again - the old mapping is never touched.
MEDIA = {"epoch": 0}


def media_changed():
    """Standby / resume, a drive disconnected or reconnected: no open file may be trusted."""
    MEDIA["epoch"] += 1


def nd2_no_mmap(f):
    """ND2: read frames with normal file reads instead of the memory map, where the nd2
    library can (>= 0.12: _read_frame_bytes). A vanished drive then gives a catchable read
    error instead of a crash. Older nd2 versions keep the map (protected by media_changed)."""
    try:
        rdr = getattr(f, "_rdr", None)
        mm = getattr(rdr, "_mmap", None)
        if mm is not None and hasattr(type(rdr), "_read_frame_bytes"):
            rdr._mmap = None
            mm.close()
            return True
    except Exception:
        pass
    return False


class DriveGone(FileNotFoundError):
    """The file is not reachable (drive not connected / asleep)."""


class BaseReader:
    fmt = "?"
    warning = ""                # set by readers that could open a damaged file only partly

    def __init__(self, path):
        self.path = Path(path)
        self.name = self.path.name
        self.stem = self.path.stem
        if self.stem.lower().endswith(".ome"):
            self.stem = self.stem[:-4]
        self.lock = threading.RLock()
        self._closed = True
        self._infos = []
        self._epoch = MEDIA["epoch"]
        with self.lock:
            self._open()
            self._closed = False

    # ---- to implement
    def _open(self):
        raise NotImplementedError

    def _read(self, p, z, t=0):
        raise NotImplementedError

    def _close(self):
        pass

    # ---- common
    @property
    def n_series(self):
        return len(self._infos)

    def series(self, p=0):
        return self._infos[p]

    def get_plane(self, p, z, t=0):
        """One plane as (C, Y, X) in the original data type (time point t of a time-lapse).
        z counts from the glass (Z_ORDER: stacks recorded from the top down are reversed).
        Thread-safe; a closed reader reopens itself transparently."""
        with self.lock:
            self._ensure()
            info = self._infos[p]
            z = int(np.clip(z, 0, info.n_z - 1))
            if info.n_z > 1 and z_flipped(self.path, p, info):
                z = info.n_z - 1 - z
            t = int(np.clip(t, 0, max(1, info.n_t) - 1))
            # always a copy in RAM: no array may keep pointing into a memory-mapped file
            arr = np.array(self._read(p, z, t), copy=True)
            if arr.ndim == 2:
                arr = arr[np.newaxis]
            return arr

    def _ensure(self):
        """Open (again) if needed; never touch a file handle from before a standby / drive
        change; DriveGone if the file is not reachable. Call with the lock held."""
        if not self._closed and self._epoch != MEDIA["epoch"]:
            self.close()                         # stale: drop it without reading from it
        try:
            ok = os.path.isfile(self.path)
        except OSError:
            ok = False
        if not ok:
            if not self._closed:
                self.close()
            raise DriveGone(f"{self.name}: file not reachable (drive not connected?)")
        if self._closed:
            self._open()
            self._closed = False
            self._epoch = MEDIA["epoch"]

    def close(self):
        with self.lock:
            if not self._closed:
                try:
                    self._close()
                except Exception:
                    pass
                self._closed = True

    def optics(self, p=0):
        """Acquisition optics from the file metadata (for deconvolution), as far as known:
        {"na", "ni", "modality": widefield | confocal | spinning, "pinhole_um", "mag",
         "channels": [{"em": nm, "ex": nm}, ...]}. Missing values are left out."""
        try:
            with self.lock:
                self._ensure()
                return self._optics(p) or {}
        except Exception:
            return {}

    def _optics(self, p):
        return {}

    def acquisition(self, p=0):
        """How the image was recorded, as far as the file says:
        {"technique": key (TECHNIQUES) or None, "label": text for the user,
         "known": bool, "channels": [label per channel] (if they differ), "details":
         [(name, value), ...] objective, NA, immersion, pinhole, zoom, detector, date ...}"""
        try:
            with self.lock:
                self._ensure()
                out = self._acquisition(p) or {}
        except Exception:
            out = {}
        if not out.get("label"):
            out.update(technique=None, label="Not stored in the file", known=False)
        out.setdefault("known", out.get("technique") is not None or bool(out.get("raw")))
        out.setdefault("details", [])
        return out

    def time_points_s(self, p=0):
        """Time of every time point in seconds (first = 0), as exact as the file stores it
        (ND2: the recorded time of every frame), or None if unknown."""
        v = None
        try:
            with self.lock:
                self._ensure()
                v = self._times_s(p)
        except Exception:
            v = None
        if not v:
            info = self.series(p)
            if info.t_h:
                v = [float(h) * 3600.0 for h in info.t_h]
        if v:
            t0 = v[0]
            v = [float(x) - t0 for x in v]
        return v or None

    def _times_s(self, p):
        return None

    def metadata_tree(self, p=0):
        """Everything the file stores, as nested dicts / lists / XML elements for the
        structured metadata view. Values that are expensive to read are callables
        (loaded when the user opens them)."""
        try:
            with self.lock:
                self._ensure()
                return self._metadata_tree(p) or {}
        except Exception as e:
            return {"Error": str(e)}

    def _metadata_tree(self, p):
        return {}

    def _acquisition(self, p):
        try:
            o = self._optics(p) or {}
        except Exception:
            o = {}
        return acquisition_from_optics(o)

    # backwards-compatible shortcuts (series 0)
    @property
    def n_ch(self):
        return self._infos[0].n_ch

    @property
    def names(self):
        return self._infos[0].names


# --------------------------------------------------------------------------
# Nikon ND2
# --------------------------------------------------------------------------
_ND2_MAGIC = 0x0ABECEDA
_ND2_MAP_SIG = b"ND2 CHUNK MAP SIGNATURE 0000001!"
_ND2_HDR = struct.Struct("<IIQ")        # magic, name length ("shift"), data length
_SCAN_CACHE = {}                        # (path, size, mtime) -> (chunkmap, end of data)
_SCAN_LOCK = threading.Lock()


def nd2_unfinished(path):
    """True if the file starts like a modern ND2 file but the chunk map NIS-Elements writes
    when it closes the file is missing at its end – an acquisition that was aborted, a
    crash, or a copy that broke off. Such files cannot be opened the normal way."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(48)
            if len(head) < 48 or struct.unpack_from("<I", head)[0] != _ND2_MAGIC \
                    or not head[16:48].startswith(b"ND2 FILE SIGNATURE"):
                return False
            fh.seek(0, 2)
            size = fh.tell()
            if size < 4096:
                return False
            fh.seek(size - 40)
            return fh.read(32) != _ND2_MAP_SIG
    except OSError:
        return False


def scan_nd2_chunks(path, max_seconds=180.0):
    """Walks the chunks of an unfinished ND2 file from its start, hopping from header to
    header (only a few bytes are read per chunk, so even very large files are quick).
    Stops where nothing valid follows any more: in pre-allocated files that is where
    NIS stopped writing, the rest of the file is empty.

    Returns (chunkmap {name: (offset, size)}, end_of_data_offset, complete_scan)."""
    path = str(path)
    st = os.stat(path)
    key = (os.path.normcase(os.path.abspath(path)), st.st_size, int(st.st_mtime))
    with _SCAN_LOCK:
        if key in _SCAN_CACHE:
            return _SCAN_CACHE[key]
    size = st.st_size
    magic_b = struct.pack("<I", _ND2_MAGIC)
    cm, off, done = {}, 0, False
    t0 = time.monotonic()
    with open(path, "rb") as fh:
        while off + _ND2_HDR.size <= size:
            fh.seek(off)
            h = fh.read(_ND2_HDR.size)
            magic, shift, length = _ND2_HDR.unpack(h)
            if magic != _ND2_MAGIC:
                # chunks start on 4 KB boundaries; anything else is padding or the end
                nxt = -(-off // 4096) * 4096
                if nxt != off and nxt + _ND2_HDR.size <= size:
                    fh.seek(nxt)
                    if fh.read(4) == magic_b:
                        off = nxt
                        continue
                fh.seek(off)
                buf = fh.read(1 << 20)
                i = buf.find(magic_b, 1)
                if i < 0:
                    done = True
                    break
                off += i
                continue
            if not (0 < shift <= 1 << 16) or off + 16 + shift + length > size:
                done = True             # a chunk that was cut off: the data ends here
                break
            raw = fh.read(min(shift, 512))
            bang = raw.find(b"!")
            name = raw[:bang + 1] if bang >= 0 else b""
            if not name or not all(32 <= c < 127 for c in name):
                done = True
                break
            cm[name] = (off, length)    # repeated chunks (attributes): the last one wins
            off += 16 + shift + length
            if time.monotonic() - t0 > max_seconds:
                break
        else:
            done = True
    res = (cm, off, done)
    with _SCAN_LOCK:
        if len(_SCAN_CACHE) > 8:
            _SCAN_CACHE.clear()
        _SCAN_CACHE[key] = res
    return res


def _ranges(vals):
    """[0, 1, 2, 5] -> '1–3, 6' (1-based)."""
    vals, out = sorted(set(int(v) for v in vals)), []
    i = 0
    while i < len(vals):
        j = i
        while j + 1 < len(vals) and vals[j + 1] == vals[j] + 1:
            j += 1
        out.append(f"{vals[i] + 1}" if i == j else f"{vals[i] + 1}–{vals[j] + 1}")
        i = j + 1
    return ", ".join(out)


_AXIS_WORDS = {"T": ("time point", "time points"), "P": ("position", "positions"),
               "Z": ("Z plane", "Z planes")}


class ND2Reader(BaseReader):
    fmt = "ND2"

    def _open(self):
        import nd2
        self._pmap = None               # series -> position in the file (unfinished files)
        self._have = None               # frame numbers that exist (unfinished files)
        self.warning = ""
        try:
            self.f = nd2.ND2File(str(self.path))
        except Exception:
            if not nd2_unfinished(self.path):
                raise
            self.f = None
        try:
            if self.f is None:
                raise ValueError("chunk map missing")
            sizes = dict(self.f.sizes)
            nd2_no_mmap(self.f)
        except Exception as err:
            if self.f is not None:
                try:
                    self.f.close()
                except Exception:
                    pass
            if not nd2_unfinished(self.path):
                raise
            sizes = self._open_unfinished(nd2, err)
        self._open_sizes(sizes)

    def _open_unfinished(self, nd2, err):
        """Opens an ND2 file NIS-Elements did not finish: the chunk map is rebuilt by
        walking the file, then nd2 reads metadata and frames as usual. Returns sizes."""
        cm, end, done = scan_nd2_chunks(self.path)
        have = sorted(int(k[13:-1]) for k in cm
                      if k.startswith(b"ImageDataSeq|") and k[13:-1].isdigit())
        needed = (b"ImageAttributesLV!", b"ImageMetadataSeqLV|0!")
        if not have or any(k not in cm for k in needed):
            raise ValueError(
                "Incomplete ND2 file: the acquisition was not finished and the file holds "
                "no readable images (NIS-Elements did not close it).") from err
        f = None
        try:
            f = nd2.ND2File(str(self.path))
            f._rdr._chunkmap = dict(cm)     # nd2 then uses the rebuilt chunk map
            sizes = dict(f.sizes)
        except Exception as e2:
            if f is not None:
                f.close()
            raise ValueError(f"Incomplete ND2 file (acquisition not finished); it could not "
                             f"be recovered: {e2}") from err
        self.f = f
        nd2_no_mmap(f)
        lead = [a for a in sizes if a not in ("C", "Y", "X", "S")]
        dims = [int(sizes[a]) for a in lead]
        total = int(np.prod(dims)) if dims else 1
        have = [i for i in have if i < total] or have[:1]
        self._have = set(have)
        coords = dict(zip(lead, np.unravel_index(np.array(have), dims))) if lead else {}
        if "P" in coords:
            self._pmap = sorted(set(int(v) for v in coords["P"]))
        parts = []
        for a in ("T", "P", "Z"):
            if a in coords and int(sizes[a]) > 1:
                one, many = _AXIS_WORDS[a]
                vals = set(int(v) for v in coords[a])
                if len(vals) < int(sizes[a]):
                    parts.append(f"{one if len(vals) == 1 else many} {_ranges(vals)} "
                                 f"of {sizes[a]}")
        self.warning = (
            f"Incomplete ND2 file – the acquisition was not finished (NIS-Elements did not "
            f"close the file). Only {len(have)} of {total} images are in the file"
            + (f": {', '.join(parts)}" if parts else "") + ". Only these are shown."
            + ("" if done else " (The file was only searched partly.)"))
        return sizes

    def _open_sizes(self, sizes):
        self.axes = list(sizes.keys())
        n_series = int(sizes.get("P", 1))
        n_z = int(sizes.get("Z", 1))
        n_ch = int(sizes.get("C", 1))
        h, w = int(sizes.get("Y", 1)), int(sizes.get("X", 1))
        if self._have is None:
            self.arr = self.f.to_dask()
            dtype = np.dtype(self.arr.dtype)
        else:                           # unfinished file: frames are read one by one
            self.arr = None
            dtype = np.dtype(self.f.dtype)
        names = []
        try:
            names = [str(c.channel.name) for c in self.f.metadata.channels]
        except Exception:
            pass
        if len(names) != n_ch:
            names = _default_names(n_ch)
        ch_meta = []
        try:            # display colour (as in NIS-Elements) and wavelengths per channel
            for c in self.f.metadata.channels or []:
                ch = c.channel
                col = getattr(ch, "color", None)
                rgb = None
                if col is not None and hasattr(col, "r"):
                    rgb = (int(col.r), int(col.g), int(col.b))
                elif getattr(ch, "colorRGB", None) is not None:       # older nd2 versions
                    v = int(ch.colorRGB)
                    rgb = (v & 255, v >> 8 & 255, v >> 16 & 255)
                ch_meta.append({"rgb": rgb, "em": _num(getattr(ch, "emissionLambdaNm", None)),
                                "ex": _num(getattr(ch, "excitationLambdaNm", None))})
        except Exception:
            ch_meta = []
        ch_meta = _ch_meta_ok(ch_meta, n_ch)
        vx = vy = vz = None
        try:
            vs = self.f.voxel_size()
            vx, vy = float(vs.x), float(vs.y)
            vz = float(vs.z) if vs.z and float(vs.z) > 0 else None
            if not (vx > 0 and vy > 0):
                vx = vy = None
        except Exception:
            pass
        rgb = "S" in self.axes
        if rgb:     # RGB ND2: samples become channels
            n_s = int(sizes["S"])
            n_ch, names = n_s, ["Red", "Green", "Blue"][:n_s]
            ch_meta = None
        extra0 = {"ch_meta": ch_meta} if ch_meta else {}
        self._rgb = rgb
        n_t = int(sizes.get("T", 1))
        pos_names, t_h = self._loops(n_series, n_t)
        self._lead = [a for a in self.axes if a not in ("C", "Y", "X", "S")]
        self._dims = [int(sizes[a]) for a in self._lead]
        if n_z > 1:
            zd, zs = self._z_direction(n_z)
            if zd:
                extra0["z_dir"], extra0["z_src"] = zd, zs
        self._fast = None
        if self._have is None:
            self._infos = [SeriesInfo(n_z, n_ch, h, w, dtype, list(names), vx, vy,
                                      label=pos_names[p] or f"Position {p + 1}", vz=vz,
                                      n_t=n_t, t_h=t_h, extra=dict(extra0))
                           for p in range(n_series)]
            return
        # unfinished file: only positions with images, per position only the time points
        # up to the last one that was written
        self._fast = True
        if self._pmap is None:
            self._pmap = list(range(n_series))
        have = np.array(sorted(self._have))
        co = dict(zip(self._lead, np.unravel_index(have, self._dims))) if self._lead else {}
        self._infos = []
        for p in self._pmap:
            sel = co["P"] == p if "P" in co else np.ones(len(have), bool)
            nt = int(co["T"][sel].max()) + 1 if "T" in co and sel.any() else n_t
            self._infos.append(SeriesInfo(
                n_z, n_ch, h, w, dtype, list(names), vx, vy,
                label=pos_names[p] or f"Position {p + 1}", vz=vz, n_t=nt,
                t_h=list(t_h[:nt]) if t_h else None,
                extra=dict(extra0, warning=self.warning)))

    def _z_direction(self, n_z):
        """+1: the stack was recorded from the bottom up (plane 1 lowest), -1: from the top
        down. From the Z positions of the first and last plane (Z drive) or, with a piezo
        (positions stay the same), from the direction set in NIS-Elements."""
        step = None
        try:
            for loop in self.f.experiment or []:
                if getattr(loop, "type", "") == "ZStackLoop":
                    par = loop.parameters
                    step = abs(float(getattr(par, "stepUm", 0) or 0)) or None
                    btt = getattr(par, "bottomToTop", None)
                    break
            else:
                btt = None
        except Exception:
            btt = None
        try:
            def seq(z):
                idx = tuple(z if a == "Z" else 0 for a in self._lead)
                return int(np.ravel_multi_index(idx, self._dims))
            i0, i1 = seq(0), seq(n_z - 1)
            if self._have is None or (i0 in self._have and i1 in self._have):
                z0 = float(self.f.frame_metadata(i0).channels[0].position.stagePositionUm.z)
                z1 = float(self.f.frame_metadata(i1).channels[0].position.stagePositionUm.z)
                if abs(z1 - z0) > 0.25 * (step or 0.1) * max(1, n_z - 1):
                    return (1 if z1 > z0 else -1), "Z positions"
        except Exception:
            pass
        if btt is not None:
            return (1 if btt else -1), "NIS-Elements Z-stack direction"
        return None, ""

    def _loops(self, n_series, n_t):
        """Names of the XY positions (e.g. the wells 'A1', 'B03' of a plate acquisition) and
        the time of every time point in hours, as far as the file stores them."""
        names, t_h = [""] * n_series, None
        try:
            for loop in self.f.experiment or []:
                kind = getattr(loop, "type", "")
                par = getattr(loop, "parameters", None)
                if kind == "XYPosLoop" and par is not None:
                    pts = list(getattr(par, "points", []) or [])
                    if len(pts) == n_series:
                        names = [str(getattr(pt, "name", "") or "").strip() for pt in pts]
                elif kind in ("TimeLoop", "NETimeLoop") and par is not None and n_t > 1:
                    per = getattr(par, "periodMs", None)
                    if not per and getattr(par, "periods", None):
                        per = getattr(par.periods[0], "periodMs", None)
                    if per and per > 0:
                        t_h = [round(i * per / 3.6e6, 4) for i in range(n_t)]
        except Exception:
            pass
        return names, t_h

    def _optics(self, p):
        out, chans = {}, []
        for c in self.f.metadata.channels or []:
            mic, ch = c.microscope, c.channel
            if "na" not in out and mic.objectiveNumericalAperture:
                out["na"] = float(mic.objectiveNumericalAperture)
            if "ni" not in out and mic.immersionRefractiveIndex:
                out["ni"] = float(mic.immersionRefractiveIndex)
            if "mag" not in out and mic.objectiveMagnification:
                out["mag"] = float(mic.objectiveMagnification)
            if "pinhole_um" not in out and mic.pinholeDiameterUm:
                out["pinhole_um"] = float(mic.pinholeDiameterUm)
            if "modality" not in out:
                mod = TECH_MODALITY.get(nd2_technique(mic.modalityFlags or []))
                if mod:
                    out["modality"] = mod
            chans.append({"em": _num(ch.emissionLambdaNm), "ex": _num(ch.excitationLambdaNm)})
        if chans and len(chans) == self._infos[p].n_ch:
            out["channels"] = chans
        return out

    def _metadata_tree(self, p):
        if self.f is None:
            return {"Note": "Unfinished file: only the image data could be read"}
        f = self.f
        out = {}
        for name, fn in (("Attributes", lambda: _plain(f.attributes)),
                         ("Metadata (channels, microscope, volume)", lambda: _plain(f.metadata)),
                         ("Text info", lambda: _plain(f.text_info)),
                         ("Experiment (loops)", lambda: _plain(f.experiment)),
                         ("Voxel size (\u00b5m)", lambda: _plain(f.voxel_size())),
                         ("Sizes", lambda: dict(f.sizes))):
            try:
                out[name] = fn()
            except Exception as e:
                out[name] = f"(not readable: {e})"
        try:
            out["Frame metadata (first frame of this series)"] = _plain(
                f.frame_metadata(self._first_frame(p)))
        except Exception:
            pass
        try:
            out["Events (recorded during the acquisition)"] = lambda: _plain(f.events())
        except Exception:
            pass
        out["Unstructured (all NIS-Elements values)"] = lambda: _plain(f.unstructured_metadata())
        return out

    def _times_s(self, p):
        """ND2: recorded time of every time point (frame metadata), else the loop period."""
        if self.f is None or not getattr(self, "_lead", None) or "T" not in self._lead:
            return None
        n_t = self.series(p).n_t
        if n_t < 2 or n_t > 20000:
            return None
        out = []
        for t in range(n_t):
            idx = tuple(p if a == "P" else t if a == "T" else 0 for a in self._lead)
            i = int(np.ravel_multi_index(idx, self._dims))
            fm = self.f.frame_metadata(i)
            ms = fm.channels[0].time.relativeTimeMs
            out.append(float(ms) / 1000.0)
        if len(out) == n_t and all(b >= a for a, b in zip(out, out[1:])) and out[-1] > out[0]:
            return out
        return None

    def _first_frame(self, p):
        if not getattr(self, "_lead", None):
            return 0
        idx = tuple(p if a == "P" else 0 for a in self._lead)
        return int(np.ravel_multi_index(idx, self._dims))

    def _acquisition(self, p):
        if self.f is None:
            return {}
        flags_all, techs, det = [], [], []
        mic0 = None
        for c in self.f.metadata.channels or []:
            mic = c.microscope
            mic0 = mic0 or mic
            fl = list(mic.modalityFlags or [])
            flags_all.append(fl)
            techs.append(nd2_technique(fl))
        info = summarize_techniques(techs, [nd2_extras(fl) for fl in flags_all])
        o = self._optics(p) or {}
        details = optics_details(o, getattr(mic0, "objectiveName", None) if mic0 else None)
        if mic0 is not None and getattr(mic0, "zoomMagnification", None) and \
                float(mic0.zoomMagnification) not in (0.0, 1.0):
            details.append(("Zoom", f"{float(mic0.zoomMagnification):g}\u00d7"))
        fl = {f for x in flags_all for f in x}
        if "camera" in fl:
            det.append("camera")
        if "gaasp" in fl:
            det.append("GaAsP detector")
        if "pmt" in fl:
            det.append("PMT")
        if "transmitDetector" in fl:
            det.append("transmitted-light detector")
        try:
            ti = self.f.text_info or {}
        except Exception:
            ti = {}
        cap = str(ti.get("capturing", "") or "").strip()
        cam = cap.splitlines()[0].strip() if cap else ""
        if cam and len(cam) < 80:
            det.insert(0, cam)
        if det:
            details.append(("Detector", ", ".join(dict.fromkeys(det))))
        if ti.get("date"):
            details.append(("Recorded", str(ti["date"]).strip()))
        if flags_all:
            details.append(("Modality flags (ND2)", "; ".join(
                ", ".join(x) or "\u2013" for x in flags_all)))
        info["details"] = details
        info["source"] = "ND2 metadata (NIS-Elements modality flags)"
        return info

    def _frame_plane(self, p, z, t=0):
        idx = tuple(p if a == "P" else z if a == "Z" else t if a == "T" else 0 for a in self._lead)
        fi = int(np.ravel_multi_index(idx, self._dims)) if self._lead else 0
        if self._have is not None and fi not in self._have:     # never written: empty
            i0 = self._infos[0]
            return np.zeros((i0.n_ch, i0.h, i0.w), i0.dtype)
        fr = np.asarray(self.f.read_frame(fi))
        if self._rgb:
            if fr.ndim == 4:        # (C, Y, X, S) with C == 1
                fr = fr[0]
            return np.moveaxis(fr, -1, 0)
        if fr.ndim == 2:
            fr = fr[np.newaxis]
        elif fr.shape[0] != self._infos[0].n_ch and fr.shape[-1] == self._infos[0].n_ch:
            fr = np.moveaxis(fr, -1, 0)
        return fr

    def _dask_plane(self, p, z, t=0):
        idx, rem = [], []
        for ax in self.axes:
            if ax == "P":
                idx.append(p)
            elif ax == "Z":
                idx.append(z)
            elif ax == "T":
                idx.append(t)
            elif ax in ("C", "Y", "X", "S"):
                idx.append(slice(None))
                rem.append(ax)
            else:
                idx.append(0)
        plane = np.asarray(self.arr[tuple(idx)])
        if "S" in rem:
            if "C" in rem:          # (C=1, Y, X, S)
                plane = plane.reshape([plane.shape[i] for i in range(plane.ndim)
                                       if rem[i] != "C"])
                rem = [a for a in rem if a != "C"]
            return np.transpose(plane, [rem.index(a) for a in ("S", "Y", "X")])
        if "C" not in rem:
            plane = plane[np.newaxis]
            rem = ["C"] + rem
        return np.transpose(plane, [rem.index(a) for a in ("C", "Y", "X")])

    def _read(self, p, z, t=0):
        if self._pmap is not None:  # unfinished file: series -> position in the file
            return np.array(self._frame_plane(self._pmap[p], z, t))
        if self._fast is None:      # use the fast path only if it gives identical pixels
            self._fast = False
            try:
                tests = {(0, 0), (self.n_series // 2, self._infos[0].n_z // 2)}
                self._fast = all(np.array_equal(self._dask_plane(a, b), self._frame_plane(a, b))
                                 for a, b in tests)
            except Exception:
                self._fast = False
        return self._frame_plane(p, z, t) if self._fast else self._dask_plane(p, z, t)

    def _close(self):
        self.f.close()


# --------------------------------------------------------------------------
# Leica LIF
# --------------------------------------------------------------------------
_LUT_RGB = {"red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255),
            "cyan": (0, 255, 255), "magenta": (255, 0, 255), "yellow": (255, 255, 0)}


def _lif_luts(lif, n_images):
    """LAS X: the LUT name ('Green', 'Red' …) of every channel of every image, in the order
    readlif lists the images (only used when the numbers match)."""
    try:
        root = lif.xml_root
        out = []
        for img in root.iter("Image"):
            descs = img.findall("./ImageDescription/Channels/ChannelDescription")
            if not descs:
                continue
            out.append([{"rgb": _LUT_RGB.get(str(d.get("LUTName", "")).strip().lower()),
                         "em": None, "ex": None} for d in descs])
        return out if len(out) == n_images else []
    except Exception:
        return []


class LIFReader(BaseReader):
    fmt = "LIF"

    def _open(self):
        from readlif.reader import LifFile
        self.lif = LifFile(str(self.path))
        self.images = list(self.lif.get_iter_image())
        infos = []
        luts = _lif_luts(self.lif, len(self.images))
        for k, im in enumerate(self.images):
            d = im.dims
            n_ch = int(im.channels)
            bits = max(im.bit_depth) if im.bit_depth else 8
            dtype = np.uint8 if bits <= 8 else np.uint16
            sx = im.scale[0] if im.scale and im.scale[0] else None      # pixels per µm
            sy = im.scale[1] if im.scale and len(im.scale) > 1 and im.scale[1] else sx
            vx = 1.0 / sx if sx else None
            vy = 1.0 / sy if sy else vx
            sz = im.scale[2] if im.scale and len(im.scale) > 2 and im.scale[2] else None
            cm = _ch_meta_ok(luts[k], n_ch) if luts else None
            extra = {"ch_meta": cm} if cm else {}
            if sz and int(d.z) > 1:          # LAS X: a negative Z step = recorded downwards
                extra["z_dir"], extra["z_src"] = (1 if sz > 0 else -1), "LAS X Z step"
            infos.append(SeriesInfo(max(1, int(d.z)), n_ch, max(1, int(d.y)), max(1, int(d.x)),
                                    dtype, _default_names(n_ch), vx, vy, label=str(im.name),
                                    vz=abs(1.0 / sz) if sz else None,
                                    n_t=max(1, int(getattr(d, "t", 1) or 1)),
                                    extra=extra))
        self._infos = infos

    def _metadata_tree(self, p):
        out = {}
        try:
            im = self.images[p]
            out["Image"] = _plain({k: v for k, v in (im.info or {}).items()
                                   if k not in ("settings",)})
        except Exception:
            pass
        out["XML header (Leica)"] = lambda: _xml(self.lif.xml_header)
        return out

    def _optics(self, p):
        """Leica: NA, refractive index and pinhole (Airy units) from the XML header (first
        occurrence; wavelengths are not reliably stored per channel)."""
        x = self.lif.xml_header or ""
        out = {}

        def var(*keys):
            for key in keys:
                m = re.search(r'="' + key + r'"[^>]*?Variant="([^"]+)"', x)
                if m:
                    return _num(m.group(1))
            return None
        out["na"] = var("NumericalAperture")
        out["ni"] = var("RefractionIndex")
        out["pinhole_au"] = var("dblPinholeAiry", "PinholeAiry")
        if "ATLConfocalSettingDefinition" in x or out["pinhole_au"]:
            out["modality"] = "confocal"
        elif "ATLCameraSettingDefinition" in x:
            out["modality"] = "widefield"       # camera system (THUNDER, DMi8, ...)
        return {k: v for k, v in out.items() if v is not None}

    def _read(self, p, z, t=0):
        im = self.images[p]
        info = self._infos[p]
        chans = [np.asarray(im.get_frame(z=z, t=t, c=c, m=0)) for c in range(info.n_ch)]
        return np.stack(chans).astype(info.dtype, copy=False)

    def _close(self):
        self.images = []
        self.lif = None


# --------------------------------------------------------------------------
# Zeiss CZI
# --------------------------------------------------------------------------
def _czi_channels(block):
    """[(id, name, body)] of the <Channel> elements in a part of the ZEN metadata."""
    out = []
    for m in re.finditer(r"<Channel\b([^>]*)>(.*?)</Channel>", block or "", re.S):
        attrs = m.group(1)
        cid = re.search(r'\bId="([^"]*)"', attrs)
        nm = re.search(r'\bName="([^"]*)"', attrs)
        out.append((cid.group(1) if cid else "", nm.group(1) if nm else "", m.group(2)))
    return out


def _tag(body, name):
    m = re.search(rf"<{name}>\s*([^<]*?)\s*</{name}>", body or "")
    return m.group(1) if m else ""


def _czi_channel_meta(xml):
    """ZEN, per channel in the order of the image data (Dimensions/Channels): display colour,
    dye (DyeName / ShortName / Fluor), emission / excitation wavelength and the name. The
    display settings are matched by channel Id (their order can differ from the data)."""
    xml = xml or ""
    dims = re.search(r"<Dimensions>.*?</Dimensions>", xml, re.S)
    data = _czi_channels(dims.group(0) if dims else "")
    disp = re.search(r"<DisplaySetting>.*?</DisplaySetting>", xml, re.S)
    shown = _czi_channels(disp.group(0) if disp else "")
    by_id = {cid: (nm, body) for cid, nm, body in shown if cid}
    by_name = {nm.lower(): (nm, body) for _cid, nm, body in shown if nm}
    if not data:                    # no Dimensions block: the display settings alone
        data = [(cid, nm, "") for cid, nm, _b in shown]
    out = []
    for k, (cid, nm, body) in enumerate(data):
        d = by_id.get(cid) or by_name.get(nm.lower()) or \
            (shown[k][1:] if len(shown) == len(data) else ("", ""))
        dbody = d[1] if d else ""
        dyes = [x for x in (_tag(body, "Fluor"), _tag(dbody, "DyeName"),
                            _tag(dbody, "ShortName"), _tag(body, "DyeName")) if x]
        em = _num(_tag(body, "EmissionWavelength")) or _num(_tag(dbody, "DyeMaxEmission"))
        ex = _num(_tag(body, "ExcitationWavelength")) or _num(_tag(dbody, "DyeMaxExcitation"))
        out.append({"rgb": _hex_rgb(_tag(dbody, "Color")), "em": em or None, "ex": ex or None,
                    "dye": " / ".join(dict.fromkeys(dyes)), "name": nm})
    return out


class CZIReader(BaseReader):
    fmt = "CZI"

    def _open(self):
        import czifile
        self.czi = czifile.CziFile(str(self.path))
        keys = list(self.czi.scenes.keys())
        self.images = [self.czi.scenes[k] for k in keys] if keys else [self.czi.scenes()]
        infos = []
        try:
            czi_meta = _czi_channel_meta(self.czi.metadata())
        except Exception:
            czi_meta = []
        for k, img in zip(keys or [0], self.images):
            sizes = dict(img.sizes)
            n_s = int(sizes.get("S", 1))
            n_c = int(sizes.get("C", 1))
            n_ch = n_c * n_s
            names = []
            try:
                names = [str(c) for c in img.channels]
            except Exception:
                pass
            if n_s > 1:
                names = ([f"{nm} {c}" for nm in names for c in "RGB"[:n_s]]
                         if n_c > 1 and len(names) == n_c else ["Red", "Green", "Blue"][:n_s])
            if len(names) != n_ch:
                names = _default_names(n_ch)
            vx = vy = None
            try:
                mpp = img.mpp
                if mpp and mpp[0] and mpp[0] > 0:
                    vx, vy = float(mpp[0]), float(mpp[1] if len(mpp) > 1 else mpp[0])
            except Exception:
                pass
            vz = None
            try:
                zs = img.coord_scales.get("Z")
                unit = str(img.coord_units.get("Z", "meter"))
                if zs and zs > 0:
                    vz = float(zs) * (1e6 if unit.startswith("met") else 1.0)
            except Exception:
                pass
            extra = {"sizes": sizes}
            meta = czi_meta
            if n_s == 1 and len(meta) != n_ch and names:     # more channels in the metadata
                idx = {m.get("name", "").lower(): m for m in czi_meta if m.get("name")}
                meta = [idx.get(str(nm).lower()) or {} for nm in names]
            cm = _ch_meta_ok(meta, n_ch) if n_s == 1 else None
            if cm:
                extra["ch_meta"] = cm
            infos.append(SeriesInfo(int(sizes.get("Z", 1)), n_ch, int(sizes["Y"]), int(sizes["X"]),
                                    np.dtype(img.dtype), names, vx, vy,
                                    label=f"Scene {k + 1}" if keys else "Image",
                                    extra=extra, vz=vz, n_t=int(sizes.get("T", 1))))
        self._infos = infos

    def _metadata_tree(self, p):
        out = {}
        try:
            out["Image"] = {"Shape": str(getattr(self.images[p], "shape", "")),
                            "Axes": str(getattr(self.images[p], "axes", "") or
                                        getattr(self.images[p], "dims", ""))}
        except Exception:
            pass
        out["Metadata (ZEISS XML)"] = _xml(self.czi.metadata())
        return out

    def _optics(self, p):
        return optics_from_xml(self.czi.metadata(), self._infos[p].n_ch)

    def _read(self, p, z, t=0):
        img = self.images[p]
        sizes = self._infos[p].extra["sizes"]
        sel = {}
        if "C" in sizes:
            sel["C"] = None             # keep the channel axis (comes first)
        for ax in sizes:
            if ax in ("C", "Y", "X", "S"):
                continue
            sel[ax] = z if ax == "Z" else t if ax == "T" else 0
        arr = np.asarray(img(**sel).asarray(fillvalue=0))
        if "S" in sizes:                # RGB: (C?, Y, X, S) -> (C*S, Y, X)
            if "C" not in sizes:
                arr = arr[np.newaxis]
            arr = np.moveaxis(arr, -1, 1).reshape((-1,) + arr.shape[1:3])
        elif "C" not in sizes:
            arr = arr[np.newaxis]
        return arr

    def _close(self):
        self.czi.close()


# --------------------------------------------------------------------------
# TIFF (plain, ImageJ hyperstack, OME-TIFF)
# --------------------------------------------------------------------------
def _num(x):
    try:
        v = float(x)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- metadata tree
def _plain(obj, depth=0):
    """Dataclasses / named tuples / enums / arrays -> dicts, lists and plain values."""
    import dataclasses
    import enum
    if depth > 40:
        return str(obj)
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, enum.Enum):
        return obj.name
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: _plain(getattr(obj, f.name), depth + 1)
                for f in dataclasses.fields(obj)}
    if hasattr(obj, "_asdict"):
        return {k: _plain(v, depth + 1) for k, v in obj._asdict().items()}
    if isinstance(obj, dict):
        return {str(k): _plain(v, depth + 1) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_plain(v, depth + 1) for v in obj]
    if isinstance(obj, np.ndarray):
        if obj.size <= 64:
            return obj.tolist()
        return f"array {obj.shape} {obj.dtype}"
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, bytes):
        return f"{len(obj)} bytes" if len(obj) > 64 else obj.hex()
    return str(obj)


def _xml(text):
    """XML text -> ElementTree element (namespaces removed), or the text if not XML."""
    import xml.etree.ElementTree as ET
    if not text:
        return ""
    try:
        root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    except Exception:
        return str(text)[:200000]
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
        for k in list(el.attrib):
            if "}" in k:
                el.attrib[k.split("}", 1)[1]] = el.attrib.pop(k)
    return root


# ---------------------------------------------------------------- acquisition technique
TECHNIQUES = {
    "spinning": "Spinning-disk confocal",
    "confocal": "Laser-scanning confocal",
    "swept": "Swept-field confocal",
    "dsd": "Differential spinning disk (DSD)",
    "rcm": "Re-scan confocal (RCM)",
    "isim": "Instant SIM (iSIM)",
    "sim": "Structured illumination (SIM)",
    "tirf": "TIRF",
    "multiphoton": "Multiphoton",
    "airyscan": "Airyscan (confocal)",
    "widefield": "Widefield fluorescence",
    "brightfield": "Brightfield (transmitted light)",
    "phase": "Phase contrast",
    "dic": "DIC",
}
TRANSMITTED = {"brightfield", "phase", "dic"}
# what the deconvolution PSF model uses
TECH_MODALITY = {"spinning": "spinning", "confocal": "confocal", "swept": "confocal",
                 "rcm": "confocal", "airyscan": "confocal", "widefield": "widefield"}


def nd2_technique(flags):
    """Technique of one ND2 channel from its NIS-Elements modality flags."""
    f = set(flags or [])
    for flag, key in (("spinningDiskConfocal", "spinning"), ("laserScanConfocal", "confocal"),
                      ("sweptFieldConfocalPinhole", "swept"), ("sweptFieldConfocalSlit", "swept"),
                      ("dsdConfocal", "dsd"), ("RCM", "rcm"), ("iSIM", "isim"), ("SIM", "sim"),
                      ("TIRF", "tirf"), ("multiphoton", "multiphoton")):
        if flag in f:
            return key
    if "fluorescence" in f:
        return "widefield"
    for flag, key in (("diContrast", "dic"), ("phaseContrast", "phase"),
                      ("brightfield", "brightfield")):
        if flag in f:
            return key
    return None


def nd2_extras(flags):
    f = set(flags or [])
    ex = []
    if "sora" in f:
        ex.append("SoRa")
    if "liveSR" in f:
        ex.append("Live-SR")
    if "nonDescannedDetector" in f:
        ex.append("non-descanned detector")
    return ex


def summarize_techniques(techs, extras=None):
    """One label for an image whose channels may differ (e.g. confocal + brightfield)."""
    extras = extras or [[] for _ in techs]
    lab = []
    for t, ex in zip(techs, extras):
        s = TECHNIQUES.get(t, "unknown") if t else "unknown"
        if ex:
            s += " (" + ", ".join(ex) + ")"
        lab.append(s)
    fluo = [t for t in techs if t and t not in TRANSMITTED]
    main = max(set(fluo), key=fluo.count) if fluo else \
        (next((t for t in techs if t), None))
    order = []
    for t, s in zip(techs, lab):
        if t and s not in order:
            order.append(s)
    # main technique first
    if main is not None:
        first = next(s for t, s in zip(techs, lab) if t == main)
        order.remove(first)
        order.insert(0, first)
    out = {"technique": main, "label": " + ".join(order) if order else "",
           "known": main is not None}
    if len(set(lab)) > 1:
        out["channels"] = lab
    return out


def acquisition_from_optics(o):
    """Technique from the optics of LIF / CZI / OME-TIFF files."""
    mod = o.get("modality")
    raw = o.get("acq_mode") or ""
    key = mod
    if o.get("airyscan"):
        key = "airyscan"
    elif raw:
        r = raw.lower()
        for k, words in (("multiphoton", ("multiphoton", "twophoton", "multi_photon")),
                         ("sim", ("structuredillumination", "structured")),
                         ("tirf", ("totalinternal", "tirf")),
                         ("brightfield", ("brightfield", "bright_field")),
                         ("phase", ("phasecontrast",)), ("dic", ("differentialinterference",
                                                                "dic"))):
            if any(w in r for w in words) and not mod:
                key = k
    label = TECHNIQUES.get(key, "") if key else ""
    if not label and raw:          # a mode we have no name for: as the file says it
        label = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", raw).strip().capitalize()
    out = {"technique": key, "label": label, "known": bool(label), "raw": raw}
    out["details"] = optics_details(o, o.get("objective"))
    if raw:
        out["details"].append(("Acquisition mode (file)", raw))
    return out


IMMERSION = {1.0: "air", 1.33: "water", 1.333: "water", 1.4: "glycerol", 1.45: "glycerol",
             1.405: "silicone", 1.406: "silicone", 1.515: "oil", 1.518: "oil", 1.52: "oil"}


def optics_details(o, objective=None):
    d = []
    mag, na = o.get("mag"), o.get("na")
    obj = str(objective or "").strip()
    if obj:
        d.append(("Objective", obj))
    elif mag or na:
        d.append(("Objective", " / ".join(x for x in (f"{mag:g}\u00d7" if mag else "",
                                                      f"NA {na:g}" if na else "") if x)))
    if na and obj:
        d.append(("NA", f"{na:g}"))
    ni = o.get("ni")
    if ni:
        name = IMMERSION.get(round(float(ni), 3)) or IMMERSION.get(round(float(ni), 2))
        d.append(("Immersion", f"n = {ni:g}" + (f" ({name})" if name else "")))
    if o.get("pinhole_au"):
        d.append(("Pinhole", f"{o['pinhole_au']:g} Airy units"))
    elif o.get("pinhole_um"):
        d.append(("Pinhole", f"{o['pinhole_um']:g} \u00b5m"))
    return d


def _modality_of(text):
    t = (text or "").lower()
    if "spinning" in t or "nipkow" in t:
        return "spinning"
    if "confocal" in t or "laserscan" in t or "laser_scan" in t:
        return "confocal"
    if "widefield" in t or "wide_field" in t or "wide field" in t or "epifluor" in t:
        return "widefield"
    return None


def optics_from_xml(xml, n_ch):
    """NA, immersion index, modality, pinhole and wavelengths from OME-XML or ZEISS CZI XML."""
    out = {}
    if not xml:
        return out
    m = re.search(r'LensNA="([\d.]+)"', xml) or re.search(r"<LensNA>([\d.]+)<", xml)
    if m:
        out["na"] = _num(m.group(1))
    m = (re.search(r'RefractiveIndex="([\d.]+)"', xml)
         or re.search(r"<(?:Immersion)?RefractiveIndex>([\d.]+)<", xml))
    if m:
        out["ni"] = _num(m.group(1))
    elif re.search(r'Immersion="(Oil)"|<Immersion>Oil<', xml):
        out["ni"] = 1.515
    elif re.search(r'Immersion="(Water)"|<Immersion>Water<', xml):
        out["ni"] = 1.333
    elif re.search(r'Immersion="(Air)"|<Immersion>Air<', xml):
        out["ni"] = 1.0
    m = re.search(r'NominalMagnification="([\d.]+)"', xml) or \
        re.search(r"<NominalMagnification>([\d.]+)<", xml)
    if m:
        out["mag"] = _num(m.group(1))
    m = re.search(r'AcquisitionMode="([^"]+)"', xml) or re.search(r"<AcquisitionMode>([^<]+)<", xml)
    if m:
        out["acq_mode"] = m.group(1).strip()
    if m and _modality_of(m.group(1)):
        out["modality"] = _modality_of(m.group(1))
    if re.search(r"Airyscan", xml):
        out["airyscan"] = True
    for tag in re.findall(r"<(?:\w+:)?Objective\b[^>]*>", xml):
        m = re.search(r'\b(?:Name|Model)="([^"]+)"', tag)
        if m and m.group(1).strip() and not m.group(1).startswith("Objective:"):
            out["objective"] = m.group(1).strip()
            break
    m = re.search(r"<PinholeSizeAiry>([\d.]+)<", xml)
    if m:
        out["pinhole_au"] = _num(m.group(1))
    m = re.search(r'PinholeSize="([\d.]+)"', xml)
    if m:
        out["pinhole_um"] = _num(m.group(1))
    em = [_num(x) for x in re.findall(r'EmissionWavelength="([\d.]+)"', xml)] or \
        [_num(x) for x in re.findall(r"<EmissionWavelength>([\d.]+)<", xml)]
    ex = [_num(x) for x in re.findall(r'ExcitationWavelength="([\d.]+)"', xml)] or \
        [_num(x) for x in re.findall(r"<ExcitationWavelength>([\d.]+)<", xml)]
    if em or ex:
        out["channels"] = [{"em": em[c] if c < len(em) else None,
                            "ex": ex[c] if c < len(ex) else None} for c in range(n_ch)]
    return {k: v for k, v in out.items() if v is not None}


def _ome_channel_meta(xml, i):
    """[{"rgb", "em", "ex"}] of the channels of OME image i (Color, wavelengths)."""
    out = []
    try:
        images = re.findall(r"<(?:\w+:)?Image\b.*?</(?:\w+:)?Image>", xml, re.S)
        block = images[i] if i < len(images) else (images[0] if images else xml)
        for tag in re.findall(r"<(?:\w+:)?Channel\b[^>]*>", block):
            col = re.search(r'\bColor="(-?\d+)"', tag)
            em = re.search(r'EmissionWavelength="([\d.]+)"', tag)
            ex = re.search(r'ExcitationWavelength="([\d.]+)"', tag)
            rgb = _ome_rgb(col.group(1)) if col else None
            if rgb == (255, 255, 255):
                rgb = None              # OME default (white): says nothing
            out.append({"rgb": rgb, "em": _num(em.group(1)) if em else None,
                        "ex": _num(ex.group(1)) if ex else None})
    except Exception:
        return []
    return out


def _ome_z_dir(xml, i):
    """+1 / -1 from the PositionZ of the first and last plane of OME image i (or None)."""
    try:
        images = re.findall(r"<(?:\w+:)?Image\b.*?</(?:\w+:)?Image>", xml, re.S)
        block = images[i] if i < len(images) else (images[0] if images else xml)
        pos = {}
        for tag in re.findall(r"<(?:\w+:)?Plane\b[^>]*>", block):
            mz = re.search(r'\bTheZ="(\d+)"', tag)
            mc = re.search(r'\bTheC="(\d+)"', tag)
            mt = re.search(r'\bTheT="(\d+)"', tag)
            mp = re.search(r'\bPositionZ="([-\d.eE+]+)"', tag)
            if mz and mp and (not mc or mc.group(1) == "0") and (not mt or mt.group(1) == "0"):
                pos[int(mz.group(1))] = float(mp.group(1))
        if len(pos) >= 2:
            z0, z1 = pos[min(pos)], pos[max(pos)]
            if abs(z1 - z0) > 1e-6:
                return 1 if z1 > z0 else -1
    except Exception:
        pass
    return None


def _doma_tiff_channels(ij, n_ch):
    """Channel information DOMA wrote into a TIFF (crops, exports) or None."""
    info = str((ij or {}).get("Info") or "")
    k = info.find("DOMA channels: ")
    if k < 0:
        return None
    try:
        import json
        txt = info[k + len("DOMA channels: "):].strip().splitlines()[0]
        chans = json.loads(txt)
    except Exception:
        return None
    if not isinstance(chans, list) or len(chans) != n_ch:
        return None
    return [c if isinstance(c, dict) else {} for c in chans]


def _ij_lut_meta(ij, n_ch):
    """ImageJ hyperstack: the colour of each channel's LUT (its brightest entry)."""
    luts = (ij or {}).get("LUTs")
    if not luts or len(luts) < n_ch:
        return []
    out = []
    try:
        for lut in luts[:n_ch]:
            a = np.asarray(lut)
            if a.ndim == 2 and a.shape[0] == 3:
                out.append({"rgb": tuple(int(x) for x in a[:, -1]), "em": None, "ex": None})
            else:
                out.append({"rgb": None, "em": None, "ex": None})
    except Exception:
        return []
    return out


def _ome_series_meta(xml, i):
    """Pixel size and channel names of OME image i from the OME-XML."""
    vx = vy = vz = None
    names = []
    try:
        images = re.findall(r"<(?:\w+:)?Image\b.*?</(?:\w+:)?Image>", xml, re.S)
        block = images[i] if i < len(images) else (images[0] if images else xml)
        m = re.search(r"<(?:\w+:)?Pixels\b[^>]*>", block)
        if m:
            tag = m.group(0)
            mx = re.search(r'PhysicalSizeX="([^"]+)"', tag)
            my = re.search(r'PhysicalSizeY="([^"]+)"', tag)
            ux = re.search(r'PhysicalSizeXUnit="([^"]+)"', tag)
            if mx:
                vx = float(mx.group(1))
                vy = float(my.group(1)) if my else vx
                unit = ux.group(1) if ux else "µm"
                factor = {"nm": 1e-3, "mm": 1e3, "m": 1e6, "cm": 1e4}.get(unit, 1.0)
                vx, vy = vx * factor, vy * factor
            mz = re.search(r'PhysicalSizeZ="([^"]+)"', tag)
            uz = re.search(r'PhysicalSizeZUnit="([^"]+)"', tag)
            if mz:
                fz = {"nm": 1e-3, "mm": 1e3, "m": 1e6, "cm": 1e4}.get(uz.group(1) if uz else "µm", 1.0)
                vz = float(mz.group(1)) * fz
        names = re.findall(r'<(?:\w+:)?Channel\b[^>]*?\bName="([^"]*)"', block)
    except Exception:
        pass
    return vx, vy, names, vz


class TIFFReader(BaseReader):
    fmt = "TIFF"

    def _open(self):
        import tifffile
        self.tf = tifffile.TiffFile(str(self.path))
        self.series_list = []
        infos = []
        ij = self.tf.imagej_metadata or {}
        ome = self.tf.ome_metadata if self.tf.is_ome else None
        for i, s in enumerate(self.tf.series):
            if s.name and s.name.lower() in ("thumbnail", "macro", "label", "overview"):
                continue
            s = s.levels[0] if getattr(s, "levels", None) else s
            axes = list(s.axes)
            shape = list(s.shape)
            if "Y" not in axes or "X" not in axes:
                continue
            if "Z" not in axes:              # unknown stack axes count as Z
                for cand in ("I", "Q"):
                    if cand in axes:
                        axes[axes.index(cand)] = "Z"
                        break
            sz = dict(zip(axes, shape))
            n_c, n_s = int(sz.get("C", 1)), int(sz.get("S", 1))
            n_ch = n_c * n_s
            vx = vy = vz = None
            names = []
            if ome:
                vx, vy, names, vz = _ome_series_meta(ome, i)
            if vz is None and ij.get("spacing"):
                try:
                    vz = float(ij["spacing"])
                except Exception:
                    pass
            if vx is None:
                vx, vy = self._resolution(s.keyframe if hasattr(s, "keyframe") else s.pages[0], ij)
            doma_ch = _doma_tiff_channels(ij, n_ch)
            if doma_ch and not names:
                names = [str(ch.get("name") or "") for ch in doma_ch]
            if not names and ij.get("Labels") and len(ij["Labels"]) >= n_ch:
                names = [str(x) for x in ij["Labels"][:n_ch]]
            if n_s > 1 and n_c == 1:
                names = ["Red", "Green", "Blue", "Alpha"][:n_s]
            if len(names) != n_ch:
                names = _default_names(n_ch)
            ch_meta = None
            if n_s == 1:
                ch_meta = _ch_meta_ok([{"rgb": tuple(ch["rgb"]) if ch.get("rgb") else None,
                                        "em": ch.get("em"), "ex": ch.get("ex"),
                                        "dye": ch.get("dye") or ""} for ch in doma_ch]
                                      if doma_ch else [], n_ch) or \
                    _ch_meta_ok(_ome_channel_meta(ome, i) if ome else [], n_ch) or \
                    _ch_meta_ok(_ij_lut_meta(ij, n_ch), n_ch)
            zdir = _ome_z_dir(ome, i) if ome and int(sz.get("Z", 1)) > 1 else None
            lead = [a for a in axes if a not in ("Y", "X", "S")]
            dims = [int(sz[a]) for a in lead]
            n_pages = int(np.prod(dims)) if dims else 1
            paged = len(s.pages) == n_pages and (axes[-1] == "S" or axes[-2:] == ["Y", "X"]) \
                and axes.index("Y") >= len(axes) - 3
            self.series_list.append({"series": s, "axes": axes, "lead": lead, "dims": dims,
                                     "paged": paged, "cache": None})
            t_h = None
            if int(sz.get("T", 1)) > 1 and ij.get("finterval"):
                try:
                    t_h = [round(i * float(ij["finterval"]) / 3600.0, 4) for i in range(int(sz["T"]))]
                    self.series_list[-1]["finterval"] = float(ij["finterval"])
                except Exception:
                    t_h = None
            infos.append(SeriesInfo(int(sz.get("Z", 1)), n_ch, int(sz["Y"]), int(sz["X"]),
                                    np.dtype(s.dtype), names, vx, vy,
                                    label=s.name or f"Series {len(infos) + 1}", vz=vz,
                                    n_t=int(sz.get("T", 1)), t_h=t_h,
                                    extra=dict({"ch_meta": ch_meta} if ch_meta else {},
                                               **({"z_dir": zdir, "z_src": "OME plane "
                                                   "positions"} if zdir else {}))))
        if not infos:
            raise ValueError("no image data found in the TIFF file")
        self._infos = infos

    def _times_s(self, p):
        e = self.series_list[p] if p < len(self.series_list) else {}
        fi = e.get("finterval")
        n_t = self.series(p).n_t
        return [i * fi for i in range(n_t)] if fi and n_t > 1 else None

    def _metadata_tree(self, p):
        tf = self.tf
        out = {}
        try:
            pg = tf.pages[0]
            tags = {}
            for t in pg.tags.values():
                v = t.value
                if t.name in ("ImageDescription",) and isinstance(v, str) and \
                        v.lstrip().startswith("<"):
                    v = "(XML, see below)"
                tags[t.name] = v
            out["TIFF tags (first page)"] = _plain(tags)
        except Exception:
            pass
        if tf.is_imagej and tf.imagej_metadata:
            out["ImageJ"] = _plain({k: v for k, v in tf.imagej_metadata.items()
                                    if k not in ("LUTs", "Ranges")})
        if tf.is_ome and tf.ome_metadata:
            out["OME-XML"] = _xml(tf.ome_metadata)
        for name in ("micromanager_metadata", "fluoview_metadata", "lsm_metadata",
                     "nih_metadata", "stk_metadata", "scanimage_metadata"):
            try:
                v = getattr(tf, name, None)
            except Exception:
                v = None
            if v:
                out[name.replace("_metadata", "").capitalize()] = _plain(v)
        return out

    def _optics(self, p):
        ome = self.tf.ome_metadata if self.tf.is_ome else None
        if not ome:
            return {}
        images = re.findall(r"<(?:\w+:)?Image\b.*?</(?:\w+:)?Image>", ome, re.S)
        block = images[p] if p < len(images) else ome
        out = optics_from_xml(block, self._infos[p].n_ch)
        if "na" not in out:            # objective defined outside the Image element
            out.update({k: v for k, v in optics_from_xml(ome, self._infos[p].n_ch).items()
                        if k in ("na", "ni", "mag")})
        return out

    @staticmethod
    def _resolution(page, ij):
        try:
            unit = str(ij.get("unit", "")).lower().replace("\\u00b5", "µ")
            xr = page.tags["XResolution"].value
            yr = page.tags["YResolution"].value if "YResolution" in page.tags else xr
            px_per_unit_x = xr[0] / xr[1]
            px_per_unit_y = yr[0] / yr[1]
            if unit in ("micron", "µm", "um", "microns", "\\u00b5m") and px_per_unit_x > 0:
                return 1.0 / px_per_unit_x, 1.0 / px_per_unit_y
            ru = page.tags.get("ResolutionUnit")
            if ru is not None and int(ru.value) == 3 and px_per_unit_x > 1:   # per cm
                return 1e4 / px_per_unit_x, 1e4 / px_per_unit_y
        except Exception:
            pass
        return None, None

    def _read(self, p, z, t=0):
        d = self.series_list[p]
        info = self._infos[p]
        axes = d["axes"]
        has_c, has_s = "C" in axes, "S" in axes
        if d["paged"]:
            pages = d["series"].pages
            planes = []
            n_c = int(dict(zip(axes, d["series"].shape)).get("C", 1))
            for c in range(n_c):
                idx = tuple(z if a == "Z" else c if a == "C" else t if a == "T" else 0
                            for a in d["lead"])
                k = int(np.ravel_multi_index(idx, d["dims"])) if d["lead"] else 0
                pg = pages[k]
                a = np.asarray(pg.asarray())
                if has_s:
                    a = a.reshape(a.shape[-3:])
                    planes.extend(np.moveaxis(a, -1, 0))
                else:
                    planes.append(a.reshape(a.shape[-2:]))
            return np.stack(planes)
        # fallback: read the whole series once (small / unusual files)
        if d["cache"] is None:
            d["cache"] = {}
        if t not in d["cache"]:
            if len(d["cache"]) > 2:
                d["cache"].clear()
            arr = np.asarray(d["series"].asarray())
            ax = list(axes)
            for a in list(ax):
                if a in ("Y", "X", "Z", "C", "S"):
                    continue
                i = ax.index(a)
                arr = arr.take(min(t, arr.shape[i] - 1) if a == "T" else 0, axis=i)
                ax.pop(i)
            if "Z" not in ax:
                arr, ax = arr[np.newaxis], ["Z"] + ax
            if "C" not in ax:
                arr, ax = arr[np.newaxis], ["C"] + ax
            if "S" in ax:
                arr = np.moveaxis(arr, ax.index("S"), ax.index("C") + 1)
                ax.remove("S")
                ax.insert(ax.index("C") + 1, "S")
                order = [ax.index(a) for a in ("Z", "C", "S", "Y", "X")]
                arr = np.transpose(arr, order)
                arr = arr.reshape(arr.shape[0], -1, arr.shape[-2], arr.shape[-1])
            else:
                arr = np.transpose(arr, [ax.index(a) for a in ("Z", "C", "Y", "X")])
            d["cache"][t] = arr
        return d["cache"][t][z]

    def _close(self):
        self.tf.close()


READERS = {".nd2": ND2Reader, ".lif": LIFReader, ".czi": CZIReader,
           ".tif": TIFFReader, ".tiff": TIFFReader}


def open_image(path):
    ext = Path(path).suffix.lower()
    cls = READERS.get(ext)
    if cls is None:
        raise ValueError(f"unsupported file type: {ext}")
    return cls(path)


def probe(path):
    """Opens a file briefly and returns [SeriesInfo, ...] (closes the file again)."""
    r = open_image(path)
    try:
        return [r.series(p) for p in range(r.n_series)]
    finally:
        r.close()
