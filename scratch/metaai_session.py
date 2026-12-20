#!/usr/bin/env python3
"""metaai_session.py — resume the meta.ai profile: dismiss post-login modals, verify the
authenticated shell, dump cookies (storage_state + header), and hold the headed window open.

Also works as the tail end of a login run (the "Save your login info?" sheet that appears
right after the emailed code is accepted).

  .venv/bin/python scratch/metaai_session.py --tag acc1 [--hold 300] [--shots-suffix resume]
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
    print(f"{time.strftime('%H:%M:%S')} [session] {m}", flush=True)


def body(page, n: int = 300) -> str:
    try:
        return " | ".join(x.strip() for x in page.inner_text("body")[:n].split("\n") if x.strip())
    except Exception:
        return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--hold", type=int, default=120)
    ap.add_argument("--suffix", default="resume")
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
        page.wait_for_timeout(5000)
        page.screenshot(path=os.path.join(shots, f"r1_{a.suffix}_open.png"))
        log(f"open url={page.url[:130]}")
        log(f"     text={body(page, 220)}")

        # post-login sheets / cookie banner
        for label in ("Not now", "Save", "Continue", "Allow all cookies", "Decline optional cookies",
                      "Got it", "Maybe later"):
            try:
                el = page.get_by_role("button", name=label, exact=False).first
                if el.is_visible(timeout=1200):
                    el.click()
                    log(f"dismissed {label!r}")
                    page.wait_for_timeout(2000)
            except Exception:
                pass
        page.screenshot(path=os.path.join(shots, f"r2_{a.suffix}_after_modals.png"))
        log(f"after modals url={page.url[:130]}")
        log(f"             text={body(page, 220)}")

        # verify authenticated: no header "Log in" and an account surface exists
        logged_in = False
        try:
            logged_in = page.get_by_role("button", name="Log in", exact=True).first.is_visible(timeout=1500) is False
        except Exception:
            logged_in = True
        log(f"logged_in={logged_in}")

        cookies = ctx.cookies()
        with open(os.path.join(ROOT, "cookies", f"metaai_{a.tag}.json"), "w") as fh:
            json.dump({"cookies": cookies, "origins": []}, fh, indent=1)
        keep = ("c_user", "xs", "datr", "sb", "fr", "presence", "dpr", "wd", "locale", "m_pixel_ratio")
        with open(os.path.join(ROOT, "cookies", f"metaai_{a.tag}.txt"), "w") as fh:
            fh.write("; ".join(f"{c['name']}={c['value']}" for c in cookies if c["name"] in keep) + "\n")
        log(f"cookies: {len(cookies)} -> cookies/metaai_{a.tag}.json")
        for c in cookies:
            if c["name"] in ("c_user", "xs", "datr", "sb"):
                log(f"  {c['name']}={c['value'][:34]}… dom={c['domain']}")

        # one real interaction to prove the shell works, then hold for the operator
        try:
            box = page.get_by_placeholder("Ask Meta AI").first
            if box.is_visible(timeout=3000):
                box.click()
                box.type("say hi in one short line", delay=40)
                page.keyboard.press("Enter")
                page.wait_for_timeout(7000)
                log(f"prompt reply text={body(page, 400)}")
        except Exception as exc:
            log(f"prompt attempt failed: {type(exc).__name__}")

        page.screenshot(path=os.path.join(shots, f"r3_{a.suffix}_final.png"))
        log(f"FINAL {page.url[:140]}")
        page.wait_for_timeout(a.hold * 1000)
        ctx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
