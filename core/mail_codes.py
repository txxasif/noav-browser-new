"""Mailbox code readers shared by the IG v2 runner (Linux) and the OTP Lab (all builds): grabmail / priyo / mail.tm."""
from __future__ import annotations

import time


def now_iso() -> str:
    """UTC timestamp (grabmail 'ts' format) — only mail newer than this counts as the login code."""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 60))


def grabmail_login_code(email: str, since_iso: str = "", timeout_s: int = 90):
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


PRIYO_USED: dict = {}


def priyo_code(email: str, timeout_s: int = 50):
    """Signup OTP from a priyo.email inbox (remembered so the later web-login code is a different one)."""
    from core import priyo_api
    c = priyo_api.wait_code(email, timeout_s)
    if c:
        PRIYO_USED.setdefault(email, set()).add(c)
    return c


def priyo_login_code(email: str, since_iso: str = "", timeout_s: int = 90):
    from core import priyo_api
    # the signup mail's subject is '<code> is your Instagram code'; the web-login mail is a different one
    return priyo_api.wait_code(email, timeout_s, exclude=PRIYO_USED.get(email, ()), skip_subject=r"is your Instagram code")


def mailtm_code(email: str, timeout_s: int = 150):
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
