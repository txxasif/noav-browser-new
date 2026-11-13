"""Meta Horizon onboarding (horizon.meta.com), driven in the SAME session as the fresh Meta account.

Learned flow (cookies already present, no password step):
  horizon.meta.com "Log in" -> quest.meta.com profile_setup/nux:
    "Create your Meta Horizon profile"  -> Next
    "What do you want to be called?"    -> name + @username -> Next
    "How social do you want to be?"     -> Private -> Review
    "Review your settings"              -> Accept and continue
    "Thanks for completing setup!"      -> Finish
    "Choose starter avatar"             -> pick one -> Done   (Done stays disabled until a pick)
    "Updating your avatar"              -> Next
  -> back on horizon.meta.com (Worlds / Events / People nav) = connected.
"""
from __future__ import annotations

import random
import re
import time
from typing import Callable, Dict

HORIZON_URL = "https://horizon.meta.com/?locale=en_US"


def _username(name: str) -> str:
    base = re.sub(r"[^a-z0-9.]", "", (name or "").strip().lower().replace(" ", ".")) or "user"
    return f"{base[:20]}{random.randint(1000, 9999)}"


def _live_page(ctx, fallback):
    pages = [p for p in ctx.pages if (p.url or "") not in ("", "about:blank")]
    return pages[-1] if pages else fallback


def _snapshot(pg) -> str:
    try:
        return (pg.url or "") + "|" + (pg.inner_text("body") or "")[:300]
    except Exception:
        return ""


def _wait_change(pg, before: str, timeout: float = 7.0) -> None:
    """Return as soon as the screen (url or text) differs from `before` — no fixed sleeps."""
    end = time.time() + timeout
    while time.time() < end:
        if _snapshot(pg) != before:
            return
        pg.wait_for_timeout(120)


def _enabled(btn) -> bool:
    try:
        return btn.get_attribute("aria-disabled") != "true" and btn.is_enabled()
    except Exception:
        return False


def _click_login(page) -> None:
    try:
        page.get_by_text("Log in", exact=True).first.click(timeout=6000)
    except Exception:
        # animated header can keep the span "unstable": click the link itself, forced, then via JS
        try:
            page.get_by_role("link", name="Log in").first.click(timeout=6000, force=True)
        except Exception:
            page.evaluate("""() => { for (const a of document.querySelectorAll('a'))
                if ((a.innerText || '').trim() === 'Log in') { a.click(); return; } }""")


def _step(ctx, page, name: str, username: str, log: Callable[[str], None]) -> bool:
    """One pass over whatever screen is showing. True once back on horizon.meta.com logged in.
    Uses locators only (the page re-renders between steps, element handles go stale)."""
    pg = _live_page(ctx, page)
    url = pg.url or ""
    body = pg.inner_text("body") or ""
    if "quest.meta.com" not in url and "horizon.meta.com" in url and "Log in" not in body[:40] \
            and any(w in body for w in ("Worlds", "Events", "People")):
        return True
    act = None
    if "What do you want to be called" in body:
        inputs = pg.locator("input:visible")
        if inputs.count() >= 2:
            for i, val in enumerate((name or "Alex Smith", username)):
                inputs.nth(i).click()
                pg.keyboard.press("Control+A")
                pg.keyboard.type(val, delay=12)
            for _ in range(30):                   # username availability check: leave as soon as it says valid
                if "valid" in (pg.inner_text("body") or "").lower():
                    break
                pg.wait_for_timeout(120)
            act = "Next"
    elif "How social do you want to be" in body:
        pg.get_by_text("Private", exact=True).first.click()
        pg.wait_for_timeout(150)
        act = "Review"
    elif "Choose starter avatar" in body:
        done = pg.get_by_role("button", name="Done").first
        tiles = pg.locator('[role="button"]:visible, button:visible')
        cand = [tiles.nth(i) for i in range(tiles.count()) if not (tiles.nth(i).inner_text() or "").strip()]
        random.shuffle(cand)
        for t in cand[:8]:                        # first tile that enables Done wins
            try:
                t.scroll_into_view_if_needed(timeout=1500)
                t.click(timeout=1500, force=True)
            except Exception:
                continue
            for _ in range(8):
                if _enabled(done):
                    break
                pg.wait_for_timeout(120)
            if _enabled(done):
                break
        act = "Done"
    elif "Create your Meta Horizon profile" in body or "Updating your avatar" in body:
        act = "Next"
    elif "Review your settings" in body:
        act = "Accept and continue"
    elif "Thanks for completing setup" in body:
        act = "Finish"
    if not act:
        pg.wait_for_timeout(250)
        return False
    before = _snapshot(pg)
    pg.get_by_role("button", name=act).first.click(timeout=3000)
    log(f"[🌌] Horizon: {act}")
    _wait_change(pg, before)
    return False


def connect_horizon(page, name: str, log: Callable[[str], None] = print, timeout: int = 150) -> Dict[str, str]:
    """Never raises. Returns {"status": "connected"|"failed", "username": ..., "note": ...}."""
    username = _username(name)
    info: Dict[str, str] = {"status": "failed", "username": username}
    try:
        ctx = page.context
        page.goto(HORIZON_URL, wait_until="domcontentloaded", timeout=60000)
        before = _snapshot(page)
        _click_login(page)
        _wait_change(page, before, timeout=10)
        end = time.time() + timeout
        steps = [0]
        _log = lambda m: (steps.__setitem__(0, steps[0] + 1), log(m))  # noqa: E731
        while time.time() < end:
            try:
                if _step(ctx, page, name, username, _log):
                    info["status"] = "connected"
                    if not steps[0]:                  # Log in landed straight on Horizon: it was already set up
                        info["username"] = ""
                        info["note"] = "already onboarded"
                    return info
            except Exception as exc:  # noqa: BLE001  stale DOM mid re-render: retry the screen
                log(f"[🌌] Horizon retry: {str(exc)[:70]}")
                page.wait_for_timeout(300)
        info["note"] = "onboarding did not finish in time"
    except Exception as exc:  # noqa: BLE001
        info["note"] = str(exc)[:160]
    return info
