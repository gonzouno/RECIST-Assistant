"""Registration error at target lesions: distance between the mapped baseline centroid and the follow-up centroid.

Usage: check_register.py <out.csv> [pair_limit]
"""
import csv, os, sys, time
import numpy as np
from scipy import ndimage
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(12)
from recist_assistant.io import load_volume, load_labels
from recist_assistant.register import register, map_point
from pairs import pairs, targets

out_csv = sys.argv[1]
limit = int(sys.argv[2]) if len(sys.argv) > 2 else None
T = targets()
P = [(b, f) for b, f in pairs() if set(T.get(b["uuid"], {})) & set(T.get(f["uuid"], {}))]
if limit:
    P = P[::max(1, len(P) // limit)][:limit]
print("pairs with a shared target:", len(P), flush=True)
w = csv.writer(open(out_csv, "w", newline=""))
w.writerow(["patient", "subset", "region", "base_date", "fu_date", "alias", "none_mm", "rigid_mm", "final_mm", "deformable", "seconds"])
for b, f in P:
    vb, vf = load_volume(b["image"]), load_volume(f["image"])
    lb, lf = load_labels(b["mask"], vb), load_labels(f["mask"], vf)
    t0 = time.time()
    reg = register(vb.img, vf.img)
    dt = time.time() - t0
    for alias in sorted(set(T[b["uuid"]]) & set(T[f["uuid"]])):
        cb = np.array(ndimage.center_of_mass(lb == T[b["uuid"]][alias][0]))
        cf = np.array(ndimage.center_of_mass(lf == T[f["uuid"]][alias][0]))
        pf = vf.index_to_physical(cf)
        pb = vb.index_to_physical(cb)
        e0 = np.linalg.norm(pb - pf)
        er = np.linalg.norm(np.array(reg["rigid"].TransformPoint(pb.tolist())) - pf)
        ef = np.linalg.norm(np.array(reg["transform"].TransformPoint(pb.tolist())) - pf)
        w.writerow([b["patient"], b["subset"], b["region"], b["date"], f["date"], alias, round(e0, 1), round(er, 1), round(ef, 1), reg.get("deformable"), round(dt, 1)])
        print(b["patient"], b["region"], b["date"], "->", f["date"], alias, f"none {e0:.1f}  rigid {er:.1f}  final {ef:.1f} mm  ({dt:.0f}s)", flush=True)
