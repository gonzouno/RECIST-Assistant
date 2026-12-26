"""Check loading and measuring against the dataset: HU range, orientation, and the 82 reported diameters."""
import csv, glob, json, os, sys, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from recist_assistant.io import load_volume, load_labels
from recist_assistant.measure import measure_lesion
from scipy import ndimage

from pairs import ROOT
rec = list(csv.DictReader(open(os.path.join(ROOT, "recist_measurements.csv"))))
by = {}
for r in rec:
    by.setdefault((r["region"], r["subset"], f"{int(r['patient_id']):03d}_{r['uuid']}"), []).append(r)
rows = []; t0 = time.time(); first = True
for (region, subset, base), rs in sorted(by.items()):
    d = os.path.join(ROOT, "images", region, subset)
    vol = load_volume(os.path.join(d, "images", base + ".nii.gz"))
    lab = load_labels(os.path.join(d, "masks", base + ".nii.gz"), vol)
    names = json.load(open(os.path.join(d, "labels", base + ".json")))
    if first:
        a = vol.arr
        print("first volume:", base[:20], "shape", vol.shape, "spacing", np.round(vol.spacing, 3), "HU min/max", float(a.min()), float(a.max()),
              "direction", np.round(vol.img.GetDirection(), 2).tolist())
        first = False
    objs = ndimage.find_objects(lab)
    for r in rs:
        L = int(r["lesion_label_value"]); sl = objs[L - 1]
        m = measure_lesion(lab[sl] == L, vol.spacing, offset=[s.start for s in sl])
        rows.append((names[str(L)].split(",")[0], float(r["recist_measurement_mm"]), m["long_mm"], m["short_mm"]))
print("targets measured:", len(rows), "in", round(time.time() - t0), "s")
for kind, col, nm in (("m", 2, "long axis"), ("t", 2, "long axis"), ("n", 3, "short axis (on the long-axis slice)")):
    sel = [x for x in rows if x[0] == kind]
    rep = np.array([x[1] for x in sel]); v = np.array([x[col] for x in sel]); d = v - rep
    print(f"  kind {kind} n={len(sel):2d} {nm}: mean diff {d.mean():+.2f} mm, median |diff| {np.median(np.abs(d)):.2f}, within 20%: {int((np.abs(d) <= 0.2 * rep).sum())}")
