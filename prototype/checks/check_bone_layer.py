"""Does giving the skeleton a fine alignment of its own (register._bone_layer) do better than the older rule for bone
(register._hold_bones), and what does it cost?

For every pair: the tool's rigid step, one run of the deformable step, and from that one field three versions: nothing
done about bone (the tool before 2026-12-25), matched bone put back where the deformable step carries it further than
SNAP_MM (the older rule; still used when the bones cannot be named), and the skeleton's own alignment (the tool now),
which is given the bone masks the tool makes at run time (checks/make_bone_masks.py).

Scored with labels the tool does not use: TotalSegmentator's "total" labels of the full-size scans
(checks/make_bone_labels.py), in which every vertebra and rib has its own name. Same model as the masks, run on other
input, so the two are not independent; what the labels add is the names.
  - named bone, level by level (30 mm bands): the share of the baseline's named bone that is shown the same named bone
    of the follow-up, against the rigid step. A level counts as worse or better from 0.03.
  - vertebrae and ribs: share shown the same one, and share shown a different one (a vertebra lying on its neighbour).
    The follow-up's numbering is first brought in line with the baseline's, series by series, under the rigid step.
  - organs (liver, spleen, kidneys, heart, stomach, pancreas, aorta, vena cava, bladder, lungs): share shown the same organ.
  - mean difference in density inside the baseline's bone (above 200 HU) between baseline and aligned follow-up.
  - how far each outlined target ends from the radiologist's outline.
  - whether the rule that decides to do anything about bone says yes (the skeleton as a whole moved by no more than SOFT_MM).

Usage: check_bone_layer.py <train|test> <bone masks dir> <labels dir> <out.csv>
"""
import csv, json, os, sys
import numpy as np
from scipy import ndimage
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(12)
from recist_assistant.io import load_volume, load_labels
from recist_assistant.pipeline import SECOND_TRY_BELOW
from recist_assistant.register import SOFT_MM, WORK_SPACING_MM, _bone_layer, _bone_near, _bone_points, _covered, _demons, _hold_bones, _resample_iso, _skeleton_move, register
from pairs import pairs, targets

subset, MASKS, LABELS, out_csv = sys.argv[1:5]
FAR, LEVEL = -5000.0, int(30 / WORK_SPACING_MM)
NAMES = {int(k): v for k, v in json.load(open(os.path.join(LABELS, "classes.json"))).items()}
VERT = [k for k, v in NAMES.items() if v.startswith("vertebrae_")]
RIBS_L = [k for k, v in NAMES.items() if v.startswith("rib_left_")]; RIBS_R = [k for k, v in NAMES.items() if v.startswith("rib_right_")]
BONES = VERT + RIBS_L + RIBS_R + [k for k, v in NAMES.items() if v.startswith(("sacrum", "sternum", "hip_", "femur_", "scapula_", "clavicula_", "humerus_"))]
ORGANS = [k for k, v in NAMES.items() if v in ("liver", "spleen", "kidney_left", "kidney_right", "heart", "stomach", "pancreas", "aorta", "inferior_vena_cava", "urinary_bladder") or v.startswith("lung_")]


def labels_on(base, grid):
    return sitk.Resample(sitk.ReadImage(os.path.join(LABELS, base + ".nii.gz"), sitk.sitkUInt8), grid, sitk.Transform(), sitk.sitkNearestNeighbor, 0, sitk.sitkUInt8)


def shown(lab_f, fixed, tx):
    """The follow-up's labels at each place of the baseline working grid, as the alignment pairs them; 255 where the follow-up shows nothing."""
    return sitk.GetArrayFromImage(sitk.Resample(lab_f, fixed, tx, sitk.sitkNearestNeighbor, 255, sitk.sitkUInt8))


def same_numbering(lb, lab_f, fixed, rigid):
    """The model can number the vertebrae or ribs of two scans of one patient differently. Under the rigid step, which is right to well
    under one vertebra, find by how many places each series is off and renumber the follow-up's. -> (follow-up labels, {series: offset})"""
    lw, arr, off = shown(lab_f, fixed, rigid), sitk.GetArrayFromImage(lab_f).copy(), {}
    for name, series in (("vertebrae", VERT), ("ribs left", RIBS_L), ("ribs right", RIBS_R)):
        m = np.isin(lb, series) & np.isin(lw, series)
        if m.sum() < 50:
            continue
        vals, counts = np.unique(lw[m].astype(int) - lb[m].astype(int), return_counts=True); k = int(vals[counts.argmax()]); off[name] = k
        if k:
            sel = np.isin(arr, series); arr[sel] = np.where(np.isin(arr[sel].astype(int) - k, series), arr[sel].astype(int) - k, 0).astype(np.uint8)
    out = sitk.GetImageFromArray(arr); out.CopyInformation(lab_f)
    return out, off


def share(lb, lw, classes):
    """Of the baseline's voxels of these classes that the follow-up covers: share shown the same class, share shown another class of the list."""
    m = np.isin(lb, classes) & (lw != 255)
    return (round(float((lw == lb)[m].mean()), 3), round(float((np.isin(lw, classes) & (lw != lb))[m].mean()), 3)) if m.sum() >= 30 else (None, None)


