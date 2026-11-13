"""Learn: add MULTIPLE numbers to ONE Meta account via Account Center, using TG-bot numbers.

Reuses the proven pieces:
  otp_lab.login()                 -> signs into Account Center for a Meta-list account
  phone_otp.TWOFA_URL / add_number_flow -> the 2FA "add phone number" flow
  tg_numbers.TgNumbers            -> numbers + OTPs from @aznumber87_bot (all sessions)

It adds N numbers to the SAME account sequentially, printing each result, so we learn
whether Meta accepts several numbers and whether every OTP arrives.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / "engine" / "ms-playwright"))

import otp_lab as O                      # noqa: E402
import phone_otp as P                    # noqa: E402
from tg_numbers import TgNumbers         # noqa: E402
from engine.eng_constants import _NOVA_FLAGS  # noqa: E402
from ai_config import CAPTCHA_EXT_DIR    # noqa: E402


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", default="", help="Meta account id (default: first unused)")
    ap.add_argument("--count", type=int, default=2, help="how many numbers to add")
    ap.add_argument("--headless", action="store_true")
    a = ap.parse_args()

    pool = O.meta_list()
    free = [x for x in pool if not x["connected"]]
    if a.id:
        free = [x for x in free if x["id"] == a.id]
    if not free:
        log("no unused Meta account")
        return 3
    acct = free[0]
    log(f"account: {acct['id']} {acct['email']}")

    tg = TgNumbers(session="all", mode="get", log=log)

    from playwright.sync_api import sync_playwright
    run_dir = tempfile.mkdtemp(prefix="learn_multi_")
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            os.path.join(run_dir, "prof"), headless=a.headless,
            viewport={"width": 1280, "height": 900}, locale="en-US",
            args=list(_NOVA_FLAGS) + ["--disable-notifications", "--noerrdialogs",
                                      f"--load-extension={CAPTCHA_EXT_DIR}",
                                      f"--disable-extensions-except={CAPTCHA_EXT_DIR}"],
            ignore_default_args=["--enable-automation"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        pw_ctx = O._pw_ctx if hasattr(O, "_pw_ctx") else None
        ok = O.login(page, acct["email"], acct.get("meta_password") or acct.get("password"), 1, run_dir, acct=acct)
        log(f"login -> {ok}")
        if not ok:
            return 4

        results = []
        for i in range(a.count):
            log(f"--- number {i + 1}/{a.count}")
            page.goto(P.TWOFA_URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2500)
            try:
                res = P.add_number_flow(page, tg, ["tg"], 1, run_dir,
                                        max_resend=12, first_wait=20, resend_every=12, timeout=180)
            except Exception as e:  # noqa: BLE001
                res = {"status": f"error:{type(e).__name__}: {str(e)[:80]}"}
            results.append(res)
            log(f"result {i + 1}: {res}")
            # reload the 2FA page so the next add starts clean
            page.goto(P.TWOFA_URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2500)

        log("=== SUMMARY")
        for r in results:
            log(f"  {r}")
        if any(r.get("status") == "connected" for r in results):
            O.mark_connected(acct["id"], results[0].get("number", ""), results[0].get("range", "tg"))
            log(f"marked {acct['id']} as has-number")
        time.sleep(3)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
