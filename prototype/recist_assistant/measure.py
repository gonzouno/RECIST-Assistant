"""Lesion measurements on the scan's own grid: volume, longest axial diameter, perpendicular short axis.

Longest diameter: the longest straight line between two boundary pixels of one axial slice that stays inside
the lesion. Short axis: the longest line inside the lesion perpendicular to it. Lengths are edge to edge
(centre-to-centre distance plus one pixel).
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage
from scipy.spatial import ConvexHull

MAX_BOUNDARY = 260  # boundary points kept per slice when searching chords
SAMPLES = 48  # samples along a chord when testing that it stays inside


def _boundary(sl: np.ndarray) -> np.ndarray:
    return np.argwhere(sl & ~ndimage.binary_erosion(sl, border_value=0))


def _inside_fraction(sl: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Share of sample points on each segment a[i]->b[i] that fall on lesion pixels."""
    t = np.linspace(0.0, 1.0, SAMPLES)[None, :, None]
    pts = a[:, None, :] * (1 - t) + b[:, None, :] * t
    ij = np.rint(pts).astype(int)
    return sl[ij[..., 0], ij[..., 1]].mean(axis=1)


def _hull_diameter(pts_mm: np.ndarray) -> float:
    if len(pts_mm) < 2:
        return 0.0
    try:
        h = pts_mm[ConvexHull(pts_mm).vertices] if len(pts_mm) >= 3 else pts_mm
    except Exception:
        h = pts_mm
    d = h[:, None] - h[None]
    return float(np.sqrt((d ** 2).sum(-1).max()))


def longest_inside_chord(sl: np.ndarray, sp: np.ndarray):
    """Longest chord between boundary pixels that stays inside the slice mask.

    Returns (length_mm_centre_to_centre, p0, p1) with points in pixel coordinates, or (0, None, None).
    """
    b = _boundary(sl)
    if len(b) < 2:
        return 0.0, None, None
    if len(b) > MAX_BOUNDARY:
        b = b[np.linspace(0, len(b) - 1, MAX_BOUNDARY).astype(int)]
    bm = b * sp
    d = np.sqrt(((bm[:, None] - bm[None]) ** 2).sum(-1))
    iu = np.triu_indices(len(b), 1)
    order = np.argsort(-d[iu])
    for start in range(0, len(order), 512):
        sel = order[start:start + 512]
        i, j = iu[0][sel], iu[1][sel]
        ok = _inside_fraction(sl, b[i].astype(float), b[j].astype(float)) >= 0.97
        if ok.any():
            k = int(np.argmax(ok))
            return float(d[i[k], j[k]]), b[i[k]].astype(float), b[j[k]].astype(float)
    return 0.0, None, None


def perpendicular_chord(sl: np.ndarray, sp: np.ndarray, p0: np.ndarray, p1: np.ndarray):
    """Longest run of lesion pixels along lines perpendicular to p0->p1. Returns (length_mm, q0, q1)."""
    u = (p1 - p0) * sp
    L = np.linalg.norm(u)
    if L == 0:
        return 0.0, None, None
    u = u / L
    v = np.array([-u[1], u[0]])
    step = float(min(sp)) * 0.5
    reach = float(np.hypot(*(np.array(sl.shape) * sp)))
    n_t = max(2, int(L / step) + 1)
    s = np.arange(-reach, reach + step, step)
    best = (0.0, None, None)
    base = p0 * sp
    for t in np.linspace(0, L, n_t):
        pts = (base + u * t)[None, :] + s[:, None] * v[None, :]
        ij = np.rint(pts / sp).astype(int)
        valid = (ij[:, 0] >= 0) & (ij[:, 0] < sl.shape[0]) & (ij[:, 1] >= 0) & (ij[:, 1] < sl.shape[1])
        on = np.zeros(len(s), bool)
        on[valid] = sl[ij[valid, 0], ij[valid, 1]]
        if not on.any():
            continue
        dd = np.diff(np.concatenate(([0], on.view(np.int8), [0])))
        st, en = np.flatnonzero(dd == 1), np.flatnonzero(dd == -1)
        k = int(np.argmax(en - st))
        length = (en[k] - 1 - st[k]) * step
        if length > best[0]:
            best = (float(length), pts[st[k]] / sp, pts[en[k] - 1] / sp)
    return best


def measure_lesion(mask: np.ndarray, spacing: np.ndarray, offset=(0, 0, 0)) -> dict:
    """Measure one lesion given its boolean mask (x, y, z), possibly a crop with an index offset."""
    sp = np.asarray(spacing, float)
    off = np.asarray(offset, float)
    nvox = int(mask.sum())
    out = {"voxels": nvox, "volume_mm3": round(nvox * float(np.prod(sp)), 1), "long_mm": 0.0, "short_mm": 0.0,
           "slice": None, "long_p0": None, "long_p1": None, "short_p0": None, "short_p1": None, "n_slices": 0}
    if nvox == 0:
        return out
    px = float(np.mean(sp[:2]))
    zs = np.flatnonzero(mask.any(axis=(0, 1)))
    out["n_slices"] = int(len(zs))
    # visit slices from the largest hull diameter down; stop when no slice can beat the best chord
    bounds = sorted(((_hull_diameter(np.argwhere(mask[:, :, z]) * sp[:2]), int(z)) for z in zs), reverse=True)
    best = (-1.0, None, None, None)
    for ub, z in bounds:
        if ub <= best[0]:
            break
        L, p0, p1 = longest_inside_chord(mask[:, :, z], sp[:2])
        if p0 is not None and L > best[0]:
            best = (L, p0, p1, z)
    if best[1] is None:  # a single pixel
        c = np.argwhere(mask)[0]
        out.update(long_mm=round(px, 2), short_mm=round(px, 2), slice=int(c[2] + off[2]))
        return out
    L, p0, p1, z = best
    S, q0, q1 = perpendicular_chord(mask[:, :, z], sp[:2], p0, p1)
    out.update(long_mm=round(L + px, 2), slice=int(z + off[2]),
               long_p0=[round(float(p0[0] + off[0]), 2), round(float(p0[1] + off[1]), 2)],
               long_p1=[round(float(p1[0] + off[0]), 2), round(float(p1[1] + off[1]), 2)])
    if q0 is not None:
        out.update(short_mm=round(S + px, 2),
                   short_p0=[round(float(q0[0] + off[0]), 2), round(float(q0[1] + off[1]), 2)],
                   short_p1=[round(float(q1[0] + off[0]), 2), round(float(q1[1] + off[1]), 2)])
    else:
        out["short_mm"] = round(px, 2)
    return out


def measure_labels(labels: np.ndarray, spacing: np.ndarray, pad: int = 1) -> dict[int, dict]:
    """Measure every label of an instance map. Returns {label: measurement}, with bounding box and centroid."""
    res = {}
    for lab, sl in enumerate(ndimage.find_objects(labels), start=1):
        if sl is None:
            continue
        sl = tuple(slice(max(0, s.start - pad), min(n, s.stop + pad)) for s, n in zip(sl, labels.shape))
        m = labels[sl] == lab
        r = measure_lesion(m, spacing, offset=[s.start for s in sl])
        idx = np.argwhere(m)
        off = np.array([s.start for s in sl])
        r["bbox_min"] = [int(v) for v in idx.min(0) + off]
        r["bbox_max"] = [int(v) for v in idx.max(0) + off]
        r["centroid"] = [round(float(v), 2) for v in idx.mean(0) + off]
        res[lab] = r
    return res
