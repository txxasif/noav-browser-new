#!/usr/bin/env python3
"""otp_lab.py — OTP Lab worker: Meta list account -> Account Center login -> add a Zenex phone number
-> watch for the SMS code (resend until it lands) -> per-range stats for the dashboard.

Accounts come from the Meta list (status MetaCreated) and are only READ — nothing is claimed or
changed in the store; results live in data/otp_lab.json (accounts + per-range hit stats).

Protocol: `__EVENT__` JSON lines for the dashboard (route otp), plain lines are log text.
Env: ZENEX_KEY (required unless --dry). Exit: 0 done, 1 fatal.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

RESULTS = os.path.join(ROOT, "data", "otp_lab.json")
SHOTS = os.path.join(ROOT, "artifacts", "otp_lab")
UA = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0.0.0 Mobile Safari/537.36")

import phone_otp as P                                    # the shared number steps (also used by the Meta Creator)
from core import vpn_rotate                              # IP-throttle swap (NordVPN / ProtonVPN); off unless enabled
from phone_otp import (CONSENT, TEL_SEL, add_phone, click_resend, click_words, dismiss_consent, dismiss_popups,  # noqa: F401
                       dismiss_save_login, first_visible, goto, has_human_check, reach_phone_screen,
                       set_country, shot, solve_human_check, submit_sms_code, type_into, TWOFA_URL, POPUPS, dial_of)

_lock = threading.Lock()
_stop = P.stop_event
_BLOCKS = [0]                                   # consecutive Meta blocks (Access Denied / Temporarily Blocked)
MAX_BLOCKS = 3                                  # same IP, so the next accounts hit the same wall: stop the run


def emit(obj: dict) -> None:
    with _lock:
        print("__EVENT__" + json.dumps(obj), flush=True)


def step(slot: int, email: str, name: str, **kw) -> None:
    """Progress marker for the dashboard board: login -> center -> number -> code."""
    emit({"type": "otp_event", "kind": "step", "slot": slot, "email": email, "step": name, **kw})


def log(slot: int, msg: str) -> None:
    with _lock:
        print(f"[otp:{slot}] {msg}", flush=True)


P.set_logger(log)


# ------------------------------------------------------------------ results store
def _load() -> dict:
    try:
        with open(RESULTS, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        d = {}
    d.setdefault("accounts", {})
    d.setdefault("ranges", {})
    return d


def record(acct_id: str, email: str, rng: str, **kw) -> None:
    """Persist one account result and fold it into the per-range stats."""
    with _lock:
        d = _load()
        a = d["accounts"].setdefault(acct_id, {"email": email})
        a.update(kw, range=rng, at=int(time.time()))
        if kw.get("status") in ("otp", "no_otp", "connected"):
            r = d["ranges"].setdefault(rng, {"tries": 0, "otps": 0, "secs": 0.0})
            r["tries"] += 1
            if kw["status"] in ("otp", "connected"):
                r["otps"] += 1
                r["secs"] += float(kw.get("secs") or 0)
        os.makedirs(os.path.dirname(RESULTS), exist_ok=True)
        tmp = RESULTS + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(d, fh, indent=1)
        os.replace(tmp, RESULTS)


def meta_list() -> list:
    """Meta-list accounts (MetaCreated, with email + password). Read only."""
    import store
    out = []
    for a in store.list_all():
        pw = a.get("meta_password") or a.get("password")
        if (a.get("platform") == "Meta" or str(a.get("status")) == "MetaCreated") \
                and str(a.get("status")) == "MetaCreated" and a.get("email") and pw:
            out.append({"id": a["id"], "email": a["email"], "password": pw,
                        "connected": bool(a.get("phone_connected")), "number": a.get("phone_number") or "",
                        "session_file": a.get("session_file") or "",
                        "provider": a.get("mail_provider") or ("grabmail" if "grabmail_email" in (a.get("mail_tokens") or {}) else "priyo" if "priyo_email" in (a.get("mail_tokens") or {}) else "")})
    return out


def _mailfish_code(email: str, timeout_s: int = 90) -> str:
    """Newest 6-digit code in a Meta/Instagram/Facebook mail on a tempmail.fish inbox (messages already there
    when we start are ignored: they carry older codes)."""
    from core import mailfish_api
    seen = {m["id"] for m in mailfish_api.list_messages(email)}
    end = time.time() + timeout_s
    while time.time() < end:
        for m in mailfish_api.list_messages(email):
            if m["id"] in seen:
                continue
            blob = f"{m.get('from', '')} {m.get('subject', '')} {m.get('text', '')}"
            if not re.search(r"meta|facebook|instagram", blob, re.I):
                continue
            c = re.findall(r">\s*(\d{6})\s*<", m.get("text", "")) or re.findall(r"\b(\d{6})\b", blob)
            if c:
                return c[0]
        time.sleep(2.5)
    return ""


def fetch_email_code(acct: dict, since_iso: str, timeout_s: int = 90) -> str:
    """The 6-digit code Meta mailed to the account's inbox, via the mailbox API that created the address."""
    from core import mail_codes as run_igv2
    email, prov = acct["email"], (acct.get("provider") or "").lower()
    dom = email.partition("@")[2]
    try:
        if prov in ("grabmail", "") and dom in ("grabmail.io", "mixozia.com", "linqmail.com", "grabmail.com") or prov == "grabmail":
            return run_igv2.grabmail_login_code(email, since_iso, timeout_s)
        if prov == "priyo":
            return run_igv2.priyo_login_code(email, since_iso, timeout_s)
        if prov == "mailtm":
            return run_igv2.mailtm_code(email)
        if prov in ("mailfish", "tempmail_fish", "fish"):
            return _mailfish_code(email, timeout_s)
    except Exception:  # noqa: BLE001
        return ""
    return ""


