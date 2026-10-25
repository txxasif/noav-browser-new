"""emu.via_login — instagram.com login in the emulator's own browser (Via) -> cookie header.

Learned live 2026-10-25 (ig2, ru-RU, US proxy): the logged-out app's account can log in on the web
from the SAME device after an emailed 6-digit code (Facebook "Проверьте свою почту"). Via's page is
not in the a11y tree, so the form is driven by screen FRACTIONS; success is read from Via's
Chromium cookie jar (root): sessionid appears ~5-10 s after the page confirms the login.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

VIA = "mark.via.gp"
LOGIN_URL = "https://www.instagram.com/accounts/login/"
USER_Y, PASS_Y, BTN_Y, CODE_Y, CODE_BTN_Y = 0.391, 0.474, 0.552, 0.4775, 0.617   # fractions of screen height
ACCEPT_Y = 0.8625                                                   # Via welcome 'Принять'
KEEP = ("datr", "ig_did", "sessionid", "ds_user_id", "rur")


def _jar(creator) -> dict:
    from emu.igv2_ar import VIA_COOKIE_DB
    try:
        return creator._read_jar(VIA_COOKIE_DB)
    except Exception:
        return {}


def _field_has_text(creator, w: int, h: int) -> bool:
    """Dark glyphs in the code field = the digits are really there (the grey placeholder is lighter).

    The page re-renders for a few seconds after it appears and wipes anything typed meanwhile."""
    try:
        g = creator._capture_gray()
        gh, gw = g.shape[:2]
        reg = g[int(gh * 0.455):int(gh * 0.505), int(gw * 0.06):int(gw * 0.6)]
        return int((reg < 100).sum()) > 60
    except Exception:
        return True


def tap_blue_button(creator, min_width: float = 0.55) -> bool:
    """Tap the page's big blue primary button (Войти / Продолжить / Log in ...) found in a screenshot.

    Layout-proof and language-proof: fractions shift when the keyboard opens and styled <div>
    buttons ignore synthetic clicks, but a real tap at the blue pill's centre always works."""
    import cv2
    import numpy as np
    import subprocess
    png = subprocess.run(["adb", "-s", creator.serial, "exec-out", "screencap", "-p"],
                         capture_output=True, timeout=30).stdout
    img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return False
    h, w = img.shape[:2]
    b, g, r = cv2.split(img)
    mask = ((r < 60) & (g > 70) & (g < 150) & (b > 190)).astype("uint8") * 255   # IG blue ~ (0,100,224)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    for c in cnts:
        x, y, cw, ch = cv2.boundingRect(c)
        fill = float(mask[y:y + ch, x:x + cw].mean()) / 255.0          # solid pill, not an outlined button
        if cw >= w * min_width and ch >= h * 0.025 and fill >= 0.55 and (best is None or cw * ch > best[2] * best[3]):
            best = (x, y, cw, ch)
    if not best:
        return False
    creator.log(f"blue button at {best[0] + best[2] // 2},{best[1] + best[3] // 2} (size {best[2]}x{best[3]}, screen {w}x{h})")
    creator.tap(best[0] + best[2] // 2, best[1] + best[3] // 2, 0.5)
    return True


def _kb_open(creator) -> bool:
    return "mInputShown=true" in creator.sh("shell", "dumpsys input_method | grep -m1 mInputShown")


def _header(jar: dict) -> str:
    return "; ".join(f"{k}={jar[k]}" for k in KEEP if jar.get(k))


def _open(creator, w: int, h: int, log) -> None:
    creator.sh("shell", f"am force-stop {VIA}; pm clear {VIA}")
    creator.sh("shell", f'am start -a android.intent.action.VIEW -d "{LOGIN_URL}" {VIA}')
    time.sleep(3)
    creator.tap(w // 2, int(h * ACCEPT_Y), 2.0)                     # first-run terms
    creator.sh("shell", f'am start -a android.intent.action.VIEW -d "{LOGIN_URL}" {VIA}')
    end = time.time() + 45                                          # csrftoken = page really loaded
    while time.time() < end:
        if _jar(creator).get("csrftoken"):
            return
        time.sleep(2.0)
    log("via: login page slow to load")


def login_and_export(creator, username: str, password: str, timeout_s: int = 180,
                     login_code_fetcher: Optional[Callable[[], str]] = None,
                     approve: Optional[Callable[[], bool]] = None) -> str:
    """Returns the cookie header (datr; ig_did; sessionid; ds_user_id; rur) or '' on failure."""
    log = creator.log
    w, h = creator._screen()
    _open(creator, w, h, log)
    time.sleep(1.5)
    # The page scrolls when the keyboard opens, so fractions for the 2nd field/button are wrong
    # (both values once landed in the username box). Tab + Enter do not depend on layout.
    creator.tap(w // 2, int(h * USER_Y), 1.0)
    creator.type_text(username)
    time.sleep(0.4)
    creator.key("61")                                               # TAB -> password
    time.sleep(0.4)
    creator.type_text(password)
    time.sleep(0.4)
    creator.key("66")                                               # ENTER submits the form
    log("via: credentials submitted")
    t_submit = time.time()
    end, tried, last_try, last_approve = time.time() + timeout_s, [], 0.0, 0.0
    resend = (0.30, 0.549)                                          # "Получить новый код" link
    while time.time() < end:
        time.sleep(3.0)
        jar = _jar(creator)
        if jar.get("sessionid"):
            log(f"via: sessionid in jar ({len(_header(jar))} chars)")
            return _header(jar)
        if approve and time.time() - t_submit > 30 and time.time() - last_approve > 25:
            last_approve = time.time()
            if approve():                                           # app prompt confirmed -> back to the browser
                log("via: login approved in the app")
                creator.sh("shell", f"am start -n {VIA}/mark.via.Shell")
                time.sleep(4.0)
                continue
        if login_code_fetcher and time.time() - last_try > 25 and len(tried) < 4:
            code = login_code_fetcher()
            if code and code in tried:                              # same code failed: ask for a fresh one
                creator.tap(int(w * resend[0]), int(h * resend[1]), 1.0)
                log("via: code already tried — requested a new one")
                last_try = time.time() - 12
                tried.append("")
                continue
            if code:
                wait = 22 - (time.time() - t_submit)                # let the code page finish rendering
                if wait > 0:
                    time.sleep(wait)
                for _ in range(3):
                    creator.tap(w // 2, int(h * CODE_Y), 0.8)
                    creator.key("123")
                    creator.key("67", n=8)                          # clear a previous attempt
                    creator.type_text(code)
                    time.sleep(0.8)
                    if _field_has_text(creator, w, h):
                        break
                    log("via: code field still empty — retyping")
                    time.sleep(3.0)
                if _kb_open(creator):                               # Enter submits only while the keyboard is up
                    creator.key("66")
                    time.sleep(2.0)
                if not _kb_open(creator):                           # keyboard gone: the page's own button
                    creator.tap(w // 2, int(h * CODE_BTN_Y), 0.5)
                time.sleep(2.0)
                creator.snap("via_code_entered")
                tried.append(code)
                last_try = time.time()
                log(f"via: emailed code entered ({len(tried)})")
    return ""
