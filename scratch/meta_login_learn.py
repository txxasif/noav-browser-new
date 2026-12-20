#!/usr/bin/env python3
"""meta_login_learn.py — headed Meta (facebook.com) login learner + cookie capture.

Run:
  PLAYWRIGHT_BROWSERS_PATH=engine/ms-playwright .venv/bin/python scratch/meta_login_learn.py \
      --email 13mz1i@gshopt.com --password 'TUSLBRS@11' \
      --inbox https://email.yamin.bd/getcode/<hash> --tag acc1

What it does (and logs, step by step, so the login process is learned):
  1. headed Chromium (x11 ozone, real display) with a persistent profile in profiles/meta_learn_<tag>
  2. https://www.facebook.com/login  -> email + password -> Log in
  3. if a device/email checkpoint appears: poll the getcode inbox URL for the code, fill it
  4. cookies: cookies/meta_<tag>.json (playwright storage_state) + cookies/meta_<tag>.txt (header)
  5. screenshots every step into screens/learn_meta/<tag>/
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from playwright.sync_api import sync_playwright  # noqa: E402

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/151.0.0.0 Safari/537.36")


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} [meta] {msg}", flush=True)


def inbox_code(url: str, timeout: int = 180) -> str | None:
    """Poll the private getcode API until it carries an OTP."""
    end = time.time() + timeout
    last = ""
    while time.time() < end:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
        except Exception as exc:
            data = {}
            last = f"fetch error: {exc}"
        code = (data or {}).get("code")
        if code:
            log(f"inbox: code {code} (subject={data.get('message')!r})")
            return str(code)
        status = (data or {}).get("status")
        if status and status != last:
            log(f"inbox: status={status} total={data.get('total')}")
            last = status
        time.sleep(4)
    log("inbox: no code within timeout")
    return None


def snap(page, out: str, tag: str) -> None:
    try:
        page.screenshot(path=os.path.join(out, f"{int(time.time())}_{tag}.png"), full_page=False)
    except Exception:
        pass


def text_of(page, limit: int = 400) -> str:
    try:
        return page.inner_text("body")[:limit].replace("\n", " | ")
    except Exception:
        return ""


def fill_code(page, code: str) -> bool:
    sels = ['input[name="approvals_code"]', 'input[name="verificationCode"]',
            'input[autocomplete="one-time-code"]', 'input[inputmode="numeric"]',
            'input[name="email_code"]', 'input[type="text"]']
    for sel in sels:
        try:
            nodes = page.query_selector_all(sel)
        except Exception:
            continue
        for n in nodes:
            try:
                if not n.is_visible():
                    continue
                n.click()
                n.fill("")
                n.type(code, delay=90)
                log(f"filled code into {sel}")
                return True
            except Exception:
                continue
    return False


def press_continue(page) -> bool:
    names = ["Continue", "Next", "Submit", "Confirm", "Log in", "Log In", "Done"]
    for name in names:
        try:
            b = page.get_by_role("button", name=name, exact=False).first
            if b.is_visible(timeout=1500):
                b.click()
                log(f"clicked button {name!r}")
                return True
        except Exception:
            continue
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--inbox", default="")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--hold", type=int, default=25)
    a = ap.parse_args()

    prof = os.path.join(ROOT, "profiles", f"meta_learn_{a.tag}")
    os.makedirs(prof, exist_ok=True)
    shots = os.path.join(ROOT, "screens", "learn_meta", a.tag)
    os.makedirs(shots, exist_ok=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            prof, headless=False, channel=None,
            args=["--ozone-platform=x11", "--window-position=60,40", "--window-size=1280,900",
                  "--disable-blink-features=AutomationControlled", "--no-first-run",
                  "--no-default-browser-check"],
            viewport={"width": 1280, "height": 860}, locale="en-US", user_agent=UA,
            timezone_id="Asia/Dhaka",
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.on("framenavigated", lambda f: log(f"nav -> {f.url[:120]}") if f == page.main_frame else None)

        log("opening facebook.com/login")
        page.goto("https://www.facebook.com/login", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        snap(page, shots, "01_login_page")
        log(f"page: {text_of(page, 200)}")

        # email + password
        try:
            page.fill('input[name="email"]', a.email, timeout=15000)
            page.fill('input[name="pass"]', a.password, timeout=15000)
            log("filled email + password")
        except Exception as exc:
            log(f"fill failed: {exc}")
        snap(page, shots, "02_filled")
        page.click('button[name="login"], button[type="submit"]', timeout=15000)
        log("submitted login")
        page.wait_for_timeout(6000)
        snap(page, shots, "03_after_submit")
        log(f"url={page.url[:140]}")
        log(f"page: {text_of(page, 300)}")

        # checkpoint / code loop
        for attempt in range(4):
            low = text_of(page, 3000).lower()
            url = page.url.lower()
            needs_code = ("code" in low and ("email" in low or "sent" in low)) or "checkpoint" in url \
                or "two_step" in url or "approvals" in url or "auth.meta.com" in url
            if not needs_code:
                break
            log(f"challenge detected (attempt {attempt + 1}): {text_of(page, 200)}")
            snap(page, shots, f"04_challenge_{attempt}")
            if not a.inbox:
                log("no inbox url given — stopping at the challenge")
                break
            code = inbox_code(a.inbox, timeout=150)
            if not code:
                break
            if fill_code(page, code):
                snap(page, shots, f"05_code_filled_{attempt}")
                press_continue(page)
                page.wait_for_timeout(7000)
                snap(page, shots, f"06_after_code_{attempt}")
                log(f"url={page.url[:140]} page: {text_of(page, 250)}")
            else:
                log("no code input found on the page")
                break

        # cookies
        cookies = ctx.cookies()
        state = {"cookies": cookies, "origins": []}
        with open(os.path.join(ROOT, "cookies", f"meta_{a.tag}.json"), "w") as fh:
            json.dump(state, fh, indent=1)
        keep = [c for c in cookies if c["name"] in
                ("c_user", "xs", "datr", "sb", "fr", "presence", "dpr", "wd", "m_pixel_ratio", "locale")]
        header = "; ".join(f"{c['name']}={c['value']}" for c in keep)
        with open(os.path.join(ROOT, "cookies", f"meta_{a.tag}.txt"), "w") as fh:
            fh.write(header + "\n")
        log(f"cookies: {len(cookies)} total, {len(keep)} meta-core -> cookies/meta_{a.tag}.json|txt")
        for c in cookies:
            if c["name"] in ("c_user", "xs", "datr", "sb"):
                log(f"  {c['name']} = {c['value'][:40]}… domain={c['domain']}")
        log(f"FINAL url={page.url[:140]}")
        log(f"FINAL page: {text_of(page, 300)}")
        snap(page, shots, "99_final")
        page.wait_for_timeout(a.hold * 1000)
        ctx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
