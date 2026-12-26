"""Write a follow-up scan that is hard to align, as in check_align_hints.py: 40% of its slices cut away at the end
farther from the tracked targets and its position information reset to zero.

Usage: make_hard_followup.py <patient> <region> <follow-up date> <out.nii.gz>     prints the baseline scan's path
"""
import os, sys
import numpy as np
from scipy import ndimage
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
from recist_assistant.io import load_volume, load_labels
from pairs import pairs, targets

pid, region, date, out = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
T = targets()
b, f = [p for p in pairs() if p[0]["patient"] == pid and p[0]["region"] == region and p[1]["date"] == date][0]
vf = load_volume(f["image"])
lf = load_labels(f["mask"], vf)
cz = [ndimage.center_of_mass(lf == T[f["uuid"]][a][0])[2] for a in sorted(set(T[b["uuid"]]) & set(T[f["uuid"]]))]
nz, sz = vf.shape[2], vf.spacing[2]
lo, hi, cut = min(cz) - 20 / sz, max(cz) + 20 / sz, int(0.4 * nz)
z0, z1 = (0, int(max(hi + 1, nz - cut))) if nz - hi >= lo else (int(min(lo, cut)), nz)
hard = vf.img[:, :, z0:z1]
hard.SetOrigin((0.0, 0.0, 0.0))
sitk.WriteImage(hard, out)
print(b["image"]); print(b["slice_thickness"], f["slice_thickness"])
