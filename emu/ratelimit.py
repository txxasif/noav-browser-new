"""emu.ratelimit — per-device account budget (Play Integrity `recentDeviceActivity`).

Google's verdict can carry `recentDeviceActivity` (opt-in per Play Console):
how many integrity tokens this app requested **on that device in the last hour**.

    classic API   LEVEL_1 <=5    LEVEL_2 6-10   LEVEL_3 11-15   LEVEL_4 >15
    standard API  LEVEL_1 <=10   LEVEL_2 11-25  LEVEL_3 26-50   LEVEL_4 >50

A farm that mints accounts back-to-back on one emulator reports LEVEL_4 — a
device-level "hyperactive" signal that no keybox fixes. This module is the
budget check that keeps a slot inside the low band, keyed by adb serial (the
device identity that survives container restarts), with a plain JSON ledger so
it works across processes and slots.

    python -m emu.ratelimit check localhost:5570              # may I take one?
    python -m emu.ratelimit note  localhost:5570              # record a take
    python -m emu.ratelimit take  localhost:5570 --limit 5    # check+note atomically
    python -m emu.ratelimit stats
    python -m emu.ratelimit reset localhost:5570

Library use (caller keeps its own retry policy):

    from emu.ratelimit import take
    ok, used, wait_s = take(serial, limit=5)
    if not ok:
        time.sleep(wait_s)
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Dict, List, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEDGER = os.path.join(ROOT, "data", "device_rate.json")

# classic API LEVEL_2 ceiling: stay out of LEVEL_3/4 entirely
DEFAULT_LIMIT = 5
WINDOW = 3600


def _load() -> Dict[str, List[float]]:
    try:
        with open(LEDGER) as f:
            data = json.load(f)
        return {k: [float(t) for t in v] for k, v in data.items() if isinstance(v, list)}
    except Exception:
        return {}


def _save(data: Dict[str, List[float]]) -> None:
    os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    tmp = LEDGER + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, LEDGER)          # atomic: two slots never interleave a write


def _prune(stamps: List[float], now: float, window: int = WINDOW) -> List[float]:
    return [t for t in stamps if now - t < window]


def check(serial: str, limit: int = DEFAULT_LIMIT, window: int = WINDOW) -> Tuple[bool, int, float]:
    """(allowed, used_in_window, seconds_until_a_slot_frees)."""
    now = time.time()
    stamps = _prune(_load().get(serial, []), now, window)
    if len(stamps) < limit:
        return True, len(stamps), 0.0
    oldest = min(stamps)
    return False, len(stamps), max(0.0, window - (now - oldest))


def note(serial: str, window: int = WINDOW) -> int:
    now = time.time()
    data = _load()
    data[serial] = _prune(data.get(serial, []), now, window) + [now]
    _save(data)
    return len(data[serial])


def take(serial: str, limit: int = DEFAULT_LIMIT, window: int = WINDOW) -> Tuple[bool, int, float]:
    ok, used, wait_s = check(serial, limit, window)
    if not ok:
        return False, used, wait_s
    note(serial, window)
    return True, used + 1, 0.0


def stats() -> Dict[str, dict]:
    now = time.time()
    out = {}
    for serial, stamps in _load().items():
        live = _prune(stamps, now)
        out[serial] = {"used_last_hour": len(live), "level": _level(len(live)),
                       "oldest_age_s": round(now - min(live), 1) if live else None}
    return out


def _level(n: int) -> str:
    return "LEVEL_1" if n <= 5 else "LEVEL_2" if n <= 10 else "LEVEL_3" if n <= 15 else "LEVEL_4"


def _main(argv: List[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "help"
    limit = DEFAULT_LIMIT
    if "--limit" in argv:
        limit = int(argv[argv.index("--limit") + 1])
    if cmd in ("check", "take", "note", "reset") and len(argv) < 3:
        print("serial required", file=sys.stderr)
        return 2
    if cmd == "check":
        ok, used, wait_s = check(argv[2], limit)
        print(json.dumps({"serial": argv[2], "allowed": ok, "used_last_hour": used,
                          "level": _level(used), "wait_s": round(wait_s, 1)}, indent=2))
        return 0 if ok else 1
    if cmd == "take":
        ok, used, wait_s = take(argv[2], limit)
        print(json.dumps({"serial": argv[2], "took": ok, "used_last_hour": used,
                          "level": _level(used), "wait_s": round(wait_s, 1)}, indent=2))
        return 0 if ok else 1
    if cmd == "note":
        print(note(argv[2]))
        return 0
    if cmd == "reset":
        data = _load()
        data.pop(argv[2], None)
        _save(data)
        return 0
    if cmd == "stats":
        print(json.dumps(stats(), indent=2))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
