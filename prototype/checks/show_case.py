"""Print a case's lesion table: show_case.py <case dir> [max rows]"""
import json, sys
d = json.load(open(sys.argv[1].rstrip("/") + "/case.json"))
n = int(sys.argv[2]) if len(sys.argv) > 2 else 15
print(d["case_id"], "|", d["meta"].get("label", ""), "| proposals:", d["proposal_source"], "| timings:", d["timings_s"])
for c in d["compatibility"]:
    print(f"  [{c['level']:7s}] {c['item']}: {c['text']}")
print(f"  {'id':4s} {'type':8s} {'organ':10s} {'match':9s} {'T':1s} {'base mm':>8s} {'fu mm':>7s} {'chg %':>7s}  {'base from':28s} fu from / how")
for l in d["lesions"][:n]:
    b, f = l.get("baseline"), l.get("followup")
    print(f"  {l['id']:4s} {l['type']:8s} {l['organ'][:10]:10s} {l['match']:9s} {'*' if l['target'] else ' '} {str(l['baseline_mm']):>8s} {str(l['followup_mm']):>7s} {str(l['change_pct']):>7s}  "
          f"{(b['from'] if b else '-')[:28]:28s} {(f['from'] if f else '-')[:30]} / {l['match_how'][:40]}")
print("  ... total lesions:", len(d["lesions"]), d["counts"], "| new-lesion candidates:", len(d["new_lesion_candidates"]))
print("  targets:", d["targets"]["selected"], "problems:", d["targets"]["problems"])
print("  draft if confirmed:", {k: v for k, v in d["response_preview"].items()})
print("  subtraction:", {k: v for k, v in d["subtraction"].items() if k.endswith("mm3")})
