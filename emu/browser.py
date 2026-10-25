"""emu.browser — in-device browser login + cookie export.

WHY: the IG **app** stores no web cookies (verified: no app_webview, no cookies
table anywhere, AuthHeaderPrefs is AndroidKeyStore-encrypted). Its session is a
mobile token and cannot become a `sessionid` header.

The BROWSER on the same device can: WebView shell keeps a plain SQLite cookie
store at /data/data/org.chromium.webview_shell/app_webview/Default/Cookies,
readable with adb root. Verified live 2026-10-19 (sessionid 78ch, csrftoken,
ds_user_id).

Flow: app onboarding -> browser login with the SAME creds (same device, same
IP) -> export cookies. A "Confirm you're human" screen is reported as
ChallengeRequired (the account is set aside, never faked).
"""
from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import tempfile
import time
from typing import Callable, Optional

from .adb import ChallengeRequired, Device, EmuError
from . import ui as U

WEBVIEW_PKG = "org.chromium.webview_shell"
VIA_PKG = "mark.via.gp"
VIA_ACT = f"{VIA_PKG}/mark.via.Shell"
WEBVIEW_ACT = f"{WEBVIEW_PKG}/.WebViewBrowserActivity"
COOKIE_DB = f"/data/data/{WEBVIEW_PKG}/app_webview/Default/Cookies"

APPROVAL_MARKERS = (
    "check your notifications on another device",
    "waiting for approval",
    "suspicious login attempt",
)

CHALLENGE_MARKERS = (
    "confirm you're human", "confirm youre human", "help us confirm",
    "/accounts/suspended", "account suspended", "we suspended",
    "we restrict", "try again later", "checkpoint", "verify it's you",
    "verify its you", "suspicious activity", "account suspended",
)


def _ensure_root(dev: Device) -> bool:
    code, out, _ = dev.shell("id -u", timeout=10)
    if code == 0 and out.strip() == "0":
        return True
    return dev.ensure_root()


def open_browser(dev: Device) -> None:
    dev.shell(f"am start -n {WEBVIEW_ACT}", timeout=30)
    time.sleep(3)
    ns = U.parse_nodes(U.dump_tree(dev))
    if not any(WEBVIEW_PKG in str(n.get("pkg", "")) for n in ns):
        raise EmuError("WebView browser did not open")


def goto(dev: Device, url: str) -> None:
    """Type into the URL bar (the shell's only input) and load."""
    dev.tap_base(260, 110)
    time.sleep(1.0)
    dev.shell("input keyevent 123", timeout=10)
    time.sleep(0.2)
    for _ in range(60):
        dev.key(67)
    dev.input_text(url)
    time.sleep(0.8)
    dev.tap_base(587, 110)  # Load URL
    time.sleep(10)


def page_text(dev: Device) -> str:
    return U.hay(U.parse_nodes(U.dump_tree(dev)))


def _tap_button(dev: Device, labels, timeout: int = 30) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        n = U.find_text(U.parse_nodes(U.dump_tree(dev)), labels)
        if n:
            dev.tap(int(n["cx"]), int(n["cy"]))
            time.sleep(3)
            return True
        time.sleep(1.5)
    return False


def _type_secret(dev: Device, y: int, value: str) -> None:
    """Type into a web field. Symbols are sent SINGLE-QUOTED: the device shell
    treats '#' and '$' literally inside quotes, but a backslash escape would
    insert a literal backslash (learned the hard way)."""
    dev.tap_base(360, y)
    time.sleep(1.2)
    dev.shell("input keyevent 123", timeout=10)
    time.sleep(0.2)
    for _ in range(80):
        dev.key(67)
    safe = str(value)
    # Split: plain run first, then each symbol alone in single quotes.
    run = ""
    for ch in safe:
        if ch.isalnum() or ch in "._-@+":
            run += ch
            continue
        if run:
            dev.input_text(run)
            time.sleep(0.6)
            run = ""
        if ch == " ":
            dev.shell("input keyevent 62", timeout=10)
        else:
            dev.shell("input text '" + ch.replace("'", "") + "'", timeout=10)
        time.sleep(0.5)
    if run:
        dev.input_text(run)
    time.sleep(1.0)


def detect_challenge(text: str) -> Optional[str]:
    low = (text or "").lower()
    for marker in CHALLENGE_MARKERS:
        if marker in low:
            return marker
    return None


