"""DICOM loading check: a volume written as a DICOM series (folder, then zip) must load back identical to the NIfTI."""
import os, shutil, sys, tempfile, zipfile
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from recist_assistant.io import load_volume
from nifti_to_dicom import convert
from pairs import pairs

tmp = os.path.join(os.environ.get("RECIST_CHECK_TMP") or tempfile.gettempdir(), "dicom_check"); shutil.rmtree(tmp, ignore_errors=True)
b, f = [p for p in pairs() if p[0]["patient"] == 7][0]
ref = load_volume(b["image"])
folder = convert(b["image"], os.path.join(tmp, "series"), thickness=b["slice_thickness"], date=b["date"])
zpath = os.path.join(tmp, "series.zip")
with zipfile.ZipFile(zpath, "w", zipfile.ZIP_STORED) as z:
    for name in sorted(os.listdir(folder)):
        z.write(os.path.join(folder, name), "study/series1/" + name)
for label, vol in (("folder", load_volume(folder)), ("zip", load_volume(zpath, scratch=os.path.join(tmp, "scratch")))):
    same_grid = vol.shape == ref.shape and np.allclose(vol.spacing, ref.spacing, atol=1e-4) and np.allclose(vol.img.GetOrigin(), ref.img.GetOrigin(), atol=1e-3)
    diff = float(np.abs(vol.arr - ref.arr).max())
    print(f"{label}: kind={vol.kind} shape={vol.shape} same grid={same_grid} max |HU difference|={diff} thickness={vol.meta.get('SliceThickness')} date={vol.meta.get('StudyDate')}")
    assert same_grid and diff == 0.0
print("DICOM loading check passed")
