"""Worker: SegVol outlines a lesion from a box or a click. Runs in its own environment.

It reads one JSON request per line on stdin and writes one JSON reply per line on stdout, so the model is
loaded once. Request:
  {"image": "scan.nii.gz", "out": "masks.npz",
   "prompts": [{"id": "L1", "box": [[x0, y0, z0], [x1, y1, z1]]} | {"id": "L2", "point": [x, y, z]}]}
Voxel indices are (x, y, z) of the NIfTI file as stored. For each prompt the npz holds "<id>_mask" (a boolean
crop) and "<id>_start" (the crop's index offset).

License note: SegVol code and weights are MIT. It was trained on public datasets that include non-commercial
ones; that is recorded as a disclosure.
"""
import json
import os
import sys

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

import numpy as np
import nibabel as nib
import torch
import torch.nn.functional as F
from scipy import ndimage

VOI_MM = (128.0, 128.0, 64.0)  # x, y, z
IN_SHAPE = (32, 256, 256)  # d(z), h(y), w(x)
S26 = np.ones((3, 3, 3), bool)


def foreground_norm(vol):
    """SegVol's own recipe: clip to foreground percentiles, z-score, then scale to 0..1."""
    thr = vol.mean()
    fg = vol[vol > thr]
    lo, hi = np.percentile(fg, 0.05), np.percentile(fg, 99.95)
    out = (np.clip(vol, lo, hi) - fg.mean()) / max(fg.std(), 1e-8)
    out -= out.min()
    out /= max(out.max(), 1e-8)
    return out.astype(np.float32)


def crop_pad(arr, start, size, fill):
    out = np.full(size, fill, dtype=arr.dtype)
    src, dst = [], []
    for a in range(3):
        s0, s1 = max(0, start[a]), min(arr.shape[a], start[a] + size[a])
        if s1 <= s0:
            return out
        src.append(slice(s0, s1))
        dst.append(slice(s0 - start[a], s1 - start[a]))
    out[tuple(dst)] = arr[tuple(src)]
    return out


