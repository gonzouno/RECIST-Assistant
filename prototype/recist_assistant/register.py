"""Registration of the follow-up scan onto the baseline scan: rigid driven by bone, then demons (deformable).

The transform maps a point in baseline space to the matching point in follow-up space. It is used to
locate lesions, to match them and to build subtraction maps. No measurement is taken on a warped image.
"""
from __future__ import annotations

import time

import numpy as np
import SimpleITK as sitk
from scipy import ndimage

from .i18n import M

WORK_SPACING_MM = 3.0


def _resample_iso(img: sitk.Image, spacing: float, default: float = -1000.0) -> sitk.Image:
    size = [max(8, int(round(sz * sp / spacing))) for sz, sp in zip(img.GetSize(), img.GetSpacing())]
    return sitk.Resample(img, size, sitk.Transform(), sitk.sitkLinear, img.GetOrigin(), [spacing] * 3, img.GetDirection(), default, sitk.sitkFloat32)


def _bone_mask(img: sitk.Image) -> sitk.Image:
    m = sitk.BinaryThreshold(img, 180.0, 4000.0, 1, 0)
    return sitk.BinaryDilate(m, [2, 2, 2])


def _hint_points(hints, baseline: sitk.Image, followup: sitk.Image):
    """Hints as physical points: [(baseline point, follow-up point, z_only)]."""
    out = []
    for h in hints or []:
        pb = np.array(baseline.TransformContinuousIndexToPhysicalPoint([float(v) for v in h["baseline"]]))
        pf = np.array(followup.TransformContinuousIndexToPhysicalPoint([float(v) for v in h["followup"]]))
        out.append((pb, pf, bool(h.get("z_only"))))
    return out


def _hint_residuals(tx: sitk.Transform, pts) -> list[float]:
    """How far each hint is from being honoured, in mm (along z only for a same-level hint)."""
    res = []
    for pb, pf, z_only in pts:
        q = np.array(tx.TransformPoint(pb.tolist()))
        res.append(float(abs(q[2] - pf[2])) if z_only else float(np.linalg.norm(q - pf)))
    return res


def _initial_from_hints(pts, fixed: sitk.Image, moving: sitk.Image) -> sitk.Transform:
    """Starting position for the rigid step, taken from what the user pointed out."""
    geo = sitk.Euler3DTransform(sitk.CenteredTransformInitializer(fixed, moving, sitk.Euler3DTransform(), sitk.CenteredTransformInitializerFilter.GEOMETRY))
    full = [(pb, pf) for pb, pf, z_only in pts if not z_only]
    if len(full) >= 3:  # three or more matching spots fix rotation as well
        flat = lambda arr: [float(v) for p in arr for v in p]
        return sitk.LandmarkBasedTransformInitializer(sitk.VersorRigid3DTransform(), flat([pb for pb, _ in full]), flat([pf for _, pf in full]))
    t = np.array(geo.GetTranslation())
    if full:  # one or two matching spots fix the shift
        t = np.mean([pf - pb for pb, pf in full], axis=0)
        centre = np.mean([pb for pb, _ in full], axis=0)
    else:  # same-level hints fix the shift along the body axis only
        t[2] = float(np.mean([pf[2] - pb[2] for pb, pf, _ in pts]))
        centre = np.array(geo.GetCenter())
    tx = sitk.Euler3DTransform()
    tx.SetCenter([float(v) for v in centre])
    tx.SetTranslation([float(v) for v in t])
    return tx


def _bone_overlap(fixed: sitk.Image, moving: sitk.Image, tx: sitk.Transform) -> float:
    """Dice overlap of bone between the baseline and the aligned follow-up, where both scans have data."""
    far = -5000.0
    warped = sitk.GetArrayViewFromImage(sitk.Resample(moving, fixed, tx, sitk.sitkLinear, far, sitk.sitkFloat32))
    f = sitk.GetArrayViewFromImage(fixed)
    covered = warped > far / 2
    a, b = (f > 180) & covered, (warped > 180) & covered
    denom = int(a.sum()) + int(b.sum())
    return round(2.0 * int((a & b).sum()) / denom, 3) if denom else 0.0


NEAR_MM = 3.0   # bone of one scan counts as matched if the other scan has bone within this distance


def _bone_near(fixed: sitk.Image, moving: sitk.Image, tx: sitk.Transform) -> float:
    """The share of bone, of both scans together, that has bone of the other scan within NEAR_MM, where both scans
    have data. This is the figure the verdict on an alignment is taken from. The plain overlap (_bone_overlap)
    falls when thin bone sits one voxel off, so correctly aligned chest scans (ribs, breathing) score like
    abdomen scans that are 10 to 15 mm off; this one does not (checks/check_score_tolerant.py). The plain overlap
    stays the figure for comparing two positions of the same pair, where its sensitivity is wanted."""
    far = -5000.0
    warped = sitk.GetArrayViewFromImage(sitk.Resample(moving, fixed, tx, sitk.sitkLinear, far, sitk.sitkFloat32))
    f = sitk.GetArrayViewFromImage(fixed) > 180
    a, b = f & (warped > far / 2), warped > 180
    denom = int(a.sum()) + int(b.sum())
    if not denom:
        return 0.0
    steps = max(1, int(round(NEAR_MM / fixed.GetSpacing()[0])))
    grow = lambda m: ndimage.binary_dilation(m, iterations=steps)   # the voxel and its six neighbours, per step
    return round((int((a & grow(b)).sum()) + int((b & grow(f)).sum())) / denom, 3)


VIEW_SPACING_MM = 2.0
VIEW_PAD_MM = 30.0
VIEW_REACH_MM = 500.0     # how far beyond the baseline scan the pictures may reach to show the follow-up scan


def _rigid_part(tx: sitk.Transform) -> sitk.Transform:
    """The rigid step of an alignment. A registration hands its result back wrapped in a list of one, and the full
    alignment is a list of [rigid, deformable], so the first entry is taken until a plain transform is left."""
    while tx.GetTransformEnum() == sitk.sitkComposite and sitk.CompositeTransform(tx).GetNumberOfTransforms() > 0:
        tx = sitk.CompositeTransform(tx).GetNthTransform(0)
    return tx


