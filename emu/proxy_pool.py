"""emu.proxy_pool — IG creator proxy pool: storage, smart pick, usage accounting.

One JSON file (``data/igv2_proxies.json``, written atomically under a file lock — the dashboard
server and the creator processes both touch it). Lines are ``host:port:user:pass`` (the format
the operator pastes, e.g. ``proxy.h143.xyz:8080:user-country-US:pass``); a legacy
``data/igv2_proxies.txt`` is imported once.

Smart pick (``pick``): never an unusable (balance/auth/down) or cooling proxy; among the rest
prefer the one with the best banked rate, fewest rate-limit hits and the longest idle time.
A rate-limit ("preblock") puts that proxy to sleep with an escalating cooldown (5 min, 10, 20…
1 h cap) so one burnt range is not hammered while the others work.

CLI (used by the dashboard server):  python -m emu.proxy_pool list|add <text>|remove <id>|probe <id|all>
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import random
import sys
import time
from contextlib import contextmanager
from typing import Dict, List, Optional, Tuple

from emu.proxy_relay import clean_country, extract_country

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
FILE = os.path.join(DATA, "igv2_proxies.json")
LEGACY = os.path.join(DATA, "igv2_proxies.txt")
LOCK = FILE + ".lock"

OUTCOMES = ("banked", "phone", "preblock", "dead", "crashed")
USABLE = ("unknown", "ok")
COOLDOWN_BASE, COOLDOWN_CAP = 300, 3600


@contextmanager
def _locked():
    os.makedirs(DATA, exist_ok=True)
    with open(LOCK, "a+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _load() -> List[dict]:
    try:
        with open(FILE, encoding="utf-8") as fh:
            rows = json.load(fh)
    except (OSError, ValueError):
        rows = []
    if not rows and os.path.exists(LEGACY):            # one-time import of the old text list
        from emu.proxy_relay import parse
        with open(LEGACY, encoding="utf-8") as fh:
            for ln in fh:
                ln = ln.strip()
                if ln and not ln.startswith("#"):
                    try:
                        rows.append(_new(parse(ln)))
                    except Exception:
                        pass
    return rows


def _save(rows: List[dict]) -> None:
    os.makedirs(DATA, exist_ok=True)
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, indent=1)
    os.replace(tmp, FILE)


def _id(p: dict) -> str:
    return hashlib.sha1(f"{p['host']}:{p['port']}:{p['user']}".encode()).hexdigest()[:10]


def _new(p: dict) -> dict:
    return {"id": _id(p), "host": p["host"], "port": int(p["port"]), "user": p["user"],
            "pass": p["pass"], "sticky_fmt": p.get("sticky_fmt", ""), "added_at": int(time.time()),
            "status": "unknown", "checked_at": 0, "last_used": 0, "cooldown_until": 0,
            "streak_preblock": 0,
            "stats": {"tries": 0, "banked": 0, "phone": 0, "preblock": 0, "dead": 0, "crashed": 0,
                      "bytes": 0}}


# ------------------------------------------------------------------ management
def add_lines(text: str) -> Dict[str, int]:
    """Add proxies from pasted text. Returns {added, duplicate, invalid}."""
    from emu.proxy_relay import parse
    out = {"added": 0, "duplicate": 0, "invalid": 0}
    with _locked():
        rows = _load()
        have = {r["id"] for r in rows}
        for ln in (text or "").replace(";", "\n").splitlines():
            ln = ln.strip()
            if not ln or ln.startswith("#"):
                continue
            try:
                p = parse(ln)
                if not p["host"] or not p["port"] or not p["user"]:
                    raise ValueError("incomplete")
            except Exception:
                out["invalid"] += 1
                continue
            row = _new(p)
            if row["id"] in have:
                out["duplicate"] += 1
                continue
            have.add(row["id"])
            rows.append(row)
            out["added"] += 1
        _save(rows)
    return out


def remove(pid: str) -> bool:
    with _locked():
        rows = _load()
        keep = [r for r in rows if r["id"] != pid]
        _save(keep)
        return len(keep) != len(rows)


def probe(pid: str = "all") -> List[dict]:
    """Probe through a throwaway relay; updates ``status``. Returns [{id, status}]."""
    from emu.proxy_relay import ProxyRelay
    with _locked():
        rows = _load()
    res = []
    for r in rows:
        if pid not in ("all", r["id"]):
            continue
        rl = ProxyRelay(r["host"], r["port"], r["user"], r["pass"]).start()
        try:
            st = rl.check()
        finally:
            rl.stop()
        res.append({"id": r["id"], "status": st})
    with _locked():
        rows = _load()
        for x in res:
            for r in rows:
                if r["id"] == x["id"]:
                    r["status"], r["checked_at"] = x["status"], int(time.time())
        _save(rows)
    return res


def public(rows: Optional[List[dict]] = None) -> List[dict]:
    """Rows safe for the dashboard: password never leaves the process, user is masked."""
    if rows is None:
        with _locked():
            rows = _load()
    now = time.time()
    out = []
    for r in rows:
        u = r["user"]
        out.append({"id": r["id"], "host": r["host"], "port": r["port"],
                    "user": (u[:6] + "…" + u[-8:]) if len(u) > 16 else u,
                    "country": extract_country(u),
                    "status": r["status"], "checked_at": r["checked_at"],
                    "last_used": r["last_used"], "stats": r["stats"],
                    "cooldown_left": max(0, int(r["cooldown_until"] - now)),
                    "streak_preblock": r["streak_preblock"], "sticky": bool(r.get("sticky_fmt"))})
    return out


def summary() -> Dict[str, int]:
    with _locked():
        rows = _load()
    tot = {"proxies": len(rows), "usable": 0, "cooling": 0, "tries": 0, "banked": 0, "phone": 0,
           "preblock": 0, "bytes": 0}
    now = time.time()
    for r in rows:
        tot["usable"] += r["status"] in USABLE
        tot["cooling"] += r["cooldown_until"] > now
        for k in ("tries", "banked", "phone", "preblock", "bytes"):
            tot[k] += r["stats"].get(k, 0)
    return tot


# ------------------------------------------------------------------ smart distribution
def _score(r: dict, now: float, country: str = "") -> float:
    st = r["stats"]
    tries = st["tries"]
    rate = (st["banked"] + 0.5) / (tries + 2)                      # smoothed success rate
    idle = min(600.0, now - r["last_used"]) / 600.0                # 0..1: rest the one just used
    pen = 25.0 * r["streak_preblock"] + 2.0 * st["preblock"]
    fit = 8.0 if (country and extract_country(r.get("user", "")) == country) else 0.0
    return 60.0 * rate + 40.0 * idle + fit - pen + random.random() * 8.0


def pick(exclude: Tuple[str, ...] = (), country: str = "") -> Tuple[Optional[dict], int]:
    """(proxy, wait_s). ``wait_s`` > 0 means every usable proxy is cooling: sleep that long first."""
    now = time.time()
    cc = clean_country(country)
    only = [x for x in os.environ.get("IGV2_PROXY_IDS", "").replace(";", ",").split(",") if x.strip()]
    with _locked():
        rows = [r for r in _load() if r["id"] not in exclude and r["status"] in USABLE
                and (not only or r["id"] in only or r["host"] in only)]
    if not rows:
        return None, 0
    ready = [r for r in rows if r["cooldown_until"] <= now]
    if ready:
        return max(ready, key=lambda r: _score(r, now, cc)), 0
    soon = min(rows, key=lambda r: r["cooldown_until"])
    return soon, int(soon["cooldown_until"] - now) + 1


def record(pid: str, outcome: str, nbytes: int = 0) -> None:
    """Account one try: outcome in banked|phone|preblock|dead|crashed; nbytes = relay traffic."""
    if outcome not in OUTCOMES:
        outcome = "dead"
    now = int(time.time())
    with _locked():
        rows = _load()
        for r in rows:
            if r["id"] != pid:
                continue
            st = r["stats"]
            st["tries"] += 1
            st[outcome] = st.get(outcome, 0) + 1
            st["bytes"] += int(nbytes)
            r["last_used"] = now
            if outcome == "preblock":
                r["streak_preblock"] += 1
                r["cooldown_until"] = now + min(COOLDOWN_CAP, COOLDOWN_BASE * 2 ** (r["streak_preblock"] - 1))
            elif outcome in ("banked", "phone"):
                r["streak_preblock"] = 0                         # reached the captcha: IP not rate-limited
            break
        _save(rows)


def mark_status(pid: str, status: str) -> None:
    with _locked():
        rows = _load()
        for r in rows:
            if r["id"] == pid:
                r["status"], r["checked_at"] = status, int(time.time())
        _save(rows)


def get(pid: str) -> Optional[dict]:
    with _locked():
        return next((r for r in _load() if r["id"] == pid), None)


# ------------------------------------------------------------------ CLI
def _main(argv: List[str]) -> int:
    cmd = argv[0] if argv else "list"
    if cmd == "list":
        out = {"proxies": public(), "summary": summary()}
    elif cmd == "add":
        out = add_lines(sys.stdin.read() if len(argv) < 2 else argv[1])
    elif cmd == "remove":
        out = {"removed": remove(argv[1])}
    elif cmd == "probe":
        out = {"results": probe(argv[1] if len(argv) > 1 else "all")}
    else:
        out = {"error": f"unknown command {cmd}"}
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
