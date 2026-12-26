"""One case from two scans to a draft, in stages: load a scan, align the pair, find and match lesions.

Each stage can be run on its own, so the review page can load one scan per panel and show what is known so
far. Everything a case produces is stored in its folder; case.json is the single record that the review page
and the report read. All results are drafts until a physician confirms the targets.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import shutil
import threading
import time

import numpy as np
import SimpleITK as sitk
from scipy import ndimage

from . import rules
from .i18n import J, M, W, _msg, back, m_of, put
from .io import Volume, load_labels, load_volume, save_array
from .lesions import instances, match, overlaps
from .measure import measure_labels
from .models import MODEL_INFO, SegVolClient, load_config, run_totalsegmentator
from .register import WORK_SPACING_MM, _resample_iso, _euler as euler_from, map_point, pairing_info, placement_hint, register, register_once, skeleton_views, slice_map, warp_to_baseline

SCHEMA = "recist-assistant-prototype/0.2"
SCANS = ("baseline", "followup")
TASKS = {"abdomen": ["liver_lesions"], "thorax": ["lung_nodules"], "both": ["liver_lesions", "lung_nodules"]}
TASK_ORGAN = {"liver_lesions": "liver", "lung_nodules": "lung"}
PROPAGATE_MIN_MM = 10.0
PROPAGATE_MAX = 30
UNMEASURED = ("not_found", "proposed")  # follow-up states that do not count as a measurement
PHYSICIAN = "physician"  # value of a lesion's "pairing" when a physician decided which outlines belong together
BY_HAND = "measured by hand"  # where a time point comes from when it has no outline, only diameters drawn by the physician
MIN_LINE_MM = 2.0  # a hand-drawn line shorter than this is a slip of the mouse, not a diameter ("gone" and "too small" have their own buttons)
# The verdict on an alignment is taken from the share of bone that has bone of the other scan within 3 mm
# (register._bone_near). Limits chosen on training pairs only: the 19 pairs aligned by the tool scored 0.79 to 0.99,
# the same alignments moved by 15 mm at most 0.72 and by 20 mm at most 0.66 (checks/out/score_tolerant_train.csv); of
# 155 simulated alignments with outlined targets, those with every target within 10 mm scored 0.75 or more in 83 of
# 84, and those with a target 20 mm or more off at most 0.63 (checks/out/align_snap_train_near.csv, align_drag_train_near.csv).
# The plain bone overlap used before (limits 0.50 and 0.40) called correctly aligned chest scans "uncertain".
ALIGN_GOOD, ALIGN_POOR = 0.74, 0.65
ORGANS_APART_MM = 10.0   # from this distance between pairing slices by soft tissue and by bones, the comparison panel and the Alignment tab say so (2 of 16 training pairs)
SECOND_TRY_BELOW = 0.50  # plain bone overlap below which the tool tries once more by itself (as before the verdict changed)
DISCLAIMER = ("Draft produced by software for a physician to review. Not a diagnosis. Measurements, matches, the "
              "response category and new-lesion candidates must be checked and confirmed by a physician.")


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def pairing(tx, baseline, followup) -> dict:
    """Slice pairing by the bones and how far the soft tissue is from it (register.pairing_info), with the distance from which the page mentions it."""
    return {**pairing_info(tx, baseline, followup), "note_from_mm": ORGANS_APART_MM}


def align_verdict(score: float | None) -> str:
    """The verdict for a share of matched bone (register._bone_near)."""
    if score is None:
        return "unknown"
    return "looks right" if score >= ALIGN_GOOD else "uncertain" if score >= ALIGN_POOR else "probably wrong"


# ---------------------------------------------------------------- case state

def new_case(case_dir: str, label: str = "", preset: bool = False) -> dict:
    """Create an empty case folder."""
    os.makedirs(case_dir, exist_ok=True)
    data = {"schema": SCHEMA, "case_id": os.path.basename(os.path.normpath(case_dir)), "created": now(), "status": "draft", "stage": "empty",
            "disclaimer": DISCLAIMER, "region": None, "meta": {"label": label, "preset": bool(preset)},
            "scans": {"baseline": None, "followup": None}, "registration": None, "registration_auto": None,
            "align_hints": [], "align_options": {"deformable": True}, "slice_map": None, "slice_map_back": None, "pairing": None,
            "compatibility": [], "lesions": [], "targets": {"suggested": [], "selected": [], "problems": [], "confirmed": False, "confirmed_by": None, "confirmed_at": None},
            "nadir_sum_mm": None, "models": [], "proposal_source": None, "timings_s": {}, "events": [], "subtraction": None,
            "response_preview": {"category": None, "reason": "no confirmed target lesions"}, "response": None, "new_lesion_candidates": [], "counts": {}}
    recompute(data)
    json.dump(data, open(os.path.join(case_dir, "case.json"), "w"), indent=1)
    return data


class Case:
    """A case folder with whatever it holds so far loaded into memory."""

    def __init__(self, case_dir: str, cfg: dict | None = None):
        self.dir = case_dir
        self.cfg = cfg or load_config()
        self.lock = threading.RLock()
        self.vol: dict[str, Volume] = {}
        self.lab: dict[str, np.ndarray] = {}
        self.tx: dict[str, sitk.Transform] = {}
        self._stamp: dict[str, str] = {}
        self._sub = None
        self._change = None
        self.version = 0  # grows whenever outlines or the alignment change
        self.refresh()

    def path(self, name: str) -> str:
        return os.path.join(self.dir, name)

    def refresh(self, alignment: bool = True):
        """Read the case folder again, keeping scans that have not changed. alignment=False: the alignment files
        are known to be the same as before, so they are not read again."""
        with self.lock:
            self.data = json.load(open(self.path("case.json")))
            d = self.data
            d["case_id"] = os.path.basename(os.path.normpath(self.dir))  # the folder name is the case's name
            d.setdefault("stage", "lesions" if d.get("registration") else "empty")  # cases written before stages existed
            d.setdefault("align_hints", [])
            d.setdefault("align_options", {"deformable": True})
            d.setdefault("registration_auto", None)
            d.setdefault("meta", {}).setdefault("preset", False)
            d["compatibility"] = compatibility(d)  # worked out from what the file holds, in today's words; the file is written only when the case changes
            old = d.get("response_preview")
            if old and old.get("reason"):  # the same for the sentence under the draft category, and only when nothing but the words would change
                new, bare = _preview(d), lambda r: {k: v for k, v in r.items() if k not in ("reason", "reason_m")}
                if bare(new) == bare(old):
                    for r in (old, d.get("response")):
                        if r and r.get("category") == new.get("category"):
                            r.update(reason=new["reason"], reason_m=new.get("reason_m"))
            if d.get("targets") is not None and "problems_m" not in d["targets"] and d.get("lesions"):  # a case stored before the sentences had keys
                d["targets"]["problems"], d["targets"]["problems_m"] = _target_problems([l for l in d["lesions"] if l.get("target")])
            for l in d.get("lesions") or []:
                if l.get("match_how") and not l.get("match_how_m"):
                    l["match_how_m"] = back(l["match_how"], "how.")
            for k in ("hint_policy", "second_try", "deformable_dropped"):
                reg = d.get("registration") or {}
                if reg.get(k) and not reg.get(k + "_m"):
                    reg[k + "_m"] = back(reg[k], "reg.")
            for k in SCANS:
                info = d["scans"].get(k)
                if not info:
                    self.vol.pop(k, None)
                    self.lab.pop(k, None)
                    continue
                stamp = info.get("loaded_at", "")
                if k not in self.vol or self._stamp.get(k) != stamp:
                    self.vol[k] = load_volume(self.path(f"{k}.nii.gz"))
                    self._stamp[k] = stamp
                lp = self.path(f"{k}_lesions.nii.gz")
                self.lab[k] = load_labels(lp, self.vol[k]).astype(np.int16) if os.path.exists(lp) else np.zeros(self.vol[k].shape, np.int16)
            if alignment or not self.tx:
                self.tx = {}
                if d.get("registration") and os.path.exists(self.path("reg_b2f.h5")):
                    self.tx = {"b2f": sitk.ReadTransform(self.path("reg_b2f.h5")), "f2b": sitk.ReadTransform(self.path("reg_f2b.h5"))}
                self._sub = None
            self.touch()

    def touch(self):
        self.version += 1
        self._change = None

    @property
    def subtraction(self) -> np.ndarray | None:
        """Aligned follow-up minus baseline, HU, on the baseline grid (x, y, z); None before alignment."""
        if self._sub is None and os.path.exists(self.path("subtraction.nii.gz")) and "baseline" in self.vol:
            self._sub = load_labels(self.path("subtraction.nii.gz"), self.vol["baseline"]).astype(np.int16)
        return self._sub

    def save(self):
        self.data["updated"] = now()
        tmp = self.path("case.json.tmp")
        json.dump(self.data, open(tmp, "w"), indent=1)
        os.replace(tmp, self.path("case.json"))

    def save_labels(self, which: str):
        save_array(self.lab[which], self.vol[which], self.path(f"{which}_lesions.nii.gz"), dtype=np.int16)
        self.touch()

    def lesion(self, lid: str) -> dict:
        return next(l for l in self.data["lesions"] if l["id"] == lid)


# ---------------------------------------------------------------- helpers

def _totals(side: dict) -> dict:
    """Totals of one time point over its parts (several parts after a split, or before a merge).

    A diameter drawn by the physician counts instead of the one measured on the outline. A total is None when a
    part lacks that diameter: a lesion that exists only as one hand-drawn line has no second diameter and no volume.
    """
    parts = side["parts"]

    def total(axis, own=False):
        vals = [p.get(axis + "_mm") if own else (rules.part_axis(p, axis) or {}).get("mm") for p in parts]
        return None if any(v is None for v in vals) else round(sum(vals), 2)

    vols = [p.get("volume_mm3") for p in parts]
    side.update(long_mm=total("long"), short_mm=total("short"), volume_mm3=None if any(v is None for v in vols) else round(sum(vols), 1))
    hand = sorted({a for p in parts for a in (p.get("hand") or {})})
    if hand:  # which diameters are the physician's, and what the outline alone gives
        side.update(by_hand=hand, tool_mm={a: total(a, own=True) for a in rules.AXES})
    else:
        side.pop("by_hand", None), side.pop("tool_mm", None)
    return side


def _side(parts: list[dict], labels: list[int], source: str, status: str = "measured") -> dict:
    """One time point of a lesion."""
    return _totals({"labels": [int(v) for v in labels], "status": status, "from": source, "long_mm": 0, "short_mm": 0, "volume_mm3": 0, "parts": parts})


def _thickness(vol: Volume) -> tuple[float, str]:
    for key in ("SliceThickness", "slice_thickness"):
        if vol.meta.get(key):
            return float(vol.meta[key]), "from the file's metadata"
    return float(vol.spacing[2]), "not in the file; slice spacing used instead"


def scan_info(vol: Volume) -> dict:
    thick, how = _thickness(vol)
    ext = [round(float(n * s), 1) for n, s in zip(vol.shape, vol.spacing)]
    keep = {k: v for k, v in vol.meta.items() if k not in ("load_findings", "files")}
    return {"source": vol.source, "format": vol.kind, "size": list(vol.shape), "spacing_mm": [round(float(s), 4) for s in vol.spacing],
            "extent_mm": ext, "slice_thickness_mm": thick, "slice_thickness_source": how, "meta": keep,
            "load_findings": vol.meta.get("load_findings", []), "loaded_at": now()}


def compatibility(data: dict) -> list[dict]:
    """Checks that decide whether the two scans can be compared. Each finding: "item", "level", "text" (what was
    found, short), and where there is something to say "why" (what it means for the read, or what to do) and
    "see": "alignment" (the Alignment tab shows it). Levels: "ok", "note", "warning", and "unchecked" for something
    the tool does not check at all: that is not a finding about this pair, so it is not counted as a note.

    Works from what the case holds so far: the scan-against-scan checks need both scans, the rest needs the alignment.
    """
    b, f = data["scans"].get("baseline"), data["scans"].get("followup")
    out = []

    def add(item, level, text, why=None, see=None):
        # "item", "text" and "why" are English; next to each goes its key and values ("item_m" and so on) so the page can say it in its own language
        name = M("compat.item." + item)
        row = {"item": str(name), "item_m": name.m, "level": level, "text": str(text)}
        if m_of(text):
            row["text_m"] = m_of(text)
        if why:
            put(row, "why", why)
        if see:
            row["see"] = see
        out.append(row)

    if not (b and f):
        have = "baseline" if b else "followup" if f else None
        add("scans", "note", M("compat.scans.only." + have) if have else M("compat.scans.none"), M("compat.scans.load_second") if have else None)
        return out
    tb, tf = b["slice_thickness_mm"], f["slice_thickness_mm"]
    lvl, why = "ok", []
    if max(tb, tf) / min(tb, tf) > 1.5 or abs(tb - tf) > 1.0:
        lvl = "warning"; why.append(M("compat.thick.differs"))
    if max(tb, tf) > 5.0:
        lvl = "warning"; why.append(M("compat.thick.above5", mm=f"{rules.min_measurable_mm(max(tb, tf)):g}"))
    if "not in the file" in b["slice_thickness_source"] or "not in the file" in f["slice_thickness_source"]:
        lvl = "note" if lvl == "ok" else lvl; why.append(M("compat.thick.not_in_file"))
    add("thickness", lvl, M("compat.pair_mm", b=f"{tb:g}", f=f"{tf:g}"), J(why))
    pb, pf = b["spacing_mm"][0], f["spacing_mm"][0]
    apart = abs(pb - pf) / min(pb, pf) > 0.2
    add("pixel", "note" if apart else "ok", M("compat.pair_mm", b=f"{pb:.3f}", f=f"{pf:.3f}"), M("compat.pixel.apart") if apart else None)
    eb, ef = b["extent_mm"], f["extent_mm"]
    apart = abs(eb[0] - ef[0]) / min(eb[0], ef[0]) > 0.2
    add("fov", "note" if apart else "ok", M("compat.pair_mm", b=f"{eb[0]:.0f} x {eb[1]:.0f} x {eb[2]:.0f}", f=f"{ef[0]:.0f} x {ef[1]:.0f} x {ef[2]:.0f}"), M("compat.fov.apart") if apart else None)
    db, df = b["meta"].get("StudyDate"), f["meta"].get("StudyDate")
    if db and df:
        add("dates", "ok" if db < df else "warning", M("compat.pair", b=db, f=df), None if db < df else M("compat.dates.order"))
    for key, label in (("KVP", "kvp"), ("ConvolutionKernel", "kernel"), ("ContrastBolusAgent", "contrast_agent")):
        vb, vf = b["meta"].get(key), f["meta"].get(key)
        if vb or vf:
            add(label, "ok" if vb == vf else "note", M("compat.pair", b=vb or M("compat.not_recorded"), f=vf or M("compat.not_recorded")), None if vb == vf else M("compat.recorded_differently"))
    add("phase", "unchecked", M("compat.phase.unchecked"), M("compat.phase.by_eye"))   # planned: aorta, portal vein and liver density
    reg = data.get("registration")
    if not reg:
        add("alignment", "note", M("compat.align.not_yet"))
        return out
    cov = reg.get("coverage")
    if cov is not None:
        add("range", "ok" if cov >= 0.9 else ("note" if cov >= 0.7 else "warning"), M("compat.range.text", pct=f"{100 * cov:.0f}"), None if cov >= 0.9 else M("compat.range.why"))
    score, verdict = reg.get("bone_overlap"), reg.get("verdict", "unknown")
    how = M("compat.how.deformable") if reg.get("deformable") else M("compat.how.rigid")
    words = W("align", verdict)   # the words the Alignment tab uses
    said = lambda field: _msg(reg[field + "_m"]) if reg.get(field + "_m") else reg[field]   # a sentence the alignment wrote: by key if it has one
    parts = [M("compat.align.near", words=words, how=how, pct=f"{100 * near:.0f}") if (near := reg.get("bone_near")) is not None
             else M("compat.align.overlap", words=words, how=how, score=f"{score:.2f}") if score is not None else M("compat.align.no_score", how=how)]
    if reg.get("placed"):
        turned = M("compat.align.turned_part", deg=f"{reg['turned_deg']:.0f}") if (reg.get("turned_deg") or 0) >= 1 else ""
        adjusted = (reg.get("shifted_mm") or 0) >= 0.5 or turned
        soft = M("compat.align.soft_part", mm=f"{reg['soft_moved_mm']:.0f}") if (reg.get("soft_moved_mm") or 0) >= 1 else ""
        parts.append(M("compat.align.placed_shifted", mm=f"{reg.get('shifted_mm') or 0:.0f}", soft=soft, turned=turned) if adjusted else M("compat.align.placed_exact"))
        if reg.get("suggestion"):
            parts.append(M("compat.align.would_shift", mm=f"{reg['suggestion']['moved_mm']:.0f}"))
    elif reg.get("hints_used"):
        parts.append(M("compat.align.hints", n=reg["hints_used"], policy=said("hint_policy") if reg.get("hint_policy") else "", mm=f"{max(reg.get('hint_residual_mm') or [0]):.0f}"))
    if reg.get("second_try"):
        parts.append(said("second_try"))
    if reg.get("deformable_dropped"):
        parts.append(said("deformable_dropped"))
    if reg.get("deformable_error"):
        parts.append(M("compat.align.deform_failed", error=reg["deformable_error"]))
    txt = J(parts)
    auto = data.get("registration_auto")
    if reg.get("hints_used") and auto and score is not None and auto.get("bone_overlap", 0) > score + 0.05:
        txt = J([txt, M("compat.align.auto_better", score=f"{auto['bone_overlap']:.2f}")], "")
    level = {"looks right": "ok", "uncertain": "note", "probably wrong": "warning"}.get(verdict, "note")
    add("alignment", level, txt, {"note": M("compat.align.why_note"), "warning": M("compat.align.why_warning")}.get(level), None if level == "ok" else "alignment")
    pr = data.get("pairing")
    if pr and reg.get("deformable") and pr.get("apart_at") is not None:   # where the organs sit against the skeleton, compared with baseline
        mm = pr["apart_max_mm"]
        if abs(mm) >= ORGANS_APART_MM:
            add("organs", "note", M("compat.organs.higher" if mm > 0 else "compat.organs.lower", mm=f"{abs(mm):.0f}", z=pr["apart_at"] + 1), M("compat.organs.why"), "alignment")
        else:
            add("organs", "ok", M("compat.organs.ok", mm=f"{max(abs(mm), 1):.0f}"))
    return out


def _coverage(tx, b: Volume, f: Volume) -> float:
    nx, ny, nz = b.shape
    inside = 0
    for z in range(nz):
        q = map_point(tx, b.img, f.img, [nx / 2.0, ny / 2.0, z])
        inside += int(-0.5 <= q[2] <= f.shape[2] - 0.5)
    return inside / nz


def _write_transform(tx, path):
    if tx.GetTransformEnum() == sitk.sitkComposite:  # the file format wants one flat list of transforms
        tx = sitk.CompositeTransform(tx)
        tx.FlattenTransform()
    sitk.WriteTransform(tx, path)


def _labels_on_baseline(case: Case) -> np.ndarray:
    """Follow-up outlines carried onto the baseline grid by the alignment."""
    f = case.lab["followup"]
    img = sitk.GetImageFromArray(np.ascontiguousarray(f.transpose(2, 1, 0)))
    img.CopyInformation(case.vol["followup"].img)
    return sitk.GetArrayFromImage(warp_to_baseline(case.tx["b2f"], case.vol["baseline"].img, img, labels=True)).transpose(2, 1, 0)


def mask_change(case: Case) -> np.ndarray | None:
    """Lesion outlines compared on the baseline grid: 1 baseline only, 2 both, 3 follow-up only. Cached until outlines change."""
    with case.lock:
        if not case.tx or "baseline" not in case.lab or "followup" not in case.lab:
            return None
        if case._change is None:
            bm, fm = case.lab["baseline"] > 0, _labels_on_baseline(case) > 0
            change = np.zeros(case.vol["baseline"].shape, np.uint8)
            change[bm & ~fm], change[bm & fm], change[~bm & fm] = 1, 2, 3
            case._change = change
        return case._change


def _subtraction_summary(case: Case, save: bool = True) -> dict | None:
    """Volumes of the lesion-outline comparison. None when the scans are not aligned."""
    change = mask_change(case)
    if change is None:
        return None
    vox = float(np.prod(case.vol["baseline"].spacing))
    if save:
        save_array(change, case.vol["baseline"], case.path("mask_change.nii.gz"), dtype=np.uint8)
    return {"image": "subtraction.nii.gz (aligned follow-up minus baseline, HU, on the baseline grid)",
            "mask": "mask_change.nii.gz (1 baseline only, 2 both, 3 follow-up only)",
            "baseline_only_mm3": round(float((change == 1).sum()) * vox, 1), "both_mm3": round(float((change == 2).sum()) * vox, 1),
            "followup_only_mm3": round(float((change == 3).sum()) * vox, 1)}


# ---------------------------------------------------------------- derived fields and the draft category

def _preview(data: dict) -> dict:
    """The draft category from the lesions ticked as targets, as the case stands."""
    chosen = [l for l in data["lesions"] if l.get("target")]
    return rules.draft_category([{"type": l["type"], "baseline": l["baseline"],
                                  "followup": l["followup"] if (l.get("followup") and l["followup"].get("status") not in UNMEASURED) else None} for l in chosen],
                                nadir_sum=data.get("nadir_sum_mm"))


def _target_problems(chosen: list[dict]) -> tuple[list, list]:
    """What is wrong with the choice of targets: the sentences in English, and each by key for the page's language."""
    counts = {}
    for l in chosen:
        g = l.get("organ_group") or rules.organ_group(l)
        counts[g] = counts.get(g, 0) + 1
    problems = []
    if len(chosen) > rules.MAX_TARGETS:
        problems.append(M("problem.too_many", n=len(chosen), max=rules.MAX_TARGETS))
    problems += [M("problem.per_organ", n=n, organ=W("organ", g), max=rules.MAX_PER_ORGAN) for g, n in counts.items() if n > rules.MAX_PER_ORGAN]
    problems += [M("problem.not_measurable", id=l["id"], why=W("elig", l.get("eligibility") or "not measured")) for l in chosen if l.get("eligibility") != "target-eligible"]
    return [str(x) for x in problems], [x.m for x in problems]