def _scan_boxes(baseline: sitk.Image, followup: sitk.Image, tx: sitk.Transform):
    """Both scans as boxes in millimetres along the baseline scan's own axes, measured from its first voxel:
    (baseline low corner, high corner), (follow-up low corner, high corner) where the alignment puts it."""
    D, org = np.array(baseline.GetDirection()).reshape(3, 3), np.array(baseline.GetOrigin())
    ext = (np.array(baseline.GetSize()) - 1.0) * np.array(baseline.GetSpacing())
    back = _rigid_part(tx).GetInverse()
    n = followup.GetSize()
    corners = [followup.TransformContinuousIndexToPhysicalPoint([i * (n[0] - 1.0), j * (n[1] - 1.0), k * (n[2] - 1.0)]) for i in (0, 1) for j in (0, 1) for k in (0, 1)]
    pts = np.array([D.T @ (np.array(back.TransformPoint(c)) - org) for c in corners])
    return (np.zeros(3), ext), (pts.min(0), pts.max(0))


def skeleton_views(baseline: sitk.Image, followup: sitk.Image, tx: sitk.Transform) -> dict:
    """Pictures for judging the alignment by eye: the skeleton of each scan seen from the front and from the side,
    both drawn in the baseline scan's frame. The follow-up scan is carried there by the rigid part of the alignment
    only: a skeleton is moved as a whole, and a deformable step that had to stretch the body to make up for a
    wrong position would hide exactly what the user needs to see. The frame is large enough to show all of the
    follow-up scan, also the part the baseline scan does not cover.

    Returns {"spacing_mm", "front": {"baseline", "followup"}, "side": {...}, "rows"} with uint8 arrays, head up; 0
    means the scan has no data there, 1 to 255 is how dense the densest thing along that line of sight is.
    Front: columns run from the patient's right to left. Side: columns run from front to back.
    "rows" says at which height of the pictures a slice of each scan lies: {"baseline": [a, b], "followup": [a, b]},
    picture row = a + b * slice number (from 0), for the middle of the slice.
    """
    D, org = np.array(baseline.GetDirection()).reshape(3, 3), np.array(baseline.GetOrigin())
    (blo, bhi), (flo, fhi) = _scan_boxes(baseline, followup, tx)
    lo = np.maximum(np.minimum(blo, flo), blo - VIEW_REACH_MM) - VIEW_PAD_MM
    hi = np.minimum(np.maximum(bhi, fhi), bhi + VIEW_REACH_MM) + VIEW_PAD_MM
    ref = sitk.Image([int(np.ceil(v / VIEW_SPACING_MM)) + 1 for v in hi - lo], sitk.sitkFloat32)
    ref.SetSpacing([VIEW_SPACING_MM] * 3)
    ref.SetDirection(baseline.GetDirection())
    ref.SetOrigin([float(v) for v in org + D @ lo])
    far = -5000.0
    out = {"spacing_mm": VIEW_SPACING_MM, "front": {}, "side": {}, "rows": {}}
    top, back = ref.GetSize()[2] - 1, _rigid_part(tx).GetInverse()
    for name, img in (("baseline", baseline), ("followup", followup)):
        n = img.GetSize()
        level = []   # of the first and of the last slice, in mm along the baseline scan's long axis, at the middle of the slice
        for k in (0, n[2] - 1):
            p = img.TransformContinuousIndexToPhysicalPoint([(n[0] - 1) / 2.0, (n[1] - 1) / 2.0, float(k)])
            level.append(float((D.T @ (np.array(p if name == "baseline" else back.TransformPoint(p)) - org))[2]))
        r0, r1 = (top - (v - lo[2]) / VIEW_SPACING_MM for v in level)
        out["rows"][name] = [round(r0, 3), round((r1 - r0) / max(n[2] - 1, 1), 5)]
    for name, img, t in (("baseline", baseline, sitk.Transform()), ("followup", followup, _rigid_part(tx))):
        # average the voxels that fall into one picture pixel first: otherwise image noise in soft tissue shows as stripes
        img = sitk.BinShrink(img, [max(1, int(VIEW_SPACING_MM / sp)) for sp in img.GetSpacing()])
        a = sitk.GetArrayViewFromImage(sitk.Resample(img, ref, t, sitk.sitkLinear, far, sitk.sitkFloat32))  # (z, y, x)
        for view, axis in (("front", 1), ("side", 2)):
            top = a.max(axis=axis)
            m = np.clip((top - 190.0) / (1000.0 - 190.0), 0.0, 1.0) ** 0.7  # bone is bright; soft tissue stays black
            pic = np.where(top > far / 2, 1.0 + 254.0 * m, 0.0)
            out[view][name] = np.ascontiguousarray(pic[::-1].astype(np.uint8))
    return out


def placement_hint(baseline: sitk.Image, followup: sitk.Image, tx: sitk.Transform, shift_mm) -> dict:
    """The user moved the follow-up skeleton by shift_mm (along the baseline scan's axes) away from where the rigid
    part of `tx` puts it. Returned as one matching place, in voxel indices, in the middle of the part both scans
    then cover."""
    D, org = np.array(baseline.GetDirection()).reshape(3, 3), np.array(baseline.GetOrigin())
    d = np.array([float(v) for v in shift_mm])
    (blo, bhi), (flo, fhi) = _scan_boxes(baseline, followup, tx)
    lo, hi = np.maximum(blo, flo + d), np.minimum(bhi, fhi + d)
    if np.any(hi - lo < 10.0):
        raise ValueError(M("err.no_overlap"))
    centre = (lo + hi) / 2.0
    pb = org + D @ centre
    cur = _rigid_part(tx)
    pf = np.array(cur.TransformPoint((org + D @ (centre - d)).tolist()))  # what was shown at centre - d is now shown at centre
    hint = {"baseline": [float(v) for v in baseline.TransformPhysicalPointToContinuousIndex(pb.tolist())],
            "followup": [float(v) for v in followup.TransformPhysicalPointToContinuousIndex(pf.tolist())], "z_only": False}
    if cur.GetTransformEnum() == sitk.sitkEuler and cur.GetDimension() == 3:
        # the position exactly as the pictures showed it: the same rotation, moved by d. new(p) = cur(p - D d)
        e, move = _euler({"fixed": cur.GetFixedParameters(), "params": cur.GetParameters()}), D @ d
        e.SetCenter((np.array(e.GetCenter()) + move).tolist())
        e.SetTranslation((np.array(e.GetTranslation()) - move).tolist())
        hint["rigid"] = {"fixed": [float(v) for v in e.GetFixedParameters()], "params": [float(v) for v in e.GetParameters()]}
    return hint


def _euler(given: dict) -> sitk.Euler3DTransform:
    e = sitk.Euler3DTransform()
    e.SetFixedParameters([float(v) for v in given["fixed"]])
    e.SetParameters([float(v) for v in given["params"]])
    return e


