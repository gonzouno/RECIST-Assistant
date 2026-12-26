"""Masks of the bones TotalSegmentator names in the dataset's scans, made the way the tool makes them when it aligns a pair:
each scan brought to the 3 mm working grid, then workers/ts_worker.py --task bones. For checks/check_bone_layer.py.

Usage: make_bone_masks.py <train|test> <out dir>      (uses the graphics card; about half a minute per scan)
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
from recist_assistant.io import load_volume
from recist_assistant.models import load_config, run_totalsegmentator
from recist_assistant.register import WORK_SPACING_MM, _resample_iso
from pairs import pairs

subset, out = sys.argv[1:3]
os.makedirs(out, exist_ok=True)
cfg = load_config()
scans = {s["base"]: s for pair in pairs() if pair[0]["subset"] == subset for s in pair}
print(f"{subset}: {len(scans)} scans", flush=True)
for base, s in sorted(scans.items()):
    mask = os.path.join(out, base + ".nii.gz")
    if os.path.exists(mask):
        continue
    src = os.path.join(out, base + "_in.nii.gz")
    sitk.WriteImage(sitk.Cast(sitk.Clamp(_resample_iso(load_volume(s["image"]).img, WORK_SPACING_MM), sitk.sitkFloat32, -1024.0, 3000.0), sitk.sitkInt16), src)
    try:
        run_totalsegmentator(cfg, src, "bones", mask, log=lambda m: print(base, m, flush=True))
    finally:
        os.remove(src)
