"""Drive the review page with a real browser and a real mouse, and check what it does.

Usage: check_page.py view            scrolling, zoom, moving, brightness, overlays, selecting (on an example; changes nothing)
       check_page.py load            a new case from own files: NIfTI by path, NIfTI by upload, DICOM zip, DICOM files
       check_page.py align           the Alignment tab: skeleton pictures, dragging the follow-up scan into place, what Apply may change, the tool's suggestion
       check_page.py measure [boxes.json]   measuring by hand: dragging the ends of a diameter, the ruler, a lesion that is only a
                                     line (on a copy of an example; no graphics card). With boxes.json: also a whole read done
                                     by hand on a new case, drawing the dataset radiologist's reported diameters with the mouse
       check_page.py pairing         'Scroll together' by soft tissue, by bones or off, and what the slice lines on the Alignment tab say
                                     (on patient 7; changes nothing)
       check_page.py point           pairing the two scans at the place under the mouse pointer, the cross that marks that place in
                                     the other scan, a click to bring the other scan to it (on patient 7; changes nothing)
       check_page.py fitted          the follow-up reshaped onto the baseline slice, shown in the baseline panel: the switch and key F,
                                     what the picture holds, that nothing else on the page moves (on patient 7; changes nothing)
       check_page.py undo            Undo and Redo: a deleted lesion, a changed target, Ctrl+Z, a move on the Alignment tab, a new
                                     alignment (on a copy of an example)
       check_page.py lesions <boxes.json>   find lesions, drag boxes, match by hand, re-align, confirm (uses the graphics card;
                                     boxes.json comes from target_boxes.py)
The server must be running on 127.0.0.1:8765. To use another server, set CHECK_URL and CHECK_CASES (its cases folder).
"""
import glob, json, os, re, sys, tempfile, time, zipfile
from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pairs import pairs, DERIVED_DICOM

URL = os.environ.get("CHECK_URL", "http://127.0.0.1:8765")
mode = sys.argv[1]
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("  ok   " if ok else "  FAIL ") + name + (f"  [{detail}]" if detail != "" else ""), flush=True)


SHOWN = "() => window.RA && RA.S.data && ['baseline','followup'].every(k => !RA.S.data.scans[k] || RA.PANES[k].shown === RA.S.view[k].z)"
LOADED = "() => ['baseline','followup'].every(k => !RA.S.data.scans[k] || (RA.V[k].key && RA.V[k].blocks.size >= Math.ceil(RA.V[k].nz / 8)))"
IDLE = "() => RA.S.data && !(RA.S.data.job && RA.S.data.job.state === 'running')"
TO_CLIENT = """([k, x, y]) => { const cv = RA.PANES[k].cv, r = cv.getBoundingClientRect(), g = geom(k);
  return [r.left + (g.ox + (x + 0.5) * g.kx) * r.width / cv.width, r.top + (g.oy + (y + 0.5) * g.ky) * r.height / cv.height]; }"""
SPOT = """([k, x, y]) => { const cv = RA.PANES[k].cv, g = geom(k); return [(g.ox + (x + 0.5) * g.kx) / cv.width, (g.oy + (y + 0.5) * g.ky) / cv.height]; }"""   # where a voxel is on its panel, as fractions of the panel
COLOURED = """(k) => { const cv = RA.PANES[k].cv, d = cv.getContext('2d').getImageData(0, 0, cv.width, cv.height).data; let n = 0;
  for (let i = 0; i < d.length; i += 4) if (Math.abs(d[i] - d[i + 1]) > 40 || Math.abs(d[i + 2] - d[i + 1]) > 40) n++; return n; }"""


def RA_OPEN(pg):
    return pg.evaluate("() => RA.AL.open")


def state(pg, expr):
    return pg.evaluate(f"() => ({expr})")


def settle(pg, ms=250):
    pg.wait_for_function(SHOWN, timeout=120000)
    pg.wait_for_timeout(ms)


def centre(pg, k):
    b = pg.locator(f"#cv_{k}").bounding_box()
    return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2


AL_LINES = """() => { const out = {}, D = RA.AL.data;   // where the slice lines should be (from the numbers the server sent) and what is drawn there
  for (const n of ['front', 'side']) { const cv = document.getElementById('av_' + n), k = cv.width / D[n].w, ctx = cv.getContext('2d'), o = {};
    for (const scan of ['baseline', 'followup']) { const y = (D.rows[scan][0] + D.rows[scan][1] * RA.S.view[scan].z + 0.5) * k, row = ctx.getImageData(0, Math.round(y - 0.5), cv.width, 1).data;
      let lit = 0; for (let i = 0; i < row.length; i += 4) if (row[i] > 150 || row[i + 1] > 150) lit++;
      o[scan] = { y: y / k, lit: lit / cv.width, z: RA.S.view[scan].z }; }
    o.box = D[n].box; o.h = D[n].h; out[n] = o; }
  out.rows = D.rows; out.nz = { baseline: RA.S.data.scans.baseline.size[2], followup: RA.S.data.scans.followup.size[2] }; return out; }"""


COMPAT = """() => ({ badge: document.getElementById('compatBadge').textContent, cls: document.getElementById('compatBadge').className, skipped: document.getElementById('compatSkipped').textContent,
  fine: (() => { const d = document.querySelector('#compat details.cffine'); return d ? { open: d.open, line: d.querySelector('summary').textContent, names: getComputedStyle(d.querySelector('.cfnames')).display !== 'none', rows: [...d.querySelectorAll('.cf')].map(e => e.dataset.item) } : null; })(),
  order: [...document.querySelectorAll('#compat > .cf, #compat > details')].map(e => e.dataset.level || 'fine'),
  height: Math.round(document.getElementById('secCompat').getBoundingClientRect().height), list: Math.round(document.getElementById('lesions').getBoundingClientRect().height), win: innerHeight,
  rows: [...document.querySelectorAll('#compat .cf')].map(e => ({ item: e.dataset.item, level: e.dataset.level, tag: (e.querySelector('.cftag') || {}).textContent || '', why: (e.querySelector('.cfwhy') || {}).textContent || '' })) })"""


def view(pg):
    pg.goto(f"{URL}/?case={os.environ.get('CHECK_VIEW_CASE', 'p008_abdomen_reviewed')}")
    pg.wait_for_function(SHOWN, timeout=120000)
    pg.wait_for_function(LOADED, timeout=300000)
    check("the comparison panel is open without a click", state(pg, "document.getElementById('detCompat').open && [...document.querySelectorAll('#compat .cf')].filter(e => e.offsetParent !== null).length >= 4"),
          state(pg, "document.getElementById('compatBadge').textContent"))
    cp = pg.evaluate(COMPAT)
    check("with nothing found the count says so in words, and names what the tool did not check instead of counting it as a note",
          cp["badge"] == "no problems found" and "lv-ok" in cp["cls"] and cp["skipped"] == "not checked: contrast phase" and "(s)" not in cp["badge"], f"{cp['badge']} | {cp['skipped']}")
    skipped = pg.evaluate("() => [...document.querySelectorAll('#compat .cf-unchecked')].map(e => e.textContent)")
    check("what the tool does not check has its own line, saying so and what to do about it",
          len(skipped) == 1 and skipped[0].startswith("Contrast phase: not checked by the tool. Check by eye"), skipped)
    check("with nothing above them, the things that are fine are shown in full, under a heading that counts them",
          cp["fine"] and cp["fine"]["open"] and cp["fine"]["line"].startswith("Checked and fine (%d)" % len(cp["fine"]["rows"])) and not cp["fine"]["names"] and len(cp["fine"]["rows"]) >= 5, cp["fine"])
    pg.click("#compatBadge"); pg.wait_for_timeout(200)
    check("a click on the count leaves the list open", state(pg, "document.getElementById('detCompat').open"))
    pg.click("#detCompat summary > span:first-child"); pg.wait_for_timeout(200); folded = not state(pg, "document.getElementById('detCompat').open")
    pg.click("#compatBadge"); pg.wait_for_timeout(200)
    check("the heading folds the list away, and a click on the count opens it again", folded and state(pg, "document.getElementById('detCompat').open"))
    check("the alignment verdict is shown in plain words", state(pg, "document.getElementById('alignBadge').textContent") == "lined up" and state(pg, "document.getElementById('alignBar').hidden"),
          state(pg, "document.getElementById('alignBadge').textContent"))
    pg.click("#tabAlign"); pg.wait_for_function(AL_READY, timeout=120000); pg.wait_for_timeout(300)
    c = pg.evaluate(AL_COLOURS)
    check("the Alignment tab shows the skeleton pictures for an example", all(c[n]["white"] > c[n]["magenta"] + c[n]["green"] for n in ("front", "side")) and text(pg, "avVerdict") == "Lined up", c)
    # the slice that is open on the Scans tab is marked on both pictures
    L = pg.evaluate(AL_LINES)
    ends = {s_: (L["rows"][s_][0], L["rows"][s_][0] + L["rows"][s_][1] * (L["nz"][s_] - 1)) for s_ in ("baseline", "followup")}
    fits = {s_: (round(max(ends[s_]) - (L["front"]["box"][s_][3] - 1), 1), round(min(ends[s_]) - L["front"]["box"][s_][1], 1)) for s_ in ("baseline", "followup")}
    # the baseline scan stands upright in its own pictures; the follow-up scan may be tilted, so its corners reach a little beyond the middle of its first and last slice, equally at both ends
    check("the first and last slice of each scan lie where that scan begins and ends in the pictures", all(abs(v) <= 1 for v in fits["baseline"]) and abs(sum(fits["followup"])) <= 1 and max(abs(v) for v in fits["followup"]) <= 10,
          f"picture rows of 2 mm: baseline off by {fits['baseline']}, follow-up by {fits['followup']} (tilted scan: its corners overhang)")
    check("a line across each picture marks the slice that is open on the Scans tab, for the baseline and for the follow-up scan",
          all(L[n][s_]["lit"] > 0.9 for n in ("front", "side") for s_ in ("baseline", "followup")), {n: {s_: round(L[n][s_]["lit"], 2) for s_ in ("baseline", "followup")} for n in ("front", "side")})
    gap = abs(L["front"]["baseline"]["y"] - L["front"]["followup"]["y"]) * state(pg, "RA.AL.data.spacing_mm")
    check("in this lined-up example the two lines are at the same height or nearly so", gap <= 10, f"baseline slice {L['front']['baseline']['z'] + 1}, follow-up slice {L['front']['followup']['z'] + 1}, {gap:.0f} mm apart in the picture")
    b = pg.locator("#av_side").bounding_box(); pg.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
    for _ in range(3):
        pg.mouse.wheel(0, 100)
    pg.wait_for_timeout(300)
    M = pg.evaluate(AL_LINES); step = abs(L["rows"]["baseline"][1])
    check("the wheel over a picture moves the line three slices down, and the follow-up line with it to its aligned slice",
          abs((M["side"]["baseline"]["y"] - L["side"]["baseline"]["y"]) - 3 * step) < 0.01 and abs(M["side"]["baseline"]["z"] - L["side"]["baseline"]["z"]) == 3
          and M["side"]["followup"]["z"] == state(pg, "RA.S.data.slice_map[RA.S.view.baseline.z]") and M["side"]["baseline"]["lit"] > 0.9,
          f"slice {L['side']['baseline']['z'] + 1} -> {M['side']['baseline']['z'] + 1}, line {M['side']['baseline']['y'] - L['side']['baseline']['y']:+.1f} rows; follow-up slice {M['side']['followup']['z'] + 1}")
    pg.screenshot(path=os.path.join(SHOTS, "align_slice_lines.png"))
    pg.click('tr[data-id="L2"]'); pg.wait_for_timeout(300)
    N = pg.evaluate(AL_LINES); want = pg.evaluate("() => { const l = RA.S.data.lesions.find(x => x.id === 'L2'); return [RA.S.view.baseline.z, RA.S.view.followup.z, l.baseline.parts.map(p => p.slice), l.followup.parts.map(p => p.slice)]; }")
    check("a click on a lesion in the list takes both lines to that lesion", RA_OPEN(pg) and N["front"]["baseline"]["z"] == want[0] and want[0] in want[2] and want[1] in want[3] and N["front"]["baseline"]["lit"] > 0.9 and N["front"]["followup"]["lit"] > 0.9,
          f"L2: baseline slice {want[0] + 1}, follow-up slice {want[1] + 1}")
    zb = want[0]
    pg.click("#tabScans"); settle(pg)
    check("the Scans tab returns to the two scans, at the slice the lines were on", not hidden(pg, "panes") and state(pg, "RA.PANES.baseline.shown") == zb, f"slice {zb + 1}")
    pg.click("#btnReset"); settle(pg)
    x, y = centre(pg, "baseline"); pg.mouse.move(x, y)
    z0 = state(pg, "RA.S.view.baseline.z")
    for _ in range(3):
        pg.mouse.wheel(0, 100)
    settle(pg)
    z1, zf, want = state(pg, "RA.S.view.baseline.z"), state(pg, "RA.S.view.followup.z"), state(pg, "RA.S.data.slice_map[RA.S.view.baseline.z]")
    check("wheel moves one slice per notch", z1 == z0 + 3, f"{z0} -> {z1}")
    check("the follow-up scan follows to the aligned slice", zf == want, f"follow-up {zf}, aligned {want}")
    pg.keyboard.down("Shift"); pg.mouse.wheel(0, 100); pg.keyboard.up("Shift"); settle(pg)
    check("Shift+wheel moves five slices", state(pg, "RA.S.view.baseline.z") == z1 + 5, state(pg, "RA.S.view.baseline.z"))
    pg.keyboard.press("PageUp"); pg.keyboard.press("ArrowDown"); settle(pg)
    check("PageUp and arrow keys scroll", state(pg, "RA.S.view.baseline.z") == z1 + 5 - 10 + 1, state(pg, "RA.S.view.baseline.z"))
    pg.evaluate("() => { const s = document.getElementById('z_followup'); s.value = 40; s.dispatchEvent(new Event('input')); }"); settle(pg)
    check("the slider under a scan sets its slice and the other follows", state(pg, "RA.S.view.followup.z") == 40 and state(pg, "RA.S.view.baseline.z") == state(pg, "RA.S.data.slice_map_back[40]"),
          f"follow-up {state(pg, 'RA.S.view.followup.z')}, baseline {state(pg, 'RA.S.view.baseline.z')}")

    # zoom at the cursor: the point under the cursor stays put
    px, py = x + 120, y - 60
    pg.mouse.move(px, py)
    probe = "([x, y]) => toVoxel('baseline', { clientX: x, clientY: y })"
    before = pg.evaluate(probe, [px, py])
    pg.keyboard.down("Control"); pg.mouse.wheel(0, -300); pg.keyboard.up("Control"); settle(pg)
    after, zoom = pg.evaluate(probe, [px, py]), state(pg, "RA.S.zoom")
    check("Ctrl+wheel zooms in around the cursor", zoom > 2 and abs(before[0] - after[0]) < 0.5 and abs(before[1] - after[1]) < 0.5, f"zoom {zoom:.2f}, point moved {abs(before[0] - after[0]):.2f}, {abs(before[1] - after[1]):.2f} voxels")

    # dragging moves the picture, on both scans
    c0, f0 = state(pg, "[RA.S.view.baseline.cx, RA.S.view.baseline.cy]"), state(pg, "[RA.S.view.followup.cx, RA.S.view.followup.cy]")
    pg.mouse.move(x, y); pg.mouse.down(); pg.mouse.move(x + 80, y + 40, steps=6); pg.mouse.up(); settle(pg)
    c1, f1 = state(pg, "[RA.S.view.baseline.cx, RA.S.view.baseline.cy]"), state(pg, "[RA.S.view.followup.cx, RA.S.view.followup.cy]")
    check("dragging moves the scan", c1[0] < c0[0] - 5 and c1[1] < c0[1] - 2, f"centre {c0[0]:.0f},{c0[1]:.0f} -> {c1[0]:.0f},{c1[1]:.0f}")
    check("the other scan moves with it", f1[0] < f0[0] - 5 and f1[1] < f0[1] - 2, f"centre {f0[0]:.0f},{f0[1]:.0f} -> {f1[0]:.0f},{f1[1]:.0f}")

    # right-drag changes brightness and contrast
    w0 = state(pg, "[RA.S.win.w, RA.S.win.c]")
    pg.mouse.move(x, y); pg.mouse.down(button="right"); pg.mouse.move(x + 60, y + 30, steps=5); pg.mouse.up(button="right"); settle(pg)
    w1 = state(pg, "[RA.S.win.w, RA.S.win.c]")
    check("right-drag changes contrast and brightness", w1[0] > w0[0] and w1[1] > w0[1] and state(pg, "document.getElementById('winSel').value") == "custom", f"W/L {w0} -> {w1}")
    pg.select_option("#winSel", "soft"); pg.click("#btnReset"); settle(pg)

    # clicking a lesion on the scan selects it
    les = state(pg, "RA.S.data.lesions.filter(l => l.baseline && l.followup && l.followup.status === 'measured')[1]")
    part = les["baseline"]["parts"][0]
    pg.evaluate("(z) => setSlice('baseline', z)", part["slice"]); settle(pg)
    cx, cy = pg.evaluate(TO_CLIENT, ["baseline", (part["bbox_min"][0] + part["bbox_max"][0]) / 2, (part["bbox_min"][1] + part["bbox_max"][1]) / 2])
    pg.mouse.click(cx, cy); settle(pg)
    check("clicking a lesion on the scan selects it", state(pg, "RA.S.sel") == les["id"], f"clicked {les['id']}, selected {state(pg, 'RA.S.sel')}")
    pg.click(f"tr[data-id='{state(pg, 'RA.S.data.lesions[0].id')}']"); settle(pg)
    check("clicking a row jumps to that lesion", state(pg, "RA.S.view.baseline.z") == state(pg, "RA.S.data.lesions[0].baseline.parts.reduce((a, b) => b.long_mm > a.long_mm ? b : a).slice"))

    # outlines and the change layer
    n_on = pg.evaluate(COLOURED, "baseline")
    pg.keyboard.press("o"); settle(pg); n_off = pg.evaluate(COLOURED, "baseline"); pg.keyboard.press("o"); settle(pg)
    check("O hides and shows the outlines", n_on > 200 and n_off == 0, f"coloured pixels {n_on} -> {n_off}")
    pg.keyboard.press("o"); settle(pg)   # outlines off, to count overlay pixels only
    held = []                                                   # hold the change colours back, as a server does that reads the stored map for the first time (seconds)
    pg.route(re.compile(r"/change\?"), lambda r: held.append(r) if len(held) < 3 else r.continue_())
    pg.click("#ovl button[data-ov=image]"); pg.wait_for_timeout(500)
    check("while the change colours of the slice are on their way, the baseline panel says it is loading", bool(held) and state(pg, "!document.getElementById('wait_baseline').hidden")
          and pg.evaluate(COLOURED, "baseline") == 0, f"{len(held)} request(s) held back; note: {state(pg, 'document.getElementById(`wait_baseline`).hidden ? null : document.getElementById(`wait_baseline`).textContent')!r}")
    for r in list(held):
        r.continue_()
    pg.unroute(re.compile(r"/change\?"))
    pg.wait_for_function("() => getSlice('change', RA.S.view.baseline.z) !== null", timeout=60000); settle(pg, 400)
    n_img = pg.evaluate(COLOURED, "baseline")
    check("the note goes when the colours are there", state(pg, "document.getElementById('wait_baseline').hidden"))
    check("the Image switch on the baseline panel colours what changed", n_img > 2000 and state(pg, "!document.getElementById('legend').hidden"), f"{n_img} coloured pixels, colour key shown")
    check("the follow-up panel is not coloured", pg.evaluate(COLOURED, "followup") == 0)
    pg.keyboard.press("s"); settle(pg)
    check("S switches the change layer off", pg.evaluate(COLOURED, "baseline") == 0 and state(pg, "document.getElementById('legend').hidden"))
    pg.keyboard.press("s"); settle(pg)
    check("S switches it on again", pg.evaluate(COLOURED, "baseline") > 2000)
    pg.click("#ovl button[data-ov=lesions]")
    pg.wait_for_function("() => RA.S.lesionRuns !== null", timeout=120000); settle(pg, 400)
    n_les = pg.evaluate(COLOURED, "baseline")
    check("the Lesions switch colours the lesion-change map", n_les > 100, f"{n_les} coloured pixels")
    pg.click("#ovl button[data-ov=off]"); settle(pg)
    check("Off clears it", pg.evaluate(COLOURED, "baseline") == 0)
    pg.keyboard.press("o"); settle(pg)

    # scrolling each scan on its own; the tool keeps saying where it would put the other one
    pg.click("#toolbar .linkseg [data-link=off]"); pg.mouse.move(x, y)
    zf0 = state(pg, "RA.S.view.followup.z")
    for _ in range(6):
        pg.mouse.wheel(0, 100)
    settle(pg)
    chip = state(pg, "({hidden: RA.PANES.followup.chip.hidden, text: RA.PANES.followup.chip.textContent})")
    want = state(pg, "RA.S.data.slice_map[RA.S.view.baseline.z]")
    check("with 'Scroll together' off the follow-up scan stays put", state(pg, "RA.S.view.followup.z") == zf0)
    check("and the tool still proposes the aligned slice", not chip["hidden"] and str(want + 1) in chip["text"], chip["text"])
    pg.click("#chip_followup"); settle(pg)
    check("one click takes the proposal", state(pg, "RA.S.view.followup.z") == want and state(pg, "RA.PANES.followup.chip.hidden"))
    pg.click("#toolbar .linkseg [data-link=soft]")
    pg.screenshot(path=os.path.join(SHOTS, "view.png"))


