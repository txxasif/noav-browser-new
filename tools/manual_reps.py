#!/usr/bin/env python3
"""manual_reps — run the DevTools walk N times and print a table of what actually happened.

This is the "learn it manually first" tool: every rep opens a real (watchable) Chrome over
CDP, plays the operator's tap sequence on one bot number, and records:

    reached_code · sms_ticked · resend_taps · otp · elapsed

Nothing in the engine is touched by this script; it only observes and reports.

    PLAYWRIGHT_BROWSERS_PATH=engine/ms-playwright .venv/bin/python tools/manual_reps.py 10 --watch
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import otp_v2 as V                                              # noqa: E402

ART = ROOT / "artifacts" / "manual_reps"


def free_port() -> int:
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def chrome_bin() -> str:
    for p in ("/usr/bin/google-chrome", "/usr/bin/chromium",
              str(ROOT / "engine/ms-playwright/chromium-1234/chrome-linux/chrome")):
        if Path(p).exists():
            return p
    raise SystemExit("no chrome")


def snap(page, tag: str, rec: dict) -> None:
    ART.mkdir(parents=True, exist_ok=True)
    try:
        page.screenshot(path=str(ART / f"{int(time.time())}_{tag}.png"))
    except Exception:                                            # noqa: BLE001
        pass
    try:
        body = " | ".join(l.strip() for l in page.inner_text("body").splitlines() if l.strip())[:300]
    except Exception:                                            # noqa: BLE001
        body = ""
    rec.setdefault("screens", []).append({"tag": tag, "url": page.url, "text": body})


def one_rep(idx: int, port: int, watch: bool, tg=None) -> dict:
    from tg_numbers import TgNumbers
    from playwright.sync_api import sync_playwright

    if tg is None:
        tg = TgNumbers(session="tg_1", service="FACEBOOK", country="Italy Top",
                       mode="get", count=1, log=lambda m: None)
    rec = {"i": idx, "number": "", "t0": time.time()}

    with sync_playwright() as pw:
        b = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        # A FRESH context per rep: no cookies, no storage, different device seed.
        # Reusing one context made every later rep inherit the block of the first.
        from engine.eng_devices import for_seed, DEVICES
        from engine.eng_stealth import client_hint_headers, stealth_script
        pool = ["pixel7", "s23ultra", "a54", "redmi12", "pixel8", "pixel6a", "s22", "a34",
                "a14", "note12", "pocox5", "g84", "nordce3", "realme11", "moto_g54"]
        device = pool[(idx - 1) % len(pool)]
        ident = for_seed(f"rep{idx}", kind="mobile", device=device, chrome_major=151)
        # fresh exit IP per rep: the captcha/"security check" wall tracks the IP, not the UA
        proxy = None
        try:
            import json as _json
            pool = _json.load(open(ROOT / "data" / "igv2_proxies.json"))
            if pool:
                rec_p = pool[(idx - 1) % len(pool)]
                sid = f"{int(time.time()) % 100000}{idx}"
                user = (rec_p.get("user") or "") + (rec_p.get("sticky_fmt", "_sid_{}").format(sid)
                                                    if rec_p.get("sticky_fmt") else "")
                proxy = {"server": f"http://{rec_p['host']}:{rec_p['port']}",
                         "username": user, "password": rec_p.get("pass") or ""}
                rec["proxy"] = f"{rec_p['host']}:{rec_p['port']}"
        except Exception as exc:                               # noqa: BLE001
            rec["proxy_err"] = type(exc).__name__
        ctx = b.new_context(user_agent=ident["ua"], viewport={"width": ident["width"], "height": ident["height"]},
                            device_scale_factor=ident["dpr"], is_mobile=True, has_touch=True,
                            locale="en-US", extra_http_headers=client_hint_headers(ident),
                            proxy=proxy)
        page = ctx.new_page()
        cdp = ctx.new_cdp_session(page)
        cdp.send("Emulation.setDeviceMetricsOverride", {
            "width": ident["width"], "height": ident["height"], "deviceScaleFactor": ident["dpr"],
            "mobile": True, "screenWidth": ident["width"], "screenHeight": ident["height"]})
        cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 5})
        cdp.send("Emulation.setUserAgentOverride", {"userAgent": ident["ua"],
                                                    "acceptLanguage": "en-US,en;q=0.9",
                                                    "platform": "Linux armv8l"})
        ctx.add_init_script(stealth_script(ident))
        page.set_extra_http_headers(client_hint_headers(ident))
        ok_field = False
        for attempt in range(3):
            try:
                page.goto("https://m.facebook.com/login/identify/", wait_until="domcontentloaded", timeout=45000)
            except Exception:                                    # noqa: BLE001
                pass
            page.wait_for_timeout(1500 + attempt * 1000)
            V.dismiss_cookies(page)
            if V.number_field(page) is not None:
                ok_field = True
                break
        if not ok_field:
            rec["result"] = "no-field"        # no number was bought
            try:
                page.close()
            except Exception:                                    # noqa: BLE001
                pass
            return rec

        d = tg.get_number()                  # form is ready -> now it is safe to spend a number
        phone = d["number"]
        rec["number"] = phone
        f = V.number_field(page)
        f.click()
        page.keyboard.type(re.sub(r"\D", "", phone), delay=50)
        for route in ("continue", "enter"):
            if route == "continue":
                V.fb_click(page, ["Continue"])
            else:
                page.keyboard.press("Enter")
            page.wait_for_timeout(2200)
            if "find your profile" not in V._txt(page).lower():
                break
        snap(page, "submitted", rec)

        # walk to the code screen exactly like a human
        reached = False
        states = []
        for step in range(18):
            snap(page, f"step{step}", rec)
            st = V.fb_state(page)
            states.append(st)
            body = V._txt(page).lower()
            if st == "notfound":
                rec["result"] = "no-account"; return rec
            if st == "blocked":
                rec["result"] = "blocked"; return rec
            if st == "code":
                reached = True; break
            if "choose your account" in body:
                V.fb_click(page, ["Facebook"]); page.wait_for_timeout(900)
                V.fb_click(page, ["Continue"]); page.wait_for_timeout(700); continue
            if "security check" in body:
                V.dismiss_security_check(page)
                rec["security_check"] = True
                page.wait_for_timeout(1200)
                continue
            if any(x in body for x in V._PRESEND_CAPTCHA):
                solved = V.solve_presend_captcha(page)
                rec["captcha"] = solved
                page.wait_for_timeout(1200)
                continue
            if st == "modal":
                V.fb_click(page, ["Try again"]); page.wait_for_timeout(700); continue
            if st == "way":
                ticked = V.select_sms(page)
                if not ticked:                      # click the radio element itself
                    try:
                        page.locator('div[role="radio"]:has-text("SMS"), input[type="radio"]').last.click(timeout=2500)
                    except Exception:                # noqa: BLE001
                        pass
                    page.wait_for_timeout(400)
                    ticked = V._sms_ticked(page)
                rec["sms_ticked"] = ticked
                page.wait_for_timeout(500)
                nxt = V.fb_state(page)
                if nxt in ("code", "recipient", "modal"):
                    continue                       # never Continue onto an empty code screen
                if not V.fb_click(page, ["Continue"]):
                    V.fb_click(page, ["Try another way"])
                page.wait_for_timeout(1600); continue
            if st == "password" or "enter your password" in body:
                V.fb_click(page, ["Try another way", "Try another"]); page.wait_for_timeout(900); continue
            if "via whatsapp" in body:
                V.fb_click(page, ["Try another way", "Try another"]); page.wait_for_timeout(900); continue
            if st == "recipient" or "we'll send a code to" in body:
                V.fb_click(page, ["Continue"]); page.wait_for_timeout(1300); continue
            page.wait_for_timeout(700)
        rec["states"] = states
        rec["reached_code"] = reached
        rec["last_screen"] = rec["screens"][-1]["text"][:160] if rec["screens"] else ""
        snap(page, "code", rec)
        if not reached:
            rec["result"] = "no-code-screen"; return rec

        # 3 immediate taps, reacting to each sheet
        taps = 0
        for k in range(3):
            st = V.fb_state(page)
            if st == "code":
                if V.fb_click(page, ["Didn't get a code?", "I didn't get the code"]):
                    taps += 1
                page.wait_for_timeout(300)
                st = V.fb_state(page)
            if st == "modal":
                V.fb_click(page, ["Try again"]); page.wait_for_timeout(250)
                st = V.fb_state(page)
            if st == "way":
                if not V._sms_ticked(page):
                    V.select_sms(page)
                V.fb_click(page, ["Continue"]); taps += 1
                page.wait_for_timeout(500)
            elif st == "password":
                V.fb_click(page, ["Try another way"]); page.wait_for_timeout(500)
            elif st == "recipient":
                V.fb_click(page, ["Continue"]); page.wait_for_timeout(500)
        rec["resend_taps"] = taps
        snap(page, "after_burst", rec)

        otp = ""
        try:
            otp = tg.wait_code(phone, timeout_s=12, since=rec["t0"])
        except Exception:                                        # noqa: BLE001
            otp = ""
        rec["otp"] = otp
        rec["result"] = "ok" if otp else "no-otp"
        rec["elapsed"] = round(time.time() - rec["t0"], 1)
        snap(page, "final", rec)
        try:
            ctx.close()
        except Exception:                                        # noqa: BLE001
            pass
        return rec


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("reps", type=int, nargs="?", default=3)
    ap.add_argument("--watch", action="store_true")
    a = ap.parse_args()

    port = free_port()
    prof = ROOT / "profiles" / "manual_reps"
    prof.mkdir(parents=True, exist_ok=True)
    for n in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        try: (prof / n).unlink()
        except OSError: pass
    args = [chrome_bin(), f"--remote-debugging-port={port}", f"--user-data-dir={prof}",
            "--no-first-run", "--no-default-browser-check", "--no-sandbox", "--disable-dev-shm-usage",
            "--disable-blink-features=AutomationControlled"]
    if not a.watch:
        args.append("--headless=new")
    else:
        args += ["--window-size=430,950"]
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(60):
        time.sleep(0.5)
        import socket
        s = socket.socket()
        try:
            s.connect(("127.0.0.1", port)); s.close(); break
        except OSError:
            continue

    from tg_numbers import TgNumbers
    tg = TgNumbers(session="tg_1", service="FACEBOOK", country="Italy Top",
                   mode="get", count=1, log=lambda m: None)   # one loop for every rep

    rows = []
    for i in range(1, a.reps + 1):
        try:
            r = one_rep(i, port, a.watch, tg)
        except Exception as e:                                   # noqa: BLE001
            r = {"i": i, "result": f"error:{type(e).__name__}", "err": str(e)[:120]}
        rows.append(r)
        print(f"rep {i}: {r.get('result')} · number={r.get('number')} · sms={r.get('sms_ticked')} "
              f"· taps={r.get('resend_taps')} · otp={r.get('otp') or '—'} · {r.get('elapsed', '?')}s", flush=True)

    ART.mkdir(parents=True, exist_ok=True)
    (ART / f"run_{int(time.time())}.json").write_text(json.dumps(rows, indent=1))
    ok = sum(1 for r in rows if r.get("otp"))
    print(f"\n{ok}/{len(rows)} captured an OTP")
    return 0 if ok else 4


if __name__ == "__main__":
    sys.exit(main())
