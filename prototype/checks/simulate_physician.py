"""Simulated physician review through the review server's API, using the hand-drawn outlines to place the boxes.

It does what a physician would do on the page: deselect a false target, draw a box around a missed target,
accept or correct the follow-up outline, confirm. Usage: simulate_physician.py <case> <patient> <region> <nth> [alias ...]
The server is taken to run on 127.0.0.1:8765 with its cases in prototype/cases; CHECK_URL and CHECK_CASES name another one.
"""
import json, os, sys, urllib.request
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from recist_assistant.io import load_volume, load_labels
from pairs import pairs, targets

case, pid, region, nth = sys.argv[1], int(sys.argv[2]), sys.argv[3], int(sys.argv[4])
todo = sys.argv[5:]
URL = os.environ.get("CHECK_URL", "http://127.0.0.1:8765") + "/api/case/" + case
CASES = os.environ.get("CHECK_CASES") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cases")
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def call(path="", body=None, method=None):
    req = urllib.request.Request(URL + path, data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method=method)
    return json.load(opener.open(req, timeout=600))

T = targets()
b, f = [p for p in pairs() if p[0]["patient"] == pid and p[0]["region"] == region][nth - 1]
d = call()
vol = {"baseline": load_volume(b["image"]), "followup": load_volume(f["image"])}
hand = {"baseline": load_labels(b["mask"], vol["baseline"]), "followup": load_labels(f["mask"], vol["followup"])}
ours = {k: load_labels(os.path.join(CASES, case, f"{k}_lesions.nii.gz"), vol[k]) for k in vol}
names = json.load(open(b["labels"]))

def box_of(mask):
    zs = np.flatnonzero(mask.any(axis=(0, 1))); z = int(zs[np.argmax([mask[:, :, k].sum() for k in zs])]); xy = np.argwhere(mask[:, :, z])
    return dict(z=z, x0=float(xy[:, 0].min()), y0=float(xy[:, 1].min()), x1=float(xy[:, 0].max()), y1=float(xy[:, 1].max()))

# 1. deselect suggested targets that have no hand-drawn lesion under their baseline outline (false detections)
for l in d["lesions"]:
    if l["target"] and l["baseline"]:
        m = np.isin(ours["baseline"], l["baseline"]["labels"])
        if (hand["baseline"][m] > 0).mean() < 0.1:
            d = call(f"/lesion/{l['id']}", {"target": False}); print(f"deselected {l['id']}: no real lesion under its outline")
# 2. for each radiologist's target that the proposals do not cover at baseline, draw a box there
for alias in todo:
    lab_b, rep_b = T[b["uuid"]][alias]; lab_f, rep_f = T[f["uuid"]][alias]
    kind, _, site = names[str(lab_b)].partition(",")
    hm = hand["baseline"] == lab_b
    res = call("/box", dict(scan="baseline", type="node" if kind == "n" else "non-node", organ=site, **box_of(hm)))
    d, lid = res["case"], res["lesion"]
    l = next(x for x in d["lesions"] if x["id"] == lid)
    key = "short_mm" if kind == "n" else "long_mm"
    fu = l.get("followup") or {}
    print(f"target {alias} ({site}): box on baseline -> {lid}: baseline {l['baseline'][key]} mm (reported {rep_b:g}); follow-up {fu.get('status')} {fu.get(key)} mm (reported {rep_f:g}); {l['match']}: {l['match_how']}")
    if fu.get("status") == "proposed":
        # the physician looks at the proposed follow-up outline: accept it if it is within 20% of what they measure, otherwise redraw with a box
        if abs(fu[key] - rep_f) <= 0.2 * rep_f:
            d = call(f"/lesion/{lid}", {"followup_status": "measured"}); print(f"   accepted the proposed follow-up outline")
        else:
            res = call("/box", dict(scan="followup", lesion_id=lid, **box_of(hand["followup"] == lab_f))); d = res["case"]
            l = next(x for x in d["lesions"] if x["id"] == lid)
            print(f"   proposed outline rejected; redrawn with a box at follow-up: {l['followup'][key]} mm (reported {rep_f:g})")
    elif fu.get("status") != "measured":
        res = call("/box", dict(scan="followup", lesion_id=lid, **box_of(hand["followup"] == lab_f))); d = res["case"]
        l = next(x for x in d["lesions"] if x["id"] == lid)
        print(f"   not found at follow-up; drawn with a box there: {l['followup'][key]} mm (reported {rep_f:g})")
    if not next(x for x in d["lesions"] if x["id"] == lid)["target"]:
        d = call(f"/lesion/{lid}", {"target": True})
# 3. confirm
d = call("/confirm", {"physician": "simulated review (hand-drawn outlines used to place boxes)"})
r = d["response"]
print("targets:", [(l["id"], l["organ"], l["baseline_mm"], l["followup_mm"]) for l in d["lesions"] if l["target"]], "problems:", d["targets"]["problems"])
print(f"confirmed category: {r['category']} | sum {r['baseline_sum_mm']} -> {r['followup_sum_mm']} mm ({r['change_vs_baseline_pct']} %) | {r['reason']}")
rep = [(a, T[b['uuid']][a][1], T[f['uuid']][a][1]) for a in sorted(set(T[b['uuid']]) & set(T[f['uuid']]))]
sb, sf = sum(x[1] for x in rep), sum(x[2] for x in rep)
print(f"radiologist: {rep} | sum {sb:g} -> {sf:g} mm ({100 * (sf - sb) / sb:+.1f} %)")
