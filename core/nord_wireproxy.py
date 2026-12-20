"""core.nord_wireproxy — Per-worker userspace NordVPN (NordLynx/WireGuard) proxy pool.

Runs NordVPN WireGuard endpoints completely in USERSPACE via ``bin/wireproxy``
and exposes local ``http://127.0.0.1:<port>`` listeners ONLY for browser workers:

  * ZERO system-wide VPN tunnel (laptop Wi-Fi/LAN stays on normal direct internet)
  * ZERO routing table changes (Telegram MTProto stays at full direct speed)
  * ZERO root / sudo required
  * Instant per-worker / per-city rotation (~1-2s restart of one tiny process)
  * Plugs directly into ``core.switch_proxy.SwitchableProxyBridge``

Setup (one-time):
  Either set ``NORDVPN_WG_PRIVATE_KEY`` in env, OR save it in
  ``data/nord_wg_config.json`` (or run ``python3 -m core.nord_wireproxy auth <TOKEN>``
  to fetch your WireGuard private key from the official NordVPN credentials API).
"""
from __future__ import annotations

import base64
import json
import os
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from typing import Optional

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT_DIR, "data")
CONFIG_FILE = os.path.join(DATA_DIR, "nord_wg_config.json")
LOCAL_BIN = os.path.join(ROOT_DIR, "bin", "wireproxy")

# NordVPN official country_id values for api.nordvpn.com/v1/servers/recommendations
COUNTRY_IDS: dict[str, int] = {
    "US": 228,
    "CA": 38,
    "GB": 227,
    "DE": 81,
    "FR": 74,
    "IT": 106,
    "NL": 153,
    "ES": 202,
    "SG": 195,
    "JP": 108,
    "AU": 13,
    "BD": 18,
    "IN": 100,
    "BR": 30,
}

_SERVERS_CACHE: dict[str, tuple[float, list[dict]]] = {}
_SERVERS_LOCK = threading.Lock()
_CACHE_TTL_S = 600.0  # 10 min cache


def find_wireproxy_bin() -> Optional[str]:
    """Locate wireproxy binary (repo bin/ preferred, then PATH)."""
    env_bin = os.environ.get("WIREPROXY_BIN", "").strip()
    for cand in (env_bin, LOCAL_BIN, shutil.which("wireproxy") or ""):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def load_wg_private_key() -> str:
    """Read NordVPN WireGuard private key from env or data/nord_wg_config.json."""
    env_key = os.environ.get("NORDVPN_WG_PRIVATE_KEY", "").strip()
    if env_key:
        return env_key
    try:
        if os.path.isfile(CONFIG_FILE):
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f) or {}
            return str(data.get("private_key") or "").strip()
    except Exception:
        pass
    return ""


def save_wg_private_key(private_key: str) -> str:
    """Persist WireGuard private key atomically with 0600 permissions."""
    key = (private_key or "").strip()
    if not key:
        raise ValueError("Empty WireGuard private key")
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = CONFIG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"private_key": key, "updated_at": int(time.time())}, f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, CONFIG_FILE)
    return CONFIG_FILE


def fetch_private_key_from_token(access_token: str) -> str:
    """Fetch your account's WireGuard (NordLynx) private key using a NordVPN Access Token."""
    tok = (access_token or "").strip()
    if not tok:
        raise ValueError("Access token is required")
    auth = base64.b64encode(f"token:{tok}".encode("utf-8")).decode("ascii")
    req = urllib.request.Request(
        "https://api.nordvpn.com/v1/users/services/credentials",
        headers={"Authorization": f"Basic {auth}", "User-Agent": "curl/8.0"},
    )
    with urllib.request.urlopen(req, timeout=12) as r:
        data = json.loads(r.read().decode("utf-8"))
    key = str(data.get("nordlynx_private_key") or "").strip()
    if not key:
        raise RuntimeError("nordlynx_private_key not found in NordVPN credentials response")
    return key


def is_available() -> tuple[bool, str]:
    """Return (ready, reason). Ready means both wireproxy binary AND WG key exist."""
    if not find_wireproxy_bin():
        return False, "wireproxy binary missing (expected meta_creator/bin/wireproxy)"
    if not load_wg_private_key():
        return False, "NORDVPN_WG_PRIVATE_KEY not configured (run: python3 -m core.nord_wireproxy auth <TOKEN>)"
    return True, "ok"


