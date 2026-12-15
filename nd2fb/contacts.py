"""Contact sites between two channels - re-implementation of the usual Fiji
contact-site workflows for 2D single planes and 3D Z-stacks (two channels).

Processing of each channel (as in the macros):
  1. optional rolling-ball background subtraction  (ImageJ 'Subtract Background...',
     rolling ball, default 3x3 pre-smoothing, every plane separately),
  2. optional Gaussian blur  (ImageJ 'Gaussian Blur...' in 2D; 'Gaussian Blur 3D...'
     with z-sigma = sigma * pixel width / voxel depth for Z-stacks),
  3. ImageJ auto-threshold '<Method> dark' (2D) or '<Method> dark stack' (3D, histogram
     of the whole stack): 256-bin histogram, AutoThresholder algorithms (G. Landini),
     foreground = brighter than the threshold.
Contact sites = pixel-wise AND of the two masks.  Connected contact sites are labelled
8-connected in 2D (like 'Analyze Particles') and 26-connected in 3D (like the
'3D Objects Counter'); sites smaller than min_size pixels / voxels are not counted.

The algorithms are line-by-line ports of the ImageJ 1.54 sources (AutoThresholder,
ImageProcessor/IJ.setAutoThreshold, StackStatistics, TypeConverter, BackgroundSubtracter,
GaussianBlur) and were validated against ImageJ itself (identical thresholds and masks
on 8-, 16- and 32-bit test images).  Integer images are rounded after every step like
ImageJ stores 8/16-bit data.  Pure numpy / scipy, no Qt.
"""

import math

import numpy as np

IJ_METHODS = [("Otsu", "Otsu"), ("Triangle", "Triangle"), ("Li", "Li"), ("Moments", "Moments"),
              ("MaxEntropy", "MaxEntropy"), ("Yen", "Yen"), ("Huang", "Huang"),
              ("Default", "Default (IsoData)")]

_EPS = 2.220446049250313e-16
_INF = float("inf")
_DBL_MIN = 5e-324                       # Java Double.MIN_VALUE


# --------------------------------------------------------------------------
# Java arithmetic helpers (exact behaviour of the original code)
# --------------------------------------------------------------------------
def _div(a, b):
    try:
        return a / b
    except ZeroDivisionError:
        if a != a or a == 0:
            return float("nan")
        return math.copysign(_INF, a) * math.copysign(1.0, b)


def _int(x):
    """Java (int) cast of a double: truncation, NaN -> 0, saturating."""
    if x != x:
        return 0
    if x >= 2147483647:
        return 2147483647
    if x <= -2147483648:
        return -2147483648
    return int(x)


def _round(x):
    """Java Math.round(double)."""
    return int(math.floor(x + 0.5))


def _log(x):
    if x > 0:
        return math.log(x)
    return -_INF if x == 0 else float("nan")


def _sqrt(x):
    return math.sqrt(x) if x >= 0 else float("nan")


# --------------------------------------------------------------------------
# ImageJ AutoThresholder (256-bin histograms)
# --------------------------------------------------------------------------
def _bilevel(data):
    first = second = -1
    nz = 0
    for i, c in enumerate(data):
        if c > 0:
            nz += 1
            if nz > 2:
                return -1
            if first == -1:
                first = i
            else:
                second = i
    if nz == 1:
        return first - 1
    if nz == 2:
        return second - 1
    return -1


def _ij_isodata(data):
    data = list(data)
    n = len(data)
    maxv = n - 1
    data[0] = 0
    data[maxv] = 0
    lo = 0
    while data[lo] == 0 and lo < maxv:
        lo += 1
    hi = maxv
    while data[hi] == 0 and hi > 0:
        hi -= 1
    if lo >= hi:
        return n // 2
    moving = lo
    while True:
        s1 = s2 = s3 = s4 = 0.0
        for i in range(lo, moving + 1):
            s1 += float(i) * data[i]
            s2 += data[i]
        for i in range(moving + 1, hi + 1):
            s3 += float(i) * data[i]
            s4 += data[i]
        result = (_div(s1, s2) + _div(s3, s4)) / 2.0
        moving += 1
        if not ((moving + 1) <= result and moving < hi - 1):
            break
    return _round(result)


