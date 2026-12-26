"""Known-answer checks for the RECIST rules, the diameter measurement and the matching."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from recist_assistant import rules
from recist_assistant.measure import measure_lesion
from recist_assistant.lesions import match

def L(type_, base, fu=None, status="measured", organ="liver", id_="x"):
    key = "short_mm" if type_ == "node" else "long_mm"
    f = None if fu is None and status == "measured" else {key: fu or 0, "status": status}
    return {"id": id_, "type": type_, "organ": organ, "baseline": {key: base, "status": "measured"}, "followup": f}

cat = lambda ts, nadir=None: rules.draft_category(ts, nadir)["category"]
n = 0
def check(got, want, what):
    global n; n += 1
    assert got == want, f"{what}: got {got}, expected {want}"

# response category
check(cat([L("non-node", 60, 42), L("non-node", 40, 28)]), "PR", "exactly 30% decrease is PR")
check(cat([L("non-node", 60, 43), L("non-node", 40, 28)]), "SD", "29% decrease is SD")
check(cat([L("non-node", 50, 60)]), "PD", "+20% and +10 mm is PD")
check(cat([L("non-node", 20, 24)]), "SD", "+20% but only +4 mm is SD")
check(cat([L("non-node", 50, 40)], nadir=30), "PD", "growth is judged against the nadir, not the baseline")
check(cat([L("non-node", 50, 34)], nadir=30), "PR", "30% below baseline and under 20% above the nadir is PR")
check(cat([L("non-node", 30, status="gone"), L("node", 20, 8)]), "CR", "non-node gone and node under 10 mm is CR although the sum is 8")
check(cat([L("non-node", 30, status="gone"), L("node", 20, 11)]), "PR", "node still 11 mm is not CR")
check(cat([L("non-node", 30, 25), L("non-node", 30)]), "NE", "a target without a follow-up measurement is NE")
check(cat([L("non-node", 30, 75), L("non-node", 30)]), "PD", "measured targets alone already 20% and 5 mm above the nadir: PD despite an unmeasured target")
check(cat([L("non-node", 30, 60), L("non-node", 30)]), "NE", "measured targets alone (60) not 20% above the nadir (60): NE")
check(rules.draft_category([L("non-node", 30, status="too_small")])["followup_sum_mm"], 5.0, "too small counts as 5 mm")
check(rules.draft_category([L("non-node", 30, status="gone")])["followup_sum_mm"], 0.0, "gone counts as 0 mm")
check(cat([]), None, "no targets, no category")
# node short axis is what is summed
check(rules.recist_diameter({"type": "node"}, {"short_mm": 16, "long_mm": 30, "status": "measured"}), 16, "nodes use the short axis")
# measurability
check(rules.measurability({"type": "node"}, {"short_mm": 15}), "target-eligible", "node 15 mm")
check(rules.measurability({"type": "node"}, {"short_mm": 14.9}), "non-target node", "node 14.9 mm")
check(rules.measurability({"type": "node"}, {"short_mm": 9.9}), "normal node", "node 9.9 mm")
check(rules.measurability({"type": "non-node"}, {"long_mm": 10}, 5.0), "target-eligible", "10 mm lesion on 5 mm slices")
check(rules.measurability({"type": "non-node"}, {"long_mm": 13}, 7.0), "too small", "13 mm lesion on 7 mm slices needs 14 mm")
# target suggestion: five in total, two per organ, paired organs and all nodes count as one organ
ls = [L("non-node", 50, organ="liver", id_="a"), L("non-node", 45, organ="liver", id_="b"), L("non-node", 40, organ="liver", id_="c"),
      L("non-node", 35, organ="left lung", id_="d"), L("non-node", 30, organ="right lung", id_="e"), L("non-node", 28, organ="lung", id_="f"),
      L("node", 25, organ="mediastinum", id_="g"), L("node", 22, organ="abdomen", id_="h"), L("node", 20, organ="iliac", id_="i"),
      L("non-node", 9, organ="spleen", id_="j"), L("non-node", 12, organ="kidney", id_="k")]
check(rules.suggest_targets(ls), ["a", "b", "d", "e", "g"], "target suggestion")

# measurement: an ellipse with 30 mm and 16 mm axes, turned 30 degrees, 0.7 mm pixels
sp = np.array([0.7, 0.7, 2.5]); N = 80
x, y = np.meshgrid(np.arange(N), np.arange(N), indexing="ij")
u = ((x - 40) * np.cos(np.pi / 6) + (y - 40) * np.sin(np.pi / 6)) * 0.7; v = (-(x - 40) * np.sin(np.pi / 6) + (y - 40) * np.cos(np.pi / 6)) * 0.7
m = np.zeros((N, N, 3), bool); m[:, :, 1] = (u / 15) ** 2 + (v / 8) ** 2 <= 1
r = measure_lesion(m, sp)
assert abs(r["long_mm"] - 30) <= 1.0 and abs(r["short_mm"] - 16) <= 1.0, r; n += 1
print("ellipse 30 x 16 mm measured as", r["long_mm"], "x", r["short_mm"])
# an L shape: the longest straight line that stays inside is one arm, not the corner-to-corner distance
m = np.zeros((70, 70, 1), bool); m[5:65, 5:15, 0] = True; m[55:65, 5:65, 0] = True
r = measure_lesion(m, np.array([1.0, 1.0, 1.0]))
assert 59 <= r["long_mm"] <= 62.5, r; n += 1
print("L shape with 60 mm arms: longest inside line", r["long_mm"], "(corner to corner would be 84.9)")

# matching: split, merge, nearest-centre pairing, new and not found
B = {i: {"long_mm": 12.0} for i in (1, 2, 3, 4, 5)}; F = {i: {"long_mm": 12.0} for i in (1, 2, 3, 4, 5, 6)}
ov = {(1, 1): 0.9, (1, 2): 0.6, (2, 3): 0.8, (3, 3): 0.5, (4, 5): 0.05}  # the last is a sliver between neighbours and must not link them
cb = {1: np.zeros(3), 2: np.zeros(3), 3: np.zeros(3), 4: np.array([100.0, 0, 0]), 5: np.array([200.0, 0, 0])}
cf = {1: np.zeros(3), 2: np.zeros(3), 3: np.zeros(3), 4: np.array([106.0, 0, 0]), 5: np.array([300.0, 0, 0]), 6: np.array([400.0, 0, 0])}
g = {(tuple(x["baseline"]), tuple(x["followup"])): x["kind"] for x in match(B, F, ov, cb, cf)}
check(g, {((1,), (1, 2)): "split", ((2, 3), (3,)): "merged", ((4,), (4,)): "matched", ((5,), ()): "not found", ((), (5,)): "new", ((), (6,)): "new"}, "matching")
print(f"all {n} checks passed")
