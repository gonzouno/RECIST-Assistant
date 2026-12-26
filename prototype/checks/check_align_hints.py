"""Does a user's hint rescue an alignment that fails on its own?

Each pair is made hard on purpose: 40% of the follow-up scan is cut away at one end (a different scan range) and its
position information is reset to zero, so the scans start far apart. Then three runs: automatic, one "same level" hint,
one "same place" hint. The hint is taken from one tracked target lesion (its centre on both scans, from the hand-drawn
outlines); the error is measured on the OTHER tracked targets, as the distance between the aligned baseline centre and
the follow-up centre.

Usage: check_align_hints.py <train|test> <out.csv>
"""
import csv, os, sys
import numpy as np
from scipy import ndimage
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(12)
from recist_assistant.io import load_volume, load_labels
from recist_assistant.pipeline import align_verdict
from recist_assistant.register import register
from pairs import pairs, targets

subset, out_csv = sys.argv[1], sys.argv[2]
T = targets()
P = [(b, f) for b, f in pairs() if b["subset"] == subset and len(set(T.get(b["uuid"], {})) & set(T.get(f["uuid"], {}))) >= 2]
print(f"{subset} pairs with at least two shared targets: {len(P)}", flush=True)
w = csv.writer(open(out_csv, "w", newline=""))
w.writerow(["patient", "region", "base_date", "fu_date", "run", "bone_overlap", "verdict", "policy", "n_other", "median_mm", "max_mm", "bone_near"])
for b, f in P:
    vb, vf = load_volume(b["image"]), load_volume(f["image"])
    lb, lf = load_labels(b["mask"], vb), load_labels(f["mask"], vf)
    aliases = sorted(set(T[b["uuid"]]) & set(T[f["uuid"]]))
    cb = {a: np.array(ndimage.center_of_mass(lb == T[b["uuid"]][a][0])) for a in aliases}
    cf = {a: np.array(ndimage.center_of_mass(lf == T[f["uuid"]][a][0])) for a in aliases}
    # the hard follow-up: cut 40% of the slices from the end farther from the targets (keeping 20 mm around them), forget the position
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
    hint_a = aliases[0]
    others = aliases[1:]

    def errors(reg, img, cen):
        out = []
        for a in others:
            pb = vb.index_to_physical(cb[a])
            pf = np.array(img.TransformContinuousIndexToPhysicalPoint([float(v) for v in cen[a]]))
            out.append(float(np.linalg.norm(np.array(reg["transform"].TransformPoint(pb.tolist())) - pf)))
        return out

    runs = [("original pair, automatic", vf.img, cf, None),
            ("hard pair, automatic", hard, cfh, None),
            ("hard pair, same level", hard, cfh, [{"baseline": cb[hint_a].tolist(), "followup": cfh[hint_a].tolist(), "z_only": True}]),
            ("hard pair, same place", hard, cfh, [{"baseline": cb[hint_a].tolist(), "followup": cfh[hint_a].tolist(), "z_only": False}])]
    for name, img, cen, hints in runs:
        reg = register(vb.img, img, hints=hints)
        e = errors(reg, img, cen)
        w.writerow([b["patient"], b["region"], b["date"], f["date"], name, reg["bone_overlap"], align_verdict(reg.get("bone_near")), reg.get("hint_policy", ""), len(e), round(float(np.median(e)), 1), round(max(e), 1), reg.get("bone_near")])
        print(b["patient"], b["region"], b["date"], f["date"], f"| {name}: bone overlap {reg['bone_overlap']} ({align_verdict(reg.get('bone_near'))}); other targets median {np.median(e):.1f} max {max(e):.1f} mm (n={len(e)}) {reg.get('hint_policy', '')}", flush=True)
