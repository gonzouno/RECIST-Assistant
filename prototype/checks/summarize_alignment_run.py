"""Hold one run of the four alignment checks against the lines fixed before the run on the test pairs (they were written down before the run).

Usage: summarize_alignment_run.py <score_tolerant.csv> <align_drag.csv> <align_snap.csv> <soft_step.csv>
Prints every row that decides a line, then pass or fail per line. Changes nothing.
"""
import csv, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from recist_assistant.pipeline import ALIGN_GOOD, ALIGN_POOR, align_verdict
from recist_assistant.register import SOFT_MM

NOISE = 0.011  # largest run-to-run difference of the score seen on the training pairs
rows = lambda p: list(csv.DictReader(open(p)))
num = lambda v: float(v) if v not in ("", "None", None) else None
pair = lambda r: f"p{r['patient']} {r['region']} {r['base_date']}>{r['fu_date']}"
near = lambda v: " (within run-to-run noise of a limit)" if min(abs(v - ALIGN_GOOD), abs(v - ALIGN_POOR)) <= NOISE else ""
results = []


def line(name, ok, detail):
    results.append((name, ok)); print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}\n")


st, dr, sn, so = (rows(p) for p in sys.argv[1:5])
print(f"limits: lined up from {ALIGN_GOOD}, probably not lined up below {ALIGN_POOR}; soft-tissue limit {SOFT_MM} mm\n")

print("== the tool's own alignment of each pair, and the same moved on purpose")
auto = [r for r in st if r["moved_mm"] == "0"]
for r in auto:
    v = num(r["near3_hu180"]); t = num(r["targets_max_mm"])
    print(f"  {pair(r):34s} matched {v:.3f} {align_verdict(v):14s} plain {r['strict_engine']} | targets {r['n_targets']}, worst {r['targets_max_mm'] or '-'} mm{near(v)}")
good = [r for r in auto if num(r["targets_max_mm"]) is not None and num(r["targets_max_mm"]) <= 10]
called = [r for r in good if align_verdict(num(r["near3_hu180"])) == "looks right"]
line("aligned pairs with every target within 10 mm are called lined up", len(called) == len(good), f"{len(called)} of {len(good)} (pairs without outlined targets: {sum(1 for r in auto if num(r['targets_max_mm']) is None)}, "
     f"called lined up: {sum(1 for r in auto if num(r['targets_max_mm']) is None and align_verdict(num(r['near3_hu180'])) == 'looks right')})")
for mm in sorted({int(r["moved_mm"]) for r in st} - {0}):
    g = [num(r["near3_hu180"]) for r in st if int(r["moved_mm"]) == mm]
    print(f"  moved {mm:2d} mm: {len(g):3d} positions | matched {min(g):.3f} to {max(g):.3f} | lined up {sum(1 for v in g if v >= ALIGN_GOOD)}, not sure {sum(1 for v in g if ALIGN_POOR <= v < ALIGN_GOOD)}, probably not {sum(1 for v in g if v < ALIGN_POOR)}")
m15 = [r for r in st if int(r["moved_mm"]) >= 15]; up = [r for r in m15 if num(r["near3_hu180"]) >= ALIGN_GOOD]
line("no position moved 15 mm or more is called lined up", not up, f"{len(up)} of {len(m15)} called lined up" + "".join(f"; {pair(r)} moved {r['move_x']},{r['move_y']},{r['move_z']}: {r['near3_hu180']}" for r in up))
m20 = [r for r in st if int(r["moved_mm"]) >= 20]; esc = [r for r in m20 if num(r["near3_hu180"]) >= ALIGN_POOR]
line("at most 1 in 10 positions moved 20 mm or more escapes 'probably not lined up'", len(esc) <= len(m20) / 10, f"{len(esc)} of {len(m20)} escape" + "".join(f"; {pair(r)} moved {r['move_x']},{r['move_y']},{r['move_z']}: {r['near3_hu180']}" for r in esc[:8]))

print("== the tool's own second try")
for run in ("original pair, automatic with a second try", "hard pair, automatic", "hard pair, automatic with a second try"):
    g = [r for r in dr if r["run"] == run]
    for r in g:
        v = num(r["bone_near"]); print(f"  {pair(r):34s} {run:42s} matched {v:.3f} {align_verdict(v):14s} worst target {r['max_mm']} mm; second try {r['second_try']}{near(v)}")
    if run != "hard pair, automatic":
        ok = [r for r in g if num(r["max_mm"]) <= 15]
        line(f"{run}: all targets within 15 mm", len(ok) == len(g) and g, f"{len(ok)} of {len(g)}")
    else:
        bad = [r for r in g if num(r["max_mm"]) > 15]
        print(f"  (no line fixed for the first try alone: {len(g) - len(bad)} of {len(g)} within 15 mm; of the {len(bad)} that are not, called probably not lined up: {sum(1 for r in bad if align_verdict(num(r['bone_near'])) == 'probably wrong')})\n")

