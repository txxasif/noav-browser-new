"""emu.cookies — web-cookie mint for TG tasks.

The native app keeps its session encrypted (no extractable web cookies, verified
live on-device 2026-10-19). So after the emulator onboarding, mint a real
instagram.com cookie header with a minimal host-browser login using the SAME
creds (login, not signup — the reliable surface). Gates mirror the TG pool:
sessionid present + header >= 100 chars, else ChallengeRequired/EmuError and
the account is set aside, never faked.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

from .adb import ChallengeRequired, EmuError


def _pw():
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        raise EmuError(f"playwright unavailable for cookie mint: {exc}")
    return sync_playwright


def mint_web_cookies(email: str, password: str, username: str,
                     log: Optional[Callable[[str], None]] = None,
                     headless: bool = True, timeout_s: int = 180) -> str:
    """Log in at instagram.com and return the `name=value; ...` header."""
    log = log or (lambda m: print(m, flush=True))
    sync_playwright = _pw()
    header = ""
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=headless,
                                    args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            ctx = browser.new_context(
                user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/120.0.0.0 Safari/537.36"),
                viewport={"width": 1366, "height": 900},
                locale="en-US", timezone_id="America/New_York")
            pg = ctx.new_page()
            log("mint: opening IG login")
            pg.goto("https://www.instagram.com/accounts/login/",
                    timeout=60000, wait_until="domcontentloaded")
            time.sleep(3.0)
            # Cookie banner (EU) — best effort.
            for sel in ("button:has-text('Allow all cookies')",
                        "button:has-text('Only allow essential cookies')"):
                try:
                    if pg.locator(sel).first.is_visible(timeout=4000):
                        pg.locator(sel).first.click(timeout=5000)
                        time.sleep(1.5)
                        break
                except Exception:
                    pass
            try:
                pg.locator('input[name="username"]').fill(email, timeout=20000)
                pg.locator('input[name="password"]').fill(password, timeout=10000)
            except Exception as exc:
                raise EmuError(f"mint: login form not found: {exc}")
            time.sleep(1.0)
            try:
                pg.locator('button[type="submit"]').click(timeout=10000)
            except Exception as exc:
                raise EmuError(f"mint: submit failed: {exc}")
            # Outcome scan (~2 min): home vs challenge vs bad-password.
            end = time.time() + timeout_s
            outcome = "unknown"
            while time.time() < end:
                try:
                    url = pg.url
                    body = (pg.content() or "")[:6000].lower()
                except Exception:
                    time.sleep(3.0)
                    continue
                if '"/static/' in body and ('home' in url or '/accounts/login/' not in url
                                            or 'svg aria-label="home"' in body):
                    outcome = "home"
                    break
                for sig in ("check your email", "enter the code", "confirmation code",
                             "challenge_required", "suspicious login", "verify",
                             "help us confirm", "we noticed an unusual login"):
                    if sig in body or sig.replace(" ", "") in url:
                        outcome = "challenge"
                        break
                if outcome == "challenge":
                    break
                if ("sorry, your password was incorrect" in body
                        or "the username you entered" in body):
                    outcome = "badpass"
                    break
                time.sleep(4.0)
            log(f"mint: outcome={outcome} url={pg.url[:80]}")
            if outcome == "challenge":
                raise ChallengeRequired("mint: IG asked for checkpoint/OTP on host login")
            if outcome != "home":
                raise EmuError(f"mint: no home after login (outcome={outcome})")
            jar = ctx.cookies("https://www.instagram.com")
            ig = [c for c in jar if "instagram.com" in (c.get("domain") or "")]
            names = {c.get("name") for c in ig}
            if "sessionid" not in names:
                raise EmuError(f"mint: no sessionid (have: {sorted(names)})")
            header = "; ".join(f"{c['name']}={c['value']}" for c in ig
                               if c.get("name") and c.get("value") is not None)
            if len(header) < 100:
                raise EmuError("mint: cookie header too short (<100 chars)")
            log(f"mint: {len(ig)} cookies, {len(header)} chars")
        finally:
            try:
                browser.close()
            except Exception:
                pass
    return header
