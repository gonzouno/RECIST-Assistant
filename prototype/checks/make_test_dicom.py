"""Write the two DICOM zip files that the DICOM checks and the fourth demo case use.

They are patient 7 (abdomen) of the HCUCH dataset, baseline 2021-05-26 and follow-up 2021-10-07, written as plain
DICOM series by nifti_to_dicom.py: conversions for testing DICOM input, not scanner exports.

Usage: make_test_dicom.py
Writes baseline_20210526.zip and followup_20211007.zip to <RECIST_DERIVED_DICOM>/p007_abdomen (default:
prototype/data/derived_dicom). Needs the dataset (RECIST_DATA, see pairs.py).
"""
import os, shutil, sys, tempfile, zipfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nifti_to_dicom import convert
from pairs import pairs, DERIVED_DICOM

b, f = [p for p in pairs() if p[0]["patient"] == 7 and p[0]["region"] == "abdomen"][1]   # the second follow-up of that patient
out = os.path.join(DERIVED_DICOM, "p007_abdomen"); os.makedirs(out, exist_ok=True)
for side, s in (("baseline", b), ("followup", f)):
    tmp = tempfile.mkdtemp(dir=os.environ.get("RECIST_CHECK_TMP") or None)
    convert(s["image"], os.path.join(tmp, side), float(s["slice_thickness"]), str(s["date"]))
    path = os.path.join(out, f"{side}_{s['date']}.zip")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(os.listdir(os.path.join(tmp, side))):
            z.write(os.path.join(tmp, side, name), f"{side}/{name}")
    shutil.rmtree(tmp)
    print("wrote", path)
