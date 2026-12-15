"""TIFF export of planes, crops, maximum projections and Z-stacks (raw data, full resolution,
all channels) - ImageJ/Fiji compatible. Works the same for every supported file format."""

import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .core import roi_to_box, safe_name


def _fmt(v):
    return f"{v:g}"


def make_lut(color):
    ramp = np.arange(256, dtype=np.float32)
    return np.stack([(ramp * c).astype(np.uint8) for c in color])  # (3, 256)


def write_tiff(path, data, vx=None, vy=None, vz=None, display=None, channels=None):
    """Writes raw data (C, Y, X) or (Z, C, Y, X) as ImageJ TIFF.
    display = (ranges, colors) additionally stores min/max and LUTs (otherwise raw only)."""
    import tifffile
    d = np.ascontiguousarray(data)
    if d.dtype not in (np.uint8, np.uint16, np.float32):
        d = d.astype(np.float32)
    if d.ndim == 3:
        n_ch = d.shape[0]
        axes = "CYX" if n_ch > 1 else "YX"
        if n_ch == 1:
            d = d[0]
    else:
        n_ch = d.shape[1]
        axes = "ZCYX" if n_ch > 1 else "ZYX"
        if n_ch == 1:
            d = d[:, 0]
    meta = {"axes": axes}
    if n_ch > 1:
        meta["mode"] = "composite"
    if display is not None:
        ranges, colors = display
        meta["Ranges"] = [float(v) for lo, hi in ranges for v in (lo, hi)]
    from .core import add_channel_tags
    add_channel_tags(meta, channels, n_ch, d.shape[0] if d.ndim == 4 else 1)
    if display is not None:
        meta["LUTs"] = [make_lut(c) for c in display[1]]       # the colours chosen in DOMA
    kwargs = {}
    if vx and vy:
        meta["unit"] = "micron"
        kwargs["resolution"] = (1.0 / vx, 1.0 / vy)
        if vz:
            meta["spacing"] = float(vz)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    tifffile.imwrite(str(path), d, imagej=True, metadata=meta, **kwargs)


@dataclass
class ExportSpec:
    """What to export from one image (file + series)."""
    mode: str = "plane"         # plane | mip | all_planes | stack
    z: int = 0                  # for mode "plane"
    zmin: int = 0               # for mip / stack / all_planes (inclusive)
    zmax: int = -1              # -1 = last plane
    roi: dict = None            # {"cx", "cy", "side_um"} square crop, None = whole image
    display: tuple = None       # (ranges, colors) or None
    t: int = 0                  # time point (time-lapse files)


def export_basename(stem, p, n_series, spec, info, box=None):
    """File name in the style of the ND2 viewer/exporter: <name>_S012_Z07[...].tif"""
    name = f"{stem}_S{p + 1:03d}"
    if spec.mode == "plane":
        name += f"_Z{spec.z + 1:02d}"
    elif spec.mode == "mip":
        name += f"_MIP_Z{spec.zmin + 1:02d}-{spec.zmax + 1:02d}"
    elif spec.mode == "stack":
        name += f"_Stack_Z{spec.zmin + 1:02d}-{spec.zmax + 1:02d}"
    if getattr(info, "n_t", 1) > 1:
        name += f"_T{spec.t + 1:03d}"
    if box is not None and spec.roi is not None:
        x0, x1, y0, y1 = box
        unit = "um" if info.calibrated else "px"
        name += f"_B{_fmt(spec.roi['side_um'])}{unit}_X{x0}_Y{y0}"
    return safe_name(name, 180)


def export_image(reader, p, spec, out_dir, cancel=None):
    """Exports one image according to spec. Returns the list of written files."""
    from .core import channel_info
    chans = channel_info(reader.series(p), spec.display[1] if spec.display else None)

    info = reader.series(p)
    zmax = info.n_z - 1 if spec.zmax is None or spec.zmax < 0 else min(spec.zmax, info.n_z - 1)
    zmin = int(np.clip(spec.zmin, 0, zmax))
    z = info.n_z // 2 if spec.z is None or spec.z < 0 else spec.z      # -1 = middle plane
    spec = ExportSpec(spec.mode, int(np.clip(z, 0, info.n_z - 1)), zmin, zmax,
                      spec.roi, spec.display)
    box = None
    if spec.roi is not None:
        box = roi_to_box(spec.roi, info.px_um, info.w, info.h)

    def crop(a):
        if box is None:
            return a
        x0, x1, y0, y1 = box
        return a[..., y0:y1, x0:x1]

    vx, vy = (info.vx, info.vy) if info.calibrated else (None, None)
    vz = info.extra.get("vz") if info.extra else None
    base = export_basename(reader.stem, p, reader.n_series, spec, info, box)
    out_dir = Path(out_dir)
    written = []
    if spec.mode == "plane":
        data = crop(reader.get_plane(p, spec.z, spec.t))
        path = out_dir / f"{base}.tif"
        write_tiff(path, data, vx, vy, display=spec.display,
                   channels=chans)
        written.append(path)
    elif spec.mode == "mip":
        acc = None
        for z in range(spec.zmin, spec.zmax + 1):
            if cancel is not None and cancel.is_set():
                return written
            pl = crop(reader.get_plane(p, z, spec.t))
            acc = pl.copy() if acc is None else np.maximum(acc, pl, out=acc)
        path = out_dir / f"{base}.tif"
        write_tiff(path, acc, vx, vy, display=spec.display,
                   channels=chans)
        written.append(path)
    elif spec.mode == "stack":
        planes = []
        for z in range(spec.zmin, spec.zmax + 1):
            if cancel is not None and cancel.is_set():
                return written
            planes.append(crop(reader.get_plane(p, z, spec.t)))
        path = out_dir / f"{base}.tif"
        write_tiff(path, np.stack(planes), vx, vy, vz, display=spec.display,
                   channels=chans)
        written.append(path)
    elif spec.mode == "all_planes":
        for z in range(spec.zmin, spec.zmax + 1):
            if cancel is not None and cancel.is_set():
                return written
            s = ExportSpec("plane", z, roi=spec.roi, display=spec.display, t=spec.t)
            b = export_basename(reader.stem, p, reader.n_series, s, info, box)
            path = out_dir / f"{b}.tif"
            write_tiff(path, crop(reader.get_plane(p, z, spec.t)), vx, vy, display=spec.display,
                   channels=chans)
            written.append(path)
    else:
        raise ValueError(f"unknown export mode {spec.mode}")
    return written


class BatchExport:
    """Runs exports of many images in a background thread.
    jobs: [(path, series, ExportSpec, out_dir)]."""

    def __init__(self, open_reader, jobs, on_progress=None, on_done=None):
        self.open_reader = open_reader
        self.jobs = jobs
        self.on_progress = on_progress
        self.on_done = on_done
        self.cancel = threading.Event()
        self.written, self.errors = [], []

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="export").start()

    def _run(self):
        for k, (path, p, spec, out_dir) in enumerate(self.jobs):
            if self.cancel.is_set():
                break
            if self.on_progress:
                self.on_progress(k, len(self.jobs), Path(path).name)
            try:
                r = self.open_reader(path)
                self.written += export_image(r, p, spec, out_dir, self.cancel)
            except Exception as e:
                self.errors.append(f"{Path(path).name} (series {p + 1}): {e}")
        if self.on_progress:
            self.on_progress(len(self.jobs), len(self.jobs), "")
        if self.on_done:
            self.on_done(self)
