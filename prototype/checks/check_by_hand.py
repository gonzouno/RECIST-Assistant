"""Diameters drawn by hand: what they do to a case, checked on a copy of an example case (no model, no browser).

Usage: check_by_hand.py [example case id]      default p008_abdomen_reviewed; the example itself is not changed
"""
import copy, json, os, shutil, sys, tempfile
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from recist_assistant import rules
from recist_assistant.pipeline import (Case, clear_by_hand, delete_lesion, link_lesions, measure_by_hand, recompute, rematch, unlink_lesion,
                                       update_lesion)
from recist_assistant.register import map_point
from recist_assistant.report import write_report

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("  ok   " if ok else "  FAIL ") + name + (f"  [{detail}]" if detail != "" else ""), flush=True)


def refused(fn):
    try:
        fn()
    except (ValueError, StopIteration) as e:
        return str(e) or type(e).__name__
    return None


class NoModel:
    """Stands in for the outline model: finds nothing, so the check needs no graphics card."""
    def outline(self, path, prompts, workdir):
        return {p["id"]: (np.zeros((1, 1, 1), bool), np.zeros(3, int), {"voxels": 0}) for p in prompts}

    def close(self):
        pass


src = os.path.join(os.path.dirname(HERE), "cases", sys.argv[1] if len(sys.argv) > 1 else "p008_abdomen_reviewed")
tmp = tempfile.mkdtemp(prefix="by_hand_")
work = os.path.join(tmp, "case")
shutil.copytree(src, work)
before_src = open(os.path.join(src, "case.json")).read()
c = Case(work)
d = c.data
sp = {k: np.array(c.vol[k].spacing) for k in c.vol}
length = lambda k, a, b: float(np.hypot((b[0] - a[0]) * sp[k][0], (b[1] - a[1]) * sp[k][1]))
les = lambda lid: next(l for l in d["lesions"] if l["id"] == lid)

# 0. the new code leaves an untouched case as it was
old = copy.deepcopy(d)
recompute(d)
same = all(a.get(k) == b.get(k) for a, b in zip(old["lesions"], d["lesions"]) for k in ("baseline_mm", "followup_mm", "change_pct", "eligibility", "target", "baseline", "followup"))
check("an untouched case gives the same diameters, targets and category as before", same and old["response_preview"] == d["response_preview"],
      f"{d['response_preview']['category']}, sum {d['response_preview']['baseline_sum_mm']} -> {d['response_preview']['followup_sum_mm']}")
check("nothing in an untouched case is marked as drawn by hand", not any(l["baseline_by_hand"] or l["followup_by_hand"] for l in d["lesions"]))

# 1. a line on a target that has an outline
targets = [l for l in d["lesions"] if l["target"] and l["type"] != "node" and l["followup"] and l["followup"]["status"] == "measured"]
t1 = targets[0]["id"]
p = les(t1)["followup"]["parts"][0]
tool_fu, tool_sum, tool_cat = les(t1)["followup_mm"], d["response_preview"]["followup_sum_mm"], d["response_preview"]["category"]
others = copy.deepcopy([l for l in d["lesions"] if l["id"] != t1])
a, b = [p["long_p0"][0] - 6, p["long_p0"][1] + 2], [p["long_p1"][0] + 9, p["long_p1"][1] - 4]
measure_by_hand(c, "followup", p["slice"] + 1, a, b, lesion_id=t1)
want = length("followup", a, b)
check("the line's length is its geometric length in millimetres", abs(les(t1)["followup_mm"] - want) < 0.011, f"{les(t1)['followup_mm']} against {want:.3f}")
check("it takes the place of the tool's diameter and is marked as drawn by hand", les(t1)["followup_by_hand"] and les(t1)["followup_tool_mm"] == tool_fu and not les(t1)["baseline_by_hand"],
      f"tool {tool_fu}, by hand {les(t1)['followup_mm']}")
check("the sum of diameters moves by exactly the difference", abs(d["response_preview"]["followup_sum_mm"] - (tool_sum - tool_fu + les(t1)["followup_mm"])) < 0.06,
      f"{tool_sum} -> {d['response_preview']['followup_sum_mm']}")
check("the outline, its volume and the other diameter are kept", les(t1)["followup"]["labels"] and les(t1)["followup"]["volume_mm3"] == p["volume_mm3"] and les(t1)["followup"]["short_mm"] == p["short_mm"])
check("no other lesion changed", others == [l for l in d["lesions"] if l["id"] != t1])
check("the line may be on another slice than the tool's", les(t1)["followup"]["parts"][0]["hand"]["long"]["slice"] == p["slice"] + 1)

