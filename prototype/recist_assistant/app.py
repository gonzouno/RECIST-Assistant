"""Local review page: a small web server bound to this machine. No data leaves it.

The page draws slices itself: a scan is sent once as blocks of raw values and the browser does windowing,
overlays and outlines. Slow steps (loading a scan, aligning, finding lesions) run as background jobs that
the page polls.
"""
from __future__ import annotations

import base64
import datetime
import io
import json
import os
import re
import shutil
import threading
import traceback
import zlib
from urllib.parse import quote

import numpy as np
import SimpleITK as sitk
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from PIL import Image
from scipy import ndimage

from . import history, i18n
from .i18n import M, Msg, m_of
from .models import SegVolClient
from .pipeline import (SCANS, TASKS, Case, add_box, clear_by_hand, confirm_targets, delete_lesion, link_lesions, mask_change, measure_by_hand, new_case, now,
                       recompute, place_followup, set_align_hints, step_align, step_lesions, step_scan, unlink_lesion, update_lesion)
from .register import _rigid_part, index_matrix, map_point, point_map, skeleton_views
from .render import slice_rgb
from .report import write_report

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = re.compile(r"[A-Za-z0-9_.-]+")
LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")
MAX_UPLOAD_BYTES = 6 * 1024 ** 3
MAX_UPLOAD_FILES = 6000
MAX_BLOCK_SLICES = 32
CHANGE_STEP_HU = 4.0  # the image-change layer is sent as whole steps of this many HU
CHANGE_FLOOR_HU = 30.0  # differences below this are not sent


def _gzip(data: bytes) -> bytes:
    co = zlib.compressobj(1, zlib.DEFLATED, 31)
    return co.compress(data) + co.flush()


def _runs_by_slice(x: np.ndarray, y: np.ndarray, z: np.ndarray, val: np.ndarray, nx: int) -> dict:
    """Pixels given by their coordinates and value, as runs along x per slice: {z: [start index, length, value, ...]}.

    The start index counts pixels row by row (y * width + x).
    """
    if z.size == 0:
        return {}
    idx = y.astype(np.int64) * nx + x
    order = np.lexsort((idx, z))
    z, idx, val = z[order], idx[order], val[order]
    brk = np.flatnonzero((np.diff(z) != 0) | (np.diff(idx) != 1) | (np.diff(val) != 0)) + 1
    starts = np.concatenate([[0], brk])
    lens = np.diff(np.concatenate([starts, [z.size]]))
    rz, ri, rv = z[starts], idx[starts], val[starts]
    cut = np.flatnonzero(np.diff(rz) != 0) + 1
    out = {}
    for a, b in zip(np.concatenate([[0], cut]), np.concatenate([cut, [rz.size]])):
        out[int(rz[a])] = np.stack([ri[a:b], lens[a:b], rv[a:b]], axis=1).ravel().astype(int).tolist()
    return out


def label_boxes(data: dict, scan: str) -> dict:
    """{label value: (box start, box end)} for one scan, from the lesion records."""
    out = {}
    for les in data["lesions"]:
        side = les.get(scan)
        if side and side.get("labels") and len(side["labels"]) == len(side.get("parts", [])):
            for v, part in zip(side["labels"], side["parts"]):
                out[int(v)] = (part["bbox_min"], part["bbox_max"])
    return out


def outline_runs(lab: np.ndarray, boxes: dict | None = None) -> dict:
    """Edge pixels of every outline (a lesion pixel with a neighbour in its slice that is not that lesion), per slice.

    boxes: where each label lies, {label: (start, end)}; without it the whole scan is searched, which is slower.
    """
    if boxes is None:
        boxes = {v: ([s.start for s in sl], [s.stop - 1 for s in sl]) for v, sl in enumerate(ndimage.find_objects(lab), start=1) if sl is not None}
    xs, ys, zs, vs = [], [], [], []
    for v, (lo, hi) in boxes.items():
        sl = tuple(slice(int(a), int(c) + 1) for a, c in zip(lo, hi))
        m = np.pad(lab[sl] == v, ((1, 1), (1, 1), (0, 0)))
        edge = (m & ~ndimage.binary_erosion(m, structure=np.ones((3, 3, 1), bool)))[1:-1, 1:-1, :]
        x, y, z = np.nonzero(edge)
        xs.append(x + sl[0].start), ys.append(y + sl[1].start), zs.append(z + sl[2].start), vs.append(np.full(x.size, v))
    if not xs:
        return {}
    return _runs_by_slice(np.concatenate(xs), np.concatenate(ys), np.concatenate(zs), np.concatenate(vs), lab.shape[0])


