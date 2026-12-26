"""Summarise checks/out/propagate.csv: which prompt carries a baseline target to follow-up best."""
import csv, sys
import numpy as np
rows = list(csv.DictReader(open(sys.argv[1] if len(sys.argv) > 1 else "checks/out/propagate.csv")))
print("target rows:", len(rows) // 3, "| pairs:", len({(r["patient"], r["region"], r["fu_date"]) for r in rows}))
def line(sel, name):
    if not sel: return
    d = np.array([float(r["dice"]) for r in sel]); rep = np.array([float(r["reported_fu"]) for r in sel]); pm = np.array([float(r["pred_mm"]) for r in sel])
    hand = np.array([float(r["hand_fu_mm"]) for r in sel])
    print(f"  {name:38s} n={len(sel):2d} | Dice median {np.median(d):.2f}, >=0.5: {int((d >= 0.5).sum()):2d}, <0.1: {int((d < 0.1).sum()):2d} | vs reported: mean diff {np.mean(pm - rep):+6.1f} mm, median |diff| {np.median(np.abs(pm - rep)):4.1f}, within 20%: {int((np.abs(pm - rep) <= 0.2 * rep).sum()):2d}"
          f" | hand outline within 20% of reported: {int((np.abs(hand - rep) <= 0.2 * rep).sum()):2d}")
for subset in ("train", "test"):
    print(subset)
    for prompt in ("box", "point", "boxpoint"):
        sel = [r for r in rows if r["subset"] == subset and r["prompt"] == prompt]
        line(sel, prompt + " (all targets)")
    for prompt in ("box", "point", "boxpoint"):
        for kind, nm in (("n", "nodes"), ("m", "metastases")):
            line([r for r in rows if r["subset"] == subset and r["prompt"] == prompt and r["kind"] == kind], f"{prompt} / {nm}")
    for prompt in ("box", "point", "boxpoint"):
        sel = [r for r in rows if r["subset"] == subset and r["prompt"] == prompt and float(r["reported_fu"]) <= 0.8 * float(r["reported_base"])]
        line(sel, prompt + " / shrank by 20% or more")
