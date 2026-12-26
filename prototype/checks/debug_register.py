import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import SimpleITK as sitk
sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(12)
from recist_assistant.io import load_volume
from recist_assistant.register import register
from pairs import pairs
b, f = [p for p in pairs() if p[0]["patient"] == 3 and p[0]["region"] == "abdomen"][0]
vb, vf = load_volume(b["image"]), load_volume(f["image"])
r = register(vb.img, vf.img, log=print)
print({k: v for k, v in r.items() if k not in ("transform", "rigid")})
