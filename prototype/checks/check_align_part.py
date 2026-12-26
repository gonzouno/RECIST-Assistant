"""Would lining up a chosen part of the body, instead of the whole scan, put what lies in that part closer?

The tool's rigid step fits all the bone both scans show with one rigid move. When the patient lies differently
(rib cage against lower spine), no single move fits everything, and the deformable step has to make up the rest.
This check tries the alternative on the training pairs: for each outlined target lesion, take the band of the body
around its level (40 mm or 80 mm either way), fit only the bones in that band (starting from the tool's own rigid
result, turning about the middle of the band), then run the deformable step as usual. It reports, for the target,
how far each alignment puts it from the radiologist's outline, and how well the bones in the band then match.

A second table gives, for every pair, how well the bones match level by level (bands of 30 mm) after the tool's
rigid step and after its deformable step: this is what the skeleton pictures of the Alignment tab show (rigid
only) against what the tool actually uses.

Usage: check_align_part.py <train|test> <targets.csv> <levels.csv>
"""
import csv, os, sys
import numpy as np
from scipy import ndimage
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(12)
from recist_assistant.io import load_volume, load_labels
from recist_assistant.register import WORK_SPACING_MM, _bone_mask, _demons, _resample_iso, _rigid_part, _turn_deg, register
from pairs import pairs, targets

FAR = -5000.0
HALF_MM = (40, 80)
LEVEL_MM = 30


def rigid_fit(fixed, moving, init, mask):   # the engine's rigid step with another mask and starting position
    R = sitk.ImageRegistrationMethod()
    R.SetMetricAsMattesMutualInformation(numberOfHistogramBins=48)
    R.SetMetricSamplingStrategy(R.RANDOM)
    R.SetMetricSamplingPercentage(0.25, seed=20261224)
    R.SetMetricFixedMask(mask)
    R.SetInterpolator(sitk.sitkLinear)
    R.SetOptimizerAsRegularStepGradientDescent(learningRate=2.0, minStep=1e-3, numberOfIterations=200, gradientMagnitudeTolerance=1e-6)
    R.SetOptimizerScalesFromPhysicalShift()
    R.SetShrinkFactorsPerLevel([4, 2, 1])
    R.SetSmoothingSigmasPerLevel([2, 1, 0])
    R.SmoothingSigmasAreSpecifiedInPhysicalUnitsOff()
    R.SetInitialTransform(init, inPlace=False)
    return _rigid_part(R.Execute(fixed, moving))


def about(rigid, c):   # the same rigid move, written as a turn about the point c
    e = sitk.Euler3DTransform(rigid)
    M, c0, t0 = np.array(e.GetMatrix()).reshape(3, 3), np.array(e.GetCenter()), np.array(e.GetTranslation())
    out = sitk.Euler3DTransform(e)
    out.SetCenter([float(v) for v in c])
    out.SetTranslation([float(v) for v in M @ (np.array(c) - c0) + c0 + t0 - np.array(c)])
    return out


def near(fa, moving, fixed, tx, k0=None, k1=None):
    """Share of bone (both scans together) with the other scan's bone within 3 mm, in slices k0..k1 of the working grid."""
    w = sitk.GetArrayFromImage(sitk.Resample(moving, fixed, tx, sitk.sitkLinear, FAR, sitk.sitkFloat32))
    f = fa > 180
    a, b = f & (w > FAR / 2), w > 180
    na, nb = a & ndimage.binary_dilation(b), b & ndimage.binary_dilation(f)
    sl = slice(k0, None if k1 is None else k1 + 1)
    denom = int(a[sl].sum()) + int(b[sl].sum())
    return (round((int(na[sl].sum()) + int(nb[sl].sum())) / denom, 3) if denom else None), denom


