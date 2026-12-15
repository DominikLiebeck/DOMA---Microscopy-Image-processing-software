"""Image analysis: thresholds, masks, ROIs, colocalization, intensity measurements,
object counting and line profiles. Pure numpy / scipy, no Qt - works on 2D images
(Y, X) and, where it makes sense, on Z-stacks (Z, Y, X)."""

import numpy as np

THRESHOLD_METHODS = [("otsu", "Otsu"), ("triangle", "Triangle"), ("li", "Li"),
                     ("mean", "Mean"), ("percentile", "Percentile"), ("manual", "Manual")]
SOURCES = [("plane", "Current Z plane"), ("mip", "Max projection"),
           ("sum", "Sum projection"), ("avg", "Average projection"),
           ("stack", "Whole Z-stack (3D)")]
REGIONS = [("image", "Whole image"), ("rois", "Inside ROIs (together)"),
           ("each_roi", "Each ROI separately"), ("mask", "Inside mask"),
           ("rois_mask", "ROIs ∩ mask")]


# --------------------------------------------------------------------------
# thresholds
# --------------------------------------------------------------------------
def _sample(values, n=2_000_000, seed=0):
    v = np.asarray(values).ravel()
    if v.size > n:
        v = np.random.default_rng(seed).choice(v, n, replace=False)
    return v.astype(np.float64, copy=False)


def _hist(v, bins=1024):
    lo, hi = float(v.min()), float(v.max())
    if hi <= lo:
        hi = lo + 1.0
    h, edges = np.histogram(v, bins=bins, range=(lo, hi))
    centers = (edges[:-1] + edges[1:]) / 2
    return h.astype(np.float64), centers


def otsu(v):
    h, c = _hist(v)
    w0 = np.cumsum(h)
    w1 = w0[-1] - w0
    m = np.cumsum(h * c)
    mu0 = m / np.maximum(w0, 1e-12)
    mu1 = (m[-1] - m) / np.maximum(w1, 1e-12)
    between = w0 * w1 * (mu0 - mu1) ** 2
    between[(w0 == 0) | (w1 == 0)] = -1
    return float(c[int(np.argmax(between))])


def triangle(v):
    """Zack's triangle method (good for a small bright signal on a large background)."""
    h, c = _hist(v, 256)
    peak = int(np.argmax(h))
    nz = np.nonzero(h)[0]
    lo, hi = int(nz[0]), int(nz[-1])
    flip = (peak - lo) > (hi - peak)          # longer tail on the left -> mirror
    if flip:
        h, c = h[::-1], c[::-1]
        peak = len(h) - 1 - peak
        hi = len(h) - 1 - lo
    if hi <= peak:
        return float(c[peak])
    x = np.arange(peak, hi + 1)
    y = h[peak:hi + 1]
    # distance of every histogram point to the line peak -> end of the tail
    x0, y0, x1, y1 = peak, h[peak], hi, h[hi]
    d = np.abs((y1 - y0) * x - (x1 - x0) * y + x1 * y0 - y1 * x0)
    k = int(x[np.argmax(d)])
    return float(c[k])


def li(v, tol=None):
    """Li's iterative minimum cross-entropy threshold."""
    v = v[np.isfinite(v)]
    vmin = float(v.min())
    v = v - vmin + 1e-3                          # strictly positive
    tol = tol or float(np.ptp(v)) / 512 or 1e-3
    t = float(v.mean())
    for _ in range(200):
        fg, bg = v[v > t], v[v <= t]
        if fg.size == 0 or bg.size == 0:
            break
        mf, mb = fg.mean(), bg.mean()
        t_new = (mb - mf) / (np.log(mb) - np.log(mf)) if mb != mf else t
        if abs(t_new - t) < tol:
            t = t_new
            break
        t = t_new
    return float(t + vmin - 1e-3)


def threshold(img, method="otsu", value=None, region=None):
    """Threshold of img (optionally only from pixels in region) with the given method.
    value: manual threshold, or the percentile for 'percentile'."""
    v = img[region] if region is not None else img
    v = _sample(v)
    if v.size == 0:
        return 0.0
    if method == "manual":
        return float(value or 0)
    if method == "percentile":
        return float(np.percentile(v, float(value if value is not None else 99)))
    if method == "mean":
        return float(v.mean())
    if method == "triangle":
        return triangle(v)
    if method == "li":
        return li(v)
    return otsu(v)


