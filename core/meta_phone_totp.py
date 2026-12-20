"""core/meta_phone_totp.py — manual-process Meta Account phone + TOTP 2FA step.

Reproduces, in the SAME Meta Creator session (same browser/account), the
verified manual flow:

  1. Accounts Center -> Two-factor authentication -> Get started ->
     SMS or WhatsApp -> enter a generated BD phone number -> Next ->
     wait for the "Enter confirmation code" screen -> CLOSE it without a code
     (2FA stays OFF; the number stays pending on the account).
  2. Contact info -> Add new contact info -> Add mobile number -> the SAME
     number -> Next.  Meta adds it automatically, with no verification prompt.
  3. Contact info -> email row -> Delete email address -> Delete ->
     re-enter account password -> Continue.  The account is now phone-only.
  4. Two-factor authentication -> Get started -> Authentication app ->
     read the base32 secret key -> Enter code -> name device -> Next ->
     submit pyotp.TOTP(secret) -> "Your two-factor authentication has been
     set up" -> Done.  Recovery codes are captured from Manage authentication.

Returns a dict:
  {"status": "connected", "number": "+880...", "range": "BD-RANDOM",
   "totp_secret": "...", "recovery_codes": ["1234 5678", ...],
   "twofa_enabled": True, "email_removed": True}
or {"status": "error"|"skipped", "note": "..."} — never raises.

The caller (LifecycleMixin._add_number_step) stores the returned secret as
runner.meta_totp_secret and save_ai_result persists it as twofa_secret.
"""
from __future__ import annotations

import os
import random
import re
import time

import phone_otp as P
from ai_config import AI_DIR, get_random_selfie  # noqa: F401  (same package as other steps)

CONTACT_YOUR = "https://accountscenter.meta.com/youraccount/contact_points/"
TWOFA_URL = P.TWOFA_URL


def _body(page) -> str:
    try:
        return " ".join((page.inner_text("body") or "").lower().split())
    except Exception:
        return ""


def _wait_text(page, needles, timeout: float, *, all_of=False) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        b = _body(page)
        if b:
            hits = [n.lower() in b for n in needles]
            if (all(hits) if all_of else any(hits)):
                return True
        time.sleep(0.6)
    return False


def _close_visible_dialog(page) -> bool:
    """Click the LAST visible aria-label=Close (the open dialog's close, not the page's)."""
    try:
        return bool(page.evaluate(
            """() => {
                const vis = e => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
                    return r.width > 1 && r.height > 1 && cs.display !== 'none' && cs.visibility !== 'hidden'; };
                const els = [...document.querySelectorAll('[aria-label="Close"], [aria-label="close"]')].filter(vis);
                if (!els.length) return false;
                els[els.length - 1].click();
                return true;
            }"""
        ))
    except Exception:
        return False


def _fill_password(page, password: str) -> bool:
    try:
        loc = page.locator('input[type="password"]:visible').first
        if loc.count():
            loc.fill(password, timeout=8000)
            return True
    except Exception:
        pass
    return False


def _visible_text_input(page):
    try:
        loc = page.locator('input[type="text"]:visible')
        n = loc.count()
        return loc.nth(n - 1) if n else None
    except Exception:
        return None


def _fill_code(page, value: str) -> bool:
    el = _visible_text_input(page)
    if el is None:
        return False
    try:
        el.click(timeout=5000)
        el.fill(value, timeout=8000)
        return True
    except Exception:
        return False


def _gen_bd_number() -> tuple[str, str, str]:
    """Return (national for +880 entry, local with trunk 0, E.164-looking display)."""
    national = "1" + random.choice("3456789") + "".join(random.choice("0123456789") for _ in range(8))
    return national, "0" + national, "+880" + national