def _default(data):
    d2 = list(data)
    mode, maxc = 0, 0
    for i, c in enumerate(d2):
        if c > maxc:
            maxc, mode = c, i
    max2 = 0
    for i, c in enumerate(d2):
        if c > max2 and i != mode:
            max2 = c
    if maxc > max2 * 2 and max2 != 0:
        d2[mode] = int(max2 * 1.5)
    return _ij_isodata(d2)


def _huang(data):
    n = len(data)
    first = 0
    for ih in range(n):
        if data[ih] != 0:
            first = ih
            break
    last = n - 1
    for ih in range(n - 1, first - 1, -1):
        if data[ih] != 0:
            last = ih
            break
    term = _div(1.0, float(last - first))
    mu0 = [0.0] * n
    sp = cnt = 0
    for ih in range(first, n):
        sp += ih * data[ih]
        cnt += data[ih]
        mu0[ih] = sp / float(cnt)
    mu1 = [0.0] * n
    sp = cnt = 0
    for ih in range(last, 0, -1):
        sp += ih * data[ih]
        cnt += data[ih]
        mu1[ih - 1] = sp / float(cnt)
    nzb = [ih for ih in range(n) if data[ih] != 0]
    thr, min_ent = -1, 1.7976931348623157e308
    for it in range(n):
        ent = 0.0
        m0, m1 = mu0[it], mu1[it]
        for ih in nzb:
            mu_x = 1.0 / (1.0 + term * abs(ih - (m0 if ih <= it else m1)))
            if not (mu_x < 1e-06 or mu_x > 0.999999):
                ent += data[ih] * (-mu_x * math.log(mu_x) - (1.0 - mu_x) * math.log(1.0 - mu_x))
        if ent < min_ent:
            min_ent, thr = ent, it
    return thr


def _li(data):
    n = len(data)
    num = sum(data)
    mean = 0.0
    for ih in range(n):
        mean += ih * data[ih]
    mean /= num
    new = mean
    thr = 0
    for _ in range(10000):
        old = new
        thr = _int(old + 0.5)
        sb = nb = 0
        for ih in range(0, min(thr, n - 1) + 1):
            sb += ih * data[ih]
            nb += data[ih]
        mb = 0.0 if nb == 0 else sb / float(nb)
        so = no = 0
        for ih in range(max(thr + 1, 0), n):
            so += ih * data[ih]
            no += data[ih]
        mo = 0.0 if no == 0 else so / float(no)
        temp = _div(mb - mo, _log(mb) - _log(mo))
        new = float(_int(temp - 0.5)) if temp < -_EPS else float(_int(temp + 0.5))
        if not abs(new - old) > 0.5:
            break
    return thr


def _maxentropy(data):
    n = len(data)
    total = sum(data)
    norm = [d / total for d in data]
    p1, p2 = [0.0] * n, [0.0] * n
    p1[0] = norm[0]
    p2[0] = 1.0 - p1[0]
    for ih in range(1, n):
        p1[ih] = p1[ih - 1] + norm[ih]
        p2[ih] = 1.0 - p1[ih]
    first = 0
    for ih in range(n):
        if not abs(p1[ih]) < _EPS:
            first = ih
            break
    last = n - 1
    for ih in range(n - 1, first - 1, -1):
        if not abs(p2[ih]) < _EPS:
            last = ih
            break
    nzb = [ih for ih in range(n) if data[ih] != 0]
    thr, max_ent = -1, _DBL_MIN
    for it in range(first, last + 1):
        eb = eo = 0.0
        for ih in nzb:
            if ih <= it:
                q = _div(norm[ih], p1[it])
                eb -= q * _log(q)
            else:
                q = _div(norm[ih], p2[it])
                eo -= q * _log(q)
        tot = eb + eo
        if max_ent < tot:
            max_ent, thr = tot, it
    return thr


