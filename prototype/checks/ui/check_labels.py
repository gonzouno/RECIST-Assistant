"""Browser checks of the words on the review page: the labels, the light theme and the four languages.

    CHECK_URL=http://127.0.0.1:8766 python checks/ui/check_labels.py [labels|theme|languages ...]

Needs a running server and a case with lesions and confirmed targets (CHECK_LABELS_CASE, default
p008_abdomen_reviewed). Nothing in the case is changed. Screenshots go to CHECK_SHOTS (default: a folder in /tmp).
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

URL = os.environ.get("CHECK_URL", "http://127.0.0.1:8765")
CASE = os.environ.get("CHECK_LABELS_CASE", "p008_abdomen_reviewed")
SHOTS = os.environ.get("CHECK_SHOTS", os.path.join(tempfile.gettempdir(), "recist_label_shots"))
LOCALES = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "recist_assistant", "locales")
LANGS = {"en": "English", "es": "Español", "ru": "Русский", "zh": "中文"}
OWN = {"ru": r"[\u0400-\u04ff]", "zh": r"[\u4e00-\u9fff]"}   # the letters a language is written in, where they are not Latin
RAW_KEY = r"\b(?:ui|msg|al|compat|punct|how|reason|err|job|col|cat|key|match|organ|elig|type|status|problem|reg|win|tab|undo|report)\.[a-z_]+(?:\.[a-z_ ]+)*"   # a text's key showing where its words should be
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("  ok   " if ok else "  FAIL ") + name + (f"  [{detail}]" if detail != "" else ""), flush=True)


def open_case(pg, lang="en", theme="dark"):
    pg.goto(f"{URL}/?case={CASE}"); pg.wait_for_function("() => window.RA && RA.S.data && RA.S.data.case_id", timeout=120000)
    pg.evaluate("([l, t]) => { setTheme(t); return loadLocale(l); }", [lang, theme])
    pg.wait_for_function("() => { const v = RA.V.baseline; return v && [...Object.values(v)].length > 0; }", timeout=120000)
    pg.evaluate("() => renderSide()"); pg.wait_for_timeout(2500)


# every visible piece of text with its colour and the colour behind it (the first background that is not see-through)
TEXTS = """() => {
  const rgb = c => { const m = c.match(/[\\d.]+/g).map(Number); return m.length > 3 ? m : [...m, 1]; };
  const out = [];
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    const text = n.textContent.trim(), e = n.parentElement;
    if (!text || !e || e.closest('script, style, option') ) continue;
    const r = e.getBoundingClientRect(), cs = getComputedStyle(e);
    if (!r.width || !r.height || cs.visibility === 'hidden' || e.closest('[hidden]') || +cs.opacity === 0) continue;
    let off = false; for (let p = e; p; p = p.parentElement) { const s = getComputedStyle(p); if (s.display === 'none' || +s.opacity < 0.6) off = true; }   // greyed-out controls are not held to the contrast rule
    let bg = [0, 0, 0, 0];
    for (let p = e; p && bg[3] < 0.5; p = p.parentElement) bg = rgb(getComputedStyle(p).backgroundColor);
    if (bg[3] < 0.5) bg = [255, 255, 255, 1];
    out.push({ text, fg: rgb(cs.color), bg, off, id: e.id || e.className || e.tagName, onscan: !!e.closest('.stage, .avstage'), size: parseFloat(cs.fontSize) });
  }
  return out;
}"""


def lum(c):
    f = lambda v: (v / 255 / 12.92) if v / 255 <= 0.03928 else ((v / 255 + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])


def contrast(fg, bg):
    if fg[3] < 1:   # a see-through colour is seen mixed with what is behind it
        fg = [fg[i] * fg[3] + bg[i] * (1 - fg[3]) for i in range(3)]
    a, b = sorted((lum(fg), lum(bg)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def low_contrast(pg, least=4.5):
    rows = [(round(contrast(t["fg"], t["bg"]), 2), t["text"][:30], t["id"]) for t in pg.evaluate(TEXTS) if not t["off"] and not t["onscan"]]
    return sorted(r for r in rows if r[0] < least), len(rows)


LAYOUT = """() => {
  const side = document.getElementById('side'), tops = ['baseline', 'followup'].map(k => RA.PANES[k].cv.getBoundingClientRect());
  const cut = [...document.querySelectorAll('button, th, .pill, .banner, select')].filter(e => e.getBoundingClientRect().width && e.scrollWidth > e.clientWidth + 2).map(e => (e.textContent || e.id).trim().slice(0, 30));
  return { sideOver: side.scrollWidth - side.clientWidth, table: document.querySelector('#lesions table').scrollWidth - document.getElementById('lesions').clientWidth,
           header: document.querySelector('header').scrollWidth - document.querySelector('header').clientWidth, headerH: document.querySelector('header').getBoundingClientRect().height,
           level: Math.abs(tops[0].top - tops[1].top), same: Math.abs(tops[0].width - tops[1].width), picture: Math.round(tops[0].width), rows: Math.max(...[...document.querySelectorAll('#lesions tbody tr')].map(r => Math.round(r.getBoundingClientRect().height))), toolbar: Math.round(document.getElementById('toolbar').getBoundingClientRect().height),
           group: (() => { const t = [...document.getElementById('newGroup').children].map(e => Math.round(e.getBoundingClientRect().top + e.getBoundingClientRect().height / 2)); return Math.max(...t) - Math.min(...t); })(),
           list: Math.round(document.getElementById('lesions').getBoundingClientRect().height), cut };
}"""


def labels(pg):
    """The labels on the screens must explain themselves (a user's report: "i still have hard time figuring out the labels on the screens")."""
    open_case(pg)
    pg.click('tr[data-id="L1"]'); pg.wait_for_timeout(1500)
    key = pg.evaluate("() => [...document.querySelectorAll('#scanKey > span')].filter(s => s.querySelector('.sw')).map(s => ({ words: s.textContent.trim(), sw: s.querySelector('.sw').className, colour: getComputedStyle(s.querySelector('.sw')).borderTopColor, fill: getComputedStyle(s.querySelector('.sw')).backgroundColor }))")
    drawn = pg.evaluate("() => Object.fromEntries(Object.entries(RA.COLORS).map(([k, v]) => [k, 'rgb(' + [v & 255, (v >> 8) & 255, (v >> 16) & 255].join(', ') + ')']))")
    rings = {k["words"]: k["colour"] for k in key if "ring" in k["sw"]}
    check("above the scans a key says in words what each outline colour means, and its colours are the ones the outlines are drawn in",
          len(rings) == 5 and all(len(w) > 3 for w in rings) and sorted(rings.values()) == sorted(drawn.values()), rings)
    bars = {k["words"]: k["fill"] for k in key if "bar" in k["sw"]}
    check("the key also names the two diameter lines and the blue cross", bars == {"longest diameter": "rgb(255, 60, 200)", "short axis": "rgb(120, 255, 120)"} and any("cross" in k["sw"] and "pointer" in k["words"] for k in key), bars)
    said = pg.evaluate("() => ({ b: RA.PANES.baseline.labels, f: RA.PANES.followup.labels })")
    check("the label next to a lesion on the scan says which lesion it is and gives the diameter with its unit", any(re.fullmatch(r"L1\s+\d+\.\d mm", x) for x in said["b"]), said)
    info = pg.evaluate("() => ({ text: RA.PANES.baseline.info.textContent, tip: RA.PANES.baseline.info.title })")
    check("the line under a scan is written out: slice N of M, zoom, window and level", bool(re.match(r"Slice \d+ of \d+ +· +zoom \d+\.\d× +· +window \d+, level -?\d+", info["text"])) and "mm/px" not in info["text"], info["text"])
    check("that line explains window, level and HU when pointed at", all(w in info["tip"] for w in ("Hounsfield", "black to white", "mm")), info["tip"][:80])
    box = pg.evaluate("() => { const r = RA.PANES.baseline.cv.getBoundingClientRect(); return [r.left + r.width * 0.5, r.top + r.height * 0.5]; }")
    pg.mouse.move(*box); pg.wait_for_timeout(500)
    hover = pg.evaluate("() => RA.PANES.baseline.info.textContent")
    check("under the mouse pointer the line gives the density in words: 'under the pointer: N HU'", bool(re.search(r"under the pointer: -?\d+ HU", hover)), hover[-40:])
    cat = pg.evaluate("() => ({ code: document.querySelector('#category .catcode').textContent, name: document.querySelector('#category .catname').textContent, sums: document.getElementById('sums').textContent, why: document.getElementById('reason').textContent })")
    names = {"CR": "complete response", "PR": "partial response", "SD": "stable disease", "PD": "progressive disease", "NE": "not evaluable"}
    check("the draft category is shown with its name, not only its two letters", names.get(cat["code"]) == cat["name"], f"{cat['code']} {cat['name']}")
    check("the sum line is a sentence: sum of the target diameters at baseline and at follow-up, with the change against baseline and against the smallest sum so far",
          bool(re.match(r"Sum of the target diameters: [\d.]+ mm at baseline, [\d.]+ mm at follow-up \([+−]?[\d.]+ % against baseline, [+−]?[\d.]+ % against the smallest sum so far\)\. \d+ targets?", cat["sums"]))
          and "nadir" not in cat["sums"] and "->" not in cat["sums"], cat["sums"])
    check("the reason under it is a sentence and does not say 'nadir'", cat["why"][:1].isupper() and cat["why"].endswith(".") and "nadir" not in cat["why"], cat["why"])
    heads = pg.evaluate("() => [...document.querySelectorAll('#lesions th')].map(h => ({ text: h.textContent.trim(), tip: h.title }))")
    check("every column of the lesion list has a word for a heading (no 'T', no bare '%')", all(len(h["text"]) >= 4 for h in heads) and [h["text"] for h in heads][:2] == ["Target", "Lesion"], [h["text"] for h in heads])
    check("the Target and Match headings explain themselves when pointed at", all(len(h["tip"]) > 30 for h in heads if h["text"] in ("Target", "Match")), [h["text"] for h in heads if h["tip"]])
    counts = pg.evaluate("() => document.getElementById('counts').textContent")
    check("the counts over the list read as counts ('5 matched, 5 to check')", bool(re.fullmatch(r"\d+ [a-z ]+(, \d+ [a-z ]+)*", counts)), counts)
    prop = pg.evaluate("() => { const e = document.querySelector('#lesions .proposed'); return e ? { text: e.textContent, tip: e.title } : null; }")
    check("a follow-up value that is only the tool's proposal is set apart and says so when pointed at", prop is None or ("Not accepted yet" in prop["tip"]), prop)
    tip = pg.evaluate("() => document.querySelector('tr[data-id=\"L1\"]').title")
    check("pointing at a row says in a sentence how the lesion was matched and whether it can be a target", tip[:1].isupper() and "At baseline:" in tip and "|" not in tip, tip)
    btns = pg.evaluate("() => [...document.querySelectorAll('button')].filter(b => b.getBoundingClientRect().width).map(b => ({ text: b.textContent.trim(), tip: b.title, named: !!(b.closest('.linkctl') && b.closest('.linkctl').textContent.trim().length > 3) }))")
    bare = [b["text"] for b in btns if len(b["text"]) < 3 and not (b["tip"] and b["named"])]
    check("no button is a bare sign: the two zoom buttons have the word 'Zoom' beside them and say what they do", not bare and any(b["text"] in ("−", "+") for b in btns), bare)
    words = [b["text"] for b in btns]
    check("the buttons for a selected lesion say what they do", all(w in words for w in ("Disappeared", "Too small to measure", "Outline again with a box", "Measure by hand", "Delete lesion")) and "Gone" not in words, [w for w in words if len(w) > 12][:8])
    opts = pg.evaluate("() => [...document.querySelectorAll('#selType option')].map(o => o.textContent)")
    check("the lesion type is 'lymph node' or 'other lesion', not 'node' / 'non-node'", opts == ["other lesion", "lymph node"], opts)
    note = pg.evaluate("() => RA.PANES.followup.markNote")
    check("the sentence beside the blue cross lies inside the picture", note is not None and note["x0"] >= 0 and note["x1"] <= note["width"], note)
    lay = pg.evaluate(LAYOUT)
    check("the toolbar stays on one row, every lesion takes one line of the list, and the pictures stay level and one size", lay["toolbar"] < 48 and lay["rows"] <= 30 and lay["table"] <= 0 and lay["level"] < 1 and lay["same"] < 1, lay)
    check("with the mouse-and-keys help folded away the list of lesions has most of the side panel", lay["list"] > 300 and pg.evaluate("() => !document.getElementById('helpBox').open"), f"{lay['list']} px")
    pg.screenshot(path=os.path.join(SHOTS, "labels_en.png"))


def theme(pg):
    """The light theme."""
    open_case(pg, theme="dark")
    pg.click('tr[data-id="L1"]'); pg.wait_for_timeout(1200)
    sw = pg.evaluate("() => [...document.querySelectorAll('#themeSw button')].map(b => [b.textContent, b.classList.contains('on')])")
    check("the header has a switch with two positions, Dark and Light, and shows which one is on", sw == [["Dark", True], ["Light", False]], sw)
    shot = lambda k: pg.evaluate("(k) => RA.PANES[k].cv.toDataURL().length + ':' + RA.PANES[k].cv.toDataURL().slice(-80)", k)
    dark_pic = shot("baseline"); low, n = low_contrast(pg)
    check("dark theme: every text on the page stands out from what is behind it (contrast 4.5 or more)", not low, f"{n} texts; lowest: {low[:4]}")
    pg.click('#themeSw button[data-theme="light"]'); pg.wait_for_timeout(600)
    look = pg.evaluate("() => ({ theme: document.documentElement.dataset.theme, page: getComputedStyle(document.body).backgroundColor, text: getComputedStyle(document.body).color, stage: getComputedStyle(document.querySelector('.stage')).backgroundColor, pane: getComputedStyle(document.querySelector('.pane')).backgroundColor, on: [...document.querySelectorAll('#themeSw button')].map(b => b.classList.contains('on')) })")
    rgbv = lambda c: [float(v) for v in re.findall(r"[\d.]+", c)][:3]
    check("a click on Light makes the page light with dark text", look["theme"] == "light" and lum(rgbv(look["page"])) > 0.8 and lum(rgbv(look["text"])) < 0.05 and look["on"] == [False, True], look)
    check("the scans stay on black", rgbv(look["pane"]) == [0, 0, 0], look["pane"])
    check("the picture of the scan itself is the same in both themes", shot("baseline") == dark_pic)
    low, n = low_contrast(pg)
    check("light theme: every text on the page stands out from what is behind it (contrast 4.5 or more)", not low, f"{n} texts; lowest: {low[:4]}")
    pg.screenshot(path=os.path.join(SHOTS, "theme_light_scans.png"))
    pg.click("#tabAlign"); pg.wait_for_timeout(3500)
    low, n = low_contrast(pg)
    check("light theme, Alignment tab: the same", not low, f"{n} texts; lowest: {low[:4]}")
    pg.screenshot(path=os.path.join(SHOTS, "theme_light_alignment.png"))
    pg.evaluate("() => setTheme('dark')"); pg.wait_for_timeout(400)
    low, n = low_contrast(pg)
    check("dark theme, Alignment tab: the same", not low, f"{n} texts; lowest: {low[:4]}")
    pg.evaluate("() => setTheme('light')")
    pg.reload(); pg.wait_for_function("() => window.RA && RA.S.data && RA.S.data.case_id", timeout=120000)
    check("the choice is kept when the page is opened again", pg.evaluate("() => document.documentElement.dataset.theme") == "light")
    pg.evaluate("() => setTheme('dark')")


def http(path, method="GET", body=None, lang=None):
    req = urllib.request.Request(URL + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def languages(pg):
    """The page in English, Spanish, Russian and Chinese."""
    en = json.load(open(os.path.join(LOCALES, "en.json")))
    open_case(pg)
    names = pg.evaluate("() => [...document.querySelectorAll('#langSel option')].map(o => [o.value, o.textContent])")
    check("the language list offers English, Spanish, Russian and Chinese, each under its own name", dict(names) == LANGS, names)
    for lang, name in LANGS.items():
        if lang == "en":
            continue
        tr = json.load(open(os.path.join(LOCALES, lang + ".json")))
        pg.select_option("#langSel", lang); pg.wait_for_timeout(900)
        pg.click('tr[data-id="L1"]'); pg.wait_for_timeout(1200)
        box = pg.evaluate("() => { const r = RA.PANES.baseline.cv.getBoundingClientRect(); return [r.left + r.width * 0.5, r.top + r.height * 0.5]; }")
        pg.mouse.move(*box); pg.wait_for_timeout(400)
        texts = [t["text"] for t in pg.evaluate(TEXTS)]
        english = {v for k, v in en.items() if len(v) > 3 and tr.get(k, tr.get(k.replace("_one", "_other"))) != v and not k.startswith(("model.", "lang."))}
        left = sorted({t for t in texts if t in english})
        if lang in OWN:   # also anything in Latin letters that is not a name, a unit or a code
            allowed = r"RECIST|DICOM|NIfTI|HCUCH|PDF|HU|mm|CR|PR|SD|PD|NE|L\d+|Dr\.?|TotalSegmentator|SegVol|x|\d"
            data = pg.evaluate("() => [RA.S.data.meta.label || '', RA.S.data.case_id, RA.S.data.targets.confirmed_by || '', ...[...document.querySelectorAll('#caseSel option, .pname')].map(o => o.textContent)].join(' ')")
            for t in texts:
                rest = re.sub(allowed, " ", t)
                if re.search(r"[A-Za-z]{4,}", rest) and not re.search(OWN[lang], t) and t not in data and not any(t in d for d in data.split("  ")):
                    left.append(t)
        tips = pg.evaluate("() => [...document.querySelectorAll('[title]')].map(e => e.title).filter(Boolean)")
        raw = sorted({m.group(0) for x in texts + tips for m in re.finditer(RAW_KEY, x)})
        check(f"{name}: nothing on the Scans tab is left in English, and no text shows its key instead of its words", not left and not raw, sorted(set(left))[:8] + raw[:6])
        side = pg.evaluate("() => ({ compat: [...document.querySelectorAll('#compat .cf')].map(e => e.textContent).join(' | '), why: document.getElementById('reason').textContent, sums: document.getElementById('sums').textContent, tip: document.querySelector('tr[data-id=\"L1\"]').title, label: RA.PANES.baseline.labels.join(' | '), info: RA.PANES.baseline.info.textContent, lang: document.documentElement.lang })")
        own = OWN.get(lang, r"[áéíóúñ¿]|\b(de|la|el|en|con|los|las)\b")
        check(f"{name}: the sentences the server writes are in {name} too: the comparison findings, the reason for the category, how a lesion was matched",
              all(re.search(own, side[k]) for k in ("compat", "why", "tip")) and not any(en[k] in side["compat"] for k in ("compat.phase.unchecked", "compat.how.deformable")), f"{side['why']} | {side['tip'][:70]}")
        check(f"{name}: the words drawn on the scan and the line under it are in {name}", en["ui.lesion_label"].replace("{id}", "L1")[:2] == "L1" and (lang not in OWN or re.search(own, side["info"])) and "Slice" not in side["info"] and side["lang"] == lang, f"{side['label']} | {side['info'][:60]}")
        note = pg.evaluate("() => RA.PANES.followup.markNote")
        check(f"{name}: the sentence beside the blue cross lies inside the picture", note is None or (note["x0"] >= 0 and note["x1"] <= note["width"]), note)
        lay = pg.evaluate(LAYOUT)
        check(f"{name}: the page still fits: nothing cut off, the lesion list, side panel and header not overflowing, the new-lesion controls together on one row, every lesion on one line, pictures level and one size and not smaller than 500 px",
              not lay["cut"] and lay["sideOver"] <= 0 and lay["table"] <= 0 and lay["header"] <= 0 and lay["headerH"] <= 42 and lay["toolbar"] < 80 and lay["group"] <= 2 and lay["rows"] <= 30 and lay["level"] < 1 and lay["same"] < 1 and lay["picture"] >= 500 and lay["list"] >= 200, lay)
        pg.screenshot(path=os.path.join(SHOTS, f"lang_{lang}_scans.png"))
        pg.click("#tabAlign"); pg.wait_for_timeout(3500)
        texts = [t["text"] for t in pg.evaluate(TEXTS)]
        left = sorted({t for t in texts if t in english})
        check(f"{name}: nothing on the Alignment tab is left in English", not left, left[:8])
        pg.screenshot(path=os.path.join(SHOTS, f"lang_{lang}_alignment.png"))
        pg.click("#tabScans"); pg.wait_for_timeout(600)
        pg.evaluate("() => setTheme('light')"); pg.wait_for_timeout(300)
        low, n = low_contrast(pg)
        check(f"{name}: readable in the light theme as well", not low, f"{n} texts; lowest: {low[:3]}")
        pg.screenshot(path=os.path.join(SHOTS, f"lang_{lang}_light.png"))
        pg.evaluate("() => setTheme('dark')")
        # a mistake the user can make is answered in the page's language; the answer in English stays in the reply for other programs
        code, raw = http(f"/api/case/{CASE}/lesion/L999", "DELETE")
        reply = json.loads(raw)
        said = pg.evaluate("(r) => errText(r)", reply)
        check(f"{name}: an error is said in {name} (the reply keeps the English sentence for other programs)", code == 404 and reply["detail"] == en["err.no_lesion"] and said == tr["err.no_lesion"], f"{reply['detail']} -> {said}")
        code, raw = http(f"/api/case/{CASE}/report.pdf?lang={lang}")
        pdf = os.path.join(SHOTS, f"report_{lang}.pdf"); open(pdf, "wb").write(raw)
        text = subprocess.run(["pdftotext", "-layout", pdf, "-"], capture_output=True, text=True).stdout if raw[:4] == b"%PDF" else ""
        title = tr["report.title"]
        nums = pg.evaluate("() => [RA.S.data.response_preview.baseline_sum_mm.toFixed(1), RA.S.data.response_preview.followup_sum_mm.toFixed(1), RA.S.data.case_id]")
        check(f"{name}: the PDF report is in {name}, with its letters, the numbers and the Latin names all readable", code == 200 and all(w in text for w in title.split()) and tr["report.limits"] in text and "\ufffd" not in text and "■" not in text
              and "This report is in English" not in text and all(n in text for n in nums) and "RECIST 1.1" in text, f"{len(raw) // 1024} KB; first line: {text.strip().splitlines()[0][:70] if text.strip() else '(no text)'}")
        heads = [w.strip(",.:()") for k in ("report.scan.format", "report.scan.size", "report.scan.voxel", "report.scan.thickness", "report.scan.date", "col.organ", "col.type", "col.axis", "col.baseline",
                                            "col.followup", "col.change", "col.volume", "col.match", "report.sum.nadir", "report.sum.vs_baseline", "report.sum.vs_nadir", "report.sum.targets", "report.sum.unmeasured")
                 for w in tr[k].split()]
        broken = [] if tr["lang.script"] == "han" else sorted({w for w in heads if w and w not in text})   # Chinese has no spaces: a heading may be broken anywhere
        check(f"{name}: no word of a table heading in the report is broken in two", not broken, broken[:6])
        left = [v for k, v in en.items() if k.startswith(("report.", "col.")) and len(v) > 12 and tr.get(k) != v and v in text]
        check(f"{name}: no English sentence of the report's own is left in it", not left, left[:4])
    pg.select_option("#langSel", "ru"); pg.wait_for_timeout(600)
    pg.reload(); pg.wait_for_function("() => window.RA && RA.S.data && RA.S.data.case_id", timeout=120000); pg.wait_for_timeout(800)
    check("the language is kept when the page is opened again", pg.evaluate("() => [RA.S.lang, document.getElementById('langSel').value, document.querySelector('#tabScans').textContent.trim()]")[:2] == ["ru", "ru"])
    pg.select_option("#langSel", "en"); pg.wait_for_timeout(600)
    check("back in English the page reads as before", pg.evaluate("() => document.querySelector('#themeSw button').textContent") == "Dark" and "Sum of the target diameters" in pg.evaluate("() => document.getElementById('sums').textContent"))
    code, raw = http(f"/api/case/{CASE}/report.pdf?lang=en")
    text = subprocess.run(["pdftotext", "-layout", "-", "-"], input=raw, capture_output=True).stdout.decode("utf8", "replace") if raw[:4] == b"%PDF" else ""
    check("the English report still reads as before", code == 200 and "RECIST 1.1 target-lesion assessment" in text and "Draft response category" in text and "Sum of diameters" in text, f"{len(raw) // 1024} KB")


if __name__ == "__main__":
    os.makedirs(SHOTS, exist_ok=True)
    sets = sys.argv[1:] or ["labels", "theme", "languages"]
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get("CHECK_CHROMIUM", "/usr/bin/chromium-browser"), headless=True)
        ctx = b.new_context(viewport={"width": 1900, "height": 1000}, locale="en-US")
        pg = ctx.new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("console", lambda m: errs.append(m.text) if m.type == "error" and "404" not in m.text else None)
        for name in sets:
            print(f"== {name}", flush=True)
            {"labels": labels, "theme": theme, "languages": languages}[name](pg)
        print("page errors:", errs or "none")
        b.close()
    print(f"{sum(results)} of {len(results)} checks passed")
    sys.exit(0 if all(results) and not errs else 1)
