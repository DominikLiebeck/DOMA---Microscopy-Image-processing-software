"""Clips from time series (or Z stacks): MP4, GIF, TIFF stack or PNG frames.

The frames look like the image in the Figure mode (channels, colours, contrast, crop,
maximum projection) - as merge, one channel or all panels in a row - with an optional time
stamp (s, min, h, mm:ss, hh:mm:ss ... from the times recorded in the file, or an interval you
enter), scale bar, Z position and title. MP4 (H.264) plays in PowerPoint and every
player; GIF loops on web pages and in slides."""

import threading
import traceback
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

from .core import load_source, make_panels, safe_name, scalebar_geom

UNITS = [("auto", "Automatic"), ("ms", "ms"), ("s", "s"), ("min", "min"), ("h", "h"),
         ("mm:ss", "mm:ss"), ("hh:mm:ss", "hh:mm:ss"), ("hh:mm", "hh:mm"), ("d", "days")]
CORNERS = [("tl", "Top left"), ("tr", "Top right"), ("bl", "Bottom left"),
           ("br", "Bottom right")]
FORMATS = [("mp4", "MP4 video (H.264) – PowerPoint, every player"),
           ("gif", "Animated GIF – loops in slides and web pages"),
           ("tif", "TIFF stack (RGB) – ImageJ / Fiji"),
           ("png", "PNG frames (one file per frame)")]
COLORS = [("white", "White"), ("black", "Black"), ("yellow", "Yellow"), ("#00ffff", "Cyan")]


# ---------------------------------------------------------------------- time stamp text
def auto_unit(span_s):
    if span_s < 2:
        return "ms"
    if span_s < 180:
        return "s"
    if span_s < 3 * 3600:
        return "min"
    if span_s < 4 * 86400:
        return "h"
    return "d"


def fmt_time(sec, unit, decimals=0):
    """Seconds -> text in the unit (without prefix)."""
    neg = sec < 0
    a = abs(sec)
    if unit in ("mm:ss", "hh:mm:ss", "hh:mm"):
        tot = int(round(a))
        h, rem = divmod(tot, 3600)
        m, s = divmod(rem, 60)
        if unit == "mm:ss":
            txt = f"{h * 60 + m:02d}:{s:02d}"
        elif unit == "hh:mm":
            tot = int(round(a / 60.0))
            txt = f"{tot // 60:02d}:{tot % 60:02d}"
        else:
            txt = f"{h:02d}:{m:02d}:{s:02d}"
        return ("-" if neg else "") + txt
    f = {"ms": 1000.0, "s": 1.0, "min": 1 / 60.0, "h": 1 / 3600.0, "d": 1 / 86400.0}[unit]
    v = a * f
    txt = f"{v:.{max(0, int(decimals))}f}"
    return ("-" if neg else "") + txt + " " + unit


def font_path(bold=True):
    import matplotlib
    base = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
    p = base / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")
    return str(p) if p.exists() else None


def _font(px, bold=True):
    from PIL import ImageFont
    fp = font_path(bold)
    try:
        return ImageFont.truetype(fp, max(6, int(px))) if fp else ImageFont.load_default()
    except Exception:
        return ImageFont.load_default()


def _rgb(name):
    c = QtGui.QColor(name)
    return (c.red(), c.green(), c.blue())


def _contrast(rgb):
    return (0, 0, 0) if sum(rgb) > 380 else (255, 255, 255)