def wait_job(pg, timeout=600):
    pg.wait_for_function("() => RA.S.data && RA.S.data.job && RA.S.data.job.state === 'running'", timeout=20000)
    pg.wait_for_function(IDLE, timeout=timeout * 1000)
    pg.wait_for_function(SHOWN, timeout=120000)
    pg.wait_for_timeout(600)


def load(pg):
    b, f = [p for p in pairs() if p[0]["patient"] == 12 and p[0]["region"] == "thorax"][0]
    pg.goto(f"{URL}/?case=p016_thorax")
    pg.wait_for_function(SHOWN, timeout=120000)
    menu = state(pg, "[...document.querySelectorAll('#caseSel optgroup')].map(g => g.label + ': ' + g.children.length)")
    check("prepared cases are listed as examples", any(m.startswith("Examples") for m in menu), menu)
    n_before = len(json.load(open_url("/api/cases")))

    # 1. a new case: both panels ask for a scan
    pg.click("#btnNew")
    pg.wait_for_function("() => RA.S.data && !RA.S.data.meta.preset && RA.S.data.stage === 'empty'", timeout=20000)
    cid = state(pg, "RA.S.cid")
    created.append(cid)
    check("New case: both panels ask for a scan", state(pg, "!RA.PANES.baseline.loader.hidden && !RA.PANES.followup.loader.hidden"), cid)
    check("the comparison panel says what is missing", "no scan loaded" in state(pg, "document.getElementById('compat').textContent"), state(pg, "document.getElementById('compat').textContent"))

    # 2. baseline from a path on this computer (NIfTI)
    pg.fill("#path_baseline", b["image"]); pg.fill("#thick_baseline", str(b["slice_thickness"])); pg.click("#pathgo_baseline")
    t0 = time.time(); wait_job(pg); t_b = time.time() - t0
    sc = state(pg, "RA.S.data.scans.baseline")
    check("baseline loaded from a path (NIfTI)", sc and sc["format"] == "nifti" and state(pg, "RA.PANES.baseline.shown !== null"), f"{sc['size']} in {t_b:.0f}s, slice thickness {sc['slice_thickness_mm']} ({sc['slice_thickness_source']})")
    check("the comparison panel now says only one scan is there", "only the baseline scan" in state(pg, "document.getElementById('compat').textContent"))

    # 3. follow-up by choosing a file in the browser (NIfTI, uploaded)
    with pg.expect_file_chooser() as fc:
        pg.click("#pick_followup")
    fc.value.set_files(f["image"])
    t0 = time.time(); wait_job(pg); t_f = time.time() - t0
    d = state(pg, "RA.S.data")
    check("follow-up loaded by choosing a file (NIfTI upload)", d["scans"]["followup"] and d["scans"]["followup"]["meta"].get("original_name") == os.path.basename(f["image"]), f"{d['scans']['followup']['size']}, upload + load + align {t_f:.0f}s")
    reg = d["registration"]
    check("the pair is aligned as soon as both scans are there", reg and reg.get("verdict") in ("looks right", "uncertain", "probably wrong"), f"{reg and reg.get('verdict')}, bone overlap {reg and reg.get('bone_overlap')}, {d['timings_s'].get('register')}s")
    check("the comparison panel is open and filled", state(pg, "document.getElementById('detCompat').open") and len(d["compatibility"]) >= 5, [f"{c['item']}: {c['level']}" for c in d["compatibility"]])
    check("the page offers to find lesions", state(pg, "!document.getElementById('findBox').hidden"))
    check("the case appears under 'Your cases'", any(m.startswith("Your cases") for m in state(pg, "[...document.querySelectorAll('#caseSel optgroup')].map(g => g.label + ': ' + g.children.length)")), state(pg, "document.getElementById('caseSel').selectedOptions[0].textContent"))
    pg.screenshot(path=os.path.join(SHOTS, "loaded.png"))

    check("the Alignment tab can be opened", state(pg, "!document.getElementById('tabAlign').disabled"), state(pg, "document.getElementById('alignBadge').textContent"))

    # 6. loading a scan into a panel of an example makes a new case and leaves the example alone
    pg.select_option("#caseSel", "p007_abdomen_dicom")
    pg.wait_for_function("() => RA.S.cid === 'p007_abdomen_dicom'", timeout=60000); pg.wait_for_function(SHOWN, timeout=120000)
    before = json.load(open_url("/api/case/p007_abdomen_dicom"))["updated"]
    pg.click("#load_followup")
    with pg.expect_file_chooser() as fc:
        pg.click("#pick_followup")
    fc.value.set_files(os.path.join(DERIVED_DICOM, "p007_abdomen", "followup_20211007.zip"))
    pg.wait_for_function("() => RA.S.cid !== 'p007_abdomen_dicom'", timeout=120000)
    cid2 = state(pg, "RA.S.cid"); created.append(cid2)
    wait_job(pg)
    d = state(pg, "RA.S.data")
    check("a DICOM zip dropped into an example's panel starts a new case", cid2 != "p007_abdomen_dicom" and d["scans"]["followup"]["format"] == "dicom" and d["scans"]["baseline"] is not None,
          f"{cid2}: follow-up {d['scans']['followup']['size']}, study date {d['scans']['followup']['meta'].get('StudyDate')}, slice thickness {d['scans']['followup']['slice_thickness_mm']} ({d['scans']['followup']['slice_thickness_source']})")
    check("the example's other scan came along and the pair is aligned", d["registration"] is not None, f"{d['registration'] and d['registration']['verdict']} {d['registration'] and d['registration']['bone_overlap']}")
    check("the example itself is unchanged", json.load(open_url("/api/case/p007_abdomen_dicom"))["updated"] == before)
    dates = next((c for c in d["compatibility"] if c["item"] == "Study dates"), None)
    check("DICOM headers feed the comparison (study dates, tube voltage...)", dates is not None or any(c["item"] == "Tube voltage" for c in d["compatibility"]), [c["item"] for c in d["compatibility"]])

    # 7. the DICOM files of one series, chosen as separate files, into the baseline panel of that case
    tmp = tempfile.mkdtemp(dir=os.environ.get("RECIST_CHECK_TMP") or None)
    with zipfile.ZipFile(os.path.join(DERIVED_DICOM, "p007_abdomen", "baseline_20210526.zip")) as zf:
        zf.extractall(tmp)
    files = sorted(p for p in glob.glob(os.path.join(tmp, "**", "*"), recursive=True) if os.path.isfile(p))
    pg.click("#load_baseline")
    with pg.expect_file_chooser() as fc:
        pg.click("#pick_baseline")
    fc.value.set_files(files)
    t0 = time.time(); wait_job(pg)
    d = state(pg, "RA.S.data")
    check(f"{len(files)} separate DICOM files load as one scan, in the same case", state(pg, "RA.S.cid") == cid2 and d["scans"]["baseline"]["format"] == "dicom" and d["scans"]["baseline"]["meta"].get("n_files") == len(files),
          f"{d['scans']['baseline']['size']} in {time.time() - t0:.0f}s; alignment {d['registration'] and d['registration']['verdict']} {d['registration'] and d['registration']['bone_overlap']}")
    ref = json.load(open_url("/api/case/p007_abdomen_dicom"))["registration"]
    check("alignment of the re-loaded pair matches the example built from the same data", d["registration"] and abs(d["registration"]["bone_overlap"] - ref["bone_overlap"]) < 0.03, f"{d['registration']['bone_overlap']} vs {ref['bone_overlap']}")
    left = [n for n in os.listdir(os.path.join(CASES, cid2)) if n.startswith(("upload_", "scratch_"))]
    check("no uploaded copies are left in the case folder", not left, left or sorted(os.listdir(os.path.join(CASES, cid2))))

    # 8. a file that is not a scan
    bad = os.path.join(tmp, "notes.nii.gz"); open(bad, "w").write("not a scan")
    pg.click("#load_baseline")
    with pg.expect_file_chooser() as fc:
        pg.click("#pick_baseline")
    fc.value.set_files(bad)
    pg.wait_for_function("() => RA.S.jobError || document.getElementById('lstatus_baseline').classList.contains('err')", timeout=60000)
    pg.wait_for_function(IDLE, timeout=60000); pg.wait_for_timeout(800)
    d = state(pg, "RA.S.data")
    check("a file that is not a scan is refused with a message and the case is kept", d["scans"]["baseline"] is not None and d["registration"] is not None, state(pg, "document.getElementById('job').textContent") or state(pg, "document.getElementById('lstatus_baseline').textContent"))
    pg.screenshot(path=os.path.join(SHOTS, "refused.png"))
    check("nothing else changed in the case list", len(json.load(open_url("/api/cases"))) == n_before + 2)


AT_MIDDLE = "(() => { const v = RA.S.view.baseline; return Math.round(RA.mapTo('followup', v.cx, v.cy, v.z, 'soft')[2]); })()"   # the follow-up slice for the middle of what the baseline panel shows