def email_code_challenge(page, slot, acct, run_dir) -> bool:
    """auth.meta.com "Check your email / Enter the code we sent to t***@n***.com": read the code from the
    mailbox API, type it, Continue. True when the page moved on."""
    from core import mail_codes as run_igv2
    since = run_igv2.now_iso()
    shot(page, slot, "email_code", run_dir)
    for attempt in (1, 2):
        log(slot, f"email code requested — fetching from the {acct.get('provider') or 'unknown'} inbox (try {attempt})")
        code = fetch_email_code(acct, since)
        if not code:
            log(slot, "no email code arrived" + (" — asking for a new one" if attempt == 1 else ""))
            if attempt == 1 and click_words(page, ["get a new code", "send a new code", "resend"], ["back"]):
                since = run_igv2.now_iso()
                time.sleep(2)
                continue
            return False
        box = first_visible(page, ["input[name='code']:not([disabled])", "input[autocomplete='one-time-code']:not([disabled])",
                                    "input[inputmode='numeric']:not([disabled])", "input[type='text']:not([disabled])",
                                    "input[type='tel']:not([disabled])"])
        if not box:
            return False
        box.click()
        box.press("Control+A")
        box.press("Backspace")
        box.type(code, delay=60)
        log(slot, f"email code {code} entered")
        click_words(page, ["log in", "login", "continue", "next", "confirm"], ["back", "cancel", "password", "forgot", "facebook", "instagram"])
        t_end = time.time() + 35                          # the field is disabled while Meta verifies: just wait
        while time.time() < t_end:
            time.sleep(1.5)
            if dismiss_popups(page, slot):                # "Save your login info?" etc. covers the page after the code
                continue
            try:
                txt = " ".join(page.inner_text("body").lower().split())
            except Exception:  # noqa: BLE001
                return True                               # page navigated
            if "check your email" not in txt:
                return True
            if any(w in txt for w in ("isn't right", "isn’t right", "incorrect", "expired", "invalid code")):
                log(slot, "email code rejected")
                since = run_igv2.now_iso()
                click_words(page, ["get a new code", "send a new code", "resend"], ["back"])
                break
        else:
            shot(page, slot, "email_code_after", run_dir)
            try:
                log(slot, f"email code: page did not move on: {' '.join(page.inner_text('body').split())[:160]!r}")
            except Exception:  # noqa: BLE001
                pass
    return False


class HasNumber(Exception):
    """Meta asked for the SMS two-factor step, so a number is already on the account."""


saved_acct_tile = P.saved_acct_tile                    # shared with the Meta Creator (phone_otp.py)