def _bone_points(fixed: sitk.Image, n: int = 1500) -> np.ndarray:
    """Up to n places on the baseline skeleton, in mm, always the same ones for the same scan."""
    arr = sitk.GetArrayViewFromImage(fixed)
    zz, yy, xx = np.nonzero(arr > BONE_POINTS_HU)
    if len(zz) < 200:   # hardly any dense bone in view: take what the bone-overlap score counts as bone
        zz, yy, xx = np.nonzero(arr > 180)
    if len(zz) == 0:
        return np.zeros((0, 3))
    pick = np.random.default_rng(20261224).choice(len(zz), size=min(n, len(zz)), replace=False)
    D = np.array(fixed.GetDirection()).reshape(3, 3)
    return np.array(fixed.GetOrigin()) + (np.stack([xx[pick], yy[pick], zz[pick]], 1) * np.array(fixed.GetSpacing())) @ D.T


def _covered(pts: np.ndarray, tx: sitk.Transform, moving: sitk.Image) -> np.ndarray:
    """Those of the places that the alignment tx puts inside the follow-up scan. Bone the follow-up scan does not
    show cannot be lined up with anything, and the deformable step does not move it, so it must not count when
    asking where the middle of the skeleton is or how far the skeleton moved."""
    if len(pts) == 0:
        return pts
    top = np.array(moving.GetSize()) - 1.0
    idx = np.array([moving.TransformPhysicalPointToContinuousIndex(tx.TransformPoint(q)) for q in pts.tolist()])
    return pts[np.all((idx >= 0) & (idx <= top), axis=1)]


def _turn_deg(a: sitk.Transform, b: sitk.Transform) -> float:
    """The angle between the rotations of two rigid positions, in degrees."""
    def rot(t):
        o = np.array(t.TransformPoint((0.0, 0.0, 0.0)))
        return np.stack([np.array(t.TransformPoint(tuple(float(v) for v in e))) - o for e in np.eye(3)], 1)
    return float(np.degrees(np.arccos(np.clip((np.trace(rot(b) @ rot(a).T) - 1.0) / 2.0, -1.0, 1.0))))


def _skeleton_move(pts: np.ndarray, a: sitk.Transform, b: sitk.Transform) -> float:
    """How far apart two alignments put the skeleton as a whole (mm): over places on the baseline skeleton, the
    25th percentile of the distance between where each alignment sends that place. If the whole skeleton was
    moved, even the quarter of it that moved least has moved. Ribs that moved with breathing do not count: on
    the training pairs the median over the skeleton reached 12 mm for a correct deformable step, the 25th
    percentile 3.8 mm (checks/check_soft_step.py)."""
    if len(pts) == 0:
        return 0.0
    return float(np.percentile([np.linalg.norm(np.array(a.TransformPoint(q)) - np.array(b.TransformPoint(q))) for q in pts.tolist()], 25))


def skeleton_match(views: dict) -> np.ndarray:
    """The move (mm along the baseline scan's axes) that lays the follow-up skeleton over the baseline skeleton
    best in the front and side pictures: the peak of their cross-correlation. Crude, and wrong now and then; it is
    only used to start a second try whose result is kept if the bones then fit better."""
    from scipy.signal import fftconvolve
    sp, got = views["spacing_mm"], {}
    for view in ("front", "side"):
        b = np.where(views[view]["baseline"] > 0, views[view]["baseline"] - 1.0, 0.0)
        f = np.where(views[view]["followup"] > 0, views[view]["followup"] - 1.0, 0.0)
        cc = fftconvolve(b, f[::-1, ::-1], mode="full")
        i, j = np.unravel_index(cc.argmax(), cc.shape)
        got[view] = ((j - (f.shape[1] - 1)) * sp, -(i - (f.shape[0] - 1)) * sp, float(cc.max()))  # rows run head to foot
    (dx, dz1, p1), (dy, dz2, p2) = got["front"], got["side"]
    dz = (dz1 + dz2) / 2 if abs(dz1 - dz2) <= 10 else (dz1 if p1 >= p2 else dz2)
    return np.array([dx, dy, dz])


HINT_TOLERANCE_MM = 10.0
SNAP_MM = 10.0              # the most the tool may shift a position the user set by dragging. Under half the distance between two
                            # vertebrae (20 to 35 mm), so the tool cannot hop to the next vertebra unless the user was already nearer to it
TURN_DEG = 10.0             # the most the tool may turn such a position about the middle of the skeleton. Dragging can only shift, so
                            # straightening a tilt is left to the tool; more than this is no longer tidying up
SOFT_MM = 5.0               # the most the deformable step may then move the skeleton as a whole, i.e. the quarter of it that moves least
                            # (ribs move with breathing, the spine does not). On the 13 training pairs (checks/check_soft_step.py) that
                            # quarter moved at most 3.8 mm in normal use and at least 7.1 mm when the step was undoing a position 12 mm off
BONE_POINTS_HU = 300.0      # places on the skeleton are sampled above this, to leave out vessels and kidneys filled with contrast agent
DEFORM_MAY_COST = 0.05      # after a dragged position the deformable step may cost this much bone overlap (it serves soft tissue)
SECOND_TRY_GAIN = 0.02      # a second automatic try replaces the first if its bone overlap is higher by more than this


HOLD_CORTEX_HU, HOLD_DENSE_HU, HOLD_NEAR_MM = 300.0, 150.0, 6.0