# 2. the category follows the rules with the new number
bp = les(t1)["baseline"]["parts"][0]
k = les(t1)["baseline_mm"] / length("followup", p["long_p0"], p["long_p1"])  # stretch the follow-up line to the baseline length: no change
mid = [(p["long_p0"][i] + p["long_p1"][i]) / 2 for i in (0, 1)]
a2, b2 = [mid[i] + (p["long_p0"][i] - mid[i]) * k for i in (0, 1)], [mid[i] + (p["long_p1"][i] - mid[i]) * k for i in (0, 1)]
measure_by_hand(c, "followup", p["slice"], a2, b2, lesion_id=t1)
r = d["response_preview"]
indep = rules.draft_category([{"type": l["type"], "baseline": {"long_mm": l["baseline_mm"], "short_mm": l["baseline_mm"], "status": "measured"},
                               "followup": {"long_mm": l["followup_mm"], "short_mm": l["followup_mm"], "status": "measured"}} for l in d["lesions"] if l["target"]])
check("a second line replaces the first", abs(les(t1)["followup_mm"] - les(t1)["baseline_mm"]) < 0.3 and les(t1)["change_pct"] is not None and abs(les(t1)["change_pct"]) < 1,
      f"{t1} {les(t1)['baseline_mm']} -> {les(t1)['followup_mm']}")
check("the draft category is recomputed from the hand-drawn value", r["category"] == indep["category"] and r["followup_sum_mm"] == indep["followup_sum_mm"],
      f"was {tool_cat} ({tool_sum}), now {r['category']} ({r['followup_sum_mm']})")
check("a confirmation would be withdrawn: the draft is open", not d["targets"]["confirmed"])

# 3. the physician's line survives matching again; back to the tool's measurement restores it exactly
hand_before = copy.deepcopy(les(t1)["followup"])
rematch(c, log=lambda m: None, client=NoModel())
check("matching the lesions again keeps the hand-drawn diameter", les(t1)["followup"] == hand_before and les(t1)["followup_by_hand"], les(t1)["match_how"])
clear_by_hand(c, t1, "followup")
check("'back to the tool's measurement' restores the tool's diameter", les(t1)["followup_mm"] == tool_fu and not les(t1)["followup_by_hand"] and "hand" not in les(t1)["followup"]["parts"][0]
      and "by_hand" not in les(t1)["followup"], les(t1)["followup_mm"])
check("going back twice is refused", refused(lambda: clear_by_hand(c, t1, "followup")))

# 4. a node: the line is its short axis
nodes = [l for l in d["lesions"] if l["type"] == "node" and l["baseline"] and l["baseline"].get("labels")]
if nodes:
    nd = nodes[0]["id"]
    q = les(nd)["baseline"]["parts"][0]
    long_before = les(nd)["baseline"]["long_mm"]
    measure_by_hand(c, "baseline", q["slice"], [q["short_p0"][0] - 3, q["short_p0"][1]], [q["short_p1"][0] + 3, q["short_p1"][1]], lesion_id=nd)
    check("for a node the line is the short axis; its longest diameter is untouched", les(nd)["baseline"]["by_hand"] == ["short"] and les(nd)["baseline"]["long_mm"] == long_before
          and les(nd)["baseline_mm"] == les(nd)["baseline"]["short_mm"] != q["short_mm"], f"{nd} short {q['short_mm']} -> {les(nd)['baseline_mm']}")
    clear_by_hand(c, nd, "baseline")

# 5. a new lesion that exists only as a line
n0 = len(d["lesions"])
z0 = d["lesions"][0]["baseline"]["parts"][0]["slice"]
a, b = [200.0, 180.0], [230.0, 196.0]
new = measure_by_hand(c, "baseline", z0, a, b, lesion_type="non-node", organ="liver")
L = les(new)
check("a line with no lesion selected is a new lesion without an outline", len(d["lesions"]) == n0 + 1 and L["baseline"]["labels"] == [] and L["baseline"]["from"] == "measured by hand"
      and abs(L["baseline_mm"] - length("baseline", a, b)) < 0.011 and L["baseline"]["volume_mm3"] is None and L["baseline"]["short_mm"] is None, f"{new} {L['baseline_mm']} mm, {L['match']}")
check("it is measurable and can be made a target", L["eligibility"] == "target-eligible")
m = L["followup"] and L["followup"].get("look_here")
q = [map_point(c.tx["b2f"], c.vol["baseline"].img, c.vol["followup"].img, [pt[0], pt[1], z0]) for pt in (a, b)]
ok = bool(m) and all(abs(m[key][i] - q[j][i]) < 0.011 for j, key in enumerate(("p0", "p1")) for i in (0, 1)) and m["slice"] == int(round((q[0][2] + q[1][2]) / 2))
check("the follow-up scan gets a marker where the alignment puts that line, and no measurement", ok and L["followup"]["status"] == "not_found" and L["followup_mm"] is None, m)
update_lesion(c, new, {"target": True})
r = d["response_preview"]
check("as a target without a follow-up measurement it makes the draft 'not evaluable' or progression only", r["category"] in ("NE", "PD") and r["n_unmeasured"] == 1, f"{r['category']}: {r['reason']}")
fa, fb = [m["p0"][0] + 2, m["p0"][1] + 1], [m["p1"][0] - 5, m["p1"][1] - 3]
measure_by_hand(c, "followup", m["slice"], fa, fb, lesion_id=new)
L = les(new)
want_pct = round(100 * (L["followup_mm"] - L["baseline_mm"]) / L["baseline_mm"], 1)
check("measured by hand at follow-up it is a matched lesion with a change in percent", L["match"] == "matched" and abs(L["followup_mm"] - length("followup", fa, fb)) < 0.011 and L["change_pct"] == want_pct
      and "look_here" not in L["followup"] and d["response_preview"]["n_unmeasured"] == 0, f"{L['baseline_mm']} -> {L['followup_mm']} ({L['change_pct']} %)")

