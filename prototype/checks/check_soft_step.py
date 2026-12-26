"""How far does the deformable step move the skeleton, and can a number tell its normal work from undoing a
position the user set?

Same hard training pairs as check_align_snap.py. For each pair two situations:

  normal   the rigid step was free to find its own best fit from a position 6 mm off; the deformable step then
           does what it is for (soft tissue, ribs that moved with breathing)
  undoing  the rigid position is held 12 mm or 25 mm from the right place and the deformable step runs on top:
           whatever it does to the skeleton as a whole is undoing the user's position

Measured on the places of the baseline skeleton that the follow-up scan shows (register._bone_points, _covered):
the displacement the deformable step adds at each place. Printed: the median length, the 25th and 10th
percentile of the length (if the whole skeleton moved, even the places that moved least moved), and the length
of the component-wise median vector.

Usage: check_soft_step.py <train|test> <out.csv>
"""
import csv, os, sys
import numpy as np
from scipy import ndimage
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(12)
from recist_assistant.io import load_volume, load_labels
from recist_assistant.register import WORK_SPACING_MM, _bone_points, _covered, _euler, _resample_iso, _rigid_part, _scan_boxes, placement_hint, register_once
from pairs import pairs, targets

if __name__ == "__main__":
    subset, out_csv = sys.argv[1], sys.argv[2]
    T = targets()
    P = [(b, f) for b, f in pairs() if b["subset"] == subset and len(set(T.get(b["uuid"], {})) & set(T.get(f["uuid"], {}))) >= 2]
    w = csv.writer(open(out_csv, "w", newline=""))
    w.writerow(["patient", "region", "base_date", "fu_date", "situation", "n_places", "median_mm", "p25_mm", "p10_mm", "median_vector_mm", "mean_vector_mm", "bone_overlap", "targets_max_mm"])
    for b, f in P:
        vb, vf = load_volume(b["image"]), load_volume(f["image"])
        lb, lf = load_labels(b["mask"], vb), load_labels(f["mask"], vf)
        aliases = sorted(set(T[b["uuid"]]) & set(T[f["uuid"]]))
        cb = {a: np.array(ndimage.center_of_mass(lb == T[b["uuid"]][a][0])) for a in aliases}
        cf = {a: np.array(ndimage.center_of_mass(lf == T[f["uuid"]][a][0])) for a in aliases}
        nz, sz = vf.shape[2], vf.spacing[2]
        lo, hi = min(c[2] for c in cf.values()) - 20 / sz, max(c[2] for c in cf.values()) + 20 / sz
        cut = int(0.4 * nz)
        z0, z1 = (0, int(max(hi + 1, nz - cut))) if nz - hi >= lo else (int(min(lo, cut)), nz)
        hard = vf.img[:, :, z0:z1]
        hard.SetOrigin((0.0, 0.0, 0.0))
        cfh = {a: c - np.array([0, 0, z0]) for a, c in cf.items()}
        errors = lambda tx: [float(np.linalg.norm(np.array(tx.TransformPoint(vb.index_to_physical(cb[a]).tolist())) - np.array(hard.TransformContinuousIndexToPhysicalPoint([float(v) for v in cfh[a]])))) for a in aliases]
        orig = register_once(vb.img, vf.img, deformable=False)["transform"]
        tx = register_once(vb.img, hard)["transform"]
        (blo, bhi), (flo, fhi) = _scan_boxes(vb.img, hard, tx)
        back = _rigid_part(tx).GetInverse()
        cut_origin = np.array(vf.img.TransformIndexToPhysicalPoint((0, 0, z0)))
        exact = None
        for _ in range(4):
            d = np.zeros(3) if exact is None else exact
            lo_, hi_ = np.maximum(blo, flo + d), np.minimum(bhi, fhi + d)
            c = np.array(vb.img.GetOrigin()) + (lo_ + hi_) / 2 if np.all(hi_ > lo_) else np.array(vb.img.GetOrigin()) + (blo + bhi) / 2
            exact = c - np.array(back.TransformPoint((np.array(orig.TransformPoint(c.tolist())) - cut_origin).tolist()))
        fixed = sitk.Clamp(_resample_iso(vb.img, WORK_SPACING_MM), sitk.sitkFloat32, -1000.0, 1000.0)
        all_bones = _bone_points(fixed)

        def report(name, reg):
            rigid, full = reg["rigid"], reg["transform"]
            pts = _covered(all_bones, rigid, hard)
            if not reg["deformable"] or len(pts) == 0:
                print(b["patient"], b["region"], f["date"], f"| {name}: no deformable step ({reg.get('deformable_error', '')})", flush=True); return
            v = np.array([np.array(full.TransformPoint(q)) - np.array(rigid.TransformPoint(q)) for q in pts.tolist()])
            n = np.linalg.norm(v, axis=1); e = errors(full)
            vals = [round(float(x), 1) for x in (np.median(n), np.percentile(n, 25), np.percentile(n, 10), np.linalg.norm(np.median(v, axis=0)), np.linalg.norm(v.mean(0)))]
            w.writerow([b["patient"], b["region"], b["date"], f["date"], name, len(pts)] + vals + [reg["bone_overlap"], round(max(e), 1)])
            print(b["patient"], b["region"], f["date"], f"| {name}: {len(pts)} places; the deformable step moves them median {vals[0]}, 25th percentile {vals[1]}, 10th percentile {vals[2]} mm; "
                  f"median vector {vals[3]}, mean vector {vals[4]} mm; bone overlap {reg['bone_overlap']}; targets at most {max(e):.1f} mm from the outlines", flush=True)

        h = dict(placement_hint(vb.img, hard, tx, exact + np.array([3.0, -3.0, 4.0])), placed=True)
        report("normal", register_once(vb.img, hard, hints=[h], snap_mm=None))
        for name, miss in (("undoing 12 mm", [6.0, -6.0, 8.0]), ("undoing 25 mm", [10.0, -10.0, 20.0])):
            held = _euler(placement_hint(vb.img, hard, tx, exact + np.array(miss))["rigid"])
            report(name, register_once(vb.img, hard, deformable=True, rigid_given=held))