def recompute(data: dict):
    """Refresh everything derived from the lesion list: diameters, change, eligibility, suggestions, category."""
    scans = [s for s in (data["scans"].get(k) for k in SCANS) if s]
    thick = max([s["slice_thickness_mm"] for s in scans], default=None)
    for les in data["lesions"]:
        b, f = les.get("baseline"), les.get("followup")
        les["organ_group"] = rules.organ_group(les)
        for k, side in (("baseline", b), ("followup", f)):  # is the diameter that counts the physician's own line
            hand = bool(side and side.get("status") == "measured" and rules.recist_axis(les) in side.get("by_hand", []))
            les[k + "_by_hand"] = hand
            les[k + "_tool_mm"] = side["tool_mm"].get(rules.recist_axis(les)) if hand else None
        les["baseline_mm"] = rules.recist_diameter(les, b)
        les["followup_mm"] = rules.recist_diameter(les, f) if f and f.get("status") not in UNMEASURED else None
        les["followup_proposed_mm"] = rules.recist_diameter(les, dict(f, status="measured")) if f and f.get("status") == "proposed" else None
        les["eligibility"] = rules.measurability(les, b, thick) if b else None
        if les["baseline_mm"] and les["followup_mm"] is not None:
            les["change_pct"] = round(100 * (les["followup_mm"] - les["baseline_mm"]) / les["baseline_mm"], 1)
        else:
            les["change_pct"] = None
        if b and f:
            vb, vf = b.get("volume_mm3"), f.get("volume_mm3")
            les["volume_change_pct"] = round(100 * (vf - vb) / vb, 1) if vb and f.get("status") == "measured" else None
        else:
            les["volume_change_pct"] = None
    tg = data["targets"]
    if not tg.get("confirmed"):
        tg["suggested"] = rules.suggest_targets(data["lesions"], thick)
        for les in data["lesions"]:
            if not les.get("target_edited"):
                les["target"] = les["id"] in tg["suggested"]

    chosen = [l for l in data["lesions"] if l.get("target")]
    tg["selected"] = [l["id"] for l in chosen]
    tg["problems"], tg["problems_m"] = _target_problems(chosen)
    preview = _preview(data)
    data["response_preview"] = preview
    data["response"] = dict(preview, confirmed_by=tg.get("confirmed_by"), confirmed_at=tg.get("confirmed_at")) if tg.get("confirmed") else None
    data["new_lesion_candidates"] = [l["id"] for l in data["lesions"] if l["match"] == "new" and not l.get("dismissed")]
    data["counts"] = {k: sum(1 for l in data["lesions"] if l["match"] == k) for k in ("matched", "split", "merged", "complex", "check", "not found", "new")}
    data["compatibility"] = compatibility(data)