def _moments(data):
    n = len(data)
    total = 0.0
    for d in data:
        total += d
    histo = [d / total for d in data]
    m0, m1, m2, m3 = 1.0, 0.0, 0.0, 0.0
    for i in range(n):
        m1 += i * histo[i]
        m2 += i * i * histo[i]
        m3 += i * i * i * histo[i]
    cd = m0 * m2 - m1 * m1
    c0 = _div(-m2 * m2 + m1 * m3, cd)
    c1 = _div(m0 * -m3 + m2 * m1, cd)
    z0 = 0.5 * (-c1 - _sqrt(c1 * c1 - 4.0 * c0))
    z1 = 0.5 * (-c1 + _sqrt(c1 * c1 - 4.0 * c0))
    p0 = _div(z1 - m1, z1 - z0)
    s = 0.0
    for i in range(n):
        s += histo[i]
        if s > p0:
            return i
    return -1


def _otsu(data):
    n = len(data)
    num = sum(data)
    term = 1.0 / num
    histo = [term * d for d in data]
    cnh = [0.0] * n
    cnh[0] = histo[0]
    for ih in range(1, n):
        cnh[ih] = cnh[ih - 1] + histo[ih]
    mean = [0.0] * n
    for ih in range(1, n):
        mean[ih] = mean[ih - 1] + ih * histo[ih]
    total_mean = mean[n - 1]
    thr, max_bcv = 0, 0.0
    for ih in range(n):
        bcv = total_mean * cnh[ih] - mean[ih]
        bcv *= _div(bcv, cnh[ih] * (1.0 - cnh[ih]))
        if max_bcv < bcv:
            max_bcv, thr = bcv, ih
    return thr


def _triangle(data):
    data = list(data)
    n = len(data)
    lo = dmax = mx = lo2 = 0
    for i in range(n):
        if data[i] > 0:
            lo = i
            break
    if lo > 0:
        lo -= 1
    for i in range(n - 1, 0, -1):
        if data[i] > 0:
            lo2 = i
            break
    if lo2 < n - 1:
        lo2 += 1
    for i in range(n):
        if data[i] > dmax:
            mx, dmax = i, data[i]
    inverted = False
    if (mx - lo) < (lo2 - mx):
        inverted = True
        data.reverse()
        lo = n - 1 - lo2
        mx = n - 1 - mx
    if lo == mx:
        return lo
    nx, ny = float(data[mx]), float(lo - mx)
    d = math.sqrt(nx * nx + ny * ny)
    nx /= d
    ny /= d
    d = nx * lo + ny * data[lo]
    split, split_d = lo, 0.0
    for i in range(lo + 1, mx + 1):
        nd = nx * i + ny * data[i] - d
        if nd > split_d:
            split, split_d = i, nd
    split -= 1
    return n - 1 - split if inverted else split


def _yen(data):
    n = len(data)
    total = sum(data)
    norm = [d / total for d in data]
    p1 = [0.0] * n
    p1sq = [0.0] * n
    p2sq = [0.0] * n
    p1[0] = norm[0]
    for ih in range(1, n):
        p1[ih] = p1[ih - 1] + norm[ih]
    p1sq[0] = norm[0] * norm[0]
    for ih in range(1, n):
        p1sq[ih] = p1sq[ih - 1] + norm[ih] * norm[ih]
    for ih in range(n - 2, -1, -1):
        p2sq[ih] = p2sq[ih + 1] + norm[ih + 1] * norm[ih + 1]
    thr, max_crit = -1, _DBL_MIN
    for it in range(n):
        a = p1sq[it] * p2sq[it]
        b = p1[it] * (1.0 - p1[it])
        crit = -1.0 * (math.log(a) if a > 0.0 else 0.0) + 2 * (math.log(b) if b > 0.0 else 0.0)
        if crit > max_crit:
            max_crit, thr = crit, it
    return thr


_METHODS = {"Default": _default, "IJ_IsoData": _ij_isodata, "Huang": _huang, "Li": _li,
            "MaxEntropy": _maxentropy, "Moments": _moments, "Otsu": _otsu,
            "Triangle": _triangle, "Yen": _yen}


