"""Undo and redo, checked through the server's own interface on a case that may be changed freely.

Usage: check_undo.py <base url> <case id> <case folder>
The case must be a throw-away copy with lesions and with nothing to undo: it is edited, realigned and left in its
starting state. A copy of a case that was edited carries that case's history: leave the history folder out, for example
    cp -r cases/p008_abdomen_reviewed <cases>/undo_copy && rm -rf <cases>/undo_copy/history
"""
import hashlib, json, os, sys, time, urllib.error, urllib.request

BASE, CID, DIR = sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3]
ok_n = bad_n = 0


def call(path, method="GET", body=None):
    req = urllib.request.Request(f"{BASE}/api/case/{CID}{path}", method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=300))
    except urllib.error.HTTPError as e:
        return {"error": e.code, "detail": json.load(e).get("detail")}


def check(name, good, detail=""):
    global ok_n, bad_n
    ok_n, bad_n = ok_n + bool(good), bad_n + (not good)
    print(("  ok   " if good else "  FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def digest(names):
    out = {}
    for n in names:
        p = os.path.join(DIR, n)
        out[n] = hashlib.sha256(open(p, "rb").read()).hexdigest()[:16] if os.path.exists(p) else None
    return out


def wait():
    for _ in range(600):
        j = call("/job")["job"]
        if not j or j["state"] != "running":
            return j
        time.sleep(0.5)
    raise SystemExit("the job did not finish")


def lesion(d, lid):
    return next((l for l in d["lesions"] if l["id"] == lid), None)


LABELS = ("baseline_lesions.nii.gz", "followup_lesions.nii.gz")
ALIGN = ("reg_b2f.h5", "reg_f2b.h5", "subtraction.nii.gz")
d0 = call("")
ids = [l["id"] for l in d0["lesions"]]
if d0["history"] != {"undo": None, "redo": None}:
    sys.exit(f"this case has changes that can be undone ({d0['history']}): the check needs a copy without the history folder (see the top of this file)")
check("the case starts with nothing to undo or redo", True, str(d0["history"]))
labels0, align0, out0 = digest(LABELS), digest(ALIGN), call("/outlines")
victim = next(l["id"] for l in d0["lesions"] if l.get("baseline") and l.get("followup") and l.get("target"))
before = json.dumps(lesion(d0, victim), sort_keys=True)

print("delete a lesion and get it back")
d = call(f"/lesion/{victim}", "DELETE")
check("deleting removes the lesion and its outlines", lesion(d, victim) is None and digest(LABELS) != labels0, f"{victim}; {len(d['lesions'])} of {len(ids)} lesions left")
check("Undo is offered and names the deletion", d["history"]["undo"] == {"key": "delete", "id": victim}, str(d["history"]))
r = call("/undo", "POST")
d = r["case"]
check("Undo brings the lesion back exactly as it was", json.dumps(lesion(d, victim), sort_keys=True) == before and [l["id"] for l in d["lesions"]] == ids, f"what: {r['what']}")
o = call("/outlines")
check("its outlines on both scans are back, pixel for pixel", digest(LABELS) == labels0 and o["baseline"] == out0["baseline"] and o["followup"] == out0["followup"])
check("the response category and the sum are what they were", d["response_preview"] == d0["response_preview"] and d["targets"] == d0["targets"],
      f"{(d['response_preview'] or {}).get('category')}; confirmed {d['targets'].get('confirmed')}")
check("Redo is now offered, Undo is not", d["history"] == {"undo": None, "redo": {"key": "delete", "id": victim}}, str(d["history"]))
ev = [e["what"] for e in d["events"][-2:]]
check("the list of events keeps both the deletion and the undo", ev == ["deleted", f"undone: lesion {victim} deleted"], str(ev))
r = call("/redo", "POST")
check("Redo deletes it again", lesion(r["case"], victim) is None and r["case"]["history"]["undo"] == {"key": "delete", "id": victim})
d = call("/undo", "POST")["case"]
check("and Undo brings it back again", json.dumps(lesion(d, victim), sort_keys=True) == before and digest(LABELS) == labels0)

print("several changes, undone one by one in reverse order")
other = next(i for i in ids if i != victim)
t0, o0 = lesion(d, victim)["target"], lesion(d, other).get("organ")
call(f"/lesion/{victim}", "POST", {"target": not t0})
call(f"/lesion/{other}", "POST", {"organ": "spleen"})
d = call(f"/lesion/{other}", "DELETE")
check("three changes made", lesion(d, other) is None and lesion(d, victim)["target"] != t0)
d = call("/undo", "POST")["case"]
check("first Undo: the deleted lesion is back, still with the organ that was typed in", lesion(d, other) is not None and lesion(d, other)["organ"] == "spleen")
d = call("/undo", "POST")["case"]
check("second Undo: the organ is the old one", lesion(d, other).get("organ") == o0, str(lesion(d, other).get("organ")))
d = call("/undo", "POST")["case"]
check("third Undo: the target mark is the old one, and nothing is left to undo", lesion(d, victim)["target"] == t0 and d["history"]["undo"] is None)
d = call(f"/lesion/{victim}", "POST", {"target": not t0})
check("a new change ends the chance to redo the old ones", d["history"]["redo"] is None and d["history"]["undo"] == {"key": "edit", "id": victim}, str(d["history"]))
d = call("/undo", "POST")["case"]

print("a diameter drawn by hand, and a change that fails")
b = d["scans"]["baseline"]
z, cx, cy = b["size"][2] // 2, b["size"][0] / 2, b["size"][1] / 2
r = call("/measure", "POST", {"scan": "baseline", "z": z, "p0": [cx - 20, cy], "p1": [cx + 20, cy], "type": "non-node", "organ": "other"})
new = r.get("lesion")
check("a line drawn with the ruler makes a new lesion", bool(new) and lesion(r["case"], new) is not None, str(new))
check("Undo names it", r["case"]["history"]["undo"] == {"key": "measure", "id": new}, str(r["case"]["history"]))
d = call("/undo", "POST")["case"]
check("Undo takes the new lesion away", lesion(d, new) is None and [l["id"] for l in d["lesions"]] == ids)
d = call("/redo", "POST")["case"]
check("Redo brings the drawn line back", lesion(d, new) is not None and lesion(d, new)["baseline"]["long_mm"] is not None, str((lesion(d, new) or {}).get("baseline", {}).get("long_mm")))
d = call("/undo", "POST")["case"]
r = call("/lesion/L9999", "DELETE")
check("a change that fails (no such lesion) is refused and adds nothing to undo", r.get("error") == 404 and call("")["history"]["undo"] is None, str(r))
r = call("/undo", "POST")
check("Undo with nothing to undo is refused politely", r.get("error") == 400, str(r))

print("a change of the alignment")
reg0, map0 = d["registration"], d["slice_map"]
call("/align", "POST", {"deformable": False})
j = wait()
d = call("")
check("the alignment was changed (soft tissue switched off)", j["state"] == "done" and d["registration"]["deformable"] is False and digest(ALIGN) != align0,
      f"job {j['state']}; computed {str(d['registration'].get('computed_at'))[11:19]} (was {str(reg0.get('computed_at'))[11:19]})")
check("Undo names it", d["history"]["undo"] == {"key": "align"}, str(d["history"]))
t = time.time()
d = call("/undo", "POST")["case"]
took = time.time() - t
check("Undo brings the earlier alignment back: the same files, byte for byte, without computing anything", digest(ALIGN) == align0 and d["registration"] == reg0 and d["slice_map"] == map0, f"{took:.1f} s")
check("the lesions and their matches are what they were before the alignment changed", digest(LABELS) == labels0 and [json.dumps(l, sort_keys=True) for l in d["lesions"]] == [json.dumps(l, sort_keys=True) for l in d0["lesions"]])
check("the case options say soft tissue is aligned again", d["align_options"].get("deformable", True) is True, str(d["align_options"]))
d = call("/redo", "POST")["case"]
check("Redo brings the changed alignment back", d["registration"]["deformable"] is False)
d = call("/undo", "POST")["case"]
check("and Undo the earlier one again", digest(ALIGN) == align0 and d["registration"] == reg0)

print("after the checks")
d = call("")
same = [json.dumps(l, sort_keys=True) for l in d["lesions"]] == [json.dumps(l, sort_keys=True) for l in d0["lesions"]] and digest(LABELS) == labels0 and digest(ALIGN) == align0
check("the case is in its starting state", same)
size = sum(os.path.getsize(os.path.join(r_, f)) for r_, _, fs in os.walk(os.path.join(DIR, "history")) for f in fs)
check("what is kept for Redo takes a bounded amount of disk", size < 600e6, f"{size / 1e6:.0f} MB in {DIR}/history")
print(f"{ok_n} of {ok_n + bad_n} checks passed")
sys.exit(1 if bad_n else 0)
