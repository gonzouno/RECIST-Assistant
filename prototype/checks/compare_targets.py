"""For a case built from a dataset pair: which radiologist targets do the tool's selected targets correspond to?

Usage: compare_targets.py <case> <patient> <region> <nth>
"""
import json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from recist_assistant.io import load_volume, load_labels
from pairs import pairs, targets
case, pid, region, nth = sys.argv[1], int(sys.argv[2]), sys.argv[3], int(sys.argv[4])
root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cases", case)
T = targets(); b, f = [p for p in pairs() if p[0]["patient"] == pid and p[0]["region"] == region][nth - 1]
d = json.load(open(os.path.join(root, "case.json")))
names = json.load(open(b["labels"]))
out = {}
for k, s in (("baseline", b), ("followup", f)):
    vol = load_volume(os.path.join(root, f"{k}.nii.gz")); ours = load_labels(os.path.join(root, f"{k}_lesions.nii.gz"), vol); hand = load_labels(s["mask"], vol)
    for alias, (lab, rep) in T[s["uuid"]].items():
        hm = hand == lab
        ids, cnt = np.unique(ours[hm], return_counts=True)
        best = max(((int(c), int(i)) for i, c in zip(ids, cnt) if i), default=(0, 0))
        lid = next((l["id"] for l in d["lesions"] if l.get(k) and best[1] in l[k]["labels"]), None)
        out.setdefault(alias, {})[k] = (lid, round(best[0] / hm.sum(), 2), rep)
sel = d["targets"]["selected"]
print(f"{case}: tool targets {sel}; draft {d['response_preview'].get('category')} {d['response_preview'].get('change_vs_baseline_pct')} %")
for alias in sorted(out):
    if "baseline" in out[alias] and "followup" in out[alias]:
        (lb, cb, rb), (lf, cf, rf) = out[alias]["baseline"], out[alias]["followup"]
        les = next((l for l in d["lesions"] if l["id"] == lb), None)
        ours_txt = f"{les['baseline_mm']} -> {les['followup_mm']}" if les else "-"
        print(f"   radiologist target {alias} ({names[str(T[b['uuid']][alias][0])]}): {rb:g} -> {rf:g} mm | at baseline covered {cb:.0%} by {lb}, at follow-up {cf:.0%} by {lf} | tool {lb}: {ours_txt} mm | selected by tool: {lb in sel}")
rep = [(T[b['uuid']][a][1], T[f['uuid']][a][1]) for a in sorted(set(T[b['uuid']]) & set(T[f['uuid']]))]
sb, sf = sum(x[0] for x in rep), sum(x[1] for x in rep)
print(f"   radiologist sum {sb:g} -> {sf:g} mm ({100 * (sf - sb) / sb:+.1f} %)")