def auto_threshold_bin(hist, method):
    """ImageJ AutoThresholder.getThreshold(method, histogram) for a 256-bin histogram."""
    data = [int(x) for x in hist]
    t = _bilevel(data)
    if t >= 0:
        return t
    if sum(data) == 0:
        return 0
    t = _METHODS[method](data)
    return 0 if t == -1 else t


# --------------------------------------------------------------------------
# histograms and threshold levels exactly as ImageJ builds them
# --------------------------------------------------------------------------
def bit_depth(dtype):
    """ImageJ bit depth of a numpy dtype: 8 (uint8), 16 (other integers) or 32 (float)."""
    dt = np.dtype(dtype)
    if dt == np.uint8 or dt == np.bool_:
        return 8
    if np.issubdtype(dt, np.integer):
        return 16
    return 32


def ij_histogram(data, bits, stack):
    """256-bin histogram as used by setAutoThreshold('... dark') (2D: the image is converted
    to 8-bit with the display range = min..max) or setAutoThreshold('... dark stack')
    (StackStatistics).  Returns (hist, min, max)."""
    v = np.asarray(data)
    if bits == 8:
        idx = np.clip(v, 0, 255).astype(np.int64).ravel()
        return np.bincount(idx, minlength=256)[:256], 0.0, 255.0
    if bits == 16:
        # integer values: count every value once, then map the values to the 256 bins
        iv = v.ravel()
        if not np.issubdtype(iv.dtype, np.integer):
            iv = iv.astype(np.int64)
        lo, hi = int(iv.min()), int(iv.max())
        counts = np.bincount(iv - lo if lo < 0 else iv, minlength=1)
        vals = np.arange(len(counts), dtype=np.float64) + (lo if lo < 0 else 0)
        sel = counts > 0
        vals, counts = vals[sel], counts[sel]
        mn, mx = float(lo), float(hi)
        x = vals - mn
        if stack:                                   # StackStatistics.get16BitStatistics
            idx = np.trunc((1.0 / ((mx - mn + 1) / 256)) * x)
        else:                                       # TypeConverter.convertShortToByte
            idx = np.trunc(x * (256.0 / (mx - mn + 1)) + 0.5)
        idx = np.clip(idx, 0, 255).astype(np.int64)
        return np.bincount(idx, weights=counts, minlength=256)[:256].astype(np.int64), mn, mx
    mn, mx = float(v.min()), float(v.max())
    x = v.astype(np.float64).ravel() - mn
    if mx > mn:
        if stack:                                   # StackStatistics.doCalculations
            idx = np.trunc((256 / (mx - mn)) * x)
        else:                                       # FloatProcessor.create8BitImage
            idx = np.trunc(x * (255.0 / (mx - mn)) + 0.5)
    else:
        idx = np.zeros_like(x)
    idx = np.clip(idx, 0, 255).astype(np.int64)
    return np.bincount(idx, minlength=256)[:256], mn, mx


def ij_threshold(data, method="Otsu", bits=None, stack=None):
    """Lower threshold level of setAutoThreshold('<method> dark [stack]') followed by
    'Convert to Mask': foreground = data >= level.  Returns (level, info)."""
    data = np.asarray(data)
    if bits is None:
        bits = bit_depth(data.dtype)
    if stack is None:
        stack = data.ndim == 3
    hist, mn, mx = ij_histogram(data, bits, stack)
    info = {"min": mn, "max": mx, "bits": bits, "stack": bool(stack)}
    if data.size == 0 or (bits != 8 and not mx > mn):
        info["bin"] = None
        return _INF, info                    # constant image: no foreground
    t = auto_threshold_bin(hist, method)
    info["bin"] = int(t)
    lower = float(t + 1)
    if lower > 255:
        lower = 255.0
    if bits == 8:
        return lower, info
    lower = mn + (lower / 255.0) * (mx - mn)
    if bits == 16:
        return float(_round(lower)), info    # ShortProcessor.setThreshold rounds
    return float(np.float32(lower)), info    # FloatProcessor compares as float