def _reopen(data: dict):
    """Anything that changes the evidence withdraws an earlier confirmation."""
    if data["targets"].get("confirmed"):
        data["targets"].update(confirmed=False, confirmed_by=None, confirmed_at=None)


# ---------------------------------------------------------------- stage 1: a scan

def step_scan(case: Case, which: str, source: str, meta: dict | None = None, log=print):
    """Load one scan (NIfTI file, DICOM folder or DICOM zip) into a panel. Results that depended on the old scan are discarded."""
    t0 = time.time()
    log(M("job.reading." + which))
    scratch = case.path(f"scratch_{which}")
    vol = load_volume(source, scratch=scratch, meta=meta)
    img16 = sitk.Cast(sitk.Round(sitk.Clamp(vol.img, sitk.sitkFloat32, -32768, 32767)), sitk.sitkInt16)
    with case.lock:
        sitk.WriteImage(img16, case.path(f"{which}.nii.gz"))
        shutil.rmtree(scratch, ignore_errors=True)
        for name in ("reg_b2f.h5", "reg_f2b.h5", "subtraction.nii.gz", "mask_change.nii.gz", "baseline_lesions.nii.gz", "followup_lesions.nii.gz", "report.pdf"):
            if os.path.exists(case.path(name)):
                os.remove(case.path(name))
        vol.img = sitk.Cast(img16, sitk.sitkFloat32)
        d = case.data
        d["scans"][which] = scan_info(vol)
        d.update(registration=None, registration_auto=None, align_hints=[], slice_map=None, slice_map_back=None, pairing=None, lesions=[], models=[],
                 proposal_source=None, subtraction=None, stage="scans")
        d["targets"].update(suggested=[], selected=[], problems=[], confirmed=False, confirmed_by=None, confirmed_at=None)
        d["timings_s"][f"load_{which}"] = round(time.time() - t0, 1)
        d["events"].append({"at": now(), "what": f"{which} scan loaded from {os.path.basename(str(source).rstrip('/'))}"})
        case.vol[which] = vol
        case._stamp[which] = d["scans"][which]["loaded_at"]
        case.lab = {k: np.zeros(case.vol[k].shape, np.int16) for k in case.vol}
        case.tx, case._sub = {}, None
        case.touch()
        recompute(d)
        case.save()
    log(M("job.loaded." + which, shape=" x ".join(str(n) for n in vol.shape), mm=" x ".join(f"{v:.2f}" for v in vol.spacing)))


