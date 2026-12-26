"""What does looking places up in the coarse table (register.point_map) cost against asking the alignment itself?

For stored cases: random places inside the body of the baseline scan, carried to the follow-up scan by the alignment
(exact) and by the table with interpolation, for several node spacings, separately for places anywhere in the
patient and for places in bone (where the field changes sharply once matched bone is held in place). Reported: the
distance between the two in mm, and how far the slice is off.

Usage: check_point_map.py <case> [<case> ...]
"""
import os, sys, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import SimpleITK as sitk
from recist_assistant.models import load_config
from recist_assistant.pipeline import Case
from recist_assistant.register import look_up, map_point, point_map

cfg = load_config()
SIZES = (3.0, 6.0, 12.0, 18.0)   # 3 mm is the grid the alignment itself works on, and what the page gets
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(int(cfg.get("threads", 8)))
for name in sys.argv[1:]:
    c = Case(os.path.join(cfg["cases_dir"], name), cfg)
    for way, tx, src, dst in (("baseline to follow-up", c.tx["b2f"], c.vol["baseline"].img, c.vol["followup"].img), ("follow-up to baseline", c.tx["f2b"], c.vol["followup"].img, c.vol["baseline"].img)):
        A = sitk.GetArrayViewFromImage(src)
        sp = np.array(dst.GetSpacing())
        for what, lo, hi in (("places in the patient", -300, 5000), ("places in bone", 300, 5000)):
            rng = np.random.default_rng(1)
            size = np.array(src.GetSize())
            P = rng.integers(0, size, (200000, 3))                                  # voxels anywhere in the scan, kept where the density is in range
            hu = A[P[:, 2], P[:, 1], P[:, 0]]
            P = P[(hu > lo) & (hu < hi)][:1500] + rng.uniform(-0.5, 0.5, (min(1500, int(((hu > lo) & (hu < hi)).sum())), 3))
            P = np.clip(P, 0, size - 1.0)
            exact = np.array([map_point(tx, src, dst, q) for q in P])
            inside = (exact[:, 2] >= 0) & (exact[:, 2] <= dst.GetSize()[2] - 1)
            P, exact = P[inside], exact[inside]
            for grid in SIZES:
                t0 = time.time(); pm = point_map(tx, src, dst, grid); dt = time.time() - t0
                got = np.array([look_up(pm, *q) for q in P])
                e = np.linalg.norm((got - exact) * sp, axis=1); dz = np.abs(got[:, 2] - exact[:, 2])
                print(f"{name} {way}, {len(P)} {what}: nodes every {grid:g} mm, {pm['n'][0]}x{pm['n'][1]}x{pm['n'][2]} ({pm['data'].nbytes // 1024} kB, {dt:.2f} s) | off by median {np.median(e):.2f} mm, 95% within {np.percentile(e, 95):.2f}, worst {e.max():.1f} mm | "
                      f"slices: 95% within {np.percentile(dz, 95):.2f}, more than one slice off in {(dz > 1).mean() * 100:.1f}%, worst {dz.max():.1f}", flush=True)
