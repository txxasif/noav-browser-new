"""emu.proxy_relay — attach an authenticated upstream proxy to an emulator.

Android's global proxy (``settings put global http_proxy host:port``) cannot
carry credentials, so a tiny HTTP-proxy front on the host adds
``Proxy-Authorization`` (HTTP upstream) or performs a SOCKS5 handshake (SOCKS5
upstream) and the emulator points at it through the container's own default
gateway.

Why the gateway is resolved at runtime: it was hard-coded ``172.17.0.1``, which
is only correct on the default bridge. Any container on a custom bridge (a
LAN-looking subnet) or a user-defined network would silently point the device
at nothing.

Only CONNECT (what IG/HTTPS uses) and plain HTTP forwarding are supported.

    relay = ProxyRelay("niceproxy.io", 17521, user, pw).start()
    attach(dev, relay.port)      # emulator now egresses via the upstream proxy
    ...
    detach(dev); relay.stop()

CLI (used by the dashboard):
    python -m emu.proxy_relay test --b64 <base64 json>
        -> {"ok": true, "ip": "...", "ms": 812, "kind": "socks5"}
"""
from __future__ import annotations

import base64
import json
import re
import select
import socket
import socketserver
import struct
import sys
import threading
import time
from typing import Optional

from emu.adb import Device

BRIDGE_GW = "172.17.0.1"          # fallback only — the live gateway wins
DEFAULT_PORTS = {"http": 8080, "https": 8080, "socks5": 1080, "socks": 1080}


def clean_country(country: str = "") -> str:
    """Return an uppercase 2-letter ISO country code, or empty string."""
    cc = re.sub(r"[^A-Za-z]", "", str(country or "")).upper()
    return cc[:2] if len(cc) >= 2 else ""


def extract_country(user: str = "") -> str:
    """Extract pinned exit country (``-country-XX`` / ``-region-XX``) from a username."""
    m = re.search(r"-(?:country|region)-([A-Za-z]{2})\b", str(user or ""), flags=re.I)
    return m.group(1).upper() if m else ""


def user_for_country(user: str, country: str = "") -> str:
    """Rewrite a residential gateway username to exit via ``country`` (empty = unchanged)."""
    u = str(user or "")
    cc = clean_country(country)
    if not u or not cc:
        return u
    for token in ("country", "region"):
        if re.search(rf"-{token}-[A-Za-z]{{2}}", u, flags=re.I):
            return re.sub(rf"-{token}-[A-Za-z]{{2}}", f"-{token}-{cc}", u, flags=re.I)
    return f"{u}-country-{cc}"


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


# --------------------------------------------------------------------------
# SOCKS5 upstream (client side)
# --------------------------------------------------------------------------
def _recv_exact(sock: socket.socket, n: int, timeout: float) -> bytes:
    sock.settimeout(timeout)
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise OSError("socks5: upstream closed")
        buf += chunk
    return buf


def socks5_connect(host: str, port: int, user: str, password: str,
                   target_host: str, target_port: int,
                   timeout: float = 20.0) -> socket.socket:
    """Tunnel to ``target_host:target_port`` through an upstream SOCKS5 proxy."""
    sock = socket.create_connection((host, int(port)), timeout=timeout)
    try:
        methods = b"\x05\x02\x00\x02" if user else b"\x05\x01\x00"
        sock.sendall(methods)
        ver, method = _recv_exact(sock, 2, timeout)
        if ver != 5 or method == 0xFF:
            raise OSError("socks5: no acceptable auth method")
        if method == 2:
            u, p = user.encode(), (password or "").encode()
            sock.sendall(b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p)
            _, status = _recv_exact(sock, 2, timeout)
            if status != 0:
                raise OSError("socks5: auth rejected")
        req = (b"\x05\x01\x00\x03" + bytes([len(target_host)]) + target_host.encode()
               + struct.pack("!H", int(target_port)))
        sock.sendall(req)
        ver, rep, _, atyp = _recv_exact(sock, 4, timeout)
        if ver != 5 or rep != 0:
            raise OSError(f"socks5: connect failed (rep={rep})")
        if atyp == 1:
            _recv_exact(sock, 4, timeout)
        elif atyp == 3:
            ln = _recv_exact(sock, 1, timeout)[0]
            _recv_exact(sock, ln, timeout)
        elif atyp == 4:
            _recv_exact(sock, 16, timeout)
        _recv_exact(sock, 2, timeout)
        return sock
    except Exception:
        try:
            sock.close()
        except OSError:
            pass
        raise


