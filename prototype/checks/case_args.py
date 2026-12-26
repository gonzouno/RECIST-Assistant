"""Print the command-line arguments for a dataset pair: case_args.py <patient> <region> [nth_followup] [--masks]"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pairs import pairs
pid, region = int(sys.argv[1]), sys.argv[2]
nth = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].isdigit() else 1
P = [p for p in pairs() if p[0]["patient"] == pid and p[0]["region"] == region]
b, f = P[nth - 1]
args = ["--baseline", b["image"], "--followup", f["image"], "--region", region, "--slice-thickness", str(b["slice_thickness"]), str(f["slice_thickness"]),
        "--label", f"HCUCH patient {pid} {region} {b['date']} to {f['date']}"]
if "--masks" in sys.argv:
    args += ["--baseline-mask", b["mask"], "--followup-mask", f["mask"], "--baseline-names", b["labels"], "--followup-names", f["labels"]]
print("\n".join(args))