def ij_mask(data, method="Otsu", bits=None, stack=None):
    level, info = ij_threshold(data, method, bits, stack)
    info["level"] = level
    return np.asarray(data) >= level, info


# --------------------------------------------------------------------------
# rolling ball background (ImageJ BackgroundSubtracter, 'rolling=r [stack]')
# --------------------------------------------------------------------------
def _ball(radius):
    if radius <= 10:
        shrink, trim = 1, 24
    elif radius <= 30:
        shrink, trim = 2, 24
    elif radius <= 100:
        shrink, trim = 4, 32
    else:
        shrink, trim = 8, 40
    sr = max(radius / shrink, 1.0)
    rsq = sr * sr
    xtrim = _int(trim * sr) // 100
    hw = _round(sr - xtrim)
    yy, xx = np.mgrid[-hw:hw + 1, -hw:hw + 1]
    temp = rsq - (xx * xx).astype(np.float64) - (yy * yy)
    ball = np.where(temp > 0, np.sqrt(np.maximum(temp, 0)), 0.0).astype(np.float32)
    return shrink, hw, ball


def _mean3x3(a):
    """BackgroundSubtracter.filter3x3(MEAN): 3-point means along rows, then columns."""
    third = np.float32(0.333333333)
    p = np.pad(a, ((0, 0), (1, 1)), mode="edge")
    a = ((p[:, :-2] + p[:, 1:-1]) + p[:, 2:]) * third
    p = np.pad(a, ((1, 1), (0, 0)), mode="edge")
    return ((p[:-2] + p[1:-1]) + p[2:]) * third


def _shrink(a, s):
    h, w = a.shape
    sh, sw = (h + s - 1) // s, (w + s - 1) // s
    p = np.full((sh * s, sw * s), np.inf, np.float32)
    p[:h, :w] = a
    return p.reshape(sh, s, sw, s).min(axis=(1, 3))


def _roll(a, hw, ball):
    """Rolls the ball under the surface = grey-scale opening with the ball (ball centres
    up to hw pixels outside the image, like ImageJ)."""
    from scipy import ndimage as ndi
    p = np.pad(a, hw, mode="constant", constant_values=np.inf)
    z = ndi.grey_erosion(p, structure=ball, mode="constant", cval=np.inf)
    bg = ndi.grey_dilation(z, structure=ball, mode="constant", cval=-np.inf)
    return bg[hw:hw + a.shape[0], hw:hw + a.shape[1]]