def _hold_bones(deform: sitk.Transform, fixed: sitk.Image, moving: sitk.Image, rigid: sitk.Transform, moved_mm: float = SNAP_MM):
    """Take bone that the rigid step already put in place, and that the deformable step carries far away, out of the
    deformable step.

    The deformable field is smooth. Where an organ slid along the skeleton (the liver under the ribs and beside
    the spine when the breath is held at a different depth), the field that carries the organ drags the bone next
    to it along, by as much as the organ moved; a vertebra dragged by its own height then lies on the next one, so
    the pictures still look matched. Held here: voxels denser than HOLD_DENSE_HU in both scans at the same place
    after the rigid step, within HOLD_NEAR_MM of compact bone (above HOLD_CORTEX_HU) that both scans show at the
    same place, and that the deformable step moves by more than moved_mm. The first condition leaves out soft tissue
    next to bone, the second leaves out kidneys and bowel filled with contrast agent, the third keeps the small
    corrections the deformable step makes to bone the rigid step left a little off: those are most of what it does
    to bone, and taking them out as well made bone fit worse on 14 of 19 training pairs (checks/check_hold_bones.py).
    moved_mm is SNAP_MM, the distance that cannot reach the next vertebra or rib. For held voxels the displacement
    is set to zero, so they stay where the rigid step put them; nothing else of the field is touched, so soft
    tissue goes where it went before.

    Returns the new displacement-field transform (None if nothing is held) and {"bones_held_share": share of the
    baseline's compact bone (in the part both scans show) that is held, "bones_were_moved_mm": how far the
    deformable step had moved the held voxels (90th percentile)}.
    """
    far = -5000.0
    mov = sitk.GetArrayViewFromImage(sitk.Resample(moving, fixed, rigid, sitk.sitkLinear, far, sitk.sitkFloat32))
    f = sitk.GetArrayViewFromImage(fixed)
    cortex = (f > HOLD_CORTEX_HU) & (mov > HOLD_CORTEX_HU)
    steps = max(1, int(round(HOLD_NEAR_MM / fixed.GetSpacing()[0])))
    field = sitk.DisplacementFieldTransform(deform).GetDisplacementField()
    arr = sitk.GetArrayFromImage(field)
    if arr.shape[:3] != f.shape:
        raise RuntimeError("the deformable field is not on the working grid")
    hold = (f > HOLD_DENSE_HU) & (mov > HOLD_DENSE_HU) & ndimage.binary_dilation(cortex, iterations=steps) & (np.linalg.norm(arr, axis=-1) > moved_mm)
    if not hold.any():
        return None, {"bones_held_share": 0.0, "bones_were_moved_mm": 0.0}
    was = np.linalg.norm(arr[hold], axis=1)
    arr[hold] = 0.0
    new = sitk.GetImageFromArray(arr, isVector=True)
    new.CopyInformation(field)
    shown = (f > HOLD_CORTEX_HU) & (mov > far / 2)
    info = {"bones_held_share": round(float((hold & shown).sum()) / max(int(shown.sum()), 1), 3), "bones_were_moved_mm": round(float(np.percentile(was, 90)), 1)}
    return sitk.DisplacementFieldTransform(sitk.Cast(new, sitk.sitkVectorFloat64)), info


BONE_LO_HU, BONE_HI_HU = 200.0, 800.0   # the densities the bones' own fine alignment looks at: from marrow-filled bone to compact bone
BONE_AROUND_MM = 6.0                    # ... and only this close to a named bone; everything else is flat for it


def _bone_layer(deform: sitk.Transform, fixed: sitk.Image, moving: sitk.Image, rigid: sitk.Transform, bones_fixed: sitk.Image, bones_moving: sitk.Image,
                levels=(2, 1), iterations=(40, 20), smooth_sigma=2.0):
    """Give the skeleton a fine alignment of its own, apart from the soft tissue's.

    The deformable field is smooth. Where an organ slides along the skeleton (the liver under the ribs and beside the
    spine when the breath is held at a different depth), the field that carries the organ drags the bone next to it
    along; a vertebra dragged by its own height then lies on the next one and the pictures still look matched. Organs
    and bones need two answers at such a place, so they get two fields. The second one is a demons run of its own
    from the rigid step, on pictures that show nothing but the bones a model has named in each scan (bones_fixed,
    bones_moving: masks, any grid) with BONE_AROUND_MM of surroundings: contrast-filled vessels and organs, which are
    as dense as bone, cannot drive it. It runs on the two finer levels only, so it can correct what the rigid step
    left a little off but cannot reach the next vertebra. In the baseline's named bone the final field is this second
    one; everywhere else it is the soft-tissue field, untouched, so lesions in organs go where they went before.

    Why named bones and not density: "dense in both scans" took in 77 to 94% of the heart and aorta on contrast
    chest scans of the training set, and 64% of one liver (2026-12-25). Checked on the 19 training pairs with
    checks/check_bone_layer.py; settings tried on two of them first.

    Returns the new displacement-field transform (None if the baseline has no named bone in view) and
    {"bones_named_share": share of the baseline's dense voxels (above BONE_LO_HU) that are named bone,
     "bones_apart_mm": how far the soft-tissue field would have carried named bone from where its own alignment puts
     it (90th percentile), "bones_own_moved_mm": how far the bones' own alignment moves it from the rigid step (90th percentile)}.
    """
    far = -5000.0
    on_grid = lambda mask, tx: sitk.GetArrayFromImage(sitk.Resample(sitk.Cast(mask, sitk.sitkUInt8), fixed, tx, sitk.sitkNearestNeighbor, 0)) > 0
    bf, bm = on_grid(bones_fixed, sitk.Transform()), on_grid(bones_moving, rigid)
    f = sitk.GetArrayFromImage(fixed)
    m = sitk.GetArrayFromImage(sitk.Resample(moving, fixed, rigid, sitk.sitkLinear, far, sitk.sitkFloat32))
    covered = m > far / 2
    zone = bf & covered
    if not zone.any():
        return None, {"bones_named_share": 0.0, "bones_apart_mm": 0.0, "bones_own_moved_mm": 0.0}
    steps = max(1, int(round(BONE_AROUND_MM / fixed.GetSpacing()[0])))

    def only_bones(a, mask):   # where the follow-up shows nothing, both pictures are flat, so nothing pulls there
        im = sitk.GetImageFromArray(np.where(ndimage.binary_dilation(mask, iterations=steps) & covered, np.clip(a, BONE_LO_HU, BONE_HI_HU), BONE_LO_HU).astype(np.float32))
        im.CopyInformation(fixed)
        return im

    bone = sitk.GetArrayFromImage(_demons_levels(only_bones(f, bf), only_bones(m, bm), levels, iterations, smooth_sigma))
    field = sitk.DisplacementFieldTransform(deform).GetDisplacementField()
    arr = sitk.GetArrayFromImage(field)
    if arr.shape[:3] != f.shape:
        raise RuntimeError("the deformable field is not on the working grid")
    apart = np.linalg.norm(arr[zone] - bone[zone], axis=1)
    moved = np.linalg.norm(bone[zone], axis=1)
    arr[zone] = bone[zone]
    new = sitk.GetImageFromArray(arr, isVector=True)
    new.CopyInformation(field)
    dense = (f > BONE_LO_HU) & covered
    info = {"bones_named_share": round(float((zone & dense).sum()) / max(int(dense.sum()), 1), 3),
            "bones_apart_mm": round(float(np.percentile(apart, 90)), 1), "bones_own_moved_mm": round(float(np.percentile(moved, 90)), 1)}
    return sitk.DisplacementFieldTransform(sitk.Cast(new, sitk.sitkVectorFloat64)), info


