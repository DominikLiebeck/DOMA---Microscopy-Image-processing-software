"""3D object measurements (Z-stacks), with the definitions of the Fiji plugins people cite:

* MorphoLibJ, "Analyze Regions 3D" (Legland et al., Bioinformatics 2016): volume, surface
  area by the Crofton formula with 13 directions (anisotropic voxels: Voronoi weights of
  the directions on the sphere), sphericity = 36 pi V^2 / S^3, centroid, bounding box,
  equivalent ellipsoid (radii = sqrt(5 x eigenvalues of the moment matrix)), elongations,
  maximum Feret diameter (largest distance between voxel corners).
* 3D Objects Counter (Bolte & Cordelieres, J Microsc 2006): 26-connected objects, volume,
  surface voxels (a voxel with a 6-neighbour outside the object or the image), surface as
  the area of the exposed voxel faces, integrated density, mean, SD (n - 1), min, max,
  centroid and centre of mass, distance of the surface voxels to the centroid.

Additional: equivalent sphere diameter, largest inscribed sphere (exact Euclidean distance
map with the true voxel size), nearest-neighbour distance, objects touching the border.

All lengths in µm (voxel size vx, vy, vz). Arrays are (Z, Y, X); every object is measured in
its own bounding box, so thousands of objects in a large stack stay fast."""

import math

import numpy as np

CONN26 = np.ones((3, 3, 3), bool)
CONN8 = np.ones((3, 3), bool)

# the 13 directions as (dz, dy, dx) with the index of their weight (7 classes)
_DIRS13 = [((0, 0, 1), 0), ((0, 1, 0), 1), ((1, 0, 0), 2),
           ((0, 1, 1), 3), ((0, 1, -1), 3), ((1, 0, 1), 4), ((1, 0, -1), 4),
           ((1, 1, 0), 5), ((1, -1, 0), 5),
           ((1, 1, 1), 6), ((1, 1, -1), 6), ((1, -1, 1), 6), ((1, -1, -1), 6)]


# --------------------------------------------------------------------------------------
# labelling
# --------------------------------------------------------------------------------------
def label(mask, min_size=0, max_size=0, connectivity=None):
    """Connected objects: 26-connected in 3D, 8-connected in 2D (as 3D Objects Counter and
    Analyze Particles). Objects outside min_size .. max_size (voxels) are removed.
    Returns (labels int32, n)."""
    from scipy import ndimage as ndi
    mask = np.asarray(mask, bool)
    st = connectivity if connectivity is not None else (CONN26 if mask.ndim == 3 else CONN8)
    lab, n = ndi.label(mask, structure=st)
    if n and ((min_size and min_size > 1) or max_size):
        counts = np.bincount(lab.ravel(), minlength=n + 1)
        keep = np.ones(n + 1, bool)
        keep[0] = False
        if min_size and min_size > 1:
            keep &= counts >= int(min_size)
        if max_size:
            keep &= counts <= int(max_size)
        new = np.zeros(n + 1, np.int32)
        new[keep] = np.arange(1, int(keep.sum()) + 1)
        lab = new[lab]
        n = int(keep.sum())
    return lab.astype(np.int32, copy=False), int(n)


def remove_border_objects(lab, z_too=False):
    """Removes objects that touch the image border in X / Y (and Z with z_too) and renumbers
    the rest. Returns (labels, n)."""
    lab = np.asarray(lab)
    n = int(lab.max()) if lab.size else 0
    if not n:
        return lab, 0
    touch = np.zeros(n + 1, bool)
    faces = [lab[..., 0, :], lab[..., -1, :], lab[..., :, 0], lab[..., :, -1]]
    if z_too and lab.ndim == 3:
        faces += [lab[0], lab[-1]]
    for f in faces:
        touch[np.unique(f)] = True
    keep = ~touch
    keep[0] = False
    new = np.zeros(n + 1, np.int32)
    new[keep] = np.arange(1, int(keep.sum()) + 1)
    return new[lab], int(keep.sum())