print("== a position placed by the user")
for r in sn:
    v = num(r["bone_near"])
    print(f"  {pair(r):34s} {r['drag']:10s} {r['step']:17s} kept as placed {r['rigid_kept_as_placed']:5s} shifted {r['skeleton_shifted_mm'] or '-':>5s} mm turned {r['turned_deg'] or '-':>4s} | suggestion {r['suggestion_mm'] or '-':>5s} mm | "
          f"matched {v:.3f} {align_verdict(v):14s} worst target {r['max_mm']:>5s} mm | soft tissue {r['soft_tissue_aligned']}{near(v)}")
g = [r for r in sn if r["drag"] == "6 mm off" and r["step"] == "applied"]
line("placed 6 mm off: all targets within 15 mm", all(num(r["max_mm"]) <= 15 for r in g) and g, f"{sum(1 for r in g if num(r['max_mm']) <= 15)} of {len(g)}")
n = sum(1 for r in g if align_verdict(num(r["bone_near"])) == "looks right")
line("placed 6 mm off: called lined up in at least 6 of 7", n >= len(g) - 1 and g, f"{n} of {len(g)}")
g = [r for r in sn if r["drag"] == "25 mm off" and r["step"] == "applied"]
line("placed 25 mm off: kept exactly", all(r["rigid_kept_as_placed"] == "True" for r in g) and g, f"{sum(1 for r in g if r['rigid_kept_as_placed'] == 'True')} of {len(g)}")
line("placed 25 mm off: called probably not lined up", all(align_verdict(num(r["bone_near"])) == "probably wrong" for r in g) and g, f"{sum(1 for r in g if align_verdict(num(r['bone_near'])) == 'probably wrong')} of {len(g)}")
line("placed 25 mm off: a suggestion is offered", all(num(r["suggestion_mm"]) for r in g) and g, f"{sum(1 for r in g if num(r['suggestion_mm']))} of {len(g)}")
g = [r for r in sn if r["step"] == "suggestion taken"]
line("after taking a suggestion: all targets within 15 mm", all(num(r["max_mm"]) <= 15 for r in g) and g, f"{sum(1 for r in g if num(r['max_mm']) <= 15)} of {len(g)}")
line("after taking a suggestion: no further suggestion", all(not num(r["suggestion_mm"]) for r in g) and g, f"{sum(1 for r in g if not num(r['suggestion_mm']))} of {len(g)}")
g = [r for r in sn if r["drag"] == "12 mm off" and r["step"] == "applied"]
print(f"  (no line fixed for 12 mm off: adjusted {sum(1 for r in g if r['rigid_kept_as_placed'] != 'True')}, kept exactly {sum(1 for r in g if r['rigid_kept_as_placed'] == 'True')} of {len(g)})\n")

print("== what the soft-tissue step does to the shared skeleton")
for r in so:
    print(f"  {pair(r):34s} {r['situation']:28s} least-moving quarter {r['p25_mm']:>5s} mm, median {r['median_mm']:>5s} mm, worst target {r['targets_max_mm']} mm")
sits = sorted({r["situation"] for r in so})
g = [r for r in so if r["situation"] == "normal"]
line(f"normal use stays under {SOFT_MM} mm", all(num(r["p25_mm"]) <= SOFT_MM for r in g) and g, f"{sum(1 for r in g if num(r['p25_mm']) <= SOFT_MM)} of {len(g)}; highest {max(num(r['p25_mm']) for r in g)}")
for s in [s for s in sits if "12" in s]:
    g = [r for r in so if r["situation"] == s]
    line(f"'{s}' exceeds {SOFT_MM} mm", all(num(r["p25_mm"]) > SOFT_MM for r in g) and g, f"{sum(1 for r in g if num(r['p25_mm']) > SOFT_MM)} of {len(g)}; lowest {min(num(r['p25_mm']) for r in g)}")
print(f"{sum(1 for _, ok in results if ok)} of {len(results)} lines passed; failed: {[n for n, ok in results if not ok] or 'none'}")