# ---------------------------------------------------------------- stage 2: alignment

BONES_MODEL = "totalsegmentator:total"
BONES_MIN_VOXELS = 500   # fewer named-bone voxels than this on the 3 mm grid (13 ml) is no skeleton to align


def _scan_mark(vol: Volume) -> str:
    """A short fingerprint of a scan's grid and content: tells whether a file made from a scan still belongs to the scan in the panel."""
    h = hashlib.sha1(np.ascontiguousarray(sitk.GetArrayViewFromImage(vol.img)[::4, ::8, ::8]).tobytes())
    h.update(repr((vol.img.GetSize(), vol.img.GetSpacing(), vol.img.GetOrigin(), vol.img.GetDirection())).encode())
    return h.hexdigest()[:16]


class _Bones:
    """The bones a published model names in each scan, as masks on the 3 mm working grid, for the alignment (register._bone_layer).

    Naming starts in the background when this is made, one worker per scan, and the alignment asks for the result when it gets
    that far. A mask is kept in the case folder (bones_<scan>.nii.gz, with the scan's fingerprint beside it) and made again only when
    the scan in that panel is another one. If a worker fails, or finds next to no bone, the answer is None and the alignment uses
    its older rule for bone. "name_bones": false in the configuration switches this off.
    """

    def __init__(self, case: Case, log):
        self.case, self.log, self.out, self.made_s, self.threads = case, log, {}, 0.0, []
        if case.cfg.get("name_bones", True) and case.cfg.get("ts_python"):
            for k in SCANS:
                th = threading.Thread(target=self._one, args=(k,), daemon=True)
                th.start()
                self.threads.append(th)

    def _one(self, k: str):
        c = self.case
        mask, note, src = c.path(f"bones_{k}.nii.gz"), c.path(f"bones_{k}.json"), c.path(f"bones_{k}_in.nii.gz")
        try:
            mark = _scan_mark(c.vol[k])
            if not (os.path.exists(mask) and os.path.exists(note) and json.load(open(note)).get("scan") == mark):
                sitk.WriteImage(sitk.Cast(sitk.Clamp(_resample_iso(c.vol[k].img, WORK_SPACING_MM), sitk.sitkFloat32, -1024.0, 3000.0), sitk.sitkInt16), src)
                info = run_totalsegmentator(c.cfg, src, "bones", mask, self.log)
                json.dump({"scan": mark, "model": BONES_MODEL, "voxels": info["voxels"], "seconds": info["seconds"], "made": now()}, open(note, "w"))
                self.made_s = max(self.made_s, float(info["seconds"]))
            if json.load(open(note)).get("voxels", 0) >= BONES_MIN_VOXELS:
                self.out[k] = sitk.ReadImage(mask, sitk.sitkUInt8)
            else:
                self.log(M("job.bones_few." + k))
        except Exception as e:   # the alignment must not fail because of this
            self.log(M("job.bones_failed." + k, error=str(e).splitlines()[-1][:160]))
        finally:
            if os.path.exists(src):
                os.remove(src)

    def __call__(self):
        for th in self.threads:
            th.join()
        return (self.out["baseline"], self.out["followup"]) if all(k in self.out for k in SCANS) else None

    def turned(self):
        m = self()
        return (m[1], m[0]) if m else None

def step_align(case: Case, log=print, client: SegVolClient | None = None):
    """Align the pair using the case's hints and options, rebuild the image subtraction, and regroup lesions if there are any."""
    if not all(k in case.vol for k in SCANS):
        raise ValueError(M("err.need_both"))
    sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(int(case.cfg.get("threads", 8)))
    t0 = time.time()
    b, f = case.vol["baseline"], case.vol["followup"]
    hints = list(case.data.get("align_hints") or [])
    deformable = bool(case.data.get("align_options", {}).get("deformable", True))
    placed = any(h.get("placed") for h in hints)
    log(M("job.align.placed") if placed else M("job.align.hints", n=len(hints)) if hints else M("job.align"))
    refine = bool(case.data.get("align_options", {}).get("refine", True))
    bones = _Bones(case, log) if deformable else None   # naming the bones runs while the scans are being aligned
    reg = register(b.img, f.img, deformable=deformable, hints=hints, refine=refine, second_try_below=SECOND_TRY_BELOW, bone_masks=bones)
    start = hints or ([reg["second_try_hint"]] if reg.get("second_try_hint") else [])   # the opposite direction starts from the same place
    if placed:  # the user's position: the opposite direction is this direction turned round, so the two always agree
        back = register_once(f.img, b.img, deformable=bool(reg["deformable"]), rigid_given=reg["rigid"].GetInverse(), bone_masks=bones.turned if bones else None)
    else:
        back = register(f.img, b.img, deformable=deformable,
                        hints=[{"baseline": h["followup"], "followup": h["baseline"], "z_only": h.get("z_only"), "placed": h.get("placed")} for h in start], refine=refine,
                        snap_mm=None, bone_masks=bones.turned if bones else None)   # only the tool's own second try can be "placed" here, and that has no limit
    tx, tx_back = reg["transform"], back["transform"]
    log(M("job.subtraction"))
    far = -5000.0
    warped = sitk.GetArrayFromImage(sitk.Resample(f.img, b.img, tx, sitk.sitkLinear, far, sitk.sitkFloat32)).transpose(2, 1, 0)
    sub = np.where(warped > far / 2, np.clip(warped, -1000, 1000) - np.clip(b.arr, -1000, 1000), 0).astype(np.int16)
    del warped
    info = {k: v for k, v in reg.items() if k not in ("transform", "rigid", "second_try_hint")}
    for k in ("hint_policy", "second_try", "deformable_dropped"):   # the alignment's own sentences: English, and by key for other languages
        if k in info:
            put(info, k, info[k])
    info.update(coverage=round(_coverage(tx, b, f), 3), verdict=align_verdict(info.get("bone_near")), verdict_limits=[ALIGN_POOR, ALIGN_GOOD], computed_at=now(), requested_deformable=deformable, placed=placed)
    with case.lock:
        _write_transform(tx, case.path("reg_b2f.h5"))
        _write_transform(tx_back, case.path("reg_f2b.h5"))
        save_array(sub, b, case.path("subtraction.nii.gz"), dtype=np.int16)
        case.tx, case._sub = {"b2f": tx, "f2b": tx_back}, sub
        case.touch()
        d = case.data
        d["registration"] = info
        d["models"] = [m for m in d["models"] if m["id"] != BONES_MODEL] + ([dict(MODEL_INFO[BONES_MODEL], id=BONES_MODEL)] if info.get("bones_own") else [])
        if bones and bones.made_s:
            d["timings_s"]["name_bones"] = round(bones.made_s, 1)
        if not hints and deformable:
            d["registration_auto"] = {"bone_overlap": info.get("bone_overlap"), "bone_near": info.get("bone_near"), "verdict": info["verdict"]}
        d["slice_map"] = slice_map(tx, b.img, f.img)
        d["slice_map_back"] = slice_map(tx_back, f.img, b.img)
        d["pairing"] = pairing(tx, b.img, f.img)
        if d["stage"] in ("empty", "scans"):
            d["stage"] = "aligned"
        d["timings_s"]["register"] = round(time.time() - t0, 1)
        _reopen(d)
        recompute(d)
        case.save()
    log(M("job.aligned", s=f"{time.time() - t0:.0f}", verdict=W("align", info["verdict"]), near=info.get("bone_near"), overlap=info.get("bone_overlap")))
    if case.data["lesions"]:
        rematch(case, log=log, client=client)


# ---------------------------------------------------------------- stage 3: lesions

