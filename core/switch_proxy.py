"""core.switch_proxy — Kukie-style proxy normalization, country rewriting, and
mid-session switchable local HTTP/HTTPS CONNECT forwarder.

When Proxy is ON for Create Insta 2FA:
  1. Chrome launches through 127.0.0.1:<local_port>.
  2. During Instagram signup (through "I agree"), the local forwarder tunnels
     all traffic through the selected upstream residential proxy (with country
     tag rewriting like -country-US / -region-US / RANDOM).
  3. The exact moment Instagram creates the session (sessionid cookie live),
     calling ``disconnect_upstream()`` switches the forwarder to DIRECT mode
     with ZERO browser restart — saving proxy bandwidth for the entire 2FA
     and Accounts Center flow.
"""
from __future__ import annotations

import base64
import random
import re
import select
import socket
import threading
from typing import Optional
from urllib.parse import urlparse

PROXY_COUNTRIES = [
    "US", "CA", "GB", "DE", "FR", "IT", "NL", "ES",
    "SG", "JP", "AU", "BD", "PK", "IN", "PH", "BR",
]


def _user_for_country(user: str, country: str = "") -> str:
    u = str(user or "")
    c = (country or "").strip().upper()
    if not u or not c or c in ("DEFAULT", "ORIGINAL", "ASIS"):
        return u
    cc = random.choice(PROXY_COUNTRIES) if c == "RANDOM" else re.sub(r"[^A-Z]", "", c)[:2]
    if len(cc) < 2:
        return u
    for token in ("country", "region"):
        if re.search(rf"-{token}-[A-Za-z]{{2}}", u, flags=re.I):
            return re.sub(rf"-{token}-[A-Za-z]{{2}}", f"-{token}-{cc}", u, flags=re.I)
    return f"{u}-country-{cc}"


def rewrite_proxy_country(proxy_url: str, country: str = "") -> str:
    c = (country or "").strip().upper()
    if not proxy_url or not c or c in ("DEFAULT", "ORIGINAL", "ASIS"):
        return proxy_url
    if "://" not in proxy_url or "@" not in proxy_url:
        return proxy_url
    scheme, rest = proxy_url.split("://", 1)
    creds, hostpart = rest.rsplit("@", 1)
    if ":" in creds:
        user, pwd = creds.split(":", 1)
        return f"{scheme}://{_user_for_country(user, c)}:{pwd}@{hostpart}"
    return f"{scheme}://{_user_for_country(creds, c)}@{hostpart}"


def normalize_proxy(raw: str, default_scheme: str = "http", country: str = "") -> Optional[str]:
    """Normalize any common proxy format (Kukie parity) and apply optional country rewrite."""
    s = (raw or "").strip()
    if not s or s.startswith("#"):
        return None
    scheme = (default_scheme or "http").strip().lower() or "http"
    if "://" in s:
        url = s
    elif "@" in s:
        url = f"{scheme}://{s}"
    else:
        parts = s.split(":")
        known = {"http", "https", "socks4", "socks4a", "socks5", "socks5h"}
        if parts[0].lower() in known and len(parts) >= 3:
            sc = parts[0].lower()
            rest = parts[1:]
            if len(rest) == 2:
                url = f"{sc}://{rest[0]}:{rest[1]}"
            elif len(rest) == 4:
                if rest[1].isdigit():
                    url = f"{sc}://{rest[2]}:{rest[3]}@{rest[0]}:{rest[1]}"
                else:
                    url = f"{sc}://{rest[0]}:{rest[1]}@{rest[2]}:{rest[3]}"
            else:
                url = f"{sc}://{':'.join(rest)}"
        elif len(parts) == 4:
            if parts[1].isdigit():
                host, port, user, pwd = parts
                url = f"{scheme}://{user}:{pwd}@{host}:{port}"
            elif parts[3].isdigit():
                user, pwd, host, port = parts
                url = f"{scheme}://{user}:{pwd}@{host}:{port}"
            else:
                host, port, user, pwd = parts
                url = f"{scheme}://{user}:{pwd}@{host}:{port}"
        elif len(parts) == 2:
            url = f"{scheme}://{parts[0]}:{parts[1]}"
        else:
            url = f"{scheme}://{s}"
    return rewrite_proxy_country(url, country)


