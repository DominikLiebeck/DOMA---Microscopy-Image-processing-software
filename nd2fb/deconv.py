"""Deconvolution of fluorescence microscopy images (no GUI).

Methods (all standard and citable, see REFERENCES):
  * PSF: scalar Gibson-Lanni model (Gibson & Lanni 1991) - widefield, or confocal as
    excitation PSF x (emission PSF convolved with the pinhole); or a measured PSF (beads).
  * Richardson-Lucy (Richardson 1972; Lucy 1974) with a constant background in the image
    model:  f <- f * H^T( g / (H f + b) )
  * Richardson-Lucy with total-variation regularisation (Dey et al. 2006):
            f <- f * H^T( g / (H f + b) ) / (1 - lambda * div( grad f / |grad f| ))
Convolutions are computed with FFTs; borders are extended by mirroring (symmetric padding)
by the half-width of the PSF to avoid wrap-around artefacts. Large images are processed in
overlapping XY tiles (overlap = PSF half-width + 8 pixels)."""

import hashlib
import json
import os
import threading
from dataclasses import asdict, dataclass, field

import numpy as np
from scipy import fft as sfft
from scipy.special import j0

FFT_WORKERS = max(1, (os.cpu_count() or 2))
MAX_VOXELS = 32e6               # larger padded volumes are processed in XY tiles
MIN_TILE = 256
WF_Z_UM = 5.0                   # widefield PSF: computed for +- 5 µm defocus ...
WF_XY_PX = 64                   # ... and at most +- 64 pixels laterally
EPS = 1e-6

REFERENCES = {
    "richardson": "Richardson WH (1972) Bayesian-based iterative method of image restoration. "
                  "J Opt Soc Am 62(1):55–59.",
    "lucy": "Lucy LB (1974) An iterative technique for the rectification of observed "
            "distributions. Astron J 79:745–754.",
    "dey": "Dey N, Blanc-Féraud L, Zimmer C, Roux P, Kam Z, Olivo-Marin JC, Zerubia J "
           "(2006) Richardson–Lucy algorithm with total variation regularization for 3D "
           "confocal microscope deconvolution. Microsc Res Tech 69(4):260–266.",
    "gibson": "Gibson SF, Lanni F (1991) Experimental test of an analytical model of "
              "aberration in an oil-immersion objective lens used in three-dimensional light "
              "microscopy. J Opt Soc Am A 8(10):1601–1613.",
    "sage": "Sage D, Donati L, Soulez F, Fortun D, Schmit G, Seitz A, Guiet R, Vonesch C, "
            "Unser M (2017) DeconvolutionLab2: An open-source software for deconvolution "
            "microscopy. Methods 115:28–41.",
}

ALGORITHMS = [("rltv", "Richardson–Lucy + total variation (recommended)"),
              ("rl", "Richardson–Lucy")]
MODALITIES = [("widefield", "Widefield"), ("confocal", "Confocal (laser scanning)"),
              ("spinning", "Spinning-disk confocal")]


class Cancelled(Exception):
    pass


# --------------------------------------------------------------------------- parameters
@dataclass
class Optics:
    modality: str = "widefield"     # widefield | confocal | spinning
    na: float = 1.4
    ni: float = 1.515               # refractive index of the immersion medium
    ns: float = 1.33                # refractive index of the sample
    depth_um: float = 0.0           # depth of the imaged region below the coverslip
    pinhole_au: float = 1.0         # confocal pinhole diameter in Airy units (emission)

    @property
    def confocal(self):
        return self.modality in ("confocal", "spinning")


@dataclass
class Params:
    algorithm: str = "rltv"
    iterations: int = 30
    reg: float = 0.002              # lambda of RL-TV
    background: str = "auto"        # auto (block estimate) | manual | none
    bg_value: float = 0.0


@dataclass
class PSFSpec:
    """Everything that defines a PSF (also used as its identity / file name)."""
    kind: str = "gibson-lanni"      # gibson-lanni | measured
    emission_nm: float = 520.0
    excitation_nm: float = 488.0
    optics: dict = field(default_factory=dict)
    dxy: float = 0.1
    dz: float = 0.3
    shape: tuple = (1, 1, 1)
    file: str = ""

    def key(self):
        return hashlib.sha1(json.dumps(asdict(self), sort_keys=True, default=str)
                            .encode()).hexdigest()[:10]


