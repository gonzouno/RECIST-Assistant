"""Undo and redo of the changes made to a case.

Before a change, the files it can alter are copied to <case>/history/<n>/. Undo puts the newest copy back and
keeps what it replaces, so that Redo can bring the change back. A change to the alignment also keeps the alignment
files, which are large, so only a few of those are kept. Loading another scan starts a new history.

The list of events in the case record is never taken back: after an undo it still says what was done, followed by
the fact that it was undone.
"""
from __future__ import annotations

import json
import os
import shutil

from .i18n import M
from .pipeline import Case, now

LIGHT = ("case.json", "baseline_lesions.nii.gz", "followup_lesions.nii.gz", "mask_change.nii.gz")   # what an edit of a lesion can alter
HEAVY = ("reg_b2f.h5", "reg_f2b.h5", "subtraction.nii.gz")                                          # what a new alignment alters besides
MAX_STEPS = 30   # how many changes can be undone
MAX_HEAVY = 3    # how many of them may be changes of the alignment (about 150 MB of files each)

# what a step is called in the list of events (the page has its own words, by key, in the locale files)
WORDS = {"delete": "lesion {id} deleted", "edit": "lesion {id} changed", "link": "lesions {a} and {b} joined", "unlink": "lesion {id} split into its two scans",
         "box": "outline drawn for {id}", "measure": "diameter drawn by hand for {id}", "measure_clear": "back to the tool's measurement of {id}",
         "confirm": "targets confirmed", "reopen": "confirmation withdrawn", "find": "lesions found by the tool", "align": "alignment changed"}


def describe(what: dict) -> str:
    try:
        return WORDS.get(what.get("key"), str(what.get("key"))).format(**what)
    except (KeyError, IndexError):
        return str(what.get("key"))


def _dir(case: Case, n: int | None = None) -> str:
    return case.path("history") if n is None else os.path.join(case.path("history"), str(int(n)))


def _index(case: Case) -> dict:
    path = os.path.join(_dir(case), "index.json")
    if os.path.exists(path):
        return json.load(open(path))
    return {"undo": [], "redo": [], "next": 1}


def _write(case: Case, idx: dict):
    os.makedirs(_dir(case), exist_ok=True)
    tmp = os.path.join(_dir(case), "index.json.tmp")
    json.dump(idx, open(tmp, "w"), indent=1)
    os.replace(tmp, os.path.join(_dir(case), "index.json"))
    case._history = {k: (idx[k][-1]["what"] if idx[k] else None) for k in ("undo", "redo")}


def _signature(case: Case, names) -> dict:
    out = {}
    for name in names:
        try:
            st = os.stat(case.path(name))
            out[name] = [st.st_size, st.st_mtime_ns]
        except FileNotFoundError:
            out[name] = None
    return out


def _snapshot(case: Case, idx: dict, what: dict, heavy: bool) -> dict:
    """Copy the files as they are now. The step is not in either list yet."""
    n = idx["next"]
    idx["next"] = n + 1
    names = list(LIGHT + (HEAVY if heavy else ()))
    os.makedirs(_dir(case, n), exist_ok=True)
    present = [name for name in names if os.path.exists(case.path(name))]
    for name in present:
        shutil.copyfile(case.path(name), os.path.join(_dir(case, n), name))
    return {"n": n, "what": what, "at": now(), "heavy": bool(heavy), "names": names, "present": present, "signature": _signature(case, names)}


def _drop(case: Case, step: dict):
    shutil.rmtree(_dir(case, step["n"]), ignore_errors=True)


def _put_back(case: Case, step: dict):
    for name in step["names"]:
        if name in step["present"]:
            tmp = case.path(name + ".restoring")
            shutil.copyfile(os.path.join(_dir(case, step["n"]), name), tmp)
            os.replace(tmp, case.path(name))
        elif os.path.exists(case.path(name)):
            os.remove(case.path(name))


def state(case: Case) -> dict:
    """{"undo": what the newest step that can be undone was, or None, "redo": the same for redo}."""
    with case.lock:
        if getattr(case, "_history", None) is None:
            idx = _index(case)
            case._history = {k: (idx[k][-1]["what"] if idx[k] else None) for k in ("undo", "redo")}
        return case._history


def begin(case: Case, what: dict, heavy: bool = False) -> dict:
    """Call before a change. Returns the step to hand to commit() when the change is done, or to rollback() if it failed."""
    with case.lock:
        idx = _index(case)
        step = _snapshot(case, idx, what, heavy)
        _write(case, idx)
        return step


def commit(case: Case, step: dict, what: dict | None = None) -> bool:
    """The change is done: it becomes the newest step that can be undone. Nothing is kept if nothing was altered."""
    with case.lock:
        if _signature(case, step["names"]) == step["signature"]:
            _drop(case, step)
            return False
        idx = _index(case)
        for old in idx["redo"]:   # a new change ends the chance to redo what was undone before it
            _drop(case, old)
        idx["redo"] = []
        if what:
            step["what"] = what
        idx["undo"].append(step)
        while len(idx["undo"]) > MAX_STEPS or sum(s["heavy"] for s in idx["undo"]) > MAX_HEAVY:
            _drop(case, idx["undo"].pop(0))
        _write(case, idx)
        return True


def rollback(case: Case, step: dict):
    """The change failed part-way: the case goes back to what it was before it."""
    with case.lock:
        if _signature(case, step["names"]) != step["signature"]:
            _put_back(case, step)
            case.refresh(alignment=step["heavy"])
        _drop(case, step)


def _swap(case: Case, take: str, give: str, verb: str) -> dict:
    with case.lock:
        idx = _index(case)
        if not idx[take]:
            raise ValueError(M("err.nothing." + take))
        step = idx[take].pop()
        other = _snapshot(case, idx, step["what"], step["heavy"])   # what is on screen now, so that the opposite button can bring it back
        events = list(case.data.get("events", []))
        _put_back(case, step)
        case.refresh(alignment=step["heavy"])
        case.data["events"] = events + [{"at": now(), "what": f"{verb}: {describe(step['what'])}"}]
        case.save()
        _drop(case, step)
        idx[give].append(other)
        while sum(s["heavy"] for s in idx[give]) > MAX_HEAVY:
            _drop(case, idx[give].pop(0))
        _write(case, idx)
        return step["what"]


def undo(case: Case) -> dict:
    """Take back the newest change. Returns what it was."""
    return _swap(case, "undo", "redo", "undone")


def redo(case: Case) -> dict:
    """Make the change that was last undone again. Returns what it was."""
    return _swap(case, "redo", "undo", "done again")


def clear(case: Case):
    """Forget everything (a scan was replaced, so the earlier states no longer fit the case)."""
    with case.lock:
        shutil.rmtree(_dir(case), ignore_errors=True)
        case._history = {"undo": None, "redo": None}