# 6. node rules need the short axis
update_lesion(c, new, {"type": "node"})
L = les(new)
check("called a node, a lesion with only a longest diameter counts as not measured", L["baseline_mm"] is None and L["eligibility"] == "not measured" and d["response_preview"]["category"] == "NE",
      f"{d['response_preview']['category']}: {d['response_preview']['reason']}")
measure_by_hand(c, "baseline", z0, [214.0, 180.0], [209.0, 197.0], lesion_id=new)
L = les(new)
check("a second line then gives the short axis, and the first is kept", L["baseline"]["by_hand"] == ["long", "short"] and abs(L["baseline_mm"] - length("baseline", [214.0, 180.0], [209.0, 197.0])) < 0.011
      and abs(L["baseline"]["long_mm"] - length("baseline", a, b)) < 0.011, f"short {L['baseline_mm']}, long {L['baseline']['long_mm']}")
update_lesion(c, new, {"type": "non-node"})
check("refused: no outline to go back to", refused(lambda: clear_by_hand(c, new, "baseline")))

# 7. re-alignment keeps lesions measured by hand and moves the marker with the alignment
lone = measure_by_hand(c, "baseline", z0 + 2, [150.0, 300.0], [171.0, 300.0])
keep = copy.deepcopy([les(new), les(lone)["baseline"]])
rematch(c, log=lambda m_: None, client=NoModel())
check("matching again keeps lesions that were measured by hand", [les(new), les(lone)["baseline"]] == keep and bool(les(lone)["followup"].get("look_here")))

# 8. matching by hand, separating and deleting work without outlines
fu_only = measure_by_hand(c, "followup", les(lone)["followup"]["look_here"]["slice"], [150.0, 290.0], [165.0, 290.0])
check("a line on the follow-up scan alone is a new-lesion candidate", les(fu_only)["match"] == "new" and fu_only in d["new_lesion_candidates"])
joined = link_lesions(c, lone, fu_only)
check("two hand-measured entries can be matched by the physician", joined == lone and les(lone)["match"] == "matched" and les(lone)["followup_by_hand"] and not any(l["id"] == fu_only for l in d["lesions"]))
unlink_lesion(c, lone)
check("and separated again", les(lone)["followup"] is None and sum(1 for l in d["lesions"] if l["match"] == "new" and l["followup"] and l["followup"].get("by_hand")) == 1)

# 9. refusals
check("refused: a line shorter than 1 mm", refused(lambda: measure_by_hand(c, "baseline", z0, [10.0, 10.0], [10.5, 10.0])))
check("refused: a line outside the scan", refused(lambda: measure_by_hand(c, "baseline", z0, [-30.0, 10.0], [40.0, 10.0])) and refused(lambda: measure_by_hand(c, "baseline", 10 ** 6, [10.0, 10.0], [40.0, 10.0])))
check("refused: a lesion that does not exist", refused(lambda: measure_by_hand(c, "baseline", z0, [10.0, 10.0], [40.0, 10.0], lesion_id="L9999")))
check("refused: numbers that are not numbers", refused(lambda: measure_by_hand(c, "baseline", z0, ["a", 1], [40.0, 10.0])) and refused(lambda: measure_by_hand(c, "baseline", z0, [float("nan"), 1], [40.0, 10.0])))

# 10. the saved case reads back the same, and the report can be written
c2 = Case(work)
check("the case reads back from disk unchanged", json.loads(json.dumps(d["lesions"])) == c2.data["lesions"] and c2.data["response_preview"] == d["response_preview"])
pdf = write_report(work)
check("the report is written with hand-measured targets and a hand-measured new-lesion candidate", os.path.getsize(pdf) > 50000, f"{os.path.getsize(pdf) // 1024} KB")
delete_lesion(c, new), delete_lesion(c, lone)
check("hand-measured lesions can be deleted", not any(l["id"] in (new, lone) for l in d["lesions"]))
check("the example case itself was not touched", open(os.path.join(src, "case.json")).read() == before_src)

if len(sys.argv) > 2:  # keep the report to look at
    shutil.copy(pdf, sys.argv[2])
shutil.rmtree(tmp)
print(f"{sum(results)} of {len(results)} checks passed")
sys.exit(0 if all(results) else 1)
