"""Matching check on hand-drawn outlines: do the baseline and follow-up outlines of each tracked target land in one group?

Usage: check_match.py <out.csv>
"""
import csv, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(8)
from recist_assistant.io import load_volume, load_labels
from recist_assistant.lesions import match, overlaps
from recist_assistant.measure import measure_labels
from recist_assistant.register import register, warp_to_baseline
from pairs import pairs, targets

T = targets()
w = csv.writer(open(sys.argv[1], "w", newline=""))
w.writerow(["patient", "subset", "region", "base_date", "fu_date", "alias", "n_base", "n_fu", "outcome", "group_kind", "how", "group_base", "group_fu"])
for b, f in pairs():
    shared = sorted(set(T.get(b["uuid"], {})) & set(T.get(f["uuid"], {})))
    if not shared:
        continue
    vb, vf = load_volume(b["image"]), load_volume(f["image"])
    lb, lf = load_labels(b["mask"], vb), load_labels(f["mask"], vf)
    tx = register(vb.img, vf.img)["transform"]
    mb, mf = measure_labels(lb, vb.spacing), measure_labels(lf, vf.spacing)
    img = sitk.GetImageFromArray(np.ascontiguousarray(lf.transpose(2, 1, 0)).astype(np.int16)); img.CopyInformation(vf.img)
    f_on_b = sitk.GetArrayFromImage(warp_to_baseline(tx, vb.img, img, labels=True)).transpose(2, 1, 0)
    mapped = {k: np.array(tx.TransformPoint(vb.index_to_physical(m["centroid"]).tolist())) for k, m in mb.items()}
    fc = {k: vf.index_to_physical(m["centroid"]) for k, m in mf.items()}
    groups = match(mb, mf, overlaps(lb, f_on_b), mapped, fc)
    kinds = {}
    for g in groups:
        kinds[g["kind"]] = kinds.get(g["kind"], 0) + 1
    for alias in shared:
        lab_b, lab_f = T[b["uuid"]][alias][0], T[f["uuid"]][alias][0]
        g = next(g for g in groups if lab_b in g["baseline"])
        outcome = "same group, one to one" if g["followup"] == [lab_f] and g["baseline"] == [lab_b] else "same group, with others" if lab_f in g["followup"] else "WRONG" if g["followup"] else "MISSED"
        w.writerow([b["patient"], b["subset"], b["region"], b["date"], f["date"], alias, len(mb), len(mf), outcome, g["kind"], g["how"], g["baseline"], g["followup"]])
    print(b["patient"], b["region"], b["date"], "->", f["date"], "lesions", len(mb), "->", len(mf), kinds, flush=True)
