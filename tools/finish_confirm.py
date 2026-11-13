"""finish_confirm.py — clear the SMS "confirm your account" gate on a stored FB account.

The account landed in the app but facebook.com redirects to confirmemail.php and asks for a
5-digit code sent to the account's own number. We own the number (TG bot), so the gate is
solvable — no selfie, no ID.

    .venv/bin/python tools/finish_confirm.py --uid 61596384804252 [--session tg_1]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

LEDGER = ROOT / "data" / "otp_v4_accounts.json"
UA = ("Mozilla/5.0 (Linux; Android 13; SM-S918B) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--uid", required=True)
    ap.add_argument("--session", default="")
    ap.add_argument("--headless", action="store_true", default=True)
    a = ap.parse_args()

    rows = json.loads(LEDGER.read_text())
    rec = next((r for r in rows if r["uid"] == a.uid), None)
    if not rec:
        print("uid not in ledger")
        return 2
    phone = rec["phone"]
    ck = [{"name": k, "value": v, "domain": ".facebook.com", "path": "/",
           "httpOnly": k in ("xs", "datr", "oo"), "secure": True, "sameSite": "None"}
          for k, v in rec["cookies"].items() if v]

    from tg_numbers import TgNumbers
    from playwright.sync_api import sync_playwright

    sessions = [a.session] if a.session else ["tg_1", "tg_2", "tg_3", "tg_4"]

    with sync_playwright() as p:
        b = p.chromium.launch(headless=a.headless, args=["--no-sandbox"])
        ctx = b.new_context(user_agent=UA, viewport={"width": 412, "height": 915}, locale="en-US")
        ctx.add_cookies(ck)
        pg = ctx.new_page()
        pg.goto("https://m.facebook.com/", wait_until="load", timeout=60000)
        time.sleep(5)
        body = pg.inner_text("body")
        print("URL:", pg.url)
        print("TEXT:", body[:220].replace("\n", " · "))
        if "Confirmation code" not in body:
            print("not a confirm gate — nothing to do")
            print("state check:", end=" ")
            b.close()
            return 0

        for label in ("I didn’t get the code", "I didn't get the code", "Send code"):
            try:
                el = pg.get_by_text(label, exact=False).first
                if el.count():
                    el.click(timeout=5000)
                    print("requested a code")
                    time.sleep(4)
                    break
            except Exception:
                pass

        code = ""
        for s in sessions[:1] if a.session else sessions:
            try:
                tg = TgNumbers(session=s, service="FB NEW CREATE", country="Italy New Create",
                               mode="get", count=1, log=lambda m: None)
                code = tg.wait_code(phone.lstrip("+"), timeout_s=90)
            except Exception:
                code = ""
            if code:
                print(f"code {code} from {s}")
                break
        if not code:
            print("no code received")
            b.close()
            return 1

        try:
            box = pg.query_selector('input[type="text"], input[inputmode="numeric"], input[name*="code"]')
            if box:
                box.fill(str(code))
            else:
                pg.keyboard.type(str(code))
            time.sleep(1)
            for label in ("Next", "Continue", "Confirm"):
                el = pg.get_by_text(label, exact=False).first
                if el.count():
                    el.click(timeout=5000)
                    break
            time.sleep(8)
            print("after submit:", pg.url)
            print("body:", pg.inner_text("body")[:260].replace("\n", " · "))
        finally:
            b.close()

    # re-validate
    try:
        from curl_cffi import requests as cr
        tok = rec.get("access_token", "")
        g = cr.get("https://graph.facebook.com/me", params={"access_token": tok, "fields": "id,name"},
                   impersonate="chrome", timeout=25)
        print("graph:", g.status_code, g.text[:100])
        state = "verified" if g.status_code == 200 else ("checkpoint" if "checkpoint" in g.text.lower() else "confirm")
        for r in rows:
            if r["uid"] == a.uid:
                r["state"] = state
        LEDGER.write_text(json.dumps(rows, indent=2))
        print("state stored:", state)
    except Exception as exc:                                   # noqa: BLE001
        print("verify failed:", type(exc).__name__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