def pairing(pg):
    """Scroll together by soft tissue or by bones, and what the two slice lines on the Alignment tab say, on the example where the organs sit 25 mm
    away from where the bones put them (patient 7; a user's report: "they look out of sync almost everywhere, except for a couple slices")."""
    case = os.environ.get("CHECK_PAIRING_CASE", "p007_abdomen_dicom")
    pg.goto(f"{URL}/?case={case}"); pg.wait_for_function(SHOWN, timeout=120000); pg.wait_for_function(LOADED, timeout=300000)
    pg.wait_for_function("() => RA.PM.data", timeout=60000)
    seg = lambda where: pg.evaluate("(w) => [...document.querySelectorAll(w + ' .linkseg button')].map(b => [b.textContent, b.classList.contains('on'), b.disabled])", where)
    P = state(pg, "RA.S.data.pairing"); nz = state(pg, "RA.S.data.scans.baseline.size[2]"); nf = state(pg, "RA.S.data.scans.followup.size[2]"); dz = state(pg, "RA.S.data.scans.followup.spacing_mm[2]")
    bones = lambda z: P["bones"]["followup"][0] + P["bones"]["followup"][1] * z
    check("'Scroll together' is a switch with three choices, Off, Soft tissue and Bones, and starts on Soft tissue", seg("#toolbar") == [["Off", False, False], ["Soft tissue", True, False], ["Bones", False, False]], seg("#toolbar"))
    cp = pg.evaluate(COMPAT); loud = [r for r in cp["rows"] if r["level"] in ("warning", "note")]
    check("the count over the comparison list is in plain words: '2 notes', no '(s)', nothing counted that is zero", cp["badge"] == "2 notes" and "lv-note" in cp["cls"], f"{cp['badge']} | {cp['skipped']}")
    check("what needs a look comes first, each line with the word 'Note' in front and a line saying what it means",
          [r["item"] for r in cp["rows"][:2]] == ["Scan range covered", "Organs against bones"] and all(r["tag"] == "Note" and len(r["why"]) > 20 for r in loud) and len(loud) == 2
          and cp["order"] == ["note", "note", "unchecked", "fine"] and all(not r["tag"] for r in cp["rows"][2:]), [(r["item"], r["tag"], r["why"][:60]) for r in loud])
    check("with two notes shown in full the comparison list still leaves the list of lesions most of its room", cp["height"] <= 300 and cp["list"] >= 200,
          f"comparison {cp['height']} px, list of lesions {cp['list']} px, window {cp['win']} px high")
    f = cp["fine"]
    check("below the notes, what is fine is one line that names the things checked", f and not f["open"] and f["names"] and f["line"] == "Checked and fine (6): slice thickness, pixel size, field of view, study dates, tube voltage, alignment", f)
    pg.click("#compat details.cffine summary"); pg.wait_for_timeout(150); pg.evaluate("() => renderSide()"); pg.wait_for_timeout(150); f = pg.evaluate(COMPAT)["fine"]
    check("a click on that line shows them in full, and they stay shown when the panel is drawn again", f["open"] and not f["names"], f)
    pg.click("#compat details.cffine summary"); pg.wait_for_timeout(150)
    pg.click("#compatBadge"); pg.wait_for_timeout(150)
    lit = pg.evaluate("() => [...document.querySelectorAll('#compat .cf.flash')].map(e => e.dataset.item)")
    check("a click on the count lights up the lines it counts and leaves the list open", lit == ["Scan range covered", "Organs against bones"] and state(pg, "document.getElementById('detCompat').open"), lit)
    pg.screenshot(path=os.path.join(SHOTS, "compat_p007.png"))
    organs = pg.evaluate("() => { const e = [...document.querySelectorAll('#compat .cf')].find(e => e.dataset.item === 'Organs against bones'); return e ? e.textContent : ''; }")
    check("the comparison panel says how far the organs sit from where the bones put them", f"{abs(P['apart_max_mm']):.0f} mm higher" in organs and abs(P["apart_max_mm"]) >= 20, organs[:150])
    link = pg.evaluate("() => { const e = [...document.querySelectorAll('#compat .cf')].find(e => e.dataset.item === 'Organs against bones'), a = e && e.querySelector('.cflink'); return a ? a.textContent : ''; }")
    pg.click("#compat .cf[data-item='Organs against bones'] .cflink"); pg.wait_for_function(AL_READY, timeout=120000); pg.wait_for_timeout(300)
    check("the note about organs and bones has a link that opens the Alignment tab, where it can be seen", link == "Show on the Alignment tab" and state(pg, "RA.AL.open"), link)
    check("the Alignment tab has the same switch next to the legend of the lines", seg("#alignView") == seg("#toolbar"), seg("#alignView"))
    detail = text(pg, "avDetail")
    check("under the verdict the tab says why the lines can be apart although the bones are lined up", "soft tissue sits up to 25 mm higher against the bones" in detail and "Scroll together follows the soft tissue" in detail, detail)
    spacing = state(pg, "RA.AL.data.spacing_mm"); levels = [int(nz * q) for q in (0.2, 0.3, 0.45, 0.6, 0.75, 0.87, 0.95)]
    rows_apart = lambda L: (L["front"]["baseline"]["y"] - L["front"]["followup"]["y"]) * spacing   # above zero: the follow-up line is higher in the picture
    soft = []
    for z in levels:
        pg.evaluate("(z) => setSlice('baseline', z)", z); pg.wait_for_timeout(120)
        L = pg.evaluate(AL_LINES); g = pg.evaluate("() => sliceGap()")
        soft.append((z + 1, L["front"]["followup"]["z"] + 1, round(rows_apart(L), 1), g["text"], round(g["mm"], 1), L["front"]["followup"]["z"] == state(pg, AT_MIDDLE),
                     abs(L["front"]["followup"]["z"] - state(pg, "RA.S.data.slice_map[RA.S.view.baseline.z]"))))
    check("following soft tissue, the follow-up scan is on the slice the whole alignment gives for the middle of what the baseline panel shows, at seven levels", all(r[5] for r in soft) and max(r[6] for r in soft) <= 3,
          f"{[r[:2] for r in soft]}; at most {max(r[6] for r in soft)} slice(s) from the pairing at the middle of the whole picture")
    check("there the lines are apart in the upper part of the scan (the observation)", max(abs(r[2]) for r in soft) >= 20 and sum(1 for r in soft if abs(r[2]) >= 5) >= 4, [r[2] for r in soft])
    check("and the follow-up line says how far and which way, the same distance as between the lines in the picture",
          all((abs(r[4]) < max(3, 0.75 * dz)) == ("soft tissue" not in r[3]) for r in soft) and all(f"soft tissue is {abs(r[4]):.0f} mm higher here" in r[3] for r in soft if r[4] >= max(3, 0.75 * dz))
          and all(abs(r[2] - r[4]) <= 2.5 for r in soft), [(r[3], r[2]) for r in soft])
    pg.screenshot(path=os.path.join(SHOTS, "pairing_soft.png"))
    pg.click("#alignView .linkseg [data-link=bones]"); pg.wait_for_timeout(200)
    bone = []
    for z in levels:
        pg.evaluate("(z) => setSlice('baseline', z)", z); pg.wait_for_timeout(120)
        L = pg.evaluate(AL_LINES); g = pg.evaluate("() => sliceGap()")
        bone.append((z + 1, L["front"]["followup"]["z"] + 1, round(rows_apart(L), 1), g["text"], L["front"]["followup"]["z"] == round(bones(z)), round(min(L[n][s_]["lit"] for n in ("front", "side") for s_ in ("baseline", "followup")), 2)))
    check("set to Bones, the follow-up scan is on the slice at the same level of the skeleton", all(r[4] for r in bone), [r[:2] for r in bone])
    check("and the two lines fall together at every one of the seven levels (within half a slice)", all(abs(r[2]) <= dz / 2 + 0.6 for r in bone) and all(r[5] > 0.9 for r in bone), [r[2] for r in bone])
    check("the follow-up line then carries only its slice number", all(r[3] == f"slice {r[1]}" for r in bone), [r[3] for r in bone])
    check("the sentence under the verdict changes with the switch", "Scroll together follows the bones" in text(pg, "avDetail"), text(pg, "avDetail"))
    pg.screenshot(path=os.path.join(SHOTS, "pairing_bones.png"))
    # the wheel over a picture keeps the pairing by bones
    b = pg.locator("#av_side").bounding_box(); pg.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
    for _ in range(4):
        pg.mouse.wheel(0, 100)
    pg.wait_for_timeout(300)
    zb, zf = state(pg, "RA.S.view.baseline.z"), state(pg, "RA.S.view.followup.z")
    check("scrolling with the wheel keeps the two scans at the same level of the skeleton", zf == round(bones(zb)) and zb != levels[-1], f"baseline slice {zb + 1}, follow-up slice {zf + 1}")
    # where the follow-up scan has no slice at the level of the baseline slice
    out = [z for z in range(nz) if bones(z) < -0.5 or bones(z) > nf - 0.5]
    if out:
        pg.evaluate("(z) => setSlice('baseline', z)", out[len(out) // 2]); pg.wait_for_timeout(200)
        L = pg.evaluate(AL_LINES); g = pg.evaluate("() => sliceGap()")
        check("where the follow-up scan does not reach the level of the baseline slice, its line is dashed and says that the scan ends there",
              g["ends"] and "the follow-up scan ends here" in g["text"] and 0.3 < L["side"]["followup"]["lit"] < 0.8 and L["side"]["baseline"]["lit"] > 0.9, f"{g['text']}; follow-up line drawn over {L['side']['followup']['lit']:.2f} of the width")
    else:
        check("where the follow-up scan does not reach the level of the baseline slice (not the case in this pair)", True)
    # on the Scans tab
    pg.click("#tabScans"); pg.wait_for_function(SHOWN, timeout=20000)
    check("the switch on the Scans tab shows the same choice", seg("#toolbar")[2][1] and not seg("#toolbar")[1][1], seg("#toolbar"))
    pg.evaluate("(z) => setSlice('baseline', z)", levels[4]); settle(pg)
    x, y = centre(pg, "baseline"); pg.mouse.move(x, y)
    for _ in range(5):
        pg.mouse.wheel(0, 100)
    settle(pg)
    zb, zf = state(pg, "RA.S.view.baseline.z"), state(pg, "RA.S.view.followup.z")
    check("scrolling the baseline scan there moves the follow-up scan by the bones", zf == round(bones(zb)) and zf != state(pg, "RA.S.data.slice_map[RA.S.view.baseline.z]"), f"baseline {zb + 1}, follow-up {zf + 1}, by soft tissue it would be {state(pg, 'RA.S.data.slice_map[RA.S.view.baseline.z]') + 1}")
    x2, y2 = centre(pg, "followup"); pg.mouse.move(x2, y2)
    for _ in range(3):
        pg.mouse.wheel(0, -100)
    settle(pg)
    zb2, zf2 = state(pg, "RA.S.view.baseline.z"), state(pg, "RA.S.view.followup.z"); back = P["bones"]["baseline"][0] + P["bones"]["baseline"][1] * zf2
    check("and scrolling the follow-up scan moves the baseline scan by the bones", zf2 != zf and zb2 == round(back), f"follow-up {zf2 + 1}, baseline {zb2 + 1}")
    pg.keyboard.press("l"); settle(pg)
    check("key L switches scrolling together off", seg("#toolbar")[0][1] and not state(pg, "RA.S.linked"), seg("#toolbar"))
    pg.mouse.move(x, y)
    for _ in range(4):
        pg.mouse.wheel(0, 100)
    settle(pg)
    chip = state(pg, "({hidden: RA.PANES.followup.chip.hidden, text: RA.PANES.followup.chip.textContent})"); zb3 = state(pg, "RA.S.view.baseline.z")
    check("off: the follow-up scan stays, and the slice it offers is the one by the bones", state(pg, "RA.S.view.followup.z") == zf2 and not chip["hidden"] and str(round(bones(zb3)) + 1) in chip["text"], chip["text"])
    pg.keyboard.press("l"); settle(pg)
    check("key L again goes back to the choice that was on (Bones)", seg("#toolbar")[2][1] and state(pg, "RA.S.view.followup.z") == round(bones(zb3)), seg("#toolbar"))
    pg.click("#toolbar .linkseg [data-link=soft]"); settle(pg)
    check("Soft tissue puts the follow-up scan back on the slice the whole alignment gives (the pointer is on the switch, so for the middle of what the panel shows)", state(pg, "RA.S.view.followup.z") == state(pg, AT_MIDDLE) and seg("#toolbar")[1][1],
          f"follow-up slice {state(pg, 'RA.S.view.followup.z') + 1}")
    # a lesion: both panels go to the lesion whatever the switch says, and the lines say how far that is from the bones' level
    lid = pg.evaluate("() => { const l = RA.S.data.lesions.find(x => x.match === 'matched' && x.followup && x.followup.status === 'measured' && x.baseline); return l && l.id; }")
    pg.click("#toolbar .linkseg [data-link=bones]"); pg.click(f'tr[data-id="{lid}"]'); settle(pg)
    want = pg.evaluate("(id) => { const l = RA.S.data.lesions.find(x => x.id === id); return [l.baseline.parts.map(p => p.slice), l.followup.parts.map(p => p.slice)]; }", lid)
    zb, zf = state(pg, "RA.S.view.baseline.z"), state(pg, "RA.S.view.followup.z")
    pg.click("#tabAlign"); pg.wait_for_function(AL_READY, timeout=120000); pg.wait_for_timeout(300); g = pg.evaluate("() => sliceGap()")
    check("with Bones on, a click on a lesion still shows the lesion in both scans, and the follow-up line says how far that is from the baseline slice",
          zb in want[0] and zf in want[1] and (abs(g["mm"]) < max(3, 0.75 * dz) or "than the baseline slice" in g["text"]), f"{lid}: baseline slice {zb + 1}, follow-up slice {zf + 1}: {g['text']}")
    pg.screenshot(path=os.path.join(SHOTS, "pairing_lesion.png"))
    pg.click("#alignView .linkseg [data-link=soft]")


AL_READY = "() => RA.AL.open && RA.AL.data && !RA.AL.want && RA.S.data.registration && RA.AL.key === alignKey()"
AL_COLOURS = """() => { const out = {}; for (const n of ['front', 'side']) { const cv = document.getElementById('av_' + n), d = cv.getContext('2d').getImageData(0, 0, cv.width, cv.height).data;
  let white = 0, magenta = 0, green = 0;
  for (let i = 0; i < d.length; i += 4) { const r = d[i], g = d[i + 1]; if (r < 130 && g < 130) continue; if (Math.abs(r - g) < 60) white++; else if (r > g) magenta++; else green++; }
  out[n] = { white, magenta, green }; } return out; }"""
AL_SUM = """() => ['front', 'side'].map(n => { let s = 0; const F = RA.AL.data[n].followup, B = RA.AL.data[n].baseline;   // a fingerprint of the two skeleton pictures as the server sent them
  for (let i = 0; i < F.length; i++) s = (s * 31 + F[i] + 7 * B[i]) >>> 0; return s; })"""
text = lambda pg, i: pg.evaluate("(i) => document.getElementById(i).textContent", i)
hidden = lambda pg, i: pg.evaluate("(i) => document.getElementById(i).hidden", i)


MARK = """(k) => { const P = RA.PANES[k], m = P.mark; if (!m) return null;   // the cross for the other scan's pointer: what the page says and what is drawn there
  const cv = P.cv, g = geom(k), cx = Math.round(g.ox + (m.x + 0.5) * g.kx), cy = Math.round(g.oy + (m.y + 0.5) * g.ky), r = Math.round(20 * cv.width / cv.clientWidth);
  const d = cv.getContext('2d').getImageData(cx - r, cy - r, 2 * r + 1, 2 * r + 1).data; let n = 0;
  for (let i = 0; i < d.length; i += 4) if (d[i + 2] - d[i] > 80 && d[i + 1] > 120) n++;   // clearly bluer than the grey of a scan; the thin line is smoothed, so its pixels are not all the pure colour
  return { x: m.x, y: m.y, z: m.z, here: m.here, blue: n }; }"""
PLACES = """(z) => { const sl = getSlice('baseline', z), nx = RA.V.baseline.nx, ny = RA.V.baseline.ny, out = [];   // places in the patient on this baseline slice and where they go
  for (let y = 24; y < ny - 24; y += 12) for (let x = 24; x < nx - 24; x += 12) { const hu = sl[y * nx + x];
    if (hu > -50 && hu < 250 && inBody('baseline', x, y)) { const q = RA.mapTo('followup', x, y, z, 'soft'), b = RA.mapTo('followup', x, y, z, 'bones'); out.push({ x, y, hu, to: q, bones: b }); } }
  return out; }"""


def point(pg):
    """Slices are paired at the place under the mouse pointer, and that place is marked in the other scan (patient 7: within one baseline slice the
    matching follow-up level differs by several slices across the body, so one pairing per slice cannot be right everywhere)."""
    case = os.environ.get("CHECK_PAIRING_CASE", "p007_abdomen_dicom")
    pg.goto(f"{URL}/?case={case}"); pg.wait_for_function(SHOWN, timeout=120000); pg.wait_for_function(LOADED, timeout=300000)
    pg.wait_for_function("() => RA.PM.data", timeout=60000)
    pg.evaluate("() => resetView()"); settle(pg)   # the whole slice in view, whatever the case opened on
    size = state(pg, "RA.S.data.scans.baseline.size"); nf = state(pg, "RA.S.data.scans.followup.size[2]"); sp = state(pg, "RA.S.data.scans.followup.spacing_mm")
    check("the page has the table of where each place goes, for both scans", state(pg, "['baseline','followup'].every(k => RA.PM.data[k].g.length === RA.PM.data[k].n[0] * RA.PM.data[k].n[1] * RA.PM.data[k].n[2] * 3)"),
          state(pg, "RA.PM.data.followup.n"))
    # the table against the alignment itself
    exact = lambda scan, x, y, z: json.load(open_url(f"/api/case/{case}/mappoint?scan={scan}&x={x}&y={y}&z={z}"))
    off_mm, off_z, n = [], [], 0
    for z in sorted({int(size[2] * f) for f in (0.15, 0.3, 0.45, 0.6, 0.75, 0.87)}):
        pg.evaluate("(z) => setSlice('baseline', z)", z); settle(pg, 150); pg.wait_for_function("(z) => !!getSlice('baseline', z)", arg=z, timeout=60000)
        for q in pg.evaluate(PLACES, z)[::7]:
            e = exact("baseline", q["x"], q["y"], z)
            if not (0 <= e["z"] <= nf - 1):
                continue
            off_mm.append(((q["to"][0] - e["x"]) ** 2 * sp[0] ** 2 + (q["to"][1] - e["y"]) ** 2 * sp[1] ** 2 + (q["to"][2] - e["z"]) ** 2 * sp[2] ** 2) ** 0.5); off_z.append(abs(q["to"][2] - e["z"])); n += 1
    off_mm.sort(); off_z.sort()
    check("the table puts places where the alignment itself puts them: 95% within 2 mm and within one slice", n >= 100 and off_mm[int(0.95 * n)] <= 2.0 and off_z[int(0.95 * n)] <= 1.0,
          f"{n} places in the patient on 6 slices: median {off_mm[n // 2]:.2f} mm, 95% within {off_mm[int(0.95 * n)]:.2f} mm, worst {off_mm[-1]:.1f} mm; slices: 95% within {off_z[int(0.95 * n)]:.2f}, worst {off_z[-1]:.2f}")
    # two places on one baseline slice that belong to different follow-up slices
    z0 = int(os.environ.get("CHECK_POINT_SLICE", round(size[2] * 0.87)))
    pg.evaluate("(z) => setSlice('baseline', z)", z0); settle(pg); pg.wait_for_function("(z) => !!getSlice('baseline', z)", arg=z0, timeout=60000)
    places = [q for q in pg.evaluate(PLACES, z0) if 1 <= q["to"][2] <= nf - 2]
    lo, hi = min(places, key=lambda q: q["to"][2]), max(places, key=lambda q: q["to"][2])
    spread = hi["to"][2] - lo["to"][2]
    check("on one baseline slice, places in the patient belong to follow-up slices that are more than two slices apart", spread > 2,
          f"baseline slice {z0 + 1}: from follow-up slice {lo['to'][2] + 1:.1f} at x {lo['x']} y {lo['y']} to {hi['to'][2] + 1:.1f} at x {hi['x']} y {hi['y']}, over {len(places)} places")
    at = lambda q: pg.evaluate(TO_CLIENT, ["baseline", q["x"], q["y"]])
    want = lambda: state(pg, "(() => { const q = RA.pointerIn('baseline'); return q ? Math.round(RA.mapTo('followup', q[0], q[1], RA.S.view.baseline.z)[2]) : null; })()")
    zf = lambda: state(pg, "RA.S.view.followup.z"); zb = lambda: state(pg, "RA.S.view.baseline.z")
    got = {}
    for name, q in (("low", lo), ("high", hi)):
        pg.mouse.move(*at(q)); pg.mouse.wheel(0, 100); settle(pg, 120); pg.mouse.wheel(0, -100); settle(pg)
        got[name] = (zb(), zf(), want(), pg.evaluate(MARK, "followup"))
    check("scrolling with the pointer on a place moves the other scan to the slice of that place", all(g[0] == z0 and g[1] == g[2] for g in got.values()) and got["high"][1] - got["low"][1] >= 2,
          f"baseline slice {z0 + 1}: follow-up slice {got['low'][1] + 1} with the pointer at x {lo['x']} y {lo['y']}, {got['high'][1] + 1} at x {hi['x']} y {hi['y']}")
    m = got["high"][3]
    check("a blue cross in the other scan marks the place under the pointer, where the alignment puts it", m and m["here"] and m["blue"] > 30 and abs(m["x"] - hi["to"][0]) < 3 and abs(m["y"] - hi["to"][1]) < 3,
          f"cross at x {m['x']:.0f} y {m['y']:.0f} on slice {m['z'] + 1}; {m['blue']} blue pixels there" if m else "no cross")
    pg.screenshot(path=os.path.join(SHOTS, "point_mark.png"))
    # moving the pointer alone changes no slice; the cross says where the place is
    pg.mouse.move(*at(lo), steps=4); settle(pg)
    m = pg.evaluate(MARK, "followup")
    check("moving the pointer to another place scrolls nothing: the cross turns dashed and names the slice of that place", zf() == got["high"][1] and zb() == z0 and m and not m["here"] and m["z"] == got["low"][1] and m["blue"] > 10,
          f"follow-up stays on slice {zf() + 1}; cross for slice {m['z'] + 1}, {m['blue']} blue pixels" if m else "no cross")
    pg.screenshot(path=os.path.join(SHOTS, "point_mark_other_slice.png"))
    pg.mouse.down(); pg.mouse.up(); settle(pg)
    m = pg.evaluate(MARK, "followup")
    check("a click on the place brings the other scan to its slice, and leaves this scan where it is", zf() == got["low"][1] and zb() == z0 and m and m["here"], f"follow-up slice {zf() + 1}")
    x, y = at(lo); pg.mouse.move(x, y); pg.mouse.wheel(0, 100); settle(pg, 120); pg.mouse.wheel(0, -100); settle(pg); pg.mouse.move(*at(hi), steps=3); settle(pg); before = zf()
    x, y = at(hi); pg.mouse.down(); pg.mouse.move(x + 60, y + 30, steps=5); pg.mouse.up(); settle(pg)
    check("dragging the picture is not a click: the other scan stays on its slice", zf() == before and zb() == z0, f"follow-up slice {zf() + 1}")
    pg.dblclick("#cv_baseline"); settle(pg)   # the view back as it was
    # outside the patient the pointer does not count
    air = pg.evaluate(TO_CLIENT, ["baseline", 6, 6]); pg.mouse.move(*air); settle(pg)
    mid = state(pg, "Math.round(RA.mapTo('followup', (RA.S.data.scans.baseline.size[0] - 1) / 2, (RA.S.data.scans.baseline.size[1] - 1) / 2, RA.S.view.baseline.z)[2])")
    pg.mouse.wheel(0, 100); settle(pg, 120); pg.mouse.wheel(0, -100); settle(pg)
    check("with the pointer on the air beside the patient there is no cross, and scrolling pairs at the middle of the picture", pg.evaluate(MARK, "followup") is None and state(pg, "RA.pointerIn('baseline')") is None and zf() == mid,
          f"follow-up slice {zf() + 1}, middle of the picture gives {mid + 1}")
    # bone that the rigid step put in place is held there, so a place in the spine is paired by the bones and a place in the liver by the liver
    if state(pg, "!!(RA.S.data.registration.bones_held || RA.S.data.registration.bones_own)"):
        dense = pg.evaluate("""(z) => { const sl = getSlice('baseline', z), nx = RA.V.baseline.nx, ny = RA.V.baseline.ny; let best = null;   // the middle of the largest dense blob near the midline: a vertebral body
          for (let y = Math.round(ny * 0.4); y < ny * 0.85; y += 2) for (let x = Math.round(nx * 0.4); x < nx * 0.6; x += 2) { let n = 0;
            for (let dy = -8; dy <= 8; dy += 2) for (let dx = -8; dx <= 8; dx += 2) if (sl[(y + dy) * nx + x + dx] > 200) n++;
            if (!best || n > best.n) best = { x, y, n }; }
          return { ...best, soft: RA.mapTo('followup', best.x, best.y, z, 'soft')[2], bones: RA.mapTo('followup', best.x, best.y, z, 'bones')[2] }; }""", z0)
        pg.mouse.move(*at(dense)); pg.mouse.wheel(0, 100); settle(pg, 120); pg.mouse.wheel(0, -100); settle(pg)
        spine = zf(); pg.screenshot(path=os.path.join(SHOTS, "point_spine.png"))
        pg.mouse.move(*at(hi)); pg.mouse.wheel(0, 100); settle(pg, 120); pg.mouse.wheel(0, -100); settle(pg)
        liver = zf(); pg.screenshot(path=os.path.join(SHOTS, "point_liver.png"))
        check("held bone: with the pointer on the spine the other scan goes to the slice the bones give, with the pointer on the organ to the organ's slice",
              abs(spine - dense["bones"]) <= 1 and abs(dense["soft"] - dense["bones"]) <= 1 and abs(liver - spine) >= 3,
              f"baseline slice {z0 + 1}: spine at x {dense['x']} y {dense['y']} gives follow-up slice {spine + 1} (by the bones {dense['bones'] + 1:.1f}), the organ at x {hi['x']} y {hi['y']} gives {liver + 1}")
    else:
        print("  (this alignment was made before matched bone was held in place: the check of the spine against the organ is left out)")
    # the other way round
    q = pg.evaluate("() => { const m = RA.mapTo('followup', %d, %d, RA.S.view.baseline.z); return [m[0], m[1]]; }" % (hi["x"], hi["y"]))
    pg.mouse.move(*pg.evaluate(TO_CLIENT, ["followup", q[0], q[1]])); pg.mouse.wheel(0, 100); settle(pg, 120); pg.mouse.wheel(0, -100); settle(pg)
    wantb = state(pg, "(() => { const q = RA.pointerIn('followup'); return q ? Math.round(RA.mapTo('baseline', q[0], q[1], RA.S.view.followup.z)[2]) : null; })()")
    m = pg.evaluate(MARK, "baseline")
    check("the same from the follow-up scan: scrolling there moves the baseline scan to the slice of the place under the pointer, with a cross on it", wantb is not None and zb() == wantb and m and m["here"] and m["blue"] > 10,
          f"follow-up slice {zf() + 1}, baseline slice {zb() + 1}, wanted {wantb}, cross {m}")
    # by the bones
    pg.evaluate("(z) => setSlice('baseline', z)", z0); settle(pg)
    pg.click("#toolbar .linkseg [data-link=bones]"); settle(pg)
    res = []
    for q in (lo, hi):
        pg.mouse.move(*at(q)); pg.mouse.wheel(0, 100); settle(pg, 120); pg.mouse.wheel(0, -100); settle(pg)
        res.append((zf(), round(q["bones"][2]), pg.evaluate(MARK, "followup")))
    check("with Bones the same two places are paired by the skeleton alone, each where the rigid part puts it, and the cross is on it",
          all(r[0] == r[1] and r[2] and r[2]["here"] for r in res) and abs(res[0][0] - res[1][0]) < abs(got["high"][1] - got["low"][1]),
          f"follow-up slices {res[0][0] + 1} and {res[1][0] + 1}: the patient lies tilted by that much (by soft tissue {got['low'][1] + 1} and {got['high'][1] + 1})")
    # Off
    pg.click("#toolbar .linkseg [data-link=off]"); settle(pg); before = zf()
    pg.mouse.move(*at(hi)); pg.mouse.wheel(0, 100); pg.mouse.wheel(0, 100); pg.mouse.wheel(0, 100); settle(pg)
    m = pg.evaluate(MARK, "followup")
    pg.mouse.down(); pg.mouse.up(); settle(pg)
    check("with Off each scan scrolls on its own and a click moves nothing; the cross still shows where the place is", zb() == z0 + 3 and zf() == before and m is not None, f"baseline slice {zb() + 1}, follow-up slice {zf() + 1}, cross for slice {m['z'] + 1}" if m else "")
    pg.click("#toolbar .linkseg [data-link=soft]"); settle(pg)
    b = pg.locator("#toolbar").bounding_box(); pg.mouse.move(b["x"] + 5, b["y"] + 5); settle(pg)
    check("the cross goes when the pointer leaves the scan", pg.evaluate(MARK, "followup") is None and pg.evaluate(MARK, "baseline") is None)
    check("the switch's tips say that the place under the pointer is what is paired", "under the mouse pointer" in state(pg, "document.querySelector('#toolbar .linkseg [data-link=soft]').title")
          and "under the mouse pointer" in state(pg, "document.querySelector('#toolbar .linkseg [data-link=bones]').title"))


FIT = """() => ({ on: [...document.querySelectorAll('#fitSw button')].map(b => [b.textContent, b.classList.contains('on'), b.disabled]), note: document.getElementById('fitNote').hidden ? null : document.getElementById('fitNote').textContent,
  box: ['baseline', 'followup'].map(k => { const r = RA.PANES[k].cv.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map(v => Math.round(v * 10) / 10); }), msg: document.getElementById('msg').textContent })"""
HASH = """(k) => { const cv = RA.PANES[k].cv, d = cv.getContext('2d').getImageData(0, 0, cv.width, cv.height).data; let h = 0; for (let i = 0; i < d.length; i += 4) h = (h * 31 + d[i] + 3 * d[i + 1] + 7 * d[i + 2]) | 0; return h; }"""
FIT_SHOWN = "() => RA.PANES.baseline.shown === RA.S.view.baseline.z && !!getSlice('fitted', RA.S.view.baseline.z)"
FIT_AGAINST = """(z) => { const B = getSlice('baseline', z), F = getSlice('fitted', z), nx = RA.V.baseline.nx, ny = RA.V.baseline.ny, fu = RA.V.followup, out = { n: 0, same: [], paired: [], unfit: [] };
  // the reshaped picture against the follow-up scan itself, at the place the page's own table gives for each baseline place; and against the baseline, beside the follow-up slice the page pairs with this one
  const zp = RA.S.view.followup.z, P = getSlice('followup', zp);
  for (let y = 8; y < ny - 8; y += 9) for (let x = 8; x < nx - 8; x += 9) { const b = B[y * nx + x]; if (b < -300) continue;
    const f = F[y * nx + x]; if (f <= -32768) continue;
    const m = RA.mapTo('followup', x, y, z); if (!m) continue;
    const mx = Math.round(m[0]), my = Math.round(m[1]), mz = Math.round(m[2]); if (mx < 0 || my < 0 || mz < 0 || mx >= fu.nx || my >= fu.ny || mz >= fu.nz) continue;
    const S2 = getSlice('followup', mz); if (!S2) continue;
    out.n++; out.same.push(Math.abs(f - S2[my * fu.nx + mx])); out.unfit.push(Math.abs(Math.max(-200, Math.min(400, f)) - Math.max(-200, Math.min(400, b))));
    if (P && fu.nx === nx && fu.ny === ny) out.paired.push(Math.abs(Math.max(-200, Math.min(400, P[y * nx + x])) - Math.max(-200, Math.min(400, b)))); }
  const med = a => a.length ? a.sort((p, q) => p - q)[a.length >> 1] : null, mean = a => a.length ? a.reduce((p, q) => p + q, 0) / a.length : null;
  return { n: out.n, same_median: med(out.same), fitted_vs_baseline: mean(out.unfit), paired_vs_baseline: mean(out.paired), paired_slice: zp }; }"""


def fitted(pg):
    """The follow-up scan reshaped by the alignment onto the baseline slice, shown in the baseline panel (patient 7: no pairing of whole slices is right everywhere)."""
    case = os.environ.get("CHECK_PAIRING_CASE", "p007_abdomen_dicom")
    pg.goto(f"{URL}/?case={case}"); pg.wait_for_function(SHOWN, timeout=120000); pg.wait_for_function(LOADED, timeout=300000)
    pg.wait_for_function("() => RA.PM.data", timeout=60000)
    pg.evaluate("() => resetView()"); settle(pg)
    size = state(pg, "RA.S.data.scans.baseline.size")
    z0 = int(os.environ.get("CHECK_POINT_SLICE", round(size[2] * 0.87)))
    pg.evaluate("(z) => setSlice('baseline', z)", z0); settle(pg)
    pg.mouse.move(*centre(pg, "followup")); pg.mouse.move(5, 5); settle(pg)      # no pointer over a scan: no cross
    a = pg.evaluate(FIT); hb, hf, zf = pg.evaluate(HASH, "baseline"), pg.evaluate(HASH, "followup"), state(pg, "RA.S.view.followup.z")
    check("the baseline panel has a switch 'Baseline | Follow-up, fitted', on 'Baseline', with no note over the picture", [x[0] for x in a["on"]] == ["Baseline", "Follow-up, fitted"] and a["on"][0][1] and not a["on"][1][1]
          and not a["on"][0][2] and a["note"] is None, a["on"])
    check("nothing of the reshaped scan is fetched before it is asked for", state(pg, "RA.V.fitted.blocks.size") == 0)
    t0 = time.time(); pg.keyboard.press("f"); pg.wait_for_function(FIT_SHOWN, timeout=60000); first = time.time() - t0; settle(pg)
    b = pg.evaluate(FIT); hb2 = pg.evaluate(HASH, "baseline")
    check("key F shows the follow-up reshaped onto this slice, with a note that says so and that it is not for measuring", b["on"][1][1] and not b["on"][0][1] and b["note"] and "reshaped" in b["note"] and "Not for measuring" in b["note"] and hb2 != hb,
          f"{b['note']} (first picture after {first:.1f} s)")
    check("neither picture moves or changes size, and the follow-up panel stays as it was", b["box"] == a["box"] and pg.evaluate(HASH, "followup") == hf and state(pg, "RA.S.view.followup.z") == zf, b["box"])
    check("the two pictures are level and of one size", a["box"][0][1:] == a["box"][1][1:], a["box"])
    pg.screenshot(path=os.path.join(SHOTS, "fitted_on.png"))
    pg.wait_for_function("() => RA.V.fitted.blocks.size >= Math.ceil(RA.V.fitted.nz / 8)", timeout=300000)
    q = pg.evaluate(FIT_AGAINST, z0)
    check("the reshaped picture holds the follow-up's own values, at the places the alignment gives", q["n"] >= 200 and q["same_median"] is not None and q["same_median"] <= 25,
          f"{q['n']} places in the patient on baseline slice {z0 + 1}: median difference {q['same_median']} HU between the reshaped picture and the follow-up voxel the page's table points to")
    if q["paired_vs_baseline"] is not None:
        check("on this slice the reshaped follow-up is closer to the baseline than the follow-up slice the page pairs with it", q["fitted_vs_baseline"] < q["paired_vs_baseline"],
              f"mean difference to the baseline inside the patient: reshaped {q['fitted_vs_baseline']:.0f} HU, follow-up slice {q['paired_slice'] + 1} as scanned {q['paired_vs_baseline']:.0f} HU")
    # the change colours and the outlines stay on top; the HU under the pointer is the picture's
    pg.keyboard.press("s"); pg.wait_for_function("() => getSlice('change', RA.S.view.baseline.z) !== null", timeout=60000); settle(pg, 400)   # the first time after a server start the map is read from disk: seconds
    check("the colours of 'Changes since baseline' are drawn over the reshaped picture too", pg.evaluate(COLOURED, "baseline") > 200 and pg.evaluate(FIT)["note"], f"{pg.evaluate(COLOURED, 'baseline')} coloured pixels")
    lv = pg.evaluate(FIT)["box"]
    check("with the key to the colours showing above the baseline picture, the two pictures are still level and of one size", lv[0][1:] == lv[1][1:] and not state(pg, "document.getElementById('legend').hidden"), lv)
    pg.keyboard.press("s"); settle(pg, 300)
    # scrolling stays instant
    pg.mouse.move(*centre(pg, "baseline"))
    times = pg.evaluate("""async (z0) => { const out = []; for (let i = 1; i <= 30; i++) { const z = z0 - i, t = performance.now(); setSlice('baseline', z);
        await new Promise(r => { const go = () => (RA.PANES.baseline.shown === z ? r() : requestAnimationFrame(go)); go(); }); out.push(performance.now() - t); } return out.sort((a, b) => a - b); }""", z0)
    check("scrolling with the reshaped picture on is as quick as without: one step in under 50 ms", times[len(times) // 2] < 50 and times[-1] < 250, f"30 steps: median {times[len(times) // 2]:.0f} ms, slowest {times[-1]:.0f} ms")
    pg.evaluate("(z) => setSlice('baseline', z)", z0); settle(pg)
    # measuring is done on the scan as taken
    pg.mouse.move(5, 5); pg.keyboard.press("m"); pg.wait_for_timeout(150)
    tool = state(pg, "RA.S.tool && RA.S.tool.kind")
    x, y = centre(pg, "baseline"); pg.mouse.move(x, y); pg.mouse.down(); pg.wait_for_timeout(120)
    c = pg.evaluate(FIT)
    pg.keyboard.press("Escape"); pg.mouse.up(); pg.wait_for_timeout(200); pg.mouse.move(5, 5); settle(pg)
    check("pressing the mouse with the ruler on the reshaped picture brings the baseline scan back first, and says why", tool == "rule" and c["on"][0][1] and c["note"] is None and "as it was taken" in c["msg"], f"{c['msg']}")
    check("nothing was measured by that press", state(pg, "!RA.S.pend && !RA.S.drag"), state(pg, "RA.S.data.lesions.length"))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(150)
    pg.locator("#fitSw button[data-fit='1']").click(); pg.wait_for_function(FIT_SHOWN, timeout=30000); settle(pg)
    d = pg.evaluate(FIT)
    pg.locator("#fitSw button[data-fit='0']").click(); settle(pg)
    e = pg.evaluate(FIT)
    check("the switch does the same as the key, and switching back gives exactly the baseline picture there was", d["on"][1][1] and d["note"] and e["on"][0][1] and e["note"] is None and pg.evaluate(HASH, "baseline") == hb and e["box"] == a["box"])
    pg.screenshot(path=os.path.join(SHOTS, "fitted_off.png"))


def wait_al(pg, timeout=600):  # a re-alignment started from the alignment check: wait for it and for the new pictures
    pg.wait_for_function("() => RA.S.data && RA.S.data.job && RA.S.data.job.state === 'running'", timeout=20000)
    pg.wait_for_function(IDLE, timeout=timeout * 1000)
    pg.wait_for_function(AL_READY, timeout=120000)
    pg.wait_for_timeout(500)


def al_drag(pg, name, dx, dy):  # drag the follow-up skeleton in one of the two pictures, by screen pixels
    b = pg.locator(f"#av_{name}").bounding_box()
    x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
    pg.mouse.move(x, y); pg.mouse.down(); pg.mouse.move(x + dx / 2, y + dy / 2, steps=5); pg.mouse.move(x + dx, y + dy, steps=5); pg.mouse.up()
    pg.wait_for_timeout(250)


def align(pg):
    b, f = [p for p in pairs() if p[0]["patient"] == 8 and p[0]["region"] == "abdomen"][2]
    pg.goto(URL); pg.wait_for_function(SHOWN, timeout=120000)
    pg.click("#btnNew")
    pg.wait_for_function("() => RA.S.data && !RA.S.data.meta.preset && RA.S.data.stage === 'empty'", timeout=20000)
    created.append(state(pg, "RA.S.cid"))
    for k, src in (("baseline", b), ("followup", f)):
        pg.fill(f"#path_{k}", src["image"]); pg.fill(f"#thick_{k}", str(src["slice_thickness"])); pg.click(f"#pathgo_{k}"); wait_job(pg)
    d = state(pg, "RA.S.data"); reg = d["registration"]; auto, auto_map = reg["bone_overlap"], d["slice_map"]
    sz_f, mid = d["scans"]["followup"]["spacing_mm"][2], d["scans"]["baseline"]["size"][2] // 2
    check("a pair that is lined up: the Alignment tab says so in plain words, no warning bar", reg["verdict"] == "looks right" and text(pg, "alignBadge") == "lined up" and hidden(pg, "alignBar")
          and state(pg, "document.getElementById('tabScans').classList.contains('on')"), f"tab: '{text(pg, 'tabAlign')}', bone overlap {auto}")
    on = lambda i: state(pg, f"document.getElementById('{i}').classList.contains('on')")

    # 1. the tab itself
    pg.click("#tabAlign"); pg.wait_for_function(AL_READY, timeout=120000); pg.wait_for_timeout(400)
    c0 = pg.evaluate(AL_COLOURS)
    check("the Alignment tab shows the two skeletons from the front and from the side, mostly white when lined up",
          all(c0[n]["white"] > 2000 and c0[n]["white"] > c0[n]["magenta"] + c0[n]["green"] for n in ("front", "side")), c0)
    check("it says 'Lined up' and what to do if that is not right", text(pg, "avVerdict") == "Lined up" and "Drag the green skeleton" in text(pg, "avHow"), f"{text(pg, 'avVerdict')}: {text(pg, 'avDetail')} / {text(pg, 'avHow')}")
    check("it is a tab: the scans are out of the way, the tab is marked, and no button asks for anything", hidden(pg, "panes") and on("tabAlign") and not on("tabScans") and all(hidden(pg, i) for i in ("avApply", "avUndo", "avAuto", "avSuggest", "avExact")))
    above = pg.evaluate("() => document.getElementById('avHow').getBoundingClientRect().bottom <= document.getElementById('av_front').getBoundingClientRect().top")
    check("what to do is written right under the verdict, above the pictures, and the help beside the lesion list is about this tab", above and "green skeleton" in text(pg, "help") and "Wheel" not in text(pg, "help"), text(pg, "help"))
    row = pg.evaluate("() => { const e = [...document.querySelectorAll('#compat .cf')].find(e => e.dataset.item === 'Alignment'); return e ? e.textContent : document.getElementById('secCompat').textContent; }")
    check("the comparison box uses the same words as the tab", "lined up" in row and "looks right" not in row, row.strip()[:160])
    words = pg.evaluate("() => [...document.querySelectorAll('#tabs button, #alignView button')].map(b => b.textContent.trim())")
    check("the buttons have ordinary names", ["Apply", "Cancel", "Reset to automatic"] == [w for w in words if w in ("Apply", "Cancel", "Reset to automatic")] and not any("back" in w.lower() for w in words), words)
    pg.screenshot(path=os.path.join(SHOTS, "align_ok.png"))

    # 2. dragging
    k, sp = state(pg, "RA.AL.scale"), state(pg, "RA.AL.data.spacing_mm")
    al_drag(pg, "front", 60, 120)
    sh = state(pg, "RA.AL.shift")
    check("dragging in the front picture moves the follow-up skeleton sideways and up or down", abs(sh["x"] - round(60 / k) * sp) <= sp and abs(sh["z"] + round(120 / k) * sp) <= sp and sh["y"] == 0, f"{sh} mm for a drag of 60 x 120 screen pixels")
    c1 = pg.evaluate(AL_COLOURS)
    check("the pictures show the two skeletons apart while it is dragged", c1["front"]["white"] < 0.7 * c0["front"]["white"] and c1["side"]["white"] < 0.8 * c0["side"]["white"], c1)
    check("the page calls it a preview, says how far it was moved and offers Apply and Cancel", text(pg, "avVerdict") == "Preview" and "mm" in text(pg, "avHow") and not hidden(pg, "avApply") and not hidden(pg, "avUndo"),
          f"{text(pg, 'avVerdict')}: {text(pg, 'avDetail')} / {text(pg, 'avHow')}")
    al_drag(pg, "side", 40, 0)
    sh2 = state(pg, "RA.AL.shift")
    check("dragging in the side picture moves it front to back", abs(sh2["y"] - round(40 / k) * sp) <= sp and sh2["x"] == sh["x"] and sh2["z"] == sh["z"], sh2)
    pg.keyboard.press("ArrowLeft"); pg.keyboard.press("ArrowUp"); pg.wait_for_timeout(150)
    sh3 = state(pg, "RA.AL.shift")
    check("arrow keys nudge it one step", sh3["y"] == sh2["y"] - sp and sh3["z"] == sh2["z"] + sp, sh3)
    pg.screenshot(path=os.path.join(SHOTS, "align_dragging.png"))
    pg.click("#tabScans"); settle(pg); pg.click("#tabAlign"); pg.wait_for_timeout(300)
    check("a look at the scans and back: the move that was not applied is still there", state(pg, "RA.AL.shift") == sh3 and not hidden(pg, "avApply"))
    pg.click("#avUndo"); pg.wait_for_timeout(150)
    check("Cancel drops the move", state(pg, "RA.AL.shift") == {"x": 0, "y": 0, "z": 0} and hidden(pg, "avApply") and text(pg, "avVerdict") == "Lined up")

    # 3. a position far from right, applied: it stays where it was put
    al_drag(pg, "front", 0, 150)
    moved = state(pg, "RA.AL.shift")
    pg.click("#avApply"); wait_al(pg)
    d = state(pg, "RA.S.data"); reg = d["registration"]
    slices = (d["slice_map"][mid] - auto_map[mid]) * sz_f
    check("Apply uses the position that was set, even a wrong one: the tool does not pull it somewhere else", reg.get("placed") and reg.get("shifted_mm", 99) <= 10 and abs(slices + moved["z"]) <= 10 + sz_f + sp,
          f"moved {moved['z']} mm; baseline slice {mid + 1} now goes to a follow-up slice {slices:.0f} mm away from before; bone overlap {reg['bone_overlap']} ({reg['verdict']}); {reg.get('hint_policy')}")
    check("the tab says so, says it is probably not lined up and that the automatic alignment fitted better", text(pg, "avVerdict") == "Probably not lined up" and "where you put it" in text(pg, "avHow")
          and "fitted the bones better" in text(pg, "avDetail") and not hidden(pg, "avAuto"), f"{text(pg, 'avDetail')} / {text(pg, 'avHow')}")
    sug = reg.get("suggestion")
    check("if the tool thinks the bones fit better elsewhere it only offers that", (sug is None and hidden(pg, "avSuggest")) or (sug is not None and not hidden(pg, "avSuggest") and "would shift it" in text(pg, "avHow")),
          f"suggestion: {sug and dict((k, v) for k, v in sug.items() if k != 'rigid')}")
    c2 = pg.evaluate(AL_COLOURS)
    check("the new pictures show the skeletons apart", state(pg, "RA.AL.shift") == {"x": 0, "y": 0, "z": 0} and c2["front"]["white"] < 0.7 * c0["front"]["white"], c2["front"])
    pg.screenshot(path=os.path.join(SHOTS, "align_apart.png"))
    pg.click("#tabScans"); settle(pg)
    check("on the Scans tab a warning bar says the scans are probably not lined up, and so does the tab", not hidden(pg, "alignBar") and "probably not lined up" in text(pg, "alignBarText") and text(pg, "alignBadge") == "probably not lined up", text(pg, "alignBarText"))
    pg.screenshot(path=os.path.join(SHOTS, "align_bar.png"))
    pg.evaluate("() => { realign({}); }")
    pg.wait_for_function("() => RA.S.data.job && RA.S.data.job.state === 'running'", timeout=20000); pg.wait_for_function(IDLE, timeout=600000)
    pg.wait_for_function("() => RA.AL.open", timeout=20000); pg.wait_for_function(AL_READY, timeout=120000)
    check("when an alignment ends as 'probably not lined up' the Alignment tab opens by itself", state(pg, "RA.AL.open") and hidden(pg, "panes") and on("tabAlign"))

    # 4. dragged back, but 14 mm short: the position is kept, and the rest is offered as a suggestion
    k2 = state(pg, "RA.AL.scale")
    al_drag(pg, "front", 0, moved["z"] / sp * k2 + 7 * k2)
    back = state(pg, "RA.AL.shift")
    pg.click("#avApply"); wait_al(pg)
    d = state(pg, "RA.S.data"); reg = d["registration"]; sug = reg.get("suggestion") or {}
    off = max(abs(a - c) for a, c in zip(d["slice_map"], auto_map))
    check("dragged back 14 mm short of the right place: the position is kept as set, not moved by the tool", reg.get("placed") and reg.get("hint_kept") and reg.get("shifted_mm") == 0 and reg["deformable"] is False and 8 <= off * sz_f <= 22,
          f"dragged {back['z']} mm (needed {-moved['z']}); {reg.get('hint_policy')}; bone overlap {reg['bone_overlap']} ({reg['verdict']}); the scans now differ from the automatic alignment by up to {off * sz_f:.0f} mm ({off} slices)")
    check("the tool offers the rest as a suggestion with 'Show me'", 10 < sug.get("moved_mm", 0) < 20 and not hidden(pg, "avSuggest") and "would shift it" in text(pg, "avHow"),
          f"{text(pg, 'avHow')} {dict((k, v) for k, v in sug.items() if k != 'rigid')}")
    pg.screenshot(path=os.path.join(SHOTS, "align_suggestion.png"))
    pg.click("#avSuggest"); pg.wait_for_timeout(300)
    shown = state(pg, "RA.AL.shift")
    c3 = pg.evaluate(AL_COLOURS)
    share = lambda c: c["white"] / max(1, c["white"] + c["magenta"] + c["green"])
    check("'Show me' previews the suggestion in the pictures; nothing is applied", abs(shown["z"] - sug["shift_mm"][2]) < 0.01 and "the tool's suggestion" in text(pg, "avHow") and not hidden(pg, "avApply")
          and share(c3["front"]) > share(c2["front"]) and state(pg, "RA.S.data.registration.hint_kept"), f"{text(pg, 'avHow')}; white share {share(c3['front']):.2f}")
    pg.click("#avApply"); wait_al(pg)
    d = state(pg, "RA.S.data"); reg = d["registration"]
    off = max(abs(a - c) for a, c in zip(d["slice_map"], auto_map))
    check("applying the suggestion lines the scans up where the automatic alignment had them", reg.get("placed") and d["align_hints"][0].get("from_suggestion") and reg["verdict"] == "looks right" and abs(reg["bone_overlap"] - auto) < 0.03 and off <= 1
          and text(pg, "avVerdict") == "Lined up" and not reg.get("suggestion"),
          f"{reg.get('hint_policy')}; bone overlap {reg['bone_overlap']} (automatic {auto}); slice map differs by at most {off} slice(s); {text(pg, 'avHow')}")
    c4 = pg.evaluate(AL_COLOURS)
    check("the pictures are mostly white again", abs(share(c4["front"]) - share(c0["front"])) < 0.05, f"white share {share(c4['front']):.2f} (at the start {share(c0['front']):.2f}, apart {share(c2['front']):.2f})")
    pg.screenshot(path=os.path.join(SHOTS, "align_fixed.png"))

    # 5. reset, then a careful drag: the tool may shift it a little, says how much, and can be told not to
    pg.click("#avAuto"); wait_al(pg)
    d = state(pg, "RA.S.data")
    check("'Reset to automatic' drops the user's position", not d["align_hints"] and not d["registration"].get("placed") and abs(d["registration"]["bone_overlap"] - auto) < 0.01 and hidden(pg, "avAuto"), f"bone overlap {d['registration']['bone_overlap']}")
    k3 = state(pg, "RA.AL.scale")
    al_drag(pg, "front", 0, 3 * k3)
    near = state(pg, "RA.AL.shift")
    pg.click("#avApply"); wait_al(pg)
    reg = state(pg, "RA.S.data.registration")
    soft = reg.get("soft_moved_mm") or 0
    check("a position set 6 mm off: the tool shifts it by no more than 10 mm to fit the bones (soft tissue at most 5 mm more) and says by how much", reg.get("placed") and 0.5 <= reg.get("shifted_mm", 99) - soft <= 10 and soft <= 5 and reg["verdict"] == "looks right"
          and "the tool shifted it" in text(pg, "avHow") and not hidden(pg, "avExact"), f"dragged {near['z']} mm; {text(pg, 'avHow')}; of that {soft} mm by aligning soft tissue; turned {reg.get('turned_deg')} degrees; bone overlap {reg['bone_overlap']}")
    pg.click("#avExact"); wait_al(pg)
    reg = state(pg, "RA.S.data.registration")
    check("'Use exactly my position' takes the shift out again", reg.get("placed") and reg.get("hint_kept") and reg.get("shifted_mm") == 0 and "exactly where you put it" in text(pg, "avHow") and hidden(pg, "avExact"),
          f"{text(pg, 'avHow')}; bone overlap {reg['bone_overlap']} ({reg['verdict']})")
    pg.click("#avAuto"); wait_al(pg)

    # 6. the soft-tissue switch under Advanced, leaving with Esc
    pg.click("#avMore summary"); pg.uncheck("#chkDeform"); wait_al(pg)
    reg = state(pg, "RA.S.data.registration")
    check("aligning soft tissue can be switched off under Advanced", reg["deformable"] is False and not hidden(pg, "avAuto"), f"bone overlap {reg['bone_overlap']}")
    pg.click("#avAuto"); wait_al(pg)
    pg.keyboard.press("Escape"); settle(pg)
    check("Esc goes back to the Scans tab, which is drawn again, with its own help", not state(pg, "RA.AL.open") and not hidden(pg, "panes") and hidden(pg, "alignBar") and on("tabScans") and state(pg, "RA.S.data.registration.deformable") is True
          and "Wheel" in text(pg, "help"))

    # 6. a pair the tool's first try gets wrong (follow-up scan cut short, position information reset): it tries again by itself
    import subprocess
    tmp = tempfile.mkdtemp(dir=os.environ.get("RECIST_CHECK_TMP") or None)
    hard = os.path.join(tmp, "hard_followup.nii.gz")
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = subprocess.run([os.path.join(os.path.dirname(here), ".venv/bin/python"), os.path.join(here, "make_hard_followup.py"), "7", "abdomen", "20210802", hard], capture_output=True, text=True, check=True).stdout.split()
    pg.click("#btnNew")
    pg.wait_for_function("() => RA.S.data && !RA.S.data.meta.preset && RA.S.data.stage === 'empty'", timeout=20000)
    created.append(state(pg, "RA.S.cid"))
    for kk, path, th in (("baseline", out[0], out[1]), ("followup", hard, out[2])):
        pg.fill(f"#path_{kk}", path); pg.fill(f"#thick_{kk}", th); pg.click(f"#pathgo_{kk}"); wait_job(pg)
    d = state(pg, "RA.S.data"); reg = d["registration"]
    check("on a pair its first try gets wrong the tool tries again by itself and keeps the better result", reg.get("second_try_kept") and reg["verdict"] == "looks right" and not d["align_hints"] and hidden(pg, "alignBar"),
          f"{reg.get('second_try')}; {d['timings_s'].get('register')}s")
    pg.click("#tabAlign"); pg.wait_for_function(AL_READY, timeout=120000); pg.wait_for_timeout(400)
    c = pg.evaluate(AL_COLOURS)
    check("the Alignment tab shows the shorter follow-up scan in its place and says a second try was needed", "tried again" in text(pg, "avDetail") and c["front"]["white"] > c["front"]["green"], f"{text(pg, 'avDetail')} {c['front']}")
    pg.screenshot(path=os.path.join(SHOTS, "align_second_try.png"))


def drag_box(pg, k, box, pad=1.5):
    pg.evaluate("([k, z]) => { setSlice(k, z, false); resetView(); }", [k, box["z"]]); settle(pg)
    x0, y0 = pg.evaluate(TO_CLIENT, [k, box["x0"] - pad, box["y0"] - pad]); x1, y1 = pg.evaluate(TO_CLIENT, [k, box["x1"] + pad, box["y1"] + pad])
    pg.mouse.move(x0, y0); pg.mouse.down(); pg.mouse.move((x0 + x1) / 2, (y0 + y1) / 2, steps=4); pg.mouse.move(x1, y1, steps=4); pg.mouse.up()


def lesions(pg):
    info = json.load(open(sys.argv[2]))
    A = info["targets"]["A"]
    pg.goto(URL); pg.wait_for_function(SHOWN, timeout=120000)
    pg.click("#btnNew")
    pg.wait_for_function("() => RA.S.data && !RA.S.data.meta.preset && RA.S.data.stage === 'empty'", timeout=20000)
    cid = state(pg, "RA.S.cid"); created.append(cid)
    # both scans asked for one right after the other: the second waits for the first
    for k, i in (("baseline", 0), ("followup", 1)):
        pg.fill(f"#path_{k}", info[k]); pg.fill(f"#thick_{k}", str(info["thickness"][i])); pg.click(f"#pathgo_{k}")
    t0 = time.time()
    pg.wait_for_function("() => RA.S.data.scans.baseline && RA.S.data.scans.followup && RA.S.data.registration && !(RA.S.data.job && RA.S.data.job.state === 'running')", timeout=300000)
    settle(pg, 500)
    reg = state(pg, "RA.S.data.registration")
    check("two scans asked for back to back both load, then align", reg is not None, f"{time.time() - t0:.0f}s; {reg['verdict']} {reg['bone_overlap']}")

    # find lesions
    t0 = time.time()
    pg.click("#findBox button[data-region=abdomen]"); wait_job(pg, 900)
    d = state(pg, "RA.S.data"); r = d["response_preview"]
    check("'Find lesions: Abdomen' fills the list", d["stage"] == "lesions" and len(d["lesions"]) >= 10, f"{len(d['lesions'])} lesions in {time.time() - t0:.0f}s: {d['counts']}")
    check("same draft as the unattended run of this pair (PR, sum 77.2 -> 36.4 mm, -52.9%)", r.get("category") == "PR" and abs(r["baseline_sum_mm"] - 77.2) < 0.1 and abs(r["followup_sum_mm"] - 36.4) < 0.1,
          f"{r.get('category')} {r.get('baseline_sum_mm')} -> {r.get('followup_sum_mm')} ({r.get('change_vs_baseline_pct')}%), targets {d['targets']['selected']}")
    settle(pg, 600)
    check("the page jumps to the first target, with its outline drawn", state(pg, "RA.S.sel") == d["targets"]["selected"][0] and pg.evaluate(COLOURED, "baseline") > 100, f"selected {state(pg, 'RA.S.sel')}, slice {state(pg, 'RA.S.view.baseline.z') + 1}")
    pg.screenshot(path=os.path.join(SHOTS, "found.png"))

    # the physician adds the lymph node the models do not propose: a box dragged with the mouse on the baseline scan
    n0 = len(d["lesions"])
    pg.select_option("#newType", "node"); pg.fill("#newOrgan", "abdomen"); pg.click("#btnDraw")
    t0 = time.time(); drag_box(pg, "baseline", A["baseline"])
    pg.wait_for_function(f"() => RA.S.data.lesions.length === {n0 + 1} && RA.S.sel", timeout=180000); settle(pg, 400)
    lid = state(pg, "RA.S.sel"); l = state(pg, f"RA.S.data.lesions.find(l => l.id === '{lid}')")
    fu = l.get("followup") or {}
    check("a box dragged on the baseline scan becomes a measured lesion", l["type"] == "node" and abs(l["baseline"]["short_mm"] - A["reported"][0]) <= 0.2 * A["reported"][0],
          f"{lid}: short axis {l['baseline']['short_mm']} mm (radiologist {A['reported'][0]:g}) in {time.time() - t0:.0f}s")
    check("the tool proposes where it is on the follow-up scan, as a proposal that does not count yet", fu.get("status") == "proposed" and l["match"] == "check" and l["followup_mm"] is None,
          f"proposed short axis {fu.get('short_mm')} mm (radiologist {A['reported'][1]:g}); {l['match_how']}")
    check("'Accept outline' is offered", state(pg, "!document.getElementById('btnAccept').disabled"))
    # the physician prefers their own outline there: 'Redo here with a box' on the follow-up scan
    pg.click("#btnRedo"); drag_box(pg, "followup", A["followup"])
    pg.wait_for_function(f"() => {{ const l = RA.S.data.lesions.find(l => l.id === '{lid}'); return l && l.followup && l.followup.status === 'measured'; }}", timeout=180000); settle(pg, 400)
    l = state(pg, f"RA.S.data.lesions.find(l => l.id === '{lid}')")
    check("redrawing it with a box on the follow-up scan replaces the proposal", l["match"] == "matched" and abs(l["followup"]["short_mm"] - A["reported"][1]) <= 3,
          f"short axis {l['followup']['short_mm']} mm (radiologist {A['reported'][1]:g}); {l['match_how']}")
    r = state(pg, "RA.S.data.response_preview")
    check("now that it is measurable the tool suggests it as a third target", lid in state(pg, "RA.S.data.targets.selected") and r["n_targets"] == 3,
          f"{r['category']} {r['baseline_sum_mm']} -> {r['followup_sum_mm']} mm ({r['change_vs_baseline_pct']}%); problems: {state(pg, 'RA.S.data.targets.problems')}")
    pg.click(f"tr[data-id='{lid}'] input[type=checkbox]")
    pg.wait_for_function(f"() => !RA.S.data.targets.selected.includes('{lid}')", timeout=20000)
    r2 = state(pg, "RA.S.data.response_preview")
    check("unticking it takes it out of the sum", r2["n_targets"] == 2 and abs(r2["baseline_sum_mm"] - 77.2) < 0.1, f"{r2['category']} {r2['baseline_sum_mm']} -> {r2['followup_sum_mm']} mm")
    pg.click(f"tr[data-id='{lid}'] input[type=checkbox]")
    pg.wait_for_function(f"() => RA.S.data.targets.selected.includes('{lid}')", timeout=20000)
    check("ticking it again puts it back", abs(state(pg, "RA.S.data.response_preview.baseline_sum_mm") - r["baseline_sum_mm"]) < 0.01)

    # matching by hand: separate a matched pair, then put it back by clicking the lesion on the other scan
    m = next(x for x in state(pg, "RA.S.data.lesions") if x["match"] == "matched" and not x["target"] and x["followup"]["status"] == "measured" and len(x["followup"]["parts"]) == 1)
    pg.click(f"tr[data-id='{m['id']}']"); settle(pg)
    n0 = state(pg, "RA.S.data.lesions.length")
    pg.click("#btnUnlink"); pg.wait_for_function(f"() => RA.S.data.lesions.length === {n0 + 1}", timeout=20000); settle(pg)
    d = state(pg, "RA.S.data"); a = next(x for x in d["lesions"] if x["id"] == m["id"]); new = d["lesions"][-1]
    check("'Not the same lesion' splits the entry in two", a["match"] == "not found" and a["followup"] is None and new["match"] == "new" and new["followup"]["long_mm"] == m["followup"]["long_mm"], f"{a['id']}: {a['match']}; {new['id']}: {new['match']} {new['followup']['long_mm']} mm")
    pg.click(f"tr[data-id='{m['id']}']"); settle(pg)
    pg.click("#btnLinkLesion")
    part = new["followup"]["parts"][0]
    pg.evaluate("(z) => { setSlice('followup', z, false); resetView(); }", part["slice"]); settle(pg)
    cx, cy = pg.evaluate(TO_CLIENT, ["followup", (part["bbox_min"][0] + part["bbox_max"][0]) / 2, (part["bbox_min"][1] + part["bbox_max"][1]) / 2])
    pg.mouse.click(cx, cy)
    pg.wait_for_function(f"() => RA.S.data.lesions.length === {n0}", timeout=20000); settle(pg)
    a = state(pg, f"RA.S.data.lesions.find(l => l.id === '{m['id']}')")
    check("'Match with...' and a click on the lesion in the other scan joins them again", a["match"] == "matched" and a["followup"]["long_mm"] == m["followup"]["long_mm"] and a.get("pairing") == "physician", f"{a['id']}: {a['baseline_mm']} -> {a['followup_mm']} mm; {a['match_how']}")

    # the alignment is changed after lesions exist: everything is matched again, the physician's own decisions stay
    before = {x["id"]: (x["match"], x["baseline_mm"], x["followup_mm"], x["target"]) for x in state(pg, "RA.S.data.lesions")}
    pg.click("#tabAlign"); pg.wait_for_function(AL_READY, timeout=120000)
    pg.click("#avMore summary"); pg.uncheck("#chkDeform"); wait_al(pg, 600)
    d = state(pg, "RA.S.data"); after = {x["id"]: (x["match"], x["baseline_mm"], x["followup_mm"], x["target"]) for x in d["lesions"]}
    kept = [i for i in (lid, m["id"]) if before[i] == after.get(i)]
    check("after re-aligning (rigid only), the physician's box and hand-made match are untouched", len(kept) == 2, f"{lid}: {after.get(lid)}; {m['id']}: {after.get(m['id'])}")
    same = sum(1 for i in before if after.get(i) == before[i])
    check("the other lesions are matched again", d["registration"]["deformable"] is False and len(after) >= 10, f"{same} of {len(before)} entries unchanged; before {sum(1 for v in before.values() if v[0] == 'matched')} matched, after {sum(1 for v in after.values() if v[0] == 'matched')} matched; {d['counts']}")
    pg.click("#avAuto"); wait_al(pg, 600)
    pg.click("#tabScans"); settle(pg)
    d = state(pg, "RA.S.data"); again = {x["id"]: (x["match"], x["baseline_mm"], x["followup_mm"], x["target"]) for x in d["lesions"]}
    tg = [i for i in d["targets"]["selected"]]
    check("'Reset to automatic' gives the first matching back for the targets", all(again.get(i) == before.get(i) for i in tg), f"targets {tg}: {[again.get(i) for i in tg]}; {sum(1 for i in before if again.get(i) == before[i])} of {len(before)} entries as before")

    # confirm and report
    pg.fill("#physician", "browser check"); pg.click("#btnConfirm")
    pg.wait_for_function("() => RA.S.data.targets.confirmed", timeout=20000)
    r = state(pg, "RA.S.data.response")
    check("confirming fixes the category", r and r["category"] in ("CR", "PR", "SD", "PD", "NE"), f"{r['category']}: {r['baseline_sum_mm']} -> {r['followup_sum_mm']} mm ({r['change_vs_baseline_pct']}%), by {r['confirmed_by']}")
    pdf = open_url(f"/api/case/{cid}/report.pdf").read()
    check("the PDF report is produced", pdf[:4] == b"%PDF" and len(pdf) > 20000, f"{len(pdf) // 1024} KB")
    pg.screenshot(path=os.path.join(SHOTS, "reviewed.png"))


def copy_example(name, label):
    """A working copy of an example case, as a case of the user's own. Removed again at the end."""
    import shutil
    cid = f"case_check_{int(time.time())}"
    shutil.copytree(os.path.join(EXAMPLES, name), os.path.join(CASES, cid), ignore=shutil.ignore_patterns("history"))
    path = os.path.join(CASES, cid, "case.json")
    d = json.load(open(path))
    d["case_id"] = cid
    d["meta"] = dict(d["meta"], preset=False, label=label)
    json.dump(d, open(path, "w"))
    created.append(cid)
    return cid


LES = "(id) => RA.S.data.lesions.find(l => l.id === id)"
HANDLE = """([k, axis, end, marker]) => { const h = RA.PANES[k].handles.find(h => h.line.axis === axis && h.end === end && !!h.line.marker === !!marker); return h ? [h.x, h.y] : null; }"""


def mouse_line(pg, k, a, b, shot=None):  # press at a, drag to b, release; a and b are voxel positions on the slice shown
    x0, y0 = pg.evaluate(TO_CLIENT, [k, a[0], a[1]]); x1, y1 = pg.evaluate(TO_CLIENT, [k, b[0], b[1]])
    pg.mouse.move(x0, y0); pg.mouse.down(); pg.mouse.move((x0 + x1) / 2, (y0 + y1) / 2, steps=4); pg.mouse.move(x1, y1, steps=4)
    pg.wait_for_timeout(120)
    kind = state(pg, "RA.S.drag && RA.S.drag.type")
    if shot:
        pg.screenshot(path=os.path.join(SHOTS, shot))
    pg.mouse.up()
    return kind


def measure(pg):
    src = open(os.path.join(EXAMPLES, "p008_abdomen_reviewed", "case.json")).read()
    cid = copy_example("p008_abdomen_reviewed", "check: measuring by hand")
    pg.goto(f"{URL}/?case={cid}"); pg.wait_for_function(SHOWN, timeout=120000); pg.wait_for_function(LOADED, timeout=300000)
    sp = state(pg, "RA.S.data.scans.followup.spacing_mm"); spb = state(pg, "RA.S.data.scans.baseline.spacing_mm")
    mm = lambda s_, a, b: ((b[0] - a[0]) * s_[0]) ** 2 + ((b[1] - a[1]) * s_[1]) ** 2
    length = lambda s_, a, b: mm(s_, a, b) ** 0.5
    saved = lambda: pg.wait_for_function("() => !RA.S.pend", timeout=20000)
    cell = lambda lid, col: pg.evaluate("([id, n]) => { const td = document.querySelector(`tr[data-id=\"${id}\"] td:nth-child(${n})`); const h = td.querySelector('.hand'); return { text: td.textContent, hand: !!h, tip: h ? h.title : '' }; }", [lid, col])

    # the ends of a selected lesion's diameter can be dragged
    pg.click('tr[data-id="L1"]'); settle(pg)
    L1 = pg.evaluate(LES, "L1"); tool_mm, tool_sum = L1["followup_mm"], state(pg, "RA.S.data.response_preview.followup_sum_mm")
    n = {k: state(pg, f"RA.PANES.{k}.handles.length") for k in ("baseline", "followup")}
    check("a selected lesion shows round ends on its diameters on both scans", n == {"baseline": 4, "followup": 4}, n)
    check("nothing is marked as drawn by hand to begin with", not cell("L1", 5)["hand"] and not cell("L1", 6)["hand"] and hidden(pg, "btnTool"))
    part = L1["followup"]["parts"][0]
    end = pg.evaluate(HANDLE, ["followup", "long", 1, False]); other_end = part["long_p0"]
    to = [end[0] + 7, end[1] - 9]
    kind = mouse_line(pg, "followup", end, to, shot="measure_drag_end.png"); saved(); settle(pg)
    L1 = pg.evaluate(LES, "L1"); want = length(sp, other_end, to)
    check("dragging an end with the mouse makes the line the physician's own", kind == "handle" and L1["followup_by_hand"] and abs(L1["followup_mm"] - want) < 0.35,
          f"{tool_mm} -> {L1['followup_mm']} mm (the mouse was moved to a {want:.2f} mm line)")
    c6 = cell("L1", 6)
    check("the list marks the value as drawn by hand and says what the tool gave", c6["hand"] and f"{tool_mm:.1f}" in c6["tip"] and abs(float(c6["text"].split()[0]) - L1["followup_mm"]) <= 0.051, c6)   # compared as numbers: at an exact half the page and Python round the last digit differently
    new_sum = state(pg, "RA.S.data.response_preview.followup_sum_mm")
    parts = state(pg, "RA.S.data.lesions.filter(l => l.target).map(l => l.followup_mm)")   # the sum is stored rounded to 0.1 mm, so it is compared with the diameters themselves
    check("the sum of diameters uses the hand-drawn value", L1["followup_mm"] in parts and abs(new_sum - sum(parts)) <= 0.051 and new_sum > tool_sum + 5 and f"{new_sum:.1f}" in text(pg, "sums"),
          f"{text(pg, 'sums')}; targets at follow-up {parts} = {sum(parts):.2f} mm; before the drag the sum was {tool_sum}")
    check("the page says what happened", "by hand" in text(pg, "msg") and f"{tool_mm:.1f}" in text(pg, "msg"), text(pg, "msg"))
    check("the outline is still there and the lesion stays selected", L1["followup"]["labels"] and state(pg, "RA.S.sel") == "L1" and state(pg, "RA.PANES.followup.handles.length") == 4)

    # back to the tool's measurement
    check("'Back to the tool's measurement' is offered", not hidden(pg, "btnTool"))
    pg.click("#btnTool"); pg.wait_for_function("() => !RA.S.data.lesions.find(l => l.id === 'L1').followup_by_hand", timeout=20000); settle(pg)
    L1 = pg.evaluate(LES, "L1")
    check("it restores the tool's diameter and the sum", L1["followup_mm"] == tool_mm and state(pg, "RA.S.data.response_preview.followup_sum_mm") == tool_sum and hidden(pg, "btnTool") and not cell("L1", 6)["hand"],
          L1["followup_mm"])

    # moving the picture still works next to the handles, and a click on an end changes nothing
    cx0 = state(pg, "RA.S.view.followup.cx")
    mouse_line(pg, "followup", [end[0] + 25, end[1] + 25], [end[0] + 45, end[1] + 30]); settle(pg)
    check("dragging away from an end still moves the picture", abs(state(pg, "RA.S.view.followup.cx") - cx0) > 5 and not pg.evaluate(LES, "L1")["followup_by_hand"], f"{cx0:.1f} -> {state(pg, 'RA.S.view.followup.cx'):.1f}")
    x, y = pg.evaluate(TO_CLIENT, ["followup", end[0], end[1]]); pg.mouse.click(x, y); settle(pg)
    check("a click on an end without dragging changes nothing", not pg.evaluate(LES, "L1")["followup_by_hand"] and state(pg, "RA.S.data.version") is not None)

    # the ruler for the selected lesion
    pg.click('tr[data-id="L1"]'); settle(pg)
    pg.click("#btnMeasureSel")
    check("'Measure by hand' switches the ruler on and says what to draw", state(pg, "RA.S.tool && RA.S.tool.kind === 'rule' && RA.S.tool.lesion === 'L1'") and "longest diameter of L1" in text(pg, "msg"), text(pg, "msg"))
    c0 = [(part["bbox_min"][0] + part["bbox_max"][0]) / 2, (part["bbox_min"][1] + part["bbox_max"][1]) / 2]
    x, y = pg.evaluate(TO_CLIENT, ["followup", c0[0], c0[1]]); pg.mouse.click(x, y); settle(pg)
    check("a click without a drag draws nothing and leaves the ruler on", state(pg, "RA.S.tool && RA.S.tool.kind === 'rule'") and not pg.evaluate(LES, "L1")["followup_by_hand"])
    a, b = [c0[0] - 11, c0[1] - 6], [c0[0] + 13, c0[1] + 8]
    # with the ruler switched on, the wheel still scrolls both scans together, and a line moves neither scan
    views = lambda: state(pg, "({ b: RA.S.view.baseline, f: RA.S.view.followup, zoom: RA.S.zoom, linked: RA.S.linked })")
    v0 = views(); smap = state(pg, "RA.S.data.slice_map_back"); nzb = state(pg, "RA.S.data.scans.baseline.size[2]")
    pg.mouse.move(x, y); pg.mouse.wheel(0, 100); pg.wait_for_timeout(250); settle(pg)
    v1 = views()
    here = state(pg, "(() => { const q = RA.pointerIn('followup'); return q ? Math.round(RA.mapTo('baseline', q[0], q[1], RA.S.view.followup.z)[2]) : null; })()")   # the baseline slice for the place under the pointer
    check("with the ruler switched on, the wheel still scrolls both scans together", v1["f"]["z"] != v0["f"]["z"] and v1["b"]["z"] == here and abs(here - smap[v1["f"]["z"]]) <= 3 and state(pg, "RA.S.tool && RA.S.tool.kind === 'rule'"),
          f"follow-up slice {v0['f']['z'] + 1} -> {v1['f']['z'] + 1}, baseline slice {v0['b']['z'] + 1} -> {v1['b']['z'] + 1} (aligned: {smap[v1['f']['z']] + 1})")
    pg.mouse.wheel(0, -100); pg.wait_for_timeout(250); settle(pg)
    pg.evaluate("(v) => { RA.S.view.baseline = v.b; RA.S.view.followup = v.f; redraw(); pump(); }", v0); settle(pg)
    kind = mouse_line(pg, "followup", a, b, shot="measure_ruler.png"); saved(); settle(pg)
    check("a line drawn on the follow-up scan moves neither scan and leaves them scrolling together", views() == v0, f"{v0} -> {views()}")
    L1 = pg.evaluate(LES, "L1"); want = length(sp, a, b)
    check("a line drawn with the ruler becomes the selected lesion's diameter", kind == "rule" and L1["followup_by_hand"] and abs(L1["followup_mm"] - want) < 0.35 and state(pg, "RA.S.tool === null"),
          f"{L1['followup_mm']} mm (drawn: {want:.2f} mm)")
    check("a line drawn on the lesion brings no warning", "by hand" in text(pg, "msg") and "away from" not in text(pg, "msg"), text(pg, "msg"))
    cat = state(pg, "RA.S.data.response_preview")
    check("the draft category is recomputed and shown as not confirmed", cat["category"] in text(pg, "category") and "not confirmed" in text(pg, "category"), f"{text(pg, 'category').strip()}; {text(pg, 'sums')}")
    pg.screenshot(path=os.path.join(SHOTS, "measure_by_hand.png"))

    # slips of the mouse: a line drawn for the selected lesion but somewhere else, and a line of a millimetre
    pg.click("#btnMeasureSel")
    far = [c0[0] + 70, c0[1] - 60]
    mouse_line(pg, "followup", far, [far[0] + 20, far[1] + 6]); saved(); settle(pg)
    check("a line drawn far from the selected lesion's outline is accepted, with a hint that it may be another lesion", pg.evaluate(LES, "L1")["followup_by_hand"] and "away from the outline of L1" in text(pg, "msg"), text(pg, "msg"))
    pg.click("#btnTool"); pg.wait_for_function("() => !RA.S.data.lesions.find(l => l.id === 'L1').followup_by_hand", timeout=20000); settle(pg)
    pg.click("#btnMeasureSel")
    mouse_line(pg, "followup", c0, [c0[0] + 2, c0[1] + 1]); settle(pg)
    check("a line shorter than 2 mm is taken as a slip: nothing is measured and the ruler stays on", state(pg, "RA.S.tool && RA.S.tool.kind === 'rule'") and not pg.evaluate(LES, "L1")["followup_by_hand"])
    mouse_line(pg, "followup", a, b); saved(); settle(pg)

    # a new lesion that is only a line
    n0 = state(pg, "RA.S.data.lesions.length")
    pg.keyboard.press("Escape"); pg.select_option("#newType", "non-node"); pg.fill("#newOrgan", "liver")
    pg.click("#btnMeasure")
    check("'Ruler' in the toolbar is for a new lesion", state(pg, "RA.S.tool && RA.S.tool.kind === 'rule' && !RA.S.tool.lesion") and "longest diameter" in text(pg, "msg"), text(pg, "msg"))
    zb = state(pg, "RA.S.view.baseline.z")
    bp = pg.evaluate(LES, "L1")["baseline"]["parts"][0]
    a, b = [bp["bbox_max"][0] + 30, bp["bbox_min"][1] - 25], [bp["bbox_max"][0] + 58, bp["bbox_min"][1] - 8]
    vb0 = state(pg, "RA.S.view.baseline")
    mouse_line(pg, "baseline", a, b); saved(); settle(pg)
    new = state(pg, "RA.S.sel"); N = pg.evaluate(LES, new); want = length(spb, a, b)
    # the two panels must go on showing the same place after a line was drawn (a user's report: "applying a ruler on screen breaks position sync between panes")
    spot = lambda k, pt: pg.evaluate(SPOT, [k, pt[0], pt[1]])
    mid = lambda p0, p1: [(p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2]
    mk0 = N["followup"]["look_here"]
    on_b, on_f = spot("baseline", mid(a, b)), spot("followup", mid(mk0["p0"], mk0["p1"]))
    zf_drawn = state(pg, "RA.S.view.followup.z")
    check("drawing a line does not move the scan it was drawn on", state(pg, "RA.S.view.baseline") == vb0, f"{vb0} -> {state(pg, 'RA.S.view.baseline')}")
    check("after a line on the baseline scan the two panels still show the same place: the marker is at the same spot of its panel as the line is of its own",
          abs(on_b[0] - on_f[0]) < 0.01 and abs(on_b[1] - on_f[1]) < 0.01 and abs(on_b[0] - 0.5) + abs(on_b[1] - 0.5) > 0.05 and zf_drawn == mk0["slice"],
          f"line at {on_b[0]:.3f}, {on_b[1]:.3f} of the baseline panel; marker at {on_f[0]:.3f}, {on_f[1]:.3f} of the follow-up panel, on follow-up slice {zf_drawn + 1} (marker: {mk0['slice'] + 1})")
    box = pg.locator("#cv_baseline").bounding_box() if pg.locator("#cv_baseline").count() else pg.evaluate("() => { const r = RA.PANES.baseline.cv.getBoundingClientRect(); return { x: r.left, y: r.top, width: r.width, height: r.height }; }")
    px, py = box["x"] + box["width"] * 0.15, box["y"] + box["height"] * 0.85
    pg.mouse.move(px, py); pg.mouse.down(); pg.mouse.move(px + 20, py - 12, steps=3); pg.mouse.move(px + 40, py - 25, steps=3); pg.mouse.up(); pg.wait_for_timeout(200)
    on_b2, on_f2 = spot("baseline", mid(a, b)), spot("followup", mid(mk0["p0"], mk0["p1"]))
    check("moving one scan afterwards moves the other with it, and they still show the same place", abs(on_b2[0] - on_b[0]) > 0.02 and abs(on_b2[0] - on_f2[0]) < 0.01 and abs(on_b2[1] - on_f2[1]) < 0.01,
          f"line at {on_b2[0]:.3f}, {on_b2[1]:.3f}; marker at {on_f2[0]:.3f}, {on_f2[1]:.3f}")
    pg.mouse.move(px, py); pg.mouse.down(); pg.mouse.move(px - 20, py + 12, steps=3); pg.mouse.move(px - 40, py + 25, steps=3); pg.mouse.up(); pg.wait_for_timeout(200)
    pg.mouse.move(box["x"] + box["width"] * 0.15, box["y"] + box["height"] * 0.85); pg.mouse.wheel(0, 100); pg.wait_for_timeout(250); settle(pg)
    zb1, zf1, smap = state(pg, "RA.S.view.baseline.z"), state(pg, "RA.S.view.followup.z"), state(pg, "RA.S.data.slice_map")
    check("scrolling one scan afterwards still takes the other to the aligned slice", zb1 != zb and zf1 == max(0, min(state(pg, "RA.S.data.scans.followup.size[2]") - 1, smap[zb1])), f"baseline slice {zb + 1} -> {zb1 + 1}, follow-up slice {zf1 + 1} (aligned: {smap[zb1] + 1})")
    pg.mouse.wheel(0, -100); pg.wait_for_timeout(250); settle(pg)
    pg.evaluate(f"() => {{ RA.S.view.followup.z = {mk0['slice']}; redraw(); pump(); }}"); settle(pg)
    check("a line drawn with it is a new lesion without an outline, selected in the list", state(pg, "RA.S.data.lesions.length") == n0 + 1 and new != "L1" and N["baseline"]["labels"] == [] and N["organ"] == "liver"
          and abs(N["baseline_mm"] - want) < 0.35 and N["baseline"]["parts"][0]["hand"]["long"]["slice"] == zb and cell(new, 5)["hand"], f"{new}: {N['baseline_mm']} mm, {N['match']}")
    mk = N["followup"] and N["followup"].get("look_here")
    check("the follow-up scan shows where to measure it: a dashed marker on the aligned slice", bool(mk) and state(pg, "RA.S.view.followup.z") == mk["slice"] and state(pg, "RA.PANES.followup.handles.filter(h => h.line.marker).length") == 2
          and cell(new, 6)["text"] == "not found", mk)
    pg.screenshot(path=os.path.join(SHOTS, "measure_new_marker.png"))
    e1 = pg.evaluate(HANDLE, ["followup", "long", 1, True]); e0 = pg.evaluate(HANDLE, ["followup", "long", 0, True])
    to = [e1[0] - 6, e1[1] - 3]
    kind = mouse_line(pg, "followup", e1, to); saved(); settle(pg)
    N = pg.evaluate(LES, new); want = length(sp, e0, to)
    check("dragging an end of the marker measures the lesion at follow-up", kind == "handle" and N["match"] == "matched" and N["followup_by_hand"] and abs(N["followup_mm"] - want) < 0.35 and N["change_pct"] is not None
          and cell(new, 6)["hand"], f"{N['baseline_mm']} -> {N['followup_mm']} mm ({N['change_pct']} %)")
    nt = state(pg, "RA.S.data.response_preview.n_targets")
    pg.click(f'tr[data-id="{new}"] input[type=checkbox]'); pg.wait_for_function(f"() => RA.S.data.response_preview.n_targets === {nt + 1}", timeout=20000); settle(pg)
    r = state(pg, "RA.S.data.response_preview")
    N = pg.evaluate(LES, new)
    check("ticked as a target it counts in the sum", N["target"] and r["n_unmeasured"] == 0 and abs(r["baseline_sum_mm"] - (98.18 + N["baseline_mm"])) < 0.11,
          f"{r['category']}: sum {r['baseline_sum_mm']} -> {r['followup_sum_mm']}")
    check("and the page warns that it is the third target in the liver", "at most 2 per organ" in text(pg, "problems"), text(pg, "problems"))
    check("a lesion without an outline has no 'back to the tool's measurement'", hidden(pg, "btnTool"))

    # the M key, Esc, and staying after a reload
    pg.keyboard.press("m")
    check("M switches the ruler on for the selected lesion", state(pg, f"RA.S.tool && RA.S.tool.kind === 'rule' && RA.S.tool.lesion === '{new}'"))
    pg.keyboard.press("Escape")
    check("Esc switches it off", state(pg, "RA.S.tool === null"))
    pg.reload(); pg.wait_for_function(SHOWN, timeout=120000); pg.wait_for_function("() => RA.S.data.lesions.length > 0", timeout=60000)
    N2, L1b = pg.evaluate(LES, new), pg.evaluate(LES, "L1")
    check("after a reload the hand-drawn diameters are still there", N2["followup_mm"] == N["followup_mm"] and N2["baseline_by_hand"] and L1b["followup_by_hand"] and L1b["followup_mm"] == L1["followup_mm"])
    pg.click(f'tr[data-id="{new}"]'); settle(pg)
    shown = {k: state(pg, f"[RA.S.view.{k}.z, RA.PANES.{k}.handles.length]") for k in ("baseline", "followup")}
    check("clicking its row jumps to its lines on both scans", shown["baseline"] == [N2["baseline"]["parts"][0]["hand"]["long"]["slice"], 2] and shown["followup"] == [N2["followup"]["parts"][0]["hand"]["long"]["slice"], 2], shown)
    pg.screenshot(path=os.path.join(SHOTS, "measure_new_lesion.png"))
    pdf = open_url(f"/api/case/{cid}/report.pdf").read()
    check("the report is written for a case with hand-drawn diameters", pdf[:4] == b"%PDF" and len(pdf) > 50000, f"{len(pdf) // 1024} KB")
    open(os.path.join(SHOTS, "measure_report.pdf"), "wb").write(pdf)
    check("the example the copy was made from is unchanged", open(os.path.join(EXAMPLES, "p008_abdomen_reviewed", "case.json")).read() == src)
    if len(sys.argv) > 2:
        by_hand_only(pg, json.load(open(sys.argv[2])))


def by_hand_only(pg, info):
    """A whole read without any model: new case, two scans, every target drawn with the ruler on both scans.

    The lines have the lengths the dataset's radiologist reported and lie where that radiologist outlined the
    lesion, so the page should arrive at the sum and the category that follow from the radiologist's numbers.
    """
    pg.goto(URL); pg.wait_for_function(SHOWN, timeout=120000)
    pg.click("#btnNew")
    pg.wait_for_function("() => RA.S.data && !RA.S.data.meta.preset && RA.S.data.stage === 'empty'", timeout=20000)
    cid = state(pg, "RA.S.cid"); created.append(cid)
    for k, i in (("baseline", 0), ("followup", 1)):
        pg.fill(f"#path_{k}", info[k]); pg.fill(f"#thick_{k}", str(info["thickness"][i])); pg.click(f"#pathgo_{k}")
    pg.wait_for_function("() => RA.S.data.scans.baseline && RA.S.data.scans.followup && RA.S.data.registration && !(RA.S.data.job && RA.S.data.job.state === 'running')", timeout=300000)
    pg.wait_for_function(LOADED, timeout=300000); settle(pg, 500)
    check("a new case with two aligned scans offers the ruler before any lesion was looked for", state(pg, "!document.getElementById('btnMeasure').disabled && RA.S.data.lesions.length === 0"),
          state(pg, "RA.S.data.registration.verdict"))
    spc = {k: state(pg, f"RA.S.data.scans.{k}.spacing_mm") for k in ("baseline", "followup")}
    thick = {k: state(pg, f"RA.S.data.scans.{k}.spacing_mm[2]") for k in ("baseline", "followup")}
    saved = lambda: pg.wait_for_function("() => !RA.S.pend", timeout=20000)

    def draw(k, box, mm_, button):  # a horizontal line of the given length through the middle of the radiologist's outline, on its largest slice
        cx, cy, half = (box["x0"] + box["x1"]) / 2, (box["y0"] + box["y1"]) / 2, mm_ / spc[k][0] / 2
        pg.evaluate("([k, z, cx, cy]) => { RA.S.zoom = 3; setSlice(k, z, false); RA.S.view[k].cx = cx; RA.S.view[k].cy = cy; redraw(); pump(); }", [k, box["z"], cx, cy]); settle(pg)
        pg.click(button); mouse_line(pg, k, [cx - half, cy], [cx + half, cy]); saved(); settle(pg)

    ids, off, proposed = {}, {}, {}
    for name, tg in sorted(info["targets"].items()):
        pg.keyboard.press("Escape"); pg.evaluate("() => { RA.S.sel = null; }")
        pg.select_option("#newType", "node" if tg["kind"] == "n" else "non-node"); pg.fill("#newOrgan", tg["site"])
        draw("baseline", tg["baseline"], tg["reported"][0], "#btnMeasure")
        lid = ids[name] = state(pg, "RA.S.sel")
        mk = pg.evaluate(LES, lid)["followup"].get("look_here") if pg.evaluate(LES, lid)["followup"] else None
        f = tg["followup"]
        if mk:  # how far the "measure here" marker is from where the radiologist outlined the lesion at follow-up
            off[name] = (round((((mk["p0"][0] + mk["p1"][0]) / 2 - (f["x0"] + f["x1"]) / 2) ** 2 * spc["followup"][0] ** 2 + ((mk["p0"][1] + mk["p1"][1]) / 2 - (f["y0"] + f["y1"]) / 2) ** 2 * spc["followup"][1] ** 2) ** 0.5, 1),
                         round(abs(mk["slice"] - f["z"]) * thick["followup"], 1))
        draw("followup", f, tg["reported"][1], "#btnMeasureSel")
        proposed[name] = pg.evaluate(LES, lid)["target"]
        if not proposed[name]:
            pg.click(f'tr[data-id="{lid}"] input[type=checkbox]'); pg.wait_for_function(f"() => RA.S.data.lesions.find(l => l.id === '{lid}').target", timeout=20000)
    settle(pg)
    L = {n_: pg.evaluate(LES, i) for n_, i in ids.items()}
    worst = max(max(abs(L[n_]["baseline_mm"] - tg["reported"][0]), abs(L[n_]["followup_mm"] - tg["reported"][1])) for n_, tg in info["targets"].items())
    check("each line drawn with the mouse has the length that was aimed for", len(L) == len(info["targets"]) and worst < 0.4 and all(l["match"] == "matched" and l["baseline"]["labels"] == [] for l in L.values()),
          "; ".join(f"{n_} {L[n_]['baseline_mm']} -> {L[n_]['followup_mm']} (reported {tg['reported'][0]:g} -> {tg['reported'][1]:g})" for n_, tg in sorted(info["targets"].items())) + f"; worst {worst:.2f} mm off")
    check("the marker on the follow-up scan was near where the radiologist outlined the lesion", len(off) == len(L) and all(o[0] <= 20 and o[1] <= 15 for o in off.values()),
          "; ".join(f"{n_}: {o[0]} mm in the slice, {o[1]} mm along the body" for n_, o in sorted(off.items())))
    check("the tool proposed the hand-measured lesions as targets by itself", all(proposed.values()), proposed)
    r = state(pg, "RA.S.data.response_preview")
    bs, fs = sum(tg["reported"][0] for tg in info["targets"].values()), sum(tg["reported"][1] for tg in info["targets"].values())
    want = rules_category(bs, fs)
    check("sum and draft category are the ones that follow from the radiologist's reported diameters", abs(r["baseline_sum_mm"] - bs) < 0.6 and abs(r["followup_sum_mm"] - fs) < 0.6 and r["category"] == want
          and abs(r["change_vs_baseline_pct"] - 100 * (fs - bs) / bs) < 0.8, f"page: {r['baseline_sum_mm']} -> {r['followup_sum_mm']} mm, {r['change_vs_baseline_pct']} %, {r['category']}; "
          f"reported: {bs:g} -> {fs:g} mm, {100 * (fs - bs) / bs:.1f} %, {want}")
    pg.screenshot(path=os.path.join(SHOTS, "measure_all_by_hand.png"))
    pg.fill("#physician", "Dr. Check"); pg.click("#btnConfirm"); pg.wait_for_function("() => RA.S.data.targets.confirmed", timeout=20000)
    check("the physician can confirm the targets; no model that finds or outlines lesions is named for this case", state(pg, "RA.S.data.response.category") == want and state(pg, "RA.S.data.models.filter(m => m.id !== 'totalsegmentator:total').length") == 0, state(pg, "RA.S.data.models.map(m => m.id)"))   # the one model that may be named is the one that names the bones for the alignment
    pdf = open_url(f"/api/case/{cid}/report.pdf").read()
    check("the report is written for a case measured only by hand", pdf[:4] == b"%PDF" and len(pdf) > 50000, f"{len(pdf) // 1024} KB")
    open(os.path.join(SHOTS, "measure_all_by_hand.pdf"), "wb").write(pdf)


def undo(pg):
    cid = copy_example("p008_abdomen_reviewed", "check: undo")
    pg.on("dialog", lambda dlg: dlg.accept())
    pg.goto(f"{URL}/?case={cid}"); pg.wait_for_function(SHOWN, timeout=120000); pg.wait_for_function(LOADED, timeout=300000)
    btn = lambda i: pg.evaluate("(i) => { const b = document.getElementById(i), r = b.getBoundingClientRect(); return { text: b.textContent, off: b.disabled, tip: b.title, seen: r.width > 0 && r.height > 0 }; }", i)
    has = lambda lid: state(pg, f"RA.S.data.lesions.some(l => l.id === '{lid}')")
    rows = lambda: state(pg, "document.querySelectorAll('tr[data-id]').length")
    drawn = lambda lid: pg.evaluate("(id) => ['baseline', 'followup'].map(k => [...RA.S.roles[k].values()].filter(r => r.id === id).length)", lid)
    hist = lambda: state(pg, "RA.S.data.history")
    u, r = btn("btnUndoStep"), btn("btnRedoStep")
    check("Undo and Redo are in the row of tabs, with those names, and greyed out while there is nothing to undo", u["text"] == "Undo" and r["text"] == "Redo" and u["seen"] and r["seen"] and u["off"] and r["off"], f"{u} {r}")
    d0 = state(pg, "RA.S.data"); n0 = rows(); sum0 = d0["response_preview"]; conf0 = d0["targets"]["confirmed"]

    # a deleted lesion comes back
    pg.click('tr[data-id="L1"]'); settle(pg)
    pg.click("#btnDelete"); pg.wait_for_function("() => !RA.S.data.lesions.some(l => l.id === 'L1')", timeout=20000); settle(pg)
    u = btn("btnUndoStep")
    check("after deleting a lesion it is gone from the list and the scans, and the confirmation of the targets with it", not has("L1") and rows() == n0 - 1 and drawn("L1") == [0, 0] and not state(pg, "RA.S.data.targets.confirmed"),
          f"{rows()} of {n0} rows; category {state(pg, '(RA.S.data.response_preview || {}).category')}")
    check("the Undo button lights up and says what it would undo", not u["off"] and u["tip"] == "Undo: delete L1 (Ctrl+Z)", u["tip"])
    pg.screenshot(path=os.path.join(SHOTS, "undo_after_delete.png"))
    pg.click("#btnUndoStep"); pg.wait_for_function("() => RA.S.data.lesions.some(l => l.id === 'L1')", timeout=20000); settle(pg)
    d = state(pg, "RA.S.data")
    check("one click on Undo brings the lesion back: in the list, selected, drawn on both scans", has("L1") and rows() == n0 and state(pg, "RA.S.sel") == "L1" and min(drawn("L1")) >= 1, f"outline parts drawn: {drawn('L1')}")
    check("its measurements, the sum, the category and the confirmation are what they were", json.dumps(next(l for l in d["lesions"] if l["id"] == "L1"), sort_keys=True) == json.dumps(next(l for l in d0["lesions"] if l["id"] == "L1"), sort_keys=True)
          and d["response_preview"] == sum0 and d["targets"]["confirmed"] == conf0, f"{(d['response_preview'] or {}).get('category')}, sum {(d['response_preview'] or {}).get('followup_sum_mm')} mm, confirmed {d['targets']['confirmed']}")
    check("the page says what was undone", text(pg, "msg") == "Undone: delete L1. Redo brings it back.", text(pg, "msg"))
    u, r = btn("btnUndoStep"), btn("btnRedoStep")
    check("now Redo is lit and says what it would do again, and Undo is grey", u["off"] and not r["off"] and r["tip"] == "Redo: delete L1 (Ctrl+Shift+Z)", r["tip"])
    pg.screenshot(path=os.path.join(SHOTS, "undo_after_undo.png"))

    # the keyboard
    pg.locator("#cv_baseline").hover()
    pg.keyboard.press("Control+Shift+Z"); pg.wait_for_function("() => !RA.S.data.lesions.some(l => l.id === 'L1')", timeout=20000)
    check("Ctrl+Shift+Z does the deletion again", not has("L1"), text(pg, "msg"))
    pg.keyboard.press("Control+z"); pg.wait_for_function("() => RA.S.data.lesions.some(l => l.id === 'L1')", timeout=20000); settle(pg)
    check("Ctrl+Z brings the lesion back", has("L1") and rows() == n0)
    pg.keyboard.press("Control+y"); pg.wait_for_function("() => !RA.S.data.lesions.some(l => l.id === 'L1')", timeout=20000)
    pg.keyboard.press("Control+z"); pg.wait_for_function("() => RA.S.data.lesions.some(l => l.id === 'L1')", timeout=20000); settle(pg)
    check("Ctrl+Y works as Redo too", has("L1"))

    # several changes, taken back in turn
    tgt = lambda lid: state(pg, f"RA.S.data.lesions.find(l => l.id === '{lid}').target")
    t1 = tgt("L1")
    pg.click('tr[data-id="L1"] input[type=checkbox]'); pg.wait_for_function(f"() => RA.S.data.lesions.find(l => l.id === 'L1').target === {str(not t1).lower()}", timeout=20000)
    pg.click('tr[data-id="L2"]'); settle(pg)
    pg.click("#btnGone"); pg.wait_for_function("() => RA.S.data.lesions.find(l => l.id === 'L2').followup.status === 'gone'", timeout=20000); settle(pg)
    changed = state(pg, "RA.S.data.response_preview")
    check("two more changes made: L1 is no longer a target, L2 is marked as gone", tgt("L1") != t1 and btn("btnUndoStep")["tip"] == "Undo: change to L2 (Ctrl+Z)", f"{btn('btnUndoStep')['tip']}; sum {(changed or {}).get('followup_sum_mm')}")
    pg.click("#btnUndoStep"); pg.wait_for_function("() => RA.S.data.lesions.find(l => l.id === 'L2').followup.status !== 'gone'", timeout=20000)
    check("Undo takes back the newest one first (L2 is measured again) and then offers the one before", tgt("L1") != t1 and btn("btnUndoStep")["tip"] == "Undo: change to L1 (Ctrl+Z)", btn("btnUndoStep")["tip"])
    pg.click("#btnUndoStep"); pg.wait_for_function(f"() => RA.S.data.lesions.find(l => l.id === 'L1').target === {str(t1).lower()}", timeout=20000); settle(pg)
    d = state(pg, "RA.S.data")
    check("the second Undo makes L1 a target again; the sum and category are the original ones", d["response_preview"] == sum0 and [json.dumps(l, sort_keys=True) for l in d["lesions"]] == [json.dumps(l, sort_keys=True) for l in d0["lesions"]],
          f"{(d['response_preview'] or {}).get('category')}, sum {(d['response_preview'] or {}).get('followup_sum_mm')} mm")
    pg.click("#physician"); pg.keyboard.type("Dr X"); h = hist(); pg.keyboard.press("Control+z"); pg.wait_for_timeout(400)
    check("while typing in a text field, Ctrl+Z belongs to the text and changes nothing in the case", hist() == h and has("L1"), pg.input_value("#physician"))
    pg.fill("#physician", ""); pg.locator("#cv_baseline").hover()

    # the Alignment tab
    pg.click("#tabAlign"); pg.wait_for_function(AL_READY, timeout=120000); pg.wait_for_timeout(300)
    reg0, map0, key0, c0 = state(pg, "RA.S.data.registration"), state(pg, "RA.S.data.slice_map"), state(pg, "RA.AL.key"), pg.evaluate(AL_SUM)
    check("Undo and Redo stay in reach on the Alignment tab", btn("btnUndoStep")["seen"] and btn("btnRedoStep")["seen"])
    h = hist()
    al_drag(pg, "front", 0, 60)
    u = btn("btnUndoStep")
    check("a move that was not applied yet is what Undo takes back first", state(pg, "alMoved()") and not u["off"] and "not applied" in u["tip"], u["tip"])
    pg.keyboard.press("Control+z"); pg.wait_for_timeout(300)
    check("Ctrl+Z puts the skeleton back where it was, without touching the case", not state(pg, "alMoved()") and hist() == h and state(pg, "RA.S.data.registration.computed_at") == reg0.get("computed_at"))
    al_drag(pg, "front", 0, 60); pg.click("#avApply"); wait_al(pg)
    reg1 = state(pg, "RA.S.data.registration")
    check("the move is applied: the alignment is another one now, and so are the pictures", reg1.get("computed_at") != reg0.get("computed_at") and reg1.get("placed") and pg.evaluate(AL_SUM) != c0
          and btn("btnUndoStep")["tip"] == "Undo: change of the alignment (Ctrl+Z)",
          f"{text(pg, 'avVerdict')}: {text(pg, 'avHow')}")
    pg.screenshot(path=os.path.join(SHOTS, "undo_align_applied.png"))
    t = time.time(); pg.click("#btnUndoStep")
    pg.wait_for_function("(at) => RA.S.data.registration.computed_at === at || (!at && !RA.S.data.registration.placed)", arg=reg0.get("computed_at"), timeout=30000); took = time.time() - t
    pg.wait_for_function(AL_READY, timeout=120000); pg.wait_for_timeout(500)
    d = state(pg, "RA.S.data"); c1 = pg.evaluate(AL_SUM)
    check("Undo brings the earlier alignment back at once, nothing is computed again", d["registration"] == reg0 and d["slice_map"] == map0 and not state(pg, "RA.S.data.job && RA.S.data.job.state === 'running'") and took < 5, f"{took:.1f} s")
    check("the pictures and the verdict are the earlier ones", state(pg, "RA.AL.key") == key0 and c1 == c0 and text(pg, "avVerdict") == "Lined up" and hidden(pg, "avAuto"), f"{text(pg, 'avVerdict')}; picture fingerprints {c1}")
    check("the lesions are matched as they were before the alignment changed", [json.dumps(l, sort_keys=True) for l in d["lesions"]] == [json.dumps(l, sort_keys=True) for l in d0["lesions"]])
    pg.click("#btnRedoStep"); pg.wait_for_function("(at) => RA.S.data.registration.computed_at === at", arg=reg1.get("computed_at"), timeout=30000); pg.wait_for_function(AL_READY, timeout=120000)
    check("Redo brings the applied move back", state(pg, "RA.S.data.registration") == reg1)
    pg.click("#btnUndoStep"); pg.wait_for_function("() => !RA.S.data.registration.placed", timeout=30000); pg.wait_for_function(AL_READY, timeout=120000)
    # "Align again" under Advanced: the same alignment computed again by the tool as it is now; Undo takes it back
    pg.evaluate("() => { document.getElementById('avMore').open = true; }"); pg.wait_for_timeout(200)
    b = pg.evaluate("() => { const b = document.getElementById('avAgain'); return { seen: b.offsetParent !== null, off: b.disabled, text: b.textContent, tip: b.title }; }")
    pg.click("#avAgain"); wait_al(pg)
    reg2 = state(pg, "RA.S.data.registration")
    check("'Align again' under Advanced computes the alignment again, and says that Undo brings the present one back", b["seen"] and not b["off"] and b["text"] == "Align again" and "Undo" in b["tip"]
          and reg2.get("computed_at") != reg0.get("computed_at") and ("bones_held" in reg2 or "bones_own" in reg2) and not reg2.get("placed"), f"{b['text']}: {text(pg, 'avVerdict')}; bones aligned on their own: {reg2.get('bones_own')}")
    pg.click("#btnUndoStep"); pg.wait_for_function("(at) => RA.S.data.registration.computed_at !== at", arg=reg2.get("computed_at"), timeout=30000); pg.wait_for_function(AL_READY, timeout=120000)
    check("Undo brings the alignment from before 'Align again' back", state(pg, "RA.S.data.registration") == reg0 and state(pg, "RA.S.data.slice_map") == map0)
    pg.click("#tabScans"); settle(pg)
    z = state(pg, "RA.S.view.baseline.z")
    check("back on the Scans tab the follow-up scan is at the slice the earlier alignment gives", state(pg, "RA.S.view.followup.z") == map0[z] or not state(pg, "RA.S.linked"), f"baseline {z}, follow-up {state(pg, 'RA.S.view.followup.z')}, aligned {map0[z]}")
    ev = [e["what"] for e in state(pg, "RA.S.data.events")][-3:]
    check("the list of events still says everything that was done and undone", any(e.startswith("undone: alignment changed") for e in ev), ev)


def rules_category(base_sum, fu_sum):  # RECIST 1.1 for a first follow-up with every target measured and none gone
    return "PD" if fu_sum >= 1.2 * base_sum and fu_sum - base_sum >= 5 else "PR" if fu_sum <= 0.7 * base_sum else "SD"


def open_url(path):
    import urllib.request
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(URL + path, timeout=120)


EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "cases")
CASES = os.environ.get("CHECK_CASES", EXAMPLES)
SHOTS = os.path.join(os.environ.get("RECIST_CHECK_TMP") or tempfile.gettempdir(), "shots"); os.makedirs(SHOTS, exist_ok=True)
created = []
with sync_playwright() as p:
    br = p.chromium.launch(executable_path=os.environ.get("CHECK_CHROMIUM", "/usr/bin/chromium-browser"), headless=True, args=["--no-sandbox", "--no-proxy-server"])
    pg = br.new_page(viewport={"width": 1900, "height": 1000})
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    try:
        {"view": view, "load": load, "align": align, "lesions": lesions, "measure": measure, "undo": undo, "pairing": pairing, "point": point, "fitted": fitted}[mode](pg)
    finally:
        import urllib.request
        for c in created:
            if c.startswith("case_"):
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open(urllib.request.Request(f"{URL}/api/case/{c}", method="DELETE"), timeout=60)
        print("cases created and removed again:", created)
        print("page errors:", errors or "none")
        print(f"{sum(results)} of {len(results)} checks passed")
        br.close()
sys.exit(0 if results and all(results) else 1)
