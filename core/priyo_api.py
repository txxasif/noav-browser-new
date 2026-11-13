"""priyo.email mailbox provider — the free web UI driven over its Livewire protocol (no browser).

Verified live 2026-10-25:
  * GET /                      -> csrf token + one ``wire:snapshot`` per Livewire component
  * change-account.changeEmailAddress with updates {username, domain}  -> binds THIS session to
    ``username@domain`` (any name on any FREE domain; the address is public, like grabmail)
  * inbox-message  ``__dispatch("fetchMessages")``  -> effects.html = the whole inbox INCLUDING each
    message body, so the OTP is readable straight from it
  * mail from a real MTA arrives within seconds (smtplib to the domain's MX delivered instantly)

The domain pool (~45 free throwaway domains) comes from the page itself, so it stays current.
"""
from __future__ import annotations

import html as _html
import random
import re
import string
import time
from typing import Dict, List, Optional

import requests

BASE = "https://priyo.email"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
last_failure = ""
_sessions: Dict[str, requests.Session] = {}      # address -> bound session


def _hdr(csrf: str) -> dict:
    return {"X-Livewire": "true", "X-CSRF-TOKEN": csrf, "Accept": "application/json"}


def _page(s: requests.Session):
    t = s.get(BASE + "/", timeout=20).text
    csrf = re.search(r'csrf="([^"]+)"', t).group(1)
    comps = {m.group(3): _html.unescape(m.group(1))
             for m in re.finditer(r'wire:snapshot="([^"]+)"[^>]*wire:id="([^"]+)" wire:name="([^"]+)"', t)}
    return csrf, comps, t


def _call(s, csrf, snap, method, params=None, updates=None) -> dict:
    r = s.post(BASE + "/livewire/update", headers=_hdr(csrf), timeout=25, json={
        "_token": csrf, "components": [{"snapshot": snap, "updates": updates or {},
                                         "calls": [{"path": "", "method": method, "params": params or []}]}]})
    r.raise_for_status()
    return (r.json().get("components") or [{}])[0]


def free_domains(snapshot: str) -> List[str]:
    import json
    out: List[str] = []

    def walk(x):
        if isinstance(x, dict):
            if x.get("status") == "random" and x.get("active_status") and x.get("domain"):
                out.append(x["domain"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(json.loads(snapshot)["data"])
    return out


def _bind(s: requests.Session, username: str, domain: str) -> str:
    csrf, comps, _ = _page(s)
    _call(s, csrf, comps["themes.components.change-account"], "changeEmailAddress",
          updates={"username": username, "domain": domain})
    return f"{username}@{domain}"


def create_inbox(domain: Optional[str] = None) -> str:
    """Pick a free domain + random name and bind a session to it. '' on failure (last_failure set)."""
    global last_failure
    last_failure = ""
    try:
        s = requests.Session()
        s.headers["User-Agent"] = UA
        csrf, comps, _ = _page(s)
        dom = domain or random.choice(free_domains(comps["themes.components.change-account"]) or ["maild.site"])
        name = random.choice(string.ascii_lowercase) + "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(9))
        addr = _bind(s, name, dom)
        _sessions[addr] = s
        return addr
    except Exception:  # noqa: BLE001
        last_failure = "down"
        return ""


def _session_for(address: str) -> requests.Session:
    s = _sessions.get(address)
    if s is None:                                     # another process / a revisit: re-bind (inbox is public)
        s = requests.Session()
        s.headers["User-Agent"] = UA
        name, _, dom = address.partition("@")
        _bind(s, name, dom)
        _sessions[address] = s
    return s


def inbox_html(address: str) -> str:
    s = _session_for(address)
    csrf, comps, _ = _page(s)
    c = _call(s, csrf, comps["themes.components.inbox-message"], "__dispatch", params=["fetchMessages", {}])
    return (c.get("effects") or {}).get("html", "")


def list_messages(address: str) -> List[dict]:
    """[{'subject','text','html'}]: one entry per inbox render that has mail (newest content first)."""
    try:
        h = inbox_html(address)
    except Exception:  # noqa: BLE001
        return []
    txt = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", h)))
    if "Empty Inbox" in txt or "Subject:" not in txt:
        return []
    out = []
    for blk in re.split(r"(?=\bTo: )", txt)[1:] or [txt]:
        m = re.search(r"Subject: (.*?) (?:Date:|Content-Type:)", blk)
        out.append({"subject": (m.group(1) if m else "")[:200], "text": blk, "html": h})
    return out


def code_in(messages: List[dict], pattern: str = r"(?<![#\w])(\d{6})(?![\w])", exclude=(), skip_subject: str = "") -> str:
    """First 6-digit code (not in ``exclude``) from a message that mentions Instagram/Meta/Facebook.

    The inbox page carries the mail body HTML-escaped, so unescape it first; the code is the lone number inside a
    tag (``>736514<``). The fallback skips CSS colours (Meta's template has ``color:#141823``) and ids like
    ``delete(191301)``: a code must not be glued to a ``#``, a letter, a digit or a bracket."""
    for m in messages:
        blob = f"{m.get('subject', '')} {m.get('text', '')}"
        if not re.search(r"instagram|meta|facebook", blob, re.I):
            continue
        if skip_subject and re.search(skip_subject, m.get("subject", ""), re.I):
            continue
        body = _html.unescape(m.get("html", ""))
        c = [x for x in (re.findall(r">\s*(\d{6})\s*<", body) + re.findall(pattern, _html.unescape(blob))) if x not in exclude]
        if c:
            return c[0]
    return ""


def wait_code(address: str, timeout_s: int = 60, poll: float = 2.5, exclude=(), skip_subject: str = "") -> str:
    end = time.time() + timeout_s
    while time.time() < end:
        c = code_in(list_messages(address), exclude=exclude, skip_subject=skip_subject)
        if c:
            return c
        time.sleep(poll)
    return ""
