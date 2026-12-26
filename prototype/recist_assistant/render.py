"""Slice pictures for the review page and the report: grey image, lesion outlines, subtraction colours."""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

WINDOWS = {"soft": (40, 400), "lung": (-600, 1500), "liver": (90, 220), "bone": (400, 1800)}
COLORS = {"target": (255, 214, 10), "other": (0, 200, 255), "new": (255, 70, 70), "check": (255, 140, 0), "selected": (60, 255, 150)}


def gray(sl: np.ndarray, window: str) -> np.ndarray:
    c, w = WINDOWS.get(window, WINDOWS["soft"])
    g = np.clip((sl - (c - w / 2)) / w, 0, 1) * 255
    return g.astype(np.uint8)


def label_roles(data: dict, scan: str) -> dict[int, tuple[str, str]]:
    """{label value: (lesion id, role)} for one scan."""
    out = {}
    for les in data["lesions"]:
        side = les.get(scan)
        if not side:
            continue
        role = "target" if les.get("target") else "new" if les["match"] == "new" else "check" if side.get("status") == "proposed" else "other"
        for v in side["labels"]:
            out[int(v)] = (les["id"], role)
    return out


def slice_rgb(case, scan: str, z: int, window: str = "soft", overlay: bool = True, selected: str | None = None, sub_threshold: float = 60.0) -> np.ndarray:
    """One axial slice as an RGB array (rows = y, columns = x). scan: baseline, followup or subtraction."""
    src = "baseline" if scan == "subtraction" else scan
    z = int(np.clip(z, 0, case.vol[src].shape[2] - 1))
    g = gray(case.vol[src].arr[:, :, z].T, window)
    rgb = np.stack([g, g, g], axis=-1).astype(np.float32)
    if scan == "subtraction":
        d = case.subtraction[:, :, z].T.astype(np.float32)
        a = np.clip((np.abs(d) - sub_threshold) / 250.0, 0, 0.85)[..., None]
        col = np.where((d > 0)[..., None], np.array([255, 60, 40], np.float32), np.array([40, 120, 255], np.float32))
        rgb = rgb * (1 - a) + col * a
    if overlay:
        lab = case.lab[src][:, :, z].T
        if lab.any():
            roles = label_roles(case.data, src)
            edge = lab * (ndimage.grey_erosion(lab, size=3) != lab) | lab * (ndimage.grey_dilation(lab, size=3) != lab)
            for v in np.unique(edge):
                if v == 0:
                    continue
                lid, role = roles.get(int(v), ("", "other"))
                rgb[edge == v] = COLORS["selected"] if (selected and lid == selected) else COLORS[role]
    return rgb.astype(np.uint8)


def lesion_crop(case, scan: str, part: dict, window: str, size_mm: float = 110.0, px: int = 330, axis: str = "long") -> Image.Image:
    """A square picture around one lesion on its measurement slice, with outline and the two diameters drawn.

    axis: the diameter that counts for this lesion; the picture shows the slice that one was measured on. A
    diameter drawn by the physician is shown instead of the tool's, with small bars across its ends.
    """
    from .rules import part_axis
    vol = case.vol[scan]
    lines = {a: part_axis(part, a) for a in ("long", "short")}
    z = int((lines.get(axis) or {}).get("slice", part["slice"]))
    rgb = slice_rgb(case, scan, z, window)
    cx = 0.5 * (part["bbox_min"][0] + part["bbox_max"][0])
    cy = 0.5 * (part["bbox_min"][1] + part["bbox_max"][1])
    extent_mm = max((part["bbox_max"][0] - part["bbox_min"][0] + 1) * vol.spacing[0], (part["bbox_max"][1] - part["bbox_min"][1] + 1) * vol.spacing[1])
    half = 0.5 * max(size_mm, 1.6 * extent_mm) / vol.spacing[0]
    x0, y0 = int(round(cx - half)), int(round(cy - half))
    n = int(round(2 * half))
    canvas = np.zeros((n, n, 3), np.uint8)
    xs, ys = max(0, x0), max(0, y0)
    xe, ye = min(rgb.shape[1], x0 + n), min(rgb.shape[0], y0 + n)
    if xe > xs and ye > ys:
        canvas[ys - y0:ye - y0, xs - x0:xe - x0] = rgb[ys:ye, xs:xe]
    img = Image.fromarray(canvas).resize((px, px), Image.BILINEAR)
    k = px / n
    draw = ImageDraw.Draw(img)
    for name, col in (("long", (255, 60, 200)), ("short", (120, 255, 120))):
        ln = lines[name]
        if not ln or not ln["p0"] or not ln["p1"] or int(ln["slice"]) != z:
            continue
        a, b = [((q[0] - x0 + 0.5) * k, (q[1] - y0 + 0.5) * k) for q in (ln["p0"], ln["p1"])]
        draw.line([a, b], fill=col, width=2)
        if ln["by_hand"]:
            n_ = np.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
            ux, uy = -(b[1] - a[1]) / n_ * 5, (b[0] - a[0]) / n_ * 5
            for q in (a, b):
                draw.line([(q[0] - ux, q[1] - uy), (q[0] + ux, q[1] + uy)], fill=col, width=2)
    return img
