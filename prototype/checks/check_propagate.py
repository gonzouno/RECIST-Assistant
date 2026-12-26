"""How well does a baseline target carry over to follow-up? Box, click, or box plus click, through the alignment.

The baseline outline is the hand-drawn one (as if the physician had confirmed it). The follow-up outline from
SegVol is compared with the hand-drawn follow-up outline (Dice) and with the reported follow-up diameter.
Usage: check_propagate.py <out.csv>
"""
import csv, json, os, sys, tempfile
import numpy as np
from scipy import ndimage
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(12)
from recist_assistant.io import load_volume, load_labels
from recist_assistant.measure import measure_lesion
from recist_assistant.models import SegVolClient, load_config
from recist_assistant.register import register, map_box, map_point
from pairs import pairs, targets

cfg = load_config(); T = targets()
tmp = os.path.join(os.environ.get("RECIST_CHECK_TMP") or tempfile.gettempdir(), "propagate"); os.makedirs(tmp, exist_ok=True)
client = SegVolClient(cfg)
w = csv.writer(open(sys.argv[1], "w", newline=""))
w.writerow(["patient", "subset", "region", "base_date", "fu_date", "alias", "kind", "site", "reported_base", "reported_fu", "hand_fu_mm", "prompt", "dice", "pred_mm", "voxels", "base_mm3", "pred_mm3", "hand_fu_mm3"])
for b, f in pairs():
    shared = sorted(set(T.get(b["uuid"], {})) & set(T.get(f["uuid"], {})))
    if not shared:
        continue
    vb, vf = load_volume(b["image"]), load_volume(f["image"])
    lb, lf = load_labels(b["mask"], vb), load_labels(f["mask"], vf)
    names = json.load(open(b["labels"]))
    fu_path = os.path.join(tmp, "fu.nii.gz")
    sitk.WriteImage(sitk.Cast(vf.img, sitk.sitkInt16), fu_path)
    tx = register(vb.img, vf.img)["transform"]
    tx_back = register(vf.img, vb.img)["transform"]
    lb_img = sitk.GetImageFromArray(np.ascontiguousarray(lb.transpose(2, 1, 0)).astype(np.int16)); lb_img.CopyInformation(vb.img)
    lb_on_f = sitk.GetArrayFromImage(sitk.Resample(lb_img, vf.img, tx_back, sitk.sitkNearestNeighbor, 0)).transpose(2, 1, 0)  # baseline outlines carried to follow-up
    shape = np.array(vf.shape)
    for alias in shared:
        lab_b, rep_b = T[b["uuid"]][alias]; lab_f, rep_f = T[f["uuid"]][alias]
        kind, _, site = names[str(lab_b)].partition(",")
        key = "short_mm" if kind == "n" else "long_mm"
        mb = lb == lab_b; idx = np.argwhere(mb)
        qlo, qhi = map_box(tx, vb.img, vf.img, idx.min(0), idx.max(0) + 1)
        qlo, qhi = np.clip(np.floor(qlo), 0, shape - 1), np.clip(np.ceil(qhi) - 1, 0, shape - 1)
        dt = ndimage.distance_transform_edt(mb[tuple(slice(a, c + 1) for a, c in zip(idx.min(0), idx.max(0)))], sampling=vb.spacing)
        deep = np.array(np.unravel_index(np.argmax(dt), dt.shape)) + idx.min(0)  # deepest interior point of the baseline lesion
        pt = np.clip(np.round(map_point(tx, vb.img, vf.img, deep)), 0, shape - 1)
        prompts = [{"id": "box", "box": [qlo.tolist(), qhi.tolist()]}, {"id": "point", "point": pt.tolist()},
                   {"id": "boxpoint", "box": [qlo.tolist(), qhi.tolist()], "point": pt.tolist()}]
        warp = lb_on_f == lab_b
        if warp.any():
            wi = np.argwhere(warp)
            prompts.append({"id": "warpbox", "box": [wi.min(0).tolist(), wi.max(0).tolist()]})
            wdt = ndimage.distance_transform_edt(warp[tuple(slice(a, c + 1) for a, c in zip(wi.min(0), wi.max(0)))], sampling=vf.spacing)
            wdeep = (np.array(np.unravel_index(np.argmax(wdt), wdt.shape)) + wi.min(0)).tolist()
            prompts.append({"id": "warppoint", "point": wdeep})
        res = client.outline(fu_path, prompts, tmp)
        if warp.any():
            res["warp"] = (warp[tuple(slice(a, c + 1) for a, c in zip(wi.min(0), wi.max(0)))], wi.min(0), {})
            prompts.append({"id": "warp"})
        mf = lf == lab_f
        hand = measure_lesion(mf[ndimage.find_objects(mf.astype(np.uint8))[0]], vf.spacing)[key]
        for pr in prompts:
            mask, start, info = res[pr["id"]]
            full = np.zeros(vf.shape, bool)
            full[tuple(slice(int(s), int(s) + n) for s, n in zip(start, mask.shape))] = mask
            dice = 2 * (full & mf).sum() / max(1, full.sum() + mf.sum())
            mm = measure_lesion(mask, vf.spacing)[key] if mask.any() else 0.0
            w.writerow([b["patient"], b["subset"], b["region"], b["date"], f["date"], alias, kind, site, rep_b, rep_f, hand, pr["id"], round(float(dice), 3), mm, int(mask.sum()),
                        round(float(mb.sum() * np.prod(vb.spacing)), 1), round(float(mask.sum() * np.prod(vf.spacing)), 1), round(float(mf.sum() * np.prod(vf.spacing)), 1)])
    print(b["patient"], b["region"], b["date"], "->", f["date"], "targets", len(shared), flush=True)
client.close()
