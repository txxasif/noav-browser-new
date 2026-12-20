#!/usr/bin/env python3
"""scratch/ig_signup_loop.py — phone-number IG signup on the redroid device, end to end.

Learned live on ig1 (Pixel 5, 1080x2340) 2026-11-15. Every screen is a marker string
from `uiautomator dump`; nothing is blind-tapped except the two known wheel rows.

Per attempt:
  pm clear com.instagram.android -> launch -> "Create new account"
  -> mobile number (+E.164 typed straight into the single field) -> Next
  -> OTP screen: the SMS/WhatsApp code never arrives on these numbers, so:
     "I didn't get the code" -> "Confirm by email" -> grabmail inbox -> emailed 6-digit code
  -> Create a password -> birthday (year typed into the wheel) -> name -> username
  -> "I agree" -> "Confirm you're human" is a HARD STOP (user rule: abandon that
  number/profile, next) -> otherwise finish NUX to the feed.

Usage:
  .venv/bin/python scratch/ig_signup_loop.py --serial 127.0.0.1:5561 --count 3
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

IG = "com.instagram.android"
MAIN = f"{IG}/com.instagram.mainactivity.InstagramMainActivity"
OUT = ROOT / "data" / "ig_signup_runs.json"
PW = "Asif2026!ig"
BIRTH_YEAR = "1996"
AGE = "30"

SERIAL = "127.0.0.1:5561"
PREFER_SMS = False
FIXED_NUMBER = ""
BOT, SERVICE, COUNTRY = "otpreciver", "Instagram", "Italy V1"
LOG_F = None


def log(msg: str, **kw) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg} " + (" ".join(f"{k}={v}" for k, v in kw.items()))
    print(line, flush=True)
    if LOG_F:
        LOG_F.write(line + "\n")
        LOG_F.flush()


# ------------------------------------------------------------------ adb / ui
def sh(*args, timeout: int = 60) -> str:
    p = subprocess.run(["adb", "-s", SERIAL, *args], capture_output=True, text=True, timeout=timeout)
    return (p.stdout or "") + (p.stderr or "")


def shell(cmd: str, timeout: int = 60) -> str:
    return sh("shell", cmd, timeout=timeout)


def dump() -> list:
    """[(text, desc, rid, bounds, clickable)] — one entry per visible node with text."""
    xml = ""
    for _ in range(3):
        shell("uiautomator dump --compressed /sdcard/ui.xml", timeout=40)
        xml = shell("cat /sdcard/ui.xml", timeout=30)
        if xml.count("<node") > 1:
            break
        time.sleep(0.6)
    out = []
    for m in re.finditer(r"<node [^>]*>", xml):
        d = dict(re.findall(r'([\w-]+)="([^"]*)"', m.group(0)))
        t, c = d.get("text", ""), d.get("content-desc", "")
        if not (t or c):
            continue
        out.append((t, c, d.get("resource-id", "").split("/")[-1], d.get("bounds", ""),
                    d.get("clickable") == "true"))
    return out


def _val(n, field: int) -> str:
    return (n[2] if field == 2 else (n[0] if field == 0 else n[1])).lower()


def has(nodes, *needles, field: int = 0) -> bool:
    for n in nodes:
        v = _val(n, field)
        for needle in needles:
            if needle.lower() in v:
                return True
    return False


def center(bounds: str):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds or "")
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    return (x1 + x2) // 2, (y1 + y2) // 2


def tap_node(nodes, *needles, field: int = 0, prefer_clickable: bool = True) -> bool:
    cand = []
    for n in nodes:
        v = _val(n, field)
        if any(x.lower() in v for x in needles):
            cand.append(n)
    if not cand:
        return False
    if prefer_clickable:
        cand.sort(key=lambda n: 0 if n[4] else 1)
    c = center(cand[0][3])
    if not c:
        return False
    shell(f"input tap {c[0]} {c[1]}")
    return True


SCREEN = {"w": 1080, "h": 2340}


def _scale(w: int, h: int) -> None:
    SCREEN["w"], SCREEN["h"] = w, h


def tap(x: int, y: int) -> None:
    """Blind taps are written for 1080x2340 and scaled to the live screen."""
    sx = SCREEN["w"] / 1080.0
    sy = SCREEN["h"] / 2340.0
    shell(f"input tap {int(x * sx)} {int(y * sy)}")


def typ(text: str) -> None:
    esc = text.replace(" ", "%s")
    shell(f"input text '{esc}'")


SHOT_DIR = None


def shot(name: str) -> None:
    """Screencap the live screen next to the run log — evidence for every abrupt stop."""
    global SHOT_DIR
    try:
        if SHOT_DIR is None:
            SHOT_DIR = ROOT / "screens" / f"ig_signup_{time.strftime('%m%d_%H%M')}"
            SHOT_DIR.mkdir(parents=True, exist_ok=True)
        p = subprocess.run(["adb", "-s", SERIAL, "exec-out", "screencap", "-p"],
                           capture_output=True, timeout=60)
        if p.stdout:
            (SHOT_DIR / f"{len(list(SHOT_DIR.iterdir())):02d}_{name}.png").write_bytes(p.stdout)
    except Exception:  # noqa: BLE001
        pass


def screen_size() -> None:
    """``wm size`` prints physical AND override: the override is the layout the app renders."""
    out = shell("wm size") or ""
    m = re.search(r"Override size:\s*(\d+)x(\d+)", out) or re.search(r"(\d+)x(\d+)", out)
    if m:
        _scale(int(m.group(1)), int(m.group(2)))
        log("screen", w=SCREEN["w"], h=SCREEN["h"], override=bool(re.search(r"Override size", out)))



def has_exact(nodes, *needles, field: int = 1) -> bool:
    for n in nodes:
        if _val(n, field) in {x.lower() for x in needles}:
            return True
    return False


def tap_exact(nodes, *needles, field: int = 1):
    want = {x.lower() for x in needles}
    for n in nodes:
        if _val(n, field) in want:
            c = center(n[3])
            if c:
                shell(f"input tap {c[0]} {c[1]}")
                return True
    return False


def fill_desc(desc: str, value: str, verify: str = "", attempts: int = 4,
              masked: bool = False) -> bool:
    """Tap a field by its content-desc, wipe it, type `value`, verify from the dump.

    ``masked`` skips the read-back check: a password field renders dots, so the value
    can never appear in the dump even when the typing worked.
    """
    want = (verify or value).lower()
    for _ in range(attempts):
        nodes = dump()
        if not (tap_exact(nodes, desc, field=1) or tap_node(nodes, desc, field=1)):
            time.sleep(0.8)
            continue
        time.sleep(1.0)
        shell("input keyevent 123")
        shell("input keyevent " + " ".join(["67"] * max(10, len(value) + 6)))
        time.sleep(0.4)
        typ(value)
        time.sleep(1.2)
        if masked:
            return has(dump(), "password")
        nodes = dump()
        if any(want in (n[0] or "").lower() or want in (n[1] or "").lower() for n in nodes):
            return True
        time.sleep(0.6)
    return False

def wait_for(pred, timeout: float = 20.0, poll: float = 1.0):
    end = time.time() + timeout
    nodes = []
    while time.time() < end:
        nodes = dump()
        if pred(nodes):
            return nodes
        time.sleep(poll)
    return nodes


# ------------------------------------------------------------------ providers
def fresh_number():
    import subprocess as sub
    for _ in range(3):
        p = sub.run([sys.executable, str(ROOT / "scratch" / "tg_number_once.py"),
                     BOT, SERVICE, COUNTRY],
                    capture_output=True, text=True, timeout=600)
        for line in (p.stdout or "").splitlines():
            line = line.strip()
            if line.startswith("{"):
                n = json.loads(line)
                return n["number"], n["full_number"]
        time.sleep(5)
    raise RuntimeError("could not get a number")


def _fresh_number_inproc():
    from tg_numbers import TgNumbers
    tg = TgNumbers(session="all", bot="otpreciver", service="Instagram", country="Italy V1",
                   mode="get", log=lambda m, **k: log("tg", msg=m))
    try:
        n = tg.get_number()
    finally:
        try:
            tg.close()
        except Exception:
            pass
    return n["number"], n["full_number"]


GOOD_DOMAINS = ("linqmail.com", "grabmail.io")     # mixozia.com -> "Input Email is invalid." on 453.x
LAST_EMAIL = ""


def fresh_inbox() -> str:
    """A grabmail address IG accepts: the public pool is random, mixozia.com is refused."""
    from core.grabmail_api import create_inbox
    best = ""
    for _ in range(6):
        addr = create_inbox()
        if not addr:
            continue
        best = best or addr
        if addr.rsplit("@", 1)[-1].lower() in GOOD_DOMAINS:
            return addr
    return best or create_inbox()


def email_code(email: str, timeout_s: int = 150) -> str:
    from core.grabmail_api import list_messages
    end = time.time() + timeout_s
    while time.time() < end:
        try:
            msgs = list_messages(email)
        except Exception:
            msgs = []
        for m in msgs:
            blob = " ".join(str(v) for v in m.values())
            if re.search(r"instagram|meta|facebook", blob, re.I):
                codes = re.findall(r"\b(\d{6})\b", blob)
                if codes:
                    return codes[0]
        time.sleep(2)
    return ""


# ------------------------------------------------------------------ flows
def start_fresh() -> None:
    screen_size()
    shell(f"am force-stop {IG}")
    shell(f"pm clear {IG}", timeout=90)
    shell(f"am start -W -n {MAIN}", timeout=90)
    wait_for(lambda n: has(n, "create new account") or has(n, "username, email"), timeout=40)


def _tap_any(nodes, *needles) -> bool:
    """Tap by visible text OR content-desc — this app splits them across two nodes."""
    return bool(tap_node(nodes, *needles, field=0) or tap_node(nodes, *needles, field=1)
                or tap_exact(nodes, *needles, field=0) or tap_exact(nodes, *needles, field=1))


def goto_email_confirm(nodes) -> bool:
    """Reach "What's your email?" from any confirmation screen this build shows.

    B) "Confirm your account automatically with a phone call" carries a direct
       "Confirm with a code" button (ig7 2026-11-16).
    C) "Send SMS to confirm your account" -> "Try another way" -> "Confirm by email".
       Both labels are matched on text AND content-desc, and every step re-polls for
       up to 6 s first: the transition animations used to make the old fixed-sleep
       version give up on a screen that was simply still rendering.
    """
    for _ in range(10):
        nodes = wait_for(lambda n: has(n, "what's your email") or has(n, "confirm with a code")
                         or has(n, "try another way") or has(n, "didn’t get the code")
                         or has(n, "didn't get the code") or has(n, "confirmation code")
                         or has(n, "confirm by email"), timeout=6)
        if has(nodes, "what's your email"):
            return True
        if has(nodes, "confirm by email"):
            if not _tap_any(nodes, "confirm by email"):
                tap(int(SCREEN["w"] / 2), int(SCREEN["h"] * 0.43))       # sheet row 2
            time.sleep(2.5)
            continue
        if _tap_any(nodes, "confirm with a code"):
            log("otp variant: phone-call screen -> Confirm with a code")
            time.sleep(3.0)
            continue
        if (_tap_any(nodes, "didn't get the code") or _tap_any(nodes, "didn’t get the code")):
            log("otp variant: tapped I didn't get the code")
            time.sleep(2.5)
            sheet = dump()
            rows = [(n[0] or n[1])[:34] for n in sheet if (n[0] or n[1])]
            log("sheet rows", what=" | ".join(rows[:8]))
            if has(sheet, "confirm by email"):
                _tap_any(sheet, "confirm by email")
                time.sleep(2.5)
                continue
            nodes = sheet
            continue
        if _tap_any(nodes, "try another way"):
            log("otp variant: opened another-verification sheet")
            time.sleep(2.5)
            sheet = dump()
            rows = [(n[0] or n[1])[:34] for n in sheet if (n[0] or n[1])]
            log("sheet rows", what=" | ".join(rows[:8]))
            nodes = sheet
            continue
        if has(nodes, "confirmation code"):
            shot("otp_code_only")
            log("otp: straight code-entry screen, no email route offered")
            return False
        time.sleep(1.5)
    return has(dump(), "what's your email")


def begin_phone_signup(number: str, email: str, full_number: str = "") -> str:
    nodes = wait_for(lambda n: has_exact(n, "create new account"), timeout=30)
    if not tap_exact(nodes, "create new account"):
        return "no-create-button"
    time.sleep(2.0)
    nodes = wait_for(lambda n: has(n, "what's your mobile number"), timeout=30)
    if not has(nodes, "what's your mobile number"):
        shot("no_phone_screen")
        return "no-phone-screen"
    if not has_exact(nodes, "mobile number", field=1):
        return "no-phone-field"
    if not fill_desc("mobile number", number, verify=number.replace("+", "")[-6:]):
        shot("phone_fill_failed")
        return "phone-fill-failed"
    nodes = dump()
    if not tap_node(nodes, "next"):
        return "no-next"
    # OTP screen (SMS / WhatsApp / call / callback-SMS) -> switch to email confirmation
    nodes = wait_for(lambda n: has(n, "confirmation code") or has(n, "didn’t get the code")
                     or has(n, "didn't get the code") or has(n, "try another way")
                     or has(n, "confirm with a code") or has(n, "what's your email"), timeout=45)
    if has_exact(nodes, "log in") and has(nodes, "password"):
        return "number-in-use"
    if PREFER_SMS and (has(nodes, "confirmation code") or has(nodes, "didn’t get the code")):
        log("otp: waiting for the provider code (sms/whatsapp)")
        code = otp_from_provider(full_number, 130)
        if code:
            log("otp: got provider code", code=code)
            submit_otp(nodes, code)
            if has(wait_for(lambda n: has(n, "create a password") or has(n, "confirmation code"), 25),
                   "create a password"):
                return "ok"
            log("otp: provider code rejected - falling back to email")
            nodes = dump()
    if not has(nodes, "what's your email"):
        log("otp screen variant", what=" | ".join((n[0] or n[1])[:34] for n in nodes[:5]))
        shot("otp_variant")
        if not goto_email_confirm(nodes):
            shot("no_email_screen")
            return "no-email-screen"
    global LAST_EMAIL
    nodes = wait_for(lambda n: has(n, "what's your email"), timeout=25)
    for mail_try in range(3):
        if mail_try:
            email = fresh_inbox()
            log("email retry", attempt=mail_try + 1, email=email)
        if not fill_desc("email,", email):
            shot("email_fill_failed")
            return "email-fill-failed"
        if not tap_node(dump(), "next"):
            return "no-email-next"
        # The OTP screen can still be on screen when Next is tapped, so give the page
        # time to settle: IG answers either with "Create a password" (email accepted),
        # an inline error, or the activity-restriction notice.
        time.sleep(3.0)
        nodes = dump()
        end = time.time() + 25
        while time.time() < end and not (has(nodes, "create a password") or has(nodes, "email is invalid")
                                         or has(nodes, "restrict certain activity")
                                         or has(nodes, "protect our community")):
            time.sleep(2.0)
            nodes = dump()
        if has(nodes, "restrict certain activity") or has(nodes, "protect our community"):
            shot("restricted")
            log("email step: IG restriction page (account-creation block)")
            LAST_EMAIL = email
            return "restricted"
        if has(nodes, "email is invalid"):
            log("email refused by IG", email=email)
            shot("email_invalid")
            continue
        break
    else:
        LAST_EMAIL = email
        return "email-invalid"
    LAST_EMAIL = email
    if has(nodes, "create a password"):
        log("email: accepted without a code page")
        return "ok"
    code = email_code(email)
    if not code:
        shot("no_email_code")
        return "no-email-code"
    tap_node(nodes, "code input entry field", field=1) or tap(540, 548)
    time.sleep(1.0)
    typ(code)
    time.sleep(1.0)
    tap_node(dump(), "next")
    return "ok"


def otp_from_provider(full: str, timeout_s: float = 120.0) -> str:
    """SMS/WhatsApp code for this number, fetched in its own process."""
    import subprocess as sub
    try:
        p = sub.run([sys.executable, str(ROOT / "scratch" / "tg_wait_once.py"), full, str(timeout_s)],
                    capture_output=True, text=True, timeout=timeout_s + 90)
        for line in (p.stdout or "").splitlines():
            line = line.strip()
            if line.isdigit() and 4 <= len(line) <= 8:
                return line
    except Exception:
        pass
    return ""


def submit_otp(nodes, code: str) -> None:
    tap_node(nodes, "code input entry field", field=1) or tap(540, 548)
    time.sleep(0.9)
    shell("input keyevent 123")
    shell("input keyevent " + " ".join(["67"] * 8))
    typ(code)
    time.sleep(0.9)
    tap_node(dump(), "next")


def pick_birthday() -> bool:
    """Open the date picker and set BIRTH_YEAR on the year wheel.

    The picker is a native NumberPicker: three columns, three visible rows. The wheel
    is tapped on the middle row (year column x=0.295W, y=0.476H), the year is typed
    into the focused wheel, Enter commits it, then SET confirms. All anchor points are
    ratios of the LIVE screen (ig7 renders 1080x2400, not 1080x2340).
    """
    # 453.x offers two shapes: "How old are you?" (age field) and "What's your birthday?"
    # (a date control). Take the age field when it is there — it is one tap instead of wheel math.
    nodes = dump()
    if has(nodes, "how old are you") and has(nodes, "age,"):
        fill_desc("age,", AGE)
        tap_node(dump(), "next")
        nodes = wait_for(lambda n: has(n, "you're setting your birthday") or has(n, "ok"), timeout=15)
        if has(nodes, "ok"):
            tap_node(nodes, "ok")
        log("birthday", mode="age", age=AGE)
        return True
    tap(int(SCREEN["w"] * 0.5), int(SCREEN["h"] * 0.271))          # the Birthday control
    time.sleep(2.0)
    nodes = wait_for(lambda n: has(n, "set date") or has(n, "use date of birth"), timeout=15)
    if has(nodes, "use date of birth"):
        tap_node(nodes, "use date of birth")
        time.sleep(2.0)
        nodes = dump()
    if not has(nodes, "set date"):
        shot("no_date_picker")
        return False
    tap(int(SCREEN["w"] * 0.295), int(SCREEN["h"] * 0.476))        # year wheel, middle row
    time.sleep(1.0)
    shell("input keyevent 123")
    shell("input keyevent " + " ".join(["67"] * 6))
    time.sleep(0.4)
    typ(BIRTH_YEAR)
    time.sleep(0.9)
    shell("input keyevent 66")
    time.sleep(1.5)
    nodes = dump()
    picked = has(nodes, BIRTH_YEAR)
    if not (tap_exact(nodes, "set", field=0) or tap_node(nodes, "set", field=0)):
        tap(int(SCREEN["w"] * 0.693), int(SCREEN["h"] * 0.627))    # SET
    time.sleep(1.6)
    log("birthday", year=BIRTH_YEAR, wheel_ok=picked)
    return picked


def set_password_birthday_name(username_hint: str) -> str:
    nodes = wait_for(lambda n: has(n, "create a password"), timeout=40)
    if not has(nodes, "create a password"):
        shot("no_password_screen")
        return "no-password-screen"
    if not fill_desc("password,", PW, masked=True):
        shot("password_failed")
        return "password-fill-failed"
    nodes = dump()
    tap_node(nodes, "next") or tap(int(SCREEN["w"] * 0.5), int(SCREEN["h"] * 0.35))
    nodes = wait_for(lambda n: has(n, "birthday") or has(n, "what's your name"), timeout=40)
    if has(nodes, "birthday"):
        pick_birthday()
        # after the picker: an age-gate confirm, then the birthday page's own Next
        for _ in range(8):
            nodes = dump()
            if has(nodes, "what's your name"):
                break
            if has(nodes, "ok"):
                tap_node(nodes, "ok")
            elif has(nodes, "birthday"):
                tap_node(nodes, "next")
            else:
                break
            time.sleep(1.8)
    nodes = wait_for(lambda n: has(n, "what's your name"), timeout=25)
    if not has(nodes, "what's your name"):
        shot("no_name_screen")
        return "no-name-screen"
    if not fill_desc("full name,", "Marco Rossi", verify="marco"):
        shot("name_fill_failed")
        return "name-fill-failed"
    tap_node(dump(), "next")
    nodes = wait_for(lambda n: has(n, "create a username") or has(n, "i agree")
                     or has(n, "confirm you're human"), timeout=30)
    if has(nodes, "create a username"):
        if not fill_desc("username,", username_hint, verify=username_hint.split(".")[0]):
            shot("handle_fill_failed")
            return "handle-fill-failed"
        nodes = dump()
        tap_node(nodes, "next")
        nodes = wait_for(lambda n: has(n, "i agree") or has(n, "confirm you're human"), timeout=40)
    # this build can drop the creation and dump the user on the login page instead
    if has(nodes, "log in") and has(nodes, "password") and not has(nodes, "i agree"):
        shot("dropped_to_login")
        log("signup: dropped back to the login screen (creation refused)")
        return "dropped-to-login"
    if not has(nodes, "i agree"):
        shot("no_terms")
        log("signup: no terms screen", what=" | ".join((n[0] or n[1])[:30] for n in nodes[:5]))
        return "no-terms"
    tap_node(nodes, "i agree")
    return "ok"


def finish_result(timeout: float = 45.0) -> str:
    """captcha | feed | stuck:<marker>"""
    end = time.time() + timeout
    nodes = []
    while time.time() < end:
        nodes = dump()
        if has(nodes, "confirm you're human", "confirm youre human"):
            return "captcha"
        if has(nodes, "restrict certain activity") or has(nodes, "protect our community"):
            return "restricted"
        if has(nodes, "feed_tab", field=2) or has(nodes, "allow instagram to access", "only get message",
                                                "create a profile", "follow 5 or more", "add an email",
                                                "see more of what you love"):
            return "nux"
        time.sleep(2)
    marks = [n[0][:28] for n in nodes[:4]]
    return "stuck:" + "|".join(marks)


def walk_nux() -> str:
    """Clear the 7 NUX screens (learned map) until the feed tab bar is visible."""
    for _ in range(16):
        nodes = dump()
        if has(nodes, "feed_tab", field=2):
            return "feed"
        if has(nodes, "permission_allow_button", field=2):
            if tap_node(nodes, "don't allow", "don’t allow", "deny"):
                time.sleep(1.5)
                continue
        for label in ("not now", "decline optional cookies", "skip", "done"):
            if tap_node(nodes, label):
                time.sleep(1.6)
                break
        else:
            if tap_node(nodes, "next") or tap_node(nodes, "turn on"):
                time.sleep(1.6)
            else:
                time.sleep(1.5)
    return "feed" if has(dump(), "feed_tab", field=2) else "no-feed"


def run_attempt(i: int) -> dict:
    rec = {"i": i, "ts": int(time.time())}
    email = fresh_inbox()
    start_fresh()
    number, full = (FIXED_NUMBER, re.sub(r"\D", "", FIXED_NUMBER)) if FIXED_NUMBER else fresh_number()
    rec.update(number=number, contact_email=email)
    log(f"attempt {i}: number={number} email={email}")
    step = begin_phone_signup(number, email, full)
    rec["signup"] = step
    if LAST_EMAIL and LAST_EMAIL != email:
        log("email: switched inbox", old=email, new=LAST_EMAIL)
        rec["contact_email"] = email = LAST_EMAIL
    if step != "ok":
        log(f"attempt {i}: failed at signup", step=step)
        rec["status"] = "fail:" + step
        return rec
    handle_hint = "marco.rossi." + str(random.randint(1000, 9999))
    step = set_password_birthday_name(handle_hint)
    rec["handle_hint"] = handle_hint
    rec["form"] = step
    if step != "ok":
        log(f"attempt {i}: failed at form", step=step)
        rec["status"] = "fail:" + step
        return rec
    res = finish_result()
    rec["after_agree"] = res
    shot("after_agree_" + res.split(":")[0])
    if res == "captcha":
        log(f"attempt {i}: HUMAN CHECK -> abandoning this number/profile")
        rec["status"] = "captcha"
        return rec
    nux = walk_nux()
    rec["nux"] = nux
    shot("after_nux")
    rec["password"] = PW
    handles = [n[0] for n in dump() if re.fullmatch(r"[a-z0-9._]{3,30}", n[0] or "")]
    rec["handle_seen"] = handle_hint
    rec["status"] = "landed" if nux == "feed" else "nux:" + nux
    log(f"attempt {i}: {rec['status']}")
    return rec


def main() -> int:
    global SERIAL, LOG_F, PREFER_SMS, FIXED_NUMBER, BOT, SERVICE, COUNTRY
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", default=SERIAL)
    ap.add_argument("--count", type=int, default=3)
    ap.add_argument("--log", default=str(ROOT / "logs" / "ig_signup_loop.log"))
    ap.add_argument("--prefer-sms", action="store_true", help="wait for the provider OTP before the email fallback")
    ap.add_argument("--number", default="", help="use this +39 number instead of buying one")
    ap.add_argument("--bot", default=BOT)
    ap.add_argument("--service", default=SERVICE)
    ap.add_argument("--country", default=COUNTRY)
    a = ap.parse_args()
    SERIAL = a.serial
    PREFER_SMS = bool(a.prefer_sms)
    BOT, SERVICE, COUNTRY = a.bot, a.service, a.country
    log("source", bot=BOT, service=SERVICE, country=COUNTRY)
    FIXED_NUMBER = (a.number or "").strip()
    Path(a.log).parent.mkdir(parents=True, exist_ok=True)
    LOG_F = open(a.log, "a", encoding="utf-8")
    runs = []
    for i in range(1, a.count + 1):
        try:
            rec = run_attempt(i)
        except Exception as exc:  # noqa: BLE001
            rec = {"i": i, "status": f"error:{type(exc).__name__}:{exc}"}
            log(f"attempt {i} crashed", err=str(exc)[:120])
        runs.append(rec)
        cur = []
        if OUT.exists():
            try:
                cur = json.loads(OUT.read_text())
            except Exception:
                cur = []
        cur.append(rec)
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(cur, indent=2))
        if rec.get("status") == "landed":
            log("landed one — continuing loop as asked")
    log("SUMMARY", landed=sum(1 for r in runs if r.get("status") == "landed"),
        captcha=sum(1 for r in runs if r.get("status") == "captcha"),
        fail=sum(1 for r in runs if str(r.get("status", "")).startswith("fail")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
