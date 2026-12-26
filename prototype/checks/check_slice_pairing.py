"""Which follow-up slice belongs to a baseline slice: paired by soft tissue (what the page did) or by bones?

For every pair, the tool's own alignment. For every baseline slice two pairings, both taken at the middle of the
picture: through the whole alignment (rigid, then soft tissue), and through its rigid part only (bones). Written out:
how far apart the two pairings are along the body, and for every outlined target how far the paired follow-up slice
is from the slice where the radiologist outlined the target at follow-up (measured along the body, centre to centre).
Third figure for comparison: the whole alignment applied at the target itself, which is where the page goes when a
lesion is clicked.

Usage: check_slice_pairing.py <train|test> <targets.csv> <pairs.csv>
"""
import csv, os, sys
import numpy as np
from scipy import ndimage
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(12)
from recist_assistant.io import load_volume, load_labels
from recist_assistant.pipeline import SECOND_TRY_BELOW
from recist_assistant.register import _rigid_part, map_point, register
from pairs import pairs, targets

subset, out_t, out_p = sys.argv[1], sys.argv[2], sys.argv[3]
T = targets()
P = [(b, f) for b, f in pairs() if b["subset"] == subset and set(T.get(b["uuid"], {})) & set(T.get(f["uuid"], {}))]
print(f"{subset} pairs with a shared target:", len(P), flush=True)
wt = csv.writer(open(out_t, "w", newline="")); wp = csv.writer(open(out_p, "w", newline=""))
wt.writerow(["patient", "region", "base_date", "fu_date", "alias", "base_slice", "fu_slice_true", "by_soft_tissue_mm", "by_bones_mm", "at_the_target_mm", "pairings_apart_here_mm"])
wp.writerow(["patient", "region", "base_date", "fu_date", "slices_both_scans_show", "apart_median_mm", "apart_p90_mm", "apart_max_mm", "share_apart_5mm", "share_apart_10mm", "soft_tissue_aligned", "bone_near"])
for b, f in P:
    vb, vf = load_volume(b["image"]), load_volume(f["image"])
    lb, lf = load_labels(b["mask"], vb), load_labels(f["mask"], vf)
    reg = register(vb.img, vf.img, second_try_below=SECOND_TRY_BELOW)
    tx, rig = reg["transform"], _rigid_part(reg["transform"])
    nx, ny, nz = vb.img.GetSize(); fz, dz = vf.img.GetSize()[2], vf.img.GetSpacing()[2]
    soft = np.array([map_point(tx, vb.img, vf.img, [nx / 2.0, ny / 2.0, z])[2] for z in range(nz)])
    bone = np.array([map_point(rig, vb.img, vf.img, [nx / 2.0, ny / 2.0, z])[2] for z in range(nz)])
    both = (bone >= 0) & (bone <= fz - 1) & (soft >= 0) & (soft <= fz - 1)
    apart = np.abs(soft - bone)[both] * dz
    row = [b["patient"], b["region"], b["date"], f["date"], int(both.sum()), round(float(np.median(apart)), 1), round(float(np.percentile(apart, 90)), 1), round(float(apart.max()), 1),
           round(float((apart >= 5).mean()), 2), round(float((apart >= 10).mean()), 2), reg.get("deformable"), reg.get("bone_near")]
    wp.writerow(row); print("pair", *row, flush=True)
    for alias in sorted(set(T[b["uuid"]]) & set(T[f["uuid"]])):
        cb = np.array(ndimage.center_of_mass(lb == T[b["uuid"]][alias][0])); cf = np.array(ndimage.center_of_mass(lf == T[f["uuid"]][alias][0]))   # x, y, z
        zb = int(round(cb[2])); zt = cf[2]
        at = map_point(tx, vb.img, vf.img, [float(cb[0]), float(cb[1]), float(cb[2])])[2]
        r = [b["patient"], b["region"], b["date"], f["date"], alias, zb + 1, round(float(zt) + 1, 1), round(abs(round(float(np.clip(soft[zb], 0, fz - 1))) - zt) * dz, 1),
             round(abs(round(float(np.clip(bone[zb], 0, fz - 1))) - zt) * dz, 1), round(abs(at - zt) * dz, 1), round(abs(soft[zb] - bone[zb]) * dz, 1)]
        wt.writerow(r); print("  target", *r, flush=True)