def _target_from_request(first: bytes, head: bytes) -> tuple:
    """``CONNECT host:port`` or ``GET http://host/path`` -> (host, port, path)."""
    parts = first.split(b" ")
    method = parts[0].upper().decode("latin1") if parts else ""
    url = parts[1].decode("latin1") if len(parts) > 1 else ""
    if method == "CONNECT":
        host, _, port = url.partition(":")
        return host, int(port or 443), ""
    if url.startswith("http://"):
        rest = url[len("http://"):]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.partition(":")
        return host, int(port or 80), "/" + path
    # Origin-form request: host comes from the Host header.
    host, port = "", 80
    for line in head.split(b"\r\n"):
        if line.lower().startswith(b"host:"):
            hostport = line.split(b":", 1)[1].strip().decode("latin1")
            host, _, port = hostport.partition(":")
            port = int(port or 80)
            break
    return host, port, ""


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:  # noqa: C901 — one linear proxy conversation
        cfg = self.server.cfg  # type: ignore[attr-defined]
        c = self.request
        head = b""
        while b"\r\n\r\n" not in head and len(head) < 65536:
            chunk = c.recv(4096)
            if not chunk:
                return
            head += chunk
        if not head:
            return
        first, _, rest = head.partition(b"\r\n")
        socks = cfg.get("kind", "http").startswith("socks")
        if not socks:
            auth = base64.b64encode(f"{cfg['user']}:{cfg['pass']}".encode()).decode()
            try:
                up = socket.create_connection((cfg["host"], cfg["port"]), timeout=20)
            except OSError:
                return
            up.sendall(first + b"\r\nProxy-Authorization: Basic " + auth.encode()
                       + b"\r\n" + rest)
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
            return

        # ---- SOCKS5 upstream -------------------------------------------
        import os as _os
        _dbg = _os.environ.get("PROXY_RELAY_DEBUG") == "1"
        host, port, path = _target_from_request(first, head)
        if _dbg:
            print(f"[relay] first={first[:80]!r} target={host}:{port} path={path!r}", flush=True)
        if not host:
            c.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            return
        try:
            up = socks5_connect(cfg["host"], cfg["port"], cfg["user"], cfg["pass"], host, port)
        except OSError as exc:
            c.sendall(f"HTTP/1.1 502 Bad Gateway\r\nX-Proxy-Error: {exc}\r\n\r\n".encode())
            return
        if first.upper().startswith(b"CONNECT"):
            c.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            if rest:
                up.sendall(rest)
        else:
            method = first.split(b" ")[0]
            # `rest` is the ORIGINAL header block (everything after the request
            # line) — re-sending it appended a second `Host:` after the blank
            # line, so the upstream waited for a request body and never replied
            # (the SOCKS5 path timed out on every request).
            extra = b"".join(
                ln + b"\r\n" for ln in head.split(b"\r\n")[1:]
                if ln and ln.lower() not in (b"host:",) and
                not ln.lower().startswith((b"proxy-", b"host:")))
            up.sendall(method + b" " + path.encode() + b" HTTP/1.1\r\nHost: "
                       + host.encode() + b"\r\n" + extra + b"\r\n")
            if _dbg:
                print("[relay] forwarded request", flush=True)
        _pipe(c, up, cfg.get("bytes"))
        up.close()


class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