def fetch_wg_servers(country: str = "US", limit: int = 20) -> list[dict]:
    """Fetch live NordLynx WireGuard servers from NordVPN's public recommendations API."""
    cc = (country or "US").strip().upper()
    cid = COUNTRY_IDS.get(cc, 228)
    now = time.time()
    with _SERVERS_LOCK:
        cached = _SERVERS_CACHE.get(cc)
        if cached and (now - cached[0]) < _CACHE_TTL_S and cached[1]:
            return list(cached[1])
    url = (
        f"https://api.nordvpn.com/v1/servers/recommendations"
        f"?filters[country_id]={cid}"
        f"&filters[servers_technologies][identifier]=wireguard_udp"
        f"&limit={max(1, min(50, int(limit)))}"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "curl/8.0"})
    with urllib.request.urlopen(req, timeout=10) as r:
        raw = json.loads(r.read().decode("utf-8"))
    servers: list[dict] = []
    for s in raw if isinstance(raw, list) else []:
        pub = ""
        for t in s.get("technologies") or []:
            if t.get("identifier") == "wireguard_udp":
                for m in t.get("metadata") or []:
                    if m.get("name") == "public_key":
                        pub = str(m.get("value") or "").strip()
                        break
        station = str(s.get("station") or "").strip()
        if not (pub and station):
            continue
        loc = (s.get("locations") or [{}])[0]
        city = str((loc.get("country") or {}).get("city", {}).get("name") or "")
        servers.append({
            "hostname": str(s.get("hostname") or ""),
            "ip": station,
            "public_key": pub,
            "country": cc,
            "city": city,
            "load": int(s.get("load") or 0),
        })
    with _SERVERS_LOCK:
        if servers:
            _SERVERS_CACHE[cc] = (now, servers)
    return servers


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def render_wireproxy_config(private_key: str, server: dict, http_port: int) -> str:
    """Build a standalone userspace wireproxy TOML config (HTTP proxy on 127.0.0.1 only)."""
    return (
        "[Interface]\n"
        f"PrivateKey = {private_key}\n"
        "Address = 10.5.0.2/32\n"
        "DNS = 103.86.96.100\n"
        "\n"
        "[Peer]\n"
        f"PublicKey = {server['public_key']}\n"
        f"Endpoint = {server['ip']}:51820\n"
        "AllowedIPs = 0.0.0.0/0\n"
        "PersistentKeepalive = 25\n"
        "\n"
        "[http]\n"
        f"BindAddress = 127.0.0.1:{int(http_port)}\n"
    )


class WireproxyTunnel:
    """Single isolated userspace NordVPN WireGuard tunnel on 127.0.0.1:<port>."""

    def __init__(self, server: dict, private_key: str, bin_path: str):
        self.server = server
        self.private_key = private_key
        self.bin_path = bin_path
        self.port = _free_port()
        self.proxy_url = f"http://127.0.0.1:{self.port}"
        self._cfg_path = ""
        self._proc: Optional[subprocess.Popen] = None

    def start(self, wait_s: float = 6.0) -> str:
        fd, cfg_path = tempfile.mkstemp(prefix="wp_nord_", suffix=".conf")
        self._cfg_path = cfg_path
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(render_wireproxy_config(self.private_key, self.server, self.port))
        os.chmod(cfg_path, 0o600)
        self._proc = subprocess.Popen(
            [self.bin_path, "-c", cfg_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + wait_s
        while time.time() < deadline:
            if self._proc.poll() is not None:
                self.stop()
                raise RuntimeError(f"wireproxy exited early for {self.server.get('hostname')}")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.3):
                    return self.proxy_url
            except OSError:
                time.sleep(0.15)
        self.stop()
        raise RuntimeError(f"wireproxy did not bind 127.0.0.1:{self.port} in {wait_s}s")

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stop(self) -> None:
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=3)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        if self._cfg_path:
            try:
                os.remove(self._cfg_path)
            except OSError:
                pass
            self._cfg_path = ""