def bands(lb, lw):
    bone = np.isin(lb, BONES) & (lw != 255)
    return [float((lw[k:k + LEVEL][bone[k:k + LEVEL]] == lb[k:k + LEVEL][bone[k:k + LEVEL]]).mean()) if bone[k:k + LEVEL].sum() >= 300 else None for k in range(0, lb.shape[0], LEVEL)]


T = targets()
P = [(b, f) for b, f in pairs() if b["subset"] == subset]
print(f"{subset} pairs:", len(P), flush=True)
VERS = ("rigid", "soft", "older", "own")
cols = ["pair", "skeleton_moved_mm", "rule_says_yes", "numbering_offsets", "bones_named_share", "bones_apart_mm", "bones_own_moved_mm", "levels"]
for v in VERS[1:]:
    cols += [f"levels_worse_{v}", f"levels_better_{v}", f"worst_level_{v}"]
for v in VERS:
    cols += [f"vert_same_{v}", f"vert_other_{v}", f"rib_same_{v}", f"rib_other_{v}", f"organ_same_{v}", f"near_{v}", f"bone_diff_hu_{v}", f"targets_mm_{v}"]
rows = []
for b, f in P:
    name = f"{b['patient']}_{b['region']}_{b['date']}_{f['date']}"
    vb, vf = load_volume(b["image"]), load_volume(f["image"])
    rigid = register(vb.img, vf.img, deformable=False, second_try_below=SECOND_TRY_BELOW)["rigid"]
    fixed = sitk.Clamp(_resample_iso(vb.img, WORK_SPACING_MM), sitk.sitkFloat32, -1000.0, 1000.0)
    moving = sitk.Clamp(_resample_iso(vf.img, WORK_SPACING_MM), sitk.sitkFloat32, -1000.0, 1000.0)
    deform, _ = _demons(fixed, moving, rigid)
    older, _ = _hold_bones(deform, fixed, moving, rigid)
    own, info = _bone_layer(deform, fixed, moving, rigid, *[sitk.ReadImage(os.path.join(MASKS, s["base"] + ".nii.gz"), sitk.sitkUInt8) for s in (b, f)])
    soft_tx = sitk.CompositeTransform([rigid, deform])
    TX = {"rigid": rigid, "soft": soft_tx, "older": sitk.CompositeTransform([rigid, older]) if older is not None else soft_tx, "own": sitk.CompositeTransform([rigid, own]) if own is not None else soft_tx}
    whole = _skeleton_move(_covered(_bone_points(fixed), rigid, moving), rigid, soft_tx)
    fa = sitk.GetArrayFromImage(fixed)
    lb = sitk.GetArrayFromImage(labels_on(b["base"], fixed))
    lab_f, off = same_numbering(lb, labels_on(f["base"], moving), fixed, rigid)
    aliases, pts = sorted(set(T.get(b["uuid"], {})) & set(T.get(f["uuid"], {}))), []
    if aliases:
        Lb, Lf = load_labels(b["mask"], vb), load_labels(f["mask"], vf)
        pts = [(vb.index_to_physical(np.array(ndimage.center_of_mass(Lb == T[b["uuid"]][a][0]))), vf.index_to_physical(np.array(ndimage.center_of_mass(Lf == T[f["uuid"]][a][0])))) for a in aliases]
    r = dict(pair=name, skeleton_moved_mm=round(whole, 1), rule_says_yes=whole <= SOFT_MM, numbering_offsets=";".join(f"{k} {v:+d}" for k, v in off.items() if v), **info)
    B = {}
    for v in VERS:
        tx = TX[v]; lw = shown(lab_f, fixed, tx); B[v] = bands(lb, lw)
        w = sitk.GetArrayFromImage(sitk.Resample(moving, fixed, tx, sitk.sitkLinear, FAR, sitk.sitkFloat32)); m = (fa > 200) & (w > FAR / 2)
        r[f"vert_same_{v}"], r[f"vert_other_{v}"] = share(lb, lw, VERT); r[f"rib_same_{v}"], r[f"rib_other_{v}"] = share(lb, lw, RIBS_L + RIBS_R); r[f"organ_same_{v}"] = share(lb, lw, ORGANS)[0]
        r[f"near_{v}"] = _bone_near(fixed, moving, tx); r[f"bone_diff_hu_{v}"] = round(float(np.abs(np.clip(w, -200, 600) - np.clip(fa, -200, 600))[m].mean()), 1)
        r[f"targets_mm_{v}"] = ";".join(f"{float(np.linalg.norm(np.array(tx.TransformPoint(pb.tolist())) - pf)):.1f}" for pb, pf in pts)
    ok = [i for i in range(len(B["rigid"])) if all(B[v][i] is not None for v in VERS)]; r["levels"] = len(ok)
    for v in VERS[1:]:
        d = [B[v][i] - B["rigid"][i] for i in ok]
        r[f"levels_worse_{v}"], r[f"levels_better_{v}"], r[f"worst_level_{v}"] = sum(1 for x in d if x < -0.03), sum(1 for x in d if x > 0.03), round(min(d), 3) if d else None
    rows.append(r)
    print(f"{name}: skeleton moved {r['skeleton_moved_mm']} mm" + ("" if r["rule_says_yes"] else " (the rule says: leave bone to the deformable step)") + (f"; numbering {r['numbering_offsets']}" if r["numbering_offsets"] else "")
          + f"; named bone is {r['bones_named_share']:.0%} of dense tissue; soft step alone carries it {r['bones_apart_mm']} mm from its own place (p90)", flush=True)
    for v in VERS:
        print(f"   {v:6s}" + (f" levels worse {r[f'levels_worse_{v}']} better {r[f'levels_better_{v}']} of {r['levels']} (worst {r[f'worst_level_{v}']:+.2f})" if v != "rigid" else " " * 44)
              + f" | vertebrae {r[f'vert_same_{v}']} ({r[f'vert_other_{v}']} on another) ribs {r[f'rib_same_{v}']} ({r[f'rib_other_{v}']}) organs {r[f'organ_same_{v}']} | bone within 3 mm {r[f'near_{v}']} | HU in bone {r[f'bone_diff_hu_{v}']} | targets {r[f'targets_mm_{v}']}", flush=True)
