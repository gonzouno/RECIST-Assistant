"""Command line: build a case from two scans, write its report, confirm targets, or start the review page."""
from __future__ import annotations

import argparse
import json
import os
import sys

from .models import load_config


def main(argv=None):
    ap = argparse.ArgumentParser(prog="recist-assistant", description="RECIST 1.1 assistant prototype. All output is a draft for a physician.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="build a case from a baseline and a follow-up scan (NIfTI file, DICOM folder or DICOM zip)")
    r.add_argument("--baseline", required=True)
    r.add_argument("--followup", required=True)
    r.add_argument("--case", required=True, help="case name (a folder under the cases directory) or a path")
    r.add_argument("--region", default="both", choices=["abdomen", "thorax", "both"], help="which proposal models to run")
    r.add_argument("--baseline-mask")
    r.add_argument("--followup-mask")
    r.add_argument("--baseline-names", help="JSON {label: 'kind,site'} for the baseline mask")
    r.add_argument("--followup-names")
    r.add_argument("--slice-thickness", nargs=2, type=float, metavar=("BASELINE", "FOLLOWUP"), help="mm, when the files do not carry it (NIfTI)")
    r.add_argument("--label", default="", help="free text shown as the case title")
    r.add_argument("--no-report", action="store_true")
    r.add_argument("--preset", action="store_true", help="list the case under Examples on the review page")
    p = sub.add_parser("report", help="write report.pdf for a case")
    p.add_argument("--lang", default="en", help="language of the report: en, es, ru or zh")
    p.add_argument("case")
    c = sub.add_parser("confirm", help="confirm the selected targets, which fixes the draft category")
    c.add_argument("case")
    c.add_argument("--physician", required=True)
    s = sub.add_parser("serve", help="start the local review page")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args(argv)
    try:
        cfg = load_config()
    except FileNotFoundError as e:
        sys.exit(str(e))

    def case_dir(name):
        return name if os.path.isabs(name) or os.path.exists(os.path.join(name, "case.json")) else os.path.join(cfg["cases_dir"], name)

    if a.cmd == "run":
        from .pipeline import run_case
        meta = {"label": a.label, "preset": a.preset}
        if a.slice_thickness:
            meta["baseline"] = {"slice_thickness": a.slice_thickness[0]}
            meta["followup"] = {"slice_thickness": a.slice_thickness[1]}
        d = case_dir(a.case)
        data = run_case(a.baseline, a.followup, d, region=a.region, cfg=cfg, baseline_mask=a.baseline_mask, followup_mask=a.followup_mask,
                        baseline_names=a.baseline_names, followup_names=a.followup_names, meta=meta)
        if not a.no_report:
            from .report import write_report
            print("report:", write_report(d))
        prev = data["response_preview"]
        print(json.dumps({"case": d, "lesions": data["counts"], "suggested_targets": data["targets"]["suggested"],
                          "draft_if_confirmed": {k: prev.get(k) for k in ("category", "baseline_sum_mm", "followup_sum_mm", "change_vs_baseline_pct", "reason")}}, indent=1))
    elif a.cmd == "report":
        from .report import write_report
        print(write_report(case_dir(a.case), a.lang))
    elif a.cmd == "confirm":
        from .pipeline import Case, confirm_targets
        case = Case(case_dir(a.case), cfg)
        confirm_targets(case, a.physician)
        print(json.dumps(case.data["response"], indent=1))
    elif a.cmd == "serve":
        import uvicorn
        from .app import build_app
        uvicorn.run(build_app(cfg), host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    sys.exit(main())
