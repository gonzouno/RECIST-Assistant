"""Measure scrolling in the review page as a user experiences it: time from wheel events to the picture being current.

Usage: measure_scroll.py <case> [throttle_kbps] [wait_for_scan]
  throttle_kbps   simulate viewing through a slow link (for example an SSH tunnel)
  wait_for_scan   1 (default): start once the scans have arrived in the browser; 0: start scrolling at once
"""
import os, sys, time, statistics
from playwright.sync_api import sync_playwright
case = sys.argv[1]
kbps = float(sys.argv[2]) if len(sys.argv) > 2 else 0
wait_scan = (sys.argv[3] if len(sys.argv) > 3 else "1") == "1"
READY = "() => window.RA && RA.S.data && ['baseline','followup'].every(k => RA.PANES[k].shown === RA.S.view[k].z)"
LOADED = "() => ['baseline','followup'].every(k => RA.V[k].key && RA.V[k].blocks.size >= Math.ceil(RA.V[k].nz / 8))"
CURRENT = "() => ['baseline','followup'].every(k => RA.PANES[k].shown === RA.S.view[k].z)"   # both panels show the slice the state points at
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHECK_CHROMIUM", "/usr/bin/chromium-browser"), headless=True, args=["--no-sandbox", "--no-proxy-server"])
    pg = b.new_page(viewport={"width": 1900, "height": 1000})
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    reqs = []
    pg.on("requestfinished", lambda r: reqs.append((r.url, r.sizes()["responseBodySize"])) if any(s in r.url for s in ("/slice", "/volume", "/change")) else None)
    if kbps:
        cdp = pg.context.new_cdp_session(pg)
        cdp.send("Network.enable"); cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": 20, "downloadThroughput": kbps * 125, "uploadThroughput": kbps * 125})
    t0 = time.perf_counter()
    pg.goto(f"{os.environ.get('CHECK_URL', 'http://127.0.0.1:8765')}/?case={case}")
    pg.wait_for_function(READY, timeout=180000); t_first = time.perf_counter() - t0
    t_loaded = None
    if wait_scan:
        pg.wait_for_function(LOADED, timeout=900000, polling=100); t_loaded = time.perf_counter() - t0
    load_mb = sum(s for _, s in reqs) / 1e6
    box = pg.locator("#cv_baseline").bounding_box(); pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    pg.wait_for_timeout(500)
    # time inside the page from a wheel event to both panels showing the slice it asked for
    pg.evaluate("""() => { window.__lat = []; let t0 = null; const cur = () => ['baseline','followup'].every(k => RA.PANES[k].shown === RA.S.view[k].z);
        document.addEventListener('wheel', () => { if (t0 === null) t0 = performance.now(); }, true);
        const orig = paint; window.paint = function(k) { orig(k); if (t0 !== null && cur()) { window.__lat.push(performance.now() - t0); t0 = null; } }; }""")
    # A. single steps: one wheel notch, wait until both panels are current
    single = []
    for i in range(15):
        t = time.perf_counter(); pg.mouse.wheel(0, 100)
        pg.wait_for_function(CURRENT, timeout=60000, polling=2); single.append((time.perf_counter() - t) * 1000)
        pg.wait_for_timeout(120)
    in_page = pg.evaluate('window.__lat.slice()')
    # B. a burst: 40 notches at about 60 per second (a fast wheel or a trackpad)
    reqs.clear(); z0 = pg.evaluate("RA.S.view.baseline.z"); t = time.perf_counter()
    for i in range(40):
        pg.mouse.wheel(0, 100); pg.wait_for_timeout(16)
    t_events = (time.perf_counter() - t) * 1000
    pg.wait_for_function(CURRENT, timeout=120000, polling=2); t_done = (time.perf_counter() - t) * 1000
    z1 = pg.evaluate("RA.S.view.baseline.z")
    # C. cost of drawing one slice in the browser
    paint_ms = pg.evaluate("""() => { const t = performance.now(); for (let i = 0; i < 50; i++) { RA.PANES.baseline.imgKey = null; RA.PANES.baseline.lineKey = null; paint('baseline'); } return (performance.now() - t) / 50; }""")
    print(f"{case} throttle={kbps or 'none'} kbit/s, {'scans in the browser' if wait_scan else 'scrolling while the scans are still arriving'}")
    print(f"  first picture after {t_first:.1f} s" + (f"; both scans in the browser after {t_loaded:.1f} s ({load_mb:.0f} MB transferred)" if t_loaded else ""))
    print(f"  single step, measured inside the page: median {statistics.median(in_page):.0f} ms, worst {max(in_page):.0f} ms (n={len(in_page)}); "
          f"measured from outside, including the test tool's own delay: median {statistics.median(single):.0f} ms")
    print(f"  burst of 40 notches: slices moved {z1 - z0}; events took {t_events:.0f} ms; picture current {max(0, t_done - t_events):.0f} ms after the last event; "
          f"{len(reqs)} requests during the burst, {sum(s for _, s in reqs) / 1e6:.1f} MB")
    print(f"  drawing one slice: {paint_ms:.1f} ms")
    if errors: print("  PAGE ERRORS:", errors[:5])
    b.close()
