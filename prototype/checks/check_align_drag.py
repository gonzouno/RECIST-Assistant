"""Does dragging the follow-up skeleton into place rescue an alignment that fails on its own?

Pairs are made hard as in check_align_hints.py (40% of the follow-up scan cut away, position information reset).
After the automatic alignment of the hard pair, the follow-up scan is "dragged" the way the page's alignment check
does it (recist_assistant.register.placement_hint) and the tool aligns again from there.

Where the right place is: the automatic alignment of the ORIGINAL pair (right within 9 mm on every tracked target,
check_align_hints.py) carried over to the cut scan. A person lining up two skeleton pictures by eye will not hit it
exactly, so each drag misses on purpose:

  12 mm off (a)   the right drag plus (6, -6, 8) mm
  12 mm off (b)   the right drag plus (-8, 6, -6) mm
  25 mm off       the right drag plus (10, -10, 20) mm: a careless drag, about one vertebra out
  picture match   the drag that makes the two skeleton pictures correlate best (register.skeleton_match). No
                  knowledge of the right place; a crude stand-in for a person.

Also run: the automatic alignment with the tool's own second try (register(..., second_try_below=SECOND_TRY_BELOW)), on
the hard pair and on the original pair (where it must not make anything worse).

The error is measured on all tracked targets: distance between the aligned baseline centre and the follow-up
centre. Usage: check_align_drag.py <train|test> <out.csv>
"""
import csv, os, sys
import numpy as np
from scipy import ndimage
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(12)
from recist_assistant.io import load_volume, load_labels
from recist_assistant.pipeline import SECOND_TRY_BELOW, align_verdict
from recist_assistant.register import _rigid_part, _scan_boxes, placement_hint, register, register_once, skeleton_match, skeleton_views
from pairs import pairs, targets

MISSES = (("12 mm off (a)", [6.0, -6.0, 8.0]), ("12 mm off (b)", [-8.0, 6.0, -6.0]), ("25 mm off", [10.0, -10.0, 20.0]))


if __name__ == "__main__":
    subset, out_csv = sys.argv[1], sys.argv[2]
    T = targets()
    P = [(b, f) for b, f in pairs() if b["subset"] == subset and len(set(T.get(b["uuid"], {})) & set(T.get(f["uuid"], {}))) >= 2]
    print(f"{subset} pairs with at least two shared targets: {len(P)}", flush=True)
    w = csv.writer(open(out_csv, "w", newline=""))
    w.writerow(["patient", "region", "base_date", "fu_date", "run", "drag_mm", "drag_from_right_mm", "bone_overlap", "verdict", "policy", "n_targets", "median_mm", "max_mm", "bone_near", "second_try"])
    for b, f in P:
        vb, vf = load_volume(b["image"]), load_volume(f["image"])
        lb, lf = load_labels(b["mask"], vb), load_labels(f["mask"], vf)
        aliases = sorted(set(T[b["uuid"]]) & set(T[f["uuid"]]))
        cb = {a: np.array(ndimage.center_of_mass(lb == T[b["uuid"]][a][0])) for a in aliases}
        cf = {a: np.array(ndimage.center_of_mass(lf == T[f["uuid"]][a][0])) for a in aliases}
        nz, sz = vf.shape[2], vf.spacing[2]
        lo, hi = min(c[2] for c in cf.values()) - 20 / sz, max(c[2] for c in cf.values()) + 20 / sz
        cut = int(0.4 * nz)
        if nz - hi >= lo:
            z0, z1 = 0, int(max(hi + 1, nz - cut))
        else:
            z0, z1 = int(min(lo, cut)), nz
        hard = vf.img[:, :, z0:z1]
        hard.SetOrigin((0.0, 0.0, 0.0))
        cfh = {a: c - np.array([0, 0, z0]) for a, c in cf.items()}
        def errors(reg):
            out = []
            for a in aliases:
                pb = vb.index_to_physical(cb[a])
                pf = np.array(hard.TransformContinuousIndexToPhysicalPoint([float(v) for v in cfh[a]]))
                out.append(float(np.linalg.norm(np.array(reg["transform"].TransformPoint(pb.tolist())) - pf)))
            return out

        def report(name, reg, drag=None, exact=None, note=False):
            e = errors(reg)
            if note:
                reg = dict(reg, hint_policy=reg.get("second_try", "no second try needed"))
            dm = "" if drag is None else " ".join(f"{v:.0f}" for v in drag)
            de = "" if drag is None else round(float(np.linalg.norm(drag - exact)), 1)
            w.writerow([b["patient"], b["region"], b["date"], f["date"], name, dm, de, reg["bone_overlap"], align_verdict(reg.get("bone_near")), reg.get("hint_policy", ""), len(e), round(float(np.median(e)), 1), round(max(e), 1), reg.get("bone_near"), bool(reg.get("second_try_kept"))])
            print(b["patient"], b["region"], b["date"], f["date"], f"| {name}: " + (f"drag [{dm}] mm, {de} mm from right; " if drag is not None else "") +
                  f"bone overlap {reg['bone_overlap']} ({align_verdict(reg.get('bone_near'))}); targets median {np.median(e):.1f} max {max(e):.1f} mm (n={len(e)}) {reg.get('hint_policy', '')}", flush=True)

        orig = register_once(vb.img, vf.img, deformable=False)["transform"]   # the right place for the bones, from the uncut pair
        hard_pair, cen = hard, cfh
        hard, cfh = vf.img, cf
        report("original pair, automatic with a second try", register(vb.img, vf.img, second_try_below=SECOND_TRY_BELOW), note=True)
        hard, cfh = hard_pair, cen
        report("hard pair, automatic with a second try", register(vb.img, hard, second_try_below=SECOND_TRY_BELOW), note=True)
        auto = register_once(vb.img, hard)
        report("hard pair, automatic", auto)
        tx = auto["transform"]
        (blo, bhi), (flo, fhi) = _scan_boxes(vb.img, hard, tx)
        back = _rigid_part(tx).GetInverse()
        cut_origin = np.array(vf.img.TransformIndexToPhysicalPoint((0, 0, z0)))       # the cut scan's first voxel in the uncut scan's coordinates

        def right_drag():  # the drag that puts the middle of the cut scan's true position where the uncut pair's alignment has it
            # a baseline point p belongs at orig(p) - cut_origin in the cut scan; the current alignment shows that spot at back(...)
            best, at = None, None
            for _ in range(4):  # the middle of the overlap depends on the drag itself
                d = np.zeros(3) if best is None else best
                lo, hi = np.maximum(blo, flo + d), np.minimum(bhi, fhi + d)
                c = np.array(vb.img.GetOrigin()) + (lo + hi) / 2 if np.all(hi > lo) else np.array(vb.img.GetOrigin()) + (blo + bhi) / 2
                best = c - np.array(back.TransformPoint((np.array(orig.TransformPoint(c.tolist())) - cut_origin).tolist()))
            return best

        exact = right_drag()
        drags = [(f"hard pair, dragged: {name}", exact + np.array(off)) for name, off in MISSES] + [("hard pair, dragged: picture match", skeleton_match(skeleton_views(vb.img, hard, tx)))]
        for name, drag in drags:
            try:
                h = placement_hint(vb.img, hard, tx, drag)
            except ValueError as err:
                print(b["patient"], b["region"], f"| {name}: drag {drag.round(0)} refused: {err}", flush=True)
                continue
            h["placed"] = True
            report(name, register(vb.img, hard, hints=[h]), drag, exact)
