#!/usr/bin/env python3
"""metaai_login.py — meta.ai login through the auth.meta.com email surface (headed).

Learned surface (2026-11-14):
  meta.ai -> button "Log in"
  -> https://auth.meta.com/?...&source_app_id=1522763855472543&redirect_uri=...auth.meta.ai/ecto
     cookie banner: "Decline optional cookies" / "Allow all cookies"
     three auth doors (divs, not buttons): "Continue with Facebook" |
       "Continue with Instagram" | "Use mobile number or email"
  -> email door -> email + password form -> optional emailed OTP
  -> OIDC callback https://www.meta.ai/oidc/callback -> authenticated app shell

Usage:
  .venv/bin/python scratch/metaai_login.py --email X --password Y --inbox URL --tag acc1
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
    print(f"{time.strftime('%H:%M:%S')} [login] {m}", flush=True)


def body(page, n: int = 400) -> str:
    try:
        return " | ".join(x.strip() for x in page.inner_text("body")[:n].split("\n") if x.strip())
    except Exception:
        return ""


def inventory(page) -> None:
    try:
        for x in page.evaluate("""() => {
          const out = [];
          for (const el of document.querySelectorAll('button,a,input,[role=button],[role=switch]')) {
            const r = el.getBoundingClientRect();
            if (r.width < 5 || r.height < 5) continue;
            const t = (el.innerText || el.value || el.getAttribute('aria-label') || el.name || '').trim().slice(0, 40);
            if (!t) continue;
            out.push(`${el.tagName.toLowerCase()}${el.type ? '[' + el.type + ']' : ''}${el.name ? '{' + el.name + '}' : ''}: ${t}`);
          }
          return out.slice(0, 30);
        }"""):
            log(f"   ctl {x}")
    except Exception:
        pass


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
            log(f"inbox CODE={d['code']} subject={d.get('message')!r} from={(d.get('messages') or [{}])[0].get('from')!r}")
            return str(d["code"])
        if d.get("status") != last:
            log(f"inbox status={d.get('status')} total={d.get('total')}")
            last = d.get("status")
        time.sleep(4)
    log("inbox: no code")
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
        log(f"STEP {self.n:02d} {tag} url={self.page.url[:110]}")
        t = body(self.page, 260)
        if t:
            log(f"     {t[:200]}")

    def click_text(self, label: str, timeout: int = 6000) -> bool:
        """Click any element (div/botton/link) whose inner text equals/contains the label."""
        try:
            loc = self.page.get_by_text(label, exact=False).first
            if loc.is_visible(timeout=timeout):
                loc.click()
                log(f"click text {label!r}")
                return True
        except Exception as exc:
            log(f"click text {label!r} failed: {type(exc).__name__}")
        return False

    def click_role(self, name: str, role="button", timeout: int = 5000) -> bool:
        try:
            el = self.page.get_by_role(role, name=name, exact=False).first
            if el.is_visible(timeout=timeout):
                el.click()
                log(f"click {role} {name!r}")
                return True
        except Exception:
            pass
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
        page.on("framenavigated", lambda f: log(f"NAV -> {f.url[:130]}") if f == page.main_frame else None)
        r = P(page, shots)

        # carry an auth.meta.com/oidc entry straight in — that IS the login surface
        page.goto("https://www.meta.ai/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(4500)
        r.shot("landing")
        r.click_role("Continue")          # welcome gate if present
        page.wait_for_timeout(2000)
        r.click_role("Log in", "button")
        page.wait_for_timeout(6000)
        r.shot("auth_surface")
        inventory(page)

        # cookie banner first (it overlays the auth doors)
        if r.click_text("Allow all cookies") or r.click_text("Decline optional cookies"):
            page.wait_for_timeout(2500)
            r.shot("cookies_answered")
            inventory(page)

        # the email/password door
        if r.click_text("Use mobile number or email"):
            page.wait_for_timeout(5000)
            r.shot("email_door")
            inventory(page)
        else:
            log("email door not found — trying Continue with Facebook")
            r.click_text("Continue with Facebook")
            page.wait_for_timeout(6000)
            r.shot("facebook_door")

        email_sels = ['input[name="email"]', 'input[type="email"]', 'input[name="identifier"]',
                      'input[autocomplete="username"]', 'input[id="email"]', 'input[type="text"]']
        pass_sels = ['input[name="pass"]', 'input[name="password"]', 'input[type="password"]']

        r.fill(email_sels, a.email)
        r.shot("email_filled")
        r.click_role("Continue") or r.click_text("Continue") or r.click_text("Next")
        page.wait_for_timeout(5000)
        r.shot("after_email")
        inventory(page)

        if r.fill(pass_sels, a.password):
            r.shot("password_filled")
            r.click_role("Log in") or r.click_text("Log in") or r.click_role("Continue") or r.click_text("Continue")
            page.wait_for_timeout(9000)
            r.shot("after_password")
            inventory(page)
        else:
            log("no password input — password step may be absent or already authenticated")

        # OTP checkpoint
        for i in range(3):
            txt = body(page, 2600).lower()
            needs = any(k in txt for k in ("code we sent", "enter the code", "confirmation code", "6-digit",
                                           "8-digit", "check your email", "security code", "we sent",
                                           "enter your code")) or \
                    any(k in page.url for k in ("two_step", "checkpoint", "recover", "login/identify"))
            if not needs:
                break
            log("OTP checkpoint")
            r.shot(f"otp_prompt_{i}")
            if not a.inbox:
                break
            code = inbox_code(a.inbox, 150)
            if not code:
                break
            if r.fill(['input[name="approvals_code"]', 'input[autocomplete="one-time-code"]',
                       'input[inputmode="numeric"]', 'input[name="email_code"]'], code):
                r.shot(f"otp_typed_{i}")
                r.click_role("Continue") or r.click_text("Continue") or r.click_role("Next") or r.click_text("Next")
                page.wait_for_timeout(9000)
                r.shot(f"otp_done_{i}")
                inventory(page)

        # back on meta.ai?
        if "meta.ai/oidc/callback" in page.url or page.url.rstrip("/") == "https://www.meta.ai":
            page.wait_for_timeout(4000)
            r.shot("app_shell")

        cookies = ctx.cookies()
        with open(os.path.join(ROOT, "cookies", f"metaai_{a.tag}.json"), "w") as fh:
            json.dump({"cookies": cookies, "origins": []}, fh, indent=1)
        keep = ("c_user", "xs", "datr", "sb", "fr", "presence", "dpr", "wd", "locale", "m_pixel_ratio")
        with open(os.path.join(ROOT, "cookies", f"metaai_{a.tag}.txt"), "w") as fh:
            fh.write("; ".join(f"{c['name']}={c['value']}" for c in cookies if c["name"] in keep) + "\n")
        log(f"cookies: {len(cookies)} -> cookies/metaai_{a.tag}.json")
        for c in cookies:
            if c["name"] in ("c_user", "xs", "datr", "sb", "sessionid"):
                log(f"  {c['name']}={c['value'][:34]}… dom={c['domain']}")
        log(f"FINAL {page.url[:160]}")
        log(f"FINAL text: {body(page, 300)}")
        r.shot("final")
        page.wait_for_timeout(a.hold * 1000)
        ctx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
