#!/usr/bin/env python3
"""Open a HEADED browser on the metav2 stored cookie state (cookies/metav2_<tag>.json).

  .venv/bin/python scratch/metav2_open.py --tag 14158498877 --url https://www.meta.ai/ --hold 1800
"""
from __future__ import annotations
import argparse, json, os, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / "engine" / "ms-playwright"))
from playwright.sync_api import sync_playwright

ap = argparse.ArgumentParser()
ap.add_argument("--tag", default="")
ap.add_argument("--url", default="https://www.meta.ai/")
ap.add_argument("--hold", type=float, default=1800)
ap.add_argument("--shot", default="/tmp/metav2_view.png")
a = ap.parse_args()

tag = a.tag
if not tag:
    js = sorted((ROOT / "cookies").glob("metav2_*.json"), key=lambda p: p.stat().st_mtime)
    tag = js[-1].stem.replace("metav2_", "") if js else ""
jp = ROOT / "cookies" / f"metav2_{tag}.json"
cookies = json.loads(jp.read_text())
print(f"cookies: {jp.name} ({len(cookies)} entries)", flush=True)
for c in cookies:
    print(f"  {c['domain']:<20} {c['name']:<14} exp={c.get('expires')}", flush=True)

with sync_playwright() as pw:
    br = pw.chromium.launch(headless=False, args=[
        "--no-sandbox", "--disable-dev-shm-usage", "--start-maximized",
        "--disable-blink-features=AutomationControlled"])
    ctx = br.new_context(no_viewport=False, viewport={"width": 1440, "height": 900},
                         locale="en-US", timezone_id="Asia/Dhaka", accept_downloads=False)
    ctx.add_cookies([{k: v for k, v in c.items() if k in
                      ("name", "value", "domain", "path", "expires", "httpOnly", "secure", "sameSite")}
                     for c in cookies])
    pg = ctx.new_page()
    pg.goto(a.url, wait_until="domcontentloaded", timeout=90000)
    time.sleep(6)
    try:
        print("url:", pg.url, flush=True)
        print("title:", pg.title(), flush=True)
        body = (pg.inner_text("body") or "")[:600].replace("\n", " | ")
        print("body:", body, flush=True)
        pg.screenshot(path=a.shot)
        print("shot:", a.shot, flush=True)
    except Exception as e:
        print("probe error:", e, flush=True)
    print(f"holding {a.hold:.0f}s — browser stays open", flush=True)
    end = time.time() + a.hold
    while time.time() < end:
        time.sleep(5)