def fill_runs(vol: np.ndarray) -> dict:
    """Every non-zero pixel of a small-valued volume, per slice."""
    x, y, z = np.nonzero(vol)
    return _runs_by_slice(x, y, z, vol[x, y, z], vol.shape[0])


class Told(HTTPException):
    """An error reply whose sentence the page can say in its own language (see i18n.M)."""

    def __init__(self, status: int, text):
        if isinstance(text, Exception):
            text = text.args[0] if text.args and isinstance(text.args[0], Msg) else str(text)
        super().__init__(status, str(text))
        self.m = m_of(text)


def build_app(cfg: dict) -> FastAPI:
    app = FastAPI(title="RECIST assistant prototype", docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(Told)
    async def told(request: Request, exc: Told):   # "detail" stays the English sentence; "detail_m" is its key and values
        return JSONResponse({"detail": exc.detail, **({"detail_m": exc.m} if exc.m else {})}, status_code=exc.status_code)
    cases: dict[str, Case] = {}
    jobs: dict[str, dict] = {}
    lock = threading.Lock()  # the case cache and the job table
    gpu = threading.Lock()  # one model job at a time
    segvol = SegVolClient(cfg)
    os.makedirs(cfg["cases_dir"], exist_ok=True)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        """Answer only requests addressed to this machine and, for changes, only those made by this page."""
        host = request.headers.get("host", "")
        name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
        if name not in LOCAL_HOSTS:
            return JSONResponse({"detail": "this server only answers on the local machine"}, status_code=403)
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD") and origin and origin.split("://", 1)[-1] != host:
            return JSONResponse({"detail": "request from another site refused"}, status_code=403)
        return await call_next(request)

    def case_dir(cid: str) -> str:
        if not NAME.fullmatch(cid) or cid in (".", "..") or not os.path.exists(os.path.join(cfg["cases_dir"], cid, "case.json")):
            raise Told(404, M("err.no_case"))
        return os.path.join(cfg["cases_dir"], cid)

    def running(cid: str) -> bool:
        return jobs.get(cid, {}).get("state") == "running"

    def get(cid: str) -> Case:
        path = case_dir(cid)
        with lock:
            if cid not in cases:
                idle = [k for k in cases if not running(k)]
                while len(cases) >= 2 and idle:  # keep at most two cases in memory
                    cases.pop(idle.pop(0))
                cases[cid] = Case(path, cfg)
            return cases[cid]

    def view(c: Case) -> dict:
        """What the page gets: the case record plus the state of its background job."""
        job = jobs.get(c.data["case_id"])
        return dict(c.data, version=c.version, job={k: v for k, v in job.items() if k != "thread"} if job else None, history=history.state(c))

    def busy(cid: str) -> Told:
        job = jobs[cid]
        return Told(409, M("err.busy", step=i18n._msg(job["step_m"]) if job.get("step_m") else job["step"]))

    def start_job(c: Case, kind: str, fn):
        cid = c.data["case_id"]
        with lock:
            if running(cid):
                raise busy(cid)
            job = {"kind": kind, "state": "running", "step": str(M("job.starting")), "step_m": M("job.starting").m, "log": [], "error": None, "started": now(), "finished": None}
            jobs[cid] = job

        def log(msg):
            job["step"], job["step_m"] = str(msg), m_of(msg)   # English, and by key for the page's language
            job["log"].append(f"{datetime.datetime.now().strftime('%H:%M:%S')} {msg}")

        def run():
            try:
                fn(log)
                job["state"] = "done"
            except Exception as e:  # the page shows the message; the full trace goes to the server log
                traceback.print_exc()
                job["error"] = str(e).strip().splitlines()[-1][:500] if str(e).strip() else type(e).__name__
                job["error_m"] = m_of(e.args[0]) if e.args else None
                job["state"] = "error"
                try:
                    c.refresh()  # back to what is on disk
                except Exception:
                    traceback.print_exc()
            finally:
                job["finished"] = now()

        threading.Thread(target=run, daemon=True).start()

    def guarded(c: Case, fn):
        if running(c.data["case_id"]):
            raise busy(c.data["case_id"])
        try:
            return fn()
        except StopIteration:
            raise Told(404, M("err.no_lesion"))
        except (ValueError, RuntimeError) as e:
            raise Told(400, e)

    def changing(c: Case, what, fn, heavy: bool = False):
        """Make a change that Undo can take back. `what` names the change ({"key": ..., ...}), or is a function that
        names it from what fn returned. If fn fails, the case is left as it was."""
        if running(c.data["case_id"]):
            raise busy(c.data["case_id"])
        step = history.begin(c, what if isinstance(what, dict) else {"key": "edit"}, heavy)
        try:
            out = guarded(c, fn)
        except BaseException:
            history.rollback(c, step)
            raise
        history.commit(c, step, what(out) if callable(what) else None)
        return out

    def changing_job(c: Case, kind: str, what: dict, work, before=None, heavy: bool = False):
        """The same for a change that runs in the background: `before` is done at once, `work(log)` as a job."""
        if running(c.data["case_id"]):
            raise busy(c.data["case_id"])
        step = history.begin(c, what, heavy)

        def run(log):
            try:
                work(log)
            except BaseException:
                history.rollback(c, step)
                raise
            history.commit(c, step)
        try:
            if before:
                guarded(c, before)
            start_job(c, kind, run)
        except BaseException:
            history.rollback(c, step)
            raise

    # ------------------------------------------------------------ page and lists

    # The page, its texts and this code belong together, so a running server serves all three as they were when it started:
    # a file edited afterwards reaches nobody until the server is restarted. (Until 2026-12-25 the page was read on every
    # request while texts and code were not, and a half-edited page met an old server.) RECIST_ASSISTANT_DEV=1 reads the page
    # and the texts afresh on each request, for working on them with a server of one's own.
    dev = bool(os.environ.get("RECIST_ASSISTANT_DEV"))
    read_page = lambda: open(os.path.join(HERE, "static", "index.html"), encoding="utf-8").read()
    page = read_page()
    langs = {l: i18n.strings(l) for l in i18n.available()}

    @app.get("/", response_class=HTMLResponse)
    def index():
        return HTMLResponse(read_page() if dev else page, headers={"Cache-Control": "no-store"})

    @app.get("/api/locale/{lang}")
    def locale(lang: str):
        if dev:
            i18n.forget()
            langs.clear(); langs.update({l: i18n.strings(l) for l in i18n.available()})
        if lang not in langs:
            raise HTTPException(404, "no such language")
        return {"lang": lang, "available": sorted(langs), "names": {l: langs[l].get("lang.name", l) for l in langs}, "strings": langs[lang]}

    @app.get("/api/cases")
    def list_cases():
        out = []
        for name in sorted(os.listdir(cfg["cases_dir"])):
            path = os.path.join(cfg["cases_dir"], name, "case.json")
            if os.path.exists(path):
                d = json.load(open(path))
                out.append({"id": name, "label": d["meta"].get("label") or name, "preset": bool(d["meta"].get("preset")), "updated": d.get("updated", d["created"]),
                            "stage": d.get("stage", "lesions"), "category": (d.get("response_preview") or {}).get("category"),
                            "confirmed": d["targets"].get("confirmed", False), "n_lesions": len(d["lesions"])})
        return out

    @app.post("/api/cases")
    def create_case(body: dict = Body(default={})):
        """A new, empty case. With "from" and "keep", one scan of an existing case is carried into it."""
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        cid, n = f"case_{stamp}", 1
        while os.path.exists(os.path.join(cfg["cases_dir"], cid)):
            cid, n = f"case_{stamp}_{n}", n + 1
        path = os.path.join(cfg["cases_dir"], cid)
        data = new_case(path, label=str(body.get("label") or f"Case {stamp[:8]} {stamp[9:11]}:{stamp[11:13]}")[:120])
        src, keep = body.get("from"), body.get("keep")
        if src and keep in SCANS:
            old = get(src)
            if old.data["scans"].get(keep):
                shutil.copyfile(old.path(f"{keep}.nii.gz"), os.path.join(path, f"{keep}.nii.gz"))
                data["scans"][keep] = dict(old.data["scans"][keep], loaded_at=now())
                data["stage"] = "scans"
                data["events"].append({"at": now(), "what": f"{keep} scan taken from case {src}"})
                recompute(data)
                json.dump(data, open(os.path.join(path, "case.json"), "w"), indent=1)
        return view(get(cid))

    @app.delete("/api/case/{cid}")
    def remove_case(cid: str):
        path = case_dir(cid)
        if json.load(open(os.path.join(path, "case.json")))["meta"].get("preset"):
            raise Told(400, M("err.example_delete"))
        with lock:
            if running(cid):
                raise Told(409, M("err.busy_plain"))
            cases.pop(cid, None)
            jobs.pop(cid, None)
        shutil.rmtree(path)
        return {"deleted": cid}

    @app.get("/api/case/{cid}")
    def case(cid: str):
        return view(get(cid))

    @app.get("/api/case/{cid}/job")
    def job(cid: str):
        case_dir(cid)
        j = jobs.get(cid)
        return {"job": j, "version": cases[cid].version if cid in cases else None}

    # ------------------------------------------------------------ image data for the page

    def z_range(c: Case, scan: str, z0: int, z1: int):
        if scan not in c.vol:
            raise Told(404, M("err.not_loaded." + scan) if scan in SCANS else "no such scan")
        nz = c.vol[scan].shape[2]
        if not (0 <= z0 < z1 <= nz) or z1 - z0 > MAX_BLOCK_SLICES:
            raise HTTPException(400, "bad slice range")
        return z0, z1

    def binary(data: bytes) -> Response:
        return Response(_gzip(data), media_type="application/octet-stream",
                        headers={"Content-Encoding": "gzip", "Cache-Control": "private, max-age=86400"})

    @app.get("/api/case/{cid}/volume/{scan}")
    def volume(cid: str, scan: str, z0: int, z1: int):
        """Slices z0..z1-1 as 16-bit values, all low bytes first and then all high bytes (that packs better)."""
        c = get(cid)
        z0, z1 = z_range(c, scan, z0, z1)
        a = sitk.GetArrayViewFromImage(c.vol[scan].img)[z0:z1]
        a16 = np.clip(np.rint(a), -32768, 32767).astype("<i2")
        return binary(np.ascontiguousarray(a16.view(np.uint8).reshape(-1, 2).T).tobytes())

    @app.get("/api/case/{cid}/change")
    def change(cid: str, z0: int, z1: int):
        """Aligned follow-up minus baseline for slices z0..z1-1 of the baseline grid, one signed byte per pixel in steps of 4 HU.

        Lightly smoothed in the slice plane for display; the stored subtraction.nii.gz is not smoothed.
        """
        c = get(cid)
        z0, z1 = z_range(c, "baseline", z0, z1)
        sub = c.subtraction
        if sub is None:
            raise Told(404, M("err.not_aligned"))
        d = ndimage.gaussian_filter(sub[:, :, z0:z1].astype(np.float32), sigma=(1.0, 1.0, 0.0))
        q = np.where(np.abs(d) >= CHANGE_FLOOR_HU, np.clip(np.rint(d / CHANGE_STEP_HU), -127, 127), 0).astype(np.int8)
        return binary(np.ascontiguousarray(q.transpose(2, 1, 0)).tobytes())

    @app.get("/api/case/{cid}/fitted")
    def fitted(cid: str, z0: int, z1: int):
        """The follow-up scan reshaped by the alignment onto slices z0..z1-1 of the baseline grid: every place of a slice lies where it
        lies at baseline. 16-bit values packed like /volume; -32768 where the follow-up scan shows nothing. For looking, not for measuring.
        """
        c = get(cid)
        z0, z1 = z_range(c, "baseline", z0, z1)
        if not c.data.get("registration") or not c.tx or "followup" not in c.vol:
            raise Told(404, M("err.not_aligned"))
        w = sitk.Resample(c.vol["followup"].img, c.vol["baseline"].img[:, :, z0:z1], c.tx["b2f"], sitk.sitkLinear, -32768.0, sitk.sitkFloat32)
        a16 = np.clip(np.rint(sitk.GetArrayViewFromImage(w)), -32768, 32767).astype("<i2")
        return binary(np.ascontiguousarray(a16.view(np.uint8).reshape(-1, 2).T).tobytes())

    @app.get("/api/case/{cid}/outlines")
    def outlines(cid: str):
        """Lesion outlines of both scans, as runs of pixels per slice."""
        c = get(cid)
        with c.lock:
            out = {"version": c.version, "baseline": {}, "followup": {}}
            for k in SCANS:
                if k in c.lab:
                    out[k] = outline_runs(c.lab[k], label_boxes(c.data, k))
        return JSONResponse(out, headers={"Cache-Control": "no-store"})

    @app.get("/api/case/{cid}/lesionchange")
    def lesion_change(cid: str):
        """The lesion-change map on the baseline grid (1 baseline only, 2 both, 3 follow-up only), as runs of pixels per slice."""
        c = get(cid)
        with c.lock:
            ch = mask_change(c)
            return JSONResponse({"version": c.version, "runs": fill_runs(ch) if ch is not None else {}}, headers={"Cache-Control": "no-store"})

    @app.get("/api/case/{cid}/alignview")
    def align_view(cid: str):
        """Pictures for checking the alignment by eye: the skeleton of each scan from the front and from the side, in
        the baseline scan's frame. One byte per pixel: 0 = the scan has no data there, 1 to 255 = how dense the bone is."""
        c = get(cid)
        with c.lock:
            reg = c.data.get("registration")
            if not reg or not c.tx or not all(k in c.vol for k in SCANS):
                raise Told(404, M("err.not_aligned"))
            key = reg.get("computed_at") or c.data.get("created")
            cached = getattr(c, "_views", None)
            if not cached or cached[0] != key:
                v = skeleton_views(c.vol["baseline"].img, c.vol["followup"].img, c.tx["b2f"])
                out = {"key": key, "spacing_mm": v["spacing_mm"], "rows": v["rows"]}
                for view in ("front", "side"):
                    h, w = v[view]["baseline"].shape
                    out[view] = {"w": w, "h": h, **{k: base64.b64encode(v[view][k].tobytes()).decode("ascii") for k in SCANS}}
                c._views = cached = (key, out)
            return JSONResponse(cached[1], headers={"Cache-Control": "no-store"})

    def point_tables(c):
        """The tables of where the alignment puts any place of one scan in the other (register.point_map), made once per alignment."""
        reg = c.data.get("registration")
        if not reg or not c.tx or not all(k in c.vol for k in SCANS):
            raise Told(404, M("err.not_aligned"))
        key = reg.get("computed_at") or c.data.get("created")
        cached = getattr(c, "_pmap", None)
        if not cached or cached[0] != key:
            b, f, rigid = c.vol["baseline"].img, c.vol["followup"].img, _rigid_part(c.tx["b2f"])
            meta, data = {"key": key}, {}
            for name, tx, rig, src, dst in (("followup", c.tx["b2f"], rigid, b, f), ("baseline", c.tx["f2b"], rigid.GetInverse(), f, b)):
                pm = point_map(tx, src, dst)
                meta[name] = {"n": pm["n"], "step": pm["step"], "scale": pm["scale"], "bones": index_matrix(rig, src, dst)}
                data[name] = pm["data"].astype("<i2").tobytes()
            c._pmap = cached = (key, meta, data)
        return cached

    @app.get("/api/case/{cid}/pointmap")
    def point_maps(cid: str):
        """Where the alignment puts any place of one scan in the other, for the page to look up while the pointer moves.
        "followup": for places of the baseline scan, their voxel position in the follow-up scan; "baseline": the other
        way round. Each says how its table is laid out ("n" nodes along x, y, z; "step" voxels from one node to the
        next; positions are stored times "scale") and gives "bones", the 3 x 4 matrix of the rigid part alone. The
        tables themselves come from /pointmap/{scan}."""
        c = get(cid)
        with c.lock:
            return JSONResponse(point_tables(c)[1], headers={"Cache-Control": "no-store"})

    @app.get("/api/case/{cid}/pointmap/{scan}")
    def point_map_table(cid: str, scan: str):
        """One table of /pointmap: int16, little-endian, three numbers (x, y, z) per node, ordered level by level, row by row.
        The header X-Alignment says which alignment it belongs to (the "key" of /pointmap, URL-encoded)."""
        c = get(cid)
        if scan not in SCANS:
            raise HTTPException(404, "no such scan")
        with c.lock:
            cached = point_tables(c)
            return Response(cached[2][scan], media_type="application/octet-stream", headers={"Cache-Control": "no-store", "X-Alignment": quote(str(cached[0]), safe="")})

    @app.get("/api/case/{cid}/mappoint")
    def map_one_point(cid: str, scan: str, x: float, y: float, z: float):
        """Where the alignment puts one place of a scan in the other scan, worked out exactly (not from the table)."""
        c = get(cid)
        with c.lock:
            if scan not in SCANS or not c.tx or not all(k in c.vol for k in SCANS):
                raise Told(404, M("err.not_aligned"))
            to = "followup" if scan == "baseline" else "baseline"
            q = map_point(c.tx["b2f" if scan == "baseline" else "f2b"], c.vol[scan].img, c.vol[to].img, [x, y, z])
            return {"scan": to, "x": float(q[0]), "y": float(q[1]), "z": float(q[2])}

    @app.get("/api/case/{cid}/slice")
    def slice_picture(cid: str, scan: str, z: int, window: str = "soft", overlay: int = 1, selected: str = "", fmt: str = "png"):
        """One slice as a picture, drawn by the server.

        The page asks for a small grey JPEG (fmt=jpg) as a stand-in until that part of the scan has arrived.
        """
        if scan not in ("baseline", "followup", "subtraction"):
            raise HTTPException(400, "bad scan")
        c = get(cid)
        if ("baseline" if scan == "subtraction" else scan) not in c.vol or (scan == "subtraction" and c.subtraction is None):
            raise HTTPException(404, "not loaded")
        with c.lock:
            rgb = slice_rgb(c, scan, z, window, bool(overlay) and fmt != "jpg", selected or None)
        buf = io.BytesIO()
        if fmt == "jpg":
            Image.fromarray(rgb[:, :, 0] if scan != "subtraction" else rgb).save(buf, format="JPEG", quality=65)
        else:
            Image.fromarray(rgb).save(buf, format="PNG", compress_level=1)
        return Response(buf.getvalue(), media_type="image/jpeg" if fmt == "jpg" else "image/png", headers={"Cache-Control": "private, max-age=600"})

    @app.get("/favicon.ico")
    def favicon():
        return Response(status_code=204)

    # ------------------------------------------------------------ loading scans

    def upload_dir(cid: str, scan: str) -> str:
        if scan not in SCANS:
            raise HTTPException(400, "bad scan")
        return os.path.join(case_dir(cid), f"upload_{scan}")

    @app.delete("/api/case/{cid}/upload/{scan}")
    def upload_reset(cid: str, scan: str):
        shutil.rmtree(upload_dir(cid, scan), ignore_errors=True)
        return {"ok": True}

    @app.put("/api/case/{cid}/upload/{scan}/{n}")
    async def upload(cid: str, scan: str, n: int, request: Request, name: str = ""):
        """One file of a scan, sent as the request body. The file name on disk is chosen here, not by the sender."""
        folder = upload_dir(cid, scan)
        if not 0 <= n < MAX_UPLOAD_FILES:
            raise Told(400, M("err.too_many_files"))
        low = name.lower()
        ext = next((e for e in (".nii.gz", ".nii", ".zip") if low.endswith(e)), ".dcm")
        os.makedirs(folder, exist_ok=True)
        used = sum(os.path.getsize(os.path.join(folder, f)) for f in os.listdir(folder))
        path, size = os.path.join(folder, f"f{n:05d}{ext}"), 0
        with open(path, "wb") as fh:
            async for chunk in request.stream():
                size += len(chunk)
                if used + size > MAX_UPLOAD_BYTES:
                    fh.close()
                    os.remove(path)
                    raise Told(413, M("err.too_large"))
                fh.write(chunk)
        return {"stored": size}

    @app.post("/api/case/{cid}/scan/{scan}")
    def load_scan(cid: str, scan: str, body: dict = Body(default={})):
        """Put a scan into a panel: from the files just sent, or from a path on this computer. Aligns when both are there."""
        folder = upload_dir(cid, scan)
        c = get(cid)
        if c.data["meta"].get("preset"):
            raise Told(400, M("err.example_change"))
        if body.get("path"):
            source = os.path.expanduser(str(body["path"]).strip())
            if not os.path.exists(source):
                raise Told(400, M("err.nothing_at", path=source))
            shown = source
        else:
            files = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
            if not files:
                raise Told(400, M("err.no_files"))
            single = len(files) == 1 and not files[0].endswith(".dcm")
            source = os.path.join(folder, files[0]) if single else folder
            shown = str(body.get("name") or files[0])[:200]
        meta = {"original_name": os.path.basename(shown.rstrip("/"))}
        if body.get("slice_thickness"):
            meta["slice_thickness"] = float(body["slice_thickness"])

        def work(log):
            try:
                step_scan(c, scan, source, meta=meta, log=log)
                history.clear(c)   # what could be undone belonged to the scan that was replaced
                with c.lock:
                    names = [(c.data["scans"][k] or {}).get("meta", {}).get("original_name") for k in SCANS]
                    if all(names):
                        c.data["meta"]["label"] = f"{names[0]} vs {names[1]}"[:120]
                    c.save()
            finally:
                shutil.rmtree(folder, ignore_errors=True)
            if all(k in c.vol for k in SCANS):
                step_align(c, log=log)
        start_job(c, "scan", work)
        return view(c)

    # ------------------------------------------------------------ alignment and lesions

    @app.post("/api/case/{cid}/align")
    def align(cid: str, body: dict = Body(default={})):
        """Align again, taking into account what the user did: "place" = the follow-up skeleton was dragged by
        shift_mm [x, y, z] on the Alignment tab (with "suggestion": true, the position the tool suggested is taken
        instead); "clear" = back to the automatic alignment; "deformable" switches the soft-tissue step; "refine":
        false uses a placed position exactly, without the tool adjusting it; "add" / "remove" a marked place."""
        c = get(cid)
        if not all(k in c.vol for k in SCANS):
            raise Told(400, M("err.need_both"))
        add = body.get("add")
        if add:
            for k in SCANS:
                p = add.get(k)
                if not (isinstance(p, list) and len(p) == 3 and all(0 <= float(v) <= s for v, s in zip(p, c.vol[k].shape))):
                    raise Told(400, M("err.mark_outside"))
        place = body.get("place")

        def record():
            set_align_hints(c, add=add, remove=body.get("remove"), clear=bool(body.get("clear")), deformable=body.get("deformable"), refine=body.get("refine"))
            if place:
                if not (isinstance(place, dict) and isinstance(place.get("shift_mm"), list)):
                    raise ValueError("place needs shift_mm: three distances in millimetres")
                place_followup(c, place["shift_mm"], suggestion=bool(place.get("suggestion")))

        def work(log):
            with gpu:
                step_align(c, log=log, client=segvol)
        changing_job(c, "align", {"key": "align"}, work, before=record, heavy=True)
        return view(c)

    @app.post("/api/case/{cid}/find")
    def find(cid: str, body: dict = Body(default={})):
        c = get(cid)
        region = body.get("region", "both")
        if region not in TASKS:
            raise HTTPException(400, "bad region")
        if not c.tx:
            raise Told(400, M("err.align_first"))

        def work(log):
            log(M("job.gpu_wait"))
            with gpu:
                step_lesions(c, region=region, log=log, client=segvol)
        changing_job(c, "lesions", {"key": "find"}, work)
        return view(c)

    @app.post("/api/case/{cid}/lesion/{lid}")
    def edit(cid: str, lid: str, changes: dict = Body(...)):
        c = get(cid)
        changing(c, {"key": "edit", "id": lid}, lambda: update_lesion(c, lid, changes))
        return view(c)

    @app.delete("/api/case/{cid}/lesion/{lid}")
    def remove(cid: str, lid: str):
        c = get(cid)
        changing(c, {"key": "delete", "id": lid}, lambda: delete_lesion(c, lid))
        return view(c)

    @app.post("/api/case/{cid}/link")
    def link(cid: str, body: dict = Body(...)):
        c = get(cid)
        lid = changing(c, {"key": "link", "a": str(body.get("a")), "b": str(body.get("b"))}, lambda: link_lesions(c, str(body.get("a")), str(body.get("b"))))
        return {"lesion": lid, "case": view(c)}

    @app.post("/api/case/{cid}/unlink")
    def unlink(cid: str, body: dict = Body(...)):
        c = get(cid)
        changing(c, {"key": "unlink", "id": str(body.get("lesion"))}, lambda: unlink_lesion(c, str(body.get("lesion"))))
        return view(c)

    @app.post("/api/case/{cid}/box")
    def box(cid: str, body: dict = Body(...)):
        c = get(cid)
        if body.get("scan") not in SCANS:
            raise HTTPException(400, "bad scan")

        def do():
            with gpu:
                return add_box(c, segvol, body["scan"], int(body["z"]), float(body["x0"]), float(body["y0"]), float(body["x1"]), float(body["y1"]),
                               lesion_type=body.get("type", "non-node"), organ=body.get("organ") or "other", lesion_id=body.get("lesion_id") or None)
        lid = changing(c, lambda out: {"key": "box", "id": out}, do)
        return {"lesion": lid, "case": view(c)}

    @app.post("/api/case/{cid}/measure")
    def measure(cid: str, body: dict = Body(...)):
        """A diameter drawn by hand: for the lesion named, or as a new lesion. No model is involved."""
        c = get(cid)
        if body.get("scan") not in SCANS:
            raise HTTPException(400, "bad scan")
        lid = changing(c, lambda out: {"key": "measure", "id": out}, lambda: measure_by_hand(c, body["scan"], body.get("z"), body.get("p0"), body.get("p1"), lesion_id=body.get("lesion_id") or None,
                                                 lesion_type=body.get("type", "non-node"), organ=body.get("organ") or "other", axis=body.get("axis") or None,
                                                 part=body.get("part")))
        return {"lesion": lid, "case": view(c)}

    @app.post("/api/case/{cid}/measure/clear")
    def measure_clear(cid: str, body: dict = Body(...)):
        """Back to the tool's own measurement of a lesion on one scan."""
        c = get(cid)
        changing(c, {"key": "measure_clear", "id": str(body.get("lesion"))}, lambda: clear_by_hand(c, str(body.get("lesion")), str(body.get("scan"))))
        return view(c)

    @app.post("/api/case/{cid}/confirm")
    def confirm(cid: str, body: dict = Body(...)):
        c = get(cid)
        who = (body.get("physician") or "").strip()
        if not who:
            raise Told(400, M("err.name_needed"))
        changing(c, {"key": "confirm"}, lambda: confirm_targets(c, who))
        return view(c)

    @app.post("/api/case/{cid}/reopen")
    def reopen(cid: str):
        c = get(cid)

        def do():
            with c.lock:
                c.data["targets"].update(confirmed=False, confirmed_by=None, confirmed_at=None)
                c.data["events"].append({"at": now(), "what": "confirmation withdrawn"})
                recompute(c.data)
                c.save()
        changing(c, {"key": "reopen"}, do)
        return view(c)

    @app.post("/api/case/{cid}/undo")
    def undo(cid: str):
        """Take back the newest change to the case (an edit of a lesion, a measurement, a confirmation, a new alignment...)."""
        c = get(cid)
        what = guarded(c, lambda: history.undo(c))
        return {"what": what, "case": view(c)}

    @app.post("/api/case/{cid}/redo")
    def redo(cid: str):
        """Make the change that was last undone again."""
        c = get(cid)
        what = guarded(c, lambda: history.redo(c))
        return {"what": what, "case": view(c)}

    @app.get("/api/case/{cid}/report.pdf")
    def report(cid: str, lang: str = "en"):
        c = get(cid)
        if c.data.get("stage") != "lesions":
            raise Told(400, M("err.no_report"))
        with c.lock:
            c.save()
            path = write_report(c.dir, lang if lang in i18n.available() else "en")
        return FileResponse(path, media_type="application/pdf", filename=f"{cid}_report.pdf")

    @app.on_event("shutdown")
    def stop():
        segvol.close()

    return app