def login(page, email, pw, slot, run_dir, acct=None) -> bool:
    goto(page, TWOFA_URL)
    sent_email = sent_pw = False
    t0 = last = blank_since = time.time()
    code_tries = tile_tries = 0
    while time.time() - t0 < 90 and not _stop.is_set():
        time.sleep(0.6)
        url = page.url
        body = ""
        try:
            body = page.inner_text("body").lower()
        except Exception:  # noqa: BLE001
            pass
        if dismiss_popups(page, slot):
            continue
        if has_human_check(page):
            if not solve_human_check(page, slot, run_dir):
                raise RuntimeError("human check not solved")
            t0 = time.time()                              # the login continues after the checkpoint
            continue
        if acct and code_tries < 2 and ("check your email" in body or "enter the code we sent" in body):
            code_tries += 1
            if not email_code_challenge(page, slot, acct, run_dir):
                raise RuntimeError("email code step failed")
            t0 = time.time()
            continue
        if body.strip():
            blank_since = time.time()
        elif time.time() - blank_since > 25:             # solver browser sometimes leaves the first page empty
            log(slot, "blank page — reloading")
            blank_since = time.time()
            try:
                page.reload(wait_until="domcontentloaded", timeout=45000)
            except Exception:  # noqa: BLE001
                pass
            continue
        if "log in with your meta account" in body and "use another account" in body:   # remembered-account chooser (saved cookies)
            tile_tries += 1
            if tile_tries <= 1 and saved_acct_tile(page, email):
                log(slot, "saved account chooser -> continuing as the saved account")
                time.sleep(2)
                continue
            if click_words(page, ["use another account"]):
                log(slot, "saved account chooser shows a different account -> use another account")
                time.sleep(2)
                continue
        m_sms = re.search(r"confirm your meta account.*?send sms to\s*(\+[\d*\s]{6,})", body, re.S) if "confirm your meta account" in body else None
        if m_sms:                                         # "Two-factor method: Send SMS to +*******1059"
            shot(page, slot, "has_number_2fa", run_dir)
            raise HasNumber(re.sub(r"\s+", "", m_sms.group(1)))
        if sent_email and re.search(r"access denied|not allowed to access this page|temporarily blocked|misusing this feature|going too fast", body):
            shot(page, slot, "access_denied", run_dir)
            raise RuntimeError("Meta: Access Denied / Temporarily Blocked (login throttled — fewer workers / wait)")
        if time.time() - last > 15:                       # say where we are if nothing moves
            last = time.time()
            log(slot, f"login waiting at {url[:70]} :: {' '.join(body.split())[:90]}")
        if "update_tos" in url and click_words(page, ["ok", "i agree", "agree", "accept"], ["decline"]):   # ToS interstitial
            log(slot, "accepted updated-terms notice")
            time.sleep(2)
            continue
        if "accountscenter" in url and ("two-factor" in body or "two factor" in body or "choose" in body) \
                and not first_visible(page, ["input[type='password']"]):
            return True
        pw_box = first_visible(page, ["input[name='pass']", "input[type='password']",
                                      "input[autocomplete='current-password']"])
        if pw_box and not sent_pw:
            pw_box.click()
            pw_box.fill("")
            pw_box.type(pw, delay=12)
            shot(page, slot, "pw", run_dir)
            if not click_words(page, ["log in", "login", "continue", "next"], ["forgot", "facebook", "instagram"]):
                pw_box.press("Enter")
            sent_pw = True
            continue
        em_box = first_visible(page, ["input[name='email']", "input[type='email']", "input#email",
                                      "input[autocomplete='username']", "input[inputmode='email']"])
        if em_box and not sent_email:
            em_box.click()
            em_box.fill("")
            em_box.type(email, delay=12)
            if not click_words(page, ["continue", "next", "log in", "login"], ["facebook", "instagram", "forgot"]):
                em_box.press("Enter")
            sent_email = True
            continue
        if not em_box and not pw_box and not sent_email and click_words(          # auth.meta.com chooser
                page, ["use mobile number or email", "mobile number or email", "use email", "email address"],
                ["facebook", "instagram"]):
            shot(page, slot, "chooser", run_dir)
            continue
        if sent_email and not pw_box and click_words(
                page, ["enter password instead", "use password instead", "password instead", "use password"]):
            continue
        if click_words(page, *POPUPS) if sent_pw else False:
            continue
        if re.search(r"incorrect|wrong password|isn.t correct|disabled|suspended", body) and sent_pw:
            shot(page, slot, "badlogin", run_dir)
            raise RuntimeError("login rejected")
    shot(page, slot, "login_timeout", run_dir)
    return False


def mark_connected(acct_id: str, number: str, rng: str) -> None:
    """Flag the Meta-list account: a phone number is now connected to it (shown as a badge in the list)."""
    try:
        import store
        store.set_extra(acct_id, {"phone_connected": True, "phone_number": number, "phone_range": rng,
                                  "phone_connected_at": int(time.time())})
    except Exception as e:  # noqa: BLE001
        print(f"[otp] could not mark the account: {e}", flush=True)


def _edge_exe() -> str:
    """Path of the installed Microsoft Edge (Linux / Windows), or ''."""
    for name in ("microsoft-edge", "microsoft-edge-stable", "msedge"):
        p = shutil.which(name)
        if p:
            return p
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if os.path.isfile(p):
            return p
    return ""


def run_account(slot: int, acct: dict, args, zx, pw_ctx, ranges: list, rr: list) -> None:
    """One account, wrapped in the shared VPN-rotate queue (a swap waits for the running slots)."""
    outcome: dict = {"ok": False, "error": ""}
    vpn_rotate.enter_cycle(log=lambda m: log(slot, m))
    try:
        _run_account(slot, acct, args, zx, pw_ctx, ranges, rr, outcome)
    finally:
        if outcome.get("prot"):
            vpn_rotate.protect(-1)
        vpn_rotate.finish_cycle(outcome["ok"], outcome["error"], log=lambda m: log(slot, m))