w = csv.DictWriter(open(out_csv, "w", newline=""), fieldnames=cols); w.writeheader(); w.writerows(rows)

# ---- what it comes to
n = len(rows); num = lambda r, k: r[k] if r[k] is not None else float("nan")
tot = lambda k: sum(r[k] for r in rows)
mean = lambda k: float(np.nanmean([num(r, k) for r in rows]))
tg = lambda v: [float(x) for r in rows for x in r[f"targets_mm_{v}"].split(";") if x]
lines = []
def line(text, ok): lines.append(ok); print(("  ok   " if ok else "  FAIL ") + text)
print(f"\n{n} {subset} pairs, {tot('levels')} levels with named bone, {len(tg('soft'))} targets")
print("  levels where named bone is shown the same bone less often than after the rigid step: " + ", ".join(f"{v} {tot(f'levels_worse_{v}')}" for v in VERS[1:]) + "; more often: " + ", ".join(f"{v} {tot(f'levels_better_{v}')}" for v in VERS[1:]))
for k, what in (("vert_same", "vertebrae shown the same vertebra"), ("vert_other", "vertebrae shown another vertebra"), ("rib_same", "ribs shown the same rib"), ("rib_other", "ribs shown another rib"),
                ("organ_same", "organs shown the same organ"), ("near", "bone with bone within 3 mm"), ("bone_diff_hu", "difference in density inside bone, HU")):
    print(f"  {what}, mean over pairs: " + ", ".join(f"{v} {mean(f'{k}_{v}'):.3f}" if k != "bone_diff_hu" else f"{v} {mean(f'{k}_{v}'):.1f}" for v in VERS))
line(f"levels worse than after the rigid step: own alignment {tot('levels_worse_own')}, older rule {tot('levels_worse_older')}; it must not be more", tot("levels_worse_own") <= tot("levels_worse_older"))
worse_v = [r["pair"] for r in rows if r["vert_other_own"] is not None and r["vert_other_own"] > r["vert_other_older"] + 0.01]
line(f"pairs where more of the vertebrae are shown another vertebra than under the older rule (by over 0.01): {len(worse_v)} {worse_v or ''}", not worse_v)
worse_r = [f"{r['pair']} {r['rib_other_older']} -> {r['rib_other_own']}" for r in rows if r["rib_other_own"] is not None and r["rib_other_own"] > r["rib_other_older"] + 0.01]
print(f"  note: pairs where more of the ribs are shown another rib than under the older rule (by over 0.01): {len(worse_r)} {worse_r or ''}")
worse_o = [r["pair"] for r in rows if r["organ_same_own"] is not None and r["organ_same_own"] < r["organ_same_soft"] - 0.005]
line(f"pairs where organs are shown the same organ less often than with nothing done about bone (by over 0.005): {len(worse_o)} {worse_o or ''}", not worse_o)
moved = sum(1 for a, c in zip(tg("soft"), tg("own")) if abs(a - c) > 0.05)
line(f"targets that end somewhere else than with nothing done about bone: {moved} of {len(tg('soft'))}", moved == 0)
worse_d = [r["pair"] for r in rows if r["bone_diff_hu_own"] > r["bone_diff_hu_older"] + 1.0]
line(f"pairs where bone differs more in density than under the older rule (by over 1 HU): {len(worse_d)} {worse_d or ''}; less: {sum(1 for r in rows if r['bone_diff_hu_own'] < r['bone_diff_hu_older'] - 1.0)} of {n}", not worse_d)
print(f"  the rule would leave bone to the deformable step (skeleton moved more than {SOFT_MM:.0f} mm) on {sum(1 for r in rows if not r['rule_says_yes'])} of {n} pairs")
print(f"{sum(lines)} of {len(lines)} lines hold")
sys.exit(0 if all(lines) else 1)