class WireproxyPool:
    """Thread-safe pool of per-worker / per-city userspace NordVPN tunnels.

    Respects ``NORD_WIREPROXY_MAX`` (default 5) so a single NordVPN account
    never exceeds its concurrent WireGuard connection cap (~10).
    """

    def __init__(self, countries: tuple[str, ...] = ("US", "CA"), max_tunnels: int = 5):
        self.countries = countries or ("US", "CA")
        self.max_tunnels = max(1, min(8, int(os.environ.get("NORD_WIREPROXY_MAX", str(max_tunnels)))))
        self._lock = threading.Lock()
        self._tunnels: dict[int, WireproxyTunnel] = {}
        self._used_hosts: set[str] = set()

    def _pick_server(self, preferred_country: str = "") -> dict:
        cc = (preferred_country or "").strip().upper()
        if cc in ("", "DEFAULT", "ORIGINAL", "ASIS", "RANDOM") or cc not in COUNTRY_IDS:
            cc = random.choice(self.countries)
        servers = fetch_wg_servers(cc, limit=25)
        if not servers:
            raise RuntimeError(f"No NordVPN WireGuard servers returned for {cc}")
        fresh = [s for s in servers if s["hostname"] not in self._used_hosts]
        pool = fresh or servers
        chosen = random.choice(pool[:12])
        self._used_hosts.add(chosen["hostname"])
        if len(self._used_hosts) > 60:
            self._used_hosts.clear()
        return chosen

    def acquire_for_slot(self, slot_id: int, country: str = "", force_rotate: bool = False,
                         log_fn=None) -> tuple[Optional[str], Optional[dict]]:
        ok, reason = is_available()
        if not ok:
            if log_fn:
                log_fn(f"wireproxy unavailable: {reason}")
            return None, None

        bin_path = find_wireproxy_bin() or ""
        priv_key = load_wg_private_key()
        with self._lock:
            existing = self._tunnels.get(slot_id)
            if existing is not None and not force_rotate and existing.alive():
                return existing.proxy_url, existing.server
            if existing is not None:
                existing.stop()
                self._tunnels.pop(slot_id, None)
            # If already at max concurrent tunnels, reuse an alive tunnel (no extra WG session)
            if len(self._tunnels) >= self.max_tunnels:
                alive = [t for t in self._tunnels.values() if t.alive()]
                if alive:
                    chosen = random.choice(alive)
                    if log_fn:
                        log_fn(f"wireproxy pool at cap ({self.max_tunnels}) — reusing {chosen.server['hostname']} ({chosen.proxy_url})")
                    return chosen.proxy_url, chosen.server

        srv = self._pick_server(country)
        tun = WireproxyTunnel(srv, priv_key, bin_path)
        url = tun.start()
        with self._lock:
            self._tunnels[slot_id] = tun
        if log_fn:
            log_fn(f"wireproxy slot {slot_id} -> {srv['hostname']} ({srv['city']}, {srv['country']}) on {url} (laptop untouched)")
        return url, srv

    def rotate_slot(self, slot_id: int, country: str = "", log_fn=None) -> tuple[Optional[str], Optional[dict]]:
        return self.acquire_for_slot(slot_id, country=country, force_rotate=True, log_fn=log_fn)

    def stop_all(self) -> None:
        with self._lock:
            items = list(self._tunnels.values())
            self._tunnels.clear()
        for t in items:
            t.stop()


def _main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "status"
    if cmd == "status":
        ok, reason = is_available()
        print(json.dumps({
            "available": ok,
            "reason": reason,
            "bin": find_wireproxy_bin(),
            "key_configured": bool(load_wg_private_key()),
            "config_file": CONFIG_FILE,
        }, indent=2))
        return 0 if ok else 1
    if cmd == "auth":
        if len(argv) < 2:
            print("Usage: python3 -m core.nord_wireproxy auth <NORDVPN_ACCESS_TOKEN>", file=sys.stderr)
            return 2
        key = fetch_private_key_from_token(argv[1])
        path = save_wg_private_key(key)
        print(f"Saved NordVPN WireGuard private key to {path} (mode 0600)")
        return 0
    if cmd == "servers":
        cc = argv[1].upper() if len(argv) > 1 else "US"
        for s in fetch_wg_servers(cc, limit=5):
            print(f"{s['hostname']:22s} {s['city']:15s} {s['ip']:16s} load={s['load']}%")
        return 0
    print(f"Unknown command: {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
