"""VPN server swap for IP-throttled Meta/IG runs (NordVPN or ProtonVPN).

The tunnel is system-wide, so one swap affects every running slot. That is
why a swap works like this, at any Parallel value:

* a swap is *requested* (by an IP-type failure streak, a Meta checkpoint block, or
  the server being in use too long);
* new accounts wait at ``enter_cycle()`` while the running ones finish;
* when nothing is running, the swap runs and the waiting accounts continue on the
  new server. If running accounts are still busy after ``NORD_ROTATE_DRAIN_S``
  seconds, the swap is forced;
* the next city is picked from its own record: cities whose accounts hit fewer IP
  failures are picked more often, but every city can still be picked.
* if every connect attempt fails, new accounts are held back, so nothing runs on the
  real IP.

Two providers are supported; exactly one runs at a time (``VPN_PROVIDER``):

* ``nord`` (default) — ``nordvpn`` CLI, one city per connect (Canada / USA / Singapore).
* ``proton`` — ``protonvpn`` CLI, one *logical server* per connect (``TG#17``), picked
  from the CLI's own cached ``serverlist.json`` because Proton's "fastest server"
  would return the same exit IP on every swap.

``VPN_COUNTRY`` (e.g. ``TG`` or ``US,CA``) narrows either pool to those countries —
the dashboard sets it from the Add-number ranges, so a Togo number is always bought
from a Togolese exit IP.

Enable with ``NORD_ROTATE=1`` or ``PROTON_ROTATE=1``.
"""
from __future__ import annotations

import atexit
import contextlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from collections import Counter, defaultdict, deque
from typing import Optional

try:
    import fcntl
except ImportError:  # Windows: no cross-process lock (VPN rotate is off in that build anyway)
    fcntl = None

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Cities as the NordVPN CLI names them (``nordvpn cities CA`` / ``US``; Singapore has one city).
POOL: list[tuple[str, str]] = (
    [("Italy", c) for c in ("Milan", "Palermo", "Rome")]
    + [("Canada", c) for c in ("Calgary", "Montreal", "Toronto", "Vancouver")]
    + [("Singapore", "Singapore")]
    + [("United_States", c) for c in (
        "Albuquerque", "Anchorage", "Ashburn", "Atlanta", "Baltimore", "Billings",
        "Boise", "Boston", "Buffalo", "Burlington", "Charleston", "Charlotte",
        "Cheyenne", "Chicago", "Columbus", "Dallas", "Denver", "Des_Moines", "Detroit",
        "Fargo", "Honolulu", "Houston", "Huntington", "Indianapolis", "Jackson",
        "Kansas_City", "Las_Vegas", "Lewiston", "Little_Rock", "Los_Angeles",
        "Louisville", "McAllen", "Miami", "Milwaukee", "Minneapolis", "Montgomery",
        "Nashua", "Nashville", "New_Haven", "New_Orleans", "New_York", "Oklahoma_City",
        "Omaha", "Phoenix", "Pittsburgh", "Portland", "Providence", "Saint_Louis",
        "Salt_Lake_City", "San_Francisco", "Seattle", "Sioux_Falls", "Trenton",
        "Wichita", "Wilmington")]
)

# ProtonVPN pool for now: only Cameroon / Togo / Guinea (Republic of Guinea) servers.
# Those are the countries the current Add-number ranges buy from, and NordVPN has no
# servers there at all. Override with PROTON_ROTATE_COUNTRIES=CM,TG,GN.
PROTON_DEFAULT_COUNTRIES = ("IT", "CM", "TG", "GN")
PROTON_SERVERLIST = os.path.expanduser("~/.cache/Proton/VPN/serverlist.json")

# NordVPN pool country names -> ISO-2, so one VPN_COUNTRY filter fits both providers.
NORD_ISO = {"United_States": "US", "Canada": "CA", "Singapore": "SG", "Italy": "IT"}

# Proton pick weight per country (env PROTON_WEIGHT_<CC>); equal by default.
PROTON_WEIGHT: dict = {}

PROVIDERS = {"nord": {"label": "NordVPN", "bin": "nordvpn"},
             "proton": {"label": "ProtonVPN", "bin": "protonvpn"}}

# Minimum seconds between two swap requests, so a block does not make us hop endlessly.
COOLDOWN_S = 60.0
CONNECT_TIMEOUT_S = 120


def connect_timeout_s() -> int:
    """Seconds one connect may take before it counts as failed (env VPN_CONNECT_TIMEOUT_S, default 60)."""
    try:
        return max(15, int(os.environ.get("VPN_CONNECT_TIMEOUT_S", "60")))
    except ValueError:
        return 60
CONNECT_ATTEMPTS = 3
RECOVER = "recover after a failed swap"

# Failure text that points at the IP, taken from the run logs. The Instagram
# "Can't find account" / "no sessionid" failures are NOT here: they are an account
# provisioning problem, and a new server does not fix them.
IP_FAIL_MARKERS = (
    "throttled",                                  # meta.ai click did not leave meta.ai
    "Oops! Something went wrong",                 # Meta error page on the code screen
    "429",                                        # rate limited
    "Try again later",
    "automated queries",
    "MetaCheckpointBlocked",
    "Mobile number required",                     # phone wall
    "Meta confirmation code screen not found",
    "Meta confirmation code not received",        # a blocked IP gets no mail either
    # Meta's login throttle (OTP Lab): the saved session dies too, so a new exit IP is the fix.
    "access denied",
    "temporarily blocked",
    # 8 fresh random-hex usernames all "taken" is not a collision: Instagram is
    # soft-blocking this IP, so a new server is the fix.
    "Username not accepted by Instagram",
)

