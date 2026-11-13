#!/usr/bin/env python3
"""igv4.py — IG Creator v4: WEB signup (AZ-bot number -> instagram.com -> cookies).

Sibling of run_igv3.py (v3 = emulator/Meta list). v4 needs NO Meta account and NO
emulator: it buys an Italy IG number from @aznumber87_bot, signs up on
instagram.com with a real headed Chromium (engine UA/viewport parity: 393x852 @3x,
Android 14 SM-S928B), walks the whole onboarding, and banks the live session as a
cookie header (HttpOnly `sessionid` included).

Flow (learned live 2026-11-09, every screen verified):

  1. instagram.com                      -> "sign up"
  2. /accounts/signup/phone             -> input[type=tel] = +39…, "Next"
  3. code screen                        -> OTP from the bot DM ("Copy OTP: …")
                                           retry ladder: 10 s wait -> "I didn't get the code"
                                           -> SMS resend x3 (10 s each) -> next number
  4. "Create a password"                -> password, "Next"
  5. "What's your birthday?"            -> MM/DD/YYYY (web has NO error dance), "Next"
  6. "What's your name?"                -> full name, "Next"
  7. "Create a username"                -> suggestion pre-typed, "Next"
  8. "Agree to Instagram's terms…"      -> "I agree"   **DIV[role=button] -> real mouse click**
  9. /accounts/registered/ onboarding, all four panels are live at once:
       Connect to Facebook        [Skip]
       Add a profile photo        [Next][Skip]
       Get the Instagram app      [Open Instagram][Skip]
       Save your login info       [Save][Not now]
     -> click Skip/Not now until the feed appears (home = success)
 10. cookies: ctx.storage_state() -> cookies table + `name=value` header
     (page JS document.cookie is NOT enough: sessionid is HttpOnly)

Why every click is a real mouse click: IG's web is `wbloks` — the buttons are
DIV[role=button], and neither Playwright's .click() nor a synthetic
dispatchEvent chain reaches their handler. `page.mouse.click(cx, cy)` does.

CLI
  python igv4.py --creators 1                 # one account, headed, cookies banked
  python igv4.py --creators 2 --headed        # two slots (parallel profiles)
  python igv4.py --creators 1 --numbers +3933…  # use pasted numbers instead of buying
  python igv4.py --creators 1 --headless      # server mode (IG may challenge)

Outputs
  cookies/igv4_<handle>.json     full storage_state (cookies + local/session storage)
  cookies/igv4_<handle>.header   `name=value; …` header (TG cookie tasks consume this)
  data/accounts.json / .csv      one banked row (platform Meta+Instagram, status Created)
  data/igv4_runs.json            per-run record (number, handle, verdict, timings)
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
import traceback
from pathlib import Path
from typing import Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

UA = ("Mozilla/5.0 (Linux; Android 14; SM-S928B) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0.0.0 Mobile Safari/537.36")
CHROME_CANDIDATES = [
    ROOT / "engine" / "ms-playwright" / "chromium-1234" / "chrome-linux64" / "chrome",
    ROOT / "_internal" / "ms-playwright" / "chromium-1234" / "chrome-linux64" / "chrome",
    Path("/usr/bin/google-chrome"),
    Path("/opt/google/chrome/chrome"),
]
COOKIE_DIR = ROOT / "cookies"
RUNS_FILE = ROOT / "data" / "igv4_runs.json"
PASSWORD_CHARS = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
FIRST_NAMES = ["Luca", "Marco", "Matteo", "Alessio", "Davide", "Simone", "Federico", "Andrea"]
LAST_NAMES = ["Bianchi", "Rossi", "Ferrari", "Esposito", "Romano", "Colombo", "Ricci", "Marino"]

# OTP ladder: 10 s first wait -> 1 resend ("I didn't get the code") -> 10 s more -> stop
OTP_FIRST_WAIT = 10     # first silent window
OTP_RESENDS = 1         # single "I didn't get the code" -> "Resend confirmation code"
OTP_TOTAL_WAIT = 20     # hard cap (10 s + 10 s)
OTP_MAX_NUMBERS = int(os.environ.get("OTP_MAX_NUMBERS", "2"))   # dead numbers per slot
                           # (R&D: the 3rd attempt almost never converts — it only
                           #  costs ~2.4 MB measured / ~6.5 MB billed)

import threading  # noqa: E402  (used by the number-broker singleton below)
_ZX: Dict[str, object] = {}
_ZX_LOCK = threading.Lock()
_NUM_LOCK = threading.Lock()

# ---------------------------------------------------------------- proton rotate (IT <-> FR)
VPN_STREAK = 0            # dead numbers in a row across ALL slots (system-wide tunnel)
VPN_LOCK = threading.Lock()
VPN_ROTATE_AFTER = 3      # dead numbers in a row before a swap is queued
VPN_RATIO_MIN = 0.30      # OTP/numbers ratio below this (after VPN_RATIO_SAMPLE) -> swap
VPN_RATIO_SAMPLE = 6      # minimum numbers before the ratio is trusted
VPN_WALL_SWAP = True      # a human-verification wall always swaps the exit immediately
VPN_STAT = {"tried": 0, "otp": 0, "wall": 0}   # counters for the CURRENT server
VPN_STAT_LOCK = threading.Lock()
_STOP = {"flag": False}
_LIVE = []          # live creators: Stop closes their browsers so the threads exit at once


def _install_stop_handlers() -> None:
    """Stop is SIGTERM/SIGINT from /api/igv4/stop — the run itself never decides to end."""
    import signal as _sig

    def _h(signum, frame):  # noqa: ARG001
        _STOP["flag"] = True
        print(f"\n[stop] signal {signum} — closing the browsers so the run ends now", flush=True)
        for c in list(_LIVE):
            try:
                c.close()
            except Exception:
                pass
        # a slot thread can still be parked inside a closed Playwright call; don't make the operator
        # wait for that — hard-exit once the browsers are down (the panel only needs the exit code)
        def _watchdog():
            time.sleep(8)
            print("[stop] forcing exit (browsers are down)", flush=True)
            import os as _os
            _os._exit(0)
        import threading as _threading
        _threading.Thread(target=_watchdog, daemon=True).start()

    for sig in (_sig.SIGTERM, _sig.SIGINT):
        try:
            _sig.signal(sig, _h)
        except Exception:
            pass


def vpn_reset_stats() -> None:
    with VPN_STAT_LOCK:
        VPN_STAT.update({"tried": 0, "otp": 0, "wall": 0})


def vpn_ratio() -> tuple:
    with VPN_STAT_LOCK:
        t, o = VPN_STAT["tried"], VPN_STAT["otp"]
    return (o / t if t else 1.0), t, o


def vpn_note_number(tried: bool = False, otp: bool = False) -> None:
    with VPN_STAT_LOCK:
        if tried:
            VPN_STAT["tried"] += 1
        if otp:
            VPN_STAT["otp"] += 1


def vpn_note_wall(kind: str, log=print) -> None:
    """Human-verification wall (captcha / "confirm it's you" / checkpoint): swap at once."""
    global VPN_STREAK
    with VPN_STAT_LOCK:
        VPN_STAT["wall"] += 1
    with VPN_LOCK:
        VPN_STREAK = 0
    if not VPN_WALL_SWAP:
        return
    try:
        from core import vpn_rotate
        if vpn_rotate.enabled():
            vpn_rotate.request_swap(f"human-verification wall ({kind})", log=log)
            log(f"[vpn] wall detected ({kind}) — swap queued immediately")
            vpn_reset_stats()
    except Exception as e:  # noqa: BLE001
        log(f"[vpn] wall swap failed: {type(e).__name__}")


def vpn_check_ratio(log=print) -> None:
    """The run-level rule: a server that stops delivering is worse than no server at all."""
    r, t, o = vpn_ratio()
    if t < VPN_RATIO_SAMPLE:
        return
    if r >= VPN_RATIO_MIN:
        return
    try:
        from core import vpn_rotate
        if vpn_rotate.enabled():
            vpn_rotate.request_swap(f"OTP ratio {r*100:.0f}% ({o}/{t} numbers)", log=log)
            log(f"[vpn] OTP ratio {r*100:.0f}% ({o}/{t}) below {VPN_RATIO_MIN*100:.0f}% — swap queued")
            vpn_reset_stats()
    except Exception as e:  # noqa: BLE001
        log(f"[vpn] ratio swap failed: {type(e).__name__}")


def vpn_setup(provider: str = "proton", pair: str = "IT,FR", prefer: str = "IT",
              rotate_after: int = 3, log=print) -> bool:
    """Arm the system-wide Proton tunnel, limited to the two countries we buy numbers in.

    Algorithm (same as the Meta engine, `core/vpn_rotate.py`):
      * the tunnel is system-wide, so a swap is QUEUED and performed when no creator is running
        (`enter_cycle` holds new accounts until the swap lands, `finish_cycle` releases the slot);
      * the server is picked by name (`IT#71`, `FR#12`) from Proton's cached serverlist, because
        `connect --country` always returns the same "fastest" exit and would be a no-op;
      * picks are weighted by each server's own history (`proton_rotate_stats.jsonl`), a failing
        server is flagged and skipped for a while, and a swap that cannot connect halts the run
        instead of leaking traffic on the real IP;
      * VPN_COUNTRY narrows the pool to the country of the numbers being bought (Italy for
        aznumber87_bot, France for Otpreciversbot), PROTON_ROTATE_COUNTRIES allows both so a
        dead country can fail over to the other one.
    """
    global VPN_ROTATE_AFTER
    if not provider:
        return False
    os.environ["VPN_PROVIDER"] = "proton"
    os.environ["PROTON_ROTATE"] = "1"
    os.environ["PROTON_ROTATE_COUNTRIES"] = pair
    if prefer:
        os.environ["VPN_COUNTRY"] = prefer
    VPN_ROTATE_AFTER = max(1, int(rotate_after))
    try:
        from core import vpn_rotate
        have = vpn_rotate.pool_countries()
        log(f"vpn pool (proton, pair {pair}): {have} | prefer {prefer or 'any'}")
        if prefer and not have.get(prefer.upper()):
            # preferred country sold out / all flagged → the pair is still legal, so widen instead
            os.environ["VPN_COUNTRY"] = pair
            log(f"vpn: no {prefer} server in the pool — widening the filter to {pair}")
        vpn_rotate.prepare(log=log)
        if not vpn_rotate.ensure_on_pool(log=log):
            log("vpn: NOT on a pool server — numbers would run on the current exit")
        return vpn_rotate.enabled()
    except Exception as e:  # noqa: BLE001
        log(f"vpn setup failed: {type(e).__name__}: {e}")
        return False


def vpn_enter(log=print) -> None:
    try:
        from core import vpn_rotate
        if vpn_rotate.enabled():
            vpn_rotate.enter_cycle(log=log)
    except Exception:
        pass


def vpn_finish(ok: bool, message: str = "", log=print) -> None:
    try:
        from core import vpn_rotate
        if vpn_rotate.enabled():
            vpn_rotate.finish_cycle(ok, message, log=log)
    except Exception:
        pass


def vpn_note_dead_number(reason: str, log=print) -> None:
    """A number produced nothing (no OTP / code rejected) → after N in a row, queue a swap."""
    global VPN_STREAK
    with VPN_LOCK:
        VPN_STREAK += 1
        n = VPN_STREAK
    if n < VPN_ROTATE_AFTER:
        return
    try:
        from core import vpn_rotate
        if vpn_rotate.enabled():
            vpn_rotate.request_swap(f"{n} numbers with no OTP ({reason})", log=log)
            log(f"[vpn] swap queued after {n} dead numbers — new exit IP before the next number")
            with VPN_LOCK:
                VPN_STREAK = 0
    except Exception as e:  # noqa: BLE001
        log(f"[vpn] swap request failed: {type(e).__name__}")


def vpn_note_ok() -> None:
    global VPN_STREAK
    with VPN_LOCK:
        VPN_STREAK = 0


def _chrome() -> str:
    for p in CHROME_CANDIDATES:
        if p.exists():
            return str(p)
    raise RuntimeError("no chromium found (engine/ms-playwright/chromium-1234)")



# ---------------------------------------------------------------------------------------------------
# Device fingerprint parity (engine/eng_antidetect.py sets the same shape for the Meta engine).
# A stock Chromium leaks four things the SM-S928B UA contradicts: navigator.webdriver, the Linux
# platform string, "no chrome object" and a desktop WebGL renderer. IG reads all of them.

# ---- device profiles (Chrome DevTools "device toolbar" parity) ------------------------------
# The engine used to hard-code one Samsung. `--device` now selects the whole surface: UA, client
# hints, platform, cores/memory, touch points, screen box, DPR, WebGL vendor/renderer and the
# locale-sensitive bits. iPhone profiles deliberately send NO sec-ch-ua* headers — Safari has no
# client hints, and shipping them on a Safari UA is one of the loudest tells there is.
DEVICES = {
    "samsung_s24": dict(
        label="Samsung Galaxy S24 Ultra (SM-S928B) · Android 14 · Chrome 128",
        ua=("Mozilla/5.0 (Linux; Android 14; SM-S928B) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Mobile Safari/537.36"),
        platform="Linux armv8l", cores=8, mem=8, touch=5,
        screen=(393, 852), dpr=3.0, ch=True,
        ch_ua='"Not=A?Brand";v="99", "Chromium";v="128", "Google Chrome";v="128"',
        ch_model='"SM-S928B"', ch_platform='"Android"', ch_pv='"14.0.0"',
        gl_vendor="Qualcomm", gl_renderer="Adreno (TM) 750"),
    "pixel_8": dict(
        label="Google Pixel 8 · Android 14 · Chrome 128",
        ua=("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Mobile Safari/537.36"),
        platform="Linux armv8l", cores=8, mem=8, touch=5,
        screen=(412, 915), dpr=2.625, ch=True,
        ch_ua='"Not=A?Brand";v="99", "Chromium";v="128", "Google Chrome";v="128"',
        ch_model='"Pixel 8"', ch_platform='"Android"', ch_pv='"14.0.0"',
        gl_vendor="Qualcomm", gl_renderer="Mali-G715"),
    "iphone_15": dict(
        label="iPhone 15 Pro · iOS 17.5 · Safari 17",
        ua=("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"),
        platform="iPhone", cores=6, mem=None, touch=5,
        screen=(393, 852), dpr=3.0, ch=False,
        ch_ua="", ch_model="", ch_platform='"iOS"', ch_pv='"17.5"',
        gl_vendor="Apple Inc.", gl_renderer="Apple GPU"),
    "samsung_s23": dict(
        label="Samsung Galaxy S23 · Android 13 · Chrome 128",
        ua=("Mozilla/5.0 (Linux; Android 13; SM-S911B) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Mobile Safari/537.36"),
        platform="Linux armv8l", cores=8, mem=8, touch=5,
        screen=(360, 780), dpr=3.0, ch=True,
        ch_ua='"Not=A?Brand";v="99", "Chromium";v="128", "Google Chrome";v="128"',
        ch_model='"SM-S911B"', ch_platform='"Android"', ch_pv='"13.0.0"',
        gl_vendor="Qualcomm", gl_renderer="Adreno (TM) 740"),
    "pixel_7": dict(
        label="Google Pixel 7 · Android 13 · Chrome 128",
        ua=("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Mobile Safari/537.36"),
        platform="Linux armv8l", cores=8, mem=8, touch=5,
        screen=(412, 915), dpr=2.625, ch=True,
        ch_ua='"Not=A?Brand";v="99", "Chromium";v="128", "Google Chrome";v="128"',
        ch_model='"Pixel 7"', ch_platform='"Android"', ch_pv='"13.0.0"',
        gl_vendor="ARM", gl_renderer="Mali-G710"),
    "redmi_note12": dict(
        label="Redmi Note 12 · Android 13 · Chrome 128",
        ua=("Mozilla/5.0 (Linux; Android 13; 22111317G) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Mobile Safari/537.36"),
        platform="Linux armv8l", cores=8, mem=6, touch=5,
        screen=(393, 873), dpr=2.75, ch=True,
        ch_ua='"Not=A?Brand";v="99", "Chromium";v="128", "Google Chrome";v="128"',
        ch_model='"22111317G"', ch_platform='"Android"', ch_pv='"13.0.0"',
        gl_vendor="Qualcomm", gl_renderer="Adreno (TM) 610"),
    "oneplus_11": dict(
        label="OnePlus 11 · Android 13 · Chrome 128",
        ua=("Mozilla/5.0 (Linux; Android 13; PHB110) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Mobile Safari/537.36"),
        platform="Linux armv8l", cores=8, mem=8, touch=5,
        screen=(412, 919), dpr=3.0, ch=True,
        ch_ua='"Not=A?Brand";v="99", "Chromium";v="128", "Google Chrome";v="128"',
        ch_model='"PHB110"', ch_platform='"Android"', ch_pv='"13.0.0"',
        gl_vendor="Qualcomm", gl_renderer="Adreno (TM) 740"),
    "moto_g84": dict(
        label="Moto G84 5G · Android 13 · Chrome 128",
        ua=("Mozilla/5.0 (Linux; Android 13; moto g84 5G) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Mobile Safari/537.36"),
        platform="Linux armv8l", cores=8, mem=4, touch=5,
        screen=(393, 873), dpr=2.625, ch=True,
        ch_ua='"Not=A?Brand";v="99", "Chromium";v="128", "Google Chrome";v="128"',
        ch_model='"moto g84 5G"', ch_platform='"Android"', ch_pv='"13.0.0"',
        gl_vendor="Qualcomm", gl_renderer="Adreno (TM) 620"),
    "iphone_14": dict(
        label="iPhone 14 · iOS 17.5 · Safari 17",
        ua=("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"),
        platform="iPhone", cores=6, mem=None, touch=5,
        screen=(390, 844), dpr=3.0, ch=False,
        ch_ua="", ch_model="", ch_platform='"iOS"', ch_pv='"17.5"',
        gl_vendor="Apple Inc.", gl_renderer="Apple GPU"),
    "iphone_13_mini": dict(
        label="iPhone 13 mini · iOS 17.5 · Safari 17",
        ua=("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"),
        platform="iPhone", cores=6, mem=None, touch=5,
        screen=(375, 812), dpr=3.0, ch=False,
        ch_ua="", ch_model="", ch_platform='"iOS"', ch_pv='"17.5"',
        gl_vendor="Apple Inc.", gl_renderer="Apple GPU"),
    "ipad_air": dict(
        label="iPad Air (5th gen) · iPadOS 17.5 · Safari 17",
        ua=("Mozilla/5.0 (iPad; CPU OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"),
        platform="iPad", cores=8, mem=None, touch=5,
        screen=(820, 1180), dpr=2.0, ch=False,
        ch_ua="", ch_model="", ch_platform='"iOS"', ch_pv='"17.5"',
        gl_vendor="Apple Inc.", gl_renderer="Apple GPU"),
    "iphone_se": dict(
        label="iPhone SE (3rd gen) · iOS 17.5 · Safari 17",
        ua=("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"),
        platform="iPhone", cores=6, mem=None, touch=5,
        screen=(375, 667), dpr=2.0, ch=False,
        ch_ua="", ch_model="", ch_platform='"iOS"', ch_pv='"17.5"',
        gl_vendor="Apple Inc.", gl_renderer="Apple GPU"),
}
DEVICE = "samsung_s24"



def _headers_for(profile: dict) -> dict:
    """Chromium sends client hints; Safari does not. Shipping sec-ch-ua* on an iPhone UA is a tell."""
    h = {"Accept-Language": "en-US,en;q=0.9"}
    if profile.get("ch"):
        h.update({"sec-ch-ua": profile["ch_ua"], "sec-ch-ua-mobile": "?1",
                  "sec-ch-ua-platform": profile["ch_platform"],
                  "sec-ch-ua-platform-version": profile["ch_pv"],
                  "sec-ch-ua-model": profile["ch_model"]})
    return h

_DEV_QUEUE = {"pool": [], "lock": threading.Lock()}
_CHROME_MAJOR = None


def _chrome_major() -> str:
    """Detect the installed Chrome major version so UA and Sec-CH-UA match the real binary."""
    global _CHROME_MAJOR
    if _CHROME_MAJOR is not None:
        return _CHROME_MAJOR
    major = "128"
    try:
        import subprocess
        out = subprocess.check_output([_chrome(), "--version"], text=True, timeout=5)
        m = re.search(r"(\d+)\.\d+\.\d+\.\d+", out or "")
        if m:
            major = m.group(1)
    except Exception:
        pass
    _CHROME_MAJOR = major
    return major


def _sync_profile_chrome(prof: dict) -> dict:
    """Return a copy of `prof` with Chrome/128 synced to the installed Chrome major version."""
    p = dict(prof)
    if p.get("ch"):
        maj = _chrome_major()
        p["ua"] = re.sub(r"Chrome/\d+\.0\.0\.0", f"Chrome/{maj}.0.0.0", p["ua"])
        p["ch_ua"] = re.sub(r'v="128"', f'v="{maj}"', p["ch_ua"])
        p["chrome_major"] = maj
    return p


def device_profile(name: str = "") -> dict:
    """'auto' = a DIFFERENT Android Chrome phone per slot (never Safari/iPad on Chromium)."""
    key = (name or DEVICE or "auto").strip().lower()
    if key not in ("", "auto", "random"):
        return _sync_profile_chrome(DEVICES.get(key) or random.choice(list(DEVICES.values())))
    with _DEV_QUEUE["lock"]:
        if not _DEV_QUEUE["pool"]:
            pool = [v for v in DEVICES.values() if v.get("ch")]
            random.shuffle(pool)
            _DEV_QUEUE["pool"] = pool
        return _sync_profile_chrome(_DEV_QUEUE["pool"].pop())


def spoof_js(profile: dict) -> str:
    """The same overrides as before, but driven by the chosen device profile."""
    w, h = profile["screen"]
    mem = profile.get("mem")
    mem_line = f"def(navigator, 'deviceMemory', {mem});" if mem else ""
    return r"""