# --------------------------------------------------------------------------- PSF model
def _gl_profile(r_um, z_um, wl_um, na, ni, ns, depth_um, n_rho=1201):
    """Gibson-Lanni intensity I(z, r) on a radial grid (scalar model, coverslip and
    immersion medium as designed):
        I(r, z) = | int_0^rho_max J0(k NA rho r) exp(i W(rho, z)) rho drho |^2
        W(rho, z) = k [ depth * sqrt(ns^2 - NA^2 rho^2) + z * sqrt(ni^2 - NA^2 rho^2) ]
    z = position of the focal plane (stage) relative to the coverslip-focus position."""
    k = 2 * np.pi / wl_um
    rho_max = min(1.0, ns / na, ni / na)
    rho = np.linspace(0.0, rho_max, n_rho)
    w = np.full(n_rho, rho[1] - rho[0])             # trapezoid weights
    w[0] = w[-1] = w[0] / 2
    cs = np.sqrt(np.maximum(ns ** 2 - (na * rho) ** 2, 0.0))
    ci = np.sqrt(np.maximum(ni ** 2 - (na * rho) ** 2, 0.0))
    bessel = j0(k * na * np.outer(r_um, rho)) * (rho * w)          # (Nr, Nrho)
    phase = np.exp(1j * k * (depth_um * cs[None, :] + np.asarray(z_um)[:, None] * ci[None, :]))
    amp = phase @ bessel.T                                          # (Nz, Nr)
    return (amp.real ** 2 + amp.imag ** 2).astype(np.float64)


def _focus_offset(wl_um, na, ni, ns, depth_um):
    """Stage position (relative to the coverslip focus) of the intensity maximum of a point
    at the given depth - the PSF is centred there, so the deconvolved image is not shifted
    against the raw data."""
    if depth_um <= 0:
        return 0.0
    z0 = -depth_um * ni / ns                                         # paraxial focus
    span = max(4 * wl_um, 0.15 * depth_um)
    zs = np.linspace(z0 - span, z0 + span, 801)
    on_axis = _gl_profile(np.array([0.0]), zs, wl_um, na, ni, ns, depth_um)[:, 0]
    zb = zs[int(np.argmax(on_axis))]
    zs = np.linspace(zb - span / 200, zb + span / 200, 201)
    on_axis = _gl_profile(np.array([0.0]), zs, wl_um, na, ni, ns, depth_um)[:, 0]
    return float(zs[int(np.argmax(on_axis))])


def gibson_lanni_psf(shape, dxy, dz, wl_um, na, ni, ns, depth_um):
    """Widefield intensity PSF (Z, Y, X), centred at the array centre, sum = 1.
    Sampled at the voxel centres; 2D data (Z = 1) gives the in-focus plane."""
    nz, ny, nx = shape
    cz, cy, cx = nz // 2, ny // 2, nx // 2
    zf = _focus_offset(wl_um, na, ni, ns, depth_um)
    zs = zf + (np.arange(nz) - cz) * dz
    rmax = np.hypot(max(cy, ny - 1 - cy), max(cx, nx - 1 - cx)) * dxy
    dr = dxy / 4
    r = np.arange(0, rmax + 2 * dr, dr)
    prof = _gl_profile(r, zs, wl_um, na, ni, ns, depth_um)          # (Nz, Nr)
    yy = (np.arange(ny) - cy) * dxy
    xx = (np.arange(nx) - cx) * dxy
    R = np.hypot(yy[:, None], xx[None, :]).ravel()
    psf = np.empty((nz, ny, nx), np.float64)
    for i in range(nz):
        psf[i] = np.interp(R, r, prof[i]).reshape(ny, nx)
    return psf / psf.sum()


def _disk(radius_px, size):
    """Anti-aliased disk (area weights from 8x8 sub-sampling), sum = 1."""
    c = size // 2
    sub = 8
    o = (np.arange(sub) + 0.5) / sub - 0.5
    yy = (np.arange(size) - c)[:, None, None, None] + o[None, None, :, None]
    xx = (np.arange(size) - c)[None, :, None, None] + o[None, None, None, :]
    inside = (yy ** 2 + xx ** 2) <= radius_px ** 2
    d = inside.mean(axis=(2, 3))
    if d.sum() == 0:
        d[c, c] = 1
    return d / d.sum()


def model_psf(shape, dxy, dz, optics, em_nm, ex_nm=None):
    """Theoretical PSF for the optics (widefield or confocal)."""
    o = optics
    em = em_nm / 1000.0
    h_em = gibson_lanni_psf(shape, dxy, dz, em, o.na, o.ni, o.ns, o.depth_um)
    if not o.confocal:
        return h_em.astype(np.float32)
    ex = (ex_nm or em_nm - 30) / 1000.0
    h_ex = gibson_lanni_psf(shape, dxy, dz, ex, o.na, o.ni, o.ns, o.depth_um)
    radius_px = o.pinhole_au * 0.61 * em / o.na / dxy               # 1 AU = 1.22 lambda/NA
    if radius_px > 0.3:
        size = min(2 * int(np.ceil(radius_px)) + 3, shape[1] | 1, shape[2] | 1)
        disk = _disk(radius_px, size)
        ny, nx = shape[1:]
        D = sfft.rfft2(np.fft.ifftshift(_embed2(disk, (ny, nx))), workers=FFT_WORKERS)
        h_em = sfft.irfft2(sfft.rfft2(np.fft.ifftshift(h_em, axes=(1, 2)), axes=(1, 2),
                                      workers=FFT_WORKERS) * D, s=(ny, nx), axes=(1, 2),
                           workers=FFT_WORKERS)
        h_em = np.fft.fftshift(np.maximum(h_em, 0), axes=(1, 2))
    psf = h_ex * h_em
    return (psf / psf.sum()).astype(np.float32)


