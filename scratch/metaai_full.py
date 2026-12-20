#!/usr/bin/env python3
"""metaai_full.py — one-session meta.ai login: auth.meta.com email door -> emailed code ->
birthday onboarding -> authenticated shell -> cookies + web storage captured.

Why one session: the OIDC login is only persisted once the post-login onboarding (birthday)
completes; killing the browser before that leaves no c_user/session cookie behind.

  .venv/bin/python -u scratch/metaai_full.py --email X --password Y --inbox URL --tag acc1
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from playwright.sync_api import sync_playwright  # noqa: E402

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/151.0.0.0 Safari/537.36")


def log(m: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} [full] {m}", flush=True)


def body(page, n: int = 300) -> str:
    try:
        return " | ".join(x.strip() for x in page.inner_text("body")[:n].split("\n") if x.strip())
    except Exception:
        return ""


def fresh_code(url: str, since: float, timeout: int = 200) -> str | None:
    """Poll the private getcode API for a code whose email arrived after `since` (epoch)."""
    end, last = time.time() + timeout, ""
    while time.time() < end:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                d = json.loads(r.read().decode("utf-8", "replace"))
        except Exception as exc:
            d, last = {}, f"err {exc}"
        msgs = d.get("messages") or []
        for m in msgs:
            iso = m.get("received_at") or ""
            try:
                ts = datetime.fromisoformat(iso).timestamp()
            except Exception:
                ts = 0
            if m.get("code") and ts >= since - 5:
                log(f"inbox FRESH code={m['code']} subject={m.get('subject')!r} at={iso}")
                return str(m["code"])
        st = d.get("status")
        if st != last:
            log(f"inbox status={st} total={d.get('total')}")
            last = st
        time.sleep(4)
    log("inbox: no fresh code in time")
    return None


def click(page, label, role="button", wait=1500) -> bool:
    try:
        el = page.get_by_role(role, name=label, exact=False).first
        if el.is_visible(timeout=wait):
            el.click()
            log(f"click {role} {label!r}")
            return True
    except Exception:
        pass
    return False


def click_any(page, text, wait=2000) -> bool:
    try:
        el = page.get_by_text(text, exact=False).first
        if el.is_visible(timeout=wait):
            el.click()
            log(f"click text {text!r}")
            return True
    except Exception:
        pass
    return False


def fill(page, sels, value) -> bool:
    for sel in sels:
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=1500):
                loc.click()
                loc.fill("")
                loc.type(value, delay=45)
                log(f"fill {sel}")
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
    ap.add_argument("--year", default="1996")
    ap.add_argument("--hold", type=int, default=120)
    a = ap.parse_args()

    prof = os.path.join(ROOT, "profiles", f"metaai_{a.tag}")
    shots = os.path.join(ROOT, "screens", "learn_meta_ai", a.tag)
    os.makedirs(prof, exist_ok=True)
    os.makedirs(shots, exist_ok=True)
    started = time.time()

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

        def shot(tag):
            try:
                page.screenshot(path=os.path.join(shots, f"f_{tag}.png"))
            except Exception:
                pass
            log(f"[{tag}] url={page.url[:110]} text={body(page, 200)}")

        page.goto("https://www.meta.ai/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
        shot("01_landing")

        click(page, "Continue")      # welcome gate
        page.wait_for_timeout(2000)
        click(page, "Log in")
        page.wait_for_timeout(6000)
        shot("02_auth")

        # cookie banner then the email door
        if click_any(page, "Allow all cookies", 2500) or click_any(page, "Decline optional cookies", 1500):
            page.wait_for_timeout(2000)
            shot("03_cookies")
        if not click_any(page, "Use mobile number or email", 4000):
            log("email door missing")
        page.wait_for_timeout(4000)
        shot("04_email_door")

        fill(page, ['input[name="email"]', 'input[type="email"]', 'input[name="identifier"]',
                    'input[autocomplete="username"]', 'input[type="text"]'], a.email)
        shot("05_email_typed")
        click(page, "Continue") or click_any(page, "Continue")
        page.wait_for_timeout(6000)
        shot("06_after_email")

        # code screen — pull a FRESH code (emailed by this run)
        if a.inbox:
            code = fresh_code(a.inbox, started, timeout=200)
            if code:
                if fill(page, ['input[name="approvals_code"]', 'input[autocomplete="one-time-code"]',
                               'input[inputmode="numeric"]', 'input[type="text"]'], code):
                    shot("07_code_typed")
                    click(page, "Continue")
                    page.wait_for_timeout(9000)
                    shot("08_after_code")
        # fallback: password door
        if "Check your emails" in body(page, 400) or "check your email" in body(page, 400).lower():
            log("still on code screen — trying password door")
            if click_any(page, "Enter password instead", 2500):
                page.wait_for_timeout(2500)
                fill(page, ['input[name="pass"]', 'input[name="password"]', 'input[type="password"]'], a.password)
                shot("09_password_typed")
                click(page, "Continue") or click_any(page, "Continue")
                page.wait_for_timeout(9000)
                shot("10_after_password")

        # save-login-info sheet
        click(page, "Not now", wait=4000)
        page.wait_for_timeout(2500)
        shot("11_after_save_prompt")

        # birthday onboarding + any remaining gate, loop
        for i in range(6):
            progressed = False
            try:
                sel = page.locator("select").first
                if sel.is_visible(timeout=1200):
                    opts = [o.strip() for o in sel.locator("option").all_inner_texts()]
                    log(f"year options: {opts[:5]} … {opts[-3:]}")
                    pick = a.year if a.year in opts else next((o for o in opts if o.isdigit()), None)
                    if pick:
                        sel.select_option(label=pick)
                        log(f"birth year -> {pick}")
                        progressed = True
            except Exception:
                pass
            if click(page, "Continue", wait=1500):
                page.wait_for_timeout(4500)
                progressed = True
            for lab in ("Not now", "Maybe later", "Skip", "Got it", "Save"):
                if click(page, lab, wait=700):
                    page.wait_for_timeout(1500)
                    progressed = True
            shot(f"12_onboard_{i}")
            if not progressed:
                break

        # shell check
        page.wait_for_timeout(4000)
        shell = body(page, 300)
        log(f"shell: {shell[:240]}")
        shot("13_shell")

        cookies = ctx.cookies()
        try:
            ls = page.evaluate("() => Object.fromEntries(Object.entries(localStorage))")
        except Exception:
            ls = {}
        try:
            ss = page.evaluate("() => Object.fromEntries(Object.entries(sessionStorage))")
        except Exception:
            ss = {}
        out = {"email": a.email, "captured_at": int(time.time()), "url": page.url,
               "cookies": cookies,
               "origins": [{"origin": "https://www.meta.ai",
                            "localStorage": [{"name": k, "value": v} for k, v in ls.items()]}],
               "sessionStorage": ss}
        with open(os.path.join(ROOT, "cookies", f"metaai_{a.tag}.json"), "w") as fh:
            json.dump(out, fh, indent=1)
        keep = ("c_user", "xs", "datr", "sb", "fr", "presence", "dpr", "wd", "locale", "m_pixel_ratio")
        with open(os.path.join(ROOT, "cookies", f"metaai_{a.tag}.txt"), "w") as fh:
            fh.write("; ".join(f"{c['name']}={c['value']}" for c in cookies if c["name"] in keep) + "\n")
        log(f"cookies={len(cookies)} ls_keys={list(ls)} ss_keys={list(ss)}")
        for c in cookies:
            if c["name"] in ("c_user", "xs", "sb", "fr", "datr"):
                log(f"  cookie {c['name']}={c['value'][:30]}… dom={c['domain']}")

        # prove the shell works
        try:
            box = page.get_by_placeholder("Ask Meta AI").first
            if box.is_visible(timeout=4000):
                box.click()
                box.type("Reply with exactly: session ok", delay=40)
                page.keyboard.press("Enter")
                page.wait_for_timeout(9000)
                shot("14_reply")
        except Exception as exc:
            log(f"probe failed: {type(exc).__name__}")

        log(f"FINAL {page.url[:140]}")
        page.wait_for_timeout(a.hold * 1000)
        ctx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