def _carry_over(case: Case, client: SegVolClient | None, log=print) -> int:
    """For sizeable baseline lesions with no follow-up counterpart, look at the aligned place on the follow-up scan."""
    # only lesions with an outline: the click is put at the outline's deepest point, and a lesion measured by hand is measured by hand again
    todo = [l["id"] for l in case.data["lesions"] if l["match"] == "not found" and l.get("baseline") and l["baseline"].get("labels")
            and (l.get("baseline_mm") or 0) >= PROPAGATE_MIN_MM and not (l.get("followup") or {}).get("look_here")][:PROPAGATE_MAX]
    if not todo:
        return 0
    log(M("job.carry", n=len(todo)))
    own = client is None
    client = client or SegVolClient(case.cfg)
    try:
        for lid in todo:
            with case.lock:
                propagate(case, lid, client)
    finally:
        if own:
            client.close()
    with case.lock:
        if "segvol" not in [m["id"] for m in case.data["models"]]:
            case.data["models"].append(dict(MODEL_INFO["segvol"], id="segvol"))
        case.save_labels("followup")
    return len(todo)


def _groups_to_lesions(groups, meas, source_of, inherit=None) -> list[dict]:
    """Lesion entries from match groups. inherit(scan, label) returns an earlier entry whose settings carry over."""
    out = []
    for g in groups:
        ref_k, ref_l = ("baseline", g["baseline"][0]) if g["baseline"] else ("followup", g["followup"][0])
        old = inherit(ref_k, ref_l) if inherit else None
        les = {"id": old["id"] if old else None, "type": old["type"] if old else "non-node", "organ": old["organ"] if old else "other",
               "match": g["kind"], "match_how": str(g["how"]), "match_how_m": m_of(g["how"]),
               "baseline": _side([meas["baseline"][l] for l in g["baseline"]], g["baseline"], source_of["baseline"][g["baseline"][0]]) if g["baseline"] else None,
               "followup": _side([meas["followup"][l] for l in g["followup"]], g["followup"], source_of["followup"][g["followup"][0]]) if g["followup"] else None,
               "target": bool(old and old.get("target") and g["baseline"]), "notes": old.get("notes", "") if old else ""}
        if old and old.get("target_edited") and g["baseline"]:
            les["target_edited"] = True
        out.append(les)
    return out


def step_lesions(case: Case, region: str = "both", log=print, client: SegVolClient | None = None, masks: dict | None = None):
    """Propose lesions on both scans (models, or given masks), measure, match, and look for the unmatched ones."""
    if not case.tx:
        raise ValueError(M("err.align_first"))
    t0 = time.time()
    vol = case.vol
    lab, organ_of, type_of, source_of, models_used = {}, {}, {}, {}, []
    for k in SCANS:
        organ_of[k], type_of[k], source_of[k] = {}, {}, {}
        mask_path, names_path = (masks or {}).get(k, (None, None))
        if mask_path:
            lab[k] = load_labels(mask_path, vol[k]).astype(np.int16)
            names = json.load(open(names_path)) if names_path else {}
            for v in np.unique(lab[k]):
                if v == 0:
                    continue
                kind, _, site = names.get(str(int(v)), "m,other").partition(",")
                organ_of[k][int(v)], type_of[k][int(v)], source_of[k][int(v)] = site or "other", "node" if kind == "n" else "non-node", "provided mask"
        else:
            lab[k] = np.zeros(vol[k].shape, np.int16)
            nxt = 1
            for task in TASKS[region]:
                log(M(f"job.find.{k}", organ=W("organ", TASK_ORGAN[task])))
                out = case.path(f"{k}_{task}.nii.gz")
                run_totalsegmentator(case.cfg, case.path(f"{k}.nii.gz"), task, out)
                inst = instances(load_labels(out, vol[k]), vol[k].spacing, start_label=nxt)
                new = (inst > 0) & (lab[k] == 0)
                lab[k][new] = inst[new]
                for v in range(nxt, int(inst.max()) + 1):
                    organ_of[k][v], type_of[k][v], source_of[k][v] = TASK_ORGAN[task], "non-node", f"totalsegmentator:{task}"
                nxt = max(nxt, int(inst.max()) + 1)
                if f"totalsegmentator:{task}" not in models_used:
                    models_used.append(f"totalsegmentator:{task}")
    t_prop = round(time.time() - t0, 1)
    log(M("job.measuring"))
    meas = {k: measure_labels(lab[k], vol[k].spacing) for k in SCANS}
    with case.lock:
        case.lab = lab
        case.touch()
        tx = case.tx["b2f"]
        ov = overlaps(lab["baseline"], _labels_on_baseline(case))
        mapped = {b: np.array(tx.TransformPoint(vol["baseline"].index_to_physical(m["centroid"]).tolist())) for b, m in meas["baseline"].items()}
        fu_c = {f: vol["followup"].index_to_physical(m["centroid"]) for f, m in meas["followup"].items()}
        lesions = _groups_to_lesions(match(meas["baseline"], meas["followup"], ov, mapped, fu_c), meas, source_of)
        for les in lesions:
            ref_k = "baseline" if les["baseline"] else "followup"
            ref_l = les[ref_k]["labels"][0]
            les["type"], les["organ"] = type_of[ref_k][ref_l], organ_of[ref_k][ref_l]
        # largest baseline lesions first, then new ones by size
        lesions.sort(key=lambda l: (-(l["baseline"]["long_mm"] if l["baseline"] else 0), -(l["followup"]["long_mm"] if l["followup"] else 0)))
        for i, les in enumerate(lesions, start=1):
            les["id"] = f"L{i}"
        d = case.data
        d.update(lesions=lesions, region=region, stage="lesions", models=[dict(MODEL_INFO[m], id=m) for m in models_used] + [m for m in d["models"] if m["id"] == BONES_MODEL],
                 proposal_source="provided masks" if masks else "models")
        d["targets"].update(confirmed=False, confirmed_by=None, confirmed_at=None)
        d["timings_s"].update(proposals=t_prop)
        for k in SCANS:
            case.save_labels(k)
        recompute(d)
        case.save()
    log(M("job.lesions", b=len(meas["baseline"]), f=len(meas["followup"])))
    if not masks:
        _carry_over(case, client, log)
    with case.lock:
        case.data["subtraction"] = _subtraction_summary(case)
        case.data["timings_s"]["lesions_total"] = round(time.time() - t0, 1)
        recompute(case.data)
        case.save()
    log(M("job.lesions_done", s=f"{time.time() - t0:.0f}", counts=J([M("job.count", n=n, what=W("match", k)) for k, n in case.data["counts"].items() if n], "comma")))


def rematch(case: Case, log=print, client: SegVolClient | None = None):
    """After the alignment changed: regroup the outlines that exist, keeping every pairing a physician decided.

    Outlines are not touched, so no measurement changes. Unaccepted carried-over outlines are dropped and
    looked for again with the new alignment.
    """
    log(M("job.rematch"))
    with case.lock:
        d = case.data
        keep = [l for l in d["lesions"] if l.get("pairing") == PHYSICIAN]
        pool = [l for l in d["lesions"] if l.get("pairing") != PHYSICIAN]
        meas, source_of, owner = {k: {} for k in SCANS}, {k: {} for k in SCANS}, {k: {} for k in SCANS}
        for les in pool:
            f = les.get("followup")
            if f and f.get("status") in UNMEASURED:
                _remove_labels(case, "followup", f.get("labels", []))
                les["followup"] = None
            for k in SCANS:
                side = les.get(k)
                if side and side.get("labels") and len(side["parts"]) == len(side["labels"]):
                    for label, part in zip(side["labels"], side["parts"]):
                        meas[k][label], source_of[k][label], owner[k][label] = part, side["from"], les
        tx, vol = case.tx["b2f"], case.vol
        ov = overlaps(case.lab["baseline"], _labels_on_baseline(case))
        mapped = {b: np.array(tx.TransformPoint(vol["baseline"].index_to_physical(m["centroid"]).tolist())) for b, m in meas["baseline"].items()}
        fu_c = {f: vol["followup"].index_to_physical(m["centroid"]) for f, m in meas["followup"].items()}
        new = _groups_to_lesions(match(meas["baseline"], meas["followup"], ov, mapped, fu_c), meas, source_of, inherit=lambda k, label: owner[k][label])
        used = {l["id"] for l in keep}
        nxt = 1 + max([int(l["id"][1:]) for l in d["lesions"]] or [0])
        for les in new:  # an old id may be claimed once; the others get new numbers
            if les["id"] in used or les["id"] is None:
                les["id"], nxt = f"L{nxt}", nxt + 1
            used.add(les["id"])
        d["lesions"] = sorted(keep + new, key=lambda l: int(l["id"][1:]))
        for les in keep:  # a marker "measure here" was placed with the old alignment
            if (les.get("followup") or {}).get("look_here"):
                les["followup"] = None
                _carry_line(case, les)
        d["events"].append({"at": now(), "what": "lesions matched again after the alignment changed"})
        _reopen(d)
        case.save_labels("followup")
        recompute(d)
        case.save()
    _carry_over(case, client, log)
    with case.lock:
        case.data["subtraction"] = _subtraction_summary(case)
        recompute(case.data)
        case.save()