# --------------------------------------------------------------------------
# masks / ROIs
# --------------------------------------------------------------------------
def make_mask(img, method="otsu", value=None, smooth=0.0, min_size=0, fill_holes=True,
              invert=False, region=None):
    """Binary mask of img. smooth: Gaussian sigma in pixels before thresholding;
    min_size: remove objects smaller than this (pixels; voxels of 3D objects for stacks).
    Returns (mask, threshold)."""
    from scipy import ndimage as ndi
    a = np.asarray(img, dtype=np.float32)
    if smooth and smooth > 0:
        sig = (0, smooth, smooth) if a.ndim == 3 else smooth
        a = ndi.gaussian_filter(a, sig)
    t = threshold(a, method, value, region)
    m = a <= t if invert else a > t
    if fill_holes:
        m = _per_plane(m, ndi.binary_fill_holes)
    if min_size and min_size > 1:
        m = remove_small(m, int(min_size))      # stacks: 3D objects (voxels), not per plane
    return m, t


def _per_plane(m, fn):
    if m.ndim == 3:
        return np.stack([fn(p) for p in m])
    return fn(m)


def remove_small(mask, min_size):
    from scipy import ndimage as ndi
    # 8-connected (2D) / 26-connected (3D), as Analyze Particles and 3D Objects Counter
    lab, n = ndi.label(mask, structure=np.ones((3,) * np.ndim(mask), bool))
    if n == 0:
        return mask
    sizes = np.bincount(lab.ravel())
    keep = sizes >= min_size
    keep[0] = False
    return keep[lab]


def roi_mask(shape_yx, rois, role=None):
    """Boolean (Y, X) mask of all ROIs (optionally only those with the given role).
    roi: {"type": "rect"|"ellipse"|"polygon", "pts": [(x, y), ...], "role": "measure"|
    "background"}. rect / ellipse: pts = [(x0, y0), (x1, y1)] (bounding box)."""
    H, W = shape_yx
    out = np.zeros((H, W), bool)
    for r in rois:
        if role is not None and r.get("role", "measure") != role:
            continue
        out |= single_roi_mask((H, W), r)
    return out


def single_roi_mask(shape_yx, r):
    from matplotlib.path import Path as MPath
    H, W = shape_yx
    m = np.zeros((H, W), bool)
    pts = np.asarray(r["pts"], float)
    if len(pts) < 2:
        return m
    x0, y0 = np.floor(pts.min(0)).astype(int)
    x1, y1 = np.ceil(pts.max(0)).astype(int)
    x0, y0 = max(x0, 0), max(y0, 0)
    x1, y1 = min(x1, W), min(y1, H)
    if x1 <= x0 or y1 <= y0:
        return m
    yy, xx = np.mgrid[y0:y1, x0:x1]
    cx, cy = xx + 0.5, yy + 0.5                  # pixel centres
    t = r["type"]
    if t == "rect":
        (ax, ay), (bx, by) = pts[0], pts[1]
        inside = (cx >= min(ax, bx)) & (cx <= max(ax, bx)) & (cy >= min(ay, by)) & (cy <= max(ay, by))
    elif t == "ellipse":
        (ax, ay), (bx, by) = pts[0], pts[1]
        ex, ey = (ax + bx) / 2, (ay + by) / 2
        rx, ry = max(abs(bx - ax) / 2, 1e-6), max(abs(by - ay) / 2, 1e-6)
        inside = ((cx - ex) / rx) ** 2 + ((cy - ey) / ry) ** 2 <= 1
    else:
        if len(pts) < 3:
            return m
        path = MPath(pts)
        inside = path.contains_points(np.c_[cx.ravel(), cy.ravel()]).reshape(cx.shape)
    m[y0:y1, x0:x1] = inside
    return m


def roi_area_px(shape_yx, r):
    return int(single_roi_mask(shape_yx, r).sum())


# --------------------------------------------------------------------------
# colocalization
# --------------------------------------------------------------------------
def pearson(a, b):
    a = a.astype(np.float64, copy=False)
    b = b.astype(np.float64, copy=False)
    if a.size < 3:
        return float("nan")
    da, db = a - a.mean(), b - b.mean()
    den = np.sqrt((da * da).sum() * (db * db).sum())
    return float((da * db).sum() / den) if den > 0 else float("nan")


