"""What happens to a position the user sets by dragging, now that the tool may shift it by at most SNAP_MM.

Same hard pairs as check_align_drag.py (40% of the follow-up scan cut away, position information reset) and the
same idea of the right drag. Each simulated drag misses the right place on purpose:

  6 mm off    the right drag plus (3, -3, 4) mm: a careful drag
  12 mm off   the right drag plus (6, -6, 8) mm
  25 mm off   the right drag plus (10, -10, 20) mm: about one vertebra out

For each: the alignment from that position (what "Apply" gives), and, if the tool then offers a suggestion, the
alignment after taking the suggestion ("Show me", then "Apply"). Reported: how far the finished alignment, soft
tissue step included, puts the tracked targets from where the user's position alone puts them (an independent
measure of "it stays where I put it": the tool's own figure is shifted_mm, a median over the skeleton), and the
error on the tracked targets against the radiologist's outlines.

Usage: check_align_snap.py <train|test> <out.csv>
"""
import csv, os, sys
import numpy as np
from scipy import ndimage
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(12)
from recist_assistant.io import load_volume, load_labels
from recist_assistant.pipeline import align_verdict
from recist_assistant.register import SNAP_MM, TURN_DEG, _euler, _rigid_part, _scan_boxes, placement_hint, register, register_once
from pairs import pairs, targets

MISSES = (("6 mm off", [3.0, -3.0, 4.0]), ("12 mm off", [6.0, -6.0, 8.0]), ("25 mm off", [10.0, -10.0, 20.0]))

if __name__ == "__main__":
    subset, out_csv = sys.argv[1], sys.argv[2]
    T = targets()
    P = [(b, f) for b, f in pairs() if b["subset"] == subset and len(set(T.get(b["uuid"], {})) & set(T.get(f["uuid"], {}))) >= 2]
    print(f"{subset} pairs with at least two shared targets: {len(P)}; the tool may shift a placed position by at most {SNAP_MM} mm and turn it by at most {TURN_DEG} degrees", flush=True)
    w = csv.writer(open(out_csv, "w", newline=""))
    w.writerow(["patient", "region", "base_date", "fu_date", "drag", "step", "drag_from_right_mm", "targets_from_placed_max_mm", "skeleton_shifted_mm", "turned_deg", "rigid_kept_as_placed", "suggestion_mm", "suggestion_turn_deg",
                "bone_overlap", "verdict", "n_targets", "median_mm", "max_mm", "soft_tissue_aligned", "soft_moved_skeleton_mm", "there_and_back_max_mm", "seconds", "policy", "bone_near"])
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

        def errors(tx):
            return [float(np.linalg.norm(np.array(tx.TransformPoint(vb.index_to_physical(cb[a]).tolist())) -
                                         np.array(hard.TransformContinuousIndexToPhysicalPoint([float(v) for v in cfh[a]])))) for a in aliases]

        def apart(tx_a, tx_b):  # how far apart two alignments put the tracked targets
            return max(float(np.linalg.norm(np.array(tx_a.TransformPoint(vb.index_to_physical(cb[a]).tolist())) - np.array(tx_b.TransformPoint(vb.index_to_physical(cb[a]).tolist())))) for a in aliases)

        orig = register_once(vb.img, vf.img, deformable=False)["transform"]   # the right place for the bones, from the uncut pair
        tx = register_once(vb.img, hard)["transform"]                          # what the pictures show before the drag
        (blo, bhi), (flo, fhi) = _scan_boxes(vb.img, hard, tx)
        back = _rigid_part(tx).GetInverse()
        cut_origin = np.array(vf.img.TransformIndexToPhysicalPoint((0, 0, z0)))
        exact = None
        for _ in range(4):  # the middle of the overlap depends on the drag itself
            d = np.zeros(3) if exact is None else exact
            lo_, hi_ = np.maximum(blo, flo + d), np.minimum(bhi, fhi + d)
            c = np.array(vb.img.GetOrigin()) + (lo_ + hi_) / 2 if np.all(hi_ > lo_) else np.array(vb.img.GetOrigin()) + (blo + bhi) / 2
            exact = c - np.array(back.TransformPoint((np.array(orig.TransformPoint(c.tolist())) - cut_origin).tolist()))

        def there_and_back(reg):  # the opposite direction as the pipeline makes it for a placed position; how far a target ends from where it started after going to the follow-up scan and back
            if not reg["deformable"]:
                return 0.0   # the opposite direction is then the same rigid position turned round
            back = register_once(hard, vb.img, deformable=True, rigid_given=reg["rigid"].GetInverse())["transform"]
            return max(float(np.linalg.norm(np.array(back.TransformPoint(reg["transform"].TransformPoint(vb.index_to_physical(cb[a]).tolist()))) - vb.index_to_physical(cb[a]))) for a in aliases)

        def row(name, step, reg, hint, miss):
            off = apart(reg["transform"], _euler(hint["rigid"]))   # how far the finished alignment moves the targets from where the user's position puts them
            e, sug = errors(reg["transform"]), reg.get("suggestion")
            w.writerow([b["patient"], b["region"], b["date"], f["date"], name, step, miss, round(off, 1), reg.get("shifted_mm"), reg.get("turned_deg"), reg.get("hint_kept"), sug["moved_mm"] if sug else "", sug["turned_deg"] if sug else "",
                        reg["bone_overlap"], align_verdict(reg.get("bone_near")), len(e), round(float(np.median(e)), 1), round(max(e), 1), reg["deformable"], reg.get("soft_moved_mm", ""), round(there_and_back(reg), 1), reg["seconds"], reg.get("hint_policy", ""), reg.get("bone_near")])
            print(b["patient"], b["region"], b["date"], f["date"], f"| {name}, {step}: targets at most {off:.1f} mm from where the position put them (skeleton shifted {reg.get('shifted_mm')} mm, turned {reg.get('turned_deg')} deg); bone overlap {reg['bone_overlap']} "
                  f"({align_verdict(reg.get('bone_near'))}); targets median {np.median(e):.1f} max {max(e):.1f} mm from the outlines; soft tissue {'aligned' if reg['deformable'] else 'not aligned'}; {reg['seconds']:.0f}s; "
                  + (f"suggestion {sug['moved_mm']} mm and {sug['turned_deg']} deg; " if sug else "") + reg.get("hint_policy", ""), flush=True)

        for name, miss in MISSES:
            try:
                h = dict(placement_hint(vb.img, hard, tx, exact + np.array(miss)), placed=True)
            except ValueError as err:
                print(b["patient"], b["region"], f"| {name}: drag refused: {err}", flush=True)
                continue
            m = round(float(np.linalg.norm(miss)), 1)
            reg = register(vb.img, hard, hints=[h])
            row(name, "applied", reg, h, m)
            if reg.get("suggestion"):
                h2 = dict(placement_hint(vb.img, hard, _euler(reg["suggestion"]["rigid"]), [0.0, 0.0, 0.0]), placed=True)   # as the page does it: the suggested position is taken whole
                row(name, "suggestion taken", register(vb.img, hard, hints=[h2]), h2, m)