# ---------------------------------------------------------------- the unattended run (command line)

def run_case(baseline: str, followup: str, case_dir: str, region: str = "both", cfg: dict | None = None,
             baseline_mask: str | None = None, followup_mask: str | None = None,
             baseline_names: str | None = None, followup_names: str | None = None,
             meta: dict | None = None, log=print) -> dict:
    """Build a case folder from two scans. With masks given, the models are skipped and the masks are used."""
    cfg = cfg or load_config()
    t0 = time.time()
    meta = meta or {}
    new_case(case_dir, label=meta.get("label", ""), preset=bool(meta.get("preset")))
    case = Case(case_dir, cfg)
    step_scan(case, "baseline", baseline, meta=meta.get("baseline"), log=log)
    step_scan(case, "followup", followup, meta=meta.get("followup"), log=log)
    step_align(case, log=log)
    masks = {"baseline": (baseline_mask, baseline_names), "followup": (followup_mask, followup_names)} if baseline_mask else None
    step_lesions(case, region=region, log=log, masks=masks)
    with case.lock:
        case.data["timings_s"]["total"] = round(time.time() - t0, 1)
        case.save()
    log(f"case written to {case_dir} in {time.time() - t0:.0f}s: {case.data['counts']}")
    return case.data


# ---------------------------------------------------------------- outlines: adding, removing, carrying over

def _drop_label(case: Case, which: str, label: int, why: str):
    """Remove one outline from a scan and from the lesion that held it."""
    case.lab[which][case.lab[which] == label] = 0
    other = "followup" if which == "baseline" else "baseline"
    for e in list(case.data["lesions"]):
        side = e.get(which)
        if not side or label not in side["labels"]:
            continue
        i = side["labels"].index(label)
        side["labels"].pop(i)
        if i < len(side["parts"]):
            side["parts"].pop(i)
        if side["labels"]:
            _totals(side)
        elif e.get(other) and e[other].get("labels"):
            e[which] = None
            e["match"] = "new" if which == "baseline" else "not found"
            put(e, "match_how", why)
            if which == "baseline":
                e["target"] = False
        else:
            case.data["lesions"].remove(e)


def _add_mask(case: Case, which: str, mask: np.ndarray, start: np.ndarray, override: bool = False) -> tuple[int, dict] | None:
    """Add an outline (a crop with its offset) to a scan's label map as a new lesion and measure it.

    With override (a physician's box), an existing outline that lies mostly inside the new one is replaced by it.
    """
    lab = case.lab[which]
    sl = tuple(slice(int(s), int(s) + n) for s, n in zip(start, mask.shape))
    if override:
        hit, inside = np.unique(lab[sl][mask], return_counts=True)
        for h, n_in in zip(hit, inside):
            if h and n_in >= 0.5 * np.count_nonzero(lab == h):
                _drop_label(case, which, int(h), M("how.replaced"))
    free = mask & (lab[sl] == 0)
    if free.sum() == 0:
        return None
    new = int(lab.max()) + 1
    lab[sl][free] = new
    m = measure_labels((lab[sl] == new).astype(np.int16), case.vol[which].spacing)[1]
    off = np.array([s.start for s in sl])
    for key in ("long_p0", "long_p1", "short_p0", "short_p1"):
        if m[key]:
            m[key] = [round(m[key][0] + float(off[0]), 2), round(m[key][1] + float(off[1]), 2)]
    m["slice"] = int(m["slice"] + off[2])
    m["bbox_min"] = [int(v + o) for v, o in zip(m["bbox_min"], off)]
    m["bbox_max"] = [int(v + o) for v, o in zip(m["bbox_max"], off)]
    m["centroid"] = [round(float(v + o), 2) for v, o in zip(m["centroid"], off)]
    return new, m


def _remove_labels(case: Case, which: str, labels: list[int]):
    if labels:
        case.lab[which][np.isin(case.lab[which], labels)] = 0


def _deepest_point(case: Case, which: str, side: dict) -> np.ndarray:
    """The point of a lesion farthest from its edge (voxel index), taken on its largest part."""
    part = max(side["parts"], key=lambda p: p["volume_mm3"])
    label = side["labels"][side["parts"].index(part)]
    sl = tuple(slice(int(a), int(c) + 1) for a, c in zip(part["bbox_min"], part["bbox_max"]))
    depth = ndimage.distance_transform_edt(np.pad(case.lab[which][sl] == label, 1), sampling=case.vol[which].spacing)[1:-1, 1:-1, 1:-1]
    return np.array(np.unravel_index(int(np.argmax(depth)), depth.shape)) + np.array(part["bbox_min"])


def propagate(case: Case, lid: str, client: SegVolClient, direction: str = "to_followup") -> bool:
    """Find a lesion on the other scan: carry its deepest point through the alignment and outline what is there.

    A click is carried, not the lesion's box: on 32 tracked targets of the training patients the click gave a
    follow-up diameter within 20% of the reported one for 27, the box for 19 (checks/out/propagate.csv). The
    model fills a box it is given, so a box hides shrinkage.
    """
    les = case.lesion(lid)
    src, dst, tx = ("baseline", "followup", case.tx["b2f"]) if direction == "to_followup" else ("followup", "baseline", case.tx["f2b"])
    missing = {"labels": [], "status": "not_found", "long_mm": 0, "short_mm": 0, "volume_mm3": 0, "parts": []}
    q = map_point(tx, case.vol[src].img, case.vol[dst].img, _deepest_point(case, src, les[src]))
    shape = np.array(case.vol[dst].shape)
    if (q < -0.5).any() or (q > shape - 0.5).any():
        les[dst] = dict(missing, **{"from": "outside the scan"})
        return False
    q = np.clip(np.round(q), 0, shape - 1)
    here = int(case.lab[dst][tuple(q.astype(int))])
    if here:  # the carried point already lies inside an outline on the other scan
        other = next((l for l in case.data["lesions"] if l.get(dst) and here in l[dst]["labels"]), None)
        if other is not None and other["id"] != les["id"] and not other.get(src):
            # that outline had no counterpart either: the two are the same lesion
            les[dst] = other[dst]
            case.data["lesions"].remove(other)
            les["match"] = "matched"
            put(les, "match_how", M("how.centre_inside", id=other["id"]))
            return True
        if other is not None and other["id"] != les["id"]:
            les[dst] = dict(missing, **{"from": f"the aligned position lies inside the outline of {other['id']}"})
            put(les, "match_how", M("how.inside_another", id=other["id"]))
            return False
    res = client.outline(case.path(f"{dst}.nii.gz"), [{"id": "p", "point": q.tolist()}], case.dir)
    mask, start, info = res["p"]
    added = _add_mask(case, dst, mask, start) if info["voxels"] else None
    if added is None:
        les[dst] = dict(missing, **{"from": "segvol:click"})
        return False
    label, m = added
    # the outline model draws something wherever it is asked, so this stays a proposal until a physician accepts it
    les[dst] = _side([m], [label], "segvol:click (point carried over by alignment)", status="proposed")
    les["match"] = "check"
    put(les, "match_how", M("how.proposed"))
    return True


# ---------------------------------------------------------------- the physician's edits

def box_from_slice(vol: Volume, z: int, x0: float, y0: float, x1: float, y1: float) -> tuple[list, list]:
    """A box drawn on one slice becomes a 3D box: its depth is guessed from its in-plane size."""
    sp = vol.spacing
    xa, xb, ya, yb = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
    half_mm = 0.5 * max((xb - xa + 1) * sp[0], (yb - ya + 1) * sp[1])
    dz = max(1, int(round(half_mm / sp[2])))
    lo = [int(round(xa)), int(round(ya)), max(0, z - dz)]
    hi = [int(round(xb)), int(round(yb)), min(vol.shape[2] - 1, z + dz)]
    return lo, hi


