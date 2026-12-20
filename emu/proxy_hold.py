"""emu.proxy_hold — keep a proxy relay up for one emulator so the dashboard can connect / disconnect it.

  python -m emu.proxy_hold connect <serial> [proxy_id|auto]   -> JSON state (detached holder process)
  python -m emu.proxy_hold disconnect <serial>                -> JSON
  python -m emu.proxy_hold status                             -> {"holds": [...]}

The holder owns a ProxyRelay (adds the proxy login, counts bytes) and points the device's global proxy at it;
state lives in data/emu_proxy/<serial>.json (untracked). The pool (data/igv2_proxies.json) supplies the proxy,
sticky session token included, and records the usage when the hold ends.
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import signal
import subprocess
import sys
import time
from typing import Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_DIR = os.path.join(ROOT, "data", "emu_proxy")


def _path(serial: str) -> str:
    return os.path.join(STATE_DIR, serial.replace(":", "_").replace("/", "_") + ".json")


def _err_path(serial: str) -> str:
    return _path(serial) + ".err"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _read(serial: str) -> Optional[dict]:
    try:
        with open(_path(serial), encoding="utf-8") as fh:
            st = json.load(fh)
    except (OSError, ValueError):
        return None
    if not _alive(int(st.get("pid") or 0)):
        try:
            os.unlink(_path(serial))
        except OSError:
            pass
        try:
            from emu.adb import Device
            from emu.proxy_relay import detach
            detach(Device(serial))
        except Exception:  # noqa: BLE001
            pass
        return None
    return st


def ensure_clean_unless_held(serial: str) -> bool:
    """If no live UI proxy holder exists for ``serial``, clear any stale global proxy on the device."""
    if _read(serial):
        return True
    try:
        from emu.adb import Device
        from emu.proxy_relay import detach
        detach(Device(serial))
    except Exception:  # noqa: BLE001
        pass
    return False


def status() -> dict:
    holds = []
    if os.path.isdir(STATE_DIR):
        for f in sorted(os.listdir(STATE_DIR)):
            if f.endswith(".json"):
                try:
                    serial = json.load(open(os.path.join(STATE_DIR, f), encoding="utf-8")).get("serial", "")
                except (OSError, ValueError):
                    continue
                st = _read(serial) if serial else None
                if st:
                    holds.append(st)
    return {"holds": holds}


def disconnect(serial: str) -> dict:
    from emu.adb import Device
    from emu.proxy_relay import detach
    st = _read(serial)
    if st:
        try:
            os.kill(int(st["pid"]), signal.SIGTERM)
        except OSError:
            pass
        for _ in range(30):                       # the holder detaches the device itself on SIGTERM
            if not _alive(int(st["pid"])):
                break
            time.sleep(0.2)
    try:
        detach(Device(serial))                    # also clears a proxy left behind by a dead process
    except Exception:  # noqa: BLE001
        pass
    return {"serial": serial, "connected": False}


def connect(serial: str, proxy_id: str = "auto", spec: Optional[dict] = None,
            country: str = "") -> dict:
    """Attach a proxy to ``serial``.

    ``spec`` (manual edit from the instance card) wins over ``proxy_id``:
    ``{kind: http|socks5, host, port, user, pass, country}`` — any provider, not only
    what the IG v2 pool happens to hold.
    """
    from emu import proxy_pool as PP
    from emu.proxy_relay import DEFAULT_PORTS, clean_country
    disconnect(serial)
    cc = clean_country(country or (spec or {}).get("country") or "")
    if spec:
        host = str(spec.get("host") or "").strip()
        kind = str(spec.get("kind") or "http").lower()
        try:
            port = int(spec.get("port") or DEFAULT_PORTS.get(kind, 8080))
        except (TypeError, ValueError):
            return {"serial": serial, "connected": False, "error": "port must be a number"}
        if not host or not (0 < port < 65536):
            return {"serial": serial, "connected": False, "error": "host/port required"}
        row = {"id": "manual", "host": host, "port": port,
               "user": str(spec.get("user") or ""), "pass": str(spec.get("pass") or ""),
               "kind": "socks5" if kind.startswith("socks") else "http",
               "country": cc}
        b64 = base64.b64encode(json.dumps(row).encode()).decode()
    else:
        row, _wait = (PP.pick(country=cc) if proxy_id in ("", "auto") else (PP.get(proxy_id), True))
        if not row:
            return {"serial": serial, "connected": False, "error": "no usable proxy in the pool"}
        b64 = ""
    os.makedirs(STATE_DIR, exist_ok=True)
    for p in (_path(serial), _err_path(serial)):
        try:
            os.unlink(p)
        except OSError:
            pass
    cmd = [sys.executable, "-m", "emu.proxy_hold", "_hold", serial]
    cmd.extend(["--b64", b64] if spec else [row["id"]])
    if cc:
        cmd.extend(["--country", cc])
    subprocess.Popen(cmd, cwd=ROOT,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    err_file = _err_path(serial)
    for _ in range(60):                           # the holder writes its state once preflight passes & relay attaches
        st = _read(serial)
        if st:
            return dict(st, connected=True)
        if os.path.exists(err_file):
            try:
                with open(err_file, encoding="utf-8") as fh:
                    err = fh.read().strip()
                os.unlink(err_file)
            except OSError:
                err = "proxy preflight failed"
            return {"serial": serial, "connected": False, "error": err or "proxy preflight failed"}
        time.sleep(0.25)
    return {"serial": serial, "connected": False, "error": "holder did not start"}


def _hold(serial: str, proxy_id: str = "", b64: str = "", country: str = "") -> None:
    from emu import proxy_pool as PP
    from emu.adb import Device
    from emu.proxy_relay import ProxyRelay, attach, clean_country, detach, extract_country, user_for_country
    err_file = _err_path(serial)

    def write_err(msg: str) -> None:
        os.makedirs(STATE_DIR, exist_ok=True)
        tmp = err_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(msg)
        os.replace(tmp, err_file)

    row = json.loads(base64.b64decode(b64.encode()).decode()) if b64 else PP.get(proxy_id)
    if not row:
        write_err("proxy not found")
        return
    cc = clean_country(country or row.get("country") or "")
    eff_user = user_for_country(row["user"], cc)
    eff_cc = cc or extract_country(eff_user)
    sticky = row.get("sticky_fmt", "")
    relay = ProxyRelay(row["host"], row["port"], eff_user, row["pass"],
                       sticky=sticky.format(secrets.token_hex(4)) if sticky else "",
                       kind=row.get("kind") or "http").start()
    chk = relay.check(timeout=10)
    if chk != "ok":
        if row.get("id") and row["id"] != "manual":
            try:
                PP.mark_status(row["id"], chk)
            except Exception:  # noqa: BLE001
                pass
        relay.stop()
        err_map = {
            "auth": "proxy upstream rejected credentials (407/401)",
            "balance": "proxy upstream out of balance (402)",
            "down": "proxy upstream unreachable / timed out",
        }
        write_err(err_map.get(chk, f"proxy check failed: {chk}"))
        return
    if row.get("id") and row["id"] != "manual":
        try:
            PP.mark_status(row["id"], "ok")
        except Exception:  # noqa: BLE001
            pass
    dev = Device(serial)
    stop = {"now": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
    signal.signal(signal.SIGINT, lambda *_: stop.update(now=True))
    try:
        gw = attach(dev, relay.port)
    except Exception as exc:  # noqa: BLE001
        relay.stop()
        write_err(f"adb attach failed: {exc}")
        return
    state = {"serial": serial, "pid": os.getpid(), "port": relay.port, "gateway": gw,
             "proxy_id": row.get("id", "manual"), "kind": relay.kind,
             "remote_port": row.get("port"), "country": eff_cc,
             "host": row["host"], "user": eff_user[:6] + "…" + eff_user[-8:] if len(eff_user) > 16 else eff_user,
             "since": int(time.time()), "bytes": 0}
    path = _path(serial)

    def write() -> None:
        state["bytes"] = relay.bytes_used
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh)
        os.replace(tmp, path)

    write()
    try:
        while not stop["now"]:
            time.sleep(2)
            write()
    finally:
        try:
            detach(dev)
        except Exception:  # noqa: BLE001
            pass
        relay.stop()
        try:
            os.unlink(path)
        except OSError:
            pass


def main(argv: list) -> int:
    cmd = argv[0] if argv else "status"
    cc = ""
    if "--country" in argv:
        ci = argv.index("--country")
        cc = argv[ci + 1] if ci + 1 < len(argv) else ""
    if cmd == "status":
        out = status()
    elif cmd == "connect" and len(argv) >= 2:
        spec = None
        pid_arg = "auto"
        if "--b64" in argv:
            try:
                spec = json.loads(base64.b64decode(argv[argv.index("--b64") + 1].encode()).decode())
            except Exception:  # noqa: BLE001
                out = {"serial": argv[1], "connected": False, "error": "bad proxy spec"}
                print(json.dumps(out))
                return 1
        elif len(argv) > 2 and not argv[2].startswith("--"):
            pid_arg = argv[2]
        out = connect(argv[1], pid_arg, spec=spec, country=cc)
    elif cmd == "disconnect" and len(argv) >= 2:
        out = disconnect(argv[1])
    elif cmd == "_hold" and len(argv) >= 2:
        if "--b64" in argv:
            _hold(argv[1], argv[2], argv[argv.index("--b64") + 1], country=cc)
        elif len(argv) >= 3:
            _hold(argv[1], argv[2], country=cc)
        return 0
    else:
        out = {"error": "usage: connect <serial> [proxy_id|auto] [--b64 spec] [--country XX] | disconnect <serial> | status"}
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
