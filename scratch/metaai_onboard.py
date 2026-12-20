#!/usr/bin/env python3
"""metaai_onboard.py — finish the meta.ai post-login onboarding (birthday year) and verify the
authenticated chat shell, then capture BOTH cookies and localStorage (the OIDC session lives in
web storage, not a cookie), save them, send one probe prompt and hold the headed window.

  .venv/bin/python scratch/metaai_onboard.py --tag acc1 --year 1996 --hold 240
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from playwright.sync_api import sync_playwright  # noqa: E402

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/151.0.0.0 Safari/537.36")


def log(m: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} [onboard] {m}", flush=True)


def body(page, n: int = 320) -> str:
    try:
        return " | ".join(x.strip() for x in page.inner_text("body")[:n].split("\n") if x.strip())
    except Exception:
        return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--year", default="1996")
    ap.add_argument("--hold", type=int, default=180)
    a = ap.parse_args()

    prof = os.path.join(ROOT, "profiles", f"metaai_{a.tag}")
    shots = os.path.join(ROOT, "screens", "learn_meta_ai", a.tag)
    os.makedirs(shots, exist_ok=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            prof, headless=False,
            args=["--ozone-platform=x11", "--window-position=80,40", "--window-size=1280,900",
                  "--disable-blink-features=AutomationControlled", "--no-first-run",
                  "--no-default-browser-check"],
            viewport={"width": 1280, "height": 860}, locale="en-US", user_agent=UA,
            timezone_id="Asia/Dhaka",
            extra_http_headers={"Accept-Language": "en-US,en;q=0.9"},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.on("framenavigated", lambda f: log(f"NAV -> {f.url[:130]}") if f == page.main_frame else None)
        page.goto("https://www.meta.ai/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(6000)

        for i in range(6):
            page.screenshot(path=os.path.join(shots, f"o{i}_state.png"))
            txt = body(page, 260)
            log(f"round {i} url={page.url[:110]} text={txt[:180]}")

            progressed = False
            # birthday gate
            try:
                sel = page.locator("select").first
                if sel.is_visible(timeout=1200):
                    opts = sel.locator("option").all_inner_texts()
                    log(f"select year options: {opts[:6]}…" if len(opts) > 6 else f"select year options: {opts}")
                    pick = None
                    for o in opts:
                        if o.strip().isdigit() and 1960 <= int(o) <= 2005:
                            pick = o
                            break
                    if not pick and opts:
                        pick = opts[-1]
                    if pick:
                        sel.select_option(label=pick)
                        log(f"selected birth year {pick}")
                        progressed = True
            except Exception:
                pass
            for label in ("Continue", "Next", "Done"):
                try:
                    b = page.get_by_role("button", name=label, exact=False).first
                    if b.is_visible(timeout=1200):
                        b.click()
                        log(f"clicked {label!r}")
                        page.wait_for_timeout(4000)
                        progressed = True
                        break
                except Exception:
                    continue
            for label in ("Not now", "Maybe later", "Skip", "Save", "Decline optional cookies",
                          "Allow all cookies", "Got it", "Close"):
                try:
                    b = page.get_by_role("button", name=label, exact=False).first
                    if b.is_visible(timeout=800):
                        b.click()
                        log(f"dismissed {label!r}")
                        page.wait_for_timeout(1500)
                        progressed = True
                except Exception:
                    pass
            if not progressed:
                break

        page.wait_for_timeout(3000)
        page.screenshot(path=os.path.join(shots, "o9_shell.png"))
        log(f"shell url={page.url[:120]} text={body(page, 320)}")

        cookies = ctx.cookies()
        ls = page.evaluate("() => Object.fromEntries(Object.entries(localStorage))")
        ss = page.evaluate("() => Object.fromEntries(Object.entries(sessionStorage))")
        with open(os.path.join(ROOT, "cookies", f"metaai_{a.tag}.json"), "w") as fh:
            json.dump({"cookies": cookies, "origins": [{"origin": "https://www.meta.ai",
                                                        "localStorage": [{"name": k, "value": v} for k, v in ls.items()]}],
                       "sessionStorage": ss}, fh, indent=1)
        keep = ("c_user", "xs", "datr", "sb", "fr", "presence", "dpr", "wd", "locale", "m_pixel_ratio")
        with open(os.path.join(ROOT, "cookies", f"metaai_{a.tag}.txt"), "w") as fh:
            fh.write("; ".join(f"{c['name']}={c['value']}" for c in cookies if c["name"] in keep) + "\n")
        log(f"cookies={len(cookies)} localStorage keys={list(ls)}")
        for c in cookies:
            log(f"  cookie {c['name']}={c['value'][:28]}… dom={c['domain']}")
        for k, v in ls.items():
            log(f"  ls {k} = {str(v)[:80]}")

        try:
            box = page.get_by_placeholder("Ask Meta AI").first
            if box.is_visible(timeout=4000):
                box.click()
                box.type("Reply with exactly: session ok", delay=35)
                page.keyboard.press("Enter")
                page.wait_for_timeout(9000)
                page.screenshot(path=os.path.join(shots, "o10_reply.png"))
                log(f"reply text={body(page, 600)}")
        except Exception as exc:
            log(f"probe failed: {type(exc).__name__}")

        log(f"FINAL {page.url[:140]}")
        page.wait_for_timeout(a.hold * 1000)
        ctx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