def spearman(a, b):
    from scipy.stats import rankdata
    if a.size < 3:
        return float("nan")
    a, b = _paired_sample(a, b, 1_000_000)
    return pearson(rankdata(a), rankdata(b))


def _paired_sample(a, b, n, seed=1):
    if a.size > n:
        idx = np.random.default_rng(seed).choice(a.size, n, replace=False)
        return a[idx], b[idx]
    return a, b


def costes(a, b, iters=40):
    """Costes automatic thresholds: along the regression line b = m*a + c, the highest
    threshold pair for which the pixels below either threshold have PCC <= 0.
    Returns (thr_a, thr_b, slope, intercept)."""
    a, b = _paired_sample(a.astype(np.float64), b.astype(np.float64), 1_000_000)
    va, vb = a.var(), b.var()
    cov = ((a - a.mean()) * (b - b.mean())).mean()
    # orthogonal (Deming) regression, as in Fiji's Coloc 2
    if cov == 0:
        return float(a.max()), float(b.max()), 0.0, float(b.mean())
    m = (vb - va + np.sqrt((vb - va) ** 2 + 4 * cov ** 2)) / (2 * cov)
    c = b.mean() - m * a.mean()
    lo, hi = float(a.min()), float(a.max())
    best, found = hi, False
    for _ in range(iters):
        t = (lo + hi) / 2
        tb = m * t + c
        below = (a < t) | (b < tb)
        r = pearson(a[below], b[below]) if below.sum() > 10 else -1.0
        if np.isnan(r) or r <= 0:
            best, found = t, True
            lo = t            # pixels below are uncorrelated -> try a higher threshold
        else:
            hi = t
        if hi - lo < max(1e-6, (a.max() - a.min()) * 1e-5):
            break
    if not found:       # correlated at every level -> no threshold (all pixels count)
        best = float(a.min())
    return float(best), float(m * best + c), float(m), float(c)


def colocalization(a, b, region=None, thr_a=None, thr_b=None, auto="costes"):
    """Colocalization of channels a and b (same shape, 2D or 3D) inside region.
    thr_a / thr_b: thresholds for Manders (None -> auto: 'costes' or 'otsu').
    Returns a dict of coefficients."""
    if region is None:
        region = np.ones(a.shape, bool)
    av = a[region].astype(np.float64)
    bv = b[region].astype(np.float64)
    out = {"n_pixels": int(av.size)}
    if av.size < 3:
        return dict(out, pearson=np.nan, spearman=np.nan, manders_m1=np.nan,
                    manders_m2=np.nan, overlap=np.nan, thr_a=np.nan, thr_b=np.nan,
                    pearson_above=np.nan, thr_method=auto)
    method = "manual"
    if thr_a is None or thr_b is None:
        if auto == "costes":
            ta, tb, slope, icpt = costes(av, bv)
            out.update(slope=slope, intercept=icpt)
        else:
            ta, tb = otsu(_sample(av)), otsu(_sample(bv))
        thr_a = ta if thr_a is None else thr_a
        thr_b = tb if thr_b is None else thr_b
        method = auto
    out["pearson"] = pearson(av, bv)
    out["spearman"] = spearman(av, bv)
    sab = (av * bv).sum()
    den = np.sqrt((av * av).sum() * (bv * bv).sum())
    out["overlap"] = float(sab / den) if den > 0 else np.nan
    ab = (av > thr_a) & (bv > thr_b)
    sa = av[av > thr_a].sum()
    sb = bv[bv > thr_b].sum()
    out["manders_m1"] = float(av[ab].sum() / sa) if sa > 0 else np.nan   # A overlapping B
    out["manders_m2"] = float(bv[ab].sum() / sb) if sb > 0 else np.nan   # B overlapping A
    out["pearson_above"] = pearson(av[ab], bv[ab]) if ab.sum() > 2 else np.nan
    out["frac_coloc_px"] = float(ab.mean())
    out.update(thr_a=float(thr_a), thr_b=float(thr_b), thr_method=method)
    return out


