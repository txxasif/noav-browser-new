#!/usr/bin/env python3
"""cdp_live — drive a REAL Chrome over DevTools (CDP) and walk the recovery flow by hand,
one number, printing every screen. No guessing: the browser window is open, the DOM is read
from the live session, and the SMS route is chosen explicitly (never WhatsApp).

    PLAYWRIGHT_BROWSERS_PATH=engine/ms-playwright .venv/bin/python tools/cdp_live.py [--watch]

Connects to an already-running Chrome on :9222 (starts one if needed), applies the mobile
emulation the creator uses (412x915, DPR 2.625, touch), then:

  identify -> type -> Continue
      password screen  -> "Try another way"
      whatsapp screen  -> "Try another way"      (this is the WhatsApp trap)
      way list         -> tick "Get code via SMS" -> Continue
      check-number     -> "I didn't get the code" x3 (Continue each time) -> wait 10 s
  then reads the OTP from the TG bot for that number.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import otp_v2 as V                                              # noqa: E402

ART = ROOT / "artifacts" / "cdp_live"
CHROME = None


def _free_port() -> int:
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def find_chrome() -> str:
    for p in (str(ROOT / "engine/ms-playwright/chromium-1234/chrome-linux/chrome"),
              "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"):
        if Path(p).exists():
            return p
    raise SystemExit("no chrome binary found")


def ensure_chrome(port: int, profile: Path, watch: bool) -> bool:
    """Start a Chrome with CDP if nothing is listening. Returns True if we started it."""
    import socket
    s = socket.socket()
    try:
        s.connect(("127.0.0.1", port))
        s.close()
        return False
    except OSError:
        pass
    profile.mkdir(parents=True, exist_ok=True)
    for n in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        try:
            (profile / n).unlink()
        except OSError:
            pass
    args = [find_chrome(), f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
            "--no-first-run", "--no-default-browser-check", "--disable-blink-features=AutomationControlled",
            "--no-sandbox", "--disable-dev-shm-usage"]
    if not watch:
        args.append("--headless=new")
    else:
        args += ["--window-size=430,950"]
    print("starting chrome:", " ".join(args[:3]), "…")
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    for _ in range(60):
        time.sleep(0.5)
        try:
            s = socket.socket(); s.connect(("127.0.0.1", port)); s.close(); return True
        except OSError:
            continue
    raise SystemExit("chrome did not open the devtools port")


def txt(page) -> str:
    try:
        return page.inner_text("body")
    except Exception:                                            # noqa: BLE001
        return ""


def shot(page, tag: str) -> None:
    ART.mkdir(parents=True, exist_ok=True)
    stamp = f"{int(time.time())}_{tag}"
    try:
        page.screenshot(path=str(ART / f"{stamp}.png"))
    except Exception:                                            # noqa: BLE001
        pass
    body = " | ".join([l.strip() for l in txt(page).splitlines() if l.strip()])[:400]
    (ART / f"{stamp}.json").write_text(json.dumps({"tag": tag, "url": page.url, "text": body}, indent=1))
    print(f"  [{tag}] {page.url[:52]} :: {body[:150]}")


def tap_text(page, labels) -> str:
    """Click by exact text inside any clickable element. Returns the label that worked."""
    for label in labels:
        try:
            loc = page.locator(f'div[role="button"]:text-is("{label}"), '
                               f'[role="button"]:has-text("{label}"), '
                               f'button:has-text("{label}"), a:has-text("{label}")')
            if loc.count():
                loc.first.click(timeout=3500)
                return label
        except Exception:                                        # noqa: BLE001
            continue
    return ""


def pick_sms(page) -> bool:
    """Tick 'Get code via SMS' (WhatsApp is the default) and verify aria-checked."""
    js = """() => {
        const els=[...document.querySelectorAll('[role="radio"],input[type="radio"]')];
        for (const e of els) {
            const row = e.closest('[role="radio"]') || e.closest('label') || e.parentElement;
            const t = ((row && row.innerText) || '').toLowerCase();
            if (t.includes('sms')) return e.getAttribute('aria-checked') === 'true' || e.checked === true;
        }
        return null;
    }"""
    for _ in range(3):
        for sel in ('div[role="radio"]:has-text("SMS")', '[role="radio"]:has-text("Get code via SMS")',
                    'div:has-text("Get code via SMS")'):
            try:
                loc = page.locator(sel)
                if loc.count():
                    loc.last.click(timeout=3000)
                    break
            except Exception:                                    # noqa: BLE001
                continue
        page.wait_for_timeout(500)
        try:
            if page.evaluate(js) is True:
                return True
        except Exception:                                        # noqa: BLE001
            pass
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0, help="0 = pick a free port")
    ap.add_argument("--watch", action="store_true", help="show the window (not headless)")
    ap.add_argument("--number", default="")
    a = ap.parse_args()

    number = a.number
    tg = None
    if not number:
        from tg_numbers import TgNumbers
        tg = TgNumbers(session="tg_1", service="FB NEW CREATE", country="Italy New Create",
                       mode="get", count=1, log=lambda m: None)
        d = tg.get_number()
        number = d["number"]
        print("bot number:", number)

    port = a.port or _free_port()
    print("devtools port:", port)
    ensure_chrome(port, ROOT / "profiles" / "cdp_live", a.watch)

    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        # mobile emulation exactly like the creator
        from engine.eng_devices import for_seed
        from engine.eng_stealth import client_hint_headers, stealth_script
        ident = for_seed("cdp_live", kind="mobile", device="pixel7", chrome_major=151)
        cdp = ctx.new_cdp_session(page)
        cdp.send("Emulation.setDeviceMetricsOverride", {
            "width": ident["width"], "height": ident["height"], "deviceScaleFactor": ident["dpr"],
            "mobile": True, "screenWidth": ident["width"], "screenHeight": ident["height"]})
        cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 5})
        cdp.send("Emulation.setUserAgentOverride", {
            "userAgent": ident["ua"], "acceptLanguage": "en-US,en;q=0.9",
            "platform": "Linux armv8l"})
        ctx.add_init_script(stealth_script(ident))
        page.set_extra_http_headers(client_hint_headers(ident))

        page.goto("https://m.facebook.com/login/identify/", wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(1500)
        shot(page, "identify")
        V.dismiss_cookies(page)

        f = V.number_field(page)
        if f is None:
            print("no number field"); return 2
        f.click()
        page.keyboard.type(re.sub(r"\D", "", number), delay=55)
        shot(page, "typed")

        submitted = False
        for route in ("continue", "enter"):
            if route == "continue":
                tap_text(page, ["Continue"])
            else:
                page.keyboard.press("Enter")
            page.wait_for_timeout(2500)
            body = txt(page).lower()
            if "find your profile" not in body:
                submitted = True
                print(f"submitted via {route}")
                break
        shot(page, "after_submit")
        if not submitted:
            print("form did not submit"); return 3

        # ---- the operator's sequence, played literally
        for step in range(14):
            body = txt(page).lower()
            if "via whatsapp" in body or "via whats app" in body:
                print("  whatsapp default → Try another way")
                tap_text(page, ["Try another way", "Try another"]); page.wait_for_timeout(1200)
                shot(page, f"wa_escape_{step}"); continue
            if "enter your password" in body or "log in to use your profile" in body:
                print("  password screen → Try another way")
                tap_text(page, ["Try another way", "Try another"]); page.wait_for_timeout(1200)
                shot(page, f"pw_escape_{step}"); continue
            if "choose a way" in body or "get code via sms" in body:
                ok = pick_sms(page)
                print(f"  way list → SMS ticked={ok}")
                shot(page, f"way_{step}")
                tap_text(page, ["Continue"]); page.wait_for_timeout(1600)
                shot(page, f"way_continue_{step}"); continue
            if "choose your account" in body:
                tap_text(page, ["Facebook"]); page.wait_for_timeout(900)
                tap_text(page, ["Continue"]); page.wait_for_timeout(1500)
                shot(page, f"account_{step}"); continue
            if "we'll send a code" in body or "check your number" in body or "we sent a code" in body:
                print("  check-number screen → I didn't get the code ×3")
                shot(page, f"check_{step}")
                break
            page.wait_for_timeout(800)
            shot(page, f"idle_{step}")

        # ---- 3-4 bumps, then the 10 s wait
        for k in range(4):
            before = txt(page).lower()
            label = tap_text(page, ["I didn't get the code", "Didn't get a code?", "Didn't get the code?",
                                    "Try again"])
            page.wait_for_timeout(1200)
            body = txt(page).lower()
            if "choose a way" in body or "get code via sms" in body or "via whatsapp" in body:
                if "via whatsapp" in body:
                    tap_text(page, ["Try another way"])
                    page.wait_for_timeout(1000)
                pick_sms(page)
                tap_text(page, ["Continue"])
                page.wait_for_timeout(1400)
            print(f"  bump {k + 1}: clicked={label!r} changed={body != before}")
            shot(page, f"bump_{k}")

        print("  waiting 10 s for the SMS…")
        since = time.time() - 120
        otp = ""
        if tg is not None:
            try:
                otp = tg.wait_code(number, timeout_s=45, since=since)
            except Exception as e:                               # noqa: BLE001
                print("  bot:", type(e).__name__, str(e)[:60])
        shot(page, "final")
        print("RESULT:", {"number": number, "otp": otp or "—"})
        return 0 if otp else 4


if __name__ == "__main__":
    sys.exit(main())