def add_box(case: Case, client: SegVolClient, scan: str, z: int, x0: float, y0: float, x1: float, y1: float,
            lesion_type: str = "non-node", organ: str = "other", lesion_id: str | None = None, carry_over: bool = True) -> str:
    """The physician draws a box on one slice: outline the lesion there and, for a new baseline lesion, at follow-up too.

    With lesion_id given, the outline replaces that lesion's outline on this scan.
    """
    if scan not in case.vol:
        raise ValueError(M("err.not_loaded." + scan))
    lo, hi = box_from_slice(case.vol[scan], z, x0, y0, x1, y1)
    res = client.outline(case.path(f"{scan}.nii.gz"), [{"id": "p", "box": [lo, hi]}], case.dir)
    mask, start, info = res["p"]
    if not info["voxels"]:
        raise ValueError(M("err.box_empty"))
    with case.lock:
        if lesion_id:
            les = case.lesion(lesion_id)
            if les.get(scan):
                _remove_labels(case, scan, les[scan]["labels"])
        added = _add_mask(case, scan, mask, start, override=True)
        if added is None:
            raise ValueError(M("err.box_known"))
        label, m = added
        side = _side([m], [label], "segvol:box (physician box)")
        if lesion_id:
            les[scan] = side
            les["pairing"] = PHYSICIAN
            if les.get("baseline") and les.get("followup") and les["followup"].get("status") == "measured":
                les["match"] = "matched"
                put(les, "match_how", M("how.by_physician"))
        else:
            n = 1 + max([int(l["id"][1:]) for l in case.data["lesions"]] or [0])
            les = {"id": f"L{n}", "type": lesion_type, "organ": organ, "match": "not found" if scan == "baseline" else "new",
                   "match_how": str(M("how.added")), "match_how_m": M("how.added").m, "baseline": None, "followup": None, "target": False, "notes": ""}
            les[scan] = side
            case.data["lesions"].append(les)
            if scan == "baseline" and carry_over and case.tx:
                propagate(case, les["id"], client)
        if "segvol" not in [m_["id"] for m_ in case.data["models"]]:
            case.data["models"].append(dict(MODEL_INFO["segvol"], id="segvol"))
        if case.data["stage"] == "aligned":
            case.data["stage"] = "lesions"
        case.data["events"].append({"at": now(), "what": f"box on {scan} slice {z}", "lesion": les["id"]})
        _reopen(case.data)
        for k in case.vol:
            case.save_labels(k)
        recompute(case.data)
        case.save()
        return les["id"]


def update_lesion(case: Case, lid: str, changes: dict):
    """Physician edits: type, organ, target flag, follow-up status (measured / gone / too_small), notes, dismissed."""
    with case.lock:
        les = case.lesion(lid)
        for key in ("type", "organ", "notes", "dismissed"):
            if key in changes:
                les[key] = changes[key]
        if "target" in changes:
            les["target"] = bool(changes["target"])
            les["target_edited"] = True
        if "followup_status" in changes:
            st = changes["followup_status"]
            if st in ("gone", "too_small"):
                keep = les.get("followup") or {}
                les["followup"] = {"labels": keep.get("labels", []), "status": st, "from": "set by the physician", "long_mm": keep.get("long_mm", 0),
                                   "short_mm": keep.get("short_mm", 0), "volume_mm3": keep.get("volume_mm3", 0), "parts": keep.get("parts", [])}
                les["pairing"] = PHYSICIAN
            elif st == "measured" and les.get("followup") and les["followup"].get("parts"):
                if les["followup"]["status"] == "proposed":
                    les["match"] = "matched"
                    put(les, "match_how", M("how.accepted"))
                les["followup"]["status"] = "measured"
                _totals(les["followup"])
                les["pairing"] = PHYSICIAN
        _reopen(case.data)  # any edit after confirmation reopens the draft
        case.data["events"].append({"at": now(), "what": f"edit {changes}", "lesion": lid})
        recompute(case.data)
        case.save()


def link_lesions(case: Case, lid: str, other_id: str):
    """The physician says two entries are one lesion: one has the baseline outline, the other the follow-up outline."""
    with case.lock:
        a, b = case.lesion(lid), case.lesion(other_id)
        has = lambda l, k: bool(l.get(k) and (l[k].get("labels") or l[k].get("parts")))  # an outline, or a diameter drawn by hand
        if has(a, "followup") and not has(a, "baseline"):
            a, b = b, a
        if not has(a, "baseline") or not has(b, "followup") or a is b:
            raise ValueError(M("err.match_pick"))
        if has(b, "baseline"):
            raise ValueError(M("err.match_taken_b", id=b["id"]))
        f = a.get("followup")
        if f and f.get("status") in UNMEASURED:
            _remove_labels(case, "followup", f.get("labels", []))
        elif has(a, "followup"):
            raise ValueError(M("err.match_taken_f", id=a["id"]))
        a["followup"] = b["followup"]
        a["followup"]["status"] = "measured"
        a.update(match="matched", pairing=PHYSICIAN)
        put(a, "match_how", M("how.matched_by", id=b["id"]))
        case.data["lesions"].remove(b)
        _reopen(case.data)
        case.data["events"].append({"at": now(), "what": f"matched by the physician with {b['id']}", "lesion": a["id"]})
        case.save_labels("followup")
        recompute(case.data)
        case.save()
        return a["id"]


def unlink_lesion(case: Case, lid: str):
    """The physician says the two outlines of an entry are not the same lesion: split it into two entries."""
    with case.lock:
        les = case.lesion(lid)
        f = les.get("followup")
        if not (les.get("baseline") and f):
            raise ValueError(M("err.one_side"))
        if f.get("status") in UNMEASURED or not (f.get("labels") or f.get("parts")):
            _remove_labels(case, "followup", f.get("labels", []))
        else:
            n = 1 + max(int(l["id"][1:]) for l in case.data["lesions"])
            case.data["lesions"].append({"id": f"L{n}", "type": les["type"], "organ": les["organ"], "match": "new", "match_how": str(M("how.separated_from", id=lid)), "match_how_m": M("how.separated_from", id=lid).m,
                                         "baseline": None, "followup": dict(f, status="measured"), "target": False, "notes": "", "pairing": PHYSICIAN})
        les["followup"] = None
        les.update(match="not found", pairing=PHYSICIAN)
        put(les, "match_how", M("how.separated"))
        _reopen(case.data)
        case.data["events"].append({"at": now(), "what": "separated by the physician", "lesion": lid})
        case.save_labels("followup")
        recompute(case.data)
        case.save()


def delete_lesion(case: Case, lid: str):
    with case.lock:
        les = case.lesion(lid)
        for k in SCANS:
            if les.get(k):
                _remove_labels(case, k, les[k]["labels"])
                case.save_labels(k)
        case.data["lesions"] = [l for l in case.data["lesions"] if l["id"] != lid]
        _reopen(case.data)
        case.data["events"].append({"at": now(), "what": "deleted", "lesion": lid})
        recompute(case.data)
        case.save()


# ---------------------------------------------------------------- diameters drawn by hand

def _line(vol: Volume, z: int, p0, p1) -> dict:
    """A diameter drawn on one slice. Points are voxel positions in that slice (whole numbers are voxel centres)."""
    try:
        a, b, z = [float(v) for v in p0][:2], [float(v) for v in p1][:2], int(z)
    except (TypeError, ValueError):
        raise ValueError("a line needs a slice and two points")
    nx, ny, nz = vol.shape
    if len(a) != 2 or len(b) != 2 or not all(np.isfinite(a + b)):
        raise ValueError("a line needs a slice and two points")
    if not 0 <= z < nz or any(not (-0.5 <= p[0] <= nx - 0.5 and -0.5 <= p[1] <= ny - 0.5) for p in (a, b)):
        raise ValueError(M("err.line_outside"))
    mm = float(np.hypot((b[0] - a[0]) * vol.spacing[0], (b[1] - a[1]) * vol.spacing[1]))
    if mm < MIN_LINE_MM:
        raise ValueError(M("err.line_short"))
    return {"p0": [round(a[0], 2), round(a[1], 2)], "p1": [round(b[0], 2), round(b[1], 2)], "slice": z, "mm": round(mm, 2)}


def _hand_part(vol: Volume, lines: dict) -> dict:
    """A part of a lesion that has no outline, only the diameters the physician drew ({"long": line, "short": line})."""
    pts = np.array([p for h in lines.values() for p in (h["p0"], h["p1"])])
    zs = [h["slice"] for h in lines.values()]
    lo = np.clip(np.floor(pts.min(0)), 0, np.array(vol.shape[:2]) - 1).astype(int)
    hi = np.clip(np.ceil(pts.max(0)), 0, np.array(vol.shape[:2]) - 1).astype(int)
    first = lines.get("long") or lines["short"]
    return {"voxels": 0, "volume_mm3": None, "long_mm": None, "short_mm": None, "slice": first["slice"], "long_p0": None, "long_p1": None,
            "short_p0": None, "short_p1": None, "n_slices": 0, "bbox_min": [int(lo[0]), int(lo[1]), int(min(zs))], "bbox_max": [int(hi[0]), int(hi[1]), int(max(zs))],
            "centroid": [round(float(pts[:, 0].mean()), 2), round(float(pts[:, 1].mean()), 2), round(float(np.mean(zs)), 2)], "outline": False, "hand": lines}


def _part_for_line(vol: Volume, side: dict, line: dict) -> int:
    """Which part of a lesion a drawn line belongs to: the one it lies on, else the nearest."""
    parts = side["parts"]
    if len(parts) == 1:
        return 0
    mid = np.array([(line["p0"][0] + line["p1"][0]) / 2, (line["p0"][1] + line["p1"][1]) / 2, line["slice"]])
    on = [i for i, p in enumerate(parts) if all(p["bbox_min"][a] - 1 <= mid[a] <= p["bbox_max"][a] + 1 for a in range(3))]
    return min(on or range(len(parts)), key=lambda i: float(np.linalg.norm((np.array(parts[i]["centroid"]) - mid) * np.array(vol.spacing))))


