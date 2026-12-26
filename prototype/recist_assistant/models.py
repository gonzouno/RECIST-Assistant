"""Calls to the model workers. Each worker runs in its own Python environment; the engine imports no model code."""
from __future__ import annotations

import json
import os
import subprocess
import threading

import numpy as np

from .i18n import M

HERE = os.path.dirname(os.path.abspath(__file__))
WORKERS = os.path.join(os.path.dirname(HERE), "workers")
DEFAULT_CONFIG = os.path.join(os.path.dirname(HERE), "config.json")

MODEL_INFO = {
    "totalsegmentator:liver_lesions": {"name": "TotalSegmentator liver_lesions", "license": "Apache-2.0 (code and weights)",
                                       "note": "Apache-2.0, not MIT/BSD. Training data CC-BY-4.0."},
    "totalsegmentator:lung_nodules": {"name": "TotalSegmentator lung_nodules", "license": "Apache-2.0 (code and weights)",
                                      "note": "Apache-2.0, not MIT/BSD. No paper of its own; training data partly undisclosed."},
    "totalsegmentator:total": {"name": "TotalSegmentator total, 3 mm (names the bones for the alignment)", "license": "Apache-2.0 (code and weights)",
                               "note": "Apache-2.0, not MIT/BSD. Published: Wasserthal et al., Radiology: Artificial Intelligence 2023."},
    "segvol": {"name": "SegVol (outline from a box or a click)", "license": "MIT (code and weights)",
                   "note": "Trained on public datasets that include non-commercial ones."},
}


PATH_KEYS = ("ts_python", "ts_home", "segvol_python", "segvol_model", "cases_dir", "report_font", "report_font_bold")


def load_config(path: str | None = None) -> dict:
    """The settings: config.json next to this package, or the file RECIST_ASSISTANT_CONFIG names. A path in it
    that is not absolute is taken from the folder the settings file is in (links are left as they are: the
    Python of a virtual environment is one). RECIST_ASSISTANT_CASES, if set, is used as the cases folder
    instead of the one in the file: a second server with its own cases needs nothing else."""
    path = path or os.environ.get("RECIST_ASSISTANT_CONFIG", DEFAULT_CONFIG)
    if not os.path.exists(path):
        raise FileNotFoundError(f"no settings file at {path}: copy config.example.json to config.json and set the paths in it (see DEPLOY.md)")
    cfg = json.load(open(path))
    here = os.path.dirname(os.path.abspath(path))
    for k in PATH_KEYS:
        if cfg.get(k) and not os.path.isabs(cfg[k]):
            cfg[k] = os.path.normpath(os.path.join(here, cfg[k]))
    if os.environ.get("RECIST_ASSISTANT_CASES"):
        cfg["cases_dir"] = os.path.abspath(os.environ["RECIST_ASSISTANT_CASES"])
    return cfg


def _worker_env(extra: dict) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HF_", "HUGGING"))}
    env.update({"HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1", "TRANSFORMERS_OFFLINE": "1"})
    env.update(extra)
    return env


def run_totalsegmentator(cfg: dict, image_path: str, task: str, out_path: str, log=None) -> dict:
    cmd = [cfg["ts_python"], os.path.join(WORKERS, "ts_worker.py"), "--image", image_path, "--task", task, "--out", out_path, "--home", cfg["ts_home"]]
    p = subprocess.run(cmd, capture_output=True, text=True, env=_worker_env({"TOTALSEG_HOME_DIR": cfg["ts_home"]}))
    if p.returncode != 0:
        raise RuntimeError(f"TotalSegmentator worker failed ({task}): {(p.stderr or p.stdout).strip()[-400:]}")
    info = json.loads([ln for ln in p.stdout.splitlines() if ln.startswith("{")][-1])
    if log:
        log(M("job.model_done.bones" if task == "bones" else "job.model_done.lesions", task=task, n=info["voxels"], s=info["seconds"], mb=info["peak_gpu_mb"]))
    return info


class SegVolClient:
    """One long-lived SegVol worker process; started on first use."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.proc = None
        self.lock = threading.Lock()

    def _start(self):
        cmd = [self.cfg["segvol_python"], os.path.join(WORKERS, "segvol_worker.py"), self.cfg["segvol_model"]]
        self.err = open(os.path.join(self.cfg.get("cases_dir", "."), "segvol_worker.log"), "a")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err, text=True, env=_worker_env({}))
        ready = self.proc.stdout.readline()
        if not ready or not json.loads(ready).get("ready"):
            raise RuntimeError("SegVol worker did not start; see segvol_worker.log")

    def outline(self, image_path: str, prompts: list[dict], scratch: str) -> dict:
        """prompts: [{"id", "box": [[x0,y0,z0],[x1,y1,z1]]} or {"id", "point": [x,y,z]}] -> {id: (mask crop, start, info)}"""
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self._start()
            out = os.path.join(scratch, "segvol_reply.npz")
            self.proc.stdin.write(json.dumps({"image": image_path, "out": out, "prompts": prompts}) + "\n")
            self.proc.stdin.flush()
            reply = json.loads(self.proc.stdout.readline())
            if not reply.get("ok"):
                raise RuntimeError(f"SegVol worker: {reply.get('error')}")
            z = np.load(out)
            res = {p["id"]: (z[f"{p['id']}_mask"], z[f"{p['id']}_start"], reply["info"][p["id"]]) for p in prompts}
            os.remove(out)
            return res

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.stdin.close()
            try:
                self.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