def browser_login(dev: Device, email: str, password: str,
                  log: Optional[Callable[[str], None]] = None,
                  timeout_s: int = 150) -> None:
    """Log in at instagram.com inside the device browser. Raises ChallengeRequired."""
    log = log or (lambda m: print(m, flush=True))
    open_browser(dev)
    goto(dev, "instagram.com/accounts/login/")
    txt = page_text(dev)
    if "log in" not in txt and "username" not in txt:
        raise EmuError(f"login page not reached (text={txt[:120]})")
    log(f"browser: login page ({email[:3]}***)")
    # Web inputs are not in the a11y tree -> fixed field positions (720x1280).
    _type_secret(dev, 540, email)
    _type_secret(dev, 668, password)
    dev.tap_base(360, 330)  # dismiss keyboard on the page, never on a key
    time.sleep(1.2)
    if not _tap_button(dev, ["log in"]):
        raise EmuError("browser: Log in button not found")

    # Outcome scan
    end = time.time() + timeout_s
    while time.time() < end:
        txt = page_text(dev)
        hit = detect_challenge(txt)
        if hit:
            raise ChallengeRequired(f"browser challenge: {hit}")
        if "no instagram profile found" in txt:
            log("browser: join sheet (Meta login OK)")
            return
        if "what's your name" in txt or "create a username" in txt:
            log("browser: join flow reached")
            return
        if "activity" in txt and ("search" in txt or "reels" in txt):
            log("browser: logged in")
            return
        if "sorry, your password" in txt or "password was incorrect" in txt:
            raise EmuError("browser: password rejected")
        time.sleep(4)
    raise EmuError("browser: login outcome unknown (timeout)")


def join_if_needed(dev: Device, display_name: str, username: str,
                   log: Optional[Callable[[str], None]] = None) -> None:
    """Complete the web join sheet (card -> name -> username -> consent)."""
    log = log or (lambda m: print(m, flush=True))
    txt = page_text(dev)
    if "no instagram profile found" in txt:
        # The matched-account card is below the fold.
        dev.swipe_base(360, 900, 360, 550, 400)
        time.sleep(2)
        ns = U.parse_nodes(U.dump_tree(dev))
        node, addr = U.find_email(ns)
        if not node:
            raise EmuError("browser: join card not visible")
        log(f"browser: join card {addr}")
        dev.tap(int(node["cx"]), int(node["cy"]))
        time.sleep(8)
        _tap_button(dev, ["continue"], timeout=10)

    if "what's your name" in page_text(dev):
        _type_secret(dev, 460, display_name)
        dev.tap_base(360, 330); time.sleep(1)
        _tap_button(dev, ["next"])

    if "create a username" in page_text(dev):
        _type_secret(dev, 514, username.replace(" ", ""))
        dev.tap_base(360, 330); time.sleep(1)
        _tap_button(dev, ["next"])

    txt = page_text(dev)
    if "finish creating your instagram profile" in txt:
        _tap_button(dev, ["allow and create"], timeout=20)
    if "agree to instagram" in page_text(dev):
        _tap_button(dev, ["i agree"], timeout=20)
    time.sleep(5)


def goto_intent(dev: Device, url: str, pkg: str = WEBVIEW_PKG, activity: Optional[str] = None) -> None:
    """Load a URL straight through the activity intent — no URL-bar typing."""
    act = activity or f"{pkg}/.WebViewBrowserActivity"
    dev.shell(f'am start -n {act} -a android.intent.action.VIEW -d "{url}"', timeout=30)
    time.sleep(6)


def approve_in_app(dev: Device, log=None) -> bool:
    """Approve a browser login from the IG app ('This was me trying to log in').

    IG sends the approval prompt to the ALREADY-LOGGED-IN app session, so the
    browser login only completes after this hop. Returns True when tapped.
    """
    log = log or (lambda m: print(m, flush=True))
    dev.shell("am start -W -n com.instagram.android/.activity.MainTabActivity", timeout=60)
    time.sleep(5)
    ns = U.parse_nodes(U.dump_tree(dev))
    txt = U.hay(ns)
    if "this was me" not in txt and "suspicious" not in txt:
        log("approve: no prompt in the app")
        return False
    n = U.find_text(ns, ["this was me", "was me trying"])
    if not n:
        return False
    dev.tap(int(n["cx"]), int(n["cy"]))
    log("approve: tapped 'This was me trying to log in'")
    time.sleep(4)
    return True


def _fill_web_field(dev: Device, idx: int, value: str) -> bool:
    """Fill a WEB input by a11y node index (Via/WebView expose EditTexts)."""
    for _ in range(3):
        ns = U.parse_nodes(U.dump_tree(dev))
        eds = sorted([n for n in ns if n["edit"]], key=lambda n: int(n["cy"]))
        if idx >= len(eds):
            time.sleep(0.5)
            continue
        e = eds[idx]
        dev.tap(int(e["cx"]), int(e["cy"]))
        time.sleep(0.8)
        dev.shell("input keyevent 123", timeout=10)
        dev.shell("input keyevent " + " ".join(["67"] * 30), timeout=20)
        dev.input_text(value)
        time.sleep(0.6)
        ns2 = U.parse_nodes(U.dump_tree(dev))
        eds2 = sorted([n for n in ns2 if n["edit"]], key=lambda n: int(n["cy"]))
        if idx < len(eds2):
            got = str(eds2[idx]["text"])
            if eds2[idx].get("password") or got:
                return True
    return False


