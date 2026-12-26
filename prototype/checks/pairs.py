"""Baseline/follow-up pairs in the HCUCH dataset, built from its metadata."""
import csv, json, os

# where the dataset is: RECIST_DATA, or data/ next to prototype/ (see DEPLOY.md, "The checks")
ROOT = os.environ.get("RECIST_DATA") or os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "zenodo_17788162", "unpacked", "final-formatted"))
# DICOM series written from the dataset's NIfTI files by nifti_to_dicom.py, for the DICOM checks
DERIVED_DICOM = os.environ.get("RECIST_DERIVED_DICOM") or os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "derived_dicom"))


def series():
    subset = {int(r["patient_id"]): r["subset"] for r in csv.DictReader(open(os.path.join(ROOT, "metadata", "patients.csv")))}
    out = []
    for s in json.load(open(os.path.join(ROOT, "metadata", "series.json"))):
        pid = int(s["patient_id"])
        base = f"{pid:03d}_{s['uuid']}"
        d = os.path.join(ROOT, "images", s["region"], subset[pid])
        out.append(dict(patient=pid, subset=subset[pid], region=s["region"], date=s["study_date"], uuid=s["uuid"], base=base,
                        slice_thickness=float(s["slice_thickness"]),
                        image=os.path.join(d, "images", base + ".nii.gz"), mask=os.path.join(d, "masks", base + ".nii.gz"),
                        labels=os.path.join(d, "labels", base + ".json")))
    return out


def pairs():
    """Earliest series of each patient and region against each later one."""
    groups = {}
    for s in series():
        groups.setdefault((s["patient"], s["region"]), []).append(s)
    out = []
    for key, ss in sorted(groups.items()):
        ss.sort(key=lambda s: s["date"])
        for later in ss[1:]:
            if later["date"] != ss[0]["date"]:
                out.append((ss[0], later))
    return out


def targets():
    """{uuid: {alias: (label value, reported mm)}}"""
    out = {}
    for r in csv.DictReader(open(os.path.join(ROOT, "recist_measurements.csv"))):
        out.setdefault(r["uuid"], {})[r["lesion_label_alias"]] = (int(r["lesion_label_value"]), float(r["recist_measurement_mm"]))
    return out