class Outliner:
    def __init__(self, model_dir):
        from transformers import AutoModel, AutoTokenizer

        self.dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        tok = AutoTokenizer.from_pretrained(model_dir, local_files_only=True)
        model = AutoModel.from_pretrained(model_dir, trust_remote_code=True, test_mode=True, local_files_only=True)
        model.model.text_encoder.tokenizer = tok
        model.eval().to(self.dev)
        self.core = model.model
        self.cache = {}

    def volume(self, path):
        st = os.stat(path)
        key = (path, st.st_mtime_ns, st.st_size)  # a rewritten file under the same name is a different scan
        if key not in self.cache:
            self.cache.clear()  # one scan in memory at a time
            img = nib.load(path)
            vol = np.asarray(img.dataobj, dtype=np.float32)
            sp = np.array(img.header.get_zooms()[:3], float)
            # the model was tested on scans stored front-to-back reversed (y towards anterior); present it that way
            flip_y = nib.aff2axcodes(img.affine)[1] == "P"
            if flip_y:
                vol = vol[:, ::-1, :]
            self.cache[key] = (foreground_norm(vol), sp, flip_y)
        return self.cache[key]

    def _infer(self, vol, sp, centre, pr, voi_mm):
        size = np.array([int(round(voi_mm[a] / sp[a])) for a in range(3)])
        scale = np.array([IN_SHAPE[2] / size[0], IN_SHAPE[1] / size[1], IN_SHAPE[0] / size[2]])
        start = np.asarray(centre).astype(int) - size // 2
        voi = crop_pad(vol, start, tuple(size), 0.0)
        x = torch.from_numpy(voi.transpose(2, 1, 0).copy())[None, None].to(self.dev)
        x = F.interpolate(x, size=IN_SHAPE, mode="trilinear", align_corners=False)

        def to_in(p):  # voxel (x, y, z) -> model (d, h, w)
            q = (np.asarray(p, float) - start) * scale
            return [q[2], q[1], q[0]]

        points = boxes = None
        if "point" in pr:
            points = (torch.tensor([[to_in(pr["point"])]], dtype=torch.float32, device=self.dev),
                      torch.ones((1, 1), dtype=torch.float32, device=self.dev))
        if "box" in pr:
            lo, hi = to_in(pr["box"][0]), to_in(np.asarray(pr["box"][1]) + 1)
            lo = [float(np.clip(v, 0, n - 1)) for v, n in zip(lo, IN_SHAPE)]
            hi = [float(np.clip(v, 0, n - 1)) for v, n in zip(hi, IN_SHAPE)]
            boxes = torch.tensor([lo + hi], dtype=torch.float32, device=self.dev)
        with torch.no_grad():
            logits = self.core(x, text=None, boxes=boxes, points=points)
            logits = F.interpolate(logits, size=(int(size[2]), int(size[1]), int(size[0])), mode="trilinear", align_corners=False)
        pred = (logits[0, 0] > 0).cpu().numpy().transpose(2, 1, 0)
        comp, n = ndimage.label(pred, structure=S26)
        if n > 1:  # keep the piece under the click, or the largest piece for a box
            cid = 0
            if "point" in pr:
                c = np.asarray(pr["point"]).astype(int) - start
                cid = comp[tuple(c)] if all(0 <= c[a] < size[a] for a in range(3)) else 0
            pred = comp == (cid if cid else 1 + int(np.argmax(np.bincount(comp.ravel())[1:])))
        touches = bool(pred[0].any() or pred[-1].any() or pred[:, 0].any() or pred[:, -1].any() or pred[:, :, 0].any() or pred[:, :, -1].any())
        return pred, start, size, touches

    def outline(self, path, prompt):
        vol, sp, flip_y = self.volume(path)
        ny = vol.shape[1]
        pr = {}
        if "box" in prompt:
            lo, hi = np.array(prompt["box"][0], float), np.array(prompt["box"][1], float)
            lo, hi = np.minimum(lo, hi), np.maximum(lo, hi)
            if flip_y:
                lo[1], hi[1] = ny - 1 - hi[1], ny - 1 - lo[1]
            pr["box"] = (np.round(lo).astype(int), np.round(hi).astype(int))
            centre = (pr["box"][0] + pr["box"][1]) // 2
            extent_mm = (pr["box"][1] - pr["box"][0] + 1) * sp
        if "point" in prompt:
            p = np.array(prompt["point"], float)
            if flip_y:
                p[1] = ny - 1 - p[1]
            pr["point"] = np.clip(np.round(p).astype(int), 0, np.array(vol.shape) - 1)
            if "box" not in pr:
                centre = pr["point"]
                extent_mm = np.zeros(3)
        voi = tuple(VOI_MM)
        # a box that nearly fills the default crop gets a crop twice the size from the start
        if any(extent_mm[a] > 0.8 * VOI_MM[a] for a in range(3)):
            voi = tuple(2 * v for v in VOI_MM)
        pred, start, size, touches = self._infer(vol, sp, centre, pr, voi)
        zoomed = voi != tuple(VOI_MM)
        if touches and not zoomed:  # the outline reaches the crop edge: look again with a crop twice the size
            pred, start, size, touches = self._infer(vol, sp, centre, pr, tuple(2 * v for v in VOI_MM))
            zoomed = True
        # clip the crop to the scan and trim to the outline's bounding box
        full_lo = np.maximum(start, 0)
        full_hi = np.minimum(start + size, np.array(vol.shape))
        pred = pred[tuple(slice(int(full_lo[a] - start[a]), int(full_hi[a] - start[a])) for a in range(3))]
        start = full_lo
        if pred.any():
            idx = np.argwhere(pred)
            lo, hi = idx.min(0), idx.max(0) + 1
            pred = pred[tuple(slice(int(lo[a]), int(hi[a])) for a in range(3))]
            start = start + lo
        else:
            pred = np.zeros((1, 1, 1), bool)
        if flip_y:
            pred = pred[:, ::-1, :]
            start = np.array([start[0], ny - (start[1] + pred.shape[1]), start[2]])
        return np.ascontiguousarray(pred), start.astype(int), {"zoomed": bool(zoomed), "touches_edge": bool(touches), "voxels": int(pred.sum())}


def main():
    model_dir = sys.argv[1]
    real_out = os.fdopen(os.dup(1), "w")  # keep stdout for replies only; libraries print to stderr
    os.dup2(2, 1)
    worker = Outliner(model_dir)
    real_out.write(json.dumps({"ready": True, "device": str(worker.dev)}) + "\n")
    real_out.flush()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            arrays, info = {}, {}
            for pr in req["prompts"]:
                mask, start, meta = worker.outline(req["image"], pr)
                arrays[f"{pr['id']}_mask"] = mask
                arrays[f"{pr['id']}_start"] = start
                info[pr["id"]] = meta
            np.savez_compressed(req["out"], **arrays)
            reply = {"ok": True, "out": req["out"], "info": info}
        except Exception as e:  # report and stay alive for the next request
            reply = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        real_out.write(json.dumps(reply) + "\n")
        real_out.flush()


if __name__ == "__main__":
    main()
