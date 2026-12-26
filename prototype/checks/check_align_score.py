"""Calibrate the alignment quality score (bone overlap) on training patients: good alignments vs the same alignment shifted on purpose.

Usage: check_align_score.py <out.csv>
"""
import csv, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(12)
from recist_assistant.io import load_volume
from recist_assistant.register import register, _bone_overlap, _resample_iso, WORK_SPACING_MM
from pairs import pairs

w = csv.writer(open(sys.argv[1], "w", newline=""))
w.writerow(["patient", "region", "base_date", "fu_date", "rigid", "final", "shift10", "shift20", "shift40", "seconds"])
for b, f in pairs():
    if b["subset"] != "train":
        continue
    vb, vf = load_volume(b["image"]), load_volume(f["image"])
    r = register(vb.img, vf.img)
    fixed = sitk.Clamp(_resample_iso(vb.img, WORK_SPACING_MM), sitk.sitkFloat32, -1000.0, 1000.0)
    moving = sitk.Clamp(_resample_iso(vf.img, WORK_SPACING_MM), sitk.sitkFloat32, -1000.0, 1000.0)
    shifted = []
    for mm in (10, 20, 40):
        wrong = sitk.CompositeTransform([r["transform"], sitk.TranslationTransform(3, [0.0, 0.0, float(mm)])])
        shifted.append(_bone_overlap(fixed, moving, wrong))
    w.writerow([b["patient"], b["region"], b["date"], f["date"], r["bone_overlap_rigid"], r["bone_overlap"], *shifted, r["seconds"]])
    print(b["patient"], b["region"], b["date"], f["date"], "rigid", r["bone_overlap_rigid"], "final", r["bone_overlap"], "shifted 10/20/40 mm:", shifted, flush=True)