class ProxyRelay:
    def __init__(self, host: str, port: int, user: str, password: str, listen: int = 0,
                 sticky: str = "", kind: str = "http"):
        # ``sticky`` is appended to the username (provider session id) so every connection
        # of ONE signup exits on the same IP; a new token = a new IP for the next try.
        self.kind = "socks5" if str(kind).lower().startswith("socks") else "http"
        self.cfg = {"host": host, "port": int(port), "user": (user or "") + sticky,
                    "pass": password or "", "kind": self.kind,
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


# --------------------------------------------------------------------------
# device attach / detach
# --------------------------------------------------------------------------
def gateway(dev) -> str:
    """The container's default gateway (``172.17.0.1`` only on the default bridge)."""
    import re
    cmds = (
        "ip route get 8.8.8.8 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i==\"via\"){print $(i+1); exit}}'",
        "ip route show table all 2>/dev/null | awk '/^default via/{print $3; exit}'",
        "ip route | awk '/^default/{print $3; exit}'",
    )
    for cmd in cmds:
        try:
            code, out, _ = dev.shell(cmd, timeout=8)
            if code == 0 and out.strip():
                cand = out.strip().splitlines()[0].strip()
                if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", cand):
                    return cand
        except Exception:  # noqa: BLE001
            pass
    return BRIDGE_GW


def _container_for_serial(serial: str) -> str:
    """Best-effort resolve Docker container name publishing the adb ``host:port``."""
    if not serial or ":" not in serial:
        return ""
    port = serial.rsplit(":", 1)[-1].strip()
    if not port.isdigit():
        return ""
    import subprocess
    try:
        r = subprocess.run(
            ["docker", "ps", "--filter", f"publish={port}", "--format", "{{.Names}}"],
            capture_output=True, text=True, timeout=5,
        )
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip().splitlines()[0].strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def _toggle_quic_block(dev: Device, block: bool) -> None:
    """Block or unblock app UDP:443 (QUIC) inside the container so apps use HTTP proxy."""
    cname = _container_for_serial(getattr(dev, "serial", ""))
    if not cname:
        return
    import subprocess
    rule = "OUTPUT -p udp --dport 443 -m owner --uid-owner 10000:99999 -j REJECT"
    cmd_str = (
        f"for tb in iptables ip6tables; do "
        f"command -v $tb >/dev/null 2>&1 || continue; "
        + (f"$tb -C {rule} 2>/dev/null || $tb -A {rule} 2>/dev/null || true; "
           if block else
           f"while $tb -D {rule} 2>/dev/null; do :; done; ")
        + "done"
    )
    try:
        subprocess.run(["docker", "exec", cname, "sh", "-c", cmd_str],
                       capture_output=True, timeout=6)
    except Exception:  # noqa: BLE001
        pass


def attach(dev: Device, relay_port: int, host: Optional[str] = None) -> str:
    """Point the device's global proxy at this relay. Returns the host used."""
    gw = host or gateway(dev)
    # Populate ConnectivityManager triplet before http_proxy so apps + ConnectivityService
    # read consistent host/port/exclusion state, and disable Private DNS + app QUIC leaks.
    dev.shell(
        f"settings put global global_http_proxy_host {gw}; "
        f"settings put global global_http_proxy_port {relay_port}; "
        f"settings delete global global_http_proxy_exclusion_list; "
        f"settings put global http_proxy {gw}:{relay_port}; "
        f"settings put global private_dns_mode off",
        timeout=12,
    )
    _toggle_quic_block(dev, True)
    return gw


def detach(dev: Device) -> None:
    dev.shell("settings put global http_proxy :0; settings delete global http_proxy; "
              "settings delete global global_http_proxy_host; "
              "settings delete global global_http_proxy_port; "
              "settings delete global global_http_proxy_exclusion_list; "
              "settings delete global private_dns_mode", timeout=10)
    _toggle_quic_block(dev, False)


def _http_get_via_relay(relay_port: int, host: str, path: str, timeout: float) -> tuple:
    s = socket.create_connection(("127.0.0.1", relay_port), timeout=timeout)
    s.sendall(f"GET http://{host}{path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
    s.settimeout(timeout)
    buf = b""
    while len(buf) < 16384:
        try:
            chunk = s.recv(4096)
        except socket.timeout:
            break
        if not chunk:
            break
        buf += chunk
        if b"\r\n\r\n" in buf and (b"Content-Length" in buf or b"Connection: close" in buf):
            body = buf.split(b"\r\n\r\n", 1)[1]
            if b"Content-Length" not in buf:
                break
            try:
                need = int(buf.split(b"Content-Length:", 1)[1].split(b"\r\n")[0].strip())
                if len(body) >= need:
                    break
            except (ValueError, IndexError):
                break
    s.close()
    head, _, raw_body = buf.partition(b"\r\n\r\n")
    status = head.split(b"\r\n", 1)[0].decode("latin1")
    return status, raw_body.decode("utf-8", "replace").strip()


def public_ip(spec: dict, timeout: int = 25) -> dict:
    """Fetch the exit IP + geo through a freshly started relay (the dashboard's Test)."""
    sticky = ""
    host = str(spec.get("host") or "")
    country = clean_country(str(spec.get("country") or ""))
    eff_user = user_for_country(str(spec.get("user") or ""), country)
    if spec.get("sticky"):
        sticky = spec["sticky"]
    relay = ProxyRelay(host, int(spec.get("port") or 0), eff_user,
                       str(spec.get("pass") or ""), kind=str(spec.get("kind") or "http"),
                       sticky=sticky).start()
    started = time.time()
    try:
        # Try ip-api.com first so Test confirms exit country + city alongside the IP.
        status, body = _http_get_via_relay(
            relay.port, "ip-api.com", "/json?fields=status,country,countryCode,city,isp,query", timeout
        )
        ok = status.startswith("HTTP/1.1 200") or status.startswith("HTTP/1.0 200")
        if ok and body:
            try:
                geo = json.loads(body)
                if geo.get("query"):
                    return {
                        "ok": True,
                        "ip": geo.get("query") or "",
                        "country": str(geo.get("countryCode") or country or "").upper(),
                        "country_name": geo.get("country") or "",
                        "city": geo.get("city") or "",
                        "isp": geo.get("isp") or "",
                        "requested_country": country,
                        "ms": int((time.time() - started) * 1000),
                        "kind": relay.kind,
                        "status": status,
                        "error": "",
                    }
            except ValueError:
                pass
        status, body = _http_get_via_relay(relay.port, "api.ipify.org", "/", timeout)
        ok = status.startswith("HTTP/1.1 200") or status.startswith("HTTP/1.0 200")
        return {"ok": bool(ok and body), "ip": body if ok else "",
                "country": country, "requested_country": country,
                "ms": int((time.time() - started) * 1000),
                "kind": relay.kind, "status": status,
                "error": "" if ok else status.strip()}
    except OSError as exc:
        return {"ok": False, "error": str(exc), "kind": relay.kind,
                "ms": int((time.time() - started) * 1000)}
    finally:
        relay.stop()


def _b64json(raw: str) -> dict:
    return json.loads(base64.b64decode(raw.encode()).decode())


def main(argv: Optional[list] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(json.dumps({"error": "usage: test (--b64 <base64 json> | --id <pool_id>) [--country XX]"}))
        return 2
    cmd = args[0]
    cc = ""
    if "--country" in args:
        ci = args.index("--country")
        cc = args[ci + 1] if ci + 1 < len(args) else ""
    if cmd == "test" and "--b64" in args:
        try:
            spec = _b64json(args[args.index("--b64") + 1])
            if cc:
                spec["country"] = cc
            print(json.dumps(public_ip(spec)))
            return 0
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"ok": False, "error": str(exc)}))
            return 1
    if cmd == "test" and "--id" in args:
        try:
            from emu import proxy_pool as PP
            pid = args[args.index("--id") + 1]
            row, _ = PP.pick(country=cc) if pid in ("", "auto") else (PP.get(pid), 0)
            if not row:
                print(json.dumps({"ok": False, "error": f"proxy not found: {pid}"}))
                return 1
            spec = dict(row)
            if cc:
                spec["country"] = cc
            print(json.dumps(public_ip(spec)))
            return 0
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"ok": False, "error": str(exc)}))
            return 1
    print(json.dumps({"error": f"unknown command {cmd}"}))
    return 2


if __name__ == "__main__":
    sys.exit(main())