_state = threading.Lock()        # guards the fields below
_swap_lock = threading.Lock()    # one swap at a time
_active = 0                      # accounts running right now
_pending: Optional[str] = None   # swap requested, waiting for running accounts
_halted = False                  # last swap failed on every city: hold new accounts
_disabled_reason: Optional[str] = None  # pool empty for this provider/country: rotation is off
_last_city: Optional[tuple[str, str]] = None
_last_at = 0.0                   # monotonic time of the last successful connect
_ip_streak = 0
_stats: dict = {}                # city -> [ok_accounts, ip_fail_accounts]
_window: deque = deque(maxlen=20)      # per finished account: True = IP-type failure
_any_window: deque = deque(maxlen=20)  # per finished account: True = did not complete (any cause)
_episode: Optional[dict] = None    # the server currently in use, with its counts so far


# ---- cross-process state: the Meta creator and OTP Lab are separate processes on ONE system-wide tunnel.
# They share data/vpn_rotate_shared.json under a file lock so that a swap is requested once, waits for the
# running accounts of BOTH, runs once, and a block that was already fixed by the other process's swap
# does not trigger a second one.
_tl = threading.local()          # the shared swap epoch seen when this thread's account started


def _shared_path() -> str:
    return os.environ.get("VPN_SHARED_STATE") or os.path.join(ROOT_DIR, "data", "vpn_rotate_shared.json")


@contextlib.contextmanager
def _xlock(suffix: str = ".lock"):
    """Exclusive cross-process lock (``.lock`` guards the state file, ``.swap`` is held for a whole swap)."""
    fh = None
    try:
        path = _shared_path() + suffix
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fh = open(path, "a+")
        if fcntl:
            fcntl.flock(fh, fcntl.LOCK_EX)
    except OSError:
        pass
    try:
        yield
    finally:
        if fh is not None:
            try:
                if fcntl:
                    fcntl.flock(fh, fcntl.LOCK_UN)
            finally:
                fh.close()


def role() -> str:
    """Who this process is on the shared tunnel: "creator" (Meta creator, the default) or "otp" (OTP Lab).
    The creator has priority: OTP Lab never starts a swap while the creator has accounts running, and a creator
    swap only gives OTP Lab's running accounts a short grace (OTP_GRACE_S) before it goes ahead."""
    return "otp" if (os.environ.get("VPN_ROLE") or "").strip().lower() == "otp" else "creator"


OTP_GRACE_S = 60.0


def _pid_alive(pid) -> bool:
    if os.name != "posix":
        return True
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False


def _smod(fn):
    """Read-modify-write the shared state under the lock; returns fn(state), or None when sharing is unavailable
    (then every process just behaves as before, on its own)."""
    try:
        with _xlock():
            try:
                with open(_shared_path(), encoding="utf-8") as fh:
                    d = json.load(fh)
            except (OSError, ValueError):
                d = {}
            d.setdefault("epoch", 0)
            d.setdefault("pending", None)
            d.setdefault("pending_at", 0.0)
            d.setdefault("server", None)
            d["active"] = {k: n for k, n in (d.get("active") or {}).items() if n and _pid_alive(k)}
            d["roles"] = {k: r for k, r in (d.get("roles") or {}).items() if _pid_alive(k)}
            d["critical"] = {k: n for k, n in (d.get("critical") or {}).items() if n and _pid_alive(k)}
            if d["pending"] and time.time() - float(d.get("pending_at") or 0) > 900:
                d["pending"], d["pending_at"] = None, 0.0     # a swap request nobody served for 15 min is a leftover of a killed run
            out = fn(d)
            tmp = _shared_path() + f".tmp{os.getpid()}"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(d, fh)
            os.replace(tmp, _shared_path())
            return out
    except Exception:  # noqa: BLE001
        return None


def _shared_active(delta: int) -> Optional[int]:
    me = str(os.getpid())
    def f(d):
        d["active"][me] = max(0, int(d["active"].get(me, 0)) + delta)
        d["roles"][me] = role()
        return d["epoch"]
    return _smod(f)


def protect(delta: int) -> None:
    """Mark/unmark one of this process's running accounts as PROTECTED: it already paid for something (OTP Lab: a
    bought Zenex number waiting for its SMS code), so no swap may cut it off."""
    if not enabled():
        return
    me = str(os.getpid())
    _smod(lambda d: d["critical"].__setitem__(me, max(0, int(d["critical"].get(me, 0)) + delta)))


def _others_busy(d: dict, pending_at: float) -> int:
    """Accounts running in OTHER processes that a swap must wait for. Protected accounts always count. For a
    creator swap, OTP Lab's unprotected accounts (still logging in) only count during the first OTP_GRACE_S."""
    me = str(os.getpid())
    n = 0
    for pid, cnt in d["active"].items():
        if pid == me:
            continue
        if role() == "creator" and d["roles"].get(pid) == "otp":
            crit = min(cnt, int(d["critical"].get(pid, 0)))
            n += crit
            if time.time() - (pending_at or 0) < OTP_GRACE_S:
                n += cnt - crit
            continue
        n += cnt
    return n


def _creator_active(d: dict) -> bool:
    return any(cnt and d["roles"].get(pid) == "creator" for pid, cnt in d["active"].items() if pid != str(os.getpid()))


def provider() -> str:
    """Which VPN owns the tunnel this run: ``nord`` (default) or ``proton``."""
    name = (os.environ.get("VPN_PROVIDER") or "nord").strip().lower()
    return name if name in PROVIDERS else "nord"


def label() -> str:
    return PROVIDERS[provider()]["label"]