def split_touching(mask, radius_um, vx, vy, vz=None, min_size=0):
    """Separates touching round objects: seeds are the maxima of the Euclidean distance map
    (true voxel size) that are at least radius_um apart; every voxel goes to the seed whose
    sphere surface is nearest. Works clump by clump. 2D (vz None) or 3D. Returns a mask in
    which the objects are separated by a one-voxel gap (then label it)."""
    from scipy import ndimage as ndi
    mask = np.asarray(mask, bool)
    nd = mask.ndim
    sampling = (vz, vy, vx) if nd == 3 else (vy, vx)
    st = CONN26 if nd == 3 else CONN8
    lab, n = ndi.label(mask, structure=st)
    if not n:
        return mask
    out = mask.copy()
    r = max(float(radius_um), min(sampling))
    foot = tuple(max(1, int(round(r / s))) * 2 + 1 for s in sampling)
    for i, sl in enumerate(ndi.find_objects(lab), 1):
        if sl is None:
            continue
        sl = tuple(slice(max(0, s.start - 1), s.stop + 1) for s in sl)
        m = lab[sl] == i
        if m.sum() < 2 * max(1, min_size):
            continue
        dist = ndi.distance_transform_edt(m, sampling=sampling)
        peak = (dist == ndi.maximum_filter(dist, size=foot)) & (dist >= 0.5 * r) & m
        mk, k = ndi.label(peak, structure=st)
        if k < 2:
            continue
        idx = np.arange(1, k + 1)
        cen = np.array(ndi.center_of_mass(peak, mk, idx)) * np.array(sampling)
        rad = np.asarray(ndi.maximum(dist, mk, idx), float)
        pts = np.argwhere(m)
        own = np.empty(len(pts), np.int32)
        scaled = pts * np.array(sampling)
        for a in range(0, len(pts), 200_000):
            d = np.linalg.norm(scaled[a:a + 200_000, None, :] - cen[None], axis=2) - rad[None]
            own[a:a + 200_000] = d.argmin(axis=1)
        reg = np.full(m.shape, -1, np.int32)
        reg[tuple(pts.T)] = own
        # a gap where two regions meet: voxels with a neighbour of a higher region
        cut = np.zeros(m.shape, bool)
        for ax in range(nd):
            a = [slice(None)] * nd
            b = [slice(None)] * nd
            a[ax], b[ax] = slice(1, None), slice(None, -1)
            ra, rb = reg[tuple(a)], reg[tuple(b)]
            diff = (ra >= 0) & (rb >= 0) & (ra != rb)
            lo = np.zeros(m.shape, bool)
            lo[tuple(a)] = diff & (ra < rb)
            hi = np.zeros(m.shape, bool)
            hi[tuple(b)] = diff & (rb < ra)
            cut |= lo | hi
        sub = out[sl]
        sub[cut & m] = False
    return out


# --------------------------------------------------------------------------------------
# surface area (Crofton, 13 directions) - MorphoLibJ
# --------------------------------------------------------------------------------------
def _spherical_angle(v1, v2, v3):
    n12, n23 = np.cross(v1, v2), np.cross(v2, v3)
    a, b = np.cross(v2, n12), np.cross(n23, v2)
    c = np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))
    return math.acos(max(-1.0, min(1.0, c)))


def _voronoi_area(germ, neighbors):
    germ = germ / np.linalg.norm(germ)
    k = len(neighbors)
    normals = []
    for v in neighbors:
        d = v / np.linalg.norm(v) - germ
        normals.append(d / np.linalg.norm(d))
    lines = [np.cross(normals[i], normals[(i + 1) % k]) for i in range(k)]
    area = 0.0
    for i in range(k):
        ang = _spherical_angle(lines[i], lines[(i + 1) % k], lines[(i + 2) % k])
        if ang > math.pi:
            ang = 2 * math.pi - ang
        area += ang
    return area - math.pi * (k - 2)


