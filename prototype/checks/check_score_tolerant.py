"""Why do correctly aligned chest scans score lower than abdomen scans on bone overlap, and does a score that
tolerates a small offset tell a right alignment from a wrong one better?

For every baseline / follow-up pair of the subset: the tool's automatic alignment, then the same alignment moved
on purpose (along the body 5 to 40 mm both ways, sideways and front-to-back 10 and 20 mm both ways). At each
position, on the tool's 3 mm working grid:

  strict     Dice overlap of bone (what register._bone_overlap gives)
  near R     the share of bone voxels, of both scans together, that have bone of the other scan within R mm
             (R = 0 is the strict score)

each for bone taken as above 180 HU and as above 300 HU. For the unmoved alignment it also says where the
missing overlap is: bone of one scan that has the other scan's bone within 3 mm, within 6 mm, or further away,
and how far the outlined target lesions are from where the alignment sends them (the truth, where there is one).

Usage: check_score_tolerant.py <train|test> <out.csv>
"""
import csv, os, sys
import numpy as np
from scipy import ndimage
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(12)
from recist_assistant.io import load_volume, load_labels
from recist_assistant.register import register, _bone_overlap, _resample_iso, WORK_SPACING_MM
from pairs import pairs, targets

FAR = -5000.0
MOVES = [(0, 0, 0)] + [(0, 0, s * mm) for mm in (5, 10, 15, 20, 25, 30, 40) for s in (1, -1)] + [(s * mm, 0, 0) for mm in (10, 20) for s in (1, -1)] + [(0, s * mm, 0) for mm in (10, 20) for s in (1, -1)]
RADII = (0, 3, 6)
HUS = (180, 300)


def near_scores(f, da, warped):
    """{(hu, r): share of bone voxels of both scans with the other scan's bone within r mm}, and the voxel counts."""
    covered = warped > FAR / 2
    out, parts = {}, {}
    for hu in HUS:
        a, b = (f > hu) & covered, (warped > hu) & covered
        na, nb = int(a.sum()), int(b.sum())
        db = ndimage.distance_transform_edt(~b, sampling=WORK_SPACING_MM) if nb else np.full(f.shape, 1e9)
        for r in RADII:
            out[(hu, r)] = round(float((a & (db <= r + 1e-3)).sum() + (b & (da[hu] <= r + 1e-3)).sum()) / max(na + nb, 1), 3)
        parts[hu] = dict(n_base=na, n_fu=nb,
                         base_far=round(float((a & (db > 6.001)).sum()) / max(na, 1), 3), fu_far=round(float((b & (da[hu] > 6.001)).sum()) / max(nb, 1), 3))
    return out, parts


if __name__ == "__main__":
    subset, out_csv = sys.argv[1], sys.argv[2]
    T = targets()
    w = csv.writer(open(out_csv, "w", newline=""))
    w.writerow(["patient", "region", "base_date", "fu_date", "move_x", "move_y", "move_z", "moved_mm", "strict_engine"] + [f"near{r}_hu{hu}" for hu in HUS for r in RADII]
               + ["n_base_180", "n_fu_180", "base_far_180", "fu_far_180", "n_base_300", "n_fu_300", "base_far_300", "fu_far_300", "n_targets", "targets_median_mm", "targets_max_mm", "second_try_kept"])
    for b, f in pairs():
        if b["subset"] != subset:
            continue
        vb, vf = load_volume(b["image"]), load_volume(f["image"])
        r = register(vb.img, vf.img, second_try_below=0.50)
        aliases = sorted(set(T.get(b["uuid"], {})) & set(T.get(f["uuid"], {})))
        errs = []
        if aliases:
            lb, lf = load_labels(b["mask"], vb), load_labels(f["mask"], vf)
            for a in aliases:
                cb = np.array(ndimage.center_of_mass(lb == T[b["uuid"]][a][0])); cf = np.array(ndimage.center_of_mass(lf == T[f["uuid"]][a][0]))
                errs.append(float(np.linalg.norm(np.array(r["transform"].TransformPoint(vb.index_to_physical(cb).tolist())) - vf.index_to_physical(cf))))
        fixed = sitk.Clamp(_resample_iso(vb.img, WORK_SPACING_MM), sitk.sitkFloat32, -1000.0, 1000.0)
        moving = sitk.Clamp(_resample_iso(vf.img, WORK_SPACING_MM), sitk.sitkFloat32, -1000.0, 1000.0)
        fa = sitk.GetArrayFromImage(fixed)
        da = {hu: ndimage.distance_transform_edt(~(fa > hu), sampling=WORK_SPACING_MM) for hu in HUS}
        D = np.array(vb.img.GetDirection()).reshape(3, 3)
        for mv in MOVES:
            tx = r["transform"] if not any(mv) else sitk.CompositeTransform([r["transform"], sitk.TranslationTransform(3, [float(v) for v in D @ np.array(mv, float)])])
            warped = sitk.GetArrayFromImage(sitk.Resample(moving, fixed, tx, sitk.sitkLinear, FAR, sitk.sitkFloat32))
            sc, parts = near_scores(fa, da, warped)
            w.writerow([b["patient"], b["region"], b["date"], f["date"], *mv, int(np.linalg.norm(mv)), _bone_overlap(fixed, moving, tx)] + [sc[(hu, rr)] for hu in HUS for rr in RADII]
                       + [parts[180]["n_base"], parts[180]["n_fu"], parts[180]["base_far"], parts[180]["fu_far"], parts[300]["n_base"], parts[300]["n_fu"], parts[300]["base_far"], parts[300]["fu_far"],
                          len(errs), round(float(np.median(errs)), 1) if errs else "", round(max(errs), 1) if errs else "", bool(r.get("second_try_kept"))])
            if not any(mv):
                print(b["patient"], b["region"], b["date"], f["date"], "| aligned: strict", sc[(180, 0)], "near 3 mm", sc[(180, 3)], "near 6 mm", sc[(180, 6)], "| above 300 HU:", sc[(300, 0)], sc[(300, 3)], sc[(300, 6)],
                      "| bone with nothing within 6 mm: baseline", parts[180]["base_far"], "follow-up", parts[180]["fu_far"], "| targets", len(errs), "max", round(max(errs), 1) if errs else "-", flush=True)
