"""Worker: TotalSegmentator lesion proposals, and the bones it names. Runs in its own environment; talks to the engine through files.

Usage: ts_worker.py --image scan.nii.gz --task liver_lesions|lung_nodules|bones --out mask.nii.gz
Writes a 0/1 mask on the scan's grid and prints one JSON line. liver_lesions and lung_nodules give the lesions of
those models; bones gives the vertebrae, ribs, sacrum, sternum, hips, femurs, shoulder blades, collar bones and upper
arm bones that the published "total" model names (its 3 mm version), which the alignment uses to keep the skeleton
apart from the organs.

License note: TotalSegmentator code and these weights are Apache-2.0 (not MIT/BSD); kept behind this file so
it can be swapped.
"""
import argparse
import json
import os
import sys
import time

LESION_LABEL = {"liver_lesions": 1, "lung_nodules": 2}
BONES = ("vertebrae_", "rib_", "sacrum", "sternum", "hip_", "femur_", "scapula_", "clavicula_", "humerus_")   # names of the "total" model's classes, by how they begin


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--task", required=True, choices=sorted(LESION_LABEL) + ["bones"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--home", default=os.environ.get("TOTALSEG_HOME_DIR", ""))
    ap.add_argument("--device", default="gpu")
    a = ap.parse_args()
    if not a.home:
        sys.exit("TOTALSEG_HOME_DIR is not set")
    os.environ["TOTALSEG_HOME_DIR"] = a.home
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    cfg_path = os.path.join(a.home, "config.json")
    # TotalSegmentator posts usage statistics unless this is off; refuse to run otherwise.
    cfg = json.load(open(cfg_path)) if os.path.exists(cfg_path) else {}
    if cfg.get("send_usage_stats") is not False:
        sys.exit(f"refusing to run: 'send_usage_stats' is not false in {cfg_path}")

    import nibabel as nib
    import numpy as np
    import torch
    from totalsegmentator.python_api import totalsegmentator

    t0 = time.time()
    tmp = a.out + ".raw.nii.gz"
    if a.task == "bones":
        from totalsegmentator.map_to_binary import class_map
        totalsegmentator(a.image, tmp, task="total", fast=True, ml=True, device=a.device, quiet=True)
        wanted = [k for k, v in class_map["total"].items() if v.startswith(BONES)]
    else:
        totalsegmentator(a.image, tmp, task=a.task, ml=True, device=a.device, quiet=True)
        wanted = [LESION_LABEL[a.task]]
    img = nib.load(tmp)
    mask = np.isin(np.asarray(img.dataobj), wanted)
    nib.save(nib.Nifti1Image(mask.astype(np.uint8), img.affine), a.out)
    os.remove(tmp)
    peak = round(torch.cuda.max_memory_allocated() / 2 ** 20) if torch.cuda.is_available() else 0
    print(json.dumps({"ok": True, "task": a.task, "out": a.out, "voxels": int(mask.sum()),
                      "seconds": round(time.time() - t0, 1), "peak_gpu_mb": peak}), flush=True)


if __name__ == "__main__":
    main()