def direction_weights13(dx, dy, dz):
    """Weights of the 7 direction classes (x, y, z, xy, xz, yz, xyz) - the share of the unit
    sphere nearest to each direction (MorphoLibJ: directionWeights3d13)."""
    if dx == dy == dz:
        return [0.04577789120476 * 2] * 3 + [0.03698062787608 * 2] * 3 + [0.03519563978232 * 2]

    def v(a, b, c):
        return np.array([a * dx, b * dy, c * dz], float)
    P, N, Z = 1, -1, 0
    w = [0.0] * 7
    w[0] = _voronoi_area(v(P, Z, Z), [v(P, N, N), v(P, N, Z), v(P, N, P), v(P, Z, P),
                                      v(P, P, P), v(P, P, Z), v(P, P, N), v(P, Z, N)])
    w[1] = _voronoi_area(v(Z, P, Z), [v(P, P, Z), v(P, P, P), v(Z, P, P), v(N, P, P),
                                      v(N, P, Z), v(N, P, N), v(Z, P, N), v(P, P, N)])
    w[2] = _voronoi_area(v(Z, Z, P), [v(P, Z, P), v(P, P, P), v(Z, P, P), v(N, P, P),
                                      v(N, Z, P), v(N, N, P), v(Z, N, P), v(P, N, P)])
    w[3] = _voronoi_area(v(P, P, Z), [v(P, Z, Z), v(P, P, P), v(Z, P, Z), v(P, P, N)])
    w[4] = _voronoi_area(v(P, Z, P), [v(P, Z, Z), v(P, P, P), v(Z, Z, P), v(P, N, P)])
    w[5] = _voronoi_area(v(Z, P, P), [v(Z, P, Z), v(N, P, P), v(Z, Z, P), v(P, P, P)])
    w[6] = _voronoi_area(v(P, P, P), [v(P, Z, P), v(Z, Z, P), v(Z, P, P), v(Z, P, Z),
                                      v(P, P, Z), v(P, Z, Z)])
    return [x / (2 * math.pi) for x in w]


def _intercepts(m, d):
    """Object voxels whose neighbour at +d or -d is not in the object (m is padded by one
    voxel of background on every side)."""
    dz, dy, dx = d
    Z, Y, X = m.shape
    core = m[1:Z - 1, 1:Y - 1, 1:X - 1]
    fw = m[1 + dz:Z - 1 + dz, 1 + dy:Y - 1 + dy, 1 + dx:X - 1 + dx]
    bw = m[1 - dz:Z - 1 - dz, 1 - dy:Y - 1 - dy, 1 - dx:X - 1 - dx]
    return int(np.count_nonzero(core & ~fw)) + int(np.count_nonzero(core & ~bw))


def surface_area_crofton(m, vx, vy, vz, weights=None):
    """Surface area of a boolean object m (Z, Y, X; padded by one background voxel) by the
    Crofton formula with 13 directions."""
    w = weights or direction_weights13(vx, vy, vz)
    vol = vx * vy * vz
    s = 0.0
    for (dz, dy, dx), k in _DIRS13:
        length = math.sqrt((dx * vx) ** 2 + (dy * vy) ** 2 + (dz * vz) ** 2)
        s += 2.0 * w[k] * vol / length * _intercepts(m, (dz, dy, dx))
    return s