def _run_account(slot: int, acct: dict, args, zx, pw_ctx, ranges: list, rr: list, outcome: dict) -> None:
    email, pw, aid = acct["email"], acct["password"], acct["id"]
    denied = False
    run_dir = os.path.join(SHOTS, args.run_id)
    os.makedirs(run_dir, exist_ok=True)
    rng = ranges[rr[0] % len(ranges)] if ranges else ""
    rr[0] += 1
    emit({"type": "otp_event", "kind": "start", "slot": slot, "email": email, "range": rng})
    tmp = tempfile.mkdtemp(prefix="otpx_")
    browser = ctx = None
    t0 = time.time()
    try:
        # Same startup flags as the Meta Creator engine (engine/eng_constants.py _NOVA_FLAGS): hides the "Chrome for
        # Testing is only for automated testing" banner (--test-type=gpu), the crash-restore bubble, infobars, password UI.
        try:
            from engine.eng_constants import _NOVA_FLAGS
            flags = list(_NOVA_FLAGS)
        except Exception:  # noqa: BLE001
            flags = ["--disable-blink-features=AutomationControlled", "--no-first-run", "--no-default-browser-check",
                     "--test-type=gpu", "--disable-infobars", "--disable-session-crashed-bubble", "--hide-crash-restore-bubble"]
        for f in ("--disable-notifications", "--disable-popup-blocking", "--noerrdialogs"):
            if f not in flags:
                flags.append(f)
        mobile = dict(viewport={"width": 390, "height": 844}, device_scale_factor=3, is_mobile=True, has_touch=True,
                      locale="en-US")
        ua_for = lambda major: (f"Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) "  # noqa: E731
                                f"Chrome/{major}.0.0.0 Mobile Safari/537.36")
        try:                                              # mark the fresh profile as cleanly closed (Preferences AND Local State, like the creator)
            import json as _json
            os.makedirs(os.path.join(tmp, "Default"), exist_ok=True)
            with open(os.path.join(tmp, "Default", "Preferences"), "w", encoding="utf-8") as _fh:
                _json.dump({"credentials_enable_service": False,
                            "profile": {"exit_type": "Normal", "exited_cleanly": True, "password_manager_enabled": False,
                                        "default_content_setting_values": {"notifications": 2}}}, _fh)
            with open(os.path.join(tmp, "Local State"), "w", encoding="utf-8") as _fh:
                _json.dump({"profile": {"exit_type": "Normal", "exited_cleanly": True, "password_manager_enabled": False}}, _fh)
            _cft = os.path.join(tmp, "cft_config.json")   # hides Chrome-for-Testing's user-education UI
            with open(_cft, "w", encoding="utf-8") as _fh:
                _fh.write('{"enableUserEducationUI": false}')
            flags.append(f"--chrome-for-testing-config={_cft}")
        except Exception:  # noqa: BLE001
            pass
        if args.browser in ("solver", "edge"):
            # like the Meta Creator engine: persistent profile + the Visual-AI captcha extension, plain 400x820 window.
            # "solver" = bundled Chromium (new headless); "edge" = the REAL Microsoft Edge, everything else identical.
            from ai_config import CAPTCHA_EXT_DIR
            import subprocess
            real_edge = args.browser == "edge"
            ver = ""
            try:
                exe = _edge_exe() if real_edge else pw_ctx.chromium.executable_path
                if exe:
                    ver = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20).stdout
            except Exception:  # noqa: BLE001
                pass
            major = (re.search(r"(\d+)\.", ver) or [0, "120"])[1]
            ua = ua_for(major) + (f" EdgA/{major}.0.0.0" if real_edge else "")
            kw, extra = dict(mobile), []
            if getattr(args, "desktop", False):          # desktop browser (like OTP Lab v2): desktop UA, normal window, no touch/mobile
                import hashlib
                h = int(hashlib.sha256((email or str(slot)).encode()).hexdigest(), 16)
                w, hh = ((1280, 800), (1366, 768), (1440, 900), (1536, 864), (1600, 900), (1920, 1080))[h % 6]
                osp = ("Windows NT 10.0; Win64; x64", "Macintosh; Intel Mac OS X 10_15_7", "X11; Linux x86_64")[(h // 7) % 3]
                ua = (f"Mozilla/5.0 ({osp}) AppleWebKit/537.36 (KHTML, like Gecko) "
                      f"Chrome/{major}.0.0.0 Safari/537.36")
                kw, extra = dict(viewport={"width": w, "height": hh}, locale="en-US"), []
                log(slot, f"desktop browser: {osp.split(';')[0]} {w}x{hh}")
            elif not args.headless:                         # Nova/Meta Creator parity: plain 400x820 window, scale 1, no CDP emulation
                kw = dict(no_viewport=True, locale="en-US")
                extra = ["--window-size=400,820", "--force-device-scale-factor=1.0", "--touch-events=enabled",
                         "--enable-viewport", "--use-mobile-user-agent"]
            ext_args = [f"--load-extension={CAPTCHA_EXT_DIR}", f"--disable-extensions-except={CAPTCHA_EXT_DIR}"]
            if real_edge:                                  # branded Edge/Chrome 137+ ignore --load-extension unless this feature is off
                for i, a in enumerate(flags):              # one --disable-features switch only (a second one would override the first)
                    if a.startswith("--disable-features="):
                        flags[i] = a + ",DisableLoadExtensionCommandLineSwitch"
                        break
                else:
                    ext_args.append("--disable-features=DisableLoadExtensionCommandLineSwitch")
            try:
                ctx = pw_ctx.chromium.launch_persistent_context(
                    tmp, channel="msedge" if real_edge else "chromium", headless=args.headless, user_agent=ua,
                    args=flags + extra + ext_args, ignore_default_args=["--enable-automation"], **kw)
            except Exception as e:  # noqa: BLE001
                if real_edge:                                  # no silent switch: the user asked for Edge
                    raise RuntimeError(f"Real Edge could not start ({str(e).splitlines()[0][:100]}) — install Microsoft Edge or choose Chromium")
                raise
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            log(slot, f"browser: {'Microsoft Edge' if real_edge else 'Chromium'} {major} + captcha solver extension")
        else:
            browser = None                                 # real Chrome / Edge, like the vendor tool ("Real Chrome/Edge")
            for ch in (("msedge", "chrome") if args.browser == "edge" else ("chrome",)):
                try:
                    browser = pw_ctx.chromium.launch(channel=ch, headless=args.headless, args=flags,
                                                     ignore_default_args=["--enable-automation"])
                    break
                except Exception as e:  # noqa: BLE001
                    log(slot, f"{ch} not available ({str(e).splitlines()[0][:60]})")
            if browser is None:
                browser = pw_ctx.chromium.launch(headless=args.headless, args=flags,
                                                 ignore_default_args=["--enable-automation"])
            major = browser.version.split(".")[0]          # UA must carry the REAL major version
            ctx = browser.new_context(user_agent=ua_for(major), **mobile)
            page = ctx.new_page()
            log(slot, f"browser: Chrome {browser.version} (UA Chrome/{major})")
        ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        sf = acct.get("session_file") or ""
        used_session = False
        if sf and os.path.isfile(sf):                    # saved Meta session: restore cookies, login() skips the form if still signed in
            try:
                with open(sf, "r", encoding="utf-8") as _fh:
                    _ck = (json.load(_fh) or {}).get("cookies") or []
                for c in _ck:
                    if c.get("sameSite") == "None" and not c.get("secure"):
                        c["secure"] = True
                    if c.get("expires") == -1:
                        c.pop("expires", None)
                if _ck:
                    ctx.add_cookies(_ck)
                    used_session = True
                    log(slot, f"restored {len(_ck)} saved session cookies")
            except Exception as e:  # noqa: BLE001
                log(slot, f"saved session not usable ({str(e)[:60]}) — normal login")
        step(slot, email, "login")
        log(slot, f"login {email}")
        ok_login = login(page, email, pw, slot, run_dir, acct)
        if not ok_login and used_session:                # stale/odd session: wipe it and log in with the password
            log(slot, "saved session did not reach Account Center — retrying with a fresh login")
            ctx.clear_cookies()
            ok_login = login(page, email, pw, slot, run_dir, acct)
        if not ok_login:
            record(aid, email, rng, status="login_failed", note="login did not reach Account Center")
            emit({"type": "otp_event", "kind": "result", "slot": slot, "email": email, "status": "login_failed"})
            return
        step(slot, email, "center")
        log(slot, "logged in -> Account Center")
        _BLOCKS[0] = 0
        if args.dry:
            have = P.existing_numbers(page, slot, run_dir)           # free: which accounts already carry a number
            log(slot, f"dry run: numbers on the account: {have if have else 'none'}")
            if have:
                mark_connected(aid, have[0], "existing")
                record(aid, email, rng, status="has_number", number=have[0])
                emit({"type": "otp_event", "kind": "result", "slot": slot, "email": email, "status": "has_number",
                      "number": have[0]})
                outcome["ok"] = True
                return
            if "two_factor" not in page.url:
                goto(page, TWOFA_URL)
                time.sleep(3)
            ok_screen = reach_phone_screen(page, slot, run_dir)
            log(slot, f"dry run: phone screen {'reached' if ok_screen else 'NOT reached'}")
            shot(page, slot, "dry_phone_screen", run_dir)
            if args.strip_cc:
                ok = set_country(page, args.strip_cc, slot, run_dir)
                log(slot, f"dry run: country picker +{args.strip_cc} -> {'OK' if ok else 'FAILED'}")
            log(slot, "dry run: reached the phone screen (no number requested)")
            record(aid, email, rng, status="dry_ok")
            emit({"type": "otp_event", "kind": "result", "slot": slot, "email": email, "status": "dry_ok"})
            outcome["ok"] = True
            return
        def on_step(name, **kw):
            if name == "dialog":
                return                                   # the board already shows "Account Center"
            if name == "number_ok":
                if not outcome.get("prot"):                 # a number is bought: no VPN swap may cut this account off
                    outcome["prot"] = True
                    vpn_rotate.protect(+1)
                emit({"type": "otp_event", "kind": "number", "slot": slot, "email": email, "range": kw.get("range"),
                      "number": kw.get("number")})
            else:
                step(slot, email, name, **kw)

        want_n = max(1, int(getattr(args, "numbers_per_account", 1) or 1))
        added = 0
        got_nums = []
        kws = dict(strip_cc=args.strip_cc, max_resend=args.max_resend, first_wait=args.first_wait,
                   resend_every=args.resend_every, timeout=args.timeout, confirm=not args.no_confirm,
                   precheck=True)
        attempts, max_attempts = 0, want_n + max(0, int(getattr(args, "retry_numbers", 2)))
        while added < want_n and attempts < max_attempts and not _stop.is_set():
            attempts += 1
            res = P.add_number_flow(page, zx, [rng], slot, run_dir, on_step=on_step, **kws)
            if hasattr(zx, "done") and res.get("number"):
                zx.done(res["number"])                # bulk: a batch closes only when all its numbers are finished
            if res.get("status") in ("connected", "otp", "has_number"):
                if res.get("status") == "has_number":
                    added += 1
                    break
                added += 1
                got_nums.append(res.get("number", ""))
                log(slot, f"number {added}/{want_n} added ({res.get('number')})")
                if added >= want_n:
                    break
            elif res.get("status") == "no_otp" and attempts < max_attempts:
                # a dead number: drop it and try the NEXT number on the same account (no waiting on it any longer)
                log(slot, f"no OTP for {res.get('number')} — next number ({attempts}/{max_attempts})")
            else:
                log(slot, f"stop after {added} number(s): {res.get('status')} {res.get('note','')}")
                break
            # reload the 2FA page so the next add starts clean
            try:
                page.goto(P.TWOFA_URL, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(2500)
            except Exception:  # noqa: BLE001
                pass
            kws["precheck"] = False
        if added:
            res = {"status": "connected", "number": (got_nums[-1] if got_nums else res.get("number", "")), "range": rng, "added": added,
                   "numbers": got_nums}
        if added >= want_n:
            res["status"] = "connected"
        st, full = res["status"], res.get("number", "")
        if st in ("connected", "otp", "has_number"):
            outcome["ok"] = True
        if st == "has_number":                                  # found on Contact info: flag it, buy nothing
            mark_connected(aid, full, "existing")
            record(aid, email, rng, status="has_number", number=full)
            emit({"type": "otp_event", "kind": "result", "slot": slot, "email": email, "status": "has_number",
                  "number": full})
            return
        if st == "connected":
            log(slot, f"number {full} connected to {email}")
            mark_connected(aid, full, rng)
        if st in ("connected", "otp"):
            record(aid, email, rng, status=st, number=full, otp=res.get("otp"), secs=res.get("secs"),
                   resends=res.get("resends"))
            emit({"type": "otp_event", "kind": "otp", "slot": slot, "email": email, "range": rng, "number": full,
                  "code": res.get("otp"), "secs": res.get("secs"), "resends": res.get("resends")})
            if st == "connected":
                emit({"type": "otp_event", "kind": "result", "slot": slot, "email": email, "status": "connected",
                      "range": rng, "secs": res.get("secs"), "number": full})
        else:
            record(aid, email, rng, status=st, number=full, secs=res.get("secs"), resends=res.get("resends"),
                   note=res.get("note", ""))
            emit({"type": "otp_event", "kind": "result", "slot": slot, "email": email, "status": st,
                  "range": rng, "secs": res.get("secs"), "note": res.get("note", "")})
    except HasNumber as hn:
        masked = str(hn)
        log(slot, f"Meta wants an SMS code to {masked} — a number is already on this account")
        mark_connected(aid, masked, "existing")
        record(aid, email, rng, status="has_number", number=masked)
        emit({"type": "otp_event", "kind": "result", "slot": slot, "email": email, "status": "has_number", "number": masked})
    except Exception as e:  # noqa: BLE001
        denied = "Access Denied" in str(e) or "Temporarily Blocked" in str(e)
        outcome["error"] = str(e)
        if denied:
            _BLOCKS[0] += 1
        log(slot, f"error: {e}")
        record(aid, email, rng, status="error", note=str(e)[:200])
        emit({"type": "otp_event", "kind": "result", "slot": slot, "email": email, "status": "error", "note": str(e)[:200]})
    finally:
        for c in (ctx, browser):
            try:
                if c:
                    c.close()
            except Exception:  # noqa: BLE001
                pass
        shutil.rmtree(tmp, ignore_errors=True)
        log(slot, f"done in {time.time() - t0:.0f}s")
        if denied:
            if vpn_rotate.enabled():
                # The block follows the exit IP, not the account (the saved session did not
                # reach Account Center either): swap servers and carry on instead of burning
                # the rest of the run on the same wall.
                vpn_rotate.request_swap("Meta login blocked (OTP Lab)", log=lambda m: log(slot, m))
                log(slot, "VPN swap queued — the next account starts on a new exit IP")
                _BLOCKS[0] = 0
            elif _BLOCKS[0] >= MAX_BLOCKS:
                log(slot, f"Meta blocked {_BLOCKS[0]} logins in a row — stopping the run (wait a while, then use fewer workers)")
                _stop.set()
            else:
                log(slot, f"blocked by Meta ({_BLOCKS[0]}/{MAX_BLOCKS}) — pausing 20s, then the next account")
                _stop.wait(20)


_ACTIVE: set = set()                     # account ids being worked on right now (follow mode: "idle" = queue empty + none active)
RETRY_STATUSES = ("no_otp", "login_failed", "error", "phone_failed")   # ended without a number: worth another go when idle
MAX_TRIES = 3                            # per account, per run


def worker(slot: int, q: "queue.Queue", args, zx, ranges, rr) -> None:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        while not _stop.is_set():
            try:
                acct = q.get_nowait()
            except queue.Empty:
                if not args.follow:
                    return
                _stop.wait(3)
                continue
            _ACTIVE.add(acct["id"])
            try:
                run_account(slot, acct, args, zx, pw, ranges, rr)
            finally:
                _ACTIVE.discard(acct["id"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", default="")
    ap.add_argument("--count", type=int, default=0)
    ap.add_argument("--ranges", default="")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--max-resend", dest="max_resend", type=int, default=20)
    ap.add_argument("--first-wait", dest="first_wait", type=float, default=25)
    ap.add_argument("--resend-every", dest="resend_every", type=float, default=20)
    ap.add_argument("--timeout", type=float, default=240)
    ap.add_argument("--strip-cc", dest="strip_cc", default="", help="country code removed from the number before typing")
    ap.add_argument("--browser", choices=["solver", "chrome", "edge"], default="solver",
                    help="solver = bundled Chromium + captcha extension (passes human checks); chrome / edge = the real browser")
    ap.add_argument("--no-confirm", dest="no_confirm", action="store_true",
                    help="only collect the SMS code; do not type it into Meta")
    ap.add_argument("--include-connected", dest="include_connected", action="store_true",
                    help="also take accounts that already have a number (default: only accounts WITHOUT one)")
    ap.add_argument("--retry", action="store_true", help="include accounts already tested")
    ap.add_argument("--follow", action="store_true",
                    help="keep running: take new Meta-list accounts without a number as the Meta Creator saves them")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--dry", action="store_true", help="login + reach the phone screen, request no number")
    ap.add_argument("--nord-rotate", action="store_true",
                    help="rotate the NordVPN server when Meta blocks the login (needs the NordVPN CLI)")
    ap.add_argument("--source", choices=["zenex", "tg"], default="zenex",
                    help="number provider: zenex (panel API) or tg (AZ bot numbers + OTP)")
    ap.add_argument("--tg-session", default="all", help="MTProto session(s) that own the bot: all | tg_1,tg_2")
    ap.add_argument("--tg-mode", choices=["get", "bulk"], default="get", help="how numbers are pulled")
    ap.add_argument("--tg-count", type=int, default=1, help="numbers per request (bulk: 5-20)")
    ap.add_argument("--tg-numbers", default="", help="explicit numbers to use (comma/space) instead of buying")
    ap.add_argument("--tg-consume", action="store_true", help="press Used All when the run finishes")
    ap.add_argument("--desktop", action="store_true",
                    help="desktop browser (desktop UA + normal window, no mobile emulation) like OTP Lab v2")
    ap.add_argument("--retry-numbers", type=int, default=2,
                    help="extra numbers to try on the same account when one gets no OTP")
    ap.add_argument("--final-grace", type=float, default=0.0,
                    help="seconds to wait after the LAST resend before dropping the number (0 = module default)")
    ap.add_argument("--numbers-per-account", type=int, default=1,
                    help="add up to N numbers to the SAME Meta account (stops on throttle/no-OTP)")
    ap.add_argument("--proton-rotate", action="store_true",
                    help="rotate the ProtonVPN server when Meta blocks the login (one tunnel at a time)")
    ap.add_argument("--vpn-country", default="",
                    help="limit the rotate pool to these ISO-2 codes (the selected number ranges' country)")
    args = ap.parse_args()
    args.run_id = time.strftime("%Y%m%d_%H%M%S")

    os.environ["VPN_ROLE"] = "otp"                       # the Meta creator has priority on the shared tunnel
    if args.nord_rotate and args.proton_rotate:
        ap.error("--nord-rotate and --proton-rotate cannot be combined (one system-wide tunnel)")
    if args.nord_rotate:
        os.environ["NORD_ROTATE"] = "1"
        os.environ["VPN_PROVIDER"] = "nord"
    elif args.proton_rotate:
        os.environ["PROTON_ROTATE"] = "1"
        os.environ["VPN_PROVIDER"] = "proton"
    vpn_countries = ",".join(dict.fromkeys(
        c.strip().upper() for c in str(args.vpn_country or "").split(",")
        if len(c.strip()) == 2 and c.strip().isalpha()))
    if vpn_countries:
        os.environ["VPN_COUNTRY"] = vpn_countries
    if args.nord_rotate or args.proton_rotate:
        vpn_rotate.prepare(log=lambda m: print(m, flush=True))

    ranges = [r for r in args.ranges.split(",") if r.strip()]
    if args.final_grace > 0:
        P.FINAL_GRACE_S = args.final_grace
    zx = None
    if not args.dry:
        if args.source == "tg":
            from tg_numbers import TgNumbers
            zx = TgNumbers(session=args.tg_session, mode=args.tg_mode, count=args.tg_count,
                           preload=args.tg_numbers, log=lambda m: print(m, flush=True))
            if not ranges:
                ranges = ["tg"]
            if not args.strip_cc:
                args.strip_cc = zx._prefix()          # "tg" has no dial code: take it from the bot country (Italy -> 39)
                print(f"[tg] country code {args.strip_cc or '?'} (strip + dialog country)", flush=True)
        else:
            if not ranges:
                print("no ranges selected", flush=True)
                return 1
            key = os.environ.get("ZENEX_KEY", "")
            if not key:
                print("no Zenex key set", flush=True)
                return 1
            from emu.zenex import Zenex
            zx = Zenex(key)
    elif not ranges:
        ranges = ["dry"]

    pool = meta_list()
    if not args.include_connected:
        have = [a for a in pool if a["connected"]]
        pool = [a for a in pool if not a["connected"]]                # only accounts without a number
        if have:
            print(f"skipping {len(have)} account(s) that already have a number", flush=True)
    want = {x for x in args.ids.split(",") if x}
    done = {k for k, v in _load()["accounts"].items() if v.get("status") in ("otp", "no_otp", "connected", "has_number")}
    if want:
        pool = [a for a in pool if a["id"] in want]
    elif not args.retry:
        pool = [a for a in pool if a["id"] not in done]
    if args.count:
        pool = pool[:args.count]
    if not pool and not args.follow:
        print("no Meta-list accounts to test", flush=True)
        return 0
    q: "queue.Queue" = queue.Queue()
    for a in pool:
        q.put(a)
    emit({"type": "otp_event", "kind": "run", "accounts": len(pool), "ranges": ranges, "workers": args.workers})
    log(0, f"{len(pool)} account(s), {len(ranges)} range(s), {args.workers} worker(s)")
    rr = [0]
    if args.follow and not want:
        queued = {a["id"] for a in pool}
        tries = {a["id"]: 1 for a in pool}
        def feeder() -> None:
            while not _stop.is_set():
                _stop.wait(15)
                try:
                    res = _load()["accounts"]
                    dn = {k for k, v in res.items() if v.get("status") in ("otp", "no_otp", "connected", "has_number")}
                    added = 0
                    listing = meta_list()
                    for a in listing:
                        if a["id"] in queued or (a["connected"] and not args.include_connected) or (a["id"] in dn and not args.retry):
                            continue
                        queued.add(a["id"])
                        tries[a["id"]] = 1
                        q.put(a)
                        added += 1
                        log(0, f"follow: new account {a['email']}")
                    if not added and q.empty() and not _ACTIVE:       # nothing new and nobody busy: give the failed ones another go
                        for a in listing:
                            if a["connected"] or res.get(a["id"], {}).get("status") not in RETRY_STATUSES:
                                continue
                            if tries.get(a["id"], 1) >= MAX_TRIES:
                                continue
                            tries[a["id"]] = tries.get(a["id"], 1) + 1
                            q.put(a)
                            log(0, f"follow: retrying {a['email']} (try {tries[a['id']]}/{MAX_TRIES})")
                except Exception as e:  # noqa: BLE001
                    print(f"[otp] follow poll failed: {e}", flush=True)
        threading.Thread(target=feeder, daemon=True).start()
        log(0, "follow mode: waiting for new Meta-list accounts without a number (stop to end)")
    ts = [threading.Thread(target=worker, args=(i + 1, q, args, zx, ranges, rr), daemon=True)
          for i in range(max(1, min(args.workers, 10)))]
    for t in ts:
        t.start()
    try:
        for t in ts:
            while t.is_alive():
                t.join(0.5)
    except KeyboardInterrupt:
        _stop.set()
    # release the TG batch so the next run is not blocked by "pending numbers"
    if args.source == "tg" and (args.tg_consume or args.tg_mode == "bulk") and zx is not None and hasattr(zx, "release_batch"):
        try:
            done = zx.release_batch()
            print(f"[tg] Used All -> {done}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[tg] Used All failed: {e}", flush=True)
    emit({"type": "otp_event", "kind": "finished"})
    return 0


if __name__ == "__main__":
    import signal
    def _on_term(*_):
        print("[otp] stop requested (SIGTERM from the dashboard Stop button) — finishing the current step", flush=True)
        _stop.set()
    signal.signal(signal.SIGTERM, _on_term)
    sys.exit(main())
