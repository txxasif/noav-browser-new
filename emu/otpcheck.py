"""emu.otpcheck — find the newest Meta/Instagram OTP for many mailboxes at once.

Providers are tried per address until one yields a code: mailcf (Worker), priyo,
grabmail. Addresses run in parallel. Prints ONE json line:
  [{"email", "code", "provider", "subject", "messages", "error"}, ...]

  python -m emu.otpcheck a@x.site b@y.ovh
"""
from __future__ import annotations

import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

_SENDER = re.compile(r"instagram|meta|facebook", re.I)


def _mailcf(email: str) -> dict:
    from core import mail_reader
    code = mail_reader.latest_code(email, timeout=10)
    return {"code": code or "", "subject": "", "messages": 1 if code else 0}


def _priyo(email: str) -> dict:
    from core import priyo_api as P
    msgs = P.list_messages(email) or []
    return {"code": (P.code_in(msgs) or "") if msgs else "",
            "subject": str(msgs[0].get("subject") or "")[:160] if msgs else "",
            "messages": len(msgs)}


def _grabmail(email: str) -> dict:
    from core import grabmail_api as gm
    msgs = gm.list_messages(email) or []
    code, subject = "", ""
    for m in msgs:
        blob = " ".join(str(v) for v in m.values() if v)
        if not _SENDER.search(blob):
            continue
        subject = subject or str(m.get("subject") or "")[:160]
        found = re.findall(r"(?<![#\w])(\d{6})(?![\w])", blob)
        if found:
            code = found[0]
            break
    return {"code": code, "subject": subject or (str(msgs[0].get("subject") or "")[:160] if msgs else ""),
            "messages": len(msgs)}


PROVIDERS = (("mailcf", _mailcf), ("priyo", _priyo), ("grabmail", _grabmail))


def check(email: str, hint: str = "") -> dict:
    out = {"email": email, "code": "", "provider": "", "subject": "", "messages": 0, "error": ""}
    errs = []
    order = sorted(PROVIDERS, key=lambda p: 0 if p[0] == hint else 1)   # the row's own provider first
    for name, fn in order:
        try:
            r = fn(email)
        except Exception as exc:  # noqa: BLE001 — a dead provider must not hide the others
            errs.append(f"{name}: {str(exc)[:60]}")
            continue
        if r.get("messages") and not out["provider"]:
            out.update(provider=name, subject=r.get("subject", ""), messages=r["messages"])
        if r.get("code"):
            out.update(code=r["code"], provider=name, subject=r.get("subject", "") or out["subject"],
                       messages=max(out["messages"], r.get("messages", 0)))
            return out
    if not out["provider"] and errs:
        out["error"] = "; ".join(errs)[:160]
    return out


def _one(arg: str) -> dict:
    email, _, hint = arg.partition("|")
    return check(email.strip(), hint.strip())


def main(argv: list) -> int:
    args = [e.strip() for e in argv if "@" in e][:30]       # "email" or "email|provider"
    with ThreadPoolExecutor(max_workers=6) as ex:
        res = list(ex.map(_one, args))
    print(json.dumps(res), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