# --------------------------------------------------------------------------------------
# per-object measurements
# --------------------------------------------------------------------------------------
def _max_distance(pts):
    """Largest distance between any two points (via the convex hull)."""
    if len(pts) < 2:
        return 0.0
    try:
        from scipy.spatial import ConvexHull
        if len(pts) > 12:
            pts = pts[ConvexHull(pts).vertices]
    except Exception:
        pass
    if len(pts) > 4000:                     # very rare: thin the hull vertices
        pts = pts[:: len(pts) // 4000 + 1]
    best = 0.0
    for a in range(0, len(pts), 1000):
        d = pts[a:a + 1000, None, :] - pts[None, :, :]
        best = max(best, float(np.einsum("ijk,ijk->ij", d, d).max()))
    return math.sqrt(best)


def measure_objects_3d(labels, stack, vx, vy, vz, names, background=None, shape=True,
                       progress=None):
    """One row per object of a 3D label image.
    labels: (Z, Y, X) int; stack: (C, Z, Y, X) or None; names: channel names.
    shape=False skips the slower shape measures (surface, ellipsoid, Feret, inscribed sphere)."""
    from scipy import ndimage as ndi
    lab = np.asarray(labels)
    if lab.ndim != 3:
        raise ValueError("3D labels expected")
    Z, Y, X = lab.shape
    vz = float(vz or vx)
    vvol = vx * vy * vz
    weights = direction_weights13(vx, vy, vz) if shape else None
    scale = np.array([vz, vy, vx])
    rows = []
    slices = ndi.find_objects(lab)
    n_obj = len(slices)
    for i, sl in enumerate(slices, 1):
        if sl is None:
            continue
        if progress and i % 50 == 0:
            progress(i, n_obj)
        sub = lab[sl] == i
        n = int(sub.sum())
        m = np.pad(sub, 1)
        idx = np.argwhere(sub)
        off = np.array([s.start for s in sl])
        pos = idx + off                                   # voxel indices (z, y, x)
        cen = pos.mean(axis=0)
        row = {"id": i, "volume_vox": n, "volume_um3": n * vvol,
               # centre of the object: voxel centres, calibrated (as MorphoLibJ)
               "centroid_x_um": (cen[2] + 0.5) * vx, "centroid_y_um": (cen[1] + 0.5) * vy,
               "centroid_z_um": (cen[0] + 0.5) * vz,
               "centroid_x": float(cen[2]), "centroid_y": float(cen[1]),
               "centroid_z": float(cen[0]) + 1.0,          # plane number, first plane = 1
               "bbox_x": int(sl[2].start), "bbox_y": int(sl[1].start),
               "bbox_z": int(sl[0].start) + 1,
               "bbox_width_um": (sl[2].stop - sl[2].start) * vx,
               "bbox_height_um": (sl[1].stop - sl[1].start) * vy,
               "bbox_depth_um": (sl[0].stop - sl[0].start) * vz,
               "z_planes": int(sl[0].stop - sl[0].start),
               "touches_xy_border": bool(sl[1].start == 0 or sl[2].start == 0
                                         or sl[1].stop == Y or sl[2].stop == X),
               "touches_z_border": bool(sl[0].start == 0 or sl[0].stop == Z),
               "equiv_diameter_um": (6.0 * n * vvol / math.pi) ** (1.0 / 3.0)}
        # ---- surface voxels and exposed faces (3D Objects Counter); the image border counts
        core = m[1:-1, 1:-1, 1:-1]
        nb6 = np.zeros(core.shape, np.int8)
        faces = 0.0
        for ax, area in ((0, vx * vy), (1, vx * vz), (2, vy * vz)):
            for sh in (0, 2):
                s3 = [slice(1, -1)] * 3
                s3[ax] = slice(sh, m.shape[ax] - 2 + sh)
                nbr = m[tuple(s3)]
                nb6 += nbr
                faces += area * int(np.count_nonzero(core & ~nbr))
        surf = core & (nb6 < 6)
        row["surface_voxels"] = int(np.count_nonzero(surf))
        row["surface_faces_um2"] = faces
        sp = (np.argwhere(surf) + off) * scale
        dsurf = np.linalg.norm(sp - cen * scale, axis=1)
        row["dist_to_surface_mean_um"] = float(dsurf.mean()) if len(dsurf) else 0.0
        row["dist_to_surface_sd_um"] = float(dsurf.std(ddof=1)) if len(dsurf) > 1 else 0.0
        if shape:
            s = surface_area_crofton(m, vx, vy, vz, weights)
            row["surface_um2"] = s
            row["sphericity"] = 36.0 * math.pi * (n * vvol) ** 2 / s ** 3 if s > 0 else float("nan")
            # ---- equivalent ellipsoid (MorphoLibJ): moments of the voxel centres + 1/12
            c = (pos - cen) * scale
            cov = c.T @ c / n
            cov[0, 0] += vz * vz / 12
            cov[1, 1] += vy * vy / 12
            cov[2, 2] += vx * vx / 12
            ev = np.sort(np.clip(np.linalg.eigvalsh(cov), 0, None))[::-1]
            r1, r2, r3 = (math.sqrt(5.0 * e) for e in ev)
            row.update(ellipsoid_r1_um=r1, ellipsoid_r2_um=r2, ellipsoid_r3_um=r3,
                       elongation_r1_r2=r1 / r2 if r2 > 0 else float("nan"),
                       elongation_r1_r3=r1 / r3 if r3 > 0 else float("nan"),
                       elongation_r2_r3=r2 / r3 if r3 > 0 else float("nan"))
            # ---- maximum Feret diameter: corners of the surface voxels
            sv = np.argwhere(surf) + off
            corners = (sv[:, None, :] + _CORNERS[None]).reshape(-1, 3)
            corners = np.unique(corners, axis=0) * scale
            row["feret_max_um"] = _max_distance(corners)
            # ---- largest inscribed sphere (exact distance map, true voxel size)
            dist = ndi.distance_transform_edt(m, sampling=(vz, vy, vx))
            row["inscribed_radius_um"] = float(dist.max())
        # ---- intensities (3D Objects Counter: IntDen = sum, SD with n - 1)
        if stack is not None:
            full = (slice(None),) + tuple(sl)
            vals = stack[full][:, sub].astype(np.float64)
            for c_, nm in enumerate(names):
                v = vals[c_]
                if background is not None:
                    v = v - float(background[c_])
                tot = float(v.sum())
                row[f"{nm} mean"] = tot / n
                row[f"{nm} std"] = float(v.std(ddof=1)) if n > 1 else 0.0
                row[f"{nm} min"] = float(v.min())
                row[f"{nm} max"] = float(v.max())
                row[f"{nm} median"] = float(np.median(v))
                row[f"{nm} intden"] = tot                    # sum of the voxel values
                row[f"{nm} intden_um3"] = tot * vvol         # sum x voxel volume
                wsum = float(np.clip(v, 0, None).sum())
                if wsum > 0:                                 # centre of mass of this channel
                    wv = np.clip(v, 0, None)
                    cm = (pos * wv[:, None]).sum(axis=0) / wsum
                    row[f"{nm} com_x_um"] = (cm[2] + 0.5) * vx
                    row[f"{nm} com_y_um"] = (cm[1] + 0.5) * vy
                    row[f"{nm} com_z_um"] = (cm[0] + 0.5) * vz
        rows.append(row)
    # ---- nearest neighbour (centroid to centroid)
    if len(rows) > 1:
        from scipy.spatial import cKDTree
        pts = np.array([[r["centroid_x_um"], r["centroid_y_um"], r["centroid_z_um"]]
                        for r in rows])
        d, j = cKDTree(pts).query(pts, k=2)
        for r, dd, jj in zip(rows, d[:, 1], j[:, 1]):
            r["nn_distance_um"] = float(dd)
            r["nn_object"] = int(rows[jj]["id"])
    else:
        for r in rows:
            r["nn_distance_um"] = float("nan")
            r["nn_object"] = 0
    return rows


_CORNERS = np.array([[a, b, c] for a in (0, 1) for b in (0, 1) for c in (0, 1)])


def summary_3d(rows, region_vox, vx, vy, vz):
    """Numbers of the whole image / region: count, volumes, volume fraction, density."""
    vvol = vx * vy * (vz or vx)
    vols = np.array([r["volume_um3"] for r in rows], float)
    reg = float(region_vox) * vvol
    out = {"objects": len(rows), "total_volume_um3": float(vols.sum()) if len(vols) else 0.0,
           "mean_volume_um3": float(vols.mean()) if len(vols) else float("nan"),
           "median_volume_um3": float(np.median(vols)) if len(vols) else float("nan"),
           "sd_volume_um3": float(vols.std(ddof=1)) if len(vols) > 1 else float("nan"),
           "region_volume_um3": reg,
           "volume_fraction_pct": 100.0 * float(vols.sum()) / reg if reg > 0 else float("nan"),
           "objects_per_1000um3": 1000.0 * len(rows) / reg if reg > 0 else float("nan")}
    for key in ("sphericity", "surface_um2", "equiv_diameter_um", "nn_distance_um"):
        v = np.array([r.get(key, np.nan) for r in rows], float)
        v = v[np.isfinite(v)]
        out[f"mean_{key}"] = float(v.mean()) if len(v) else float("nan")
    return out


# --------------------------------------------------------------------------------------
# 2D shape descriptors as in ImageJ's "Analyze Particles" / "Set Measurements"
# --------------------------------------------------------------------------------------
def trace_outline(sub):
    """Outline polygon of an 8-connected object, traced exactly like ImageJ's wand / particle
    analyzer (Wand.traceEdge, 8-connected): vertices are pixel corners, only the corner
    points of the polygon are kept. Returns (x, y) integer arrays."""
    m = np.asarray(sub, bool)
    H, W = m.shape
    rows = m.tolist()

    def ins(x, y):
        return 0 <= x < W and 0 <= y < H and rows[y][x]

    def inside(x, y, d):
        d &= 3
        if d == 0:
            return ins(x, y)
        if d == 1:
            return ins(x, y - 1)
        if d == 2:
            return ins(x - 1, y - 1)
        return ins(x - 1, y)
    y0 = int(np.argmax(m.any(axis=1)))
    x = int(np.argmax(m[y0]))
    while ins(x, y0):                   # to the right end of the first run
        x += 1
    sx, sy, sd = x, y0 + 1, 3           # the pixel right of it is outside: start going down
    x, y, d = sx, sy, sd
    xs, ys = [], []
    while True:
        nd = d + 1
        while True:
            if inside(x, y, nd):
                break
            nd -= 1
            if nd < d:
                break
        if nd != d:
            xs.append(x)
            ys.append(y)
        k = nd & 3
        if k == 0:
            x += 1
        elif k == 1:
            y -= 1
        elif k == 2:
            x -= 1
        else:
            y += 1
        d = nd
        if x == sx and y == sy and (d & 3) == sd:
            break
    if xs and xs[0] != x:
        xs.append(x)
        ys.append(y)
    return np.array(xs), np.array(ys)


def traced_perimeter(xs, ys):
    """ImageJ's perimeter of a traced outline (PolygonRoi.getTracedPerimeter), in pixels:
    edge lengths minus (2 - sqrt 2) per corner, where on staircases of 1-pixel steps only
    every second corner counts."""
    n = len(xs)
    if n < 4:
        return 0.0
    sumd = 0
    corners = 0
    dx1, dy1 = int(xs[0] - xs[-1]), int(ys[0] - ys[-1])
    side1 = abs(dx1) + abs(dy1)
    corner = False
    for i in range(n):
        j = (i + 1) % n
        dx2, dy2 = int(xs[j] - xs[i]), int(ys[j] - ys[i])
        sumd += abs(dx1) + abs(dy1)
        if side1 > 1 or not corner:
            corner = True
            corners += 1
        else:
            corner = False
        dx1, dy1, side1 = dx2, dy2, abs(dx2) + abs(dy2)
    return sumd - corners * (2.0 - math.sqrt(2.0))


def shape_2d(sub, px):
    """Shape of one 2D object (boolean, its bounding box): perimeter of the traced outline
    (ImageJ: edges - corners x (2 - sqrt 2)), circularity, fitted ellipse (major, minor,
    angle; same area and second moments), aspect ratio, roundness, Feret diameter, solidity.
    Interior holes are part of the outline's inside, as in ImageJ (the outline is traced
    around the object)."""
    sub = np.asarray(sub, bool)
    n = int(sub.sum())
    area = n * px * px
    xs, ys = trace_outline(sub)
    perim = traced_perimeter(xs, ys) * px
    out = {"perimeter_um": perim,
           "circularity": min(1.0, 4.0 * math.pi * area / perim ** 2) if perim > 0 else 0.0}
    # ellipse with the same area and second moments (pixels as unit squares)
    yy, xx = np.nonzero(sub)
    cy, cx = yy.mean(), xx.mean()
    u20 = ((xx - cx) ** 2).mean() + 1.0 / 12
    u02 = ((yy - cy) ** 2).mean() + 1.0 / 12
    u11 = ((xx - cx) * (yy - cy)).mean()
    common = math.sqrt(max(0.0, ((u20 - u02) / 2) ** 2 + u11 ** 2))
    l1, l2 = (u20 + u02) / 2 + common, max((u20 + u02) / 2 - common, 1e-12)
    # scale the axes so that the ellipse has the area of the object
    k = math.sqrt(n / (math.pi * math.sqrt(l1 * l2)))
    major, minor = 2 * k * math.sqrt(l1), 2 * k * math.sqrt(l2)
    ang = 0.5 * math.degrees(math.atan2(-2 * u11, u20 - u02)) % 180.0     # y axis points down
    out.update(major_um=major * px, minor_um=minor * px, angle_deg=ang,
               aspect_ratio=major / minor if minor > 0 else float("nan"),
               roundness=4.0 * n / (math.pi * major ** 2) if major > 0 else float("nan"))
    # Feret: corners of the object's pixels
    cor = np.unique(np.stack([ys, xs], axis=1), axis=0).astype(float)
    hull_area = float("nan")
    try:
        from scipy.spatial import ConvexHull
        hull = ConvexHull(cor)
        hv = cor[hull.vertices]
        hull_area = float(hull.volume)                    # in 2D "volume" is the area
    except Exception:
        hv = cor
    d = hv[:, None, :] - hv[None, :, :]
    feret = math.sqrt(float(np.einsum("ijk,ijk->ij", d, d).max())) if len(hv) > 1 else 0.0
    # minimum Feret (rotating calipers over the hull edges)
    minf = float("nan")
    if len(hv) > 2:
        e = np.roll(hv, -1, axis=0) - hv
        ln = np.linalg.norm(e, axis=1)
        ok = ln > 0
        nrm = np.stack([-e[ok, 1], e[ok, 0]], axis=1) / ln[ok, None]
        proj = hv @ nrm.T
        minf = float((proj.max(axis=0) - proj.min(axis=0)).min())
    out.update(feret_um=feret * px, min_feret_um=minf * px,
               solidity=n / hull_area if hull_area and hull_area > 0 else float("nan"))
    return out


# --------------------------------------------------------------------------------------
# the Objects analysis (2D and 3D), used by the Analyze mode and its batch
# --------------------------------------------------------------------------------------
OBJECT_DEFAULTS = {"min_size": 20, "obj_max": 0, "obj_edges": False, "obj_split": False,
                   "obj_split_um": 1.0, "obj_shape": True}


def count_objects(data, mask, parts, px_um, z_um, names, bg=None, opts=None, progress=None):
    """Labels and measures the objects of a mask.
    data: (C, Y, X) or (C, Z, Y, X); mask: its spatial shape; parts: [(name, region or
    None)] - regions are (Y, X) boolean arrays (ROIs / crop), applied to every plane.
    Returns (labels, rows, summary rows per region). 3D when mask.ndim == 3."""
    from . import analysis as A
    o = dict(OBJECT_DEFAULTS, **(opts or {}))
    mask = np.asarray(mask, bool)
    three = mask.ndim == 3
    px = float(px_um)
    vz = float(z_um or px_um)
    lab_all = np.zeros(mask.shape, np.int32)
    rows_all, summ, n_all = [], [], 0
    for nm, reg in parts:
        m = mask if reg is None else mask & (reg if reg.ndim == mask.ndim else reg[None])
        if o["obj_split"]:
            m = split_touching(m, o["obj_split_um"], px, px, vz if three else None,
                               int(o["min_size"] or 0))
        lab, n = label(m, int(o["min_size"] or 0), int(o["obj_max"] or 0))
        if o["obj_edges"] and n:
            lab, n = remove_border_objects(lab)
        if three:
            rows = measure_objects_3d(lab, data, px, px, vz, names, bg, bool(o["obj_shape"]),
                                      progress)
            region_vox = mask.size if reg is None else int(np.count_nonzero(reg)) * mask.shape[0]
            s = summary_3d(rows, region_vox, px, px, vz)
        else:
            from scipy import ndimage as ndi
            rows = A.measure_labels(data, lab, px * px, names, bg)
            slices = ndi.find_objects(lab)
            for r in rows:
                sl = slices[r["id"] - 1]
                r["centroid_x_um"] = (r["centroid_x"] + 0.5) * px
                r["centroid_y_um"] = (r["centroid_y"] + 0.5) * px
                r["bbox_x"], r["bbox_y"] = int(sl[1].start), int(sl[0].start)
                r["bbox_width_um"] = (sl[1].stop - sl[1].start) * px
                r["bbox_height_um"] = (sl[0].stop - sl[0].start) * px
                r["touches_border"] = bool(sl[0].start == 0 or sl[1].start == 0 or
                                           sl[0].stop == lab.shape[0] or sl[1].stop == lab.shape[1])
                if o["obj_shape"]:
                    r.update(shape_2d(lab[sl] == r["id"], px))
            if len(rows) > 1:
                from scipy.spatial import cKDTree
                pts = np.array([[r["centroid_x_um"], r["centroid_y_um"]] for r in rows])
                d, j = cKDTree(pts).query(pts, k=2)
                for r, dd, jj in zip(rows, d[:, 1], j[:, 1]):
                    r["nn_distance_um"] = float(dd)
                    r["nn_object"] = int(rows[jj]["id"]) + n_all
            areas = np.array([r["area_um2"] for r in rows], float)
            reg_area = (mask.size if reg is None else int(np.count_nonzero(reg))) * px * px
            s = {"objects": len(rows),
                 "total_area_um2": float(areas.sum()) if len(areas) else 0.0,
                 "mean_area_um2": float(areas.mean()) if len(areas) else float("nan"),
                 "median_area_um2": float(np.median(areas)) if len(areas) else float("nan"),
                 "sd_area_um2": float(areas.std(ddof=1)) if len(areas) > 1 else float("nan"),
                 "region_area_um2": reg_area,
                 "area_fraction_pct": 100.0 * float(areas.sum()) / reg_area if reg_area else float("nan"),
                 "objects_per_1000um2": 1000.0 * len(rows) / reg_area if reg_area else float("nan")}
            if o["obj_shape"]:
                for key in ("circularity", "feret_um", "aspect_ratio"):
                    v = np.array([r.get(key, np.nan) for r in rows], float)
                    v = v[np.isfinite(v)]
                    s[f"mean_{key}"] = float(v.mean()) if len(v) else float("nan")
        sel = lab > 0
        lab_all[sel] = lab[sel] + n_all
        for r in rows:
            r["id"] += n_all
            if three and r.get("nn_object"):
                r["nn_object"] += n_all
            r["region"] = nm
        s["region"] = nm
        rows_all += rows
        summ.append(s)
        n_all += n
    return lab_all, rows_all, summ
