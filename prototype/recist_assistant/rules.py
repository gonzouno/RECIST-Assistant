"""RECIST 1.1 rules for target lesions: measurability, target suggestion, sum of diameters, draft category.

The category is a proposal for the physician and covers confirmed target lesions only.
"""
from __future__ import annotations

from .i18n import M, put

NODE_TARGET_MM = 15.0  # node short axis at or above this is measurable
NODE_NORMAL_MM = 10.0  # node short axis below this is normal
NON_NODE_MIN_MM = 10.0  # with slices of 5 mm or thinner
MAX_TARGETS = 5
MAX_PER_ORGAN = 2
TOO_SMALL_MM = 5.0

# Paired organs and all lymph nodes count as one organ for the two-per-organ limit.
ORGAN_GROUPS = {
    "lung": "lung", "lungs": "lung", "kidney": "kidney", "adrenal": "adrenal", "suprarenal": "adrenal",
    "ovary": "ovary", "liver": "liver", "spleen": "spleen", "pancreas": "pancreas", "bone": "bone",
}


def organ_group(lesion: dict) -> str:
    if lesion.get("type") == "node":
        return "lymph nodes"
    organ = (lesion.get("organ") or "other").lower()
    for key, group in ORGAN_GROUPS.items():
        if key in organ:
            return group
    return organ


def min_measurable_mm(slice_thickness_mm: float | None) -> float:
    """10 mm for slices up to 5 mm; twice the slice thickness above that."""
    if slice_thickness_mm and slice_thickness_mm > 5.0:
        return 2.0 * slice_thickness_mm
    return NON_NODE_MIN_MM


AXES = ("long", "short")


def recist_axis(lesion: dict) -> str:
    """Which diameter RECIST uses for this lesion: the short axis for nodes, the longest diameter otherwise."""
    return "short" if lesion.get("type") == "node" else "long"


def part_axis(part: dict, axis: str) -> dict | None:
    """One diameter of one part of a lesion: {"mm", "p0", "p1", "slice", "by_hand"}, or None if it was not measured.

    A diameter drawn by the physician (part["hand"][axis]) takes the place of the one measured on the outline.
    """
    h = (part.get("hand") or {}).get(axis)
    if h:
        return {"mm": h["mm"], "p0": h["p0"], "p1": h["p1"], "slice": h["slice"], "by_hand": True}
    if part.get(axis + "_mm") is None:
        return None
    return {"mm": part[axis + "_mm"], "p0": part.get(axis + "_p0"), "p1": part.get(axis + "_p1"), "slice": part.get("slice"), "by_hand": False}


def recist_diameter(lesion: dict, m: dict | None) -> float | None:
    """The diameter RECIST sums for this lesion: short axis for nodes, longest diameter otherwise.

    None when that diameter was not measured, e.g. a node for which the physician drew only the longest diameter.
    """
    if m is None:
        return None
    if m.get("status") == "gone":
        return 0.0
    if m.get("status") == "too_small":
        return TOO_SMALL_MM
    return m.get(recist_axis(lesion) + "_mm")


def measurability(lesion: dict, m: dict, slice_thickness_mm: float | None = None) -> str:
    """'target-eligible', 'non-target node', 'normal node', 'too small' or 'not measured'."""
    d = recist_diameter(lesion, m)
    if d is None:
        return "not measured"
    if lesion.get("type") == "node":
        if d >= NODE_TARGET_MM:
            return "target-eligible"
        return "non-target node" if d >= NODE_NORMAL_MM else "normal node"
    return "target-eligible" if d >= min_measurable_mm(slice_thickness_mm) else "too small"


def suggest_targets(lesions: list[dict], slice_thickness_mm: float | None = None) -> list[str]:
    """Largest measurable baseline lesions, at most five in total and two per organ group."""
    cands = []
    for les in lesions:
        m = les.get("baseline")
        if m is None or measurability(les, m, slice_thickness_mm) != "target-eligible":
            continue
        if len(m.get("labels", [])) > 1:  # several baseline lesions grouped by a merge are not one target
            continue
        cands.append((recist_diameter(les, m), les["id"], organ_group(les)))
    cands.sort(reverse=True)
    chosen, per_organ = [], {}
    for d, lid, grp in cands:
        if len(chosen) >= MAX_TARGETS:
            break
        if per_organ.get(grp, 0) >= MAX_PER_ORGAN:
            continue
        chosen.append(lid)
        per_organ[grp] = per_organ.get(grp, 0) + 1
    return chosen


def _why(out: dict, reason) -> dict:
    """The result with its reason: in English ("reason") and by key ("reason_m"), so the page can say it in its own language."""
    put(out, "reason", reason)
    return out


def draft_category(targets: list[dict], nadir_sum: float | None = None) -> dict:
    """Draft target-lesion response from confirmed targets.

    Each target: {"type", "baseline": measurement, "followup": measurement or None}. A follow-up measurement
    may carry status "gone" (0 mm) or "too_small" (5 mm). Order of evaluation: NE (unless the measured
    targets already meet PD), CR, PD, PR, SD.
    """
    if not targets:
        return _why({"category": None}, M("reason.none"))
    base = [recist_diameter(t, t["baseline"]) for t in targets]
    cur = [recist_diameter(t, t.get("followup")) for t in targets]
    if any(b is None for b in base):
        return _why({"category": "NE"}, M("reason.no_baseline"))
    base_sum = float(sum(base))
    nadir = base_sum if nadir_sum is None else min(base_sum, float(nadir_sum))
    measured = [c for c in cur if c is not None]
    cur_sum = float(sum(measured))
    missing = sum(1 for c in cur if c is None)
    out = {"baseline_sum_mm": round(base_sum, 1), "followup_sum_mm": round(cur_sum, 1), "nadir_sum_mm": round(nadir, 1),
           "change_vs_baseline_pct": round(100 * (cur_sum - base_sum) / base_sum, 1) if base_sum else None,
           "change_vs_nadir_pct": round(100 * (cur_sum - nadir) / nadir, 1) if nadir else None,
           "n_targets": len(targets), "n_unmeasured": missing}
    is_pd = nadir > 0 and cur_sum >= 1.2 * nadir and (cur_sum - nadir) >= 5.0
    if missing:
        if is_pd:
            return _why(dict(out, category="PD"), M("reason.pd_partial", n=missing))
        return _why(dict(out, category="NE"), M("reason.ne", n=missing))
    non_node_gone = all(c == 0 for t, c in zip(targets, cur) if t.get("type") != "node")
    nodes_normal = all(c < NODE_NORMAL_MM for t, c in zip(targets, cur) if t.get("type") == "node")
    if non_node_gone and nodes_normal:
        return _why(dict(out, category="CR"), M("reason.cr"))
    if is_pd:
        return _why(dict(out, category="PD"), M("reason.pd"))
    if cur_sum <= 0.7 * base_sum:
        return _why(dict(out, category="PR"), M("reason.pr"))
    return _why(dict(out, category="SD"), M("reason.sd"))
