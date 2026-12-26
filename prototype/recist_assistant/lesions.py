"""Lesion instances from masks, and matching of baseline lesions to follow-up lesions."""
from __future__ import annotations

import numpy as np
from scipy import ndimage
from scipy.optimize import linear_sum_assignment

from .i18n import M

S26 = np.ones((3, 3, 3), bool)


def instances(mask: np.ndarray, spacing, min_volume_mm3: float = 15.0, start_label: int = 1) -> np.ndarray:
    """Split a 0/1 mask into 26-connected lesions, dropping specks below a minimum volume."""
    lab, n = ndimage.label(mask > 0, structure=S26)
    if n == 0:
        return lab.astype(np.int32)
    counts = np.bincount(lab.ravel(), minlength=n + 1)
    keep = counts * float(np.prod(spacing)) >= min_volume_mm3
    keep[0] = False
    remap = np.zeros(n + 1, np.int32)
    remap[keep] = np.arange(start_label, start_label + int(keep.sum()))
    return remap[lab]


def overlaps(a: np.ndarray, b: np.ndarray) -> dict[tuple[int, int], float]:
    """For every pair (label in a, label in b) that share voxels: the shared part as a fraction of the smaller lesion."""
    both = (a > 0) & (b > 0)
    if not both.any():
        return {}
    size_a, size_b = np.bincount(a.ravel()), np.bincount(b.ravel())
    pa, pb = a[both].astype(np.int64), b[both].astype(np.int64)
    m = int(b.max()) + 1
    key, cnt = np.unique(pa * m + pb, return_counts=True)
    return {(int(k // m), int(k % m)): float(c) / float(min(size_a[k // m], size_b[k % m])) for k, c in zip(key, cnt)}


def match(base_meas: dict[int, dict], fu_meas: dict[int, dict], overlap: dict[tuple[int, int], float],
          mapped_centroid_mm: dict[int, np.ndarray], fu_centroid_mm: dict[int, np.ndarray], tol_mm: float = 8.0, min_fraction: float = 0.2) -> list[dict]:
    """Group baseline and follow-up lesions.

    Step 1: lesions that share a substantial part after alignment (at least min_fraction of the smaller one) are
    linked; linked sets become groups, which is how a split (one baseline lesion, several follow-up pieces) or
    a merge shows up. A sliver of overlap between touching neighbours does not link them. Step 2: lesions left alone on
    both sides are paired one-to-one by distance between the aligned baseline centre and the follow-up
    centre, within a tolerance that grows with lesion size.
    Returns groups {"baseline": [labels], "followup": [labels], "kind", "how"}.
    """
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for b in base_meas:
        find(("b", b))
    for f in fu_meas:
        find(("f", f))
    for (b, f), n in overlap.items():
        if b in base_meas and f in fu_meas and n >= min_fraction:
            parent[find(("b", b))] = find(("f", f))
    groups = {}
    for node in list(parent):
        groups.setdefault(find(node), []).append(node)
    out, lone_b, lone_f = [], [], []
    for members in groups.values():
        bs = sorted(l for s, l in members if s == "b")
        fs = sorted(l for s, l in members if s == "f")
        if bs and fs:
            out.append({"baseline": bs, "followup": fs, "how": M("how.overlap")})
        elif bs:
            lone_b.append(bs[0])
        else:
            lone_f.append(fs[0])
    if lone_b and lone_f:
        cost = np.full((len(lone_b), len(lone_f)), 1e6)
        for i, b in enumerate(lone_b):
            for j, f in enumerate(lone_f):
                d = float(np.linalg.norm(mapped_centroid_mm[b] - fu_centroid_mm[f]))
                limit = tol_mm + 0.25 * (base_meas[b]["long_mm"] + fu_meas[f]["long_mm"])
                if d <= limit:
                    cost[i, j] = d
        ri, ci = linear_sum_assignment(cost)
        used_b, used_f = set(), set()
        for i, j in zip(ri, ci):
            if cost[i, j] < 1e6:
                out.append({"baseline": [lone_b[i]], "followup": [lone_f[j]], "how": M("how.nearest", mm=f"{cost[i, j]:.1f}")})
                used_b.add(lone_b[i])
                used_f.add(lone_f[j])
        lone_b = [b for b in lone_b if b not in used_b]
        lone_f = [f for f in lone_f if f not in used_f]
    out += [{"baseline": [b], "followup": [], "how": M("how.none")} for b in lone_b]
    out += [{"baseline": [], "followup": [f], "how": M("how.none")} for f in lone_f]
    for g in out:
        nb, nf = len(g["baseline"]), len(g["followup"])
        g["kind"] = ("matched" if (nb, nf) == (1, 1) else "split" if nb == 1 and nf > 1 else "merged" if nb > 1 and nf == 1
                     else "not found" if nf == 0 else "new" if nb == 0 else "complex")
    return out