def _carry_line(case: Case, les: dict):
    """Mark on the follow-up scan where a baseline diameter drawn by hand falls after alignment.

    It is a marker to measure at, not a measurement: the follow-up stays "not found" until the physician draws there.
    """
    b, f = les.get("baseline"), les.get("followup")
    if not case.tx or "followup" not in case.vol or not b or (f and (f.get("parts") or f.get("status") in ("gone", "too_small"))):
        return
    axis = rules.recist_axis(les)
    lines = [h for p in b["parts"] for a, h in sorted((p.get("hand") or {}).items(), key=lambda e: e[0] != axis)]
    if not lines:
        return
    h, vb, vf = lines[0], case.vol["baseline"], case.vol["followup"]
    q = [map_point(case.tx["b2f"], vb.img, vf.img, [p[0], p[1], h["slice"]]) for p in (h["p0"], h["p1"])]
    z = int(round((q[0][2] + q[1][2]) / 2))
    side = {"labels": [], "status": "not_found", "from": "not measured yet", "long_mm": 0, "short_mm": 0, "volume_mm3": 0, "parts": []}
    nx, ny, nz = vf.shape
    if not 0 <= z < nz or any(not (-0.5 <= p[0] <= nx - 0.5 and -0.5 <= p[1] <= ny - 0.5) for p in q):
        side["from"] = "outside the scan"
    else:
        side["look_here"] = {"p0": [round(float(q[0][0]), 2), round(float(q[0][1]), 2)], "p1": [round(float(q[1][0]), 2), round(float(q[1][1]), 2)],
                             "slice": z, "axis": axis, "baseline_mm": h["mm"]}
    les["followup"] = side


def measure_by_hand(case: Case, scan: str, z: int, p0, p1, lesion_id: str | None = None, lesion_type: str = "non-node", organ: str = "other",
                    axis: str | None = None, part: int | None = None) -> str:
    """The physician draws a diameter on one slice.

    With lesion_id it becomes that lesion's diameter on this scan, in place of the tool's: the longest diameter, or
    the short axis for a node (axis says otherwise). Without, it is a new lesion that has no outline. Nothing is
    outlined or looked for by a model; for a new baseline lesion the follow-up scan gets a marker where to measure.
    """
    if scan not in case.vol:
        raise ValueError(M("err.not_loaded." + scan))
    vol = case.vol[scan]
    line = _line(vol, z, p0, p1)
    with case.lock:
        d = case.data
        if lesion_id:
            les = case.lesion(lesion_id)
        else:
            n = 1 + max([int(l["id"][1:]) for l in d["lesions"]] or [0])
            les = {"id": f"L{n}", "type": lesion_type if lesion_type in ("node", "non-node") else "non-node", "organ": organ or "other",
                   "match": "not found" if scan == "baseline" else "new", "match_how": str(M("how.hand")), "match_how_m": M("how.hand").m, "baseline": None, "followup": None,
                   "target": False, "notes": ""}
        axis = axis or rules.recist_axis(les)
        if axis not in rules.AXES:
            raise ValueError("axis must be long or short")
        side = les.get(scan)
        if side and side.get("parts"):
            i = _part_for_line(vol, side, line) if part is None else int(part)
            if not 0 <= i < len(side["parts"]):
                raise ValueError("no such part of this lesion")
            p = side["parts"][i]
            p.setdefault("hand", {})[axis] = line
            if p.get("outline") is False:  # no outline: the part is wherever its lines are
                side["parts"][i] = _hand_part(vol, p["hand"])
            was = side.get("status")
            side["status"] = "measured"
        else:
            was = side.get("status") if side else None
            side = les[scan] = {"labels": [], "status": "measured", "from": BY_HAND, "long_mm": 0, "short_mm": 0, "volume_mm3": 0, "parts": [_hand_part(vol, {axis: line})]}
        _totals(side)
        if not lesion_id:
            d["lesions"].append(les)
        les["pairing"] = PHYSICIAN
        b, f = les.get("baseline"), les.get("followup")
        if b and b.get("parts") and f and f.get("parts") and f.get("status") == "measured" and les["match"] in ("not found", "new", "check"):
            les["match"] = "matched"
            put(les, "match_how", M("how.proposed_hand") if was == "proposed" else M("how.set_hand"))
        if scan == "baseline":
            _carry_line(case, les)
        if d["stage"] == "aligned":
            d["stage"] = "lesions"
        d["events"].append({"at": now(), "what": f"{axis} diameter drawn by hand on {scan} slice {line['slice']}: {line['mm']} mm", "lesion": les["id"]})
        _reopen(d)
        recompute(d)
        case.save()
        return les["id"]


def clear_by_hand(case: Case, lid: str, scan: str):
    """Back to the tool's own measurement: forget the diameters the physician drew on this lesion's outline on one scan."""
    with case.lock:
        les = case.lesion(lid)
        side = les.get(scan) if scan in SCANS else None
        if not side or not side.get("by_hand"):
            raise ValueError(M("err.no_hand"))
        if not side.get("labels"):
            raise ValueError(M("err.no_outline"))
        for p in side["parts"]:
            p.pop("hand", None)
        _totals(side)
        case.data["events"].append({"at": now(), "what": f"hand-drawn diameters on {scan} dropped; the tool's measurement is used again", "lesion": lid})
        _reopen(case.data)
        recompute(case.data)
        case.save()


def set_align_hints(case: Case, add: dict | None = None, remove: str | None = None, clear: bool = False, deformable: bool | None = None, refine: bool | None = None):
    """Record what the user says about the alignment. step_align then uses it."""
    with case.lock:
        d = case.data
        if clear:
            d["align_hints"] = []
            d["align_options"].update(deformable=True, refine=True)
        if refine is not None:
            d["align_options"]["refine"] = bool(refine)
        if remove:
            d["align_hints"] = [h for h in d["align_hints"] if h["id"] != remove]
        if add:
            n = 1 + max([int(h["id"][1:]) for h in d["align_hints"]] or [0])
            d["align_hints"].append({"id": f"H{n}", "baseline": [float(v) for v in add["baseline"]], "followup": [float(v) for v in add["followup"]],
                                     "z_only": bool(add.get("z_only")), "added": now()})
        if deformable is not None:
            d["align_options"]["deformable"] = bool(deformable)
        d["events"].append({"at": now(), "what": f"alignment guidance: {len(d['align_hints'])} marked place{'s' if len(d['align_hints']) != 1 else ''}, deformable {d['align_options']['deformable']}"})
        case.save()


def place_followup(case: Case, shift_mm, suggestion: bool = False):
    """The user dragged the follow-up scan by shift_mm (along the baseline scan's axes) on the Alignment tab, or
    (suggestion=True) took the position the tool suggested, which is then used whole, with its turn.
    Recorded as the position the next alignment starts from; it replaces earlier guidance."""
    with case.lock:
        if not case.tx or not all(k in case.vol for k in SCANS):
            raise ValueError(M("err.not_aligned"))
        shift = [float(v) for v in shift_mm]
        if len(shift) != 3 or not all(np.isfinite(shift)) or max(abs(v) for v in shift) > 2000:
            raise ValueError("the move must be three distances in millimetres")
        d = case.data
        sg = (d.get("registration") or {}).get("suggestion") if suggestion else None
        if suggestion and not (sg and sg.get("rigid")):
            raise ValueError(M("err.no_suggestion"))
        if sg:
            h = placement_hint(case.vol["baseline"].img, case.vol["followup"].img, euler_from(sg["rigid"]), [0.0, 0.0, 0.0])
            what = f"alignment guidance: the tool's suggested position was taken ({sg['moved_mm']} mm and {sg.get('turned_deg', 0)} degrees from the user's)"
        else:
            h = placement_hint(case.vol["baseline"].img, case.vol["followup"].img, case.tx["b2f"], shift)
            what = f"alignment guidance: follow-up scan moved by {[round(v, 1) for v in shift]} mm"
        h.update(id="H1", placed=True, shift_mm=[round(v, 1) for v in shift], added=now(), from_suggestion=bool(sg))
        d["align_hints"] = [h]
        d["events"].append({"at": now(), "what": what})
        case.save()


def confirm_targets(case: Case, physician: str):
    with case.lock:
        tg = case.data["targets"]
        recompute(case.data)
        if not tg["selected"]:
            raise ValueError(M("err.no_targets"))
        tg.update(confirmed=True, confirmed_by=physician, confirmed_at=now())
        case.data["events"].append({"at": now(), "what": f"targets confirmed by {physician}: {tg['selected']}"})
        recompute(case.data)
        case.save()
