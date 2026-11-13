#!/usr/bin/env python3
"""emu.mailwatch — one-shot inbox read for the v3 list "email box".

Usage:  python -m emu.mailwatch <email> [--timeout 15]
Prints single-line JSON:
  {"ok": true, "email": ..., "code": "123456"|"",
   "subject": "...", "messages": N}

Provider order mirrors the learned flow: priyo.email first (Meta-list
accounts live there), grabmail fallback. The inbox is server-side, so a
wiped/rotated emulator changes nothing — listening works any time.
"""
from __future__ import annotations

import json
import sys


def latest(email: str, timeout_s: int = 15) -> dict:
    out = {"ok": True, "email": email, "code": "", "subject": "", "messages": 0}
    try:
        from core import priyo_api as P
        msgs = P.list_messages(email) or []
        if msgs:
            out["messages"] = len(msgs)
            out["subject"] = str(msgs[0].get("subject") or "")[:160]
            out["code"] = P.code_in(msgs) or ""
            if out["code"]:
                return out
    except Exception:
        pass
    try:
        import re
        from core import grabmail_api as gm
        msgs = gm.list_messages(email) or []
        if msgs and not out["messages"]:
            out["messages"] = len(msgs)
        for m in msgs:
            blob = " ".join(str(v) for v in m.values())
            if re.search(r"instagram|meta|facebook", blob, re.I):
                codes = re.findall(r"\b(\d{6})\b", blob)
                if codes:
                    out["code"] = codes[0]
                    break
    except Exception:
        pass
    return out


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("email")
    ap.add_argument("--timeout", type=int, default=15)
    args = ap.parse_args()
    print(json.dumps(latest(args.email.strip(), args.timeout)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
