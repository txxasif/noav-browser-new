#!/usr/bin/env python3
"""run_igv2.py — IG Creator v2 worker: Meta list -> emulator onboarding -> cookies.

Loop (per slot):
  1. store.pop_meta_list_account()  (FIFO claim, crash-safe via Submitting_MetaCookie)
  2. emu hygiene + native-app onboarding (no phone wall on the app surface)
  3. cookie mint (host-browser login with the SAME creds -> sessionid header)
  4. store.save_igv2_result() -> platform Meta+Instagram, status Created,
     cookies banked -> usable later by the TG cookie tasks (pool drain).

Failures:
  * UsernameTaken / wall / dead session -> mark Failed-ish via
    store.mark_meta_list_challenged() (bounded retries, set-aside not purge)
    ... except UsernameTaken which pops a FRESH Meta account and retries the
    username step logic is per-account, so a taken handle fails THIS account:
    mark challenged as well (a new Meta + new TG login is the retry path).
  * ChallengeRequired at mint -> mark challenged (cookies stay empty).
  * No accounts left -> clean idle exit 0.

Protocol: __EVENT__ JSON lines for the dashboard SSE
  {"type": "slot_event", "slot_id": N, "status": "...", "detail": "..."}
  {"type": "account_created", ...} on success (route igv2).
Exit codes: 0 target reached / clean idle, 1 fatal error, 2 no emulator.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time

AI_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AI_DIR)

import store  # noqa: E402
from emu.adb import ChallengeRequired, DeadSession, Device, EmuError, PhoneWall, UsernameTaken  # noqa: E402
from emu.cookies import mint_web_cookies  # noqa: E402
from emu.flow import Onboarder  # noqa: E402


def emit(obj: dict) -> None:
    print("__EVENT__" + json.dumps(obj), flush=True)


def log(slot_id: int, msg: str) -> None:
    print(f"[igv2:{slot_id}] {msg}", flush=True)


def pick_username(rec: dict, attempt: int = 0) -> str:
    base = (rec.get("username") or rec.get("instagram_username") or "").strip().replace(" ", "")
    if not base:
        base = "user" + str(int(time.time()))[-6:]
    if attempt > 0:
        base = (base[:20] + str(attempt))[:30]
    return base


_AR_NAMES = ("Amara Diallo", "Sara Ben Ali", "Youssef Karim", "Nadia Haddad",
             "Omar Farouk", "Lina Mansour", "Karim Aziz", "Rania Saleh")


def _rand_password(n: int = 11) -> str:
    import random
    import string
    alphabet = string.ascii_letters + string.digits
    while True:
        pw = "".join(random.choice(alphabet) for _ in range(n))
        if any(c.islower() for c in pw) and any(c.isupper() for c in pw) \
                and any(c.isdigit() for c in pw):
            return pw


CODE_WAIT = int(os.environ.get("IGV2_CODE_WAIT", "50"))        # no mail by then = bad domain/route: next try


def _grabmail_code(email: str, timeout_s: int = CODE_WAIT):
    """Poll the grabmail inbox for the Instagram 6-digit OTP."""
    import re as _re
    from core.grabmail_api import list_messages
    end = time.time() + timeout_s
    while time.time() < end:
        try:
            msgs = list_messages(email)
        except Exception:
            msgs = []
        for m in msgs:
            blob = " ".join(str(v) for v in m.values())
            if _re.search(r"instagram|meta", blob, _re.I):
                codes = _re.findall(r"\b(\d{6})\b", blob)
                if codes:
                    return codes[0]
        time.sleep(1.5)
    return ""


def _now_iso() -> str:
    """UTC timestamp (grabmail 'ts' format) — only mail newer than this counts as the login code."""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 60))


def _grabmail_login_code(email: str, since_iso: str = "", timeout_s: int = 90):
    """6-digit code of the NEWEST Meta/Instagram 'verify your profile' mail (web-login challenge).

    The list view carries no body — read each message; the code is the lone number inside a tag
    (>123456<), which skips CSS colours and tracking ids."""
    import re as _re
    from core.grabmail_api import list_messages, read_message, body_text
    end = time.time() + timeout_s
    while time.time() < end:
        try:
            msgs = sorted(list_messages(email) or [], key=lambda m: m.get("ts", ""), reverse=True)
            for m in msgs[:3]:
                if since_iso and m.get("ts", "") < since_iso:
                    continue
                t = body_text(read_message(email, m["id"]))
                c = _re.findall(r">\s*(\d{6})\s*<", t) or _re.findall(r"\b(\d{6})\b", str(m.get("subject", "")))
                if c:
                    return c[0]
        except Exception:
            pass
        time.sleep(2.0)
    return ""


_PRIYO_USED: dict = {}


def _priyo_code(email: str, timeout_s: int = CODE_WAIT):
    """Signup OTP from a priyo.email inbox (remembered so the later web-login code is a different one)."""
    from core import priyo_api
    c = priyo_api.wait_code(email, timeout_s)
    if c:
        _PRIYO_USED.setdefault(email, set()).add(c)
    return c


def _priyo_login_code(email: str, since_iso: str = "", timeout_s: int = 90):
    from core import priyo_api
    # the signup mail's subject is '<code> is your Instagram code'; the web-login mail is a different one
    return priyo_api.wait_code(email, timeout_s, exclude=_PRIYO_USED.get(email, ()), skip_subject=r"is your Instagram code")


def _login_code_fn(provider: str):
    return _priyo_login_code if provider == "priyo" else _grabmail_login_code


def _mailtm_code(email: str, timeout_s: int = 150):
    """Poll the mail.tm inbox for the Instagram 6-digit OTP."""
    import re as _re
    from core.mailtm_api import list_messages
    end = time.time() + timeout_s
    while time.time() < end:
        try:
            msgs = list_messages(email)
        except Exception:
            msgs = []
        for m in msgs:
            blob = " ".join(str(v) for v in m.values())
            if _re.search(r"instagram|meta", blob, _re.I):
                codes = _re.findall(r"\b(\d{6})\b", blob)
                if codes:
                    return codes[0]
        time.sleep(1.5)
    return ""


def _load_proxies() -> list:
    """Upstream HTTP proxies for the fallback route: env IGV2_PROXIES (';' separated
    ``host:port:user:pass``) or one per line in data/igv2_proxies.txt."""
    from emu.proxy_relay import parse
    raw = os.environ.get("IGV2_PROXIES", "")
    lines = [x for x in raw.split(";") if x.strip()]
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "igv2_proxies.txt")
    if not lines and os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            lines = [ln.strip() for ln in fh if ln.strip() and not ln.startswith("#")]
    out = []
    for ln in lines:
        try:
            out.append(parse(ln))
        except Exception:
            pass
    return out


def _bank(slot_id: int, res: dict, display: str, cookie: str, via: str) -> str:
    handle = res.get("handle")
    email, password = res["email"], res["password"]
    rec = store.add({
        "target": "Meta",
        "platform": "Meta+Instagram",
        "status": "Created",
        "email": email,
        "password": password,
        "meta_password": password,
        "name": display,
        "username": handle,
        "instagram_username": handle,
        "cookies": cookie,
        "mail_provider": os.environ.get("IGV2_MAIL", "grabmail"),
        # Keeps the inbox readable for the 2FA / email-link drains. Unknown TOP-LEVEL keys are
        # what db.row_from_dict folds into the `extra` column — a nested "extra" dict is dropped.
        "mail_tokens": {"grabmail_email": email}, "igv2_route": res.get("route"),
        "igv2_via": via,
    })
    try:
        store.save_igv2_result(rec["id"], handle, cookie)
    except Exception:
        pass
    log(slot_id, f"BANKED @{handle} via {via}/{res.get('route')} ({len(cookie)}-char cookie) id={rec.get('id')}")
    emit({"type": "slot_event", "slot_id": slot_id, "status": "submitted",
          "detail": f"@{handle} banked ({len(cookie)}-char cookies, {via})"})
    emit({"type": "account_created", "pipeline": "meta", "engine": "igv2", "route": "igv2",
          "slot_id": slot_id, "account_id": rec.get("id"), "username": handle})
    return "banked"


def _park(slot_id: int, res: dict, display: str) -> str:
    """An account under appeal exists but has no web session yet (its profile is hidden, the
    web login says "user not found"). Keep EVERYTHING needed to finish it later as a resting
    Meta-list row — it is not an IG-list account until it has cookies (store rule)."""
    handle = res.get("handle")
    rec = store.add({
        "target": "Meta", "platform": "Meta", "status": "Needs_Rest",
        "email": res["email"], "password": res["password"], "meta_password": res["password"],
        "name": display, "username": handle, "instagram_username": handle,
        "cookies": "", "mail_provider": os.environ.get("IGV2_MAIL", "grabmail"),
        "mail_tokens": {"grabmail_email": res["email"]},
        "igv2_lang": res.get("lang", "ar"), "igv2_appeal_at": int(time.time()), "igv2_route": res.get("route"),
        **({"id": res["id"]} if res.get("id") else {}),
    })
    log(slot_id, f"PARKED @{handle} (under appeal) — revisit with --mode revisit in ~1h, id={rec.get('id')}")
    emit({"type": "slot_event", "slot_id": slot_id, "status": "submitted",
          "detail": f"@{handle} parked (appeal) — cookies after the review"})
    return "parked"


def revisit_cycle(slot_id: int, serial: str, art_root: str) -> str:
    """Finish parked (appeal) accounts whose review window has passed: fresh identity + route,
    web login (emailed code handled from the stored inbox), cookies -> IG list."""
    from emu import ar_browser
    from emu import igv2_try as T

    L = lambda m: log(slot_id, m)  # noqa: E731
    wait_s = int(os.environ.get("IGV2_REVISIT_AFTER", "3600"))
    now = time.time()
    due = [r for r in store.list_all()
           if r.get("status") == "Needs_Rest" and r.get("igv2_appeal_at")
           and now - float(r["igv2_appeal_at"]) >= wait_s]
    if not due:
        L("no parked accounts are due yet")
        return "idle"
    from emu import proxy_pool as PP
    rec = due[0]
    lang = rec.get("igv2_lang") or "ar"
    proxy, wait = PP.pick()
    route = "proxy" if proxy else "direct"
    if proxy and wait:
        L(f"every proxy is cooling — waiting {min(wait, 900)}s")
        time.sleep(min(wait, 900))
    handle = rec.get("instagram_username") or rec.get("username")
    email = ((rec.get("mail_tokens") or {}).get("grabmail_email")) or rec.get("email")
    L(f"revisit @{handle} ({lang}) via {route}")
    rs, done = None, False
    try:
        rs, _ = T.prep(serial, route, L, proxy=proxy, lang=lang)
        got = ar_browser.login_and_export(
            Device(serial), handle, rec.get("password") or "", log=L, timeout_s=170,
            code_fetcher=lambda: _login_code_fn(rec.get("mail_provider") or "grabmail")(email, _now_iso()))
        done = True
    except Exception as exc:  # noqa: BLE001
        L(f"revisit failed: {type(exc).__name__}: {exc}")
        return "dead"
    finally:
        if rs is not None:
            rs.down()
            if proxy and proxy.get("id"):
                PP.record(proxy["id"], "banked" if done else "dead", rs.bytes_used)
    jar = dict(p.strip().split("=", 1) for p in got["cookie"].split(";") if "=" in p)
    got["cookie"] = "; ".join(f"{k}={jar[k]}" for k in ("datr", "ig_did", "sessionid", "ds_user_id", "rur") if jar.get(k))
    store.save_igv2_result(rec["id"], handle, got["cookie"])
    try:
        store.update_account(rec["id"], {"cookies": got["cookie"]})
    except Exception:
        pass
    L(f"BANKED @{handle} after the review ({len(got['cookie'])}-char cookie)")
    return "banked"


def ar_cycle(slot_id: int, serial: str, art_root: str, lang: str = "ar") -> str:
    """Arabic creator: tries until one account is banked.

    Per try (see emu.igv2_try): NEW device identity -> pack-preserving IG reset ->
    route (WARP first, the attached proxy after IGV2_WARP_TRIES failures) ->
    Arabic email signup -> image captcha ->
        restored/home .... cookie from the app jar                 => bank
        appeal / review .. browser login, approve in app, cookies  => bank
        phone wall ....... dead end, rotate and retry
        pre-block ........ burn identity+route, rotate and retry
    """
    import random
    from emu import igv2_try as T
    provider = os.environ.get("IGV2_MAIL", "grabmail")
    if provider == "mailtm":
        from core.mailtm_api import create_inbox
        code_for = lambda em: (lambda: _mailtm_code(em))  # noqa: E731
    elif provider == "priyo":
        from core.priyo_api import create_inbox
        code_for = lambda em: (lambda: _priyo_code(em))  # noqa: E731
    else:
        from core.grabmail_api import create_inbox
        code_for = lambda em: (lambda: _grabmail_code(em))  # noqa: E731

    L = lambda m: log(slot_id, m)  # noqa: E731
    dev = Device(serial)
    if not dev.ensure_up(log=L):
        L(f"emulator {serial} not reachable — nothing to do")
        return 'unavailable'

    from emu import proxy_pool as PP
    env_lines = os.environ.get("IGV2_PROXIES", "")
    if env_lines.strip():
        PP.add_lines(env_lines)                   # IGV2_PROXIES feeds the same pool the dashboard edits
    for r in PP.public():
        if r["status"] == "unknown":
            L(f"probing new proxy {r['host']} …")
            PP.probe(r["id"])
    usable = [r for r in PP.public() if r["status"] in PP.USABLE]
    L(f"proxy pool: {len(usable)}/{len(PP.public())} usable")
    plan = T.routes({"pool": True} if usable else None)

    def make_account() -> dict:
        email = create_inbox()
        if not email:
            raise RuntimeError("grabmail returned no address")
        return {"email": email, "password": _rand_password(),
                "display": random.choice(_AR_NAMES),
                "username": "amara_" + str(int(time.time()))[-5:] + random.choice("abcdefghjkmnpqrstuvwxyz")}

    early_fail = 0                                   # consecutive tries that died BEFORE the captcha
    for n, route in enumerate(plan, 1):
        if early_fail >= 2:                          # IG is throttling signups: back off, don't burn identities
            pause = min(1800, 240 * 2 ** (early_fail - 2))
            L(f"throttled ({early_fail} early failures in a row) — backing off {pause}s")
            time.sleep(pause)
        proxy = None
        if route == "proxy":
            proxy, wait = PP.pick()
            if proxy is None:
                L("no usable proxy left in the pool — skipping the proxy route")
                continue
            if wait:
                wait = min(wait, 1800)
                L(f"every usable proxy is cooling — waiting {wait}s for {proxy['host']}")
                time.sleep(wait)
            L(f"proxy {proxy['host']} ({proxy['id']}) picked by the smart distributor")
        L(f"try {n}/{len(plan)} route={route}")
        emit({"type": "slot_event", "slot_id": slot_id, "status": "start",
              "detail": f"{'russian' if lang == 'ru' else 'arabic'} try {n}/{len(plan)} via {route}"})
        try:
            res = T.attempt(serial, route, make_account,
                            code_for, L, art_root, proxy=proxy, lang=lang,
                            login_fetcher_for=lambda em: (lambda: _login_code_fn(provider)(em, _now_iso())))
        except Exception as exc:  # noqa: BLE001
            L(f"try {n} crashed: {type(exc).__name__}: {exc}")
            early_fail += 1
            continue
        status = res.get("status")
        if status in ("preblock", "no_email_code", "no_login_screen"):
            early_fail += 1
        else:
            early_fail = 0                           # reached the captcha or beyond: not throttled
        L(f"try {n} outcome={status}: {res.get('detail')}")
        display = res.get("display") or ""
        if status == "banked":
            return _bank(slot_id, res, display, res["cookie"], res.get("via", "app"))
        if status == "preblock" and route != "proxy":
            # "we limit how often you can sign up": hammering the next identity straight away
            # only deepens the limit — cool off first (IGV2_PREBLOCK_COOLDOWN seconds). On the
            # proxy route the pool puts that proxy to sleep instead and the next try uses another.
            cool = int(os.environ.get("IGV2_PREBLOCK_COOLDOWN", "120"))
            L(f"rate-limited — cooling off {cool}s before the next identity")
            time.sleep(cool)
        if status in ("appeal", "no_cookie") and res.get("handle"):
            return _park(slot_id, res, display)
        # phone / preblock / dead -> next identity

    L("all tries exhausted")
    emit({"type": "slot_event", "slot_id": slot_id, "status": "failed",
          "detail": f"no account banked after {len(plan)} tries"})
    return "dead"


def cycle_once(slot_id: int, serial: str, headless: bool, art_root: str, mode: str = "app") -> str:
    """One account end-to-end.

    Returns "banked" (cookies stored), "dead" (human check — the row was
    removed from the Meta list) or "idle" (nothing left to do).
    """
    # Pre-flight BEFORE claiming: a dead serial must not burn a Meta account.
    _probe = Device(serial)
    if not _probe.ensure_up(log=lambda m: log(slot_id, m)):
        log(slot_id, f"emulator {serial} not reachable (adb) — not claiming an account")
        return 'unavailable'

    # --- arabic mode: create the IG account itself (no Meta list needed) ---
    if mode in ("ar", "ru"):
        return ar_cycle(slot_id, serial, art_root, lang=mode)
    if mode == "revisit":
        return revisit_cycle(slot_id, serial, art_root)

    rec = store.pop_meta_list_account()
    if not rec:
        log(slot_id, "meta list empty — idle")
        return 'idle'
    rec_id = rec.get("id")
    email = rec.get("email") or ""
    password = (rec.get("meta_password") or rec.get("password") or "")
    display = (rec.get("name") or "Alex Smith").strip() or "Alex Smith"
    emit({"type": "slot_event", "slot_id": slot_id, "status": "start",
          "detail": f"claimed {rec_id} ({email[:3]}***)"})
    if not email or not password:
        log(slot_id, f"{rec_id}: missing email/password — set aside")
        store.mark_meta_list_challenged(rec_id)
        emit({"type": "slot_event", "slot_id": slot_id, "status": "failed",
              "detail": "missing creds"})
        return 'dead'

    art_dir = os.path.join(art_root, f"igv2_{rec_id}_{int(time.time())}")
    dev = Device(serial)

    # Derived BEFORE the mode branches: the web path needs it, and defining it
    # after them raised "cannot access local variable 'username'" on every run.
    username = pick_username(rec)

    # --- web-only mode: the browser creates the profile AND mints the cookie ---
    if mode == "web":
        from emu import webjoin as _wj
        log(slot_id, "web mode: browser-only join")
        try:
            res = _wj.run(dev, email, password, display, username,
                          mailbox_email=email, log=lambda m: log(slot_id, m))
        except Exception as exc:  # noqa: BLE001
            res = {"status": "error", "detail": str(exc)[:140], "cookie": "", "handle": username}
        if res.get("status") == "banked":
            store.save_igv2_result(rec_id, res.get("handle") or username, res["cookie"])
            emit({"type": "slot_event", "slot_id": slot_id, "status": "submitted",
                  "detail": f"@{res.get('handle')} banked ({len(res['cookie'])}-char cookies)"})
            emit({"type": "account_created", "pipeline": "meta", "engine": "igv2",
                  "route": "igv2", "slot_id": slot_id, "account_id": rec_id,
                  "username": res.get("handle") or username})
            return "banked"
        if res.get("status") == "human_check":
            log(slot_id, f"human check — DEAD END, removing from Meta list")
            store.remove_meta_list_account(rec_id, reason="human_check_webjoin")
            emit({"type": "slot_event", "slot_id": slot_id, "status": "dead",
                  "detail": res.get("detail", "human check")[:120]})
            return "dead"
        log(slot_id, f"web join failed: {res.get('detail')} — set aside")
        store.mark_meta_list_challenged(rec_id)
        return "dead"
    dev.connect()
    ob = Onboarder(dev, log=lambda m: log(slot_id, m), art_dir=art_dir)
    handle = username
    try:
        handle = ob.run(email, password, display, username)
    except ChallengeRequired as exc:
        # DEAD END (user rule 2026-10-19): a human-check interstitial on the join
        # means the account is burned — mark dead, never retry it.
        log(slot_id, f"human check ({exc}) — DEAD END, removing from Meta list")
        store.remove_meta_list_account(rec_id, reason="human_check_on_join")
        emit({"type": "slot_event", "slot_id": slot_id, "status": "dead",
              "detail": f"human check: {str(exc)[:120]}"})
        return 'dead'
    except UsernameTaken as exc:
        log(slot_id, f"username taken ({exc.bad_login}) — set aside")
        store.mark_meta_list_challenged(rec_id)
        emit({"type": "slot_event", "slot_id": slot_id, "status": "failed",
              "detail": "username taken"})
        return 'dead'
    except (PhoneWall, DeadSession) as exc:
        log(slot_id, f"{type(exc).__name__}: {exc} — set aside")
        store.mark_meta_list_challenged(rec_id)
        emit({"type": "slot_event", "slot_id": slot_id, "status": "failed",
              "detail": str(exc)[:160]})
        return 'dead'
    except EmuError as exc:
        log(slot_id, f"onboarding failed: {exc} — set aside")
        store.mark_meta_list_challenged(rec_id)
        emit({"type": "slot_event", "slot_id": slot_id, "status": "failed",
              "detail": str(exc)[:160]})
        return 'dead'

    # --- app -> logout -> browser -> cookies (modes "app" and "both") ---
    # The working sequence (verified live): onboard in the app, SIGN OUT of the
    # app, then log into instagram.com in the device browser on the same device.
    # The browser login then completes without any OTP/approval.
    if mode in ("app", "both"):
        from emu import webjoin as _wj
        log(slot_id, f"browser cookie mint for @{handle}: logging out of the app first")
        try:
            _wj.logout_app(dev, log=lambda m: log(slot_id, m))
        except Exception as exc:  # noqa: BLE001
            log(slot_id, f"logout step failed: {exc}")
        try:
            res = _wj.run_login_only(dev, email, password, mailbox_email=email,
                                     log=lambda m: log(slot_id, m))
        except Exception as exc:  # noqa: BLE001
            res = {"status": "error", "cookie": "", "detail": str(exc)[:120]}
        if res.get("status") == "banked":
            store.save_igv2_result(rec_id, handle, res["cookie"])
            emit({"type": "slot_event", "slot_id": slot_id, "status": "submitted",
                  "detail": f"@{handle} banked ({len(res['cookie'])}-char cookies)"})
            emit({"type": "account_created", "pipeline": "meta", "engine": "igv2",
                  "route": "igv2", "slot_id": slot_id, "account_id": rec_id,
                  "username": handle})
            return "banked"
        if res.get("status") == "human_check":
            log(slot_id, "browser human check — profile exists, no cookies (set aside)")
            store.save_igv2_result(rec_id, handle, "")
            emit({"type": "slot_event", "slot_id": slot_id, "status": "no-cookies",
                  "detail": f"@{handle} joined in app, browser blocked"})
            return "partial"
        log(slot_id, f"browser mint failed ({res.get('detail')}) — set aside, no cookies")
        store.save_igv2_result(rec_id, handle, "")
        emit({"type": "slot_event", "slot_id": slot_id, "status": "no-cookies",
              "detail": res.get("detail", "")[:120]})
        return "partial"

    # Cookies: the APP holds none (encrypted mobile token only), so log into
    # the in-device BROWSER with the same creds and read its SQLite cookie
    # store (sessionid/csrftoken/ds_user_id). Host-browser mint is the fallback.
    from emu import browser as emu_browser
    try:
        emu_browser.clear_cookies(dev)
        emu_browser.browser_login(dev, email, password, log=lambda m: log(slot_id, m))
        emu_browser.join_if_needed(dev, display, handle,
                                   log=lambda m: log(slot_id, m))
        header = emu_browser.export_cookies(dev, log=lambda m: log(slot_id, m))
    except ChallengeRequired as exc:
        log(slot_id, f"browser human check ({exc}) — DEAD END, removing from Meta list")
        store.remove_meta_list_account(rec_id, reason="human_check_browser")
        emit({"type": "slot_event", "slot_id": slot_id, "status": "dead",
              "detail": f"browser human check: {str(exc)[:120]}"})
        return 'dead'
    except EmuError as dev_exc:
        log(slot_id, f"device-browser cookies failed ({dev_exc}); trying host mint")
        try:
            header = mint_web_cookies(email, password, handle,
                                      log=lambda m: log(slot_id, m), headless=headless)
        except ChallengeRequired as exc:
            log(slot_id, f"mint challenged ({exc}) — DEAD END, removing from Meta list")
            store.remove_meta_list_account(rec_id, reason="human_check_mint")
            emit({"type": "slot_event", "slot_id": slot_id, "status": "dead",
                  "detail": f"mint human check: {str(exc)[:120]}"})
            return 'dead'
        except EmuError as exc:
            log(slot_id, f"mint failed ({exc}) — set aside, no cookies")
            store.save_igv2_result(rec_id, handle, "")
            emit({"type": "slot_event", "slot_id": slot_id, "status": "no-cookies",
                  "detail": f"@{handle} created, cookies failed: {str(exc)[:100]}"})
            return 'dead'

    store.save_igv2_result(rec_id, handle, header)
    emit({"type": "slot_event", "slot_id": slot_id, "status": "submitted",
          "detail": f"@{handle} banked ({len(header)}-char cookies)"})
    emit({"type": "account_created", "pipeline": "meta", "engine": "igv2",
          "route": "igv2", "slot_id": slot_id, "account_id": rec_id,
          "username": handle})
    return 'banked'


def slot_loop(slot_id: int, serial: str, target: int, headless: bool, art_root: str,
              mode: str = "app") -> int:
    """Run until the target is met or the Meta list is empty.

    Outcomes from cycle_once():
      banked -> count it, reset the idle streak, continue immediately
      dead   -> row already removed from the list; go straight to the NEXT
                account (no idle count, no 10 s wait — a human check must not
                stall the whole worker)
      idle   -> nothing left; 3 consecutive idles ends the slot
    """
    done = 0
    idle_streak = 0
    dead_rounds = 0
    max_dead = int(os.environ.get("IGV2_MAX_DEAD_ROUNDS", "3"))   # each ar round = every planned try failed
    while True:
        if target and done >= target:
            return 0
        try:
            status = cycle_once(slot_id, serial, headless, art_root, mode)
        except Exception as exc:  # noqa: BLE001 — never kill the loop on one account
            log(slot_id, f"unexpected: {type(exc).__name__}: {exc}")
            time.sleep(3)
            continue
        if status == "banked":
            done += 1
            idle_streak = 0
            dead_rounds = 0
            continue
        if status == "parked":                       # account exists, finishes after its appeal
            idle_streak = 0
            dead_rounds = 0
            continue
        if status in ("dead", "partial"):
            idle_streak = 0
            dead_rounds += 1
            if mode in ("ar", "ru") and dead_rounds >= max_dead:
                log(slot_id, f"{dead_rounds} failed rounds in a row — stopping (proxy data / reputation)")
                return 3
            pause = int(os.environ.get("IGV2_ROUND_COOLDOWN", "0")) if mode in ("ar", "ru") else 1
            log(slot_id, f"{status} — next account" + (f" (pausing {pause}s between rounds)" if pause > 1 else ""))
            time.sleep(max(pause, 1))
            continue
        if status == "unavailable":
            idle_streak += 1
            if idle_streak >= 5:
                log(slot_id, "emulator unreachable x5 — stopping")
                return 2
            log(slot_id, "emulator unavailable — retrying")
            time.sleep(10)
            continue
        idle_streak += 1
        if idle_streak >= 3:
            log(slot_id, "meta list empty x3 — stopping")
            return 0
        time.sleep(5)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", default=os.environ.get("IGV2_SERIAL", "localhost:5555"))
    ap.add_argument("--serials", default=os.environ.get("IGV2_SERIALS", ""))
    ap.add_argument("--target", type=int, default=0)
    ap.add_argument("--concurrency", type=int, default=1)
    ap.add_argument("--delay", type=int, default=4)
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--artifacts-dir", default=os.path.join(AI_DIR, "artifacts", "igv2"))
    ap.add_argument("--mode", default=os.environ.get("IGV2_MODE", "ar"),
                    choices=["ar", "ru", "app", "both", "web", "revisit"],
                    help="ar = Arabic app signup (email only) -> human check -> cookie from the "
                         "app session (DEFAULT); app/both/web = legacy Meta-list flows: "
                         "app = IG app onboarding only; both = app then browser cookies; "
                         "web = browser-only join + cookies")
    args = ap.parse_args()

    serials = [s.strip() for s in (args.serials.split(",") if args.serials else [args.serial])
               if s.strip()] or ["localhost:5555"]
    n = max(1, min(args.concurrency, len(serials), 10))
    os.makedirs(args.artifacts_dir, exist_ok=True)
    log(0, f"IG Creator v2: serials={serials[:n]} target={args.target or 'inf'} mode={args.mode}")

    # adb must exist; the emulator itself is checked per cycle (fast fail).
    from emu.adb import find_adb
    import shutil
    if not shutil.which(find_adb()) and find_adb() == "adb":
        print("adb binary not found on PATH — install platform-tools", flush=True)
        return 2

    threads = []
    codes = {}

    def run_slot(i: int, serial: str) -> None:
        codes[i] = slot_loop(i + 1, serial, args.target, args.headless, args.artifacts_dir, args.mode)
        if args.delay and i == 0:
            pass

    for i in range(n):
        if i > 0 and args.delay:
            time.sleep(args.delay)
        t = threading.Thread(target=run_slot, args=(i, serials[i % len(serials)]), daemon=True)
        threads.append(t)
        t.start()
    for t in threads:
        t.join()
    return 0 if all(c == 0 for c in codes.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
