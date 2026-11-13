"""filter_numbers.py — decide which numbers are still UNUSED on Facebook.

For each number: open facebook.com/login/identify, submit it, and read the verdict.

  "No account found" / "couldn't find"      -> FRESH  (no FB account uses it)
  "Choose a way to log in" / account name   -> USED   (an account already exists)
  "recently used to verify a different..."  -> USED   (registration wall)

Usage:
  filter_numbers.py --numbers "+39...,+39..." [--workers 3] [--headless]
  filter_numbers.py --batch 10                (pull a fresh bulk batch from the bot first)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / "engine" / "ms-playwright"))

OUT = ROOT / "data" / "number_filter.json"


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def verdict(page) -> tuple[str, str]:
    try:
        body = page.inner_text("body").lower()
    except Exception:
        return "unknown", ""
    if ("no account found" in body or "couldn't find" in body
            or "no search results" in body or "doesn't match" in body):
        return "fresh", ""
    if "recently used" in body:
        return "used", "registration wall"
    if "choose a way to log in" in body:
        m = re.search(r"meta account\s*\n?\s*([^\n]{2,40})", body)
        return "used", (m.group(1).strip() if m else "")
    if "enter the confirmation code" in body or "confirm your account" in body:
        return "used", "code screen"
    if "profiles match" in body or "choose your account" in body:
        return "used", "profile chooser"
    if "find your account" in body:
        return "blocked", "stayed on identify"
    return "unknown", body[:60].replace("\n", " ")


def check(pw, phone: str, headless: bool) -> dict:
    prof = ROOT / "profiles" / f"filt_{re.sub(r'[^0-9]', '', phone)}"
    prof.mkdir(parents=True, exist_ok=True)
    ctx = pw.chromium.launch_persistent_context(
        str(prof), headless=headless, viewport={"width": 1280, "height": 900},
        locale="en-US",
        args=["--disable-blink-features=AutomationControlled", "--no-first-run",
              "--disable-notifications", "--noerrdialogs"],
        ignore_default_args=["--enable-automation"])
    try:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.facebook.com/login/identify/", wait_until="domcontentloaded", timeout=40000)
        page.wait_for_timeout(1500)
        for n in ("Decline optional cookies", "Allow all cookies"):
            b = page.get_by_role("button", name=n)
            if b.count():
                b.first.click(); page.wait_for_timeout(900); break
        page.locator("input").first.fill(phone)
        page.wait_for_timeout(400)
        clicked = False
        b = page.get_by_role("button", name="Continue")
        if b.count():
            try:
                b.first.click(timeout=5000); clicked = True
            except Exception:
                clicked = False
        if not clicked:
            page.evaluate("""() => { const b=[...document.querySelectorAll('button,[role="button"]')]
                .find(e=>/^continue$/i.test((e.innerText||'').trim())); if (b) b.click(); }""")
        page.wait_for_timeout(5000)
        st, note = verdict(page)
        if st == "blocked":                       # retry once: clicks get eaten while the page hydrates
            page.evaluate("""() => { const b=[...document.querySelectorAll('button,[role=\"button\"]')]
                .find(e=>/^continue$/i.test((e.innerText||'').trim())); if (b) b.click(); }""")
            page.wait_for_timeout(5000)
            st, note = verdict(page)
        return {"number": phone, "status": st, "note": note}
    except Exception as e:  # noqa: BLE001
        return {"number": phone, "status": "error", "note": f"{type(e).__name__}: {str(e).splitlines()[0][:80]}"}
    finally:
        try:
            ctx.close()
        except Exception:
            pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--numbers", default="")
    ap.add_argument("--batch", type=int, default=0, help="pull N numbers from the bot first")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--headless", action="store_true")
    a = ap.parse_args()

    nums = [n for n in re.split(r"[,\s]+", a.numbers) if n.strip()]
    if a.batch:
        from tg_numbers import TgNumbers
        tg = TgNumbers(session="all", mode="bulk", count=a.batch, log=log)
        while len(nums) < a.batch:
            try:
                nums.append(tg.get_number()["number"])
            except Exception:
                break
        log(f"pulled {len(nums)} numbers from the bot")

    if not nums:
        log("no numbers")
        return 3

    results: list[dict] = []
    lock = threading.Lock()
    q = list(nums)

    from playwright.sync_api import sync_playwright

    def worker(wid):
        with sync_playwright() as pw:
            while True:
                try:
                    with lock:
                        phone = q.pop(0)
                except IndexError:
                    return
                r = check(pw, phone, a.headless)
                with lock:
                    results.append(r)
                log(f"w{wid} {phone} -> {r['status']} {r['note']}")

    threads = [threading.Thread(target=worker, args=(i + 1,), daemon=True)
               for i in range(max(1, min(a.workers, len(nums))))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    fresh = [r["number"] for r in results if r["status"] == "fresh"]
    used = [r["number"] for r in results if r["status"] == "used"]
    blocked = [r["number"] for r in results if r["status"] == "blocked"]
    log(f"BLOCKED ({len(blocked)}): {' '.join(blocked)}")
    OUT.write_text(json.dumps({"at": time.time(), "results": results,
                               "fresh": fresh, "used": used}, indent=1))
    log(f"FRESH ({len(fresh)}): {' '.join(fresh)}")
    log(f"USED  ({len(used)}): {' '.join(used)}")
    log(f"saved {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