def register(baseline: sitk.Image, followup: sitk.Image, deformable: bool = True, hints: list | None = None, refine: bool = True,
             second_try_below: float | None = None, log=None, snap_mm: float | None = SNAP_MM, hold_bones: bool | None = None, bone_masks: tuple | None = None) -> dict:
    """Align follow-up to baseline (see register_once). Without hints, and if the bone overlap comes out below
    second_try_below, the tool tries once more by itself: it starts from the position where the two skeleton
    pictures match best and keeps that result if the bones then fit better. The starting place of a kept second
    try is returned as "second_try_hint" so the opposite direction can start from the same place.

    snap_mm limits how far the tool may shift a position the user set by dragging; the tool's own second try is
    not the user's position and has no such limit."""
    out = register_once(baseline, followup, deformable, hints, refine, log, snap_mm=snap_mm, hold_bones=hold_bones, bone_masks=bone_masks)
    if hints or second_try_below is None or out["bone_overlap"] >= second_try_below:
        return out
    try:
        move = skeleton_match(skeleton_views(baseline, followup, out["transform"]))
        if float(np.linalg.norm(move)) < 2 * VIEW_SPACING_MM:
            out["second_try"] = M("reg.second.same")
            return out
        hint = dict(placement_hint(baseline, followup, out["transform"], move), placed=True)
        hint.pop("rigid", None)   # the first try was wrong, so its rotation is not worth keeping: start from the matching place alone
        alt = register_once(baseline, followup, deformable, [hint], True, log, snap_mm=None, hold_bones=hold_bones, bone_masks=bone_masks)
    except (ValueError, RuntimeError) as e:
        out["second_try"] = M("reg.second.impossible", error=str(e).splitlines()[-1][:180])
        return out
    note = dict(a=out["bone_overlap"], mm=f"{float(np.linalg.norm(move)):.0f}", b=alt["bone_overlap"])
    if alt["bone_overlap"] > out["bone_overlap"] + SECOND_TRY_GAIN:
        for k in ("hint_policy", "hint_kept", "hint_residual_mm", "bone_overlap_as_placed", "shifted_mm", "soft_moved_mm", "turned_deg", "suggestion"):
            alt.pop(k, None)
        alt.update(hints_used=0, second_try=M("reg.second.kept", **note), second_try_kept=True, second_try_hint=hint, seconds=round(alt["seconds"] + out["seconds"], 1))
        return alt
    out["second_try"] = M("reg.second.first_kept", **note)
    return out


def _shift_between(baseline: sitk.Image, shown: sitk.Transform, wanted: sitk.Transform, pb: np.ndarray) -> list[float]:
    """The move, in mm along the baseline scan's axes, that takes the follow-up scan from where `shown` puts it to
    where `wanted` puts it, measured at the baseline point pb. It is what placement_hint takes as shift_mm."""
    D = np.array(baseline.GetDirection()).reshape(3, 3)
    d = pb - np.array(_rigid_part(shown).GetInverse().TransformPoint(wanted.TransformPoint(pb.tolist())))
    return [round(float(v), 1) for v in D.T @ d]