def _interp_arrays(length, small_len, s):
    i = np.arange(length)
    num = i - s // 2
    idx = np.where(num < 0, -((-num) // s), num // s)
    idx = np.minimum(idx, small_len - 2)
    dist = (i.astype(np.float32) + np.float32(0.5)) / np.float32(s) - \
        (idx.astype(np.float32) + np.float32(0.5))
    return idx, (np.float32(1) - dist).astype(np.float32)


def _enlarge(small, shape, s):
    h, w = shape
    sh, sw = small.shape
    xi, xw = _interp_arrays(w, sw, s)
    yi, yw = _interp_arrays(h, sh, s)
    lines = small[:, xi] * xw + small[:, xi + 1] * (np.float32(1) - xw)
    return lines[yi] * yw[:, None] + lines[yi + 1] * (np.float32(1) - yw)[:, None]


def rolling_ball_background(plane, radius, presmooth=True):
    """Background of one 2D plane (float32) - 'Subtract Background' with a rolling ball."""
    a = np.asarray(plane, np.float32)
    shrink, hw, ball = _ball(float(radius))
    bg = _mean3x3(a) if presmooth else a.copy()
    h, w = a.shape
    if shrink > 1 and (h + shrink - 1) // shrink >= 2 and (w + shrink - 1) // shrink >= 2:
        small = _roll(_shrink(bg, shrink), hw, ball)
        return _enlarge(small, (h, w), shrink).astype(np.float32)
    return _roll(bg, hw, ball).astype(np.float32)


def _store(a, bits):
    """Values as ImageJ stores them after a float operation on an 8/16-bit image."""
    if bits == 32:
        return a.astype(np.float32, copy=False)
    top = 255.0 if bits == 8 else 65535.0
    return np.floor(np.clip(a, 0, top) + np.float32(0.5)).astype(np.float32)


def subtract_background(plane, radius, bits):
    a = np.asarray(plane, np.float32)
    bg = rolling_ball_background(a, radius)
    if bits == 32:
        return a - bg
    top = np.float32(255 if bits == 8 else 65535)
    v = (a - bg) + np.float32(0.5)
    return np.floor(np.clip(v, 0, top)).astype(np.float32)


# --------------------------------------------------------------------------
# Gaussian blur (ImageJ GaussianBlur / GaussianBlur3D)
# --------------------------------------------------------------------------
def ij_gauss_kernel(sigma, accuracy, max_radius):
    """One side of ImageJ's normalized Gaussian kernel (with its smooth edge)."""
    kr = int(math.ceil(sigma * math.sqrt(-2 * math.log(accuracy)))) + 1
    if max_radius < 50:
        max_radius = 50
    if kr > max_radius:
        kr = max_radius
    k = [float(np.float32(math.exp(-0.5 * i * i / sigma / sigma))) for i in range(kr)]
    if max_radius > kr > 3:
        slope = 1.7976931348623157e308
        r = kr
        while r > kr // 2:
            r -= 1
            a = math.sqrt(k[r]) / (kr - r)
            if a < slope:
                slope = a
            else:
                break
        for r1 in range(r + 2, kr):
            k[r1] = float(np.float32((kr - r1) * (kr - r1) * slope * slope))
    if kr < max_radius:
        s = k[0]
        for i in range(1, kr):
            s += 2 * k[i]
    else:
        s = sigma * math.sqrt(2 * math.pi)
    kern = np.array([np.float32(x / s) for x in k], np.float32)
    rsum = 0.5 + 0.5 * k[0] / s
    ksum = []
    for x in k:
        rsum -= x / s
        ksum.append(np.float32(rsum))
    return kern, np.array(ksum, np.float32)


def _blur_axis(a, sigma, accuracy, axis):
    """GaussianBlur.convolveLine along one axis, with ImageJ's float32 summation order
    (out-of-image pixels = nearest edge pixel)."""
    a = np.asarray(a, np.float32)
    nd = a.ndim
    ax = axis % nd
    n = a.shape[ax]
    kern, ksum = ij_gauss_kernel(sigma, accuracy, n)
    kr = len(kern)

    def sl(lo, hi):
        idx = [slice(None)] * nd
        idx[ax] = slice(lo, hi)
        return tuple(idx)

    def along(v):
        shape = [1] * nd
        shape[ax] = len(v)
        return np.asarray(v, np.float32).reshape(shape)
    i = np.arange(n)
    first_part = min(kr, n)
    res = a * kern[0]
    # out-of-image weights x first / last pixel (only where they are not zero)
    m = min(kr, n)
    res[sl(0, m)] += along(ksum[:m]) * a[sl(0, 1)]
    use_l = ((i < first_part) & (i + kr > n)) | (i >= max(first_part, n - kr))
    if use_l.any():
        s0 = int(np.argmax(use_l))
        li = np.clip(n - i[s0:] - 1, 0, kr - 1)
        w = np.where(use_l[s0:], ksum[li], np.float32(0))
        res[sl(s0, n)] += along(w) * a[sl(n - 1, n)]
    for k in range(1, min(kr, n)):
        kk = kern[k]
        if k < n - k:                                   # both neighbours inside
            res[sl(k, n - k)] += kk * (a[sl(0, n - 2 * k)] + a[sl(2 * k, n)])
        m = min(k, n - k)
        if m > 0:                                       # only input[i+k]
            res[sl(0, m)] += kk * a[sl(k, k + m)]
        s0 = max(k, n - k)
        if s0 < n:                                      # only input[i-k]
            res[sl(s0, n)] += kk * a[sl(s0 - k, n - k)]
    return res


def gaussian_blur(data, sigma, bits, z_sigma=0.0):
    """'Gaussian Blur...' (2D) or 'Gaussian Blur 3D...' (x = y = sigma, z = z_sigma)."""
    acc = 0.002 if bits == 8 else 0.0002
    a = np.asarray(data, np.float32)
    if sigma > 0:
        a = _blur_axis(a, sigma, acc, a.ndim - 1)
        a = _blur_axis(a, sigma, acc, a.ndim - 2)
        a = _store(a, bits)
    if a.ndim == 3 and z_sigma > 0 and a.shape[0] > 1:
        a = _store(_blur_axis(a, z_sigma, acc, 0), bits)
    return a


# --------------------------------------------------------------------------
# the analysis
# --------------------------------------------------------------------------
def preprocess(img, rolling=0.0, sigma=0.0, z_sigma=0.0, bits=None, cancel=None):
    """Background subtraction and blur of one channel, (Y, X) or (Z, Y, X)."""
    img = np.asarray(img)
    if bits is None:
        bits = bit_depth(img.dtype)
    a = img.astype(np.float32)
    if rolling and rolling > 0:
        planes = a if a.ndim == 3 else a[None]
        out = np.empty_like(planes)

        def one(z):
            if cancel is not None and cancel.is_set():
                return
            out[z] = subtract_background(planes[z], rolling, bits)
        nz = planes.shape[0]
        if nz > 1:
            import os
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max(1, min(nz, os.cpu_count() or 1, 8))) as ex:
                list(ex.map(one, range(nz)))
        else:
            one(0)
        if cancel is not None and cancel.is_set():
            return None
        a = out if a.ndim == 3 else out[0]
    if sigma and sigma > 0:
        if a.ndim == 3 and a.shape[0] == 1:
            a = gaussian_blur(a[0], sigma, bits)[None]
        else:
            a = gaussian_blur(a, sigma, bits, z_sigma if a.ndim == 3 else 0.0)
    return a


def channel_mask(img, method="Otsu", rolling=0.0, sigma=0.0, z_sigma=0.0, cancel=None,
                 value=None):
    """Mask of one channel as in the macros. method 'Manual': foreground = processed image
    >= value. Returns (mask, info)."""
    img = np.asarray(img)
    bits = bit_depth(img.dtype)
    a = preprocess(img, rolling, sigma, z_sigma, bits, cancel)
    if a is None:
        return None, None
    if method == "Manual":
        level = float(value or 0)
        m = a >= level
        info = {"min": float(a.min()) if a.size else 0.0, "max": float(a.max()) if a.size else 0.0,
                "bits": bits, "stack": a.ndim == 3, "bin": None, "level": level,
                "method": "Manual"}
        return m, info
    m, info = ij_mask(a, method, bits, stack=a.ndim == 3)
    info["method"] = method
    return m, info


def label_sites(mask):
    """Connected contact sites: 8-connected (2D) / 26-connected (3D)."""
    from scipy import ndimage as ndi
    lab, n = ndi.label(mask, structure=np.ones((3,) * mask.ndim, bool))
    return lab, int(n)


def quantify(mask_a, mask_b, region=None, min_size=0, unit=1.0, lab_all=None):
    """Areas / volumes, contact sites and percentages inside region (bool or None).
    unit: µm² per pixel (2D) or µm³ per voxel (3D).  Returns (row, kept site mask)."""
    if region is not None:
        region = np.broadcast_to(region, mask_a.shape)
        ma, mb = mask_a & region, mask_b & region
    else:
        ma, mb = mask_a, mask_b
    ov = ma & mb
    lab, n = label_sites(ov)
    sizes = np.bincount(lab.ravel(), minlength=n + 1)[1:] if n else np.zeros(0, np.int64)
    keep = sizes >= max(int(min_size), 1)
    n_sites = int(keep.sum())
    contact = int(sizes[keep].sum())
    kept = np.concatenate([[False], keep])[lab] if n else np.zeros(ov.shape, bool)
    a_px, b_px, ov_px = int(ma.sum()), int(mb.sum()), int(ov.sum())
    d3 = mask_a.ndim == 3
    size_key = "volume_um3" if d3 else "area_um2"

    def pct(x, y):
        return 100.0 * x / y if y else float("nan")
    row = {f"A_{size_key}": a_px * unit, f"B_{size_key}": b_px * unit,
           f"contact_{size_key}": contact * unit,
           f"pct_A_in_contact": pct(contact, a_px), f"pct_B_in_contact": pct(contact, b_px),
           "n_contact_sites": n_sites,
           f"mean_site_{size_key}": contact * unit / n_sites if n_sites else float("nan"),
           f"overlap_{size_key}": ov_px * unit,
           "pct_A_overlap": pct(ov_px, a_px), "pct_B_overlap": pct(ov_px, b_px),
           "A_px": a_px, "B_px": b_px, "contact_px": contact, "overlap_px": ov_px}
    return row, kept


def analyze(img_a, img_b, method_a="Otsu", method_b="Otsu", rolling=0.0, sigma=0.0,
            voxel=(1.0, 1.0, 1.0), cancel=None, value_a=None, value_b=None):
    """Masks of both channels. img_*: (Y, X) or (Z, Y, X); voxel = (dz, dy, dx) in µm.
    Returns {"mask_a", "mask_b", "info_a", "info_b", "dims", "unit", "z_sigma"} or None
    when cancelled."""
    img_a, img_b = np.asarray(img_a), np.asarray(img_b)
    d3 = img_a.ndim == 3
    dz, dy, dx = (float(v) for v in voxel)
    z_sigma = sigma * dx / dz if (d3 and img_a.shape[0] > 1 and sigma and dz > 0) else 0.0
    ma, ia = channel_mask(img_a, method_a, rolling, sigma, z_sigma, cancel, value_a)
    if ma is None or (cancel is not None and cancel.is_set()):
        return None
    mb, ib = channel_mask(img_b, method_b, rolling, sigma, z_sigma, cancel, value_b)
    if mb is None:
        return None
    unit = dx * dy * (dz if d3 else 1.0)
    return {"mask_a": ma, "mask_b": mb, "info_a": ia, "info_b": ib, "dims": "3D" if d3 else "2D",
            "unit": unit, "z_sigma": z_sigma}


def settings_row(res, method_a, method_b, rolling, sigma, min_size):
    """Columns that document how a result was obtained."""
    ia, ib = res["info_a"], res["info_b"]

    def lvl(i):
        v = i.get("level")
        return float(v) if v is not None and np.isfinite(v) else float("nan")
    d3 = res["dims"] == "3D"
    return {"dims": res["dims"], "thr_A": lvl(ia), "thr_B": lvl(ib),
            "method_A": method_a, "method_B": method_b,
            "rolling_px": float(rolling or 0), "sigma_px": float(sigma or 0),
            **({"z_sigma_planes": round(float(res["z_sigma"]), 4)} if d3 else {}),
            ("min_size_vox" if d3 else "min_size_px"): int(min_size)}


def qc_stacks(mask_a, mask_b, kept):
    """(contacts, QC overlay) as uint8 0/255 like the macros: contacts = AND of the masks,
    overlay channels = mask A, mask B, contacts (+ counted sites if a size filter removed
    some).  Shapes (Z, Y, X) / (Z, C, Y, X)."""
    ov = mask_a & mask_b
    chans = [mask_a, mask_b, ov]
    if not np.array_equal(kept, ov):
        chans.append(kept)
    st = np.stack(chans, axis=-3 if mask_a.ndim == 3 else 0)
    if mask_a.ndim == 2:
        st = st[None]
        ov = ov[None]
    return ov.astype(np.uint8) * 255, st.astype(np.uint8) * 255


def save_qc(path, data, axes, vx=None, vz=None):
    import tifffile
    meta = {"axes": axes}
    if "C" in axes:
        meta["mode"] = "composite"
    kwargs = {}
    if vx:
        meta["unit"] = "micron"
        kwargs["resolution"] = (1.0 / vx, 1.0 / vx)
        if vz and "Z" in axes:
            meta["spacing"] = vz
    tifffile.imwrite(str(path), data, imagej=True, metadata=meta, **kwargs)