def login_and_export(dev: Device, email: str, password: str,
                     pkg: str = WEBVIEW_PKG, activity: Optional[str] = None,
                     log=None) -> str:
    """Full fast path: open -> login -> (approve in app) -> cookies.

    Measured target: ~25-40 s per account on a warm device.
    """
    log = log or (lambda m: print(m, flush=True))
    goto_intent(dev, "https://www.instagram.com/accounts/login/", pkg, activity)
    if not _fill_web_field(dev, 0, email):
        raise EmuError("browser: email field did not accept input")
    if not _fill_web_field(dev, 1, password):
        raise EmuError("browser: password field did not accept input")
    log("browser: fields filled")
    # hide the IME, then press the real button node
    dev.shell("input keyevent 4", timeout=10)
    time.sleep(1.0)
    ns = U.parse_nodes(U.dump_tree(dev))
    btn = next((n for n in ns if n["click"]
                and (str(n["text"]) + " " + str(n["desc"])).strip().lower() == "log in"), None)
    if btn:
        dev.tap(int(btn["cx"]), int(btn["cy"]))
    else:
        raise EmuError("browser: Log in button not found")
    log("browser: submitted")

    end = time.time() + 90
    approved = False
    while time.time() < end:
        time.sleep(3)
        txt = U.hay(U.parse_nodes(U.dump_tree(dev)))
        hit = detect_challenge(txt)
        if hit and not approved:
            log(f"browser: {hit} — approving from the IG app")
            if approve_in_app(dev, log=log):
                approved = True
                # back to the browser and refresh so the approval is picked up
                dev.shell(f"am start -n {activity or WEBVIEW_PKG + '/.WebViewBrowserActivity'}", timeout=30)
                time.sleep(3)
                if pkg == WEBVIEW_PKG:
                    dev.tap(852, 102) or dev.shell("input keyevent 4", timeout=10)
                time.sleep(5)
                continue
        if not hit and ("search" in txt or "reels" in txt or "home" in txt):
            log("browser: logged in")
            break
        if "sorry, your password" in txt or "password was incorrect" in txt:
            raise EmuError("browser: password rejected")
    return export_cookies(dev, log=log)


def export_cookies(dev: Device, log: Optional[Callable[[str], None]] = None,
                   require_sessionid: bool = True) -> str:
    """Pull the WebView cookie DB and build a `name=value; ...` header."""
    log = log or (lambda m: print(m, flush=True))
    if not _ensure_root(dev):
        raise EmuError("adb root required to read the browser cookie store")
    tmp = os.path.join(tempfile.gettempdir(), "ig_wv_cookies.db")
    code, _, err = dev.run("pull", COOKIE_DB, tmp, timeout=60)
    if code != 0 or not os.path.exists(tmp):
        raise EmuError(f"cookie DB pull failed: {err[:120]}")
    try:
        con = sqlite3.connect(f"file:{tmp}?mode=ro", uri=True)
        rows = con.execute(
            "SELECT name, value FROM cookies WHERE host_key LIKE '%instagram.com' "
            "AND name != '' AND value IS NOT NULL").fetchall()
        con.close()
    except Exception as exc:  # noqa: BLE001
        raise EmuError(f"cookie DB unreadable: {exc}")
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    if not rows:
        raise EmuError("no instagram cookies in the browser store")
    header = "; ".join(f"{n}={v}" for n, v in rows)
    names = {n for n, _ in rows}
    if require_sessionid and "sessionid" not in names:
        raise EmuError(f"no sessionid in browser cookies (have: {sorted(names)})")
    if len(header) < 100:
        raise EmuError("cookie header too short (<100 chars)")
    log(f"browser: {len(rows)} IG cookies, {len(header)} chars, sessionid={'sessionid' in names}")
    return header


def clear_cookies(dev: Device) -> None:
    """Wipe the browser cookie store so the next account starts clean."""
    dev.shell(f"am force-stop {WEBVIEW_PKG}", timeout=20)
    dev.shell(f"rm -rf /data/data/{WEBVIEW_PKG}/app_webview", timeout=30)
    dev.shell(f"pm clear {WEBVIEW_PKG}", timeout=30)