def register_once(baseline: sitk.Image, followup: sitk.Image, deformable: bool = True, hints: list | None = None, refine: bool = True, log=None,
                  snap_mm: float | None = None, rigid_given: sitk.Transform | None = None, hold_bones: bool | None = None, bone_masks: tuple | None = None) -> dict:
    """Align follow-up to baseline. Returns {"transform", "rigid", ...quality figures...}.

    hints: places the user says are the same on both scans, [{"baseline": [x, y, z], "followup": [x, y, z],
    "z_only": bool}] in voxel indices. The rigid step starts from them.

    A marked place is taken as exact: if the automatic refinement moves any of them by more than HINT_TOLERANCE_MM,
    the refinement is dropped and the user's position is kept.

    A hint with "placed": True comes from dragging the follow-up skeleton onto the baseline skeleton by eye. The
    position is the user's. The rigid step may shift it by at most snap_mm, measured at the middle of the skeleton,
    and turn it about that middle by at most TURN_DEG (a drag cannot turn, so straightening is the tool's part),
    and only if the bones then fit at least as well. The deformable step may then move the skeleton as a whole
    by at most SOFT_MM more (_skeleton_move), else it is left out. If fitting the bones would take the position further, it stays
    exactly as placed, nothing else is done to it, and where the tool would put it is returned as "suggestion" for
    the user to look at. refine=False uses the position exactly as given without trying. snap_mm=None (the tool's
    own second try) means no limit. "shifted_mm" and "turned_deg" say how far the result is from where it was placed;
    "soft_moved_mm" is the deformable step's share of shifted_mm.

    rigid_given: the rigid part is already decided (the opposite direction of an alignment); only the deformable
    step is run.

    hold_bones: after the deformable step, bone that the rigid step had put in place and that the deformable step
    carried further than SNAP_MM is put back (_hold_bones). None = yes, unless the deformable step moved the
    skeleton as a whole by more than SOFT_MM; False = never (the behaviour before 2026-12-25); True = always.

    bone_masks: (baseline's, follow-up's) masks of the bones a model has named in each scan, on any grid, or a function
    that returns the two (or None) when asked. With them the
    skeleton gets a fine alignment of its own (_bone_layer) in place of the hold_bones rule, under the same condition:
    not when the deformable step moved the skeleton as a whole by more than SOFT_MM. hold_bones=False switches this off too.
    """
    t0 = time.time()
    fixed = sitk.Clamp(_resample_iso(baseline, WORK_SPACING_MM), sitk.sitkFloat32, -1000.0, 1000.0)
    moving = sitk.Clamp(_resample_iso(followup, WORK_SPACING_MM), sitk.sitkFloat32, -1000.0, 1000.0)
    pts = _hint_points(hints, baseline, followup)
    placed = any(h.get("placed") for h in hints or [])
    whole = next((h["rigid"] for h in hints or [] if h.get("placed") and h.get("rigid")), None)
    if rigid_given is not None:
        init = rigid_given
    elif whole:
        init = _euler(whole)   # the position exactly as the pictures showed it when it was placed
    elif pts:
        init = _initial_from_hints(pts, fixed, moving)
    else:
        init = sitk.CenteredTransformInitializer(fixed, moving, sitk.Euler3DTransform(), sitk.CenteredTransformInitializerFilter.GEOMETRY)
    bones = None
    if placed and rigid_given is None:
        bones = _bone_points(fixed)
        shared = _covered(bones, init, moving)   # the part of the skeleton both scans show, where the follow-up scan was placed
        bones = shared if len(shared) >= 50 else bones
    R = sitk.ImageRegistrationMethod()
    R.SetMetricAsMattesMutualInformation(numberOfHistogramBins=48)
    R.SetMetricSamplingStrategy(R.RANDOM)
    R.SetMetricSamplingPercentage(0.25, seed=20261224)
    R.SetMetricFixedMask(_bone_mask(fixed))  # rigid step is driven by bone
    R.SetInterpolator(sitk.sitkLinear)
    R.SetOptimizerAsRegularStepGradientDescent(learningRate=2.0, minStep=1e-3, numberOfIterations=200, gradientMagnitudeTolerance=1e-6)
    R.SetOptimizerScalesFromPhysicalShift()
    R.SetShrinkFactorsPerLevel([4, 2, 1])
    R.SetSmoothingSigmasPerLevel([2, 1, 0])
    R.SmoothingSigmasAreSpecifiedInPhysicalUnitsOff()
    R.SetInitialTransform(init, inPlace=False)
    out = {"method": "rigid", "hints_used": len(pts)}
    try:
        if rigid_given is not None or (pts and not refine):
            raise RuntimeError("the position was given")
        rigid = _rigid_part(R.Execute(fixed, moving))
        out["rigid_stop"] = f"{R.GetOptimizerIteration()} iterations; {R.GetOptimizerStopConditionDescription()}"
        out["metric_rigid"] = float(R.GetMetricValue())
    except RuntimeError as e:  # e.g. no overlap at the starting position: keep the starting position
        rigid = init
        out["rigid_error"] = str(e).splitlines()[-1][:200]
    if rigid_given is not None:
        out.pop("rigid_error", None)
    elif pts and not refine:
        out.pop("rigid_error", None)
        out.update(hint_kept=True, shifted_mm=0.0, hint_policy=M("reg.policy.exact"))
        deformable = False
    elif placed:
        middle = np.median(bones, axis=0) if len(bones) else np.array(fixed.TransformContinuousIndexToPhysicalPoint([(n - 1) / 2.0 for n in fixed.GetSize()]))
        drift = float(np.linalg.norm(np.array(rigid.TransformPoint(middle.tolist())) - np.array(init.TransformPoint(middle.tolist()))))
        turn = _turn_deg(init, rigid)
        as_placed, tuned = _bone_overlap(fixed, moving, init), _bone_overlap(fixed, moving, rigid)
        too_far = snap_mm is not None and (drift > snap_mm or turn > TURN_DEG)
        keep = bool(tuned < as_placed or too_far)
        out.update(hint_kept=keep, bone_overlap_as_placed=as_placed, shifted_mm=0.0, turned_deg=0.0)
        would = M("reg.would.shift", mm=f"{np.ceil(drift) if too_far else round(drift):.0f}", turn=M("reg.would.turn", deg=f"{turn:.0f}") if turn >= 1 else "")
        if too_far:  # the user's position stays, untouched; the tool only says where it would go
            deformable = False
            out["hint_policy"] = M("reg.policy.too_far", would=would, max_mm=f"{snap_mm:.0f}", max_deg=f"{TURN_DEG:.0f}")
            out["deformable_dropped"] = M("reg.dropped.bones_first")
            if tuned > as_placed + SECOND_TRY_GAIN:
                out["suggestion"] = {"shift_mm": _shift_between(baseline, init, rigid, middle), "moved_mm": round(drift, 1), "turned_deg": round(turn, 1), "bone_overlap": tuned,
                                     "rigid": {"fixed": [float(v) for v in rigid.GetFixedParameters()], "params": [float(v) for v in rigid.GetParameters()]}}
        elif keep:
            out["hint_policy"] = M("reg.policy.rigid_out", tuned=tuned, placed=as_placed)
        else:
            out["hint_policy"] = M("reg.policy.shifted", would=would, tuned=tuned, placed=as_placed)
            out.update(shifted_mm=round(drift, 1), turned_deg=round(turn, 1))
        if keep:
            rigid = init
    elif pts:
        drift = max(_hint_residuals(rigid, pts))
        out["hint_kept"] = bool(drift > HINT_TOLERANCE_MM)
        if drift > HINT_TOLERANCE_MM:
            rigid = init
            out["hint_policy"] = M("reg.policy.kept_given", mm=f"{drift:.0f}")
        else:
            out["hint_policy"] = M("reg.policy.refined")
    out["bone_overlap_rigid"] = _bone_overlap(fixed, moving, rigid)
    if log:
        log(f"rigid done in {time.time() - t0:.0f}s: bone overlap {out['bone_overlap_rigid']}")
    out["rigid"] = rigid
    final = rigid
    out["deformable"] = False
    if deformable:
        try:
            deform, info = _demons(fixed, moving, rigid)
            final = sitk.CompositeTransform([rigid, deform])  # last added is applied first: point -> deform -> rigid
            out.update(deformable=True, **info)
        except RuntimeError as e:  # keep the rigid result rather than fail the case
            out["deformable_error"] = str(e).splitlines()[-1][:200]
    out["bone_overlap"] = _bone_overlap(fixed, moving, final)
    if bones is not None and out["deformable"]:
        extra = _skeleton_move(bones, rigid, final)   # how far the deformable step moves the skeleton on top of the rigid step
        if snap_mm is not None and extra > SOFT_MM:
            final, out["deformable"] = rigid, False
            out["deformable_dropped"] = M("reg.dropped.skeleton", mm=f"{np.ceil(extra):.0f}", max=f"{SOFT_MM:.0f}")
            out["bone_overlap"] = out["bone_overlap_rigid"]
        elif out["bone_overlap"] < out["bone_overlap_rigid"] - DEFORM_MAY_COST:
            final, out["deformable"] = rigid, False
            out["deformable_dropped"] = M("reg.dropped.worse", a=out["bone_overlap"], b=out["bone_overlap_rigid"])
            out["bone_overlap"] = out["bone_overlap_rigid"]
        else:
            out.update(shifted_mm=round(out["shifted_mm"] + extra, 1), soft_moved_mm=round(extra, 1))
    if out["deformable"] and hold_bones is not False:
        # Bone that the rigid step put in place stays there (_hold_bones). Not when the deformable step moves the skeleton as a whole: then the
        # rigid step itself was off and the deformable step is making up for it, bones included.
        sk = bones if bones is not None else _covered(_bone_points(fixed), rigid, moving)
        whole = _skeleton_move(sk, rigid, final) if len(sk) else 0.0
        masks = (bone_masks() if callable(bone_masks) else bone_masks) if hold_bones or whole <= SOFT_MM else None   # may be a function, so that naming the bones can run meanwhile
        own = masks is not None
        if own:
            held, hold_info = _bone_layer(deform, fixed, moving, rigid, *masks)
            own = held is not None
        if not own:
            held, hold_info = _hold_bones(deform, fixed, moving, rigid) if hold_bones or whole <= SOFT_MM else (None, {})
        if held is not None:
            final = sitk.CompositeTransform([rigid, held])
            out.update(bone_overlap_before_hold=out["bone_overlap"], **hold_info, **({"bones_own": True} if own else {"bones_held": True}))
            out["bone_overlap"] = _bone_overlap(fixed, moving, final)
            if "soft_moved_mm" in out:   # a placed position: what is reported is how far the skeleton ends from where it was put, now that its bones are held
                extra = _skeleton_move(sk, rigid, final)
                out.update(shifted_mm=round(out["shifted_mm"] - out["soft_moved_mm"] + extra, 1), soft_moved_mm=round(extra, 1))
        elif hold_bones or whole <= SOFT_MM:
            out.update(bones_held=False)   # the deformable step carries no matched bone further than SNAP_MM
        else:
            out.update(bones_held=False, bones_not_held=f"the deformable step moved the whole skeleton by {whole:.0f} mm")
    if rigid_given is not None:
        pass
    elif pts and not placed and out["deformable"]:
        moved = max(_hint_residuals(final, pts))
        if moved > HINT_TOLERANCE_MM:  # the user's marked places win over the deformable step
            final, out["deformable"] = rigid, False
            out["deformable_dropped"] = M("reg.dropped.marked", mm=f"{moved:.0f}")
            out["bone_overlap"] = out["bone_overlap_rigid"]
    if pts:
        out["hint_residual_mm"] = [round(v, 1) for v in _hint_residuals(final, pts)]
    out["bone_near"] = _bone_near(fixed, moving, final)
    out.update(transform=final, seconds=round(time.time() - t0, 1))
    if log:
        log(f"alignment done in {out['seconds']}s: " + str({k: v for k, v in out.items() if k not in ('transform', 'rigid')}))
    return out