def draw_label(draw, text, corner, w, h, px, color, margin, font, line=0):
    """Text in a corner with a thin outline (readable on bright and dark images)."""
    if not text:
        return
    bb = draw.textbbox((0, 0), text, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    lh = int(px * 1.3)
    x = margin if corner in ("tl", "bl") else w - margin - tw
    y = margin + line * lh if corner in ("tl", "tr") else h - margin - th - line * lh
    sw = max(1, int(px / 12))
    draw.text((x - bb[0], y - bb[1]), text, font=font, fill=color, stroke_width=sw,
              stroke_fill=_contrast(color))


# ---------------------------------------------------------------------- frames
class ClipMaker:
    """Renders the frames of a clip. opts: see ClipDialog.options()."""

    def __init__(self, reader, spec, info, times_s, opts, cache=None):
        self.reader, self.spec, self.info = reader, dict(spec), info
        self.times_s = times_s
        self.o = dict(opts)
        self.cache = cache

    def frames(self):
        o = self.o
        lo, hi, step = int(o["start"]), int(o["end"]), max(1, int(o["step"]))
        return list(range(lo, hi + 1, step))

    def time_of(self, i):
        """Seconds of frame i of the series (file or user interval)."""
        o = self.o
        if o.get("interval_s") and (o.get("override") or not self.times_s):
            return i * float(o["interval_s"])
        if self.times_s and i < len(self.times_s):
            return self.times_s[i]
        return None

    def stamp(self, i):
        o = self.o
        if o["axis"] == "z":
            if not o.get("stamp"):
                return ""
            vz = self.info.vz
            if vz:
                return f"{o.get('prefix_z', 'z = ')}{i * vz:.{int(o.get('decimals', 1))}f} µm"
            return f"{o.get('prefix_z', 'z = ')}{i + 1}/{self.info.n_z}"
        if not o.get("stamp"):
            return ""
        t = self.time_of(i)
        if t is None:
            return f"{o.get('prefix', '')}{i + 1}/{self.info.n_t}"
        frames = self.frames()
        if o.get("relative", True) and frames:
            t0 = self.time_of(frames[0]) or 0.0
            t = t - t0
        t += float(o.get("offset_s", 0) or 0)
        unit = o.get("unit", "auto")
        if unit == "auto":
            span = max(abs((self.time_of(frames[-1]) or 0) - (self.time_of(frames[0]) or 0)),
                       abs(t)) if frames else abs(t)
            unit = auto_unit(span + float(o.get("offset_s", 0) or 0))
        return f"{o.get('prefix', '')}{fmt_time(t, unit, o.get('decimals', 0))}"

    def raw_panels(self, i):
        sp = self.spec
        if self.o["axis"] == "z":
            src = load_source(self.reader, sp["series"], "single", i, i, i, cache=None,
                              t=int(sp.get("t", 0) or 0))
        else:
            src = load_source(self.reader, sp["series"], sp["z_mode"], sp["z"], sp["zmin"],
                              sp["zmax"], cache=None, t=i)
        spec = dict(sp)
        if not self.o.get("crop", True):
            spec["roi"] = None
        panels, px_um, _raw = make_panels(src, spec)
        return panels, px_um

    def render(self, i):
        """RGB uint8 frame i with overlays."""
        from PIL import Image, ImageDraw
        o = self.o
        panels, px_um = self.raw_panels(i)
        if not panels:
            raise ValueError("no panels to show (all channels switched off?)")
        content = o.get("content", "merge")
        titles = []
        if content == "merge":
            pick = [panels[-1]]
        elif content == "row":
            pick = panels
        else:
            k = int(content)
            pick = [panels[min(k, len(panels) - 1)]]
        gap = int(o.get("gap", 4)) if len(pick) > 1 else 0
        hs = max(p[1].shape[0] for p in pick)
        ws = [p[1].shape[1] for p in pick]
        canvas = np.full((hs, sum(ws) + gap * (len(pick) - 1), 3),
                         255 if o.get("gap_white") else 0, np.uint8)
        x = 0
        for (t, rgb), w in zip(pick, ws):
            canvas[:rgb.shape[0], x:x + w] = rgb[..., :3]
            titles.append((x, w, t))
            x += w + gap
        f = max(1, int(o.get("scale", 1)))
        if f > 1:
            canvas = np.repeat(np.repeat(canvas, f, axis=0), f, axis=1)
        H, W = canvas.shape[:2]
        im = Image.fromarray(canvas)
        dr = ImageDraw.Draw(im)
        fpx = max(8, int(round(H * float(o.get("font_pct", 6)) / 100.0)))
        font = _font(fpx, True)
        col = _rgb(o.get("color", "white"))
        margin = max(3, int(fpx * 0.5))
        # panel titles (row)
        if len(pick) > 1 and o.get("titles", True):
            tf = _font(int(fpx * 0.8), True)
            for x0, w, t in titles:
                x0, w = x0 * f, w * f
                bb = dr.textbbox((0, 0), t, font=tf)
                dr.text((x0 + (w - (bb[2] - bb[0])) / 2 - bb[0], margin - bb[1]), t, font=tf,
                        fill=col, stroke_width=max(1, fpx // 14), stroke_fill=_contrast(col))
        corner = o.get("corner", "tl")
        tcorner = o.get("title_corner", "tr")
        line = 1 if (len(pick) > 1 and o.get("titles", True) and corner in ("tl", "tr")) else 0
        draw_label(dr, self.stamp(i), corner, W if len(pick) == 1 else ws[0] * f, H, fpx, col,
                   margin, font, line)
        if o.get("title"):
            same = tcorner == corner
            draw_label(dr, o["title"], tcorner, W, H, fpx, col, margin, _font(fpx, False),
                       line + (1 if same else 0))
        # scale bar on the last (merge) panel
        sb = dict(self.spec.get("scalebar") or {})
        if o.get("scalebar") and sb.get("um") and px_um:
            last_x, last_w, _t = titles[-1]
            sbx = dict(sb, on=True)
            g = scalebar_geom(last_w, hs, px_um, sbx)
            if g is not None:
                x0, x1, yb, ty, below = g
                lw = max(2, int(round(H * 0.012)))
                scol = _rgb(sb.get("color", "white"))
                X0, X1 = (last_x + x0) * f, (last_x + x1) * f
                dr.rectangle([X0, yb * f - lw / 2, X1, yb * f + lw / 2], fill=scol)
                if o.get("sb_label", True):
                    tf = _font(int(fpx * 0.75), True)
                    txt = f"{sb['um']:g} µm"
                    bb = dr.textbbox((0, 0), txt, font=tf)
                    tx = (X0 + X1) / 2 - (bb[2] - bb[0]) / 2 - bb[0]
                    if below:
                        ty_ = yb * f + lw + 2 - bb[1]
                    else:
                        ty_ = yb * f - lw - 2 - (bb[3] - bb[1]) - bb[1]
                    dr.text((tx, ty_), txt, font=tf, fill=scol)
        return np.asarray(im)


def write_clip(maker, path, fmt, fps, progress=None, cancel=None, loop=True):
    """Writes the clip; returns the path (or folder for PNG frames)."""
    frames = maker.frames()
    n = len(frames)
    path = Path(path)
    if fmt == "mp4":
        import imageio_ffmpeg
        gen = None
        try:
            for k, i in enumerate(frames):
                if cancel is not None and cancel.is_set():
                    return None
                a = maker.render(i)
                h, w = a.shape[:2]
                ph, pw = (h + 15) // 16 * 16, (w + 15) // 16 * 16      # H.264 block size
                if (ph, pw) != (h, w):
                    a = np.pad(a, ((0, ph - h), (0, pw - w), (0, 0)))
                if gen is None:
                    gen = imageio_ffmpeg.write_frames(
                        str(path), (pw, ph), fps=float(fps), codec="libx264",
                        pix_fmt_out="yuv420p", quality=None, macro_block_size=16,
                        output_params=["-crf", "16", "-preset", "veryfast",
                                       "-movflags", "+faststart"])
                    gen.send(None)
                gen.send(np.ascontiguousarray(a))
                if progress:
                    progress(k + 1, n)
        finally:
            if gen is not None:
                gen.close()
        return path
    if fmt == "gif":
        from PIL import Image
        ims = []
        for k, i in enumerate(frames):
            if cancel is not None and cancel.is_set():
                return None
            ims.append(Image.fromarray(maker.render(i)).convert(
                "P", palette=Image.ADAPTIVE, colors=256))
            if progress:
                progress(k + 1, n)
        ims[0].save(str(path), save_all=True, append_images=ims[1:],
                    duration=int(round(1000.0 / max(fps, 0.1))), loop=0 if loop else 1,
                    optimize=False, disposal=1)
        return path
    if fmt == "tif":
        import tifffile
        with tifffile.TiffWriter(str(path), bigtiff=False) as tw:     # one RGB page per frame
            for k, i in enumerate(frames):
                if cancel is not None and cancel.is_set():
                    return None
                tw.write(maker.render(i), photometric="rgb", compression="zlib",
                         description=f"DOMA clip, {fps:g} frames/s" if k == 0 else None,
                         metadata=None)
                if progress:
                    progress(k + 1, n)
        return path
    # png frames into a folder
    from PIL import Image
    folder = path.with_suffix("")
    folder.mkdir(parents=True, exist_ok=True)
    nd = max(3, len(str(n)))
    for k, i in enumerate(frames):
        if cancel is not None and cancel.is_set():
            return None
        Image.fromarray(maker.render(i)).save(str(folder / f"{folder.name}_{k + 1:0{nd}d}.png"))
        if progress:
            progress(k + 1, n)
    return folder


# ---------------------------------------------------------------------- dialog
class ClipDialog(QtWidgets.QDialog):
    """'Make Clip…': frames, speed, time stamp, overlays, format, preview."""
    sig_done = Signal(str, str)
    sig_prog = Signal(int, int)

    def __init__(self, win, path, p, spec, axis=None):
        super().__init__(win)
        self.win, self.path, self.p, self.spec = win, Path(path), int(p), dict(spec)
        self.reader = win.pool.get(path)
        self.info = self.reader.series(self.p)
        self.times_s = self.reader.time_points_s(self.p) if self.info.n_t > 1 else None
        self._busy = False
        self._cancel = threading.Event()
        self.setWindowTitle(f"Make Clip – {self.path.name}")
        self.resize(1180, 760)
        st = win.clip_settings() if hasattr(win, "clip_settings") else {}
        h = QtWidgets.QHBoxLayout(self)
        # ---------- preview
        left = QtWidgets.QVBoxLayout()
        self.lbl_img = QtWidgets.QLabel()
        self.lbl_img.setAlignment(Qt.AlignCenter)
        self.lbl_img.setMinimumSize(520, 420)
        self.lbl_img.setStyleSheet("background:#111; border-radius:4px;")
        self.lbl_img.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                                   QtWidgets.QSizePolicy.Expanding)
        left.addWidget(self.lbl_img, 1)
        pr = QtWidgets.QHBoxLayout()
        self.b_play = QtWidgets.QToolButton()
        self.b_play.setText("▶")
        self.b_play.setToolTip("Play the preview at the chosen speed")
        self.b_play.setCheckable(True)
        self.b_play.toggled.connect(self._play)
        pr.addWidget(self.b_play)
        self.sl = QtWidgets.QSlider(Qt.Horizontal)
        self.sl.valueChanged.connect(lambda *_: self._prev_timer.start())
        pr.addWidget(self.sl, 1)
        self.lbl_frame = QtWidgets.QLabel("")
        self.lbl_frame.setMinimumWidth(130)
        pr.addWidget(self.lbl_frame)
        left.addLayout(pr)
        h.addLayout(left, 1)
        # ---------- options
        right = QtWidgets.QWidget()
        right.setMinimumWidth(400)
        f = QtWidgets.QFormLayout(right)
        f.setLabelAlignment(Qt.AlignRight)

        def head(t):
            lab = QtWidgets.QLabel(t)
            lab.setObjectName("sechead")
            f.addRow(lab)

        head("FRAMES")
        self.cb_axis = QtWidgets.QComboBox()
        if self.info.n_t > 1:
            self.cb_axis.addItem(f"Time points ({self.info.n_t})", "t")
        if self.info.n_z > 1:
            self.cb_axis.addItem(f"Z planes ({self.info.n_z}) – fly through the stack", "z")
        if axis:
            self.cb_axis.setCurrentIndex(max(0, self.cb_axis.findData(axis)))
        self.cb_axis.currentIndexChanged.connect(self._axis_changed)
        f.addRow("Through", self.cb_axis)
        self.sp_from, self.sp_to, self.sp_step = (QtWidgets.QSpinBox() for _ in range(3))
        rr = QtWidgets.QHBoxLayout()
        rr.addWidget(self.sp_from)
        rr.addWidget(QtWidgets.QLabel("to"))
        rr.addWidget(self.sp_to)
        rr.addWidget(QtWidgets.QLabel("every"))
        rr.addWidget(self.sp_step)
        self.sp_step.setRange(1, 1000)
        f.addRow("Frames", rr)
        for s_ in (self.sp_from, self.sp_to, self.sp_step):
            s_.valueChanged.connect(self._ranges_changed)
        self.sp_fps = QtWidgets.QDoubleSpinBox()
        self.sp_fps.setRange(0.2, 60)
        self.sp_fps.setDecimals(1)
        self.sp_fps.setSuffix(" frames/s")
        self.sp_fps.setValue(float(st.get("fps", 7)))
        self.sp_fps.valueChanged.connect(self._ranges_changed)
        self.lbl_dur = QtWidgets.QLabel("")
        self.lbl_dur.setObjectName("hint")
        rr = QtWidgets.QHBoxLayout()
        rr.addWidget(self.sp_fps)
        rr.addWidget(self.lbl_dur, 1)
        f.addRow("Speed", rr)

        head("PICTURE")
        self.cb_content = QtWidgets.QComboBox()
        self.cb_content.addItem("Merge", "merge")
        self.cb_content.addItem("All panels in a row (as in the PDF)", "row")
        for k, nm in enumerate(self._panel_titles()):
            self.cb_content.addItem(f"Only: {nm}", str(k))
        self.cb_content.setCurrentIndex(max(0, self.cb_content.findData(st.get("content",
                                                                               "merge"))))
        f.addRow("Show", self.cb_content)
        self.ck_crop = QtWidgets.QCheckBox("Crop as in the Figure mode")
        self.ck_crop.setChecked(bool(self.spec.get("roi")))
        self.ck_crop.setEnabled(bool(self.spec.get("roi")))
        f.addRow("", self.ck_crop)
        self.cb_scale = QtWidgets.QComboBox()
        for k in (1, 2, 3, 4):
            self.cb_scale.addItem(f"{k}× (pixels repeated)" if k > 1 else "1× (original "
                                  "pixels)", k)
        self.cb_scale.setCurrentIndex(max(0, self.cb_scale.findData(int(st.get("scale", 1)))))
        self.cb_scale.setToolTip("Bigger video for small crops; text and scale bar stay sharp")
        f.addRow("Size", self.cb_scale)
        self.lbl_size = QtWidgets.QLabel("")
        self.lbl_size.setObjectName("hint")
        f.addRow("", self.lbl_size)

        head("TIME STAMP")
        self.ck_stamp = QtWidgets.QCheckBox("Show")
        self.ck_stamp.setChecked(bool(st.get("stamp", True)))
        f.addRow("", self.ck_stamp)
        self.cb_unit = QtWidgets.QComboBox()
        for k, lab in UNITS:
            self.cb_unit.addItem(lab, k)
        self.cb_unit.setCurrentIndex(max(0, self.cb_unit.findData(st.get("unit", "auto"))))
        self.sp_dec = QtWidgets.QSpinBox()
        self.sp_dec.setRange(0, 3)
        self.sp_dec.setValue(int(st.get("decimals", 0)))
        self.sp_dec.setPrefix("decimals ")
        rr = QtWidgets.QHBoxLayout()
        rr.addWidget(self.cb_unit, 1)
        rr.addWidget(self.sp_dec)
        f.addRow("Unit", rr)
        self.ed_prefix = QtWidgets.QLineEdit(st.get("prefix", "t = "))
        self.ed_prefix.setPlaceholderText("text before the time, e.g. 't = ' or 'hpi '")
        f.addRow("Prefix", self.ed_prefix)
        self.ck_rel = QtWidgets.QCheckBox("Start at 0 with the first frame of the clip")
        self.ck_rel.setChecked(bool(st.get("relative", True)))
        f.addRow("", self.ck_rel)
        self.sp_off = QtWidgets.QDoubleSpinBox()
        self.sp_off.setRange(-1e6, 1e6)
        self.sp_off.setDecimals(2)
        self.cb_off_unit = QtWidgets.QComboBox()
        for k in ("s", "min", "h", "d"):
            self.cb_off_unit.addItem(k, k)
        self.sp_off.setValue(float(st.get("offset", 0)))
        self.cb_off_unit.setCurrentIndex(max(0, self.cb_off_unit.findData(st.get("offset_unit",
                                                                                 "h"))))
        self.sp_off.setToolTip("Added to every time, e.g. 24 h: the movie starts at 24 h p.i.")
        rr = QtWidgets.QHBoxLayout()
        rr.addWidget(self.sp_off, 1)
        rr.addWidget(self.cb_off_unit)
        f.addRow("Offset", rr)
        self.ck_override = QtWidgets.QCheckBox("Own interval")
        self.sp_int = QtWidgets.QDoubleSpinBox()
        self.sp_int.setRange(0.001, 1e6)
        self.sp_int.setDecimals(3)
        self.sp_int.setValue(float(st.get("interval", 1.0)))
        self.cb_int_unit = QtWidgets.QComboBox()
        for k in ("s", "min", "h"):
            self.cb_int_unit.addItem(k, k)
        self.cb_int_unit.setCurrentIndex(max(0, self.cb_int_unit.findData(
            st.get("interval_unit", "min"))))
        rr = QtWidgets.QHBoxLayout()
        rr.addWidget(self.ck_override)
        rr.addWidget(self.sp_int, 1)
        rr.addWidget(self.cb_int_unit)
        f.addRow("Interval", rr)
        self.lbl_times = QtWidgets.QLabel("")
        self.lbl_times.setObjectName("hint")
        self.lbl_times.setWordWrap(True)
        f.addRow("", self.lbl_times)
        if not self.times_s:
            self.ck_override.setChecked(True)
            self.ck_override.setEnabled(False)

        head("OVERLAYS")
        self.cb_corner = QtWidgets.QComboBox()
        for k, lab in CORNERS:
            self.cb_corner.addItem(lab, k)
        self.cb_corner.setCurrentIndex(max(0, self.cb_corner.findData(st.get("corner", "tl"))))
        f.addRow("Time stamp at", self.cb_corner)
        self.sp_font = QtWidgets.QDoubleSpinBox()
        self.sp_font.setRange(2, 20)
        self.sp_font.setDecimals(1)
        self.sp_font.setSuffix(" % of the height")
        self.sp_font.setValue(float(st.get("font_pct", 6)))
        self.cb_color = QtWidgets.QComboBox()
        for k, lab in COLORS:
            self.cb_color.addItem(lab, k)
        self.cb_color.setCurrentIndex(max(0, self.cb_color.findData(st.get("color", "white"))))
        rr = QtWidgets.QHBoxLayout()
        rr.addWidget(self.sp_font, 1)
        rr.addWidget(self.cb_color)
        f.addRow("Text size", rr)
        self.ck_sb = QtWidgets.QCheckBox("Scale bar")
        sb = self.spec.get("scalebar") or {}
        has_sb = bool(sb.get("um")) and self.info.calibrated
        self.ck_sb.setChecked(has_sb and bool(st.get("scalebar", True)))
        self.ck_sb.setEnabled(has_sb)
        self.ck_sb.setToolTip(f"{sb.get('um', 0):g} µm, colour and position as in the "
                              "Figure mode" if has_sb else "No scale bar set / image not "
                              "calibrated")
        self.ck_titles = QtWidgets.QCheckBox("Panel titles (row)")
        self.ck_titles.setChecked(bool(st.get("titles", True)))
        rr = QtWidgets.QHBoxLayout()
        rr.addWidget(self.ck_sb)
        rr.addWidget(self.ck_titles)
        f.addRow("", rr)
        self.ed_title = QtWidgets.QLineEdit("")
        self.ed_title.setPlaceholderText("optional, e.g. 'HeLa WT + drug A'")
        self.cb_tcorner = QtWidgets.QComboBox()
        for k, lab in CORNERS:
            self.cb_tcorner.addItem(lab, k)
        self.cb_tcorner.setCurrentIndex(max(0, self.cb_tcorner.findData(
            st.get("title_corner", "bl"))))
        rr = QtWidgets.QHBoxLayout()
        rr.addWidget(self.ed_title, 1)
        rr.addWidget(self.cb_tcorner)
        f.addRow("Title", rr)

        head("OUTPUT")
        self.cb_fmt = QtWidgets.QComboBox()
        for k, lab in FORMATS:
            self.cb_fmt.addItem(lab, k)
        self.cb_fmt.setCurrentIndex(max(0, self.cb_fmt.findData(st.get("fmt", "mp4"))))
        f.addRow("Format", self.cb_fmt)
        self.pbar = QtWidgets.QProgressBar()
        self.pbar.setVisible(False)
        f.addRow("", self.pbar)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(right)
        scroll.setMinimumWidth(430)
        rv = QtWidgets.QVBoxLayout()
        rv.addWidget(scroll, 1)
        bb = QtWidgets.QDialogButtonBox()
        self.b_save = bb.addButton("Save Clip…", QtWidgets.QDialogButtonBox.AcceptRole)
        self.b_close = bb.addButton(QtWidgets.QDialogButtonBox.Close)
        self.b_save.clicked.connect(lambda *_: self.save())
        self.b_close.clicked.connect(self.reject)
        rv.addWidget(bb)
        h.addLayout(rv)

        self._prev_timer = QtCore.QTimer(self, singleShot=True, interval=60)
        self._prev_timer.timeout.connect(self.update_preview)
        self._play_timer = QtCore.QTimer(self)
        self._play_timer.timeout.connect(self._next_frame)
        for w in (self.cb_content, self.ck_crop, self.cb_scale, self.ck_stamp, self.cb_unit,
                  self.sp_dec, self.ed_prefix, self.ck_rel, self.sp_off, self.cb_off_unit,
                  self.ck_override, self.sp_int, self.cb_int_unit, self.cb_corner, self.sp_font,
                  self.cb_color, self.ck_sb, self.ck_titles, self.ed_title, self.cb_tcorner):
            sig = (getattr(w, "currentIndexChanged", None) or getattr(w, "toggled", None) or
                   getattr(w, "valueChanged", None) or getattr(w, "textChanged", None))
            sig.connect(lambda *_: self._changed())
        self.sig_done.connect(self._done)
        self.sig_prog.connect(lambda a, b: (self.pbar.setRange(0, b), self.pbar.setValue(a)))
        self._axis_changed()

    # ---------- helpers
    def _panel_titles(self):
        sp = self.spec
        names = sp.get("names") or []
        return [n for n, s_ in zip(names, sp.get("single") or []) if s_]

    def axis(self):
        return self.cb_axis.currentData() or "t"

    def _axis_changed(self):
        n = self.info.n_t if self.axis() == "t" else self.info.n_z
        for s_ in (self.sp_from, self.sp_to):
            s_.blockSignals(True)
            s_.setRange(1, n)
        self.sp_from.setValue(1)
        self.sp_to.setValue(n)
        for s_ in (self.sp_from, self.sp_to):
            s_.blockSignals(False)
        is_t = self.axis() == "t"
        for w in (self.cb_unit, self.sp_off, self.cb_off_unit, self.ck_rel, self.ck_override,
                  self.sp_int, self.cb_int_unit, self.ed_prefix):
            w.setEnabled(is_t if w is not self.ck_override else (is_t and bool(self.times_s)))
        self._ranges_changed()

    def _ranges_changed(self):
        if self.sp_to.value() < self.sp_from.value():
            self.sp_to.setValue(self.sp_from.value())
        fr = self.frame_list()
        self.sl.blockSignals(True)
        self.sl.setRange(0, max(0, len(fr) - 1))
        self.sl.blockSignals(False)
        dur = len(fr) / max(self.sp_fps.value(), 0.01)
        self.lbl_dur.setText(f"{len(fr)} frames → {dur:.1f} s")
        if self.b_play.isChecked():
            self._play_timer.setInterval(int(1000 / max(self.sp_fps.value(), 0.1)))
        self._changed()

    def frame_list(self):
        lo, hi, st = self.sp_from.value() - 1, self.sp_to.value() - 1, self.sp_step.value()
        return list(range(lo, hi + 1, st))

    def options(self):
        mult = {"s": 1.0, "min": 60.0, "h": 3600.0, "d": 86400.0}
        return {"axis": self.axis(), "start": self.sp_from.value() - 1,
                "end": self.sp_to.value() - 1, "step": self.sp_step.value(),
                "fps": self.sp_fps.value(), "content": self.cb_content.currentData(),
                "crop": self.ck_crop.isChecked(), "scale": self.cb_scale.currentData(),
                "stamp": self.ck_stamp.isChecked(), "unit": self.cb_unit.currentData(),
                "decimals": self.sp_dec.value(), "prefix": self.ed_prefix.text(),
                "relative": self.ck_rel.isChecked(),
                "offset_s": self.sp_off.value() * mult[self.cb_off_unit.currentData()],
                "offset": self.sp_off.value(), "offset_unit": self.cb_off_unit.currentData(),
                "override": self.ck_override.isChecked(),
                "interval_s": self.sp_int.value() * mult[self.cb_int_unit.currentData()]
                if self.ck_override.isChecked() else None,
                "interval": self.sp_int.value(), "interval_unit": self.cb_int_unit.currentData(),
                "corner": self.cb_corner.currentData(), "font_pct": self.sp_font.value(),
                "color": self.cb_color.currentData(), "scalebar": self.ck_sb.isChecked(),
                "titles": self.ck_titles.isChecked(), "title": self.ed_title.text().strip(),
                "title_corner": self.cb_tcorner.currentData(),
                "fmt": self.cb_fmt.currentData()}

    def maker(self):
        return ClipMaker(self.reader, self.spec, self.info, self.times_s, self.options(),
                         self.win.cache)

    def _changed(self):
        ts = self.times_s
        if self.axis() == "z":
            self.lbl_times.setText("")
        elif ts and not self.ck_override.isChecked():
            fr = self.frame_list()
            iv = np.diff(ts)
            self.lbl_times.setText(f"Times from the file: {fmt_time(ts[-1], auto_unit(ts[-1]), 1)}"
                                   f" in total, interval ≈ "
                                   f"{fmt_time(float(np.median(iv)), auto_unit(float(np.median(iv)) * 3), 2)}"
                                   + (" (irregular)" if iv.size and iv.std() > 0.05 * max(
                                       iv.mean(), 1e-9) else "") + f"; {len(fr)} frames")
        elif not ts:
            self.lbl_times.setText("The file stores no times – enter the interval between "
                                   "time points.")
        else:
            self.lbl_times.setText("Own interval instead of the times in the file.")
        self._prev_timer.start()

    def update_preview(self):
        fr = self.frame_list()
        if not fr:
            return
        k = min(self.sl.value(), len(fr) - 1)
        i = fr[k]
        try:
            a = self.maker().render(i)
        except Exception as e:
            self.lbl_img.setText(f"Preview not possible: {e}")
            return
        h, w = a.shape[:2]
        img = QtGui.QImage(np.ascontiguousarray(a).data, w, h, 3 * w,
                           QtGui.QImage.Format_RGB888).copy()
        pm = QtGui.QPixmap.fromImage(img).scaled(self.lbl_img.size(), Qt.KeepAspectRatio,
                                                 Qt.FastTransformation if w < 400 else
                                                 Qt.SmoothTransformation)
        self.lbl_img.setPixmap(pm)
        lab = "time point" if self.axis() == "t" else "plane"
        self.lbl_frame.setText(f"{lab} {i + 1}  ({k + 1}/{len(fr)})")
        self.lbl_size.setText(f"Video: {w} × {h} px")
        self._last_preview = a

    def _play(self, on):
        self.b_play.setText("⏸" if on else "▶")
        if on:
            self._play_timer.start(int(1000 / max(self.sp_fps.value(), 0.1)))
        else:
            self._play_timer.stop()

    def _next_frame(self):
        n = self.sl.maximum()
        self.sl.setValue(0 if self.sl.value() >= n else self.sl.value() + 1)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._prev_timer.start()

    # ---------- save
    def default_path(self):
        o = self.options()
        ext = {"mp4": ".mp4", "gif": ".gif", "tif": ".tif", "png": ""}[o["fmt"]]
        out = self.win.out_path("exports") if getattr(self.win, "out_dir", None) \
            else self.path.parent
        base = safe_name(f"{self.path.stem}_clip" + (f"_s{self.p + 1}" if self.reader.n_series > 1
                                                      else ""), 120)
        return out / (base + ext)

    def save(self, path=None):
        if self._busy:
            self._cancel.set()
            return
        o = self.options()
        if path is None:
            if o["fmt"] == "png":
                d = QtWidgets.QFileDialog.getSaveFileName(
                    self, "PNG frames: folder name", str(self.default_path()), "Folder (*)")[0]
            else:
                flt = {"mp4": "MP4 video (*.mp4)", "gif": "GIF (*.gif)",
                       "tif": "TIFF (*.tif)"}[o["fmt"]]
                d = QtWidgets.QFileDialog.getSaveFileName(self, "Save clip",
                                                          str(self.default_path()), flt)[0]
            if not d:
                return
            path = d
        if hasattr(self.win, "clip_settings"):
            self.win.clip_settings(o)
        maker = self.maker()
        self._busy = True
        self._cancel.clear()
        self.b_save.setText("Cancel")
        self.pbar.setVisible(True)
        self.pbar.setRange(0, len(maker.frames()))
        fmt, fps = o["fmt"], o["fps"]

        def job():
            try:
                out = write_clip(maker, path, fmt, fps,
                                 progress=lambda a, b: self.sig_prog.emit(a, b),
                                 cancel=self._cancel)
                self.sig_done.emit(str(out) if out else "", "" if out else "cancelled")
            except Exception as e:
                traceback.print_exc()
                self.sig_done.emit("", str(e))
        if getattr(self.win, "_testing", False):
            job()
        else:
            threading.Thread(target=job, daemon=True, name="clip").start()

    def _done(self, out, err):
        self._busy = False
        self.b_save.setText("Save Clip…")
        self.pbar.setVisible(False)
        if not out:
            if err != "cancelled":
                self.win.status(f"Clip failed: {err}", "err", 0)
                if not getattr(self.win, "_testing", False):
                    QtWidgets.QMessageBox.warning(self, "Clip failed", err)
            return
        self.last_out = out
        self.win.status(f"Clip saved: {Path(out).name}", "ok", 0)

    def reject(self):
        self._cancel.set()
        self._play_timer.stop()
        super().reject()