def _embed2(a, shape):
    out = np.zeros(shape, a.dtype)
    cy, cx = shape[0] // 2, shape[1] // 2
    hy, hx = a.shape[0] // 2, a.shape[1] // 2
    out[cy - hy:cy - hy + a.shape[0], cx - hx:cx - hx + a.shape[1]] = a
    return out


def psf_halfsize(nz, dxy, dz, wl_um, optics):
    """(Rz, Rxy): half-size of the PSF in planes / pixels."""
    o = optics
    lam = wl_um
    if o.confocal:
        n = min(o.ni, o.ns)
        fwhm_z = 0.88 * lam / max(n - np.sqrt(max(n ** 2 - min(o.na, 0.999 * n) ** 2, 1e-9)),
                                  1e-3)
        rz = int(np.ceil(4 * fwhm_z / dz)) + 2
        rxy = int(np.ceil(4 * lam / o.na / dxy)) + 4
    else:
        rz = int(np.ceil(WF_Z_UM / dz))
        n = min(o.ni, o.ns)
        na = min(o.na, 0.95 * n)
        tan_t = na / np.sqrt(n ** 2 - na ** 2)
        rxy = int(np.ceil((min(rz, nz) * dz * tan_t + 2 * lam / o.na) / dxy))
    rz = max(0, min(rz, nz - 1))
    rxy = int(np.clip(rxy, 12, WF_XY_PX))
    return rz, rxy


