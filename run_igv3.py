#!/usr/bin/env python3
"""run_igv3.py — IG Creator v3 worker: Meta list -> emulator IG login -> logout -> bank.

Learned chain (manual runs 2026-10-28, Sora clean + Layla appeal, Redroid):
  1. store.pop_meta_list_account()  (FIFO claim, crash-safe via Submitting_MetaCookie)
  2. app onboarding (emu.flow.Onboarder): Meta email+password login -> join card
     (tap the EMAIL row, never "Find another account") -> name (prefilled from
     the Horizon profile) -> spaceless username -> "Allow and create" (slow:
     wait, don't re-tap) -> permission Deny x2 -> dismiss chain -> home.
  3. app logout (emu.webjoin.logout_app): profile tab -> Options -> scroll ->
     Log out -> "Save login info?" Not now -> "Log out of your account?" Log out.
     The "Review changes to your Meta Account settings" sheet may cover the
     profile on first entry — Close/Back drops it (may bounce to feed; re-enter).
  4. CLEAN runs bank logout-only (NO browser cookie leg) via
     store.save_igv2_result-equivalent save_igv3_result -> platform
     Meta+Instagram, status Created, cookies possibly empty (pool drain skips
     empty-cookie rows; the v3 list shows them).
  5. HUMAN-CHECK runs log out too (box left clean) and are set aside
     (challenged) for the appeal flow: Continue -> image captcha -> phone
     (full +E.164 typed straight in; US +1 prefix is not tappable) -> SMS code
     (Zenex Guinea) -> video-selfie-or-photo -> photo upload from DCIM ->
     Submit -> appeal pending (~1h) -> parked Needs_Rest -> revisit.

Failures (set aside, never fake):
  * Human check -> logout + challenged (appeal path, never burned).
  * UsernameTaken / PhoneWall / DeadSession / EmuError -> mark challenged.
  * No accounts left -> clean idle exit 0.

Protocol: __EVENT__ JSON lines for the dashboard SSE (route igv3).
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
from emu.adb import (AlreadyUsed, ChallengeRequired, DeadPhone, DeadSession, Device, EmuError,
                     ForeignSmsCode, PhoneWall, UsernameTaken)  # noqa: E402
from emu.flow import Onboarder  # noqa: E402


def emit(obj: dict) -> None:
    print("__EVENT__" + json.dumps(obj), flush=True)


def log(slot_id: int, msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} [igv3:{slot_id}] {msg}", flush=True)


def pick_username(rec: dict) -> str:
    base = (rec.get("username") or rec.get("instagram_username") or "").strip().replace(" ", "")
    if not base:
        base = "user" + str(int(time.time()))[-6:]
    return base


def _pins_file() -> str:
    return os.path.join(AI_DIR, "data", "igv3_pins.json")


def _read_pins() -> dict:
    try:
        with open(_pins_file(), encoding="utf-8") as fh:
            d = json.load(fh)
            return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _pin_box(serial: str, account_id: str, handle: str) -> None:
    """Pin a box to a parked appeal: its live app session IS the stored
    session — no logout, no hygiene until revisit frees it."""
    try:
        pins = _read_pins()
        pins[serial] = {"account_id": account_id, "handle": handle,
                        "parked_at": int(time.time())}
        with open(_pins_file(), "w", encoding="utf-8") as fh:
            json.dump(pins, fh)
    except Exception:
        pass


def _unpin_box(serial: str) -> None:
    try:
        pins = _read_pins()
        if serial in pins:
            del pins[serial]
            with open(_pins_file(), "w", encoding="utf-8") as fh:
                json.dump(pins, fh)
    except Exception:
        pass


def _pinned_by(serial: str, max_age_s: int = 3 * 3600) -> dict:
    """Live pin on this serial (fresh appeal still waiting), else {}.

    Stale pins (record gone / no longer Needs_Rest / older than max_age)
    are cleared so a dead appeal never wedges a box forever.
    """
    pins = _read_pins()
    pin = pins.get(serial) or {}
    if not pin:
        return {}
    try:
        rec = store.get(pin.get("account_id") or "")
    except Exception:
        rec = None
    if not rec:
        _unpin_box(serial)
        return {}
    # Live = parked appeal (Needs_Rest) OR a challenged Meta row carrying a
    # fresh appeal stamp (meta path parks in place, no separate row).
    extra = {}
    try:
        extra = json.loads(rec.get("extra") or "{}") or {}
    except Exception:
        pass
    # Snapshot saved = the stored session lives off-box (Open restores it), so
    # the box need not be held; only a snapshot-less appeal pins it.
    if (extra or {}).get("app_session"):
        _unpin_box(serial)
        return {}
    stamped = False
    try:
        stamped = (int(time.time()) - int((extra or {}).get("igv2_appeal_at") or 0)) < max_age_s
    except Exception:
        pass
    live = (str(rec.get("status")) == "Needs_Rest") or (stamped and "Meta" in str(rec.get("platform") or ""))
    if live and (int(time.time()) - int(pin.get("parked_at") or 0)) < max_age_s:
        return pin
    _unpin_box(serial)
    return {}


def _rate_limit() -> int:
    """Per-device accounts/hour budget, opt-in via IGV3_RATE_LIMIT (0 = off).

    Play Integrity can report `recentDeviceActivity` per device (classic API:
    LEVEL_1 <=5, LEVEL_4 >15 in the last hour). A slot that mints accounts
    back-to-back trips LEVEL_4 — a hyperactive-device signal no keybox fixes.
    """
    try:
        return max(0, int(os.environ.get("IGV3_RATE_LIMIT", "0") or 0))
    except ValueError:
        return 0


def _rate_gate(slot_id: int, serial: str) -> bool:
    """False = budget exhausted for this hour (caller should back off)."""
    limit = _rate_limit()
    if limit <= 0:
        return True
    try:
        from emu.ratelimit import check as _check
    except Exception:
        return True
    ok, used, wait_s = _check(serial, limit=limit)
    if ok:
        return True
    log(slot_id, f"{serial} rate limit {used}/{limit} per hour — sleeping {int(wait_s)}s")
    emit({"type": "slot_event", "slot_id": slot_id, "status": "rate_limited",
          "detail": f"{used}/{limit} integrity requests this hour"})
    time.sleep(min(wait_s, 120))
    return False


def _rate_take(slot_id: int, serial: str) -> None:
    if _rate_limit() <= 0:
        return
    try:
        from emu.ratelimit import note as _note
        _note(serial)
    except Exception:
        pass


def cycle_once(slot_id: int, serial: str, headless: bool, art_root: str) -> str:
    """One account end-to-end. Returns banked | dead | partial | idle | unavailable."""
    probe = Device(serial)
    if not probe.ensure_up(log=lambda m: log(slot_id, m)):
        log(slot_id, f"emulator {serial} not reachable (adb) — not claiming an account")
        return "unavailable"

    pin = _pinned_by(serial)
    if pin:
        # A parked appeal owns this box (its live session is the stored
        # session) — never hygiene it. Wait for the revisit to free it.
        log(slot_id, f"{serial} pinned by @{pin.get('handle')} appeal — waiting")
        emit({"type": "slot_event", "slot_id": slot_id, "status": "pinned",
              "detail": f"{serial} held by @{pin.get('handle')} appeal"})
        time.sleep(120)
        return "pinned"

    if not _rate_gate(slot_id, serial):
        return "rate_limited"

    rec = store.pop_meta_list_account()
    if not rec:
        log(slot_id, "meta list empty — idle")
        return "idle"
    _rate_take(slot_id, serial)
    rec_id = rec.get("id")
    try:
        # Own the row in the v3 panel from the moment it is claimed (in-progress,
        # failed and appeal rows all belong to v3, not to the Meta/IG page).
        store.set_extra(rec_id, {"igv3_route": "v3", "igv3_claimed_at": int(time.time())})
    except Exception:
        pass
    email = rec.get("email") or ""
    password = rec.get("meta_password") or rec.get("password") or ""
    display = (rec.get("name") or "Alex Smith").strip() or "Alex Smith"
    username = pick_username(rec)
    emit({"type": "slot_event", "slot_id": slot_id, "status": "start",
          "detail": f"claimed {rec_id} ({email[:3]}***)"})
    if not email or not password:
        log(slot_id, f"{rec_id}: missing email/password — set aside")
        store.mark_meta_list_challenged(rec_id)
        return "dead"

    art_dir = os.path.join(art_root, f"igv3_{rec_id}_{int(time.time())}")
    dev = Device(serial)
    dev.connect()
    from emu import ui as _U
    _U.prof_reset()
    _t_acc = time.time()

    # --- 1+2. app onboarding: login -> join -> home -------------------------
    ob = Onboarder(dev, log=lambda m: log(slot_id, m), art_dir=art_dir)
    handle = username
    try:
        handle = ob.run(email, password, display, username)
    except AlreadyUsed as exc:
        # Operator rule: this Meta account already created IG (device-approval
        # gate) — delete it from the list and take the next one.
        log(slot_id, f"used-up account ({exc}) — deleting from Meta list")
        store.remove_meta_list_account(rec_id, reason="already_used_ig")
        emit({"type": "slot_event", "slot_id": slot_id, "status": "dead",
              "detail": f"already used, deleted: {str(exc)[:100]}"})
        return "dead"
    except ForeignSmsCode as exc:
        # Meta wants an SMS code for a number we do not own (masked "+***94").
        # No code can ever arrive: delete the row and take the next account
        # instead of parking it for a retry that cannot work.
        log(slot_id, f"foreign SMS code ({exc}) — deleting this Meta account, next")
        store.remove_meta_list_account(rec_id, reason="foreign_phone_sms")
        emit({"type": "slot_event", "slot_id": slot_id, "status": "dead",
              "detail": f"deleted (SMS to an unknown number): {email[:24]}"})
        return "dead"
    except ChallengeRequired as exc:
        # Human check on join: run the SAME appeal chain as the direct-mail
        # pipeline (Continue -> captcha -> Zenex number -> selfie -> submit).
        # From the check onward both pipelines are identical.
        log(slot_id, f"PROFILE onboarding {rec_id}: {time.time()-_t_acc:.1f}s | {_U.prof_report()}")
        _U.prof_reset(); _t_acc = time.time()
        log(slot_id, f"human check ({exc}) — running the appeal chain")
        from emu.direct_signup import DirectSignup
        from emu import webjoin as _wj2
        ds = DirectSignup(dev, log=lambda m: log(slot_id, m), art_dir=art_dir)
        try:
            from emu import ui as _U
            tapped = False
            for _ in range(3):
                n = _U.find_text(_U.parse_nodes(_U.dump_tree(dev)), ["continue"])
                if n:
                    dev.tap(int(n["cx"]), int(n["cy"]))
                    tapped = True
                low = ds.wait_change(timeout=12.0)
                if "enter the code from the image" in low:
                    break
            if not tapped:
                raise ChallengeRequired("no Continue button on the human screen")
            if "enter the code from the image" not in ds.low():
                raise ChallengeRequired("captcha screen never appeared after Continue")
            if not ds.solve_captcha():
                raise ChallengeRequired("image captcha unsolved")
            phone = ds.phone_wall()
            low = ds.low()
            if ds.on_selfie_screen(low):
                if not ds.selfie_appeal():
                    raise ChallengeRequired("selfie upload blocked")
                parked = True
            else:
                raise ChallengeRequired("appeal chain stalled: " + low[:120])
        except DeadPhone as exc2:
            log(slot_id, f"no SMS ({exc2}) — deleting this Meta account, next")
            try:
                from emu import webjoin as _wj3
                _wj3.logout_app(dev, log=lambda m: log(slot_id, m))
            except Exception:
                pass
            store.remove_meta_list_account(rec_id, reason="no_sms")
            emit({"type": "slot_event", "slot_id": slot_id, "status": "dead",
                  "detail": f"deleted (no SMS in window): {email[:24]}"})
            return "dead"
        except (ChallengeRequired, PhoneWall, DeadSession, EmuError) as exc2:
            log(slot_id, f"appeal chain failed ({exc2}) — logging out, set aside")
            try:
                if not _wj2.logout_app(dev, log=lambda m: log(slot_id, m)):
                    _wj2.logout_appeal(dev, log=lambda m: log(slot_id, m))
            except Exception:
                pass
            try:
                import time as _t
                store.set_extra(rec_id, {"igv3_appeal_failed": str(exc2)[:120],
                                         "igv3_appeal_failed_at": int(_t.time())})
            except Exception:
                pass
            store.mark_meta_list_challenged(rec_id)
            emit({"type": "slot_event", "slot_id": slot_id, "status": "appeal",
                  "detail": f"appeal failed, logged out: {str(exc2)[:120]}"})
            return "partial"
        # Appeal submitted -> park the META row for the ~1h review (same shape
        # as the direct parked rows). NO logout: the live app session IS the
        # stored session — the box is pinned to this account until revisit.
        try:
            import time as _t2
            store.update_account(rec_id, {"username": username,
                                          "instagram_username": username})
            store.set_extra(rec_id, {"igv2_appeal_at": int(_t2.time()),
                                     "igv2_route": "meta_appeal_selfie",
                                     "phone": phone})
        except Exception:
            pass
        log(slot_id, f"PROFILE appeal {rec_id}: {time.time()-_t_acc:.1f}s | {_U.prof_report()}")
        _pin_box(serial, rec_id, username)
        _save_session(dev, rec_id, slot_id)
        store.mark_meta_list_challenged(rec_id)
        emit({"type": "slot_event", "slot_id": slot_id, "status": "appeal",
              "detail": f"@{username} selfie appeal submitted (~1h review, {serial} pinned)"})
        return "partial"
    except UsernameTaken as exc:
        log(slot_id, f"username taken ({exc.bad_login}) — set aside")
        store.mark_meta_list_challenged(rec_id)
        return "dead"
    except (PhoneWall, DeadSession) as exc:
        if "RANGE_NOT_LIVE" in str(exc):
            # Operator/range problem, NOT a dead Meta account: put the row back
            # at the head of the list instead of burning it.
            log(slot_id, f"SMS range not live ({str(exc)[:90]}) — returning {rec_id} to the list")
            try:
                store.update_account(rec_id, {"status": "MetaCreated"})
            except Exception:
                pass
            emit({"type": "slot_event", "slot_id": slot_id, "status": "retry",
                  "detail": "SMS range not live — account kept, fix the range"})
            time.sleep(20)
            return "dead"
        log(slot_id, f"{type(exc).__name__}: {exc} — set aside")
        store.mark_meta_list_challenged(rec_id)
        return "dead"
    except EmuError as exc:
        log(slot_id, f"onboarding failed: {exc} — set aside")
        store.mark_meta_list_challenged(rec_id)
        emit({"type": "slot_event", "slot_id": slot_id, "status": "failed",
              "detail": str(exc)[:160]})
        return "dead"
    log(slot_id, f"PROFILE {rec_id}: {time.time()-_t_acc:.1f}s total | {_U.prof_report()}")
    log(slot_id, f"onboarded @{handle} in app — logging out (v3 banks logout-only on clean runs)")

    # --- 3. app logout. v3 rule: a clean onboarding (no human check) banks
    # right after logout — NO browser cookie leg. The human-check path also
    # logs out (box left clean) and the account is set aside for the appeal
    # flow instead of being burned. -------------------------------------------
    from emu import webjoin as _wj
    try:
        if not _wj.logout_app(dev, log=lambda m: log(slot_id, m)):
            log(slot_id, "logout unclear — continuing anyway")
    except Exception as exc:  # noqa: BLE001
        log(slot_id, f"logout step failed: {exc} — continuing anyway")

    cookies = ""
    try:
        store.save_igv3_result(rec_id, handle, cookies)
    except Exception as exc:  # noqa: BLE001
        log(slot_id, f"bank failed: {exc} — set aside")
        store.mark_meta_list_challenged(rec_id)
        return "dead"
    emit({"type": "slot_event", "slot_id": slot_id, "status": "submitted",
          "detail": f"@{handle} banked (logout-only, no cookies)"})
    emit({"type": "account_created", "pipeline": "meta", "engine": "igv3",
          "route": "igv3", "slot_id": slot_id, "account_id": rec_id,
          "username": handle})
    return "banked"


def _save_session(dev, rec_id: str, slot_id: int) -> bool:
    """Snapshot the logged-in IG app for `rec_id` and flag the row (the UI shows 'session')."""
    from emu import appsession
    ok = appsession.save(dev, rec_id, log=lambda m: log(slot_id, m))
    if ok:
        try:
            store.set_extra(rec_id, {"app_session": True, "app_session_at": int(time.time()),
                                    "app_session_serial": getattr(dev, "serial", "")})
        except Exception:
            pass
    return ok


def direct_cycle_once(slot_id: int, serial: str, headless: bool, art_root: str,
                      provider: str, display: str, rotate_mail: bool = False) -> str:
    """Direct email signup end-to-end (v3 DIRECT tab — no Meta list).

    Banks a NEW row (platform Instagram): Created + igv3_banked on a clean
    home, Needs_Rest parked on appeal. appeal_blocked (dead upload binding)
    parks too, flagged for retry.

    With rotate_mail (opt-in): a RestrictedDomain flag ("we restrict certain
    activity") retries ONCE on the other provider with a fresh inbox instead
    of dying — the flagged domain is never retried.
    """
    import random as _random
    if not _rate_gate(slot_id, serial):
        return "rate_limited"
    _rate_take(slot_id, serial)          # count the attempt, not just the success
    try:
        from core import vpn_rotate
        vpn_rotate.enter_cycle(log=lambda m: log(slot_id, m))
    except Exception:
        pass
    providers = [provider]
    if rotate_mail and provider in ("grabmail", "priyo"):
        providers.append("priyo" if provider == "grabmail" else "grabmail")
    attempt_err = ""
    ok = False
    try:
        for attempt, prov in enumerate(providers):
            try:
                res = _direct_try(slot_id, serial, headless, art_root, prov, display)
                ok = (res == "banked")
                return res
            except Exception as exc:  # noqa: BLE001 — RestrictedDomain only retries
                from emu.direct_signup import RestrictedDomain
                if not isinstance(exc, RestrictedDomain) or attempt + 1 >= len(providers):
                    raise
                attempt_err = str(exc)
                log(slot_id, f"restricted on {prov} — switching mail to {providers[attempt + 1]}")
                emit({"type": "slot_event", "slot_id": slot_id, "status": "retry",
                      "detail": f"domain flagged, switching {prov} -> {providers[attempt + 1]}"})
        raise EmuError(attempt_err or "restricted")
    finally:
        try:
            from core import vpn_rotate as _vr
            _vr.finish_cycle(ok, "" if ok else "direct cycle not banked",
                             log=lambda m: log(slot_id, m))
        except Exception:
            pass


def _direct_try(slot_id: int, serial: str, headless: bool, art_root: str,
                provider: str, display: str) -> str:
    import random as _random
    probe = Device(serial)
    if not probe.ensure_up(log=lambda m: log(slot_id, m)):
        log(slot_id, f"emulator {serial} not reachable (adb) — idle")
        return "unavailable"
    pin = _pinned_by(serial)
    if pin:
        log(slot_id, f"{serial} pinned by @{pin.get('handle')} appeal — waiting")
        emit({"type": "slot_event", "slot_id": slot_id, "status": "pinned",
              "detail": f"{serial} held by @{pin.get('handle')} appeal"})
        time.sleep(120)
        return "pinned"
    from emu.direct_signup import DirectSignup
    art_dir = os.path.join(art_root, f"igv3d_{int(time.time())}")
    dev = Device(serial)
    dev.connect()
    ds = DirectSignup(dev, log=lambda m: log(slot_id, m), art_dir=art_dir,
                      provider=provider)
    names = (display or "").strip() or _random.choice(
        ("Maya Roche", "Liam Carter", "Nora Haddad", "Omar Farouk"))
    emit({"type": "slot_event", "slot_id": slot_id, "status": "start",
          "detail": f"direct signup via {provider} as {names}"})
    try:
        res = ds.run(names)
    except (ChallengeRequired, PhoneWall, DeadSession) as exc:
        log(slot_id, f"{type(exc).__name__}: {exc} — next")
        emit({"type": "slot_event", "slot_id": slot_id, "status": "dead",
              "detail": f"{type(exc).__name__}: {str(exc)[:120]}"})
        return "dead"
    except EmuError as exc:
        from emu.direct_signup import RestrictedDomain as _RD
        if isinstance(exc, _RD):
            raise  # provider rotation handled by direct_cycle_once
        log(slot_id, f"direct signup failed: {exc} — next")
        emit({"type": "slot_event", "slot_id": slot_id, "status": "failed",
              "detail": str(exc)[:160]})
        return "dead"
    status = res.get("status")
    handle, email = res.get("handle") or "", res.get("email") or ""
    if status == "banked":
        rec = store.add({
            "target": "Meta", "platform": "Instagram", "status": "Created",
            "email": email, "password": res.get("password") or "", "meta_password": res.get("password") or "",
            "name": names, "username": handle, "instagram_username": handle,
            "cookies": "", "mail_provider": provider,
            "mail_tokens": ({"grabmail_email": email} if provider != "priyo"
                            else {"priyo_email": email}),
            "igv3_direct": True,
        })
        try:
            store.save_igv3_result(rec["id"], handle, "")
        except Exception:
            pass
        try:
            import time as _t
            store.set_extra(rec["id"], {"igv3_banked": True, "igv3_direct": True,
                                        "igv3_banked_at": int(_t.time())})
        except Exception:
            pass
        # Snapshot the LOGGED-IN app first (a logout revokes the session). Saved = skip
        # the logout so the snapshot stays valid; the next run's hygiene wipes the box.
        if _save_session(dev, rec["id"], slot_id):
            pass
        else:
            from emu import webjoin as _wj
            try:
                _wj.logout_app(dev, log=lambda m: log(slot_id, m))
            except Exception:
                pass
        log(slot_id, f"BANKED @{handle} direct ({email[:3]}***) id={rec.get('id')}")
        emit({"type": "slot_event", "slot_id": slot_id, "status": "submitted",
              "detail": f"@{handle} banked direct"})
        emit({"type": "account_created", "pipeline": "meta", "engine": "igv3",
              "route": "igv3", "slot_id": slot_id, "account_id": rec.get("id"),
              "username": handle})
        return "banked"
    # appeal / appeal_blocked -> park for the ~1h review / retry.
    import time as _t2
    rec = store.add({
        "target": "Meta", "platform": "Meta", "status": "Needs_Rest",
        "email": email, "password": res.get("password") or "", "meta_password": res.get("password") or "",
        "name": names, "username": handle, "instagram_username": handle,
        "cookies": "", "mail_provider": provider,
        "mail_tokens": ({"grabmail_email": email} if provider != "priyo"
                        else {"priyo_email": email}),
        "phone": res.get("phone") or "",
        "igv2_lang": "direct", "igv2_appeal_at": int(_t2.time()),
        "igv2_route": "direct_" + str(status),
        "igv3_direct": True,
    })
    if not _save_session(dev, rec["id"], slot_id):
        log(slot_id, "no app snapshot — live session on this box is the stored session")
    # NO logout: the live app session IS the stored session (snapshot is the
    # backup). The box is pinned to this appeal until revisit frees it.
    _pin_box(serial, rec["id"], handle)
    log(slot_id, f"PARKED @{handle} direct ({status}) id={rec.get('id')}")
    emit({"type": "slot_event", "slot_id": slot_id, "status": status,
          "detail": f"@{handle} parked ({res.get('detail', '')[:100]})"})
    return "partial"


def slot_loop(slot_id: int, serial: str, target: int, headless: bool, art_root: str,
              source: str = "meta", provider: str = "grabmail", display: str = "",
              rotate_mail: bool = False) -> int:
    done = 0
    idle_streak = 0
    while True:
        if target and done >= target:
            return 0
        try:
            if source == "direct":
                status = direct_cycle_once(slot_id, serial, headless, art_root,
                                           provider, display, rotate_mail)
            else:
                status = cycle_once(slot_id, serial, headless, art_root)
        except Exception as exc:  # noqa: BLE001 — never kill the loop on one account
            log(slot_id, f"unexpected: {type(exc).__name__}: {exc}")
            time.sleep(3)
            continue
        if status == "banked":
            done += 1
            idle_streak = 0
            continue
        if status in ("dead", "partial"):
            idle_streak = 0
            log(slot_id, f"{status} — next account")
            time.sleep(1)
            continue
        if status == "pinned":
            idle_streak = 0  # parked appeal owns the box — wait, don't count idle
            continue
        if status == "rate_limited":
            idle_streak = 0  # budget for this hour is spent, not "nothing to do"
            time.sleep(30)
            continue
        if status == "unavailable":
            idle_streak += 1
            if idle_streak >= 5:
                log(slot_id, "emulator unreachable x5 — stopping")
                return 2
            time.sleep(10)
            continue
        idle_streak += 1
        if idle_streak >= 3:
            log(slot_id, "nothing left to do x3 — stopping")
            return 0
        time.sleep(5)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", default=os.environ.get("IGV3_SERIAL", "localhost:5555"))
    ap.add_argument("--serials", default=os.environ.get("IGV3_SERIALS", ""))
    ap.add_argument("--target", type=int, default=0)
    ap.add_argument("--concurrency", type=int, default=1)
    ap.add_argument("--delay", type=int, default=4)
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--artifacts-dir", default=os.path.join(AI_DIR, "artifacts", "igv3"))
    ap.add_argument("--source", default=os.environ.get("IGV3_SOURCE", "meta"),
                    choices=["meta", "direct"],
                    help="meta = Meta-list login chain; direct = native email signup + appeal chain")
    ap.add_argument("--provider", default=os.environ.get("IGV3_MAIL_PROVIDER", "grabmail"),
                    choices=["grabmail", "priyo"],
                    help="inbox for the direct email signup")
    ap.add_argument("--display", default=os.environ.get("IGV3_DISPLAY", ""),
                    help="display name for direct signups (empty = random per account)")
    ap.add_argument("--proton-rotate", action="store_true",
                    help="Rotate the ProtonVPN server on IP blocks (opt-in).")
    ap.add_argument("--rotate-mail", action="store_true",
                    help="On a restrict-domain flag, retry once on the other mail provider.")
    ap.add_argument("--sms-wait", type=int, default=int(os.environ.get("IGV3_SMS_WAIT", "40")),
                    help="seconds to wait for the SMS before deleting the account (default 40)")
    ap.add_argument("--sms-range", default=os.environ.get("IGV3_ZENEX_RANGES", ""),
                    help="Zenex SMS range(s) to use, OTP-Lab format (e.g. 393XXX7006). "
                         "Empty = Guinea default.")
    ap.add_argument("--vpn-country", default=os.environ.get("VPN_COUNTRY", ""),
                    help="Limit the VPN rotate pool to ISO-2 codes, comma separated.")
    args = ap.parse_args()
    os.environ["IGV3_SMS_WAIT"] = str(max(10, min(600, int(args.sms_wait or 40))))
    _ranges = ",".join(x.strip() for x in str(args.sms_range or "").split(",") if x.strip())
    if _ranges:
        os.environ["IGV3_ZENEX_RANGES"] = _ranges
    if args.proton_rotate:
        os.environ["PROTON_ROTATE"] = "1"
        os.environ["VPN_PROVIDER"] = "proton"
    vpn_countries = ",".join(dict.fromkeys(
        c.strip().upper() for c in str(args.vpn_country or "").split(",")
        if len(c.strip()) == 2 and c.strip().isalpha()))
    if vpn_countries:
        os.environ["VPN_COUNTRY"] = vpn_countries
        # The Proton pool itself loads from PROTON_ROTATE_COUNTRIES (default
        # CM,TG,GN) — VPN_COUNTRY alone only filters that pool, so without
        # this a US-only request finds nothing ("no usable server in US").
        os.environ["PROTON_ROTATE_COUNTRIES"] = vpn_countries
    if args.proton_rotate or os.environ.get("PROTON_ROTATE") == "1":
        try:
            from core import vpn_rotate
            vpn_rotate.prepare(log=print)
        except Exception as exc:  # noqa: BLE001
            print(f"vpn rotate unavailable: {exc}", flush=True)

    serials = [s.strip() for s in (args.serials.split(",") if args.serials else [args.serial])
               if s.strip()] or ["localhost:5555"]
    want = max(1, min(args.concurrency, 10))
    n = max(1, min(want, len(serials)))
    if n < want:
        print(f"concurrency {want} capped to {n}: only {len(serials)} serial(s) {serials[:n]} — start {want - n} more emulator(s) for full parallel", flush=True)
    os.makedirs(args.artifacts_dir, exist_ok=True)
    log(0, f"IG Creator v3 [{args.source}]: serials={serials[:n]} target={args.target or 'inf'}")

    from emu.adb import find_adb
    import shutil
    if not shutil.which(find_adb()) and find_adb() == "adb":
        print("adb binary not found on PATH — install platform-tools", flush=True)
        return 2

    threads = []
    codes = {}

    def run_slot(i: int, serial: str) -> None:
        codes[i] = slot_loop(i + 1, serial, args.target, args.headless, args.artifacts_dir,
                             args.source, args.provider, args.display, args.rotate_mail)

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
