"""Does holding matched bone in place after the deformable step (register._hold_bones) help, and what does it cost?

For every pair: the tool's rigid step, one run of the deformable step, and from that one field three versions:
nothing held (the tool before 2026-12-25), matched bone held where the deformable step carries it further than
SNAP_MM (the tool now), and all matched bone held (tried first, not kept). Compared: how well the bones match over
the whole scan and level by level (30 mm bands; the share of bone with the other scan's bone within 3 mm), the mean
difference in density inside the baseline's bone between the baseline and the aligned follow-up (what the
subtraction picture shows there; on the 3 mm working grid), how far each outlined target ends from the
radiologist's outline, and whether the rule that decides to hold at all (the skeleton as a whole moved by no more
than SOFT_MM) says yes.

Usage: check_hold_bones.py <train|test> <pairs.csv> <targets.csv>
"""
import csv, os, sys
import numpy as np
from scipy import ndimage
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(12)
from recist_assistant.io import load_volume, load_labels
from recist_assistant.pipeline import SECOND_TRY_BELOW
from recist_assistant.register import SOFT_MM, WORK_SPACING_MM, _bone_near, _bone_overlap, _bone_points, _covered, _demons, _hold_bones, _resample_iso, _skeleton_move, register
from pairs import pairs, targets

FAR, LEVEL_MM = -5000.0, 30


def bone_diff(fa, moving, fixed, tx):
    """Mean difference in density (HU, both clipped to -200..600) inside the baseline's bone between baseline and aligned follow-up, where the follow-up has data."""
    w = sitk.GetArrayFromImage(sitk.Resample(moving, fixed, tx, sitk.sitkLinear, FAR, sitk.sitkFloat32))
    m = (fa > 200) & (w > FAR / 2)
    return round(float(np.abs(np.clip(w, -200, 600) - np.clip(fa, -200, 600))[m].mean()), 1) if m.any() else None


def levels(fa, moving, fixed, tx):
    """Share of bone with the other scan's bone within 3 mm, per 30 mm band of the working grid (feet to head); None where there is too little bone."""
    w = sitk.GetArrayFromImage(sitk.Resample(moving, fixed, tx, sitk.sitkLinear, FAR, sitk.sitkFloat32))
    f = fa > 180
    a, b = f & (w > FAR / 2), w > 180
    na, nb = a & ndimage.binary_dilation(b), b & ndimage.binary_dilation(f)
    step, out = int(LEVEL_MM / WORK_SPACING_MM), []
    for k0 in range(0, fa.shape[0], step):
        sl = slice(k0, k0 + step); denom = int(a[sl].sum()) + int(b[sl].sum())
        out.append(round((int(na[sl].sum()) + int(nb[sl].sum())) / denom, 3) if denom >= 300 else None)
    return out


subset, out_p, out_t = sys.argv[1:4]
T = targets()
P = [(b, f) for b, f in pairs() if b["subset"] == subset]
print(f"{subset} pairs:", len(P), flush=True)
wp = csv.writer(open(out_p, "w", newline="")); wt = csv.writer(open(out_t, "w", newline=""))
wp.writerow(["patient", "region", "base_date", "fu_date", "skeleton_moved_mm", "rule_holds", "bones_held_share", "bones_were_moved_mm", "near_rigid", "near_soft", "near_held", "near_all_held",
             "levels", "levels_soft_worse_than_rigid", "levels_held_worse_than_rigid", "levels_all_held_worse_than_rigid", "worst_level_soft_minus_rigid", "worst_level_held_minus_rigid",
             "bone_diff_rigid_hu", "bone_diff_soft_hu", "bone_diff_held_hu", "bone_diff_all_held_hu"])
wt.writerow(["patient", "region", "base_date", "fu_date", "alias", "rigid_mm", "soft_mm", "held_mm", "all_held_mm"])
for b, f in P:
    vb, vf = load_volume(b["image"]), load_volume(f["image"])
    rigid = register(vb.img, vf.img, deformable=False, second_try_below=SECOND_TRY_BELOW)["rigid"]
    fixed = sitk.Clamp(_resample_iso(vb.img, WORK_SPACING_MM), sitk.sitkFloat32, -1000.0, 1000.0)
    moving = sitk.Clamp(_resample_iso(vf.img, WORK_SPACING_MM), sitk.sitkFloat32, -1000.0, 1000.0)
    deform, _ = _demons(fixed, moving, rigid)
    held, info = _hold_bones(deform, fixed, moving, rigid)
    every, _ = _hold_bones(deform, fixed, moving, rigid, moved_mm=0.0)
    soft_tx = sitk.CompositeTransform([rigid, deform])
    held_tx = sitk.CompositeTransform([rigid, held]) if held is not None else soft_tx
    all_tx = sitk.CompositeTransform([rigid, every]) if every is not None else soft_tx
    whole = _skeleton_move(_covered(_bone_points(fixed), rigid, moving), rigid, soft_tx)
    fa = sitk.GetArrayFromImage(fixed)
    L = [levels(fa, moving, fixed, t) for t in (rigid, soft_tx, held_tx, all_tx)]
    ok = [i for i in range(len(L[0])) if all(l[i] is not None for l in L)]
    d = [[l[i] - L[0][i] for i in ok] for l in L[1:]]
    row = [b["patient"], b["region"], b["date"], f["date"], round(whole, 1), whole <= SOFT_MM, info["bones_held_share"], info["bones_were_moved_mm"],
           *[_bone_near(fixed, moving, t) for t in (rigid, soft_tx, held_tx, all_tx)], len(ok), *[sum(1 for v in x if v < -0.03) for x in d], round(min(d[0]), 3), round(min(d[1]), 3),
           *[bone_diff(fa, moving, fixed, t) for t in (rigid, soft_tx, held_tx, all_tx)]]
    wp.writerow(row); print("pair", *row, flush=True)
    print("   levels rigid:", " ".join(f"{L[0][i]:.2f}" for i in ok), "| soft:", " ".join(f"{L[1][i]:.2f}" for i in ok), "| held:", " ".join(f"{L[2][i]:.2f}" for i in ok), flush=True)
    aliases = sorted(set(T.get(b["uuid"], {})) & set(T.get(f["uuid"], {})))
    if aliases:
        lb, lf = load_labels(b["mask"], vb), load_labels(f["mask"], vf)
        for a in aliases:
            pb = vb.index_to_physical(np.array(ndimage.center_of_mass(lb == T[b["uuid"]][a][0]))); pf = vf.index_to_physical(np.array(ndimage.center_of_mass(lf == T[f["uuid"]][a][0])))
            dd = [round(float(np.linalg.norm(np.array(t.TransformPoint(pb.tolist())) - pf)), 1) for t in (rigid, soft_tx, held_tx, all_tx)]
            wt.writerow([b["patient"], b["region"], b["date"], f["date"], a, *dd]); print("   target", a, *dd, flush=True)
