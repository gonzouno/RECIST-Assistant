"""Bring case folders written by the first prototype up to the staged format: upgrade_cases.py [--preset] <case> [...]

Adds the alignment quality figures and the verdict for the alignment already stored (nothing is aligned again, no
outline or measurement changes), the scan stamps the page uses for caching, and with --preset marks the case as an example.
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import SimpleITK as sitk
from recist_assistant.models import load_config
from recist_assistant.pipeline import ALIGN_GOOD, ALIGN_POOR, SCHEMA, Case, align_verdict, now, pairing, recompute
from recist_assistant.register import WORK_SPACING_MM, _bone_near, _bone_overlap, _resample_iso

cfg = load_config()
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(int(cfg.get("threads", 8)))
args = sys.argv[1:]
preset = "--preset" in args
for name in [a for a in args if a != "--preset"]:
    path = os.path.join(cfg["cases_dir"], name)
    d = json.load(open(os.path.join(path, "case.json")))
    for k in ("baseline", "followup"):
        d["scans"][k].setdefault("loaded_at", d["created"])
    d["schema"] = SCHEMA
    d.setdefault("stage", "lesions")
    if preset:
        d["meta"]["preset"] = True
    json.dump(d, open(os.path.join(path, "case.json"), "w"), indent=1)
    case = Case(path, cfg)
    reg = case.data["registration"]
    if reg.get("bone_overlap") is None or reg.get("bone_near") is None:
        fixed = sitk.Clamp(_resample_iso(case.vol["baseline"].img, WORK_SPACING_MM), sitk.sitkFloat32, -1000.0, 1000.0)
        moving = sitk.Clamp(_resample_iso(case.vol["followup"].img, WORK_SPACING_MM), sitk.sitkFloat32, -1000.0, 1000.0)
        if reg.get("bone_overlap") is None:
            reg["bone_overlap"] = _bone_overlap(fixed, moving, case.tx["b2f"])
        reg["bone_near"] = _bone_near(fixed, moving, case.tx["b2f"])   # the figure the verdict is taken from
        reg.update(verdict=align_verdict(reg["bone_near"]), verdict_limits=[ALIGN_POOR, ALIGN_GOOD])
        reg.setdefault("hints_used", 0)
        auto = case.data.get("registration_auto")
        if not auto or not (case.data.get("align_hints") or reg.get("placed")):   # the stored alignment is the automatic one
            case.data["registration_auto"] = {"bone_overlap": reg["bone_overlap"], "bone_near": reg["bone_near"], "verdict": reg["verdict"]}
    if not case.data.get("pairing"):   # which follow-up slice belongs to a baseline slice by the bones, and how far the soft tissue is from that
        case.data["pairing"] = pairing(case.tx["b2f"], case.vol["baseline"].img, case.vol["followup"].img)
    recompute(case.data)
    case.save()
    print(name, "stage", case.data["stage"], "| alignment", reg["verdict"], "matched", reg.get("bone_near"), "plain overlap", reg["bone_overlap"], "| preset", case.data["meta"]["preset"],
          "| soft tissue against bones", case.data["pairing"]["apart_max_mm"], "mm at slice", (case.data["pairing"]["apart_at"] or 0) + 1, "| draft", case.data["response_preview"].get("category"), case.data["response_preview"].get("change_vs_baseline_pct"), "| confirmed", case.data["targets"]["confirmed"])