def _demons_levels(f: sitk.Image, m: sitk.Image, levels, iterations, smooth_sigma) -> sitk.Image:
    """Symmetric-forces demons from coarse to fine on two images of the same grid; returns the displacement field on that grid."""
    field = None
    for shrink, n_iter in zip(levels, iterations):
        if shrink > 1:
            fs = sitk.Shrink(sitk.SmoothingRecursiveGaussian(f, [shrink * 0.7 * sp for sp in f.GetSpacing()]), [shrink] * 3)
            ms = sitk.Shrink(sitk.SmoothingRecursiveGaussian(m, [shrink * 0.7 * sp for sp in m.GetSpacing()]), [shrink] * 3)
        else:
            fs, ms = f, m
        if field is None:
            field = sitk.Image(fs.GetSize(), sitk.sitkVectorFloat64)
            field.CopyInformation(fs)
        else:
            field = sitk.Resample(field, fs, sitk.Transform(), sitk.sitkLinear, 0.0, sitk.sitkVectorFloat64)
        d = sitk.FastSymmetricForcesDemonsRegistrationFilter()
        d.SetNumberOfIterations(n_iter)
        d.SetSmoothDisplacementField(True)
        d.SetStandardDeviations(smooth_sigma)
        field = d.Execute(fs, ms, field)
    return sitk.Cast(field, sitk.sitkVectorFloat64)


def _demons(fixed: sitk.Image, moving: sitk.Image, rigid: sitk.Transform, levels=(4, 2, 1), iterations=(60, 40, 20), smooth_sigma=2.0):
    """Deformable step: multi-resolution symmetric-forces demons on the rigidly aligned images.

    Returns a displacement-field transform defined on the baseline working grid. Voxels the follow-up scan does
    not cover take the baseline value, so they produce no force.
    """
    far = -5000.0
    mov = sitk.Resample(moving, fixed, rigid, sitk.sitkLinear, far, sitk.sitkFloat32)
    covered = sitk.Cast(mov > (far / 2), sitk.sitkFloat32)
    mov = mov * covered + fixed * (1.0 - covered)
    f = sitk.Clamp(fixed, sitk.sitkFloat32, -1000.0, 400.0)
    m = sitk.Clamp(mov, sitk.sitkFloat32, -1000.0, 400.0)
    before = float(sitk.GetArrayViewFromImage(sitk.Abs(f - m)).mean())
    field = _demons_levels(f, m, levels, iterations, smooth_sigma)
    mag = sitk.GetArrayFromImage(sitk.VectorMagnitude(field))
    tx = sitk.DisplacementFieldTransform(sitk.Image(field))
    warped = sitk.Resample(m, f, tx, sitk.sitkLinear, 0.0, sitk.sitkFloat32)
    after = float(sitk.GetArrayViewFromImage(sitk.Abs(f - warped)).mean())
    info = {"method": "demons", "max_displacement_mm": round(float(mag.max()), 1), "p99_displacement_mm": round(float(np.percentile(mag, 99)), 1),
            "mean_abs_diff_before_hu": round(before, 1), "mean_abs_diff_after_hu": round(after, 1)}
    return tx, info


def map_point(transform: sitk.Transform, baseline: sitk.Image, followup: sitk.Image, idx_baseline) -> np.ndarray:
    """Baseline voxel index (x, y, z) -> follow-up continuous voxel index."""
    p = baseline.TransformContinuousIndexToPhysicalPoint([float(v) for v in idx_baseline])
    q = transform.TransformPoint(p)
    return np.array(followup.TransformPhysicalPointToContinuousIndex(q))


