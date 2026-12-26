"""Write a CT volume as a plain DICOM series (one file per slice), to test DICOM loading without real DICOM data.

Usage: nifti_to_dicom.py <scan.nii.gz> <out folder> [slice thickness mm] [study date YYYYMMDD]
The result is a conversion for testing, not an original scanner export.
"""
import os, sys
import numpy as np
import pydicom
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from recist_assistant.io import load_volume


def convert(src, out, thickness=None, date="20000101", patient="TEST"):
    vol = load_volume(src)
    arr = np.rint(vol.arr).astype(np.int32)  # (x, y, z) in LPS
    os.makedirs(out, exist_ok=True)
    study, series, frame = generate_uid(), generate_uid(), generate_uid()
    sp = vol.spacing
    for z in range(arr.shape[2]):
        meta = FileMetaDataset()
        meta.MediaStorageSOPClassUID = CTImageStorage
        meta.MediaStorageSOPInstanceUID = generate_uid()
        meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds = FileDataset(os.path.join(out, f"{z:04d}.dcm"), {}, file_meta=meta, preamble=b"\0" * 128)
        ds.SOPClassUID, ds.SOPInstanceUID = CTImageStorage, meta.MediaStorageSOPInstanceUID
        ds.Modality, ds.PatientID, ds.PatientName = "CT", patient, patient
        ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.FrameOfReferenceUID = study, series, frame
        ds.StudyDate, ds.SeriesDescription, ds.Manufacturer = date, "converted from NIfTI for testing", "test"
        ds.InstanceNumber = z + 1
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.ImagePositionPatient = [float(v) for v in vol.index_to_physical([0, 0, z])]
        ds.PixelSpacing = [float(sp[1]), float(sp[0])]
        ds.SliceThickness = float(thickness if thickness else sp[2])
        ds.SpacingBetweenSlices = float(sp[2])
        ds.KVP = 120
        ds.Rows, ds.Columns = arr.shape[1], arr.shape[0]
        ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, "MONOCHROME2"
        ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 16, 15, 1
        ds.RescaleIntercept, ds.RescaleSlope = 0, 1
        ds.PixelData = np.ascontiguousarray(arr[:, :, z].T.astype(np.int16)).tobytes()
        ds.save_as(ds.filename, write_like_original=False)
    return out


if __name__ == "__main__":
    convert(sys.argv[1], sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else None, sys.argv[4] if len(sys.argv) > 4 else "20000101")
    print("wrote", len(os.listdir(sys.argv[2])), "files to", sys.argv[2])