def scatter_hist(a, b, region=None, bins=256):
    """2D histogram of the intensity pairs (for the scatter plot), log scaled."""
    if region is not None:
        a, b = a[region], b[region]
    a, b = _paired_sample(a.ravel(), b.ravel(), 4_000_000)
    if a.size == 0:
        return np.zeros((bins, bins)), (0, 1), (0, 1)
    ra = (float(a.min()), float(max(a.max(), a.min() + 1)))
    rb = (float(b.min()), float(max(b.max(), b.min() + 1)))
    h, _, _ = np.histogram2d(a, b, bins=bins, range=[ra, rb])
    return np.log1p(h), ra, rb


# --------------------------------------------------------------------------
# measurements
# --------------------------------------------------------------------------
def label_objects(mask, min_size=0):
    """8-connected (2D) / 26-connected (3D) objects, as ImageJ's Analyze Particles and the
    3D Objects Counter."""
    from .analysis3d import label
    return label(mask, int(min_size or 0))


def _stats_row(stack, sel, n, px_area_um2, names, background):
    """Statistics of the pixels sel (boolean array or index tuple) of every channel."""
    row = {"area_px": int(n), "area_um2": float(n * px_area_um2)}
    for c, nm in enumerate(names):
        v = stack[c][sel].astype(np.float64)
        if background is not None:
            v = v - float(background[c])
        if v.size == 0:
            mean = sd = mn = mx = s = float("nan")
        else:
            s = float(v.sum())
            mean = s / v.size
            sd = float(v.std(ddof=1)) if v.size > 1 else 0.0
            mn, mx = float(v.min()), float(v.max())
        row[f"{nm} mean"] = mean
        row[f"{nm} std"] = sd
        row[f"{nm} min"] = mn
        row[f"{nm} max"] = mx
        row[f"{nm} intden"] = mean * row["area_um2"]           # as in Fiji (mean x area)
        row[f"{nm} rawintden"] = s
    return row


def measure_labels(stack, labels, px_area_um2, names, background=None, index=None):
    """Intensity statistics of every label > 0 for every channel.
    stack: (C, Y, X) or (C, Z, Y, X); labels: same spatial shape (int).
    background: per-channel value subtracted from the intensities (None = 0).
    Fast: every object is measured inside its own bounding box only."""
    from scipy import ndimage as ndi
    lab = np.asarray(labels)
    if not lab.any():
        return []
    slices = ndi.find_objects(lab)
    wanted = set(int(i) for i in index) if index is not None else None
    rows = []
    for i, sl in enumerate(slices, 1):
        if sl is None or (wanted is not None and i not in wanted):
            continue
        m = lab[sl] == i
        n = int(m.sum())
        sub = stack[(slice(None),) + tuple(sl)]
        row = {"id": i}
        row.update(_stats_row(sub, m, n, px_area_um2, names, background))
        idx = np.nonzero(m)
        row["centroid_x"] = float(idx[-1].mean() + sl[-1].start)
        row["centroid_y"] = float(idx[-2].mean() + sl[-2].start)
        rows.append(row)
    return rows


def measure_region(stack, region, px_area_um2, names, background=None):
    """Statistics of one boolean region (whole image, mask, ROI ...)."""
    region = np.asarray(region, bool)
    n = int(region.sum())
    if n == 0:
        return {"area_px": 0, "area_um2": 0.0}
    row = _stats_row(stack, region, n, px_area_um2, names, background)
    idx = np.nonzero(region)
    row["centroid_x"] = float(idx[-1].mean())
    row["centroid_y"] = float(idx[-2].mean())
    return row


