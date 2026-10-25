"""emu.proxy_relay — attach an authenticated upstream HTTP proxy to an emulator.

Android's global proxy (``settings put global http_proxy host:port``) cannot carry
credentials, so a tiny relay on the host adds ``Proxy-Authorization`` and the
emulator points at the relay through the docker bridge gateway (172.17.0.1).
Only HTTP CONNECT (what IG/HTTPS uses) and plain HTTP forwarding are supported.

    relay = ProxyRelay("niceproxy.io", 17521, user, pw).start()
    attach(dev, relay.port)      # emulator now egresses via the upstream proxy
    ...
    detach(dev); relay.stop()
"""
from __future__ import annotations

import base64
import select
import socket
import socketserver
import threading
from typing import Optional

from emu.adb import Device

BRIDGE_GW = "172.17.0.1"


def parse(line: str) -> dict:
    """``host:port:user:pass`` or ``user:pass@host:port`` -> dict."""
    line = line.strip()
    if "@" in line:
        cred, _, hp = line.rpartition("@")
        user, _, pw = cred.partition(":")
        host, _, port = hp.partition(":")
    else:
        host, port, user, pw = (line.split(":", 3) + ["", "", "", ""])[:4]
    out = {"host": host, "port": int(port), "user": user, "pass": pw}
    if host.endswith("hubproxy.net"):           # verified live 2026-10-25: user + "_sid_<token>" = sticky IP
        out["sticky_fmt"] = "_sid_{}"
    elif host.endswith("h143.xyz"):             # verified live 2026-10-25: user + "-session-<token>" = sticky IP
        out["sticky_fmt"] = "-session-{}"
    return out


def _pipe(a: socket.socket, b: socket.socket, counter: Optional[list] = None) -> None:
    socks = [a, b]
    try:
        while True:
            r, _, _ = select.select(socks, [], [], 60)
            if not r:
                return
            for s in r:
                data = s.recv(65536)
                if not data:
                    return
                (b if s is a else a).sendall(data)
                if counter is not None:
                    counter[0] += len(data)
    except OSError:
        return


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        cfg = self.server.cfg  # type: ignore[attr-defined]
        c = self.request
        head = b""
        while b"\r\n\r\n" not in head and len(head) < 65536:
            chunk = c.recv(4096)
            if not chunk:
                return
            head += chunk
        auth = base64.b64encode(f"{cfg['user']}:{cfg['pass']}".encode()).decode()
        try:
            up = socket.create_connection((cfg["host"], cfg["port"]), timeout=20)
        except OSError:
            return
        first, _, rest = head.partition(b"\r\n")
        up.sendall(first + b"\r\nProxy-Authorization: Basic " + auth.encode() + b"\r\n" + rest)
        if first.upper().startswith(b"CONNECT"):
            resp = b""
            while b"\r\n\r\n" not in resp and len(resp) < 65536:
                chunk = up.recv(4096)
                if not chunk:
                    return
                resp += chunk
            c.sendall(resp)                 # relay the upstream verdict (200 / 407 / 402)
            if b" 200" not in resp.split(b"\r\n", 1)[0]:
                return
        _pipe(c, up, cfg.get("bytes"))
        up.close()


class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


class ProxyRelay:
    def __init__(self, host: str, port: int, user: str, password: str, listen: int = 0,
                 sticky: str = ""):
        # ``sticky`` is appended to the username (provider session id) so every connection
        # of ONE signup exits on the same IP; a new token = a new IP for the next try.
        self.cfg = {"host": host, "port": port, "user": user + sticky, "pass": password,
                    "bytes": [0]}                  # bytes relayed (both directions) — usage accounting
        self._listen = listen
        self._srv: Optional[_Server] = None
        self.port = 0

    def start(self) -> "ProxyRelay":
        self._srv = _Server(("0.0.0.0", self._listen), _Handler)
        self._srv.cfg = self.cfg            # type: ignore[attr-defined]
        self.port = self._srv.server_address[1]
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()
        return self

    @property
    def bytes_used(self) -> int:
        return int(self.cfg["bytes"][0])

    def stop(self) -> None:
        if self._srv:
            self._srv.shutdown()
            self._srv.server_close()
            self._srv = None

    def check(self, timeout: int = 15) -> str:
        """'ok' | 'balance' | 'auth' | 'down' — probe the upstream through the relay."""
        try:
            s = socket.create_connection(("127.0.0.1", self.port), timeout=timeout)
            s.sendall(b"CONNECT api.ipify.org:443 HTTP/1.1\r\nHost: api.ipify.org:443\r\n\r\n")
            s.settimeout(timeout)
            line = s.recv(4096).split(b"\r\n", 1)[0].decode("latin1")
            s.close()
        except OSError:
            return "down"
        if " 200" in line:
            return "ok"
        if " 402" in line or "balance" in line.lower():
            return "balance"
        return "auth" if " 407" in line or " 401" in line else "down"


def attach(dev: Device, relay_port: int) -> None:
    dev.shell(f"settings put global http_proxy {BRIDGE_GW}:{relay_port}", timeout=10)


def detach(dev: Device) -> None:
    dev.shell("settings put global http_proxy :0; settings delete global http_proxy", timeout=10)