if __name__ == "__main__":
    subset, out_targets, out_levels = sys.argv[1:4]
    T = targets()
    wt = csv.writer(open(out_targets, "w", newline="")); wl = csv.writer(open(out_levels, "w", newline=""))
    wt.writerow(["patient", "region", "base_date", "fu_date", "target", "level_mm", "half_mm", "band_bone_voxels", "whole_rigid_mm", "whole_final_mm", "part_rigid_mm", "part_final_mm",
                 "band_near_whole_rigid", "band_near_whole_final", "band_near_part_rigid", "band_near_part_final", "part_moved_band_mm", "part_turned_deg", "all_near_whole_final", "all_near_part_final"])
    wl.writerow(["patient", "region", "base_date", "fu_date", "level_lo_mm", "level_hi_mm", "bone_voxels", "near_rigid", "near_final"])
    for b, f in pairs():
        if b["subset"] != subset:
            continue
        vb, vf = load_volume(b["image"]), load_volume(f["image"])
        reg = register(vb.img, vf.img, second_try_below=0.50)
        rigid, final = reg["rigid"], reg["transform"]
        fixed = sitk.Clamp(_resample_iso(vb.img, WORK_SPACING_MM), sitk.sitkFloat32, -1000.0, 1000.0)
        moving = sitk.Clamp(_resample_iso(vf.img, WORK_SPACING_MM), sitk.sitkFloat32, -1000.0, 1000.0)
        fa = sitk.GetArrayFromImage(fixed)
        nz = fa.shape[0]
        step = int(LEVEL_MM / WORK_SPACING_MM)
        prof = []
        for k0 in range(0, nz, step):
            k1 = min(nz - 1, k0 + step - 1)
            (nr, n), (nf, _) = near(fa, moving, fixed, rigid, k0, k1), near(fa, moving, fixed, final, k0, k1)
            if n >= 300:
                wl.writerow([b["patient"], b["region"], b["date"], f["date"], k0 * WORK_SPACING_MM, (k1 + 1) * WORK_SPACING_MM, n, nr, nf]); prof.append((nr, nf))
        print(b["patient"], b["region"], b["date"], f["date"], f"| whole scan: bones matched {near(fa, moving, fixed, rigid)[0]} after the rigid step, {reg['bone_near']} as used ({'with' if reg['deformable'] else 'without'} the deformable step);"
              f" level by level (30 mm bands, feet to head) rigid: {' '.join(f'{r:.2f}' for r, _ in prof)} | as used: {' '.join(f'{x:.2f}' for _, x in prof)}", flush=True)
        aliases = sorted(set(T.get(b["uuid"], {})) & set(T.get(f["uuid"], {})))
        if not aliases:
            continue
        lb, lf = load_labels(b["mask"], vb), load_labels(f["mask"], vf)
        bone = sitk.GetArrayFromImage(_bone_mask(fixed))
        for a in aliases:
            cb = np.array(ndimage.center_of_mass(lb == T[b["uuid"]][a][0])); cf = np.array(ndimage.center_of_mass(lf == T[f["uuid"]][a][0]))
            pb, pf = vb.index_to_physical(cb), vf.index_to_physical(cf)
            err = lambda tx: float(np.linalg.norm(np.array(tx.TransformPoint(pb.tolist())) - pf))
            kz = fixed.TransformPhysicalPointToContinuousIndex(pb.tolist())[2]
            for half in HALF_MM:
                k0, k1 = max(0, int(round(kz - half / WORK_SPACING_MM))), min(nz - 1, int(round(kz + half / WORK_SPACING_MM)))
                m = bone.copy(); m[:k0] = 0; m[k1 + 1:] = 0
                if int(m.sum()) < 3000:
                    print("   target", a, f"band of {half} mm either way: too little bone, skipped", flush=True); continue
                mask = sitk.GetImageFromArray(m); mask.CopyInformation(fixed)
                zz, yy, xx = np.nonzero(sitk.GetArrayViewFromImage(sitk.BinaryThreshold(fixed, 180.0, 4000.0, 1, 0))[k0:k1 + 1])
                centre = np.array(fixed.TransformContinuousIndexToPhysicalPoint([float(xx.mean()), float(yy.mean()), float(zz.mean() + k0)]))
                part = rigid_fit(fixed, moving, about(rigid, centre), mask)
                try:
                    deform, _ = _demons(fixed, moving, part)
                    part_final = sitk.CompositeTransform([part, deform])
                except RuntimeError:
                    part_final = part
                moved = float(np.linalg.norm(np.array(part.TransformPoint(centre.tolist())) - np.array(rigid.TransformPoint(centre.tolist()))))
                row = [round(err(t), 1) for t in (rigid, final, part, part_final)]
                band = [near(fa, moving, fixed, t, k0, k1)[0] for t in (rigid, final, part, part_final)]
                wt.writerow([b["patient"], b["region"], b["date"], f["date"], a, round(kz * WORK_SPACING_MM), half, int(m.sum())] + row + band
                            + [round(moved, 1), round(_turn_deg(rigid, part), 1), near(fa, moving, fixed, final)[0], near(fa, moving, fixed, part_final)[0]])
                print(f"   target {a} at level {kz * WORK_SPACING_MM:.0f} mm, band {half} mm either way: from the outline, whole-scan rigid {row[0]} / as used {row[1]} mm; this part rigid {row[2]} / with deformable {row[3]} mm;"
                      f" bones in the band matched {band[0]} / {band[1]} against {band[2]} / {band[3]}; the part fit moved the band {moved:.1f} mm and turned it {_turn_deg(rigid, part):.1f} deg", flush=True)
