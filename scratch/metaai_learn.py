#!/usr/bin/env python3
"""metaai_learn.py — headed login learner for meta.ai (Meta AI web) with cookie capture.

Live-learned flow:
  1. https://www.meta.ai/      -> "Welcome to Meta AI" modal -> Continue
  2. header "Log in"           -> Meta accounts auth (auth.meta.com / accounts center)
  3. email + password          -> optional emailed OTP (private getcode inbox API)
  4. cookies saved (storage_state + header) once the app shell is authenticated

Outputs: screens/learn_meta_ai/<tag>/*.png, cookies/metaai_<tag>.json|.txt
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


def log(m: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} [metaai] {m}", flush=True)


def body(page, n: int = 400) -> str:
    try:
        return " | ".join(x.strip() for x in page.inner_text("body")[:n].split("\n") if x.strip())
    except Exception:
        return ""


def inventory(page) -> None:
    """Print every visible button / link / input so the surface is known exactly."""
    try:
        items = page.evaluate("""() => {
          const out = [];
          for (const el of document.querySelectorAll('button,a[role=link],a,input,[role=button]')) {
            const r = el.getBoundingClientRect();
            if (r.width < 5 || r.height < 5) continue;
            const t = (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 50);
            if (!t) continue;
            out.push(`${el.tagName.toLowerCase()}${el.type ? '[' + el.type + ']' : ''}: ${t}`);
          }
          return out.slice(0, 40);
        }""")
        for x in items:
            log(f"  ctl {x}")
    except Exception as exc:
        log(f"inventory failed: {exc}")


def inbox_code(url: str, timeout: int = 180) -> str | None:
    end, last = time.time() + timeout, ""
    while time.time() < end:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                d = json.loads(r.read().decode("utf-8", "replace"))
        except Exception as exc:
            d, last = {}, f"err {exc}"
        if d.get("code"):
            log(f"inbox code={d['code']} subject={d.get('message')!r}")
            return str(d["code"])
        if d.get("status") and d.get("status") != last:
            log(f"inbox status={d.get('status')} total={d.get('total')}")
            last = d.get("status")
        time.sleep(4)
    log("inbox: timeout, no code")
    return None


class P:
    def __init__(self, page, shots):
        self.page, self.shots, self.n = page, shots, 0

    def shot(self, tag):
        self.n += 1
        try:
            self.page.screenshot(path=os.path.join(self.shots, f"{self.n:02d}_{tag}.png"))
        except Exception:
            pass
        log(f"STEP {self.n:02d} {tag} url={self.page.url[:120]}")
        t = body(self.page, 300)
        if t:
            log(f"     text: {t[:220]}")
        inventory(self.page)

    def click(self, labels, roles=("button", "link")) -> bool:
        for lab in labels:
            for role in roles:
                try:
                    el = self.page.get_by_role(role, name=lab, exact=False).first
                    if el.is_visible(timeout=2500):
                        el.click()
                        log(f"click {role} {lab!r} -> {self.page.url[:100]}")
                        return True
                except Exception:
                    continue
        return False

    def fill(self, sels, value) -> bool:
        for sel in sels:
            try:
                loc = self.page.locator(sel).first
                if loc.is_visible(timeout=1500):
                    loc.click()
                    loc.fill("")
                    loc.type(value, delay=55)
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
    ap.add_argument("--hold", type=int, default=10)
    a = ap.parse_args()

    prof = os.path.join(ROOT, "profiles", f"metaai_{a.tag}")
    shots = os.path.join(ROOT, "screens", "learn_meta_ai", a.tag)
    os.makedirs(prof, exist_ok=True)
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
        page.on("framenavigated", lambda f: log(f"NAV -> {f.url[:140]}") if f == page.main_frame else None)
        r = P(page, shots)

        page.goto("https://www.meta.ai/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
        r.shot("landing")

        # 1) welcome gate
        if r.click(["Continue", "I agree", "Accept"]):
            page.wait_for_timeout(3500)
            r.shot("after_welcome")

        # 2) login surface
        if r.click(["Log in", "Sign in", "Log In"]):
            page.wait_for_timeout(6000)
            r.shot("after_login_click")
            if not page.url.startswith("https://www.meta.ai/"):
                page.wait_for_load_state("domcontentloaded", timeout=30000)
                page.wait_for_timeout(3000)
                r.shot("auth_surface")

        # 3) credential rounds
        email_sels = ['input[name="email"]', 'input[type="email"]', 'input[name="identifier"]',
                      'input[autocomplete="username"]', 'input[id="email"]']
        pass_sels = ['input[name="pass"]', 'input[name="password"]', 'input[type="password"]']
        for i in range(3):
            filled_e = r.fill(email_sels, a.email)
            filled_p = r.fill(pass_sels, a.password)
            if filled_e or filled_p:
                r.shot(f"cred_filled_{i}")
                r.click(["Log in", "Continue", "Next", "Submit", "Log In", "Accedi"])
                page.wait_for_timeout(7000)
                r.shot(f"after_submit_{i}")
            else:
                log("no credential inputs on this surface")
                break
            if "meta.ai/" in page.url and "login" not in page.url and "auth" not in page.url:
                log("back on meta.ai — auth may be complete")
                break

        # 4) OTP
        for i in range(3):
            txt = body(page, 2500).lower()
            if not (any(k in txt for k in ("code we sent", "enter the code", "confirmation code", "6-digit",
                                          "8-digit", "check your email", "we sent", "security code"))
                    or any(k in page.url for k in ("two_step", "checkpoint", "recover"))):
                break
            r.shot(f"otp_prompt_{i}")
            if not a.inbox:
                break
            code = inbox_code(a.inbox, 150)
            if not code:
                break
            if r.fill(['input[name="approvals_code"]', 'input[autocomplete="one-time-code"]',
                       'input[inputmode="numeric"]', 'input[type="text"]'], code):
                r.shot(f"otp_typed_{i}")
                r.click(["Continue", "Next", "Submit", "Confirm", "Done"])
                page.wait_for_timeout(8000)
                r.shot(f"otp_done_{i}")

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
        r.shot("final")
        log(f"FINAL {page.url}")
        page.wait_for_timeout(a.hold * 1000)
        ctx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
