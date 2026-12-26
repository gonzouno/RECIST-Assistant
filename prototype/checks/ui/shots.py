"""Screenshots of the review page: shots.py <out_dir> <name>=<url query> [...]   e.g. shots.py out a="case=p016_thorax&sub=1" b="case=p008_abdomen&align=1" """
import os, sys
from playwright.sync_api import sync_playwright
out = sys.argv[1]
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHECK_CHROMIUM", "/usr/bin/chromium-browser"), headless=True, args=["--no-sandbox", "--no-proxy-server"])
    pg = b.new_page(viewport={"width": 1900, "height": 1000})
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e))); pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    for arg in sys.argv[2:]:
        name, _, q = arg.partition("=")
        pg.goto(os.environ.get("CHECK_URL", "http://127.0.0.1:8765") + "/?" + q)
        if "align=1" in q:  # the alignment check: wait for its pictures
            pg.wait_for_function("() => window.RA && RA.AL.open && RA.AL.data && !RA.AL.want", timeout=180000)
        else:
            pg.wait_for_function("() => window.RA && RA.S.data && ['baseline','followup'].every(k => !RA.S.data.scans[k] || RA.PANES[k].shown === RA.S.view[k].z)", timeout=180000)
        pg.wait_for_timeout(2500)
        pg.screenshot(path=f"{out}/{name}.png")
        print(name, "saved; page errors:", errors or "none")
    b.close()