def mask_proxy(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return "direct"
    if "@" in s:
        creds, hostpart = s.split("@", 1)
        sc = f"{s.split('://', 1)[0]}://" if "://" in s else ""
        user = creds.split("://")[-1].split(":")[0]
        return f"{sc}{user[:12]}...@{hostpart}"
    return s


def classify_upstream_response(resp: bytes) -> tuple[str, str]:
    """Classify an upstream HTTP proxy response line/body into emu.proxy_pool
    status tokens: 'ok' | 'balance' | 'auth' | 'down'."""
    if not resp:
        return "down", "empty upstream response"
    first = resp.split(b"\r\n", 1)[0].decode("latin1", "replace").strip()
    low = resp[:1024].decode("latin1", "replace").lower()
    if " 200 " in f" {first} ":
        return "ok", first
    if any(k in low for k in (" 402 ", "payment required", "quota", "balance", "traffic", "bandwidth", "exhausted", "no data", "plan expired", "insufficient")):
        return "balance", first[:120]
    if any(k in low for k in (" 407 ", " 401 ", "proxy authentication", "unauthorized", "invalid credentials", "auth fail")):
        return "auth", first[:120]
    return "down", first[:120]


def preflight_proxy(upstream_url: str, target_host: str = "www.instagram.com",
                    target_port: int = 443, timeout: float = 8.0) -> tuple[bool, str, str]:
    """Fast ~180-byte CONNECT pre-flight check before burning a TG lease/task.

    Returns (ok, status, detail) where status is 'ok' | 'balance' | 'auth' | 'down'.
    """
    u = urlparse(upstream_url)
    if not u.hostname or not u.port:
        return False, "down", "invalid proxy URL"
    auth_hdr = ""
    if u.username is not None:
        raw = f"{u.username}:{u.password or ''}".encode("utf-8")
        auth_hdr = "Basic " + base64.b64encode(raw).decode("ascii")
    sock: Optional[socket.socket] = None
    try:
        sock = socket.create_connection((u.hostname, int(u.port)), timeout=timeout)
        sock.settimeout(timeout)
        hdr = f"CONNECT {target_host}:{target_port} HTTP/1.1\r\nHost: {target_host}:{target_port}\r\n"
        if auth_hdr:
            hdr += f"Proxy-Authorization: {auth_hdr}\r\n"
        hdr += "Proxy-Connection: Keep-Alive\r\n\r\n"
        sock.sendall(hdr.encode("latin1"))
        buf = b""
        while b"\r\n\r\n" not in buf and len(buf) < 8192:
            chunk = sock.recv(2048)
            if not chunk:
                break
            buf += chunk
        st, detail = classify_upstream_response(buf)
        return (st == "ok"), st, detail
    except socket.timeout:
        return False, "down", "connect timeout"
    except OSError as exc:
        return False, "down", str(exc)[:120]
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass


class SwitchableProxyBridge:
    """Local HTTP/HTTPS CONNECT proxy that starts routing via an upstream HTTP
    proxy and can switch to DIRECT mode mid-session without restarting Chrome.
    """

    def __init__(self, upstream_url: str, timeout: float = 20.0):
        u = urlparse(upstream_url)
        if not u.hostname or not u.port:
            raise ValueError(f"Invalid upstream proxy URL: {upstream_url!r}")
        self.upstream_url = upstream_url
        self.up_host = u.hostname
        self.up_port = int(u.port)
        self.up_auth_header = ""
        if u.username is not None:
            raw = f"{u.username}:{u.password or ''}".encode("utf-8")
            self.up_auth_header = "Basic " + base64.b64encode(raw).decode("ascii")
        self.timeout = timeout
        self._use_upstream = True
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._active_upstream: set[tuple[socket.socket, socket.socket]] = set()
        self.proxied_bytes = 0
        self.direct_bytes = 0
        self.upstream_failures = 0
        self.last_upstream_error = ""
        self.last_upstream_detail = ""
        self.port = 0
        self._srv: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def using_upstream(self) -> bool:
        return self._use_upstream

    @property
    def local_server(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> str:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(64)
        srv.settimeout(0.5)
        self._srv = srv
        self.port = srv.getsockname()[1]
        self._thread = threading.Thread(target=self._accept_loop, daemon=True, name=f"swproxy-{self.port}")
        self._thread.start()
        return self.local_server

    def disconnect_upstream(self) -> float:
        """Switch all traffic to DIRECT mode immediately:
        1. New connections go direct (no upstream proxy).
        2. Existing keep-alive/HTTP2 upstream tunnels are closed so Chrome
           immediately reconnects directly instead of reusing the proxied socket.
        Returns MB used via proxy.
        """
        self._use_upstream = False
        with self._lock:
            pairs = list(self._active_upstream)
            self._active_upstream.clear()
            used_mb = round(self.proxied_bytes / (1024.0 * 1024.0), 2)
        for cli_s, rem_s in pairs:
            for s in (rem_s, cli_s):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except Exception:
                    pass
                try:
                    s.close()
                except Exception:
                    pass
        return used_mb

    def stop(self) -> None:
        self._stop.set()
        if self._srv is not None:
            try:
                self._srv.close()
            except Exception:
                pass
            self._srv = None

    def _accept_loop(self) -> None:
        while not self._stop.is_set() and self._srv is not None:
            try:
                cli, _addr = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(cli,), daemon=True).start()

    def _add_bytes(self, n: int, via_upstream: bool) -> None:
        with self._lock:
            if via_upstream:
                self.proxied_bytes += n
            else:
                self.direct_bytes += n

    def _record_upstream_error(self, status: str, detail: str) -> None:
        if status == "ok":
            return
        with self._lock:
            self.upstream_failures += 1
            # Preserve the strongest diagnosis (balance/auth > down)
            if not self.last_upstream_error or self.last_upstream_error == "down":
                self.last_upstream_error = status
                self.last_upstream_detail = detail[:160]

    def _read_header(self, sock: socket.socket) -> bytes:
        buf = b""
        sock.settimeout(self.timeout)
        while b"\r\n\r\n" not in buf and len(buf) < 65536:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buf += chunk
        return buf

    def _pipe(self, a: socket.socket, b: socket.socket, via_upstream: bool) -> None:
        pair = (a, b)
        if via_upstream:
            with self._lock:
                self._active_upstream.add(pair)
        a.setblocking(False)
        b.setblocking(False)
        socks = [a, b]
        try:
            while not self._stop.is_set():
                if via_upstream and not self._use_upstream:
                    return
                r, _, _ = select.select(socks, [], [], 0.5)
                if not r:
                    continue
                for s in r:
                    other = b if s is a else a
                    try:
                        data = s.recv(16384)
                    except OSError:
                        return
                    if not data:
                        return
                    try:
                        other.sendall(data)
                    except OSError:
                        return
                    self._add_bytes(len(data), via_upstream)
        except Exception:
            pass
        finally:
            if via_upstream:
                with self._lock:
                    self._active_upstream.discard(pair)

    def _handle_client(self, cli: socket.socket) -> None:
        remote: Optional[socket.socket] = None
        try:
            req = self._read_header(cli)
            if not req:
                return
            head, _, rest = req.partition(b"\r\n\r\n")
            first_line = head.split(b"\r\n", 1)[0].decode("latin1", "replace")
            parts = first_line.split()
            if len(parts) < 2:
                return
            method, target = parts[0].upper(), parts[1]
            via_up = self._use_upstream

            if method == "CONNECT":
                host, _, port_s = target.rpartition(":")
                host = host.strip("[]")
                port = int(port_s) if port_s.isdigit() else 443
                if via_up:
                    try:
                        remote = socket.create_connection((self.up_host, self.up_port), timeout=self.timeout)
                    except OSError as exc:
                        self._record_upstream_error("down", str(exc))
                        cli.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                        return
                    hdr = f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n"
                    if self.up_auth_header:
                        hdr += f"Proxy-Authorization: {self.up_auth_header}\r\n"
                    hdr += "Proxy-Connection: Keep-Alive\r\n\r\n"
                    remote.sendall(hdr.encode("latin1"))
                    resp = self._read_header(remote)
                    st, detail = classify_upstream_response(resp)
                    if st != "ok":
                        self._record_upstream_error(st, detail)
                        cli.sendall(resp or b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                        return
                    cli.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    if rest:
                        remote.sendall(rest)
                else:
                    remote = socket.create_connection((host, port), timeout=self.timeout)
                    cli.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    if rest:
                        remote.sendall(rest)
                self._pipe(cli, remote, via_up)
            else:
                # Plain HTTP request (e.g., ip-api.com geo lookup)
                if via_up:
                    remote = socket.create_connection((self.up_host, self.up_port), timeout=self.timeout)
                    lines = head.split(b"\r\n")
                    filtered = [l for l in lines if not l.lower().startswith(b"proxy-authorization:")]
                    if self.up_auth_header:
                        filtered.append(f"Proxy-Authorization: {self.up_auth_header}".encode("latin1"))
                    out = b"\r\n".join(filtered) + b"\r\n\r\n" + rest
                    remote.sendall(out)
                else:
                    u = urlparse(target)
                    host = u.hostname or ""
                    port = u.port or 80
                    path = u.path or "/"
                    if u.query:
                        path += "?" + u.query
                    remote = socket.create_connection((host, port), timeout=self.timeout)
                    lines = head.split(b"\r\n")
                    proto = parts[2] if len(parts) > 2 else "HTTP/1.1"
                    lines[0] = f"{method} {path} {proto}".encode("latin1")
                    filtered = [l for l in lines if not l.lower().startswith((b"proxy-connection:", b"proxy-authorization:"))]
                    out = b"\r\n".join(filtered) + b"\r\n\r\n" + rest
                    remote.sendall(out)
                self._pipe(cli, remote, via_up)
        except Exception:
            try:
                cli.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            except Exception:
                pass
        finally:
            for s in (remote, cli):
                if s is not None:
                    try:
                        s.close()
                    except Exception:
                        pass
