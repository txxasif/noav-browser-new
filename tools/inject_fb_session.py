"""inject_fb_session.py — open a visible Chromium with a stored FB session and leave it up.

Reads data/fb_accounts.json (default: the verified uid), injects the cookies for
.facebook.com, opens facebook.com/me with DevTools auto-opened, and keeps the browser
alive so the session can be inspected by hand.

    .venv/bin/python tools/inject_fb_session.py                 # verified account
    .venv/bin/python tools/inject_fb_session.py --uid 61595572377547
    .venv/bin/python tools/inject_fb_session.py --headless
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STORE = ROOT / "data" / "fb_accounts.json"


def cookies_for(ck: dict) -> list:
    out = []
    for name, value in ck.items():
        if not value:
            continue
        out.append({
            "name": name,
            "value": str(value),
            "domain": ".facebook.com",
            "path": "/",
            "httpOnly": name in ("xs", "datr", "oo", "sb", "fr", "presence"),
            "secure": True,
            "sameSite": "None" if name in ("xs", "c_user", "datr") else "Lax",
        })
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--uid", default="", help="uid from data/fb_accounts.json (default: the verified one)")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--keep", type=float, default=0, help="close after N seconds (0 = stay open)")
    a = ap.parse_args()

    rows = json.loads(STORE.read_text())
    if a.uid:
        rec = next((r for r in rows if r.get("uid") == a.uid), None)
    else:
        rec = next((r for r in rows if r.get("state") == "verified"), None) or (rows[0] if rows else None)
    if not rec:
        print("no account in the ledger")
        return 2

    ck = rec.get("cookies") or {}
    print(f"uid={rec.get('uid')} phone={rec.get('phone')} cookies={list(ck)} token={len(rec.get('access_token') or '')}b")

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=a.headless,
            args=["--auto-open-devtools-for-tabs", "--start-maximized", "--disable-blink-features=AutomationControlled",
                  "--remote-debugging-port=9222"],
        )
        ctx = browser.new_context(
            viewport={"width": 1440, "height": 900},
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"),
            locale="en-US",
            timezone_id="Europe/Rome",
        )
        # warm up on the domain first so the cookie jar belongs to facebook.com
        page = ctx.new_page()
        page.goto("https://www.facebook.com/robots.txt", wait_until="domcontentloaded", timeout=45000)
        ctx.add_cookies(cookies_for(ck))
        page.goto("https://www.facebook.com/me", wait_until="domcontentloaded", timeout=60000)
        time.sleep(3)
        print("url:", page.url)
        print("title:", page.title())
        print("logged-in markers:", {
            "profile_id_in_url": "profile.php?id=" in page.url or page.url.rstrip("/").endswith("/me"),
            "has_nav": page.locator('[aria-label="Your profile"], [aria-label="Account"]').count() > 0,
        })
        print("\nSession is live in the window — Application ▸ Storage ▸ Cookies ▸ https://www.facebook.com")
        print("Ctrl+C or close the window to end.")

        try:
            if a.keep:
                time.sleep(a.keep)
            else:
                ctx.pages[0].wait_for_event("close", timeout=0) if hasattr(ctx.pages[0], "wait_for_event") else time.sleep(3600)
        except Exception:
            pass
        try:
            browser.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