def country_filter() -> tuple[str, ...]:
    """ISO-2 codes the pool is limited to (from the Add-number ranges). Empty = no limit."""
    return tuple(dict.fromkeys(
        code for code in (c.strip().upper() for c in os.environ.get("VPN_COUNTRY", "").split(","))
        if len(code) == 2 and code.isalpha()))


def _opt(key: str, default: str) -> str:
    """Provider-prefixed knob, falling back to the shared legacy NORD_ROTATE_* names."""
    for name in (f"{provider().upper()}_ROTATE_{key}", f"NORD_ROTATE_{key}", f"VPN_ROTATE_{key}"):
        val = os.environ.get(name)
        if val not in (None, ""):
            return val
    return default


def stats_path() -> str:
    """JSON-lines file with one record per server episode, one file per provider."""
    if provider() == "proton":
        return os.environ.get("PROTON_ROTATE_STATS") or os.path.join(ROOT_DIR, "proton_rotate_stats.jsonl")
    return os.environ.get("NORD_ROTATE_STATS") or os.path.join(ROOT_DIR, "nord_rotate_stats.jsonl")


def enabled() -> bool:
    if _disabled_reason:
        return False
    key = "PROTON_ROTATE" if provider() == "proton" else "NORD_ROTATE"
    raw = os.environ.get(key)
    if raw is None:
        raw = os.environ.get("NORD_ROTATE", "0")  # legacy single-flag setups stay NordVPN
    return str(raw).strip().lower() in ("1", "true", "on", "yes")


def max_age_s() -> float:
    """How long one server may stay in use before the next account moves on (0 = off)."""
    try:
        return max(0.0, float(_opt("MAX_AGE_MIN", "0")) * 60)
    except ValueError:
        return 0.0


def streak_needed() -> int:
    try:
        return max(1, int(_opt("STREAK", "2")))
    except ValueError:
        return 2


def window_size() -> int:
    """How many finished accounts the failure-share rule looks at."""
    try:
        return max(2, int(_opt("WINDOW", "20")))
    except ValueError:
        return 20


def fail_share() -> float:
    """Share of failed accounts in the window that queues a swap (0.5 = half)."""
    try:
        return min(1.0, max(0.0, float(_opt("FAIL_SHARE", "0.5"))))
    except ValueError:
        return 0.5


def any_fail_share() -> float:
    """Share of accounts that did not complete (any cause) that queues a swap (0.8 = 4 in 5)."""
    try:
        return min(1.0, max(0.0, float(_opt("ANY_SHARE", "0.8"))))
    except ValueError:
        return 0.8


def classify_failure(message: str) -> str:
    """Category of a failed account. Only "ip" and "ip_block" can be fixed by a new server.

    "account": Instagram answered "Can't find account" / no sessionid. That follows a
    username that was rejected earlier, so the account never existed. A new server
    does not fix it, so it is counted but never triggers a swap.
    """
    text = (message or "").lower()
    if "metacheckpointblocked" in text:
        return "ip_block"
    if any(m.lower() in text for m in IP_FAIL_MARKERS):
        return "ip"
    if "no sessionid" in text or "can't find account" in text:
        return "account"
    return "other"


def _new_episode(city) -> dict:
    return {"city": f"{city[0]} / {city[1]}" if city else "(before first swap)",
            "started": time.time(), "ok": 0, "fail": 0, "cats": {}}


