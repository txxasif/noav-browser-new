"""emu.zenex — Zenex Network virtual numbers (docs/zenex_api.md): get a number, read its SMS code.

    z = Zenex(os.environ["ZENEX_API_KEY"])
    num = z.get_number("374956XXX")        # {"number": "+374956...", "country": ..., "iso": ...}
    code = z.wait_code(num["full_number"], timeout_s=120)

The key is read from the environment / caller only — never stored in the repo.
"""
from __future__ import annotations

import re
import time
from typing import Dict, List

import requests

BASE = "https://api.zenexnetwork.com"


class ZenexError(RuntimeError):
    pass


class Zenex:
    def __init__(self, key: str, timeout: int = 20):
        if not key:
            raise ZenexError("no Zenex API key")
        self.h = {"mapikey": key}
        self.timeout = timeout

    def ranges(self, service: str = "INSTAGRAM") -> List[dict]:
        """Live routing matrix, best-performing first, filtered to one service."""
        r = requests.get(f"{BASE}/v1/active-ranges", headers=self.h, timeout=self.timeout)
        rows = (r.json().get("data") or {}).get("active_ranges") or []
        rows = [x for x in rows if service.lower() in str(x.get("service", "")).lower()]
        return sorted(rows, key=lambda x: -int(x.get("hits") or 0))

    def get_number(self, rng: str) -> Dict[str, str]:
        r = requests.post(f"{BASE}/v1/getnum", headers=self.h, timeout=self.timeout,
                          json={"range": rng, "is_national": False, "remove_plus": False})
        data = (r.json() or {}).get("data") or {}
        if r.status_code != 200 or not data.get("number"):
            raise ZenexError(f"getnum {rng}: {r.status_code} {r.text[:160]}")
        return data

    def messages(self, full_number: str) -> List[dict]:
        r = requests.get(f"{BASE}/v1/numsuccess/info", headers=self.h, timeout=self.timeout)
        rows = ((r.json() or {}).get("data") or {}).get("otps") or []
        want = re.sub(r"\D", "", full_number)
        # same rule as the OTP Ultra X watcher: '+' stripped, and a match when EITHER digit string contains the
        # other — the feed may list the number with or without the country code
        def same(row_number: str) -> bool:
            got = re.sub(r"\D", "", str(row_number))
            return len(got) >= 6 and len(want) >= 6 and (want in got or got in want)
        return [x for x in rows if same(x.get("number", ""))]

    def wait_code(self, full_number: str, timeout_s: int = 120, skip: int = 0) -> str:
        """First 5-8 digit code in a message for this number (``skip`` = messages already used)."""
        end = time.time() + timeout_s
        while time.time() < end:
            try:
                msgs = self.messages(full_number)
            except requests.RequestException:
                msgs = []
            for m in msgs[skip:]:
                c = re.findall(r"\b(\d{5,8})\b", str(m.get("otp", "")))
                if c:
                    return c[0]
            time.sleep(1.5)                       # docs suggest 3-5 s; 1.5 s halves the OTP wait
        return ""
