"""Label every organ and bone (each vertebra and rib by name) of the dataset scans that form baseline/follow-up pairs,
with TotalSegmentator's fast "total" model run on the full-size scan. Only check_bone_layer.py uses these labels: they
say whether a bone of the baseline lands on the same bone of the follow-up.

Usage: <python of the TotalSegmentator environment> make_bone_labels.py <train|test> <out dir>
Needs TOTALSEG_HOME_DIR: the folder with the weights, with the usage statistics switched off (DEPLOY.md, step 4.3).
Writes <out dir>/<series>.nii.gz and classes.json (label number -> name). Scans already there are left alone.
About half a minute per scan on a graphics card.
"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pairs import pairs


def main():
    subset, out = sys.argv[1:3]
    home = os.environ.get("TOTALSEG_HOME_DIR") or sys.exit("TOTALSEG_HOME_DIR is not set")
    cfg_path = os.path.join(home, "config.json")
    if not os.path.exists(cfg_path) or json.load(open(cfg_path)).get("send_usage_stats") is not False:   # the same rule as the worker
        sys.exit(f"refusing to run: 'send_usage_stats' is not false in {cfg_path}")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    from totalsegmentator.map_to_binary import class_map
    from totalsegmentator.python_api import totalsegmentator

    os.makedirs(out, exist_ok=True)
    json.dump({str(k): v for k, v in class_map["total"].items()}, open(os.path.join(out, "classes.json"), "w"), indent=1)
    scans = {}
    for b, f in pairs():
        if b["subset"] == subset:
            scans[b["base"]] = b["image"]; scans[f["base"]] = f["image"]
    print(len(scans), "scans", flush=True)
    for base, path in sorted(scans.items()):
        dst = os.path.join(out, base + ".nii.gz")
        if os.path.exists(dst):
            continue
        t0 = time.time()
        totalsegmentator(path, dst, task="total", fast=True, ml=True, device="gpu", quiet=True)
        print(base[:44], f"{time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":   # the model starts helper processes that load this file again: they must not start the run again
    main()