def _close_episode(reason: str, log=print) -> None:
    """Write the server episode that just ended to the stats file and log its summary."""
    global _episode
    with _state:
        ep, _episode = _episode, None
    if ep is None:
        return
    n = ep["ok"] + ep["fail"]
    rec = dict(ep, ended=time.time(), accounts=n,
               fail_share=round(ep["fail"] / n, 3) if n else None,
               minutes=round((time.time() - ep["started"]) / 60, 1), close_reason=reason)
    try:
        with open(stats_path(), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    except OSError as exc:
        log(f"[⚠️] {label()} stats not written: {exc}")
    share = f"{rec['fail_share']:.0%}" if rec["fail_share"] is not None else "n/a"
    log(f"[📊] {label()} {rec['city']}: {n} accounts, {ep['ok']} ok, {ep['fail']} failed ({share}), "
        f"{rec['minutes']} min — closed: {reason}")


def report(path: Optional[str] = None) -> str:
    """Per-server summary of every closed episode in the stats file, worst server first."""
    path = path or stats_path()
    try:
        with open(path, encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
    except FileNotFoundError:
        return f"no stats yet ({path})"
    if not rows:
        return "no closed episodes yet"
    agg: dict = defaultdict(lambda: {"eps": 0, "accounts": 0, "ok": 0, "fail": 0, "minutes": 0.0})
    for r in rows:
        a = agg[r["city"]]
        a["eps"] += 1
        a["accounts"] += r["accounts"]
        a["ok"] += r["ok"]
        a["fail"] += r["fail"]
        a["minutes"] += r["minutes"]
    out = [f"{'server':28} {'eps':>4} {'accts':>6} {'ok':>6} {'fail%':>6} {'min/ep':>7}"]
    for city, a in sorted(agg.items(), key=lambda kv: -kv[1]["fail"] / max(1, kv[1]["accounts"])):
        share = 100 * a["fail"] / a["accounts"] if a["accounts"] else 0
        out.append(f"{city:28} {a['eps']:>4} {a['accounts']:>6} {a['ok']:>6} {share:>5.0f}% "
                   f"{a['minutes'] / a['eps']:>7.1f}")
    span_h = max(1e-9, (max(r["ended"] for r in rows) - min(r["started"] for r in rows)) / 3600)
    total = sum(r["accounts"] for r in rows)
    fails = sum(r["fail"] for r in rows)
    out.append("")
    out.append(f"run span {span_h:.2f} h · swaps {len(rows)} ({len(rows) / span_h:.1f}/h) · "
               f"accounts {total} · overall fail {100 * fails / max(1, total):.0f}%")
    out.append("swap reasons: " + ", ".join(f"{k} ×{v}" for k, v in Counter(r["close_reason"] for r in rows).most_common()))
    cats: Counter = Counter()
    for r in rows:
        cats.update(r.get("cats") or {})
    if cats:
        out.append("failure types: " + ", ".join(f"{k} ×{v}" for k, v in cats.most_common()))
    return "\n".join(out)


def _record_window(category: str, log=print) -> None:
    """Record one finished account by category. Queue a swap when a full window is mostly IP blocks.

    The window holds one flag per account: True when the account failed for an IP reason.
    Account and other failures are counted in the episode record but never queue a swap.
    """
    global _window, _any_window, _episode
    size = window_size()
    ok = category == "ok"
    is_ip = category in ("ip", "ip_block")
    trigger = None
    share = 0.0
    with _state:
        if _episode is None:
            _episode = _new_episode(_last_city)
        _episode["ok" if ok else "fail"] += 1
        _episode["cats"][category] = _episode["cats"].get(category, 0) + 1
        if _window.maxlen != size:
            _window = deque(_window, maxlen=size)
        if _any_window.maxlen != size:
            _any_window = deque(_any_window, maxlen=size)
        _window.append(is_ip)
        # A rejected username is not a network problem, so it never counts toward switching.
        _any_window.append(not ok and category != "username")
        # Rule 1: the run is not completing accounts (any cause) — e.g. a parallel
        # slot keeps failing to finish Instagram creation.
        if len(_any_window) == size:
            not_done = sum(_any_window)
            share = not_done / size
            if share >= any_fail_share():
                trigger = f"{not_done} of the last {size} accounts did not finish"
        # Rule 2: IP blocks dominate the window.
        if trigger is None and len(_window) == size:
            ip_fails = sum(_window)
            share = ip_fails / size
            if share >= fail_share():
                trigger = f"{ip_fails} of the last {size} accounts hit an IP block"
        if trigger is not None:
            _window.clear()
            _any_window.clear()
    if trigger is not None:
        request_swap(f"{trigger} ({share:.0%})", log)


def drain_max_s() -> float:
    try:
        return max(0.0, float(_opt("DRAIN_S", "300")))
    except ValueError:
        return 300.0


def _cli(*args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    """Run the CLI of the active provider (``nordvpn`` or ``protonvpn``)."""
    binary = PROVIDERS[provider()]["bin"]
    return subprocess.run([shutil.which(binary) or binary, *args],
                          capture_output=True, text=True, timeout=timeout)


def _nord(*args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    """Alias kept for callers that pinned the NordVPN binary."""
    binary = shutil.which("nordvpn") or "nordvpn"
    return subprocess.run([binary, *args], capture_output=True, text=True, timeout=timeout)


def _status() -> dict:
    out = _cli("status", timeout=15).stdout or ""
    return {k.strip(): v.strip() for k, v in re.findall(r"^([A-Za-z][A-Za-z ]*?):\s*(.+)$", out, re.M)}


def _norm(name: str) -> str:
    return re.sub(r"[\s_]+", " ", name or "").strip().lower()


# ---------------------------------------------------------------- ProtonVPN pool

_proton_cache: dict = {"at": 0.0, "servers": []}


def _proton_servers(refreshed: bool = False) -> list[dict]:
    """Logical servers ProtonVPN may connect to, read from the CLI's own cached server list.

    Proton's ``connect --country XX`` always picks the *fastest* server, which would
    return the same exit IP on every swap. Connecting by name (``TG#17``) is the only
    way to actually change the IP, so the pool is a list of server names. The cache
    carries each server's tier, so a Free account never picks a Plus-only server.
    """
    now = time.time()
    if _proton_cache["servers"] and now - _proton_cache["at"] < 3600:
        return _proton_cache["servers"]
    path = os.environ.get("PROTON_SERVERLIST") or PROTON_SERVERLIST
    data = None
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = None
    max_tier = int((data or {}).get("MaxTier") or 0)
    allowed = {c.strip().upper() for c in
               (os.environ.get("PROTON_ROTATE_COUNTRIES")
                or ",".join(PROTON_DEFAULT_COUNTRIES)).split(",") if c.strip()}
    servers = []
    for s in (data or {}).get("LogicalServers") or []:
        name = str(s.get("Name") or "")
        cc = str(s.get("ExitCountry") or "").upper()
        if not name or len(cc) != 2 or cc not in allowed:
            continue
        if int(s.get("Tier") or 0) > max_tier or s.get("Status") is False:
            continue
        # Secure Core (IS-/SE- entry) and Tor (…-TOR) exit somewhere else than the label says.
        if name.endswith("-TOR") or name.split("-")[0] in ("IS", "SE"):
            continue
        servers.append({"name": name, "country": cc, "city": str(s.get("City") or ""),
                        "score": float(s.get("Score") or 0), "load": int(s.get("Load") or 0)})
    if data is None and not refreshed:
        # No cached server list at all: `countries list` makes the CLI download one,
        # then a single re-read. (A stale file is refreshed by the CLI on connect.)
        try:
            _cli("countries", "list", timeout=120)
        except Exception:  # noqa: BLE001 — daemon down; the empty pool says so
            pass
        return _proton_servers(refreshed=True)
    _proton_cache.update(at=now, servers=servers)
    return servers


def _proton_targets() -> list[tuple[str, str]]:
    return [(s["country"], s["name"]) for s in _proton_servers()]


def pool_countries(prov: Optional[str] = None) -> dict:
    """{ISO-2: usable server count} for a provider's pool, after the VPN_COUNTRY filter."""
    name = (prov or provider()).strip().lower()
    wanted = country_filter()
    if name == "proton":
        counts = Counter(s["country"] for s in _proton_servers()
                         if not wanted or s["country"] in wanted)
    else:
        counts = Counter(NORD_ISO.get(c, c) for c, _ in POOL
                         if not wanted or NORD_ISO.get(c) in wanted)
    return dict(sorted(counts.items()))


IP_ECHO_URLS = ("https://api.ipify.org", "https://ifconfig.me/ip",
                "https://icanhazip.com", "https://api.my-ip.io/ip")


def public_ip(timeout: int = 10) -> Optional[str]:
    """Exit IP as the internet sees it (through the tunnel when routing is on).

    Several echo services, because the tunnel drops the first request while routes
    settle and one blocked endpoint must not abort a swap.
    """
    for url in IP_ECHO_URLS:
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                ip = resp.read().decode("utf-8", "replace").strip()
        except Exception:
            continue
        if re.fullmatch(r"[0-9a-fA-F:.]{3,45}", ip or ""):
            return ip
    return None


def _exit_ip_after_connect(attempts: int = 6, wait_s: float = 5.0) -> Optional[str]:
    """The route takes a few seconds to settle after connect, so retry the IP check."""
    for _ in range(attempts):
        ip = public_ip()
        if ip:
            return ip
        time.sleep(wait_s)
    return None


def _score(city) -> float:
    """Laplace-smoothed share of accounts that were not IP-blocked on this city."""
    ok, fail = _stats.get(city, [0, 0])
    return (ok + 1) / (ok + fail + 2)


_history_loaded = False
_exit_hook = False


def _current_target(st: dict, targets: list) -> Optional[tuple[str, str]]:
    """The pool entry the tunnel is already on, so the next pick moves somewhere else."""
    if provider() == "proton":
        raw = _norm(f"{st.get('Server', '')} {st.get('Hostname', '')}")
        return next((t for t in targets if _norm(t[1]) and _norm(t[1]) in raw), None)
    city = _norm(st.get("City", ""))
    return next((t for t in targets if _norm(t[1]) == city), None)


def _decay(at) -> float:
    """Weight of a past episode: halves every PROTON_STATS_HALF_LIFE_H hours (default 24; 0 = no decay)."""
    try:
        half = float(os.environ.get("PROTON_STATS_HALF_LIFE_H", "24")) * 3600
        return 0.5 ** ((time.time() - float(at)) / half) if half > 0 and at else 1.0
    except (TypeError, ValueError):
        return 1.0


def _ensure_history() -> None:
    """Once per process: seed server records from past runs and learn the current server.

    A new process would otherwise start blind: no record of which servers worked, and no
    idea which one the VPN is on, so it could pick the same one again.
    """
    global _history_loaded, _last_city
    with _state:
        if _history_loaded:
            return
        _history_loaded = True
    rows = []
    try:
        with open(stats_path(), encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
    except (OSError, ValueError):
        rows = []
    targets = _targets()
    seen_targets = set(targets)
    with _state:
        for r in rows:
            parts = str(r.get("city", "")).split(" / ")
            key = (parts[0], parts[1]) if len(parts) == 2 else None
            if key not in seen_targets:
                continue
            cats = r.get("cats") or {}
            bad = int(cats.get("ip", 0)) + int(cats.get("ip_block", 0))
            seen = _stats.setdefault(key, [0, 0])
            w = _decay(r.get("ended") or r.get("started"))
            seen[0] += int(r.get("ok", 0)) * w
            seen[1] += bad * w
    try:
        match = _current_target(_status(), targets)
        with _state:
            if match and _last_city is None:
                _last_city = match
    except Exception:  # noqa: BLE001 — VPN CLI missing or not connected
        pass


def _targets() -> list[tuple[str, str]]:
    """Every server this provider may use right now, after the VPN_COUNTRY filter."""
    wanted = country_filter()
    if provider() == "proton":
        pool = _proton_targets()
        return [t for t in pool if not wanted or t[0] in wanted]
    return [p for p in POOL if not wanted or NORD_ISO.get(p[0]) in wanted]


# Pick weight per country on top of each server's record: Canada and Singapore are
# used less than the US cities. Never 0, so they can still be picked.
COUNTRY_WEIGHT = {"Canada": 0.25, "Singapore": 0.15}


def country_weight(country: str) -> float:
    """Pick-weight multiplier; override with NORD_WEIGHT_CANADA / NORD_WEIGHT_SINGAPORE."""
    default = COUNTRY_WEIGHT.get(country, 1.0)
    try:
        val = float(os.environ.get(f"NORD_WEIGHT_{country.upper()}", default))
    except ValueError:
        val = default
    return max(0.01, val)


def _weight(target: tuple[str, str]) -> float:
    """Pick-weight multiplier for a pool entry, whichever provider owns it."""
    country = target[0]
    if provider() == "proton":
        default = PROTON_WEIGHT.get(country, 1.0)
        try:
            val = float(os.environ.get(f"PROTON_WEIGHT_{country}", default))
        except ValueError:
            val = default
        return max(0.01, val)
    return country_weight(country)


def _pick_city() -> tuple[str, str]:
    """Random NordVPN city weighted by its record, never the city just used."""
    return _pick_target()


# ---- ProtonVPN: rank + flags. Servers are taken best-rank first (Proton's own Score,
# lower = closer/less loaded, weighed by our own ok/blocked record per server). A server that was swapped away from because of an IP
# problem is flagged with the time; flagged servers are skipped while any unflagged one
# is left, and when all are flagged the OLDEST flag is reused first.
def _flags_path() -> str:
    return os.environ.get("PROTON_ROTATE_FLAGS") or os.path.join(ROOT_DIR, "proton_rotate_flags.json")


def _load_flags() -> dict:
    try:
        with open(_flags_path(), encoding="utf-8") as fh:
            return {str(k): float(v) for k, v in (json.load(fh) or {}).items()}
    except (OSError, ValueError, TypeError):
        return {}


def _flag_server(target, log=print) -> None:
    """Mark a server bad now (it got an IP block). Proton only; kept across runs."""
    if provider() != "proton" or not target:
        return
    flags = _load_flags()
    flags[target[1]] = time.time()
    try:
        with open(_flags_path(), "w", encoding="utf-8") as fh:
            json.dump(flags, fh)
    except OSError as exc:
        log(f"[⚠️] {label()} flags not written: {exc}")
        return
    log(f"[🚩] {label()} {target[1]} flagged (IP block)")


def _flag_ttl_s() -> float:
    """How long a flag lasts before the server is clean again (env PROTON_FLAG_TTL_H, default 6 h; 0 = never)."""
    try:
        return max(0.0, float(os.environ.get("PROTON_FLAG_TTL_H", "6")) * 3600)
    except ValueError:
        return 6 * 3600.0


def _pick_proton(cands: list) -> tuple[str, str]:
    flags = _load_flags()
    ttl = _flag_ttl_s()
    if ttl:
        flags = {k: v for k, v in flags.items() if time.time() - v < ttl}     # expired flags no longer count
    clean = [t for t in cands if t[1] not in flags]
    if clean:
        # Proton's own Score (lower = better) divided by OUR record for the server
        # (_score: smoothed share of accounts not IP-blocked there, 0.5 when unknown), so a
        # server that got accounts blocked ranks worse and one that worked ranks better.
        prot = {s["name"]: (max(s.get("score", 0.0), 0.01), s.get("load", 0)) for s in _proton_servers()}
        def key(t):
            sc, load = prot.get(t[1], (1e9, 0))
            return (sc / _score(t), load)
        return min(clean, key=key)
    return min(cands, key=lambda t: flags.get(t[1], 0.0))      # all flagged: oldest flag first


def _pick_target(exclude=()) -> tuple[str, str]:
    """Next server, never the one just used (nor ``exclude``). Proton: best rank, flags decide;
    Nord: random weighted by each city's record."""
    _ensure_history()
    pool = _targets()
    if not pool:
        raise RuntimeError(f"{label()} has no usable server"
                           + (f" in {', '.join(country_filter())}" if country_filter() else ""))
    other = _smod(lambda d: d.get("server"))
    skip = {_last_city, tuple(other) if other else None}
    cands = [p for p in pool if p not in skip and p not in exclude] or [p for p in pool if p not in exclude] or list(pool)
    if provider() == "proton":
        return _pick_proton(cands)
    weights = [_score(p) * _weight(p) for p in cands]
    return random.choices(cands, weights=weights, k=1)[0]


def _connected(st: dict, target: tuple[str, str]) -> bool:
    """Did the CLI really land on ``target``? Status must say Connected, and match the pick."""
    if not str(st.get("Status") or "").strip().lower().startswith("connected"):
        return False
    if provider() == "proton":
        raw = _norm(f"{st.get('Server', '')} {st.get('Hostname', '')}")
        return not raw.strip() or _norm(target[1]) in raw
    return _norm(st.get("City", "")) == _norm(target[1])


def _other_provider() -> str:
    return "proton" if provider() == "nord" else "nord"


def _release_other(log=print) -> None:
    """Disconnect the other VPN if it still holds the default route.

    Both tunnels are system-wide, so a NordVPN connection left over from an earlier
    run would keep the traffic while ProtonVPN reports "connected" — the exit IP
    would never change. One provider owns the tunnel at a time.
    """
    other = _other_provider()
    binary = shutil.which(PROVIDERS[other]["bin"])
    if not binary:
        return
    try:
        out = subprocess.run([binary, "status"], capture_output=True, text=True, timeout=15).stdout or ""
    except Exception:  # noqa: BLE001 — daemon down/absent is not our problem
        return
    status = {k.strip(): v.strip() for k, v in re.findall(r"^([A-Za-z][A-Za-z ]*?):\s*(.+)$", out, re.M)}
    if not str(status.get("Status") or "").lower().startswith("connected"):
        return
    try:
        subprocess.run([binary, "disconnect"], capture_output=True, text=True, timeout=30)
    except Exception:  # noqa: BLE001
        pass
    log(f"[🌍] Released {PROVIDERS[other]['label']} — one VPN tunnel at a time")


def rotate(log=print, city: Optional[tuple[str, str]] = None) -> dict:
    """Connect to ``city`` (or a weighted pick) and confirm it. Raises RuntimeError on failure."""
    global _last_city, _last_at
    country, name = city or _pick_target()
    pretty = f"{country.replace('_', ' ')} / {name.replace('_', ' ')}"
    before = public_ip()
    log(f"[🌍] {label()} swap: {pretty} (exit was {before or 'unknown'})")
    _release_other(log)
    _cli("disconnect", timeout=30)
    if provider() == "proton":
        # Proton's CLI connects by server name; by country it always returns the same
        # "fastest" server, which would make every swap a no-op.
        res = _cli("connect", name, timeout=connect_timeout_s())
    else:
        res = _cli("connect", country, name, timeout=connect_timeout_s())
    st = _status()
    if not _connected(st, (country, name)):
        raise RuntimeError(
            f"connect to {name} failed: {(res.stdout + res.stderr).strip()[:200] or st}")
    after = _exit_ip_after_connect()
    if not after:
        raise RuntimeError(f"connected to {name} but the exit IP could not be checked")
    if before and after == before:
        raise RuntimeError(f"connected to {name} but the exit IP did not change ({after})")
    with _state:
        _last_city, _last_at = (country, name), time.monotonic()
    _smod(lambda d: d.__setitem__("server", [country, name]))
    where = st.get("City") or st.get("Server") or name
    log(f"[🌍] {label()} connected: {where} ({st.get('Country', country)}) exit {after}")
    return {"country": country, "city": name, "ip": after, "before": before}


def _drop_half_open_tunnel(log=print) -> None:
    """After a failed connect, disconnect so the machine has working internet again (mail APIs, the next try)."""
    try:
        _cli("disconnect", timeout=30)
        log(f"[🌍] {label()} disconnected after the failed connect — network restored")
    except Exception as exc:  # noqa: BLE001
        log(f"[⚠️] {label()} disconnect after failed connect also failed: {exc}")


def _perform_swap(log=print, forced: bool = False) -> None:
    """Run the pending swap (retrying other cities). Only one runs at a time."""
    global _pending, _halted, _episode
    with _swap_lock, _xlock(".swap"):
        with _state:
            if _pending is None:
                return
            reason = _pending
        shared_pending = _smod(lambda d: d["pending"])
        if shared_pending is None and _smod(lambda d: 0) is not None:
            with _state:                    # the other process already swapped for this block
                _pending = None
            log(f"[🌍] {label()} swap already done by another process — continuing on the new server")
            return
        if forced:
            log(f"[⚠️] {label()} swap ({reason}): running accounts did not finish in time — swapping anyway")
        try:
            if reason != RECOVER and not reason.startswith("server in use"):
                _flag_server(_last_city, log)          # the server we are leaving was blocked
            tried = set()
            for _ in range(CONNECT_ATTEMPTS):
                pick = _pick_target(exclude=tried)
                if pick in tried:
                    continue
                tried.add(pick)
                try:
                    rotate(log=log, city=pick)
                    _smod(lambda d: d.update(epoch=d["epoch"] + 1, pending=None, pending_at=0.0))
                    _close_episode(reason, log)
                    with _state:
                        _halted = False
                        _window.clear()  # judge the new server on its own accounts
                        _any_window.clear()
                        _episode = _new_episode(pick)
                    return
                except Exception as exc:  # noqa: BLE001 — try another server
                    log(f"[⚠️] {label()} swap to {pick[1]} failed: {exc}")
                    _flag_server(pick, log)            # a server that will not connect is not picked again for a while
                    _drop_half_open_tunnel(log)        # a stuck connect can black-hole all traffic (kill switch / dead route)
            with _state:
                _halted = True
            log(f"[⛔] {label()} swap failed on every server — new accounts are held until a connect works.")
        finally:
            _smod(lambda d: d.update(pending=None, pending_at=0.0))
            with _state:
                _pending = None


def prepare(log=print) -> None:
    """Validate provider + country pool once at startup, and say why rotation is off.

    The dashboard reads the same pool through ``pool_countries()`` and refuses an
    impossible pairing (e.g. NordVPN + Togo ranges) before Start, so this only
    guards a stale UI or a plain CLI run.
    """
    global _disabled_reason
    _disabled_reason = None
    if not enabled():
        return
    if provider() == "proton":
        try:
            gui = subprocess.run(["pgrep", "-f", "proton-vpn-app|protonvpn-app|proton.vpn.app"],
                                 capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception:  # noqa: BLE001
            gui = ""
        if gui:
            log("[⚠️] Proton VPN desktop app is running — it auto-reconnects to its own server and its kill switch "
                "blocks the network while it retries. Quit the app; rotation drives the CLI only.")
    me = str(os.getpid())
    _smod(lambda d: d.update(pending=None, pending_at=0.0) if not [k for k in d["roles"] if k != me] else None)   # no other live process: a queued swap is a leftover of a killed run
    targets = _targets()
    if not targets:
        where = ", ".join(country_filter()) or "its countries"
        _disabled_reason = f"{label()} has no usable server in {where}"
        log(f"[⛔] VPN rotate off: {_disabled_reason}")
        return
    countries = sorted({NORD_ISO.get(c, c) for c, _ in targets} if provider() == "nord"
                       else {c for c, _ in targets})
    src = f" (Add-number ranges: {', '.join(country_filter())})" if country_filter() else ""
    log(f"[🌍] VPN rotate: {label()}, {len(targets)} server(s) in {', '.join(countries)}{src}")
    ensure_on_pool(log)


def ensure_on_pool(log=print) -> bool:
    """At start: make sure the tunnel is up on a server of the pool (the number's country when one is set).

    Not connected, or connected somewhere outside the pool -> connect to the best-ranked server now, so the
    first accounts do not run on the real IP or in the wrong country. A failed connect only logs and marks the
    run for a recovery swap (new accounts wait for it); it never raises."""
    global _halted
    try:
        targets = _targets()
        st = _status()
        connected = str(st.get("Status") or "").strip().lower().startswith("connected")
        here = _current_target(st, targets) if connected else None
    except Exception as exc:  # noqa: BLE001 — CLI missing / daemon down: the first swap will say so
        log(f"[⚠️] {label()} status check failed ({str(exc)[:100]}) — will connect on the first swap")
        with _state:
            _halted = True
        return False
    if here is not None:
        global _last_city
        with _state:
            _last_city = here
        log(f"[🌍] {label()} already connected to {here[1]} ({here[0]}) — in the pool")
        return True
    log(f"[🌍] {label()} is " + ("connected outside the pool" if connected else "not connected")
        + " — connecting to a pool server before the first account")
    for _ in range(CONNECT_ATTEMPTS):
        try:
            rotate(log=log, city=_pick_target())
            return True
        except Exception as exc:  # noqa: BLE001
            log(f"[⚠️] {label()} start connect failed: {exc}")
            _drop_half_open_tunnel(log)
    with _state:
        _halted = True
    log(f"[⛔] {label()} could not connect at start — new accounts wait for a recovery swap")
    return False


def swap_pending() -> bool:
    """True while a swap is queued. Accounts still at the pre-signup email-code stage are doomed on
    the same blocked IP, so they use this to give up at once instead of waiting out their timeout
    (which is what kept the swap waiting ~100s in the 40-slot run). Accounts further along are not
    touched: they finish and the swap waits for them."""
    if not enabled():
        return False
    with _state:
        return _pending is not None


def request_swap(reason: str, log=print) -> None:
    """Queue a swap. Ignored when one is already queued or within the cooldown."""
    global _pending
    if not enabled():
        return
    with _state:
        if _pending is not None:
            return
        if reason != RECOVER and _last_at and time.monotonic() - _last_at < COOLDOWN_S:
            return
    ep = getattr(_tl, "epoch", None)
    info = _smod(lambda d: (d["epoch"], d["pending"], _creator_active(d)))
    if info is not None:
        cur, spend, creator_busy = info
        if ep is not None and cur > ep and reason != RECOVER:
            log(f"[🌍] {label()} block already fixed by another process's swap — no new swap")
            return
        if role() == "otp" and creator_busy and reason != RECOVER:
            log(f"[🌍] Meta creator is running — it owns the server swaps; waiting for its next swap")
            return
        if spend is None:
            _smod(lambda d: d.update(pending=reason, pending_at=time.time()))
    with _state:
        if _pending is not None:
            return
        _pending = reason
    log(f"[🌍] {label()} swap queued ({reason}): new accounts wait while running ones finish")


def enter_cycle(log=print) -> None:
    """Call before an account starts. Waits for a queued swap, then counts the account as running."""
    global _active, _pending, _exit_hook
    if not enabled():
        return
    if not _exit_hook:
        _exit_hook = True
        # Save the server stay still in progress when the worker exits (stop, Ctrl+C, end of run).
        atexit.register(_close_episode, "run ended")
    age = max_age_s()
    with _state:
        stale = age > 0 and (_last_at == 0 or time.monotonic() - _last_at >= age)
    if stale:
        request_swap(f"server in use for {int(age // 60)} min", log)
    with _state:
        if _halted and _pending is None:
            _pending = RECOVER
            recover = True
        else:
            recover = False
    if recover:
        _smod(lambda d: d["pending"] or d.update(pending=RECOVER, pending_at=time.time()))
    started = last_say = time.monotonic()
    while True:
        sh = _smod(lambda d: (d["pending"], d["pending_at"], _others_busy(d, d["pending_at"]), d["epoch"]))
        with _state:
            if sh is not None and sh[0] and _pending is None:
                _pending = sh[0]                         # another process queued a swap: wait for it too
            if _pending is None and (sh is None or not sh[0]):
                _active += 1
                _tl.epoch = sh[3] if sh is not None else None
                break
            idle = _active == 0 and (sh is None or sh[2] == 0)
        if idle:
            _perform_swap(log)
        elif drain_max_s() and time.monotonic() - started >= drain_max_s():
            _perform_swap(log, forced=True)
        else:
            if time.monotonic() - last_say >= 30:
                last_say = time.monotonic()
                with _state:
                    mine, why = _active, _pending
                log(f"[🌍] waiting for the {label()} swap ({why or 'queued by another process'}): "
                    f"{mine} account(s) here and {sh[2] if sh else 0} in other processes still running")
            time.sleep(3)
    _shared_active(+1)


def finish_cycle(ok: bool, message: str = "", log=print) -> None:
    """Call when an account ends. Updates the city record and the failure streak."""
    global _active, _ip_streak
    if not enabled():
        return
    _record_window("ok" if ok else classify_failure(message), log)
    _shared_active(-1)
    block = False
    streak = need = 0
    with _state:
        _active = max(0, _active - 1)
        city = _last_city
        is_ip = (not ok) and any(m.lower() in (message or "").lower() for m in IP_FAIL_MARKERS)
        if city is not None and (ok or is_ip):
            _stats.setdefault(city, [0, 0])[0 if ok else 1] += 1
        if ok or not is_ip:
            _ip_streak = 0
        elif "MetaCheckpointBlocked" in message:
            _ip_streak = 0
            block = True
        else:
            _ip_streak += 1
            streak, need = _ip_streak, streak_needed()
            if streak >= need:
                _ip_streak = 0
    if block:
        request_swap("Meta checkpoint block", log)
    elif is_ip:
        log(f"[🌍] IP-type failure {streak}/{need}: {message[:120]}")
        if streak >= need:
            request_swap(f"{need} IP failures in a row", log)


if __name__ == "__main__":
    # The dashboard asks for the usable pool:  python core/vpn_rotate.py --countries --provider proton
    if "--countries" in sys.argv:
        asked = sys.argv[sys.argv.index("--provider") + 1] if "--provider" in sys.argv else provider()
        asked = asked.strip().lower()
        print(json.dumps({"provider": asked if asked in PROVIDERS else "nord",
                          "label": PROVIDERS.get(asked, PROVIDERS["nord"])["label"],
                          "countries": pool_countries(asked),
                          "filter": list(country_filter())}))
    else:
        # Measurement report for a long run:  .venv/bin/python core/vpn_rotate.py
        print(report())
