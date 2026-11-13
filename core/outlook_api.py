"""Outlook / Hotmail mailbox provider — accounts come from data/igv2_outlook.json (gitignored).

Each row: {email, password, refresh_token, client_id, used}. The refresh token is exchanged for an IMAP
access token (verified live 2026-10-26: scope outlook.office.com/IMAP.AccessAsUser.All works, Graph does not)
and the inbox is read over IMAP XOAUTH2 on outlook.office365.com. These are real accounts, not throwaway
inboxes: ``create_inbox`` hands out the next unused one and marks it used.
"""
from __future__ import annotations

import email as _email
import fcntl
import imaplib
import json
import os
import re
import time
from email.header import decode_header, make_header
from typing import Dict, Optional

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILE = os.path.join(ROOT, "data", "igv2_outlook.json")
TOKEN_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/token"
SCOPE = "https://outlook.office.com/IMAP.AccessAsUser.All offline_access"
last_failure = ""
_tok: Dict[str, tuple] = {}                       # address -> (access_token, expires_at)


def _rows() -> list:
    try:
        with open(FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


def _locked_update(fn):
    with open(FILE, "r+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        rows = json.load(fh)
        out = fn(rows)
        fh.seek(0)
        fh.truncate()
        json.dump(rows, fh, indent=1)
        return out


def create_inbox(domain: Optional[str] = None) -> str:
    """Next unused account's address ('' when none left)."""
    global last_failure
    last_failure = ""

    def take(rows):
        for r in rows:
            if not r.get("used"):
                r["used"] = True
                return r["email"]
        return ""
    try:
        addr = _locked_update(take)
    except Exception:  # noqa: BLE001
        addr = ""
    if not addr:
        last_failure = "no unused outlook account left in data/igv2_outlook.json"
    return addr


def _row(addr: str) -> Optional[dict]:
    return next((r for r in _rows() if r["email"].lower() == addr.lower()), None)


def _access_token(addr: str) -> str:
    tok = _tok.get(addr)
    if tok and tok[1] > time.time() + 60:
        return tok[0]
    r = _row(addr)
    if not r:
        raise RuntimeError("unknown outlook account")
    j = requests.post(TOKEN_URL, data=dict(client_id=r["client_id"], grant_type="refresh_token",
                                           refresh_token=r["refresh_token"], scope=SCOPE), timeout=30).json()
    if "access_token" not in j:
        raise RuntimeError(f"token: {j.get('error')}")
    if j.get("refresh_token") and j["refresh_token"] != r["refresh_token"]:     # Microsoft rotates it
        def save(rows):
            for x in rows:
                if x["email"].lower() == addr.lower():
                    x["refresh_token"] = j["refresh_token"]
        _locked_update(save)
    _tok[addr] = (j["access_token"], time.time() + int(j.get("expires_in", 3000)))
    return j["access_token"]


def _imap(addr: str) -> imaplib.IMAP4_SSL:
    m = imaplib.IMAP4_SSL("outlook.office365.com", 993, timeout=30)
    auth = f"user={addr}\x01auth=Bearer {_access_token(addr)}\x01\x01"
    m.authenticate("XOAUTH2", lambda _: auth.encode())
    return m


def messages(addr: str, limit: int = 8) -> list:
    """Newest-first [{id, from, subject, ts, text}] from INBOX and Junk."""
    out = []
    m = _imap(addr)
    try:
        for box in ("INBOX", "Junk"):
            if m.select(box, readonly=True)[0] != "OK":
                continue
            ids = (m.search(None, "ALL")[1][0] or b"").split()[-limit:]
            for i in ids:
                raw = m.fetch(i, "(RFC822)")[1][0][1]
                msg = _email.message_from_bytes(raw)
                body = ""
                for part in msg.walk():
                    if part.get_content_type() in ("text/plain", "text/html"):
                        try:
                            body += part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "ignore")
                        except Exception:  # noqa: BLE001
                            pass
                out.append({"id": f"{box}:{i.decode()}", "from": str(make_header(decode_header(msg.get("From", "")))),
                            "subject": str(make_header(decode_header(msg.get("Subject", "")))),
                            "ts": msg.get("Date", ""), "text": body,
                            "_t": _email.utils.parsedate_to_datetime(msg["Date"]).timestamp() if msg.get("Date") else 0})
    finally:
        try:
            m.logout()
        except Exception:  # noqa: BLE001
            pass
    return sorted(out, key=lambda x: x["_t"], reverse=True)


def wait_code(addr: str, timeout_s: int = 90, sender: str = r"instagram|meta|facebook", since: float = 0.0) -> str:
    """6-digit code from the newest Instagram/Meta mail (subject first, then the body's lone number)."""
    end = time.time() + timeout_s
    while time.time() < end:
        try:
            for x in messages(addr):
                if x["_t"] < since or not re.search(sender, x["from"] + x["subject"], re.I):
                    continue
                c = re.findall(r"\b(\d{6})\b", x["subject"]) or re.findall(r">\s*(\d{6})\s*<", x["text"]) \
                    or re.findall(r"\b(\d{6})\b", re.sub(r"<[^>]+>", " ", x["text"]))
                if c:
                    return c[0]
        except Exception:  # noqa: BLE001
            pass
        time.sleep(4)
    return ""
