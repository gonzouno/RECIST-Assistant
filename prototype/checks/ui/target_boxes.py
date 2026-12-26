"""Where the radiologist's tracked targets are on a pair, from the hand-drawn outlines: target_boxes.py <patient> <region> <nth pair> <out.json>

Used by the browser checks to know where to drag a box. Coordinates are voxel indices in the internal orientation.
"""
import json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))); sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from recist_assistant.io import load_volume, load_labels
from pairs import pairs, targets

pid, region, nth, out = int(sys.argv[1]), sys.argv[2], int(sys.argv[3]), sys.argv[4]
b, f = [p for p in pairs() if p[0]["patient"] == pid and p[0]["region"] == region][nth - 1]
T = targets()
names = json.load(open(b["labels"]))
res = {"baseline": b["image"], "followup": f["image"], "thickness": [b["slice_thickness"], f["slice_thickness"]], "dates": [b["date"], f["date"]], "targets": {}}


def box_of(mask):
    zs = np.flatnonzero(mask.any(axis=(0, 1))); z = int(zs[np.argmax([mask[:, :, k].sum() for k in zs])]); xy = np.argwhere(mask[:, :, z])
    return dict(z=z, x0=float(xy[:, 0].min()), y0=float(xy[:, 1].min()), x1=float(xy[:, 0].max()), y1=float(xy[:, 1].max()))


vb, vf = load_volume(b["image"]), load_volume(f["image"])
lb, lf = load_labels(b["mask"], vb), load_labels(f["mask"], vf)
for alias in sorted(set(T[b["uuid"]]) & set(T[f["uuid"]])):
    (vb_, rb), (vf_, rf) = T[b["uuid"]][alias], T[f["uuid"]][alias]
    kind, _, site = names[str(vb_)].partition(",")
    res["targets"][alias] = {"kind": kind, "site": site, "reported": [rb, rf], "baseline": box_of(lb == vb_), "followup": box_of(lf == vf_)}
json.dump(res, open(out, "w"), indent=1)
print({a: (t["kind"], t["site"], t["reported"]) for a, t in res["targets"].items()})
