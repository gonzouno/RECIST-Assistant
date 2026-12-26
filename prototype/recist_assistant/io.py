"""Loading CT volumes (NIfTI file, DICOM folder or DICOM zip) into one internal form.

Internal form: a SimpleITK image in LPS orientation holding Hounsfield units. Arrays handed to the rest of
the engine are indexed (x, y, z): x runs to the patient's left, y to the back, z to the head. Reorientation
only flips and permutes axes, so no voxel value is resampled.
"""
from __future__ import annotations

import os
import zipfile
from dataclasses import dataclass, field

import numpy as np
import SimpleITK as sitk

from .i18n import M

CANONICAL = "LPS"
MAX_UNZIPPED_BYTES = 8 * 1024 ** 3


@dataclass
class Volume:
    img: sitk.Image
    source: str
    kind: str  # "nifti" or "dicom"
    meta: dict = field(default_factory=dict)

    @property
    def arr(self) -> np.ndarray:
        """Voxels as (x, y, z). A copy-free view when possible."""
        return sitk.GetArrayViewFromImage(self.img).transpose(2, 1, 0)

    @property
    def spacing(self) -> np.ndarray:
        return np.array(self.img.GetSpacing(), float)

    @property
    def shape(self) -> tuple:
        return tuple(self.img.GetSize())

    def index_to_physical(self, idx) -> np.ndarray:
        return np.array(self.img.TransformContinuousIndexToPhysicalPoint([float(v) for v in idx]))

    def physical_to_index(self, pt) -> np.ndarray:
        return np.array(self.img.TransformPhysicalPointToContinuousIndex([float(v) for v in pt]))


def _safe_extract(zip_path: str, dest: str) -> str:
    os.makedirs(dest, exist_ok=True)
    root = os.path.realpath(dest)
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            target = os.path.realpath(os.path.join(dest, info.filename))
            if not target.startswith(root + os.sep) and target != root:
                raise ValueError(M("err.zip_unsafe", name=info.filename))
        if sum(info.file_size for info in zf.infolist()) > MAX_UNZIPPED_BYTES:
            raise ValueError(M("err.zip_big"))
        zf.extractall(dest)
    return dest


def list_dicom_series(folder: str) -> list[dict]:
    """Every CT series found under a folder, for the user to choose from."""
    out = []
    for dirpath, _, _ in os.walk(folder):
        for uid in sitk.ImageSeriesReader.GetGDCMSeriesIDs(dirpath) or []:
            files = sitk.ImageSeriesReader.GetGDCMSeriesFileNames(dirpath, uid)
            out.append({"series_uid": uid, "folder": dirpath, "n_files": len(files), "files": list(files)})
    return out


def _dicom_meta(first_file: str) -> dict:
    import pydicom

    ds = pydicom.dcmread(first_file, stop_before_pixels=True)
    keys = ["PatientID", "StudyDate", "StudyInstanceUID", "SeriesInstanceUID", "SeriesDescription", "Modality",
            "SliceThickness", "KVP", "ConvolutionKernel", "ContrastBolusAgent", "Manufacturer", "FrameOfReferenceUID"]
    meta = {}
    for k in keys:
        v = ds.get(k)
        if v is not None and str(v) != "":
            meta[k] = str(v)
    return meta


def load_volume(path: str, series_uid: str | None = None, scratch: str | None = None, meta: dict | None = None) -> Volume:
    """Load a NIfTI file, a DICOM folder, or a zip of DICOM files."""
    findings = []
    if os.path.isfile(path) and path.lower().endswith(".zip"):
        if scratch is None:
            raise ValueError("a scratch folder is needed to unpack a DICOM zip")
        path = _safe_extract(path, os.path.join(scratch, "dicom_unzipped"))
    if os.path.isdir(path):
        series = list_dicom_series(path)
        if not series:
            raise ValueError(M("err.no_dicom", path=path))
        if series_uid is None:
            chosen = max(series, key=lambda s: s["n_files"])
            if len(series) > 1:
                findings.append(f"{len(series)} series found; the largest was chosen ({chosen['n_files']} files)")
        else:
            chosen = next(s for s in series if s["series_uid"] == series_uid)
        reader = sitk.ImageSeriesReader()
        reader.SetFileNames(chosen["files"])
        img = reader.Execute()
        m = _dicom_meta(chosen["files"][0])
        m["n_files"] = chosen["n_files"]
        kind = "dicom"
    else:
        try:
            img = sitk.ReadImage(path)  # ITK applies the NIfTI scaling fields, so values are HU
        except RuntimeError:
            raise ValueError(M("err.unreadable")) from None
        m = {}
        kind = "nifti"
    if img.GetDimension() != 3:
        raise ValueError(M("err.not_3d", n=img.GetDimension()))
    m.update(meta or {})
    img = sitk.DICOMOrient(img, CANONICAL)
    img = sitk.Cast(img, sitk.sitkFloat32)
    m["load_findings"] = findings
    return Volume(img=img, source=path, kind=kind, meta=m)


def load_labels(path: str, like: Volume) -> np.ndarray:
    """A label map stored on the same scan grid, returned as (x, y, z) int32 in the internal orientation."""
    lab = sitk.DICOMOrient(sitk.ReadImage(path), CANONICAL)
    if lab.GetSize() != like.img.GetSize():
        raise ValueError(f"label grid {lab.GetSize()} differs from image grid {like.img.GetSize()}")
    return sitk.GetArrayFromImage(lab).transpose(2, 1, 0).astype(np.int32)


def save_array(arr_xyz: np.ndarray, like: Volume, path: str, dtype=None) -> str:
    """Write an (x, y, z) array as NIfTI on a volume's grid."""
    a = np.ascontiguousarray(arr_xyz.transpose(2, 1, 0))
    if dtype is not None:
        a = a.astype(dtype)
    out = sitk.GetImageFromArray(a)
    out.CopyInformation(like.img)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    sitk.WriteImage(out, path)
    return path