def measured_psf(path, dxy, dz, nz_out):
    """PSF from an image of sub-resolution beads (Z, Y, X TIFF, one bead or an average):
    background (median of the border) subtracted, negative values set to 0, resampled to
    the voxel size of the data if the file is calibrated, peak moved to the centre,
    normalised to sum 1."""
    import tifffile
    from scipy import ndimage
    with tifffile.TiffFile(path) as t:
        a = np.asarray(t.asarray(), np.float64)
        vx = vz = None
        try:
            ij = t.imagej_metadata or {}
            res = t.pages[0].tags.get("XResolution")
            if res is not None:
                num, den = res.value
                vx = den / num if num else None
            vz = ij.get("spacing")
            ome = t.ome_metadata
            if ome:
                import re
                m = re.search(r'PhysicalSizeX="([\d.eE+-]+)"', ome)
                vx = float(m.group(1)) if m else vx
                m = re.search(r'PhysicalSizeZ="([\d.eE+-]+)"', ome)
                vz = float(m.group(1)) if m else vz
        except Exception:
            pass
    a = np.squeeze(a)
    if a.ndim == 2:
        a = a[None]
    if a.ndim != 3:
        raise ValueError(f"PSF file must be a Z-stack of one channel (got shape {a.shape})")
    border = np.concatenate([a[:, 0].ravel(), a[:, -1].ravel(), a[:, :, 0].ravel(),
                             a[:, :, -1].ravel()])
    a = np.maximum(a - np.median(border), 0)
    fxy = vx / dxy if (vx and vx > 0) else 1.0
    fz = vz / dz if (vz and vz > 0 and a.shape[0] > 1) else 1.0
    if abs(fxy - 1) > 0.02 or abs(fz - 1) > 0.02:       # resample to the voxel size of the data
        a = np.maximum(ndimage.zoom(a, (fz, fxy, fxy), order=1), 0)
    pk = np.unravel_index(int(np.argmax(ndimage.gaussian_filter(a, 1))), a.shape)
    shift = [s // 2 - p for s, p in zip(a.shape, pk)]
    a = np.roll(a, shift, axis=(0, 1, 2))
    # odd sizes with the peak in the centre; not larger than useful for the data
    rz = 0 if nz_out == 1 else min((a.shape[0] - 1) // 2, nz_out - 1)
    ry = min((a.shape[1] - 1) // 2, WF_XY_PX)
    rx = min((a.shape[2] - 1) // 2, WF_XY_PX)
    cz, cy, cx = (s // 2 for s in a.shape)
    a = a[cz - rz:cz + rz + 1, cy - ry:cy + ry + 1, cx - rx:cx + rx + 1]
    return (a / a.sum()).astype(np.float32)


# --------------------------------------------------------------------------- FFT helpers
def _otf(psf, shape):
    """OTF of a centred PSF for FFT convolution on an array of the given shape."""
    big = np.zeros(shape, np.float32)
    sl = []
    for n, s in zip(psf.shape, shape):
        if n > s:
            raise ValueError("PSF larger than the padded image")
        sl.append(slice(0, n))
    big[tuple(sl)] = psf
    big = np.roll(big, [-(n // 2) for n in psf.shape], axis=(0, 1, 2))
    return sfft.rfftn(big, workers=FFT_WORKERS)


def _conv(x, otf, shape):
    return sfft.irfftn(sfft.rfftn(x, workers=FFT_WORKERS) * otf, s=shape,
                       workers=FFT_WORKERS).astype(np.float32, copy=False)


def _tv_term(f, eps=1e-4):
    """div( grad f / |grad f| ) with forward differences and the matching backward
    divergence (Neumann boundary), computed in place to save time and memory."""
    nd = f.ndim
    dims = [a for a in range(nd) if f.shape[a] > 1]

    def sl(a, s):
        out = [slice(None)] * nd
        out[a] = s
        return tuple(out)
    norm = np.full(f.shape, eps * eps, np.float32)
    grads = []
    for a in dims:
        g = np.zeros_like(f)
        np.subtract(f[sl(a, slice(1, None))], f[sl(a, slice(None, -1))],
                    out=g[sl(a, slice(None, -1))])
        norm += g * g
        grads.append(g)
    np.sqrt(norm, out=norm)
    div = np.zeros_like(f)
    for a, g in zip(dims, grads):
        g /= norm
        div += g
        div[sl(a, slice(1, None))] -= g[sl(a, slice(None, -1))]
    return div


# --------------------------------------------------------------------------- algorithms
def deconvolve_block(g, psf, params, background, progress=None, cancel=None):
    """Deconvolves one (Z, Y, X) block. psf: centred, sum 1, odd sizes, smaller than g + pad.
    Returns float32 of g's shape."""
    rz, ry, rx = (s // 2 for s in psf.shape)
    pads = []
    for n, r in zip(g.shape, (rz, ry, rx)):
        full = sfft.next_fast_len(n + 2 * r, real=True) if n > 1 or r > 0 else n
        before = r
        pads.append((before, full - n - before))
    gp = np.pad(g.astype(np.float32, copy=False), pads, mode="symmetric")
    shape = gp.shape
    otf = _otf(psf, shape)
    b = np.float32(background)
    otf_c = np.conj(otf)
    f = np.maximum(gp - b, EPS).astype(np.float32)
    lam = float(params.reg) if params.algorithm == "rltv" else 0.0
    n_it = max(1, int(params.iterations))
    for it in range(n_it):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        est = _conv(f, otf, shape)
        est += b
        np.maximum(est, EPS, out=est)
        np.divide(gp, est, out=est)                 # est now holds the ratio g / (Hf + b)
        corr = _conv(est, otf_c, shape)
        del est
        if lam > 0:
            denom = _tv_term(f)
            denom *= -lam
            denom += 1.0
            np.maximum(denom, 0.1, out=denom)       # never reached for lambda < 0.15
            corr /= denom
            del denom
        f *= corr
        np.maximum(f, 0, out=f)
        if progress:
            progress((it + 1) / n_it)
    sl =tuple(slice(p[0], p[0] + n) for p, n in zip(pads, g.shape))
    return np.ascontiguousarray(f[sl])


BG_BLOCK = 8
BG_PERCENTILE = 5


def estimate_background(g, params):
    """Constant background of a raw stack. auto: 5th percentile of the mean intensities of
    8 x 8-pixel blocks (up to 16 planes); averaging removes the noise bias of a plain low
    percentile of single pixels."""
    if params.background == "none":
        return 0.0
    if params.background == "manual":
        return float(params.bg_value)
    nz, ny, nx = g.shape
    b = BG_BLOCK
    hy, hx = (ny // b) * b, (nx // b) * b
    if hy == 0 or hx == 0:
        return float(np.percentile(g, BG_PERCENTILE))
    zs = np.unique(np.linspace(0, nz - 1, min(nz, 16)).round().astype(int))
    blocks = g[zs, :hy, :hx].astype(np.float32).reshape(len(zs), hy // b, b, hx // b, b)
    return float(np.percentile(blocks.mean(axis=(2, 4)), BG_PERCENTILE))


def deconvolve(g, psf, params, background, progress=None, cancel=None):
    """Deconvolves a (Z, Y, X) stack; large stacks in overlapping XY tiles."""
    nz, ny, nx = g.shape
    rz, ry, rx = (s // 2 for s in psf.shape)
    vox = (nz + 2 * rz) * (ny + 2 * ry) * (nx + 2 * rx)
    if vox <= MAX_VOXELS:
        return deconvolve_block(g, psf, params, background, progress, cancel), 1
    r = max(ry, rx)
    ov = r + 8                      # overlap between tiles: PSF half-width + 8 px
    nzp = sfft.next_fast_len(nz + 2 * rz, real=True) if nz > 1 else 1
    side = int(np.sqrt(MAX_VOXELS / nzp)) - 2 * ov - 2 * r
    side = max(MIN_TILE, side)
    ys = list(range(0, ny, side))
    xs = list(range(0, nx, side))
    out = np.empty(g.shape, np.float32)
    n_t = len(ys) * len(xs)
    k = 0
    for y0 in ys:
        for x0 in xs:
            y1, x1 = min(ny, y0 + side), min(nx, x0 + side)
            a0, a1 = max(0, y0 - ov), min(ny, y1 + ov)
            b0, b1 = max(0, x0 - ov), min(nx, x1 + ov)

            def prog(fr, k=k):
                if progress:
                    progress((k + fr) / n_t)
            res = deconvolve_block(g[:, a0:a1, b0:b1], psf, params, background, prog, cancel)
            out[:, y0:y1, x0:x1] = res[:, y0 - a0:y0 - a0 + (y1 - y0), x0 - b0:x0 - b0 + (x1 - x0)]
            k += 1
    return out, n_t


# --------------------------------------------------------------------------- helpers
def fwhm_of_psf(psf, dxy, dz):
    """(lateral FWHM, axial FWHM) in µm of a centred PSF (for display / validation)."""
    cz, cy, cx = (s // 2 for s in psf.shape)

    def fwhm(line, step):
        line = np.asarray(line, np.float64)
        m = line.max()
        if m <= 0:
            return float("nan")
        i = int(np.argmax(line))
        half = m / 2
        lft = i
        while lft > 0 and line[lft] > half:
            lft -= 1
        rgt = i
        while rgt < len(line) - 1 and line[rgt] > half:
            rgt += 1
        if line[lft] > half or line[rgt] > half:
            return float("nan")
        xl = lft + (half - line[lft]) / (line[lft + 1] - line[lft])
        xr = rgt - 1 + (line[rgt - 1] - half) / (line[rgt - 1] - line[rgt])
        return float((xr - xl) * step)
    lat = fwhm(psf[cz, cy, :], dxy)
    ax = fwhm(psf[:, cy, cx], dz) if psf.shape[0] > 2 else float("nan")
    return lat, ax


DEFAULT_EMISSION = [(("dapi", "hoechst", "405", "bfp"), 461, 405),
                    (("gfp", "fitc", "488", "alexa 488", "af488", "fam", "cy2", "egfp"), 520, 488),
                    (("yfp", "venus", "514"), 535, 514),
                    (("rfp", "mcherry", "tritc", "561", "568", "cy3", "594", "tomato",
                      "texas"), 600, 561),
                    (("cy5", "640", "647", "far red", "farred", "633"), 670, 640),
                    (("cy7", "750", "730"), 780, 730)]


def guess_wavelengths(name):
    """(emission, excitation) in nm from a channel name, or None."""
    n = str(name).lower()
    for keys, em, ex in DEFAULT_EMISSION:
        if any(k in n for k in keys):
            return em, ex
    return None


def methods_text(params, optics, channels, dxy, dz, version):
    """A methods paragraph for a publication (English)."""
    alg = {"rl": f"the Richardson–Lucy algorithm [1,2] ({params.iterations} iterations)",
           "rltv": f"the Richardson–Lucy algorithm [1,2] with total-variation "
                   f"regularization [3] (λ = {params.reg:g}, {params.iterations} "
                   f"iterations)"}[params.algorithm]
    mod = dict(MODALITIES)[optics.modality].lower()
    measured = [c for c in channels if c.get("psf_file")]
    theo = [c for c in channels if not c.get("psf_file")]
    s = (f"Image stacks were deconvolved in DOMA {version} with {alg}. ")
    if theo:
        lam = ", ".join(f"{c['emission_nm']:g} nm" + (f" (excitation {c['excitation_nm']:g} nm)"
                                                       if optics.confocal else "")
                        for c in theo)
        s += (f"Theoretical point spread functions were computed for each channel with the "
              f"scalar Gibson–Lanni model [4] for {mod} imaging (NA {optics.na:g}, "
              f"immersion refractive index {optics.ni:g}, sample refractive index "
              f"{optics.ns:g}, imaging depth {optics.depth_um:g} µm"
              + (f", pinhole {optics.pinhole_au:g} Airy units; confocal PSF = excitation PSF "
                 f"× emission PSF convolved with the pinhole" if optics.confocal else "")
              + f"; emission wavelengths {lam}), sampled at the voxel size of the data "
              f"({dxy:.3g} × {dxy:.3g} × {dz:.3g} µm). ")
    if measured:
        s += ("Measured point spread functions (images of sub-resolution beads, background "
              "subtracted, normalized to unit sum) were used for "
              + ", ".join(c["name"] for c in measured) + ". ")
    bg = {"auto": "estimated for each stack as the 5th percentile of the mean intensities "
                  "of 8 × 8-pixel blocks",
          "manual": f"fixed at {params.bg_value:g}",
          "none": "set to zero"}[params.background]
    s += (f"A constant background ({bg}) was included in the image model, and the "
          f"background-subtracted image was used as the initial estimate. ")
    s += ("Image borders were extended by symmetric mirroring by the PSF half-width to avoid "
          "wrap-around artefacts; convolutions were computed with fast Fourier transforms.")
    refs = [REFERENCES["richardson"], REFERENCES["lucy"], REFERENCES["dey"],
            REFERENCES["gibson"]]
    return s, refs


# --------------------------------------------------------------------------- batch job
DECON_TAG = "DOMA deconvolution"


def is_deconvolved(path):
    """True for files written by DOMA's deconvolution (never deconvolve twice)."""
    if not str(path).lower().endswith((".tif", ".tiff")):
        return False
    try:
        import tifffile
        with tifffile.TiffFile(str(path)) as t:
            return DECON_TAG in (t.ome_metadata or "")[:4000]
    except Exception:
        return False


def channel_settings(optics_meta, names, table, use_meta):
    """Emission / excitation per channel: from the file metadata (if use_meta and known),
    else from the dialog table [{"on", "em", "ex", "psf_file"}]."""
    out = []
    meta_ch = (optics_meta or {}).get("channels") or []
    for c, nm in enumerate(names):
        row = dict(table[c]) if c < len(table) else {"on": False, "em": 520, "ex": 488}
        src = "dialog"
        if use_meta and c < len(meta_ch):
            em, ex = meta_ch[c].get("em"), meta_ch[c].get("ex")
            if em:
                row["em"], src = em, "file metadata"
            if ex:
                row["ex"] = ex
        row["name"], row["src"] = nm, src
        out.append(row)
    return out


def effective_optics(base, meta, use_meta):
    """Optics of one image: dialog values, replaced by the file's own NA / immersion index /
    modality where known (if use_meta)."""
    o = Optics(**asdict(base))
    if use_meta and meta:
        if meta.get("na"):
            o.na = float(meta["na"])
        if meta.get("ni"):
            o.ni = float(meta["ni"])
        if meta.get("modality"):
            o.modality = meta["modality"]
        if meta.get("pinhole_au"):
            o.pinhole_au = float(meta["pinhole_au"])
    return o


class DeconJob:
    """Deconvolves a list of images in a background thread (no Qt).
    items: [(path, series, out_path)]; table: per channel {"on", "em", "ex", "psf_file"}."""

    def __init__(self, items, optics, params, table, use_meta, out_dir, version,
                 progress=None, log=None):
        self.items, self.optics, self.params = items, optics, params
        self.table, self.use_meta, self.out_dir, self.version = table, use_meta, out_dir, version
        self.progress = progress or (lambda frac, text: None)
        self.log = log or (lambda text: None)
        self.cancel = threading.Event()
        self.results, self.errors, self.psf_files = [], [], {}
        self._psf_cache = {}

    def _psf(self, spec, optics):
        key = spec.key()
        if key not in self._psf_cache:
            if spec.kind == "measured":
                psf = measured_psf(spec.file, spec.dxy, spec.dz, spec.shape[0])
            else:
                psf = model_psf(spec.shape, spec.dxy, spec.dz, optics, spec.emission_nm,
                                spec.excitation_nm)
            self._psf_cache[key] = psf
            self.psf_files[key] = self._save_psf(psf, spec, key)
        return self._psf_cache[key], key

    def _save_psf(self, psf, spec, key):
        import tifffile
        from pathlib import Path
        d = Path(self.out_dir) / "PSF"
        d.mkdir(parents=True, exist_ok=True)
        name = (f"PSF_{spec.kind}_{spec.emission_nm:g}nm_{key}.ome.tif" if spec.kind != "measured"
                else f"PSF_measured_{Path(spec.file).stem}_{key}.ome.tif")
        f = d / name
        desc = json.dumps(asdict(spec), default=str)
        tifffile.imwrite(str(f), psf.astype(np.float32), ome=True,
                         metadata={"axes": "ZYX", "PhysicalSizeX": spec.dxy,
                                   "PhysicalSizeY": spec.dxy, "PhysicalSizeZ": spec.dz,
                                   "Description": f"{DECON_TAG} PSF {desc}"})
        return str(f)

    def run(self, open_reader):
        """open_reader(path) -> reader (separate from the viewer's readers)."""
        import time
        from pathlib import Path
        n = len(self.items)
        for k, (path, p, out_path) in enumerate(self.items):
            if self.cancel.is_set():
                break
            name = Path(path).name
            t0 = time.time()
            r = None
            tmp_mm = out = None
            try:
                r = open_reader(path)
                info = r.series(p)
                meta = r.optics(p)
                if info.n_ch != len(self.table):
                    raise ValueError(f"{info.n_ch} channels (the settings are for "
                                     f"{len(self.table)})")
                optics = effective_optics(self.optics, meta, self.use_meta)
                chans = channel_settings(meta, info.names, self.table, self.use_meta)
                theo = any(ch["on"] and not ch.get("psf_file") for ch in chans)
                if theo and not info.calibrated:
                    raise ValueError("no pixel size stored – a theoretical PSF needs it")
                if theo and info.n_z > 1 and not info.vz:
                    raise ValueError("Z step not stored – a theoretical PSF needs it")
                dxy, dz = info.px_um, info.z_um
                raw = np.empty((info.n_z, info.n_ch, info.h, info.w), info.dtype)
                for z in range(info.n_z):
                    raw[z] = r.get_plane(p, z)
                    if self.cancel.is_set():
                        raise Cancelled()
                if raw.size * 4 > 1.5e9:            # large: keep the result on disk
                    Path(self.out_dir).mkdir(parents=True, exist_ok=True)
                    tmp_mm = Path(self.out_dir) / f".decon_tmp_{os.getpid()}.npy"
                    out = np.lib.format.open_memmap(str(tmp_mm), "w+", np.float32, raw.shape)
                else:
                    out = np.empty(raw.shape, np.float32)
                rec = {"file": str(path), "series": p + 1, "output": str(out_path),
                       "optics": asdict(optics), "voxel_um": [dz, dxy, dxy],
                       "shape_zyx": [info.n_z, info.h, info.w], "channels": []}
                n_on = max(1, sum(1 for ch in chans if ch["on"]))
                done = 0
                for c, ch in enumerate(chans):
                    g = raw[:, c]
                    if not ch["on"]:
                        out[:, c] = g
                        rec["channels"].append({"name": ch["name"], "deconvolved": False})
                        continue
                    wl = ch["em"] / 1000.0
                    rz, rxy = psf_halfsize(info.n_z, dxy, dz, wl, optics)
                    shape = (2 * rz + 1, 2 * rxy + 1, 2 * rxy + 1)
                    spec = PSFSpec("measured" if ch.get("psf_file") else "gibson-lanni",
                                   float(ch["em"]), float(ch.get("ex") or ch["em"] - 30),
                                   asdict(optics), float(dxy), float(dz), shape,
                                   ch.get("psf_file") or "")
                    psf, key = self._psf(spec, optics)
                    bg = estimate_background(g, self.params)
                    lat, axl = fwhm_of_psf(psf, dxy, dz)

                    def prog(fr, k=k, done=done, nm=ch["name"]):
                        self.progress((k + (done + fr) / n_on) / n, f"{name}  ·  {nm}")
                    res, tiles = deconvolve(g.astype(np.float32), psf, self.params, bg, prog,
                                            self.cancel)
                    out[:, c] = res
                    done += 1
                    rec["channels"].append({
                        "name": ch["name"], "deconvolved": True, "emission_nm": ch["em"],
                        "excitation_nm": ch.get("ex"), "wavelength_source": ch["src"],
                        "psf": "measured: " + ch["psf_file"] if ch.get("psf_file") else
                        "Gibson-Lanni model", "psf_file": self.psf_files[key],
                        "psf_fwhm_um": [round(lat, 4), round(axl, 4)],
                        "psf_shape_zyx": list(psf.shape), "background": round(bg, 3),
                        "tiles": tiles,
                        "flux_ratio": round(float(res.sum() / max(np.maximum(g - bg, 0).sum(),
                                                                   1e-9)), 4)})
                self._write(out, out_path, info, rec, optics)
                rec["seconds"] = round(time.time() - t0, 1)
                self.results.append(rec)
                self.log(f"{name}: done ({rec['seconds']} s)")
            except Cancelled:
                break
            except Exception as e:
                import traceback
                traceback.print_exc()
                self.errors.append(f"{name} (series {p + 1}): {e}")
            finally:
                if tmp_mm is not None:          # free and delete the temporary result file
                    out = None
                    from .sysutil import collect_garbage
                    collect_garbage()       # never gc.collect() in this worker thread
                    try:
                        os.remove(tmp_mm)
                    except OSError:
                        pass
                if r is not None:
                    try:
                        r.close()
                    except Exception:
                        pass
        self.progress(1.0, "")
        return self.results

    def _write(self, out, out_path, info, rec, optics):
        import tifffile
        from pathlib import Path
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        ch_meta = {"Name": [c["name"] for c in rec["channels"]]}
        em = [c.get("emission_nm") for c in rec["channels"]]
        if all(em):
            ch_meta["EmissionWavelength"] = [float(x) for x in em]
        desc = json.dumps({"tool": DECON_TAG, "version": self.version,
                           "params": asdict(self.params), "source": rec["file"],
                           "series": rec["series"], "optics": asdict(optics),
                           "channels": rec["channels"]}, default=str)
        md = {"axes": "ZCYX", "Channel": ch_meta, "Description": f"{DECON_TAG} {desc}",
              "Name": Path(out_path).name}
        if info.calibrated:
            md.update({"PhysicalSizeX": info.vx, "PhysicalSizeY": info.vy,
                       "PhysicalSizeXUnit": "µm", "PhysicalSizeYUnit": "µm"})
        if info.vz:
            md.update({"PhysicalSizeZ": info.vz, "PhysicalSizeZUnit": "µm"})
        tmp = str(out_path) + ".part"
        tifffile.imwrite(tmp, out, ome=True, metadata=md, photometric="minisblack")
        os.replace(tmp, out_path)

    def report(self, path_txt):
        """Writes the run report (text + JSON next to it) and returns the methods text."""
        import platform
        import scipy
        from datetime import datetime
        from pathlib import Path
        recs = self.results
        first = recs[0] if recs else None
        chans = []
        if first:
            for ch in first["channels"]:
                if ch.get("deconvolved"):
                    chans.append({"name": ch["name"], "emission_nm": ch["emission_nm"],
                                  "excitation_nm": ch.get("excitation_nm") or 0,
                                  "psf_file": ch["psf"].startswith("measured")})
        optics = Optics(**first["optics"]) if first else self.optics
        dz, dxy = (first["voxel_um"][0], first["voxel_um"][1]) if first else (0, 0)
        text, refs = methods_text(self.params, optics, chans, dxy, dz, self.version)
        if any(c.get("tiles", 1) > 1 for rec in recs for c in rec["channels"]):
            text += (" Large stacks were processed in overlapping XY tiles (overlap: PSF "
                     "half-width + 8 pixels).")
        lines = [f"{DECON_TAG} – report", "=" * 60,
                 f"Date: {datetime.now():%Y-%m-%d %H:%M}",
                 f"Software: DOMA {self.version}, Python {platform.python_version()}, "
                 f"NumPy {np.__version__}, SciPy {scipy.__version__}",
                 f"Algorithm: {dict(ALGORITHMS)[self.params.algorithm]}, "
                 f"{self.params.iterations} iterations"
                 + (f", lambda (TV) = {self.params.reg:g}" if self.params.algorithm == "rltv"
                    else ""),
                 f"Background: {self.params.background}"
                 + (f" ({self.params.bg_value:g})" if self.params.background == "manual" else ""),
                 f"File metadata used where available: {'yes' if self.use_meta else 'no'}",
                 "", "Methods (for a publication)", "-" * 60, text, "", "References"]
        lines += [f"[{i + 1}] {r}" for i, r in enumerate(refs)]
        lines += ["", "Images", "-" * 60]
        for rec in recs:
            o = rec["optics"]
            lines.append(f"{rec['file']}  (series {rec['series']})")
            lines.append(f"  -> {rec['output']}")
            lines.append(f"  {o['modality']}, NA {o['na']:g}, immersion n {o['ni']:g}, sample n "
                         f"{o['ns']:g}, depth {o['depth_um']:g} µm"
                         + (f", pinhole {o['pinhole_au']:g} AU" if o['modality'] != 'widefield'
                            else "")
                         + f"; voxel {rec['voxel_um'][1]:.4g} x {rec['voxel_um'][1]:.4g} x "
                         f"{rec['voxel_um'][0]:.4g} µm; {rec['seconds']} s")
            for ch in rec["channels"]:
                if not ch.get("deconvolved"):
                    lines.append(f"    {ch['name']}: not deconvolved (copied unchanged)")
                    continue
                lines.append(
                    f"    {ch['name']}: em {ch['emission_nm']:g} nm"
                    + (f", ex {ch['excitation_nm']:g} nm" if ch.get('excitation_nm') else "")
                    + f" ({ch['wavelength_source']}); PSF {ch['psf']}, FWHM lateral "
                    f"{ch['psf_fwhm_um'][0] * 1000:.0f} nm / axial "
                    f"{ch['psf_fwhm_um'][1] * 1000:.0f} nm, size {ch['psf_shape_zyx'][0]} x "
                    f"{ch['psf_shape_zyx'][1]} x {ch['psf_shape_zyx'][2]} voxels, file "
                    f"{Path(ch['psf_file']).name}; "
                    f"background {ch['background']:g}; tiles {ch['tiles']}; flux ratio "
                    f"{ch['flux_ratio']:g}")
        if self.errors:
            lines += ["", "Not processed", "-" * 60] + self.errors
        Path(path_txt).write_text("\n".join(lines) + "\n", encoding="utf-8")
        Path(path_txt).with_suffix(".json").write_text(json.dumps(
            {"version": self.version, "params": asdict(self.params),
             "use_file_metadata": self.use_meta, "methods": text, "references": refs,
             "images": recs, "errors": self.errors}, indent=1, default=str), encoding="utf-8")
        return text, refs
