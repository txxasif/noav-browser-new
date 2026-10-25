"""mail.tm mailbox provider — https://api.mail.tm (free, no key).

Domains rotate and are young (the pool had one 2026-09 domain when checked), so they sit on
fewer blocklists than the long-lived public ones. Accounts are real: POST /accounts, then a
JWT from POST /token reads the inbox.
"""
from __future__ import annotations

import random
import string
import time
from typing import Dict, List, Optional

import requests

BASE = "https://api.mail.tm"
_sessions: Dict[str, dict] = {}        # address -> {"password", "token"}
last_failure = ""


def _rand(n: int) -> str:
    return "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(n))


def _domains() -> List[str]:
    r = requests.get(f"{BASE}/domains", timeout=12)
    return [d["domain"] for d in r.json().get("hydra:member", []) if d.get("isActive")]


def create_inbox() -> str:
    """Register a fresh mailbox. Returns the address, or '' on failure (``last_failure`` says why)."""
    global last_failure
    last_failure = ""
    try:
        doms = _domains()
        if not doms:
            last_failure = "other"
            return ""
        address = f"{random.choice(string.ascii_lowercase)}{_rand(9)}@{random.choice(doms)}"
        password = _rand(14)
        r = requests.post(f"{BASE}/accounts", json={"address": address, "password": password}, timeout=15)
        if r.status_code not in (200, 201):
            last_failure = "other"
            return ""
        t = requests.post(f"{BASE}/token", json={"address": address, "password": password}, timeout=15)
        if t.status_code != 200:
            last_failure = "other"
            return ""
        _sessions[address] = {"password": password, "token": t.json()["token"]}
        return address
    except requests.RequestException:
        last_failure = "down"
        return ""


def list_messages(address: str) -> List[dict]:
    """Full messages (subject + intro + text), newest first."""
    s = _sessions.get(address)
    if not s:
        return []
    h = {"Authorization": f"Bearer {s['token']}"}
    r = requests.get(f"{BASE}/messages", headers=h, timeout=12)
    out = []
    for m in (r.json().get("hydra:member", []) if r.status_code == 200 else []):
        body = requests.get(f"{BASE}/messages/{m['id']}", headers=h, timeout=12)
        d = body.json() if body.status_code == 200 else m
        out.append({"from": (m.get("from") or {}).get("address", ""), "subject": m.get("subject", ""),
                    "text": d.get("text", "") or m.get("intro", "")})
    return out


def credentials(address: str) -> Optional[dict]:
    return _sessions.get(address)