def pairing_info(transform: sitk.Transform, baseline: sitk.Image, followup: sitk.Image) -> dict:
    """Two ways to say which follow-up slice belongs to a baseline slice, and how far apart they are.

    slice_map pairs slices through the whole alignment, so where soft tissue was aligned it follows the soft tissue in
    the middle of the picture. The rigid part alone pairs them by the bones. When the organs sit elsewhere against the
    skeleton than at baseline (a different depth of breathing does that), the two pairings differ.

    Returns {"bones": {"followup": [a, b], "baseline": [a, b]}, "apart_max_mm", "apart_at", "apart_share_5mm"}:
    by the bones, the slice of that scan is a + b * (slice of the other scan), which may lie outside the scan;
    apart_max_mm is the largest distance along the body between the two pairings over the baseline slices that both
    scans show, positive when the soft tissue lies towards the head of where the bones put it; apart_at is the baseline
    slice where that is; apart_share_5mm is the share of those slices where the pairings are 5 mm or more apart.
    """
    rig = _rigid_part(transform)
    (nx, ny, nz), (fx, fy, fz) = baseline.GetSize(), followup.GetSize()
    line = lambda t, src, dst, cx, cy, n: [float(map_point(t, src, dst, [cx, cy, z])[2]) for z in (0, max(n - 1, 1))]
    f0, f1 = line(rig, baseline, followup, nx / 2.0, ny / 2.0, nz)
    b0, b1 = line(rig.GetInverse(), followup, baseline, fx / 2.0, fy / 2.0, fz)
    out = {"bones": {"followup": [round(f0, 3), round((f1 - f0) / max(nz - 1, 1), 5)], "baseline": [round(b0, 3), round((b1 - b0) / max(fz - 1, 1), 5)]},
           "apart_max_mm": 0.0, "apart_at": None, "apart_share_5mm": 0.0}
    a, b = out["bones"]["followup"]
    bone = a + b * np.arange(nz)
    soft = np.array([map_point(transform, baseline, followup, [nx / 2.0, ny / 2.0, z])[2] for z in range(nz)])
    both = np.nonzero((bone >= 0) & (bone <= fz - 1) & (soft >= 0) & (soft <= fz - 1))[0]
    if len(both):
        up = 1.0 if followup.TransformIndexToPhysicalPoint((0, 0, min(1, fz - 1)))[2] >= followup.GetOrigin()[2] else -1.0   # do slice numbers rise towards the head?
        apart = (soft - bone)[both] * followup.GetSpacing()[2] * up
        i = int(np.argmax(np.abs(apart)))
        out.update(apart_max_mm=round(float(apart[i]), 1), apart_at=int(both[i]), apart_share_5mm=round(float((np.abs(apart) >= 5).mean()), 2))
    return out


POINT_MAP_SCALE = 16


def point_map(transform: sitk.Transform, src: sitk.Image, dst: sitk.Image, grid_mm: float = WORK_SPACING_MM) -> dict:
    """Where the alignment puts every place of one scan in the other, as a table the page can look things up in
    without asking the server: for every node of a grid over src, the voxel position (x, y, z) in dst of that place.
    With grid_mm = WORK_SPACING_MM the nodes are the voxels of the working grid of src (_resample_iso), the grid the
    deformable field is stored on, so interpolating between nodes gives what the alignment itself gives; a coarser
    grid smears the field where it changes sharply, which it does at held bone (checks/check_point_map.py).

    Returns {"n": [gx, gy, gz], "step": voxels of src from one node to the next along x, y, z, "scale": s,
    "data": int16 array of shape (gz, gy, gx, 3)}: positions times s; node (0, 0, 0) is voxel (0, 0, 0) of src.
    """
    n = [max(8, int(round(sz * sp / grid_mm))) for sz, sp in zip(src.GetSize(), src.GetSpacing())]
    field = sitk.TransformToDisplacementField(transform, sitk.sitkVectorFloat64, n, src.GetOrigin(), [grid_mm] * 3, src.GetDirection())
    d = sitk.GetArrayFromImage(field)                                           # (gz, gy, gx, 3), mm, along the physical axes
    D = np.array(src.GetDirection()).reshape(3, 3)
    zz, yy, xx = np.meshgrid(np.arange(n[2]), np.arange(n[1]), np.arange(n[0]), indexing="ij")
    p = np.array(src.GetOrigin()) + (np.stack([xx, yy, zz], -1) * grid_mm) @ D.T
    Dd = np.array(dst.GetDirection()).reshape(3, 3)
    idx = ((p + d - np.array(dst.GetOrigin())) @ Dd) / np.array(dst.GetSpacing())   # the direction matrix is orthonormal: its transpose is its inverse
    return {"n": n, "step": [grid_mm / sp for sp in src.GetSpacing()], "scale": POINT_MAP_SCALE, "data": np.clip(np.round(idx * POINT_MAP_SCALE), -32000, 32000).astype(np.int16)}


def look_up(pm: dict, x: float, y: float, z: float) -> np.ndarray:
    """The position in the other scan of voxel position (x, y, z), from a point_map table (what the page does)."""
    g, n = pm["data"], pm["n"]
    f = [min(max(v / st, 0.0), m - 1.0) for v, st, m in zip((x, y, z), pm["step"], n)]
    i0 = [max(0, min(int(np.floor(v)), m - 2)) for v, m in zip(f, n)]
    t = [v - i for v, i in zip(f, i0)]
    acc = np.zeros(3)
    for dz in (0, 1):
        for dy in (0, 1):
            for dx in (0, 1):
                w = (t[0] if dx else 1 - t[0]) * (t[1] if dy else 1 - t[1]) * (t[2] if dz else 1 - t[2])
                if w:
                    acc += w * g[min(i0[2] + dz, n[2] - 1), min(i0[1] + dy, n[1] - 1), min(i0[0] + dx, n[0] - 1)]
    return acc / pm["scale"]


def index_matrix(transform: sitk.Transform, src: sitk.Image, dst: sitk.Image) -> list:
    """For a rigid transform: the 3 x 4 matrix that takes a voxel position of src to the voxel position in dst."""
    o = map_point(transform, src, dst, [0, 0, 0])
    cols = [map_point(transform, src, dst, e) - o for e in ([1, 0, 0], [0, 1, 0], [0, 0, 1])]
    return [[round(float(cols[0][i]), 6), round(float(cols[1][i]), 6), round(float(cols[2][i]), 6), round(float(o[i]), 4)] for i in range(3)]


def map_box(transform, baseline, followup, bmin, bmax) -> tuple[np.ndarray, np.ndarray]:
    """Carry a baseline voxel box to follow-up: the box around its eight mapped corners."""
    corners = [[x, y, z] for x in (bmin[0], bmax[0]) for y in (bmin[1], bmax[1]) for z in (bmin[2], bmax[2])]
    pts = np.array([map_point(transform, baseline, followup, c) for c in corners])
    return pts.min(0), pts.max(0)


def warp_to_baseline(transform, baseline: sitk.Image, moving: sitk.Image, labels: bool, default: float = 0.0) -> sitk.Image:
    """Resample a follow-up image or label map onto the baseline grid."""
    interp = sitk.sitkNearestNeighbor if labels else sitk.sitkLinear
    return sitk.Resample(moving, baseline, transform, interp, default, moving.GetPixelID())


def slice_map(transform, baseline: sitk.Image, followup: sitk.Image) -> list[int]:
    """For each baseline slice, the follow-up slice that shows the same level at the image centre."""
    nx, ny, nz = baseline.GetSize()
    out = []
    for z in range(nz):
        q = map_point(transform, baseline, followup, [nx / 2.0, ny / 2.0, z])
        out.append(int(np.clip(round(q[2]), 0, followup.GetSize()[2] - 1)))
    return out