def rim_enrichment(img, labels, px_um, rim_um=0.5, gap_um=0.5, ref_um=2.0, background=0.0,
                   exclude=None):
    """Enrichment of a signal at the border of every object (e.g. a protein at a
    membrane):
      rim       = pixels within +/- rim_um/2 of the object border
      reference = a ring outside the object, from (rim_um/2 + gap_um) to
                  (rim_um/2 + gap_um + ref_um) away from the border (e.g. the cytoplasm)
    enrichment = mean(rim) / mean(reference), both after background subtraction.
    exclude: pixels never used for the reference (e.g. all other objects).
    Returns (rows, rim_mask, ref_mask) for display."""
    from scipy import ndimage as ndi
    lab = np.asarray(labels)
    H, W = lab.shape
    half = max(0.5, rim_um / 2 / px_um)
    gap = max(0.0, gap_um / px_um)
    ref = max(1.0, ref_um / px_um)
    obj = lab > 0
    # distance of every pixel outside / inside the objects to the nearest object border
    d_out, (iy, ix) = ndi.distance_transform_edt(~obj, return_indices=True)
    nearest = lab[iy, ix]                      # which object a background pixel belongs to
    d_in = ndi.distance_transform_edt(obj)
    rim = (obj & (d_in <= half)) | (~obj & (d_out <= half))
    refm = ~obj & (d_out > half + gap) & (d_out <= half + gap + ref)
    if exclude is not None:
        refm &= ~exclude
    owner = np.where(obj, lab, nearest)
    v = img.astype(np.float64) - float(background or 0)
    rows = []
    n_obj = int(lab.max())
    for i, sl in enumerate(ndi.find_objects(lab), 1):
        if sl is None:
            continue
        pad = int(np.ceil(half + gap + ref)) + 1
        y0, y1 = max(sl[0].start - pad, 0), min(sl[0].stop + pad, H)
        x0, x1 = max(sl[1].start - pad, 0), min(sl[1].stop + pad, W)
        o = owner[y0:y1, x0:x1] == i
        r_sel = rim[y0:y1, x0:x1] & o
        f_sel = refm[y0:y1, x0:x1] & o
        inside = lab[y0:y1, x0:x1] == i
        vv = v[y0:y1, x0:x1]
        rim_mean = float(vv[r_sel].mean()) if r_sel.any() else np.nan
        ref_mean = float(vv[f_sel].mean()) if f_sel.any() else np.nan
        in_mean = float(vv[inside].mean()) if inside.any() else np.nan
        rows.append({"object": i, "area_um2": float(inside.sum() * px_um ** 2),
                     "rim mean": rim_mean, "reference mean": ref_mean, "inside mean": in_mean,
                     "enrichment (rim/reference)": rim_mean / ref_mean
                     if ref_mean and np.isfinite(ref_mean) and ref_mean != 0 else np.nan,
                     "rim px": int(r_sel.sum()), "reference px": int(f_sel.sum()),
                     "centroid_x": float((sl[1].start + sl[1].stop) / 2),
                     "centroid_y": float((sl[0].start + sl[0].stop) / 2)})
    return rows, rim, refm


def line_profile(stack, p0, p1, width=1, px_um=1.0):
    """Intensities of every channel along the line p0 -> p1 ((x, y) in pixels),
    averaged over 'width' pixels perpendicular to the line.
    Returns (distance_um, values (C, N))."""
    from scipy import ndimage as ndi
    (x0, y0), (x1, y1) = p0, p1
    L = float(np.hypot(x1 - x0, y1 - y0))
    n = max(2, int(np.ceil(L)) + 1)
    t = np.linspace(0, 1, n)
    xs, ys = x0 + (x1 - x0) * t - 0.5, y0 + (y1 - y0) * t - 0.5   # pixel centres
    if L > 0:
        nx, ny = -(y1 - y0) / L, (x1 - x0) / L
    else:
        nx, ny = 0.0, 0.0
    w = max(1, int(width))
    offs = np.arange(w) - (w - 1) / 2
    vals = []
    for c in range(stack.shape[0]):
        img = stack[c].astype(np.float32)
        acc = np.zeros(n)
        for o in offs:
            acc += ndi.map_coordinates(img, [ys + o * ny, xs + o * nx], order=1, mode="nearest")
        vals.append(acc / len(offs))
    return t * L * px_um, np.array(vals)


def background_values(stack, mode="none", value=0.0, region=None, percentile=1.0):
    """Per-channel background: 'none', 'roi' (mean inside region), 'percentile'
    (low percentile of the image) or 'manual'."""
    C = stack.shape[0]
    if mode == "roi" and region is not None and region.any():
        return [float(stack[c][region].mean()) for c in range(C)]
    if mode == "percentile":
        return [float(np.percentile(_sample(stack[c]), percentile)) for c in range(C)]
    if mode == "manual":
        return [float(value)] * C
    return None
