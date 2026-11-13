"""Probe the post-login checkpoint for a stored account: what does FB actually ask for?"""
import json, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
uid = sys.argv[1]
rec = next(r for r in json.loads((ROOT/'data'/'otp_v4_accounts.json').read_text()) if r['uid'] == uid)
ck = [{"name": k, "value": v, "domain": ".facebook.com", "path": "/", "httpOnly": k in ("xs","datr","oo"),
       "secure": True, "sameSite": "None"} for k, v in rec['cookies'].items() if v]

with sync_playwright() as p:
    b = p.chromium.launch(headless=True, args=["--no-sandbox"])
    ctx = b.new_context(user_agent=("Mozilla/5.0 (Linux; Android 13; SM-S918B) AppleWebKit/537.36 "
                                    "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36"),
                        viewport={"width":412,"height":915}, locale="en-US", timezone_id="Europe/Rome")
    ctx.add_cookies(ck)
    pg = ctx.new_page()
    pg.goto("https://m.facebook.com/", wait_until="domcontentloaded", timeout=60000)
    time.sleep(4)
    print("URL:", pg.url)
    print("TEXT:", pg.inner_text("body")[:700].replace("\n"," · "))
    pg.screenshot(path="/tmp/checkpoint.png", full_page=False)
    b.close()