(() => {
  const def = (obj, prop, value) => {
    try { Object.defineProperty(obj, prop, { get: () => value, configurable: true }); } catch (e) {}
  };
  def(navigator, 'webdriver', undefined);
  def(navigator, 'platform', '__PLATFORM__');
  def(navigator, 'hardwareConcurrency', __CORES__);
  __MEM__
  def(navigator, 'maxTouchPoints', __TOUCH__);
  def(navigator, 'languages', ['en-US', 'en']);
  def(navigator, 'doNotTrack', null);
  __APPLE__

  if (!window.chrome) { window.chrome = { runtime: {}, loadTimes: () => ({}), csi: () => ({}) }; }
  const patch = (proto) => {
    if (!proto) return;
    const orig = proto.getParameter;
    proto.getParameter = function (p) {
      if (p === 37445) return '__GLV__';
      if (p === 37446) return '__GLR__';
      return orig.apply(this, arguments);
    };
  };
  if (window.WebGLRenderingContext) patch(WebGLRenderingContext.prototype);
  if (window.WebGL2RenderingContext) patch(WebGL2RenderingContext.prototype);
  try {
    for (const [k, v] of [['width', __W__], ['height', __H__], ['availWidth', __W__],
                           ['availHeight', __H__], ['colorDepth', 24]]) {
      Object.defineProperty(screen, k, { get: () => v, configurable: true });
    }
  } catch (e) {}
  const q = navigator.permissions && navigator.permissions.query;
  if (q) {
    navigator.permissions.query = (params) =>
      params && params.name === 'notifications'
        ? Promise.resolve({ state: 'denied', onchange: null })
        : q.call(navigator.permissions, params);
  }
})();
""".replace("__PLATFORM__", profile["platform"]).replace("__CORES__", str(profile["cores"])) \
   .replace("__MEM__", mem_line).replace("__TOUCH__", str(profile["touch"])) \
   .replace("__GLV__", profile["gl_vendor"]).replace("__GLR__", profile["gl_renderer"]) \
   .replace("__W__", str(w)).replace("__H__", str(h)) \
   .replace("__APPLE__", "" if profile.get("ch") else (
        "def(navigator, 'vendor', 'Apple Computer, Inc.');"               # Chromium says Google Inc.
        "try { delete Navigator.prototype.userAgentData; } catch (e) {}"  # Safari has no client hints
        "try { delete Navigator.prototype.deviceMemory; } catch (e) {}"   # ... and no deviceMemory
        "try { Object.defineProperty(navigator, 'userAgentData', { get: () => undefined }); } catch (e) {}"
        "try { Object.defineProperty(navigator, 'deviceMemory', { get: () => undefined }); } catch (e) {}"
   ))

SPOOF_JS = r"""
(() => {
  const def = (obj, prop, value) => {
    try { Object.defineProperty(obj, prop, { get: () => value, configurable: true }); } catch (e) {}
  };
  def(navigator, 'webdriver', undefined);
  def(navigator, 'platform', 'Linux armv8l');
  def(navigator, 'hardwareConcurrency', 8);
  def(navigator, 'deviceMemory', 8);
  def(navigator, 'maxTouchPoints', 5);
  def(navigator, 'languages', ['en-US', 'en']);
  def(navigator, 'doNotTrack', null);
  if (!window.chrome) { window.chrome = { runtime: {}, loadTimes: () => ({}), csi: () => ({}) }; }
  // WebGL: Adreno 750 is what the fingerprint block already claims
  const patch = (proto) => {
    if (!proto) return;
    const orig = proto.getParameter;
    proto.getParameter = function (p) {
      if (p === 37445) return 'Qualcomm';
      if (p === 37446) return 'Adreno (TM) 750';
      return orig.apply(this, arguments);
    };
  };
  if (window.WebGLRenderingContext) patch(WebGLRenderingContext.prototype);
  if (window.WebGL2RenderingContext) patch(WebGL2RenderingContext.prototype);
  try {
    Object.defineProperty(screen, 'width', { get: () => 393, configurable: true });
    Object.defineProperty(screen, 'height', { get: () => 852, configurable: true });
    Object.defineProperty(screen, 'availWidth', { get: () => 393, configurable: true });
    Object.defineProperty(screen, 'availHeight', { get: () => 852, configurable: true });
    Object.defineProperty(screen, 'colorDepth', { get: () => 24, configurable: true });
  } catch (e) {}
  const q = navigator.permissions && navigator.permissions.query;
  if (q) {
    navigator.permissions.query = (params) =>
      params && params.name === 'notifications'
        ? Promise.resolve({ state: 'denied', onchange: null })
        : q.call(navigator.permissions, params);
  }
})();
"""



# ---------------------------------------------------------------------------------------------------
# Supply brake. A dead number pool (e.g. the bot's "Italy A1" stock: 0 codes in 20 numbers while the
# code screen said "we sent it") burns money at full parallel speed. When NOTHING has been delivered
# for SUPPLY_MIN numbers, every slot waits for SUPPLY_COOLDOWN seconds instead of pulling new numbers.
SUPPLY_MIN = 8
SUPPLY_COOLDOWN = 600.0
_SUPPLY = {"tried": 0, "otp": 0, "until": 0.0, "lock": threading.Lock()}


def supply_note(tried: bool = False, otp: bool = False) -> None:
    with _SUPPLY["lock"]:
        if tried:
            _SUPPLY["tried"] += 1
        if otp:
            _SUPPLY["otp"] += 1
            _SUPPLY["tried"] = 0                        # a delivery resets the window
            _SUPPLY["otp"] = 0


def supply_wait(log=print) -> None:
    """Block here while the pool is dry (called before asking for a new number)."""
    with _SUPPLY["lock"]:
        tried, otp, until = _SUPPLY["tried"], _SUPPLY["otp"], _SUPPLY["until"]
        if tried >= SUPPLY_MIN and otp == 0 and until <= time.time():
            _SUPPLY["until"] = until = time.time() + SUPPLY_COOLDOWN
            _SUPPLY["tried"] = 0
            log(f"[supply] 0 OTP in {tried} numbers — numbers are not delivering; "
                f"cooling down {int(SUPPLY_COOLDOWN // 60)} min instead of burning more")
    while True:
        with _SUPPLY["lock"]:
            left = _SUPPLY["until"] - time.time()
        if left <= 0:
            return
        time.sleep(min(5.0, left))


# ---------------------------------------------------------------------------------------------------
# Signup proxy (IG sees the proxy IP for number -> OTP -> ... -> "I agree"; the moment the account
# exists we drop the proxy and finish onboarding on the tunnel). Playwright cannot re-route a live
# context, so "disconnect" = close the context and relaunch the SAME profile dir without a proxy —
# the profile keeps the sessionid, which is exactly how the resume path already works.
PROXY_SIGNUP = None          # legacy alias kept for the log lines
PROXY_CHOSEN = None          # {"server","username","password","label","id"} — picked once per run,
                             # NEVER cleared: every slot/browser that signs up must use it
PROXY_REQUIRED = False
PROXY_STORE = "data/igv2_proxies.json"



# Playwright only exposes RESPONSE bodies. The provider bills both directions plus TLS/proxy
# overhead — measured on the trustsource line: 81.07 MB of response bodies was billed as 221 MB,
# i.e. a factor of ~2.7. Without this the pool under-reports by ~63 % and a "100 MB" plan dies while
# the panel still shows 30-40 MB used (learned the hard way on PROXY_1218227380).
PROXY_BYTE_FACTOR = float(os.environ.get("PROXY_BYTE_FACTOR", "2.7"))



# ---------------------------------------------------------------- local asset cache (R&D)
# Instagram's SPA re-downloaded ~2 MB of versioned JS on EVERY number attempt, and the meter paid
# for all of it. The URLs are immutable (`/rsrc.php/v3/...`, `/static/...`), so one copy on disk is
# enough for the whole slot: the first attempt fetches, the rest are served locally and the plan
# pays nothing for them. PROXY_ASSET_CACHE=0 disables it.
PX_CACHE = Path("data/px_asset_cache")


def _cacheable(url: str, rt: str) -> bool:
    if rt not in ("script", "stylesheet"):
        return False
    u = (url or "").split("?")[0]
    return ("/rsrc.php/" in u) or ("/static/" in u and u.endswith((".js", ".css")))


def _cache_key(url: str) -> str:
    import hashlib
    return hashlib.sha1(url.encode()).hexdigest()



def _cooldown_proxy(seconds: int, reason: str = "", log=print) -> None:
    """Park the proxy that just got throttled so the picker stops picking it for `seconds`."""
    cfg = globals().get("PROXY_CHOSEN") or globals().get("PROXY_SIGNUP")
    if not cfg or not cfg.get("id"):
        return
    try:
        rows = json.loads(Path(PROXY_STORE).read_text())
        for r in rows:
            if r.get("id") == cfg["id"]:
                r["cooldown_until"] = int(time.time()) + max(60, int(seconds))
                r["note"] = ((r.get("note") or "") + f" | cooling {seconds}s: {reason}")[-300:]
                Path(PROXY_STORE).write_text(json.dumps(rows, indent=2))
                log(f"[proxy] {cfg['id']} cooled for {seconds}s ({reason})")
                break
    except Exception:
        pass

def proxy_account_bytes(cfg: dict, nbytes: int, log=print) -> None:
    """Add the measured proxy traffic to the store, calibrated to what the provider bills.

    `stats.bytes` is the BILLED estimate (measured × PROXY_BYTE_FACTOR), so the panel and the
    picker's budget guard speak the same units as the vendor dashboard. `stats.measured_bytes`
    keeps the raw Playwright figure for diagnostics.
    """
    if not cfg or not nbytes:
        return
    try:
        import json as _json
        try:
            _f = float(cfg.get("byte_factor") or PROXY_BYTE_FACTOR)
        except Exception:
            _f = PROXY_BYTE_FACTOR
        billed = int(nbytes * _f)
        f = Path(PROXY_STORE)
        rows = _json.loads(f.read_text())
        for r in rows:
            if r.get("id") == cfg.get("id"):
                st = r.setdefault("stats", {})
                st["bytes"] = int(st.get("bytes", 0)) + billed
                st["measured_bytes"] = int(st.get("measured_bytes", 0)) + int(nbytes)
                st["tries"] = int(st.get("tries", 0)) + 1
                r["last_used"] = int(time.time())
                break
        f.write_text(_json.dumps(rows, indent=2))
        usage = Path("data/proxy_usage_igv4.json")
        try:
            hist = _json.loads(usage.read_text())
        except Exception:
            hist = []
        hist.append({"ts": int(time.time()), "proxy": cfg.get("label"), "mb": round(nbytes / 1048576, 2)})
        usage.write_text(_json.dumps(hist[-500:], indent=2))
        log(f"[proxy] billed ~{billed / 1048576:.2f} MB this signup "
            f"(measured {nbytes / 1048576:.2f} MB x{_f:g})")
    except Exception as e:  # noqa: BLE001
        log(f"[proxy] byte accounting failed: {type(e).__name__}")


PROXY_COUNTRY = "IT"       # h143 encodes the geo in the username (…-country-US); Italy always
PROXY_UNTIL = "agree"      # when to leave the proxy: 'agree' = right after the I agree click (default)
                           # 'otp' = right after the code is accepted (risky: profile steps then run
                           # without the proxy).
                           # A rotating residential exit changes IP on EVERY request, which breaks
                           # IG's own step requests (username/terms never rendered at 23:54:05).


def _proxy_user_for(user: str, country: str) -> str:
    """Rewrite the sticky username to the wanted country.

    h143's username carries the exit country (`7f1v4p…-country-US`), and the same account can be
    pinned to another country by swapping that token — the password stays valid. Italy is the only
    country we sign up with (the numbers are +39, the tunnel is Italian), so the US token is
    rewritten to -country-IT before the handshake.
    """
    import re as _re
    if not user:
        return user
    c = (country or "IT").upper()
    for token in ("country", "region"):                 # h143 uses -country-XX, trustsource -region-XX
        if _re.search(rf"-{token}-[A-Za-z]{{2}}", user):
            return _re.sub(rf"-{token}-[A-Za-z]{{2}}", f"-{token}-{c}", user, flags=_re.I)
    return f"{user}-country-{c}"



def _proxy_score(r: dict, country: str) -> tuple:
    """Rank a pool row for the SMART auto pick — higher is better.

    Factors, in the order the operator cares about:
      budget left   how many MB the plan still has (a 190/200 proxy is nearly useless)
      yield         banked / tries (a proxy that has produced accounts beats an unproven one)
      cost          billed = measured x byte_factor → a 0.6 factor is ~4x cheaper than 2.7
      freshness     prefer the idle one, so a single line is not hammered into a rate limit
      country fit   the geo token the gateway will be pinned to anyway
      sticky        a -zone- gateway can hold one IP per slot (less IG suspicion)
    """
    st = r.get("stats") or {}
    used = int(st.get("bytes", 0))
    lim = float(r.get("limit_mb") or 0)
    if lim:
        left_mb = max(0.0, lim - used / 1048576)
        budget = min(40.0, 40.0 * left_mb / lim)         # 0..40
    else:
        budget = 22.0                                    # unknown plan → mid score
    tries = int(st.get("tries", 0)) or 0
    banked = int(st.get("banked", 0)) or 0
    yield_ = (banked / tries) if tries else 0.35         # unproven ≠ bad
    yscore = 25.0 * min(1.0, yield_)
    try:
        factor = float(r.get("byte_factor") or PROXY_BYTE_FACTOR)
    except Exception:
        factor = PROXY_BYTE_FACTOR
    cost = 15.0 * min(1.0, 0.6 / max(0.3, factor))       # 0.6 → 15, 2.7 → 3.3
    last = int(r.get("last_used") or 0)
    idle_min = (time.time() - last) / 60.0 if last else 1e6
    fresh = 10.0 * min(1.0, idle_min / 60.0)             # an hour idle = full marks
    user = str(r.get("user") or "")
    fit = 8.0 if re.search(rf"-(country|region)-{country}", user, re.I) else 4.0
    sticky = 6.0 if "-zone-" in user else 0.0
    return (round(budget + yscore + cost + fresh + fit + sticky, 2),
            {"budget": round(budget, 1), "yield": round(yscore, 1), "cost": round(cost, 1),
             "fresh": round(fresh, 1), "fit": fit, "sticky": sticky,
             "left_mb": round(lim - used / 1048576, 1) if lim else None})


def _proxy_candidates(rows: list, country: str, log=print) -> list:
    """Filter what can legally be used right now, then order by score."""
    ok = []
    for r in rows:
        if r.get("status") not in (None, "ok"):
            log(f"[proxy] {r.get('id')} skipped: status={r.get('status')}")
            continue
        if int(r.get("cooldown_until") or 0) > time.time():
            log(f"[proxy] {r.get('id')} skipped: cooling")
            continue
        lim = float(r.get("limit_mb") or 0)
        used = int((r.get("stats") or {}).get("bytes", 0))
        if lim and used >= lim * 1048576 * 0.95:
            log(f"[proxy] {r.get('id')} skipped: no budget left "
                f"({used / 1048576:.0f} of {lim:.0f} MB billed)")
            continue
        score, why = _proxy_score(r, country)
        ok.append((score, r, why))
    ok.sort(key=lambda t: -t[0])
    if ok:
        log("[proxy] auto ranking: " + " · ".join(
            f"{r['id']}={sc}" for sc, r, _ in ok))
    return ok

def proxy_pick(which: str = "auto", log=print, country: str = None) -> dict:
    """Pick a proxy from the igv2 store and PROVE it carries traffic before using it.

    The store marks a proxy 'ok' on a CONNECT handshake only; h143 answers 402 Payment Required
    *after* the handshake when the plan traffic is used up (all 4 were exhausted while still 'ok'),
    so the probe is a real HTTP GET through the proxy.
    """
    import json as _json
    import urllib.request as _url
    try:
        rows = _json.loads(Path(PROXY_STORE).read_text())
    except Exception as e:  # noqa: BLE001
        log(f"[proxy] no store ({type(e).__name__}) — signup leg runs without a proxy")
        return None
    cc_want = (country or PROXY_COUNTRY or "IT").upper()
    if which not in ("auto", "", "1"):
        rows = [r for r in rows if r.get("id") == which] or rows
        chosen = [(0.0, r, {}) for r in rows]
    else:
        chosen = _proxy_candidates(rows, cc_want, log=log)
    for _score, r, _why in chosen:
        srv = f"http://{r['host']}:{r['port']}"
        cc = (country or PROXY_COUNTRY or "IT").upper()
        pu = _proxy_user_for(r.get("user") or "", cc)
        if (os.environ.get("PROXY_STICKY", "1") or "1") != "0" and "-zone-" in pu:
            pu = f"{pu}-session-s{{slot}}"        # per-slot sticky; {slot} is filled in open_browser
        cfg = {"server": srv, "username": pu, "password": r.get("pass"),
               "country": cc, "id": r["id"], "byte_factor": r.get("byte_factor"),
               "label": f"{r['id']} {r['host']}:{r['port']} {cc}"}
        # probe with curl: urllib's ProxyHandler mangles some of these gateways (it returned a
        # non-JSON body while curl gets a clean 200 + geo JSON from the same credential)
        import subprocess as _sp
        try:
            # the username still carries the {slot} template here — send the gateway a real
            # token, otherwise it answers 000/407 and a perfectly good proxy looks dead
            pu_probe = pu.replace("{slot}", "probe")
            out = _sp.run(["curl", "-s", "-m", "25", "-x",
                           f"http://{pu_probe}:{r.get('pass')}@{r['host']}:{r['port']}",
                           "-w", "\n%{http_code}", "http://ip-api.com/json"],
                          capture_output=True, text=True, timeout=40).stdout
            body, _, code = out.rpartition("\n")
            if code.strip() == "200" and "countryCode" in body:
                if which in ("auto", "", "1"):
                    log(f"[proxy] AUTO chose {cfg['label']} (score {_score}) "
                        + " ".join(f"{k}={v}" for k, v in _why.items()))
                log(f"[proxy] {cfg['label']} works → {body[:80]}")
                return cfg
            log(f"[proxy] {cfg['label']} unusable: HTTP {code.strip() or '?'} {body[:70]}")
        except Exception as e:  # noqa: BLE001
            log(f"[proxy] {cfg['label']} unusable: {type(e).__name__}")
    log("[proxy] no usable proxy in the store — the signup leg runs WITHOUT a proxy")
    return None



# ---------------------------------------------------------------------------------------------------
# Single-run guard. Two igv4 processes = two Telethon clients on the same .session sqlite file ->
# `OperationalError: database is locked` -> "TgNumbers: no authorized TG session", and the loser's
# pages die with TargetClosedError when it is reaped. One run at a time, enforced by a pid lock.
RUN_LOCK = "data/igv4.lock"


def acquire_run_lock(force: bool = False, log=print) -> bool:
    import os as _os
    p = Path(RUN_LOCK)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        try:
            pid = int((p.read_text() or "0").strip() or 0)
        except Exception:
            pid = 0
        alive = False
        if pid:
            try:
                _os.kill(pid, 0)
                alive = True
            except Exception:
                alive = False
        if alive and not force:
            log(f"[lock] another igv4 run is active (pid {pid}) — stop it first, or pass --force")
            return False
        if alive and force:
            log(f"[lock] killing the previous run (pid {pid})")
            try:
                _os.kill(pid, 15)
                time.sleep(3)
                _os.kill(pid, 9)
            except Exception:
                pass
        try:
            p.unlink()
        except Exception:
            pass
    p.write_text(str(_os.getpid()))
    import atexit
    atexit.register(lambda: p.exists() and p.read_text().strip() == str(_os.getpid()) and p.unlink())
    return True


class IgV4Error(RuntimeError):
    """Any v4 failure that must abort the account (never fake a success)."""


class NoOtp(IgV4Error):
    pass


class WallRequired(IgV4Error):
    """A human-verification wall appeared (captcha / selfie / identity). Always swaps the exit."""
    def __init__(self, marker: str):
        super().__init__(f"human-verification wall: {marker}")
class Suspended(IgV4Error):
    """IG created the account and immediately restricted it (`/accounts/suspended/`).

    Nothing client-side can undo that: the number was burned, the IP is the cause. The slot
    stops, the account is never banked, and the caller swaps the exit IP before the next number.
    """


class IgV4Creator:
    """One web signup slot: own profile dir, own browser context, own number."""

    def __init__(self, slot: int = 0, log: Optional[Callable[[str], None]] = None,
                 headless: bool = False, numbers: Optional[List[str]] = None,
                 tg_session: str = "tg_1", password: str = "", name: str = "",
                 bot: str = "az", service: str = "", country: str = ""):
        self.slot = slot
        _base = log or (lambda m: print(m, flush=True))
        self.log = lambda m: _base(f"[{time.strftime('%H:%M:%S')}] {m}")
        self.headless = headless
        self.numbers = [re.sub(r"\D", "", n) for n in (numbers or []) if n]
        self.tg_session = tg_session
        self.bot = bot
        self.service = service
        self.country = country
        self.password = password or self._mk_password()
        self.name = name or f"{FIRST_NAMES[slot % len(FIRST_NAMES)]} {LAST_NAMES[slot % len(LAST_NAMES)]}"
        self.profile = ROOT / "profiles" / f"igv4_slot{slot}_{time.time_ns()}"
        self.number = ""
        self.handle = ""
        self.ds_user_id = ""
        self.cookies: Dict[str, str] = {}
        self.header = ""
        self._zx = None
        self._released = True          # nothing handed out yet
        self._pw = None
        self._browser = None
        self._ctx = None

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _mk_password() -> str:
        import random
        body = "".join(random.choice(PASSWORD_CHARS) for _ in range(9))
        return f"{body}#{random.randint(10, 99)}"

    def _body(self) -> str:
        try:
            return self._page.locator("body").inner_text()
        except Exception:
            return ""

    def _wait(self, needle: str, timeout: float = 25) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if needle.lower() in self._body().lower():
                return True
            self._page.wait_for_timeout(600)
        return False

    def _tap(self, *labels: str, exact: bool = True, wait: float = 1.2) -> Optional[str]:
        """Real mouse click on the FIRST matching wbloks button."""
        for lb in labels:
            box = self._page.evaluate("""([t, ex]) => {
                const els = [...document.querySelectorAll('div[role=button],button,[role=button],a')];
                const match = (el) => {
                    const s = (el.innerText || '').trim();
                    if (!s) return false;
                    return ex ? s === t : s.toLowerCase().includes(t.toLowerCase());
                };
                const inView = (r) => r.x >= 0 && r.y >= 0 && r.width > 1 && r.height > 1
                    && r.x + r.width <= window.innerWidth + 1
                    && r.y + r.height <= window.innerHeight + 1;
                // pass 1: already on screen (the /accounts/registered carousel needs this —
                // off-screen slides sit at x<0 and must never be clicked)
                for (const el of els) {
                    if (!match(el)) continue;
                    const r = el.getBoundingClientRect();
                    if (!inView(r)) continue;
                    return {x: r.x + r.width / 2, y: r.y + r.height / 2};
                }
                // pass 2: long pages (/consent/) scroll an inner container — bring it into view
                for (const el of els) {
                    if (!match(el)) continue;
                    const r0 = el.getBoundingClientRect();
                    if (r0.width < 2 || r0.height < 2) continue;
                    if (r0.x < 0) continue;                    // off-screen carousel slide: skip
                    el.scrollIntoView({block: 'center'});
                    const r = el.getBoundingClientRect();
                    if (!inView(r)) continue;
                    return {x: r.x + r.width / 2, y: r.y + r.height / 2};
                }
                return null;
            }""", [lb, exact])
            if box:
                self._page.mouse.click(box["x"], box["y"])
                self._page.wait_for_timeout(int(wait * 1000))
                return lb
        return None

    def _set(self, value: str, idx: int = 0) -> Optional[str]:
        """React prototype setter — .fill() is ignored by these inputs."""
        return self._page.evaluate("""([v, i]) => {
            const els = [...document.querySelectorAll('input')].filter(e => e.type !== 'hidden');
            const el = els[i]; if (!el) return null;
            el.focus();
            const d = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
            d.set.call(el, v);
            for (const t of ['input', 'change', 'blur']) el.dispatchEvent(new Event(t, {bubbles: true}));
            return el.value;
        }""", [value, idx])

    def _kill_cookie_banner(self, tries: int = 5) -> None:
        """Cookie banner + the /consent/ page both render a beat after load."""
        for _ in range(tries):
            self._page.wait_for_timeout(1400)
            t = self._body().lower()
            if "use of cookies" not in t and "/consent" not in (self._page.url or ""):
                return
            # the /consent/ page is long: its buttons sit below the fold, so scroll first
            self._page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
            self._page.wait_for_timeout(1200)
            if self._tap("Decline optional cookies", "Only allow essential cookies",
                         "Essential cookies", "Decline", exact=False, wait=2.0):
                continue
            # last resort: click the DIV whose text starts with Decline / Only allow essential
            self._page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
            self._page.wait_for_timeout(800)
            hit = self._page.evaluate("""() => {
                const els=[...document.querySelectorAll('div[role=button],button,[role=button]')];
                for (const el of els) {
                    const s=(el.innerText||'').trim().toLowerCase();
                    if (!s) continue;
                    if (s.indexOf('decline') === 0 || s.indexOf('only allow essential') === 0) {
                        const r=el.getBoundingClientRect();
                        if (r.width<2||r.height<2) continue;
                        return {x:r.x+r.width/2, y:r.y+r.height/2};
                    }
                }
                return null;
            }""")
            if hit:
                self._page.mouse.click(hit["x"], hit["y"])
                self._page.wait_for_timeout(2500)

    def _settle(self, timeout: float = 20) -> str:
        """Wait until the body stops changing (splash screens return '')."""
        last, stable, end = "", 0, time.time() + timeout
        while time.time() < end:
            t = self._body().strip()
            if t and t == last:
                stable += 1
                if stable >= 2:
                    return t
            else:
                stable = 0
            last = t
            self._page.wait_for_timeout(700)
        return last

    def _read_handle(self) -> str:
        """Bottom-nav profile link is /<username>/ once the session is live."""
        try:
            return self._page.evaluate("""() => {
                const BAD = new Set(['/explore/', '/reels/', '/direct/', '/', '/accounts/']);
                for (const a of document.querySelectorAll('a[href]')) {
                    const h = a.getAttribute('href') || '';
                    if (BAD.has(h)) continue;
                    if (/^[/][a-z0-9._]{3,30}[/]$/.test(h)) return h.slice(1, -1);
                }
                return '';
            }""") or ""
        except Exception:
            return ""

    _PANELS = ("connect to facebook", "add a profile photo", "get the instagram app",
               "save your login info")

    _WALL_MARKERS = (
        "help us confirm", "confirm it's you", "confirm it’s you", "suspicious activity",
        "we couldn't verify", "we couldn’t verify", "captcha", "challenge_required",
        "we detected unusual", "verify your identity", "select the images",
    )

    def _wall(self) -> str:
        """Name of the human-verification wall on screen, '' when there is none."""
        t = self._body().lower()
        for m in self._WALL_MARKERS:
            if m in t:
                return m
        return ""

    def _check_wall(self) -> None:
        if len(self._body().strip()) < 25:      # splash / mid-transition: nothing to judge yet
            return
        w = self._wall()
        if w:
            self._screenshot("wall")
            vpn_note_wall(w, log=self.log)
            raise WallRequired(w)

    def _home(self) -> bool:
        """TRUE only on the real feed. `sessionid` is issued at signup, so it can NEVER prove
        that the Skip/Not now carousel finished — the URL path and the panel titles do."""
        url = self._page.url or ""
        if "/accounts/" in url or "/challenge" in url:
            return False
        if not (url.rstrip("/").endswith("instagram.com") or "/?hl=" in url or url.endswith("/#")):
            return False
        t = self._body().lower()
        if not t.strip():
            return False
        if any(p in t for p in self._PANELS) and "for you" not in t:
            return False
        return ("for you" in t or "your story" in t or "create new post" in t
                or "suggested for you" in t or ("search" in t and "reels" in t))

    def _logged_in(self) -> bool:
        """Authoritative: a live sessionid cookie. Feed markers are the fallback."""
        try:
            if "sessionid" in {c["name"] for c in self._ctx.cookies()}:
                return True
        except Exception:
            pass
        t = self._body().lower()
        if "/challenge" in self._page.url:
            return False
        if "save your login info" in t:
            return True
        return ("your story" in t or "create new post" in t
                or ("search" in t and "home" in t)
                or ("for you" in t and ("search" in t or "reels" in t)))

    TRACE = False

    def _step(self, tag: str) -> None:
        """One line per step: url + first words of the page, plus a screenshot when tracing."""
        if not self.TRACE:
            return
        try:
            head = " ".join(self._body().split())[:90]
            self.log(f"  [{tag}] url={self._page.url.rsplit('/', 1)[-1] or '/'} | {head}")
            self._screenshot(f"{self.slot}_{tag}")
        except Exception:
            pass

    def _screenshot(self, tag: str) -> None:
        try:
            d = ROOT / "screens"
            d.mkdir(exist_ok=True)
            self._page.screenshot(path=str(d / f"igv4_{self.slot}_{tag}.png"))
        except Exception:
            pass

    # ----------------------------------------------------------------- number
    def _numbers(self):
        """ONE TgNumbers per TG session for the whole process — a second instance on the
        same .session file deadlocks Telethon's SQLite (OperationalError, run 2026-11-09)."""
        with _ZX_LOCK:
            key = (self.tg_session, self.bot)
            zx = _ZX.get(key)
            if zx is None:
                from tg_numbers import TgNumbers
                # per-bot menu labels (see tg_numbers.BOTS)
                svc = self.service or ("Instagram" if self.bot not in ("", "az") else "INSTAGRAM")
                # country: "" = auto (TgNumbers prefers Italy V1/V2), "FR"/"France" = France,
                # "IT" = auto-Italy, or any exact menu label the bot shows.
                ctry = self.country
                if self.bot not in ("", "az"):
                    cc = (ctry or "").strip().upper()
                    if cc in ("FR", "FRANCE"):
                        ctry = "France"
                    elif cc in ("IT", "ITALY", ""):
                        ctry = ""                      # auto → Italy V1/V2 first
                else:
                    ctry = ctry or "Italy IG"
                zx = TgNumbers(session=self.tg_session, service=svc, country=ctry, mode="get",
                               count=3, bot=self.bot, log=lambda m: self.log(f"[{self.bot}] {m}"))
                _ZX[key] = zx
                self.log(f"number source: {self.bot} · {svc} · {ctry}")
            self._zx = zx
        return self._zx

    def next_number(self) -> str:
        if self.numbers:
            self.number = self.numbers.pop(0)
            self.log(f"number (pasted) +{self.number}")
            return self.number
        zx = self._numbers()
        with _NUM_LOCK:                       # one bot walk at a time
            got = zx.get_number()
        self.number = got["full_number"]
        self.log(f"number +{self.number}")
        return self.number

    def otp_for(self, number: str, first_wait: float = None,
                resends: int = None, total_wait: float = None) -> Optional[str]:
        """10 s silent window -> 3 back-to-back SMS nudges -> poll until the 30 s cap, then give up.

        No per-resend 10 s sleep any more: all three nudges are fired immediately after the
        first window (a 1.2 s pause between them so the sheet can re-render), and the remaining
        budget of OTP_TOTAL_WAIT is spent polling the bot for the code.
        """
        first_wait = OTP_FIRST_WAIT if first_wait is None else first_wait
        resends = OTP_RESENDS if resends is None else resends
        total_wait = OTP_TOTAL_WAIT if total_wait is None else total_wait
        zx = self._numbers()
        t0 = time.time()

        def grab() -> Optional[str]:
            for m in zx.messages(number):
                return m["otp"]
            return None

        def wait_until(deadline: float) -> Optional[str]:
            while time.time() < deadline:
                c = grab()
                if c:
                    self.log(f"  OTP latency {time.time() - t0:.1f}s")
                    return c
                time.sleep(1.0)
            c = grab()
            if c:
                self.log(f"  OTP latency {time.time() - t0:.1f}s")
            return c

        code = grab()
        if code:
            return code

        # 1) first silent window
        code = wait_until(t0 + first_wait)
        if code:
            return code
        if time.time() >= t0 + total_wait:
            return None

        # 2) all resends, back to back (no waiting between them)
        self.log(f"OTP: no code after {int(first_wait)}s — firing resends")
        for attempt in range(1, resends + 1):
            body = self._body().lower()
            if "please wait" in body or "before requesting another" in body:
                # IG's own SMS cooldown: another tap only extends it, so poll instead
                self.log("  IG says 'Please wait …' — stopping the resends and polling")
                break
            self._tap("I didn’t get the code", "I didn't get the code", exact=False, wait=1.6)
            body = self._body().lower()
            if "please wait" in body:
                self.log("  IG throttled the resend — polling instead")
                break
            self._tap("Resend confirmation code", "Send code via SMS", "SMS", "Resend",
                      exact=False, wait=2.0)
            self.log(f"  resend {attempt}/{resends}")
            code = grab()
            if code:
                return code
            time.sleep(1.5)                      # never machine-gun the resend button

        # 3) spend whatever is left of the hard cap
        code = wait_until(t0 + total_wait)
        if code:
            return code
        self.log(f"OTP: nothing inside {int(total_wait)}s for +{number}")
        return None

    _REFUSAL = ("can't be used", "cannot be used", "invalid", "not valid", "try another",
                "we couldn't", "we couldn’t", "too many", "wait a few", "please wait",
                # IG's send-code throttle — an EXIT/volume verdict, not a dead number:
                "something went wrong", "please try again later")

    def _lang_interstitial(self, page) -> bool:
        """A cold residential exit often gets IG's language chooser ("English / English (UK) …")
        instead of the signup page; without this the slot reports `number screen missing: English`
        and burns a number."""
        try:
            body = " ".join(self._body().split()).lower()
        except Exception:
            return False
        if "english" in body and ("english (uk)" in body or "choose your language" in body
                                  or "select your language" in body):
            for lb in ("English (UK)", "English"):
                if self._tap(lb, exact=True, wait=2.5):
                    self.log(f"language interstitial → {lb}")
                    page.wait_for_timeout(1500)
                    return True
        return False

    def _confirm_device_sheet(self) -> bool:
        """IG's "Make sure your device is nearby — We'll send a code to +…" sheet.

        It appears after Next and BLOCKS everything: the code screen never opens and no SMS is
        requested until **Continue** is tapped. Every "code screen missing: What's your mobile
        number?" failure (12/12 slots at 03:0x) was this sheet — the OTP never came because we
        never asked for it.
        """
        page = self._page
        for i in range(24):                      # up to ~24 s: the sheet is slow on flagged exits
            body = " ".join(self._body().split()).lower()
            if "device is nearby" in body or "edit number" in body:
                if self._tap("Continue", exact=True, wait=2.0):
                    self.log(f"  device-check sheet → Continue (poll {i + 1})")
                    page.wait_for_timeout(800)
                    b2 = " ".join(self._body().split()).lower()
                    if "confirmation code" in b2:
                        return True
                    continue                     # sheet still up → tap again
            if "confirmation code" in body:
                return True
            page.wait_for_timeout(1000)
        return False

    def _human_check(self) -> bool:
        """"Confirm you're human to use your profile" lands on /accounts/suspended/… and needs a
        Continue tap; the captcha behind it cannot be solved headless, so we stop the slot instead
        of waiting for the OTP window to expire."""
        body = " ".join(self._body().split()).lower()
        if "confirm you're human" not in body and "confirm you are human" not in body:
            return False
        self.log("  human-confirmation challenge — tapping Continue")
        self._tap("Continue", exact=True, wait=3.0)
        self._page.wait_for_timeout(2500)
        b2 = " ".join(self._body().split()).lower()
        if "confirm you're human" in b2 or "confirm you are human" in b2:
            raise WallRequired("human-confirmation challenge (captcha) — slot stopped")
        self.log("  human check passed")
        return True

    def _ensure_number_screen(self, why: str = "") -> bool:
        """Put the browser back on the number screen.

        After an OTP timeout IG drops the tab back on the HOME page (or leaves the signup route
        with the consent modal re-rendered), and the old code then typed into nothing, logged
        "number screen stayed up" for both numbers and gave the slot up. Recovery order:
        consent modal → "Create new account" / "Sign up" → the signup route → verify the input.
        """
        def _field_visible() -> bool:
            try:
                return self._page.evaluate(
                    """() => [...document.querySelectorAll('input')]
                        .some(e => e.offsetParent !== null && (e.type === 'tel' || e.name === 'phone_number'))""")
            except Exception:
                return False

        if _field_visible():
            return True
        self.log(f"  not on the number screen{(' (' + why + ')') if why else ''} — recovering")
        try:
            self._kill_cookie_banner()
        except Exception:
            pass
        for label in ("Create new account", "Sign up", "Get started", "Create account"):
            if self._tap(label, exact=False, wait=2.0):
                self.log(f"  tapped '{label}'")
                try:
                    self._kill_cookie_banner()
                except Exception:
                    pass
                if _field_visible():
                    return True
        for attempt in range(1, 3):
            try:
                self._page.goto("https://www.instagram.com/accounts/emailsignup/",
                                wait_until="domcontentloaded", timeout=60000)
                self._lang_interstitial(self._page)
                self._kill_cookie_banner()
            except Exception:
                time.sleep(2)
            if _field_visible():
                self.log(f"  number screen back (attempt {attempt})")
                return True
        body = " ".join(self._body().split())[:140]
        self.log(f"  could not reach the number screen — page says: {body}")
        return False

    def _submit_number(self, number: str, attempts: int = 2) -> str:
        """Type the number and press Next -> 'code' | 'refused' | 'no-screen'.

        Two entry mechanisms (IG sometimes ignores the JS value setter, leaving Next dead),
        and a page that stays on the number screen is treated as a SILENT REFUSAL: the number
        is dead, not the flow (03:0x run: 12/12 slots raised 'code screen missing: What's your
        mobile number?' while the field looked correct).
        """
        page = self._page
        for attempt in range(1, attempts + 1):
            typed_ok = False
            try:
                ed = page.locator('input[type="tel"], input').first
                ed.click(timeout=4000)
                page.wait_for_timeout(random.randint(250, 550))
                page.keyboard.press("Control+A")
                page.keyboard.type("+" + number, delay=random.randint(60, 105))
                typed_ok = number[-6:] in (ed.input_value() or "")
            except Exception:
                typed_ok = False
            if not typed_ok:
                self._set("+" + number)
            page.wait_for_timeout(random.randint(900, 1800))
            self._tap("Next")
            self._confirm_device_sheet()
            self._human_check()
            if self._wait("confirmation code", 15):
                return "code"
            body = " ".join(self._body().split()).lower()
            if ("wait a few minutes" in body or "something went wrong" in body) \
                    and "confirmation code" not in body:
                self.log("  IG send-code throttle ('" + body[:60].strip() + "') — stopping the slot")
                _cooldown_proxy(int(os.environ.get("PROXY_THROTTLE_COOLDOWN", "900") or 900),
                                f"send-code throttle")
                raise WallRequired("IG throttled the code send on this exit — proxy cooled")
            if any(w in body for w in self._REFUSAL) and "confirmation code" not in body:
                self.log(f"  IG refused +{number}: {body[:110]}")
                return "refused"
            self.log(f"  number screen stayed up (attempt {attempt}) — retrying entry")
            if not self._ensure_number_screen("after a timeout"):
                return "no-screen"
            # the most common reason the field looks untouched: the cookie modal is on top of it
            try:
                if "use of cookies" in body:
                    self.log("  cookie consent modal is covering the number field — dismissing")
                    self._kill_cookie_banner()
            except Exception:
                pass
            page.wait_for_timeout(1200)
        self._screenshot(f"number_stuck_{number[-4:]}")
        return "no-screen"

    def _new_browser_for_next_number(self) -> None:
        """Quit the current chrome and start the next number on a FRESH browser/profile.

        Never changes the number inside the same tab (the old `_switch_number`
        path). Closes the current context, rolls a fresh timestamped profile
        dir (Meta parity), reopens, and lands back on the signup number screen.
        """
        # R&D: relaunching cost a full ~2 MB script set per number (3 numbers = 3x). A soft reset
        # keeps the HTTP disk cache (the JS bundles are already paid for) and only wipes the state
        # IG keys the number attempt on: cookies + storage. PROXY_REUSE_CACHE=0 restores the old
        # fresh-profile behaviour if IG ever starts pinning the number in the profile instead.
        # OPERATOR RULE (2026-11-12): after an OTP timeout the tab must be thrown away. Re-typing a
        # second number in the same browser produced "Something went wrong. Please try again later."
        # and IG no longer offers a clean number screen — the slot then burns numbers for nothing.
        # A fresh profile per number is the correct behaviour; PROXY_REUSE_CACHE=1 re-enables the
        # in-session soft reset only for experiments.
        if (os.environ.get("PROXY_REUSE_CACHE", "0") or "0") == "1" and getattr(self, "_ctx", None) is not None:
            self.log("soft reset — keeping the profile cache, clearing cookies/storage for the next number")
            try:
                self._ctx.clear_cookies()
            except Exception:
                pass
            try:
                self._page.evaluate("() => { try { localStorage.clear(); sessionStorage.clear(); } catch (e) {} }")
            except Exception:
                pass
            try:
                self._page.goto("about:blank", timeout=15000)
            except Exception:
                pass
            page = self._page
            self.log("re-open the signup route (cache warm — no re-download)")
            for attempt in range(1, 4):
                try:
                    page.goto("https://www.instagram.com/accounts/emailsignup/",
                              wait_until="domcontentloaded", timeout=60000)
                    self._lang_interstitial(page)
                    self._kill_cookie_banner()      # consent cookie was just cleared → modal is back
                    self._ensure_number_screen("soft reset")
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(2)
            return

        self.log("quitting chrome — next number gets a fresh browser/profile")
        self.close()
        self.profile = ROOT / "profiles" / f"igv4_slot{self.slot}_{time.time_ns()}"
        self.open_browser()
        page = self._page
        self.log("open instagram.com (fresh browser)")
        for attempt in range(1, 4):
            try:
                # Enter through instagram.com -> Sign up by default so Referer and initial Meta
                # cookies (mid, ig_did, datr) are warm; IGV4_DIRECT_SIGNUP=1 skips straight there.
                _nav = "https://www.instagram.com/accounts/emailsignup/" if (os.environ.get("IGV4_DIRECT_SIGNUP", "0") == "1") else "https://www.instagram.com/"
                page.goto(_nav, wait_until="domcontentloaded", timeout=60000)
                self._lang_interstitial(page)
                break
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                soft = any(k in msg for k in ("ERR_HTTP_RESPONSE_CODE_FAILURE", "ERR_TUNNEL",
                                              "ERR_PROXY", "net::ERR_"))
                if not soft or attempt == 3:
                    raise
                self.log(f"open instagram.com failed ({msg.splitlines()[0][:70]}) — "
                         f"proxy hiccup, retry {attempt}/3")
                time.sleep(2.5)
        page.wait_for_timeout(3500)
        self._kill_cookie_banner()
        self._tap("sign up")
        if not self._wait("mobile number", 25):
            self._screenshot("no_number_screen_fresh")
            raise IgV4Error(f"number screen missing (fresh browser): {self._body()[:160]}")

    # -- proton rotate: keep the shared "active" counter honest so a queued swap can land --------
    _vpn_on = False

    def _vpn_enter(self) -> None:
        global _VPN_ON
        if self._vpn_on:
            return
        try:
            from core import vpn_rotate
            if vpn_rotate.enabled():
                vpn_rotate.enter_cycle(log=lambda m: self.log(f"[vpn] {m}"))
                self._vpn_on = True
        except Exception as e:  # noqa: BLE001
            self.log(f"[vpn] enter failed: {type(e).__name__}")

    def _vpn_exit(self, ok: bool, message: str = "") -> None:
        if not self._vpn_on:
            return
        try:
            from core import vpn_rotate
            if vpn_rotate.enabled():
                vpn_rotate.finish_cycle(ok, message, log=lambda m: self.log(f"[vpn] {m}"))
        except Exception:
            pass
        self._vpn_on = False

    def _vpn_recycle(self) -> None:
        """A swap is queued but this slot is the only 'active' account → step out, let the swap
        run, then step back in. Without this a single-slot run could never change its exit IP."""
        try:
            from core import vpn_rotate
            if not vpn_rotate.enabled() or not vpn_rotate.swap_pending():
                return
            self.log("[vpn] stepping out so the queued swap can run")
            self._vpn_exit(False, "dead number — swap pending")
            self._vpn_enter()
            self.log(f"[vpn] back in on {vpn_rotate._status().get('Server') or '?'}")
        except Exception as e:  # noqa: BLE001
            self.log(f"[vpn] recycle failed: {type(e).__name__}")

    _SUSPEND_WORDS = ("suspended", "we suspended", "appeal", "community guidelines",
                      "account has been disabled", "you can't use instagram", "you can’t use instagram")

    def _suspended_page(self, settle_s: float = 18.0) -> bool:
        """TRUE only when the suspension page has actually RENDERED.

        `/accounts/suspended/?next=…` also shows up as a transient hop right after `I agree`
        (dark Instagram splash, empty body) — treating that as a suspension killed live signups
        at 13:02:55 (screenshot: logo + 'from Meta', no text). So: wait for the body to paint,
        then decide on the CONTENT, never on the URL alone.
        """
        end = time.time() + settle_s
        while time.time() < end:
            body = " ".join(self._body().split()).lower()
            if any(w in body for w in self._SUSPEND_WORDS):
                return True
            if "/accounts/registered" in (self._page.url or ""):
                return False
            if body and "confirmation code" not in body and "agree to instagram" not in body:
                if "/accounts/suspended" not in (self._page.url or ""):
                    return False
            self._page.wait_for_timeout(1200)
        return "/accounts/suspended" in (self._page.url or "") and bool(self._body().strip())

    def _submit_code(self, code: str, tries: int = 2) -> bool:
        """Type the code and confirm. IG sometimes ignores the first Next (or the field keeps the
        old digits) — retype and retry instead of aborting the slot with the OTP already paid for."""
        for attempt in range(1, tries + 1):
            self._set(code)
            self._page.wait_for_timeout(600)
            self._tap("Next")
            self._page.wait_for_timeout(5000)
            body = self._body().lower()
            if "confirmation code" not in body:
                return True
            if any(w in body for w in ("too many", "invalid", "expired", "try again", "wrong")):
                self.log(f"  code rejected by IG (attempt {attempt}): {self._body()[:90]}")
            else:
                self.log(f"  code screen still up (attempt {attempt}) — retyping")
            self._tap("I didn’t get the code", "I didn't get the code", exact=False, wait=0.8)
        return "confirmation code" not in self._body().lower()

    # ------------------------------------------------------------------- flow
    def _prune_old_profiles(self, keep: int = 20, min_age_s: float = 300) -> None:
        """Fresh profile per run (Meta parity) — drop old igv4_slot* dirs."""
        try:
            import shutil
            base = ROOT / "profiles"
            if not base.is_dir():
                return
            dirs = sorted(base.glob("igv4_slot*"), key=lambda p: p.stat().st_mtime)
            now = time.time()
            for p in dirs[:max(0, len(dirs) - keep)]:
                try:
                    if now - p.stat().st_mtime < min_age_s:
                        continue
                    shutil.rmtree(p, ignore_errors=True)
                except Exception:
                    pass
        except Exception:
            pass

    _COUNTRY_TZ = {
        "IT": "Europe/Rome", "FR": "Europe/Paris", "DE": "Europe/Berlin",
        "GB": "Europe/London", "UK": "Europe/London", "NL": "Europe/Amsterdam",
        "ES": "Europe/Madrid", "CH": "Europe/Zurich", "AT": "Europe/Vienna",
        "BE": "Europe/Brussels", "PL": "Europe/Warsaw", "RO": "Europe/Bucharest",
        "SE": "Europe/Stockholm", "US": "America/New_York", "CA": "America/Toronto",
    }

    @staticmethod
    def _timezone_for(proxy) -> str:
        """Match browser timezone to the active proxy or VPN exit country."""
        cc = ""
        if isinstance(proxy, dict):
            cc = (proxy.get("country") or "").strip().upper()
        if not cc:
            cc = (os.environ.get("VPN_COUNTRY") or "").split(",")[0].strip().upper()
        return IgV4Creator._COUNTRY_TZ.get(cc, "Europe/Rome")


    def open_browser(self, proxy=None, storage_state=None):
        from playwright.sync_api import sync_playwright
        self._prune_old_profiles()
        self._pw = sync_playwright().start()
        proxy = (PROXY_CHOSEN or PROXY_SIGNUP) if proxy is None else proxy
        _prof = device_profile(getattr(self, "device", "") or DEVICE)  # --device / IGV4_DEVICE
        _w, _h = _prof["screen"]
        incognito = (os.environ.get("IGV4_INCOGNITO", "1") or "1") != "0"
        launch_args = [
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            "--lang=en-US",
            "--window-size=420,900",
            "--window-position=40,40",
        ]
        if incognito:
            launch_args.append("--incognito")
        ctx_kwargs = dict(
            user_agent=_prof["ua"],
            viewport={"width": _w, "height": _h},
            device_scale_factor=float(_prof["dpr"]),
            is_mobile=True,
            has_touch=True,
            locale="en-US",
            timezone_id=self._timezone_for(proxy),
        )
        if storage_state:
            ctx_kwargs["storage_state"] = storage_state
        if not hasattr(self, "_px_bytes"):
            self._px_bytes = 0          # per SLOT (was per browser → undercounted by ~3x)
        self._proxy_cfg = proxy if proxy else None
        proxy_cfg = None
        if proxy:
            _bypass = (os.environ.get("PROXY_BYPASS_CDN", "0") or "0") != "0"
            _pu = (proxy.get("username") or "").replace("{slot}", str(getattr(self, "slot", 0)))
            proxy_cfg = {"server": proxy["server"],
                         "username": _pu,
                         "password": proxy.get("password")}
            if "{slot}" in (proxy.get("username") or ""):
                self.log(f"sticky exit session → {_pu[-18:]}")
            if _bypass:
                proxy_cfg["bypass"] = (
                    "*.cdninstagram.com,*.fbcdn.net,*.facebook.com,*.fb.com,"
                    "static.cdninstagram.com,scontent.cdninstagram.com,"
                    "connect.facebook.net,graph.facebook.com")
            self.log(f"signup leg via proxy {proxy.get('label')}")

        if incognito:
            launch_kwargs = dict(
                headless=bool(self.headless),
                executable_path=_chrome(),
                args=launch_args,
                ignore_default_args=["--enable-automation"],
            )
            if proxy_cfg:
                ctx_kwargs["proxy"] = proxy_cfg
            self._browser = self._pw.chromium.launch(**launch_kwargs)
            self._ctx = self._browser.new_context(**ctx_kwargs)
        else:
            self.profile.mkdir(parents=True, exist_ok=True)
            p_kwargs = dict(
                user_data_dir=str(self.profile),
                headless=bool(self.headless),
                executable_path=_chrome(),
                args=launch_args,
                ignore_default_args=["--enable-automation"],
                **ctx_kwargs,
            )
            if proxy_cfg:
                p_kwargs["proxy"] = proxy_cfg
            self._browser = None
            self._ctx = self._pw.chromium.launch_persistent_context(**p_kwargs)

        if (os.environ.get("IGV4_SPOOF_JS", "0") or "0") == "1":
            try:
                self._ctx.add_init_script(spoof_js(_prof))
            except Exception:
                pass
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        self._page.set_default_timeout(30000)

        # Native DevTools Device Toolbar parity via CDP Emulation (zero JS monkey-patching)
        if _prof.get("ch"):
            try:
                maj = _prof.get("chrome_major") or _chrome_major()
                model = (_prof.get("ch_model") or "").strip('"')
                pv = (_prof.get("ch_pv") or '"14.0.0"').strip('"')
                cdp = self._ctx.new_cdp_session(self._page)
                cdp.send("Emulation.setUserAgentOverride", {
                    "userAgent": _prof["ua"],
                    "acceptLanguage": "en-US,en;q=0.9",
                    "platform": "Android",
                    "userAgentMetadata": {
                        "brands": [
                            {"brand": "Chromium", "version": maj},
                            {"brand": "Google Chrome", "version": maj},
                            {"brand": "Not=A?Brand", "version": "99"},
                        ],
                        "fullVersionList": [
                            {"brand": "Chromium", "version": f"{maj}.0.0.0"},
                            {"brand": "Google Chrome", "version": f"{maj}.0.0.0"},
                            {"brand": "Not=A?Brand", "version": "99.0.0.0"},
                        ],
                        "platform": "Android",
                        "platformVersion": pv,
                        "architecture": "",
                        "model": model,
                        "mobile": True,
                        "bitness": "",
                        "wow64": False,
                    },
                })
            except Exception:
                pass

        try:                                   # proof of a FRESH browser for the operator's log
            self._browser_seq = getattr(self, "_browser_seq", 0) + 1
            mode = "incognito" if incognito else f"profile={self.profile.name}"
            self.log(f"browser #{self._browser_seq} opened · {mode} · headless={bool(self.headless)}")
        except Exception:
            pass
        if proxy:
            _block_assets = (os.environ.get("PROXY_BLOCK_ASSETS", "0") or "0") == "1"
            if _block_assets:
                try:
                    _cache_on = (os.environ.get("PROXY_ASSET_CACHE", "0") or "0") != "0"

                    def _trim(route):
                        try:
                            rt = route.request.resource_type
                            if rt in ("image", "media", "font"):
                                return route.abort()
                            if _cache_on and _cacheable(route.request.url, rt):
                                k = PX_CACHE / _cache_key(route.request.url)
                                meta = k.with_suffix(".json")
                                if k.exists() and meta.exists():
                                    import json as _j
                                    try:
                                        info = _j.loads(meta.read_text())
                                    except Exception:
                                        info = {}
                                    self._px_hits = getattr(self, "_px_hits", 0) + 1
                                    return route.fulfill(status=200, body=k.read_bytes(),
                                                         headers={"content-type": info.get("ct", "text/javascript"),
                                                                  "cache-control": "max-age=31536000"})
                        except Exception:
                            pass
                        return route.continue_()
                    self._page.route("**/*", _trim)
                    self.log("proxy leg: images/media/fonts blocked (saves plan data)")
                except Exception:
                    pass

            def _count(resp):
                try:
                    sz = resp.request.sizes()
                    body = int(sz.get("requestBodySize", 0) or 0) + int(sz.get("responseBodySize", 0) or 0)
                    hdr = int(sz.get("requestHeadersSize", 0) or 0) + int(sz.get("responseHeadersSize", 0) or 0)
                    # store immutable JS/CSS once so later attempts cost nothing on the plan
                    if (os.environ.get("PROXY_ASSET_CACHE", "0") or "0") != "0":
                        try:
                            if _cacheable(resp.request.url, resp.request.resource_type):
                                k = PX_CACHE / _cache_key(resp.request.url)
                                if not k.exists():
                                    PX_CACHE.mkdir(parents=True, exist_ok=True)
                                    k.write_bytes(resp.body())
                                    k.with_suffix(".json").write_text(
                                        '{"ct": "%s"}' % (resp.headers.get("content-type", "text/javascript")))
                        except Exception:
                            pass
                    self._px_bytes += body
                    self._px_hdr = getattr(self, "_px_hdr", 0) + hdr
                    try:                    # R&D: which proxied URLs actually eat the plan
                        _u = resp.request.url.split("?")[0]
                        _d = getattr(self, "_px_urls", None)
                        if _d is None:
                            _d = self._px_urls = {}
                        _d[_u] = _d.get(_u, 0) + sz
                    except Exception:
                        pass
                    rt = resp.request.resource_type
                    d = getattr(self, "_px_by_type", None)
                    if d is None:
                        d = self._px_by_type = {}
                    d[rt] = d.get(rt, 0) + body
                except Exception:
                    pass
            try:
                self._page.on("response", _count)
            except Exception:
                pass

            if (os.environ.get("IGV4_DEBUG_XHR", "0") or "0") == "1":
                def _dbg(resp):
                    """Log the phone/verify XHRs so a silent panel can be told apart from an IG refusal."""
                    try:
                        u = resp.request.url
                        if not any(k in u for k in ("phone", "verify", "sms", "challenge",
                                                    "check_email", "accounts/web_create")):
                            return
                        try:
                            body = resp.text()[:220].replace("\n", " ")
                        except Exception:
                            body = "<no body>"
                        self.log(f"  [xhr] {resp.status} {u.split('instagram.com')[-1][:70]} → {body}")
                    except Exception:
                        pass
                try:
                    self._page.on("response", _dbg)
                    self.log("debug: phone/verify XHR logging ON")
                except Exception:
                    pass
        try:
            self.log(f"device: {_prof['label']} · {_w}x{_h}@{_prof['dpr']} · "
                     f"{'client hints' if _prof.get('ch') else 'no client hints (Safari)'}")
        except Exception:
            pass

    def close(self):
        for obj, meth in ((self._ctx, "close"), (self._browser, "close"), (self._pw, "stop")):
            try:
                if obj is not None:
                    getattr(obj, meth)()
            except Exception:
                pass
        self._ctx = self._browser = self._pw = None

    def signup(self) -> bool:
        page = self._page
        self.log("open instagram.com")
        page.goto("https://www.instagram.com/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3500)
        self._kill_cookie_banner()

        # a reused profile dir may already hold a live session (saved-login chooser)
        txt = self._settle(20).lower()
        if "use another profile" in txt or "create new account" in txt and "continue" in txt:
            m = re.search(r"^([a-z0-9._]{3,30})$", self._body(), re.M)
            if m and not self.handle:
                self.handle = m.group(1)
            self.log(f"logged-in chooser for {self.handle or '?'} — clicking Continue")
            self._tap("Continue", exact=True, wait=4)
            page.wait_for_timeout(4000)
            self._kill_cookie_banner()
            if self._logged_in():
                self.log("session already live — skipping signup")
                if "/consent" in page.url or not self._home():
                    self.finish_onboarding()
                return self._home()
        if self._logged_in():
            self.log("session already live — skipping signup")
            self._kill_cookie_banner()
            if "/consent" in page.url or not self._home():
                self.finish_onboarding()
            return self._home()

        # saved profile that wants its Meta password back (session expired)
        if "log into your meta account" in txt or ("password" in txt and "try another way" in txt):
            self._set(self.password)
            page.wait_for_timeout(600)
            self._tap("Log in", exact=True, wait=6)
            if self._logged_in() or "/accounts/registered" in page.url:
                self.log("re-login ok")
                self.finish_onboarding()
            else:
                self._screenshot("relogin_failed")
            raise IgV4Error(f"re-login failed: {self._body()[:140]}")

        self._tap("sign up")
        if not self._wait("mobile number", 25):
            t2 = self._settle(10).lower()
            if "log into your meta account" in t2 or ("password" in t2 and "log in" in t2):
                self.log("re-login screen — trying the stored password")
                self._set(self.password)
                self._tap("Log in", exact=True, wait=10)
                self._settle(12)
                if self._logged_in() or "/accounts/registered" in page.url:
                    return self.finish_onboarding()
            self._screenshot("no_number_screen")
            raise IgV4Error(f"number screen missing: {self._body()[:160]}")

        # ONE number = ONE fresh browser. Never changes the number inside the same
        # tab (the old `_switch_number` path reused IG state across numbers).
        # After the OTP ladder (8s + 3 resends, 15s cap) fails: wait 10s more,
        # quit this chrome, reopen fresh, submit the next number there.
        tried: List[str] = []
        while True:
            number = self.next_number()
            self._released = False
            tried.append(number)

            vpn_note_number(tried=True)
            self.log(f"submit +{number}")
            st = self._submit_number(number)
            if st != "code":
                try:
                    self._numbers().done(number)
                    self._released = True
                except Exception:
                    pass
                vpn_note_dead_number(f"number {st} (+{number})", log=self.log)
                vpn_check_ratio(log=self.log)
                self._vpn_recycle()
                if len(tried) >= OTP_MAX_NUMBERS:
                    raise NoOtp(f"{len(tried)} unusable numbers in a row ({tried}) — slot gives up")
                self._new_browser_for_next_number()
                page = self._page
                continue

            self._check_wall()
            code = self.otp_for(number)
            self._check_wall()
            # ALWAYS release the number: until done() the panel stays "in flight" and the broker
            # refuses to hand out (or rotate) anything.
            try:
                self._numbers().done(number)
                self._released = True
            except Exception:
                pass

            if code:
                vpn_note_number(otp=True)
                supply_note(otp=True)
                self.log(f"OTP {code}")
                if self._submit_code(code):
                    vpn_note_ok()
                    if PROXY_UNTIL == "otp" and PROXY_SIGNUP:
                        self.log("code accepted — number is bound to the account; leaving the proxy now")
                        self._drop_proxy()
                        page = self._page
                    break
                self.log(f"code {code} not accepted for +{number} — fresh browser, next number")
                vpn_note_dead_number(f"code rejected on +{number}", log=self.log)
                if len(tried) >= OTP_MAX_NUMBERS:
                    raise IgV4Error(f"{len(tried)} numbers rejected the code — slot gives up")
                self._new_browser_for_next_number()
                page = self._page
                continue

            self.log(f"no OTP for +{number} within {int(OTP_TOTAL_WAIT)}s "
                     f"({OTP_RESENDS} resends) — waiting 10s more, then fresh browser "
                     f"({len(tried)}/{OTP_MAX_NUMBERS})")
            # FAST-FAIL (R&D): IG answering "what's your mobile number? / can't be used" is a
            # verdict on the panel or the exit IP. Trying the next two numbers produced 0 extra
            # accounts all night while costing ~5 MB billed each — stop here instead.
            if (os.environ.get("SUPPLY_FASTFAIL", "1") or "1") != "0":
                try:
                    _b = " ".join(self._body().split()).lower()
                except Exception:
                    _b = ""
                if any(k in _b for k in ("what's your mobile number", "whats your mobile number",
                                         "can't be used", "cannot be used", "invalid number",
                                         "we couldn't send")):
                    vpn_note_dead_number(f"IG refused +{number} (fast-fail)", log=self.log)
                    raise IgV4Error(f"IG refused the number — panel/exit rejected (+{number}); "
                                    f"fast-fail after 1 number")
            # keep IG's own words: "This number can't be used" / "We couldn't send" tells us
            # whether the panel is dead (provider) or IG refused it (reputation)
            try:
                self.log(f"  page says: {' '.join(self._body().split())[:160]}")
            except Exception:
                pass
            try:
                self._page.wait_for_timeout(1000)
            except Exception:
                time.sleep(1)
            # late OTP window: the bot often delivers 5-15s AFTER the 15s cap
            # (10:13:34 OTP 694173 arrived 8s after timeout, then we quit).
            # Poll — do NOT blind-sleep — so a late code submits in THIS browser.
            late = None
            end = time.time() + 10
            while time.time() < end:
                try:
                    msgs = self._numbers().messages(number)
                    if msgs:
                        late = msgs[0].get("otp")
                        if late:
                            break
                except Exception:
                    pass
                try:
                    self._page.wait_for_timeout(1000)
                except Exception:
                    time.sleep(1)
            if late:
                self.log(f"OTP {late} (late, inside +10s window)")
                vpn_note_number(otp=True)
                if self._submit_code(late):
                    vpn_note_ok()
                    break
                self.log(f"late code {late} not accepted for +{number} — fresh browser, next number")
                vpn_note_dead_number(f"code rejected on +{number}", log=self.log)
                if len(tried) >= OTP_MAX_NUMBERS:
                    raise IgV4Error(f"{len(tried)} numbers rejected the code — slot gives up")
                self._new_browser_for_next_number()
                page = self._page
                continue
            vpn_note_dead_number(f"no OTP on +{number}", log=self.log)
            vpn_check_ratio(log=self.log)
            self._vpn_recycle()
            if len(tried) >= OTP_MAX_NUMBERS:
                raise NoOtp(f"{len(tried)} dead numbers in a row ({tried}) — slot gives up")
            self._new_browser_for_next_number()
            page = self._page
            # loop continues: otp_for(number) runs for the newly submitted number

        page = self._page

        if self._wait("Create a password", 30):
            self._step("password_screen")
            self.log(f"password {self.password}")
            self._set(self.password)
            page.wait_for_timeout(300)
            self._tap("Next")
        else:
            raise IgV4Error(f"password screen missing: {self._body()[:160]}")

        if self._wait("your birthday", 25):
            self._step("birthday_screen")
            self._set("09/" + f"{(int(time.time()) % 27) + 2:02d}" + "/1996")
            page.wait_for_timeout(500)
            self._tap("Next")
        if self._wait("your name", 25):
            self._step("name_screen")
            self.log(f"name {self.name}")
            self._set(self.name)
            page.wait_for_timeout(300)
            self._tap("Next")
        if self._wait("username", 25):
            self._step("username_screen")
            sug = page.evaluate("""() => (document.querySelector('input') || {}).value || ''""")
            self.handle = (sug or "").strip()
            self.log(f"username {self.handle}")
            self._tap("Next")
        if self._wait("terms and policies", 25):
            self._step("terms_screen")
            self.log("I agree")
            # the DIV sometimes swallows the first click: retry while we are still on signup
            for attempt in range(1, 4):
                self._tap("I agree")
                moved = False
                for _ in range(16):                     # ≤4 s, polled: no blind 5 s sleep
                    page.wait_for_timeout(250)
                    if "/accounts/signup" not in page.url or "registered" in page.url:
                        moved = True
                        break
                if moved:
                    self.log(f"I agree accepted (attempt {attempt}) url={page.url}")
                    break
                self.log(f"I agree: still on signup after attempt {attempt}")
                self._screenshot(f"agree_retry{attempt}")
        # Only leave the proxy once the account actually EXISTS. A rotating residential exit
        # (niceproxy answers "Username invalid" to every session token, so the IP changes on every
        # request) can make the username/terms step fail silently — dropping on the way out of that
        # block killed a live signup at 23:54:05 while the account had never been created.
        # The moment the click lands and the next display comes (registered / suspended / wall),
        # the proxy has done its job: leave it and finish onboarding on the tunnel.
        if self._account_created() or self._wall():
            self._drop_proxy()
        else:
            self.log("  no next display yet — staying on the proxy")

        if "/accounts/suspended" in page.url:
            self.log("  URL is /accounts/suspended/ — waiting for the page to paint before judging")
            if self._suspended_page():
                self._screenshot("suspended")
                raise Suspended("account created then suspended by Instagram — number burned, swap the IP")
            self.log("  splash only, no suspension text — continuing with onboarding")

        if not self.finish_onboarding() and self._logged_in():
            # the account exists and the session is live; the carousel/consent just did not finish.
            # The old IG engine banks here too instead of throwing the account away.
            self.log("onboarding not finished but the session is live — banking the account anyway")
            self._screenshot("onboarding_skipped")
        return True

    def _account_created(self) -> bool:
        """Proof that IG created the account: registered URL, or a session cookie we did not have.

        The proxy is dropped only on TRUE, so a half-finished signup keeps its exit IP.
        """
        try:
            url = self._page.url or ""
        except Exception:
            return False
        if "/accounts/registered" in url:
            return True
        if "/accounts/suspended" in url:
            return True
        try:
            return bool(self._logged_in())
        except Exception:
            return False

    def _drop_proxy(self) -> None:
        """Account exists → close the proxied context and reopen the SAME profile without proxy.

        Called the moment `I agree` is accepted (before onboarding), so the funnel only ever
        touches IG through the proxy while a number/code is on screen, and the new account's
        session continues on the tunnel. Verified path: profile persists the sessionid, so the
        relaunched context lands logged-in and onboarding runs normally.
        """
        cfg = getattr(self, "_proxy_cfg", None) or PROXY_CHOSEN or PROXY_SIGNUP
        if not cfg:
            return
        self._proxy_cfg = None
        label = cfg.get("label")
        used = getattr(self, "_px_bytes", 0)
        state = None
        try:
            state = self._ctx.storage_state()
        except Exception:
            pass
        try:
            self.log(f"account created — dropping proxy {label} and continuing on the tunnel")
            by = getattr(self, "_px_by_type", {}) or {}
            _hits = getattr(self, "_px_hits", 0)
            if _hits:
                self.log(f"  asset cache served {_hits} requests locally (0 MB on the plan)")
            if by:
                top = sorted(by.items(), key=lambda kv: -kv[1])[:4]
                self.log("  proxy bytes by type: " + ", ".join(f"{k} {v/1048576:.2f}MB" for k, v in top))
            _top = sorted((getattr(self, "_px_urls", {}) or {}).items(), key=lambda kv: -kv[1])[:8]
            if _top:
                self.log("  top proxied URLs: " + " | ".join(
                    f"{u.split('/')[-1][:28]} {v/1048576:.2f}MB" for u, v in _top))
            proxy_account_bytes(cfg, used, log=self.log)
            self._ctx.close()
        except Exception as e:  # noqa: BLE001
            self.log(f"proxy context close: {type(e).__name__}")
        for obj, meth in ((self._browser, "close"), (self._pw, "stop")):
            try:
                if obj is not None:
                    getattr(obj, meth)()
            except Exception:
                pass
        self._ctx = self._browser = self._pw = None
        self.open_browser(proxy=False, storage_state=state)  # fresh non-proxy context, keep session
        self._page.goto("https://www.instagram.com/", wait_until="domcontentloaded", timeout=45000)
        self._page.wait_for_timeout(2500)
        if self._logged_in():
            self.log("tunnel session is live — onboarding continues without the proxy")
        else:
            self.log("WARNING: not logged in after the proxy drop — onboarding may need a login")

    def finish_onboarding(self, budget_s: float = 180) -> bool:
        """Dismiss the /accounts/registered/ stack until the feed is up."""
        page = self._page
        end = time.time() + budget_s
        order = ("Not now", "Skip")
        stuck, last_url = 0, ""
        while time.time() < end:
            txt = self._body()
            url = page.url
            if "/accounts/suspended" in url:
                if self._suspended_page(8.0):
                    self._screenshot("suspended")
                    raise Suspended("account suspended while onboarding — number burned")
                if self._home():
                    break
                page.wait_for_timeout(1500)
                continue
            if self._home():               # Skip/Not now carousel finished → real feed
                self.log("HOME reached — onboarding complete")
                break
            if "/consent" in url:          # cookie-choice page a fresh context lands on
                for lb in ("Decline optional cookies", "Allow all cookies",
                           "Only allow essential cookies", "Accept all", "Accept"):
                    if self._tap(lb, exact=False, wait=1.5):
                        self.log(f"consent: {lb}")
                        break
                page.wait_for_timeout(1500)
                continue
            if not txt.strip():            # splash between slides — never treat as "no button"
                page.wait_for_timeout(1500)
                continue
            if "/accounts/registered" not in url and "save your login info" not in txt.lower():
                break
            hit = None
            for lb in order:
                if lb.lower() in txt.lower():
                    hit = self._tap(lb, exact=True, wait=1.2)
                    if hit:
                        break
            if not hit:
                # no Skip/Not now visible: the panel may still be painting — retry, don't bail
                page.wait_for_timeout(1800)
                stuck += 1
                if stuck >= 6:
                    self._screenshot("onboarding_stuck")
                    self.log(f"onboarding: no button in {txt[:120]}")
                    break
                continue
            if page.url == last_url:
                stuck += 1
            else:
                stuck, last_url = 0, page.url
            if stuck >= 3:
                self.log("onboarding: clicks stopped moving the carousel")
                break
            self.log(f"onboarding: {hit} [{page.url.rsplit('/', 1)[-1] or '/'}]")

        # the feed paints a beat after the last Skip: poll for it instead of failing fast
        for _ in range(20):
            if self._home():
                break
            page.wait_for_timeout(1500)
        if "/accounts/registered" in page.url:
            # the stack always ends on home; a stuck stack means the click missed
            self._tap("Not now", exact=False, wait=3)
            page.wait_for_timeout(3000)
        txt = self._body().lower()
        ok = self._home() and "/challenge" not in page.url
        self._screenshot("home" if ok else "onboarding_failed")
        self.log(f"onboarding {'done' if ok else 'INCOMPLETE'} url={page.url}")
        return ok

    def store_cookies(self) -> str:
        """storage_state -> header (sessionid is HttpOnly, JS can't see it)."""
        if not self._home():
            try:
                self._page.goto("https://www.instagram.com/", wait_until="domcontentloaded", timeout=45000)
                self._page.wait_for_timeout(2500)
            except Exception:
                pass
        if not self._home() and not self._logged_in():
            raise IgV4Error(f"onboarding not finished (not on home): url={self._page.url}")
        COOKIE_DIR.mkdir(exist_ok=True)
        state = self._ctx.storage_state()
        ig = [c for c in state.get("cookies", []) if "instagram.com" in (c.get("domain") or "")]
        cookie = {c["name"]: c["value"] for c in ig}
        names = sorted(cookie)
        if "sessionid" not in cookie:
            raise IgV4Error(f"no sessionid in cookies: {names}")
        self.cookies = cookie
        self.ds_user_id = cookie.get("ds_user_id", "")
        header = "; ".join(f"{k}={cookie[k]}" for k in names)
        self.header = header
        if not self.handle:
            self.handle = self._read_handle()
        if not self.handle:
            self.handle = f"id{self.ds_user_id}" if self.ds_user_id else f"igv4_{self.slot}"
        safe = re.sub(r"[^A-Za-z0-9._-]", "", self.handle) or f"slot{self.slot}"
        (COOKIE_DIR / f"igv4_{safe}.json").write_text(json.dumps(
            {"handle": self.handle, "number": self.number, "password": self.password,
             "storage_state": {"cookies": ig, "origins": state.get("origins", [])}}, indent=1))
        (COOKIE_DIR / f"igv4_{safe}.header").write_text(header)
        self.log(f"cookies stored ({len(header)} chars, {len(names)} cookies) -> cookies/igv4_{safe}.header")
        return header

    def write_creds_line(self) -> None:
        """data/igv4_creds.txt — `username|password|cookie_header` per account."""
        try:
            f = ROOT / "data" / "igv4_creds.txt"
            f.parent.mkdir(exist_ok=True)
            line = f"{self.handle}|{self.password}|{self.header}\n"
            old = f.read_text() if f.exists() else ""
            kept = [l for l in old.splitlines() if l and not l.startswith(f"{self.handle}|")]
            kept.append(line.rstrip("\n"))
            f.write_text("\n".join(kept) + "\n")
            self.log(f"creds line written ({len(kept)} accounts in data/igv4_creds.txt)")
        except Exception as e:  # noqa: BLE001
            self.log(f"[warn] creds line failed: {e}")

    def bank(self) -> Dict:
        """One row for the dashboard/pool + a run log entry."""
        rec = {
            "target": "Instagram", "platform": "Meta+Instagram", "status": "Created",
            "username": self.handle, "instagram_username": self.handle,
            "phone": f"+{self.number}", "password": self.password,
            "cookies": self.header,
            "email": "", "mail_tokens": {},
            "source": "igv4", "verdict": "accepted",
            "extra": {"igv4": True, "slot": self.slot, "number": self.number,
                      "ds_user_id": self.ds_user_id, "cookie_names": sorted(self.cookies)},
        }
        try:
            import store
            store.add(rec)
            self.log(f"banked in accounts.json ({rec['id']})")
        except Exception as e:  # noqa: BLE001
            self.log(f"[warn] store.add failed: {type(e).__name__}: {e}")
        return rec

    def run(self) -> Dict:
        t0 = time.time()
        out = {"slot": self.slot, "started": time.strftime("%F %T"), "ok": False}
        err = ""
        try:
            if self.slot > 0:
                time.sleep(self.slot * random.uniform(2.0, 3.5))
            self._vpn_enter()
            self.open_browser()
            self.signup()
            self.store_cookies()
            self.write_creds_line()
            rec = self.bank()
            out.update(ok=True, id=rec.get("id"), handle=self.handle, number=self.number,
                       password=self.password, cookies_len=len(self.header))
        except WallRequired as e:
            err = f"{type(e).__name__}: {e}"
            out.update(ok=False, error=err, wall=True)
            self.log("[!] human-verification wall — swapping the exit IP")
            vpn_note_wall(str(e), log=lambda m: self.log(f"[vpn] {m}"))
        except Suspended as e:
            err = f"{type(e).__name__}: {e}"
            out.update(ok=False, error=err, suspended=True)
            self.log("[!] IG suspended the account — the number is burned, swapping the exit IP")
            try:
                from core import vpn_rotate
                if vpn_rotate.enabled():
                    vpn_rotate.request_swap("account suspended by IG", log=lambda m: self.log(f"[vpn] {m}"))
            except Exception:
                pass
            globals()["VPN_STREAK"] = 0
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"
            out.update(ok=False, error=f"{type(e).__name__}: {e}",
                       traceback=traceback.format_exc()[-1200:],
                       number=self.number, handle=self.handle)
            self.log(f"[FAIL] {type(e).__name__}: {e}")
        finally:
            cfg = getattr(self, "_proxy_cfg", None)
            if cfg is not None and getattr(self, "_px_bytes", 0):
                _h = getattr(self, "_px_hits", 0)
                if _h:
                    self.log(f"  asset cache served {_h} requests from disk (0 MB on the plan)")
                try:
                    proxy_account_bytes(cfg, self._px_bytes, log=self.log)
                    self._proxy_cfg = None
                except Exception:
                    pass
            if self.number and not getattr(self, "_released", True):
                try:
                    self._numbers().done(self.number)
                    self._released = True
                    self.log(f"released +{self.number} (panel was left in flight)")
                except Exception:
                    pass
            self._vpn_exit(bool(out.get("ok")), err)
            out["seconds"] = round(time.time() - t0, 1)
            out["finished"] = time.strftime("%F %T")
            self.close()
            try:
                RUNS_FILE.parent.mkdir(exist_ok=True)
                runs = json.loads(RUNS_FILE.read_text()) if RUNS_FILE.exists() else []
                runs.append(out)
                RUNS_FILE.write_text(json.dumps(runs[-200:], indent=1))
            except Exception:
                pass
        return out


def main() -> int:
    ap = argparse.ArgumentParser(description="IG Creator v4 — web number signup + cookie bank")
    ap.add_argument("--creators", type=int, default=1, help="how many slots to run")
    ap.add_argument("--slots", default="", help="explicit slot ids, e.g. 1,2 (fresh profile dirs)")
    ap.add_argument("--parallel", action="store_true", help="run slots concurrently (threads)")
    ap.add_argument("--headless", action="store_true", help="no window (IG may challenge)")
    ap.add_argument("--numbers", default="", help="comma-separated +39 numbers (skip buying)")
    ap.add_argument("--tg", default="auto",
                    help="TG session that owns the number bot: auto = round-robin across all tg_*.session")
    ap.add_argument("--bot", default="az", help="number source: az | otpreciver")
    ap.add_argument("--device", default=os.environ.get("IGV4_DEVICE", "auto"),
                    choices=["auto"] + sorted(DEVICES),
                    help="auto = a random phone per slot, or pin one profile")
    ap.add_argument("--proton-rotate", action="store_true",
                    help="Proton tunnel; after --rotate-after dead numbers the exit is swapped (IT<->FR)")
    ap.add_argument("--vpn-pair", default="IT,FR", help="countries the Proton pool may use (default IT,FR)")
    ap.add_argument("--vpn-country", default="",
                    help="preferred exit country; empty = IT (both bots sell Italy now). "
                         "Pass IT,FR to let swaps alternate between the two")
    ap.add_argument("--vpn-alternate", action="store_true",
                    help="allow the exit to alternate between Italy and France on every swap")
    ap.add_argument("--rotate-after", type=int, default=3, help="dead numbers in a row before a swap")
    ap.add_argument("--otp-wait", type=float, default=None, help="hard cap per number (s), default 15")
    ap.add_argument("--otp-first-wait", type=float, default=None, help="silent window before the resend burst (s), default 8")
    ap.add_argument("--ratio-min", type=float, default=None,
                    help="swap when OTP/numbers drops below this (default 0.30)")
    ap.add_argument("--ratio-sample", type=int, default=None,
                    help="numbers needed before the ratio counts (default 6)")
    ap.add_argument("--no-wall-swap", action="store_true", help="do not swap on a human-check wall")
    ap.add_argument("--trace", action="store_true", help="log url+body and screenshot after every step")
    ap.add_argument("--signup-proxy", default="off",
                    help="'auto' = pick a working proxy from data/igv2_proxies.json and use it only "
                         "for number -> OTP -> I agree; '<id>' = that proxy; 'off' = no proxy")
    ap.add_argument("--proxy-until", default="agree", choices=["otp", "agree"],
                    help="leave the proxy after the OTP is accepted (default) or after I agree")
    ap.add_argument("--proxy-country", default="IT",
                    help="exit country for the signup proxy (default IT — numbers and tunnel are Italian)")
    ap.add_argument("--proxy-required", action="store_true",
                    help="abort instead of running the signup leg without a proxy")
    ap.add_argument("--max-numbers", type=int, default=None,
                    help="dead numbers per slot before it gives up (default 3)")
    ap.add_argument("--service", default="", help="override the bot's service label")
    ap.add_argument("--country", default="", help="override the bot's country label")
    ap.add_argument("--password", default="", help="fixed password for every account")
    ap.add_argument("--no-finish-wait", action="store_true", help="leave the browser open at the end")
    ap.add_argument("--forever", action="store_true",
                    help="keep cycling passes until /api/igv4/stop — the Meta/IG engine behaviour")
    ap.add_argument("--force", action="store_true",
                    help="kill a previous igv4 run that still holds the lock")
    ap.add_argument("--target", type=int, default=0,
                    help="stop after N banked accounts (0 = run until stopped)")
    ap.add_argument("--rounds", type=int, default=1,
                    help="repeat the whole slot set N times (fresh profile dirs per round)")
    ap.add_argument("--concurrency", type=int, default=0,
                    help="max simultaneous slots (0 = all); each is one Chromium")
    args = ap.parse_args()

    global OTP_TOTAL_WAIT, OTP_FIRST_WAIT, OTP_MAX_NUMBERS
    global VPN_RATIO_MIN, VPN_RATIO_SAMPLE, VPN_WALL_SWAP, IgV4Creator
    if args.otp_wait:
        OTP_TOTAL_WAIT = max(6.0, float(args.otp_wait))
    if args.otp_first_wait:
        OTP_FIRST_WAIT = max(3.0, float(args.otp_first_wait))
    if args.max_numbers:
        OTP_MAX_NUMBERS = max(1, int(args.max_numbers))
    if args.ratio_min is not None:
        VPN_RATIO_MIN = max(0.0, min(1.0, float(args.ratio_min)))
    if args.ratio_sample:
        VPN_RATIO_SAMPLE = max(1, int(args.ratio_sample))
    if args.no_wall_swap:
        VPN_WALL_SWAP = False
    if args.trace:
        IgV4Creator.TRACE = True
    global PROXY_SIGNUP, PROXY_CHOSEN, PROXY_REQUIRED, PROXY_UNTIL, DEVICE
    PROXY_REQUIRED = bool(args.proxy_required)
    PROXY_UNTIL = args.proxy_until or "agree"
    DEVICE = (args.device or DEVICE).strip().lower()
    if str(args.signup_proxy or "off").lower() not in ("off", "0", "no", ""):
        PROXY_SIGNUP = PROXY_CHOSEN = proxy_pick(args.signup_proxy, country=(args.proxy_country or "IT"),
                                                 log=lambda m: print(m, flush=True))
        if PROXY_SIGNUP is None and PROXY_REQUIRED:
            print("[proxy] --proxy-required and no usable proxy — aborting", flush=True)
            return 2

    if args.proton_rotate:
        cli_cc = (args.proxy_country or "").strip().upper()
        prefer = (args.vpn_country or cli_cc or "IT").upper()
        vpn_setup(provider="proton", pair=args.vpn_pair, prefer=prefer,
                  rotate_after=args.rotate_after, log=lambda m: print(f"[vpn] {m}", flush=True))

    numbers = [n.strip() for n in args.numbers.split(",") if n.strip()]
    # distribute the TG accounts across the creators: one session owns ONE bot panel at a time,
    # so 6 sessions x 3 (az) / 2 (otpreciver) numbers = 18 / 12 creatives per full round.
    def tg_pool():
        names = sorted(x.stem for x in (ROOT / "data" / "tg_sessions").glob("tg_*.session"))
        return names or ["tg_1"]

    if not acquire_run_lock(force=args.force, log=lambda m: print(m, flush=True)):
        return 3

    pool = tg_pool()
    pool_tg = pool
    creators = []
    slots = ([int(x) for x in args.slots.split(",") if x.strip().isdigit()]
             if getattr(args, "slots", "") else list(range(max(1, args.creators))))
    for slot in slots:
        tg_sess = args.tg if args.tg and args.tg != "auto" else pool[slot % len(pool)]
        creators.append(IgV4Creator(slot=slot, headless=args.headless,
                                   numbers=numbers if slot == 0 else [],
                                   tg_session=tg_sess, password=args.password,
                                   bot=args.bot, service=args.service, country=args.country,
                                   log=lambda m, s=slot: print(f"[slot{s}] {m}", flush=True)))

    results: List[Dict] = []
    rounds = max(1, int(args.rounds or 1))
    conc = int(args.concurrency or 0) or (len(creators) if args.parallel else 1)
    conc = max(1, min(conc, len(creators)))
    forever = bool(getattr(args, "forever", False))

    if forever or rounds > 1 or conc < len(creators):
        from concurrent.futures import ThreadPoolExecutor, as_completed
        base_slots = slots
        allruns: List[Dict] = []
        _install_stop_handlers()
        with ThreadPoolExecutor(max_workers=conc) as pool:
            r = 0
            while not _STOP["flag"]:                 # only /api/igv4/stop ends the run
                if not forever and r >= rounds:
                    break
                batch = []
                for i in range(len(base_slots)):
                    slot = base_slots[i] + r * len(base_slots)     # fresh profile every pass
                    num_list = numbers if (r == 0 and i == 0) else []
                    c = IgV4Creator(slot=slot, headless=args.headless, numbers=num_list,
                                    tg_session=(args.tg if args.tg and args.tg != "auto"
                                                else pool_tg[(i + r) % len(pool_tg)]),
                                    password=args.password, bot=args.bot,
                                    service=args.service, country=args.country,
                                    log=lambda m, sl=slot: print(f"[slot{sl}] {m}", flush=True))
                    batch.append(c)
                print(f"=== pass {r + 1}{'/∞' if forever else '/' + str(rounds)}: slots "
                      f"{[c.slot for c in batch]} concurrency={conc}", flush=True)
                _LIVE[:] = batch
                futs = {pool.submit(c.run): c.slot for c in batch}
                for f in as_completed(futs):
                    try:
                        allruns.append(f.result())
                    except Exception as e:  # noqa: BLE001
                        allruns.append({"slot": futs[f], "ok": False, "error": str(e)[:200]})
                _LIVE.clear()
                ok_r = sum(1 for x in allruns if x.get("ok"))
                target = max(0, int(getattr(args, "target", 0) or 0))
                hit_target = bool(target and ok_r >= target)
                print(f"=== pass {r + 1} done: banked {ok_r}"
                      + (f"/{target} target reached — stopping" if hit_target else "")
                      + f", {sum(1 for x in allruns if not x.get('ok'))} failed"
                      + (" — next pass starts (non-stop)"
                         if forever and not _STOP["flag"] and not hit_target else ""),
                      flush=True)
                if hit_target:
                    _STOP["flag"] = True
                r += 1
                if forever and not _STOP["flag"]:
                    time.sleep(3)                    # tiny breather between passes
        ok = sum(1 for x in allruns if x.get("ok"))
        print(json.dumps({"forever": forever, "passes": r, "slots_per_pass": len(base_slots),
                          "concurrency": conc, "runs": len(allruns), "ok": ok,
                          "suspended": sum(1 for x in allruns if x.get("suspended")),
                          "stopped_by_user": _STOP["flag"]}, indent=1))
        return 0 if ok else 1

    if args.parallel and len(creators) > 1:
        import threading
        threads = [threading.Thread(target=lambda c=c: results.append(c.run())) for c in creators]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    else:
        for c in creators:
            results.append(c.run())

    ok = sum(1 for r in results if r.get("ok"))
    print(json.dumps({"creators": len(results), "ok": ok, "results": results}, indent=1))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