def _extract_totp_secret(text: str) -> str:
    """Meta renders the key as four base32 groups, e.g. 'RCY7 NXIK OIJ2 YVVB'."""
    cands = re.findall(r"(?<![A-Z2-7])(?:[A-Z2-7]{4}[ \t]+){3}[A-Z2-7]{4}(?![A-Z2-7])", text)
    for c in cands:
        sec = re.sub(r"\s+", "", c)
        if 16 <= len(sec) <= 48 and all(ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567" for ch in sec):
            return sec
    return ""


def _open_twofa(page, log) -> None:
    try:
        if "two_factor" not in (page.url or ""):
            P.goto(page, TWOFA_URL)
            time.sleep(3)
    except Exception as exc:
        log(f"goto 2FA failed: {str(exc)[:100]}")


def run_flow(runner) -> dict:
    try:
        return _run(runner)
    except Exception as exc:  # noqa: BLE001
        try:
            runner.log(f'[📱] phone+TOTP step failed: {type(exc).__name__}: {str(exc)[:200]}')
        except Exception:
            pass
        return {"status": "error", "note": f"{type(exc).__name__}: {str(exc)[:200]}"}


def _run(runner) -> dict:
    import pyotp

    page = runner.page
    slot = getattr(runner.w, "slot_id", 1) or 1
    run_dir = os.path.join(AI_DIR, "artifacts", "meta_phone_totp", str(int(time.time())))
    os.makedirs(run_dir, exist_ok=True)
    P.set_logger(lambda _slot, msg: runner.log(f'[📱] {msg}'), thread_local=True)

    def log(m: str) -> None:
        runner.log(f'[📱] {m}')

    email = (getattr(runner, "email", "") or "").strip()
    password = getattr(runner, "password", "") or ""
    result: dict = {"status": "error", "mode": "phone_totp"}

    # ------------------------------------------------------------------ #
    # 1) 2FA -> SMS -> enter number -> CLOSE the confirmation-code prompt
    # ------------------------------------------------------------------ #
    _open_twofa(page, log)
    time.sleep(2)
    try:
        P.resolve_saved_chooser(page, email, slot)
    except Exception:
        pass
    log("opening 2FA -> SMS add-phone screen")
    ok = P.reach_phone_screen(page, slot, run_dir, timeout=90,
                              on_human_check=getattr(runner, "_solve_human_here", None))
    if not ok:
        return {**result, "step": "reach_phone_screen", "note": "Add phone number screen not reached"}

    if os.environ.get("META_PHONE_NUMBER"):
        raw = re.sub(r"[^\d+]", "", os.environ["META_PHONE_NUMBER"])
        national = raw[-10:] if raw.startswith(("+880", "880", "0")) else raw[-10:]
        local = "0" + national
        phone_disp = "+880" + national
    else:
        national, local, phone_disp = _gen_bd_number()

    if not P.set_country(page, "880", slot, run_dir):
        log("could not confirm Bangladesh (+880) in the picker; continuing with the visible country")
    if not P.type_into(page, P.TEL_SEL, national):
        return {**result, "step": "type_number", "note": "phone field not found"}
    if not P.click_words(page, ["next", "continue"], ["back", "change", "cancel"]):
        return {**result, "step": "next_number", "note": "Next button not found"}

    if not _wait_text(page, ["enter confirmation code", "enter the 6-digit code", "we sent a code",
                             "confirmation code", "verify your number"], 25):
        return {**result, "step": "code_prompt", "note": f"no code prompt: {_body(page)[-200:]}"}
    log(f"code prompt shown for {phone_disp} — closing it without a code")
    time.sleep(1)
    closed = _close_visible_dialog(page)
    time.sleep(2.5)
    if _wait_text(page, ["enter confirmation code", "enter the 6-digit code"], 2):
        # Dialog may have re-rendered or another close control is needed.
        closed = _close_visible_dialog(page) or closed
        time.sleep(2.5)
    if _wait_text(page, ["enter confirmation code", "enter the 6-digit code"], 1):
        return {**result, "step": "close_code_prompt", "note": "confirmation-code dialog did not close"}
    log("code prompt closed — 2FA remains OFF")

    # ------------------------------------------------------------------ #
    # 2) Contact info -> Add mobile number (same number, no OTP)
    # ------------------------------------------------------------------ #
    P.goto(page, CONTACT_YOUR)
    time.sleep(3)
    if not P.reach_contact_add(page, slot, run_dir, timeout=50):
        return {**result, "step": "contact_add_open", "note": f"add-mobile dialog not reached: {_body(page)[-200:]}"}
    P.set_country(page, "880", slot, run_dir)
    if not P.type_into(page, P.TEL_SEL, national):
        return {**result, "step": "contact_type_number", "note": "contact phone field not found"}
    if not P.click_words(page, ["next", "continue"], ["back", "change", "cancel"]):
        return {**result, "step": "contact_next", "note": "contact Next not found"}
    time.sleep(4)
    P.goto(page, CONTACT_YOUR)
    time.sleep(3)
    body = _body(page)
    disp_digits = re.sub(r"\D", "", phone_disp)
    if disp_digits[-10:] not in re.sub(r"\D", "", body):
        # some layouts show the local 0-leading form
        if local not in body and re.sub(r"\D", "", local) not in re.sub(r"\D", "", body):
            return {**result, "step": "contact_verify", "note": f"number not in Contact info: {body[-250:]}"}
    log(f"number {phone_disp} added to Contact info without a code")

    # ------------------------------------------------------------------ #
    # 3) Delete the temporary email (password re-entry)
    # ------------------------------------------------------------------ #
    email_removed = False
    if email:
        for attempt in range(1, 3):
            if not _wait_text(page, [email.lower()], 3):
                if "contact_points" not in (page.url or ""):
                    P.goto(page, CONTACT_YOUR)
                    time.sleep(2.5)
            if not P.click_words(page, [email.lower()], ["add new contact", "see notification"]):
                log(f"email row not clickable (attempt {attempt})")
                time.sleep(1.5)
                continue
            if not _wait_text(page, ["delete email address"], 8):
                log(f"email options did not open (attempt {attempt})")
                continue
            P.click_words(page, ["delete email address"], ["manage visibility", "cancel"])
            if not _wait_text(page, ["delete email address?"], 8):
                log("delete confirmation dialog did not show")
                continue
            P.click_words(page, ["delete"], ["delete email address", "cancel"])
            # Password re-entry dialog.
            if _wait_text(page, ["re-enter your password", "enter your password"], 12) or _fill_password(page, password):
                _fill_password(page, password)
                time.sleep(0.5)
                P.click_words(page, ["continue"], ["back", "cancel"])
                time.sleep(3)
            # If the plain Delete confirmation is still up (password was not required / already checked), confirm it.
            if _wait_text(page, ["delete email address?"], 1):
                try:
                    if page.locator('input[type="password"]:visible').count() == 0:
                        P.click_words(page, ["delete"], ["delete email address", "cancel"])
                except Exception:
                    pass
            # Wait for the flow to finish.
            end = time.time() + 20
            while time.time() < end:
                b = _body(page)
                if email.lower() not in b or "delete email address?" not in b:
                    break
                time.sleep(0.8)
            P.goto(page, CONTACT_YOUR)
            time.sleep(3)
            b = _body(page)
            if email.lower() not in b and (disp_digits[-10:] in re.sub(r"\D", "", b) or local in b):
                email_removed = True
                break
            log(f"email still present after delete attempt {attempt}")
            time.sleep(1.5)
    if email and not email_removed:
        return {**result, "step": "delete_email", "phone": phone_disp, "note": "temporary email could not be removed"}
    log("temporary email removed; contact info is phone-only")

    # ------------------------------------------------------------------ #
    # 4) Enable authenticator-app 2FA and capture the secret
    # ------------------------------------------------------------------ #
    _open_twofa(page, log)
    time.sleep(2)
    se = _body(page)
    if "manage authentication" in se or "two-factor authentication has been set up" in se:
        # Already on from a previous run — we cannot read the old secret, report that.
        return {**result, "step": "twofa_already_on", "phone": phone_disp, "email_removed": email_removed,
                "note": "2FA already enabled before TOTP setup; no new secret extracted"}
    if "get started" in se:
        P.click_words(page, ["get started"], ["facebook", "instagram", "back"])
        time.sleep(2.5)
    # Choose Authentication app (TOTP).
    try:
        radio = page.locator('input[name="twoFactorMethod"][value="TOTP"]').first
        if radio.count():
            radio.click(force=True, timeout=5000)
    except Exception:
        pass
    P.click_words(page, ["authentication app"], ["sms or whatsapp", "continue", "back"])
    time.sleep(1)
    P.click_words(page, ["continue"], ["facebook", "instagram", "back", "cancel"])
    if not _wait_text(page, ["copy key", "barcode/qr code", "enter code"], 20):
        return {**result, "step": "totp_setup_page", "phone": phone_disp,
                "note": f"TOTP setup page not reached: {_body(page)[-200:]}"}

    secret = _extract_totp_secret(page.inner_text("body") or "")
    if not secret:
        # Some variants put the key inside an element with 'Copy key' next to it; try the inner HTML text.
        try:
            secret = _extract_totp_secret(page.content() or "")
        except Exception:
            secret = ""
    if not secret:
        return {**result, "step": "totp_secret", "phone": phone_disp,
                "note": "TOTP secret key not found on setup page"}
    log(f"TOTP secret captured (len={len(secret)})")

    P.click_words(page, ["enter code"], ["copy key", "back", "close"])
    if _wait_text(page, ["name this device", "connect device"], 10):
        name_el = _visible_text_input(page)
        if name_el is not None:
            try:
                name_el.fill(os.environ.get("META_TOTP_DEVICE_NAME", "Google Authenticator"), timeout=6000)
            except Exception:
                pass
        P.click_words(page, ["next"], ["back", "cancel"])
    if not _wait_text(page, ["get your code from your authentication app", "enter the 6-digit code"], 15):
        return {**result, "step": "totp_code_screen", "phone": phone_disp, "totp_secret": secret,
                "note": f"code screen not reached: {_body(page)[-200:]}"}

    ok_2fa = False
    for attempt in range(1, 4):
        code = pyotp.TOTP(secret).now()
        if not _fill_code(page, code):
            time.sleep(1)
            continue
        P.click_words(page, ["next", "continue"], ["back", "cancel"])
        if _wait_text(page, ["your two-factor authentication has been set up"], 25):
            ok_2fa = True
            break
        b = _body(page)
        log(f"TOTP code attempt {attempt} not accepted yet: {b[-160:]}")
        # Sometimes the page needs the code again; wait for the next 30s step if needed.
        if "incorrect" in b or "invalid" in b or "try again" in b:
            time.sleep(max(1.0, 30 - (int(time.time()) % 30) + 1))
        else:
            time.sleep(2)
    if not ok_2fa:
        return {**result, "step": "totp_verify", "phone": phone_disp, "totp_secret": secret,
                "note": "Meta did not accept the TOTP code"}

    P.click_words(page, ["done"], ["back", "cancel"])
    time.sleep(2.5)
    result.update(status="connected", number=phone_disp, range="BD-RANDOM", totp_secret=secret,
                  email_removed=email_removed, twofa_enabled=True, phone_local=local)
    log("authenticator-app 2FA enabled")

    # Recovery codes (best effort): Manage authentication -> Recovery codes.
    codes: list[str] = []
    try:
        _open_twofa(page, log)
        time.sleep(2)
        if P.click_words(page, ["manage authentication"], ["back", "cancel"]):
            time.sleep(2.5)
            if P.click_words(page, ["recovery codes"], ["authentication app", "sms or whatsapp", "back"]):
                time.sleep(2.5)
                txt = page.inner_text("body") or ""
                seen = []
                for m in re.findall(r"\b(\d{4}\s+\d{4})\b", txt):
                    c = " ".join(m.split())
                    if c not in seen:
                        seen.append(c)
                codes = seen
                P.click_words(page, ["back"], ["home", "close"])
                time.sleep(1)
    except Exception as exc:  # noqa: BLE001
        log(f"recovery-code capture skipped: {str(exc)[:100]}")
    if codes:
        log(f"captured {len(codes)} recovery codes")
    result["recovery_codes"] = codes
    return result
