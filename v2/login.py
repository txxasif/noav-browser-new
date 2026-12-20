"""v2 login engine — phone + TOTP, driven screen-by-screen, headed by default.

It is a *state machine*, not a script with hardcoded clicks: every iteration
snapshots the live screen (url / title / visible text / inputs / buttons) into
``logs/v2/<tag>_<ts>/timeline.jsonl`` and then classifies it, so an unknown
screen is REPORTED (and left on screen for the operator) instead of blindly
clicked. That is how the flow gets learned once and replayed forever.

Screens handled (learned live 2026-11-14 on auth.meta.com OIDC for meta.ai):

  meta.ai landing            -> button "Log in"
  auth.meta.com entry        -> "Use mobile number or email address"
                                | "Continue with Facebook" | "Continue with Instagram"
  identifier                 -> input[autocomplete=username] + "Continue"
  password                   -> input[type=password] + "Log in"  (needs --password)
  2FA / TOTP                 -> "authentication app" + 6-digit input  (auto from key)
  save-login / passkey       -> "Not now" / "Save" / "Continue"
  consent / OIDC redirect    -> "Continue" / "Allow"

    python -m v2.login --phone 14158498877 --totp X2YLR6IA23HH4Y2E --hold
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from typing import Any, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from v2.browser import V2Browser, click_text, fill_react, first_visible, log  # noqa: E402

META_AI_LOGIN_CLICK = ["Log in", "Log In"]
ENTRY_PHONE = ["Use mobile number or email address", "Use mobile number or email"]
ENTRY_IG = ["Continue with Instagram"]
ENTRY_FB = ["Continue with Facebook"]
CONTINUE_BTNS = ["Continue", "Next", "Log in", "Log In", "Submit"]
DISMISS_BTNS = ["Not now", "Not Now", "Only allow essential cookies", "Allow all cookies",
                "Accept all", "Decline optional cookies", "Got it"]

TOTP_HINTS = ("authentication app", "authentication application", "two-factor",
              "6-digit", "6 digit", "code from your", "enter the code",
              "security code", "login code")
PASSWORD_HINTS = ("password", "log in with your facebook", "enter your password")

PROBE_JS = """
() => {
  const vis = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const inputs = [...document.querySelectorAll('input,textarea')].filter(vis).map(el => ({
     type: el.type || '', name: el.name || '', id: el.id || '',
     autocomplete: el.getAttribute('autocomplete') || '',
     placeholder: (el.placeholder || '').slice(0, 50),
     aria: (el.getAttribute('aria-label') || '').slice(0, 50),
     maxlength: el.maxLength, inputmode: el.getAttribute('inputmode') || '' }));
  const buttons = [...document.querySelectorAll('button,[role="button"],a')].filter(vis)
     .map(el => ((el.innerText || el.getAttribute('aria-label') || '').trim()
                 .replace(/\\s+/g, ' ').slice(0, 50)))
     .filter(Boolean).slice(0, 30);
  return {url: location.href, title: document.title, inputs, buttons,
          text: (document.body && document.body.innerText || '').slice(0, 3000)};
}
"""


def totp_now(secret: str) -> str:
    import pyotp
    clean = re.sub(r"[^A-Z2-7]", "", (secret or "").upper())
    if len(clean) % 8:
        clean = clean.ljust(len(clean) + (8 - len(clean) % 8), "=")
    return pyotp.TOTP(clean).now()


class V2Login:
    def __init__(self, br: V2Browser, *, phone: str, totp: Optional[str] = None,
                 password: Optional[str] = None, site: str = "meta.ai",
                 otp_cb: Optional[Any] = None, max_steps: int = 40) -> None:
        self.br = br
        self.phone = phone.strip()
        self.totp_secret = (totp or "").strip()
        self.password = (password or "").strip()
        self.site = site
        self.otp_cb = otp_cb
        self.max_steps = max_steps
        self.timeline: list[dict] = []
        self.used_codes: set[str] = set()
        self.done = False
        self.needs: list[str] = []

    # -- evidence ----------------------------------------------------------
    def snap(self, page, step: int) -> dict:
        probe: dict[str, Any] = {}
        for attempt in range(3):
            try:
                probe = page.evaluate(PROBE_JS)
                break
            except Exception as exc:  # navigation races — retry, never crash the run
                if "Execution context" in str(exc) or "navigation" in str(exc).lower():
                    page.wait_for_timeout(700)
                    continue
                probe = {"error": str(exc)}
                break
        rec = {"t": round(time.time(), 2), "step": step, **probe}
        self.timeline.append(rec)
        path = os.path.join(self.br.ev, "timeline.jsonl")
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
        except Exception:
            pass
        return rec

    # -- classification ----------------------------------------------------
    @staticmethod
    def _visible(loc) -> bool:
        try:
            return loc.count() > 0 and loc.is_visible()
        except Exception:
            return False

    def find_input(self, page, *, types=("text", "tel", "email", "number"),
                   autocomplete: Optional[str] = None, maxlength: Optional[int] = None):
        sel_auto = [f'input[autocomplete="{autocomplete}"]'] if autocomplete else []
        cands = sel_auto + [f'input[type="{t}"]' for t in types] + ["input:not([type=hidden]):not([type=password])"]
        for sel in cands:
            try:
                for i in range(page.locator(sel).count()):
                    loc = page.locator(sel).nth(i)
                    if not self._visible(loc):
                        continue
                    if loc.is_disabled():
                        continue
                    if maxlength is not None:
                        ml = loc.get_attribute("maxlength")
                        if ml and int(ml) != int(maxlength):
                            continue
                    return loc
            except Exception:
                continue
        return None

    def text_of(self, rec: dict) -> str:
        return ((rec.get("text") or "") + " " + " ".join(rec.get("buttons") or [])).lower()

    def login(self) -> bool:
        page = self.br.page or self.br.start()
        page.goto(f"https://www.meta.ai/", wait_until="domcontentloaded", timeout=90_000)
        page.wait_for_timeout(5000)

        for step in range(1, self.max_steps + 1):
            rec = self.snap(page, step)
            url = (rec.get("url") or "").lower()
            txt = self.text_of(rec)
            inputs = rec.get("inputs") or []
            log(f"[{step}] {rec.get('url', '')[:90]}")
            log(f"     text: {(rec.get('text') or '')[:180].replace(chr(10), ' | ')}")

            if self._is_logged_in(page, rec):
                self.done = True
                log("✅ logged in — session established")
                self._export_cookies(page)
                self.br.dump(page, f"step{step}_logged_in")
                return True

            # 0. On meta.ai landing page, click "Log in" before touching any input
            # (otherwise find_input matches the "Ask Meta AI" chat box).
            if "meta.ai" in url and "auth.meta" not in url:
                hit = click_text(page, META_AI_LOGIN_CLICK, timeout_ms=3_000)
                if hit:
                    log(f"     entry -> {hit}")
                    page.wait_for_timeout(5_000)
                    continue

            # 1. Save-login / consent modal (can sit over a disabled TOTP input)
            if "save your login info" in txt:
                hit = click_text(page, ["Not now", "Not Now", "Save"], timeout_ms=4_000)
                if hit:
                    log(f"     save-login modal -> {hit}")
                    page.wait_for_timeout(4_000)
                    continue

            # 2. SMS OTP screen offering "Enter password instead" -> switch to password
            if self.password and ("enter password instead" in txt or "check your sms" in txt):
                hit = click_text(page, ["Enter password instead", "Use password instead"], timeout_ms=4_000)
                if hit:
                    log(f"     switched from SMS -> {hit}")
                    page.wait_for_timeout(4_000)
                    continue

            # 3. TOTP challenge — highest priority once past SMS: it is time-boxed.
            pw = next((i for i in inputs if i.get("type") == "password"), None)
            code_input = next((i for i in inputs
                               if i.get("inputmode") in ("numeric", "tel")
                               or (i.get("maxlength") or 0) in (6, 8)
                               or i.get("autocomplete") in ("one-time-code", "tel")), None)
            has_totp_hint = any(h in txt for h in TOTP_HINTS)
            if self.totp_secret and not pw and (code_input or has_totp_hint):
                if self._submit_totp(page, rec):
                    continue

            # 3. Password screen
            if pw:
                if self.password and url:
                    if self._submit_password(page):
                        continue
                self.needs.append("password")
                log("⛔ password screen — no password supplied (--password). "
                    "Browser stays open for manual entry.")
                self.br.dump(page, f"step{step}_password_required")
                return False

            # 3. Identifier (phone / email) screen
            idf = self.find_input(page, autocomplete="username")
            if idf is None and any(w in txt for w in ("mobile number", "email address", "phone number")):
                idf = self.find_input(page)
            if idf is not None and not self._is_otp_box(idf):
                try:
                    fill_react(idf, self.phone)
                    log(f"     filled identifier = {self.phone}")
                    page.wait_for_timeout(600)
                    hit = click_text(page, CONTINUE_BTNS, timeout_ms=8_000)
                    log(f"     submit identifier -> {hit or 'no continue button'}")
                    page.wait_for_timeout(4_500)
                    continue
                except Exception as exc:
                    log(f"     identifier step failed: {exc}")

            # 4. Entry chooser (Facebook / Instagram / phone)
            hit = click_text(page, ENTRY_PHONE, timeout_ms=3_000)
            if hit:
                log(f"     entry -> {hit}")
                page.wait_for_timeout(3_500)
                continue
            hit = click_text(page, META_AI_LOGIN_CLICK, timeout_ms=3_000)
            if hit:
                log(f"     entry -> {hit}")
                page.wait_for_timeout(5_000)
                continue

            # 5. Consent / save-login / interstitial
            hit = click_text(page, DISMISS_BTNS + CONTINUE_BTNS, timeout_ms=2_500)
            if hit:
                log(f"     dismissed -> {hit}")
                page.wait_for_timeout(2_500)
                continue

            log("⏸ unknown screen — left open for inspection")
            self.br.dump(page, f"step{step}_unknown")
            self.needs.append("manual")
            return False

        log("step budget exhausted")
        return False

    # -- actions -----------------------------------------------------------
    def _is_otp_box(self, loc) -> bool:
        try:
            ml = loc.get_attribute("maxlength")
            mode = loc.get_attribute("inputmode") or ""
            ac = loc.get_attribute("autocomplete") or ""
            return (ml and int(ml) in (6, 8)) or mode in ("numeric",) or ac == "one-time-code"
        except Exception:
            return False

    def _submit_password(self, page) -> bool:
        pw_loc = self.find_input(page, types=("password",))
        if pw_loc is None:
            log("     password input locator not found")
            return False
        try:
            fill_react(pw_loc, self.password)
            page.wait_for_timeout(500)
            hit = click_text(page, ["Log in", "Log In", "Continue", "Next"], timeout_ms=8_000)
            log(f"     submitted password -> {hit or 'no button'}")
            page.wait_for_timeout(6_000)
            return True
        except Exception as exc:
            log(f"     password submit failed: {exc}")
            return False

    def _submit_totp(self, page, rec: dict) -> bool:
        code_input = self.find_input(page, autocomplete="one-time-code")
        if code_input is None:
            code_input = self.find_input(page, types=("text", "tel", "number"))
        if code_input is None:
            return False
        # A code is valid for 30s; never submit the same one twice.
        for _ in range(3):
            try:
                code = totp_now(self.totp_secret)
            except Exception as exc:
                log(f"     TOTP generation failed: {exc}")
                self.needs.append("totp")
                return False
            if code not in self.used_codes:
                break
            page.wait_for_timeout(2000)
        try:
            fill_react(code_input, code)
            log(f"     filled TOTP = {code}")
            self.used_codes.add(code)
            page.wait_for_timeout(400)
            hit = click_text(page, ["Continue", "Next", "Submit", "Verify", "Log in", "Confirm"],
                             timeout_ms=8_000)
            log(f"     submitted TOTP -> {hit or 'no button'}")
            page.wait_for_timeout(6_000)
            return True
        except Exception as exc:
            log(f"     TOTP submit failed: {exc}")
            return False

    def _export_cookies(self, page) -> None:
        try:
            all_cookies = page.context.cookies(["https://www.meta.ai", "https://auth.meta.com"])
            if not all_cookies:
                all_cookies = page.context.cookies()
            cookies_dir = os.path.join(ROOT, "cookies")
            os.makedirs(cookies_dir, exist_ok=True)
            tag = re.sub(r"[^0-9A-Za-z._-]+", "", self.phone) or "account"
            header = "; ".join(f"{c['name']}={c['value']}" for c in all_cookies if c.get("name"))
            with open(os.path.join(cookies_dir, f"metav2_{tag}.header"), "w", encoding="utf-8") as fh:
                fh.write(header)
            with open(os.path.join(cookies_dir, f"metav2_{tag}.json"), "w", encoding="utf-8") as fh:
                json.dump(all_cookies, fh, indent=2)
            log(f"     exported {len(all_cookies)} cookies -> cookies/metav2_{tag}.header")
        except Exception as exc:
            log(f"     cookie export failed: {exc}")

    def _is_logged_in(self, page, rec: dict) -> bool:
        url = (rec.get("url") or "").lower()
        if "auth.meta" in url:
            return False
        if "meta.ai" not in url:
            return False
        txt = self.text_of(rec)
        if "log in or create an account" in txt:
            return False
        # The landing page also shows a composer + "Ask Meta AI" copy, so the
        # only reliable tell is the *absence* of the header "Log in" action
        # together with a real composer input.
        buttons = [b.lower().strip() for b in (rec.get("buttons") or [])]
        if any(b in ("log in", "log in / sign up", "sign up") for b in buttons):
            return False
        if "/oidc/callback" in url:
            return True
        if any(marker in txt for marker in ("what can i do for you?", "new chat", "pinned\nhistory")):
            return True
        inputs = rec.get("inputs") or []
        composer = any((i.get("aria") or "").lower().startswith("ask meta ai")
                       or "anything" in (i.get("placeholder") or "").lower() for i in inputs)
        return bool(composer)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phone", required=True)
    ap.add_argument("--totp", default="", help="base32 authenticator secret")
    ap.add_argument("--password", default=os.environ.get("V2_PASSWORD", ""))
    ap.add_argument("--profile", default="")
    ap.add_argument("--hold", action="store_true", help="keep the window open after the flow")
    ap.add_argument("--hold-seconds", type=int, default=0)
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--steps", type=int, default=40)
    args = ap.parse_args()

    profile = args.profile or f"v2_{re.sub(r'[^0-9]+', '', args.phone) or 'account'}"
    with V2Browser(profile, headless=args.headless) as br:
        page = br.start()
        eng = V2Login(br, phone=args.phone, totp=args.totp, password=args.password,
                      max_steps=args.steps)
        ok = False
        try:
            ok = eng.login()
        except Exception as exc:
            log(f"flow error: {type(exc).__name__}: {exc}")
            try:
                br.dump(page, "flow_error")
            except Exception:
                pass
        print("\n=== steps ===")
        for rec in eng.timeline:
            title = re.sub(r"\s+", " ", (rec.get("text") or "")).strip()[:110]
            print(f"{rec['step']:>2}. {rec.get('url', '')[:70]}\n    {title}")
        print(f"\nresult: {'LOGGED IN' if ok else 'incomplete'}"
              + (f" | needs: {', '.join(sorted(set(eng.needs)))}" if eng.needs else ""))
        print(f"evidence: {os.path.relpath(br.ev, ROOT)}")
        if args.hold or args.hold_seconds:
            if args.hold_seconds:
                log(f"window stays open {args.hold_seconds}s")
                time.sleep(args.hold_seconds)
            else:
                br.hold_open()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
