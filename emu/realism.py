"""emu.realism — the device surface props cannot reach.

A prop matrix fixes what ``android.os.Build`` reports. It does not fix the
three things a device-fingerprinting SDK reads *around* the framework:

===========================  ==============================================
surface                      stock Redroid reports
===========================  ==============================================
``/proc/version``            ``7.0.0-38-generic #38-Ubuntu … x86_64`` (the HOST kernel)
``/proc/cpuinfo``            ``12th Gen Intel(R) Core(TM) i5-1245U``
network interfaces           ``lo`` + ``eth0`` (a phone has ``wlan0``)
display mode                 720x1280 @ 30 Hz unless the boot args were right
``net.hostname``             ``android-aab4d1`` (real devices use 16 hex)
===========================  ==============================================

``apply()`` layers the fixable ones, idempotently, on every boot (mounts are
per-container and vanish with it). It is deliberately *best effort*: a failed
mount must never cost an account, so callers log instead of raising.

What is NOT fixable from inside the container, and is therefore reported by
``audit_device`` rather than faked:

* ``uname(2)`` — ``utsname`` comes from the kernel, not ``/proc``.
* sensors / camera HALs — the image ships none (``dumpsys sensorservice`` says
  "No Sensors on the device"); a stub HAL that *reports nothing* is still a
  tell, so this needs a real virtual HAL, not a prop.
* the radio (RIL) — ``gsm.*`` props are cosmetic; ``TelephonyManager`` reads
  the modem, which does not exist. Do not advertise a registered network.
  SIM *identity* props (``gsm.sim.state`` / operator / ICCID / IMSI) are still
  written by the dashboard and by ``emu.fingerprint.apply_runtime`` because
  ``getprop``-reading SDKs use them, but ``getSimState()`` stays 0 and there is
  no subscription: ``audit_device`` reports that split as a residual. Closing
  it needs a framework hook (Magisk + Zygisk + LSPosed), not a prop.
* GL renderer string — ``glGetString(GL_RENDERER)`` is SwiftShader unless
  ``/dev/dri`` is passed through.

CLI
---
    python -m emu.realism apply  <serial>      # harden a running device
    python -m emu.realism audit  <serial>      # full realism report (JSON)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from typing import Dict, List, Optional, Tuple

from emu import fingerprint

REMOTE_DIR = "/data/.realism"
STATE_KEY = "persist.sys.ig_realism"

_CPU_FEATURES = ("fp asimd evtstrm aes pmull sha1 sha2 crc32 atomics fphp "
                 "asimdhp cpuid asimdrdm lrcpc dcpop asimddp")


# --------------------------------------------------------------------------
# docker helpers (root inside the container; adb shell is uid 2000)
# --------------------------------------------------------------------------
def _container(device) -> Optional[str]:
    return fingerprint.container_for_port(int(device.serial.rsplit(":", 1)[-1])) \
        if ":" in device.serial else None


def _dexec(container: str, cmd: str, stdin: Optional[bytes] = None,
           timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "exec", "-i", container, "sh", "-c", cmd],
                          input=stdin, capture_output=True, timeout=timeout)


def _put(container: str, path: str, text: str) -> bool:
    p = _dexec(container, f"mkdir -p {REMOTE_DIR}; cat > {path}", text.encode())
    return p.returncode == 0


# --------------------------------------------------------------------------
# /proc — kernel + cpuinfo of the emulated SoC
# --------------------------------------------------------------------------
def cpuinfo_for(identity: fingerprint.DeviceIdentity) -> str:
    """An arm64 ``/proc/cpuinfo`` for the emulated SoC.

    Sixteen identical Intel threads is the loudest CPU tell there is; real
    Android reports one block per core with implementer/variant/part, and the
    part numbers encode the actual big/little mix (0xd44 X1, 0xd0b A78,
    0xd05 A55, 0xd46/0xd47 A5xx/A7xx).
    """
    soc = fingerprint._SOCS.get(identity.soc) or {}
    cores = soc.get("cores") or [{"part": "0xd05", "variant": "0x1", "count": 8}]
    out: List[str] = []
    n = 0
    for cluster in cores:
        for _ in range(int(cluster.get("count") or 1)):
            out += [f"processor\t: {n}",
                    "BogoMIPS\t: 38.40",
                    f"Features\t: {_CPU_FEATURES}",
                    "CPU implementer\t: 0x41",
                    "CPU architecture: 8",
                    f"CPU variant\t: {cluster.get('variant', '0x1')}",
                    f"CPU part\t: {cluster.get('part', '0xd05')}",
                    "CPU revision\t: 1",
                    ""]
            n += 1
    return "\n".join(out) + "\n"


def version_for(identity: fingerprint.DeviceIdentity) -> str:
    soc = fingerprint._SOCS.get(identity.soc) or {}
    kernel = soc.get("kernel") or "5.10.107-android13-8-00019-g0000000000-ab9967125"
    # Real Android kernel banner: build user@host, the Android clang version,
    # then the commit count — never an Ubuntu string.
    return (f"Linux version {kernel} (build-user@build-host) "
            "(Android (8508608, based on r450784e) clang version 14.0.7) "
            "#1 SMP PREEMPT Wed Aug 9 10:22:31 UTC 2023\n")


def apply_proc(container: str, identity: fingerprint.DeviceIdentity,
               log=print) -> List[str]:
    applied: List[str] = []
    if not container:
        return applied
    version = version_for(identity)
    cpuinfo = cpuinfo_for(identity)
    want_v = version.split("Linux version ", 1)[1].split(" ", 1)[0]
    # Idempotent: the bind mount disappears with the container, and reading the
    # first token back costs one exec — cheaper than re-mounting every boot.
    cur = _dexec(container, "head -c 200 /proc/version")
    if want_v not in cur.stdout.decode("utf-8", "replace"):
        if _put(container, f"{REMOTE_DIR}/version", version) and \
                _dexec(container, f"mount --bind {REMOTE_DIR}/version /proc/version").returncode == 0:
            applied.append("proc:version")
    cur = _dexec(container, "grep -c 'CPU implementer' /proc/cpuinfo")
    if cur.stdout.strip() in (b"", b"0"):
        if _put(container, f"{REMOTE_DIR}/cpuinfo", cpuinfo) and \
                _dexec(container, f"mount --bind {REMOTE_DIR}/cpuinfo /proc/cpuinfo").returncode == 0:
            applied.append("proc:cpuinfo")
    if applied:
        log("realism: " + ", ".join(applied))
    return applied


# --------------------------------------------------------------------------
# wlan0 — a phone enumerates wlan0, never eth0 alone
# --------------------------------------------------------------------------
def _mac_for(identity: fingerprint.DeviceIdentity) -> str:
    return fingerprint.mac_for(identity, "wlan")


def lan_ip_for(identity: fingerprint.DeviceIdentity) -> str:
    """A plausible home-LAN address for wlan0 (192.168.x.y).

    It is not the interface that carries traffic (eth0 does), but
    ``NetworkInterface`` is enumerated by fingerprinting SDKs and a Wi-Fi
    interface with no IPv4 at all is unusual on a phone that is online.
    """
    h = hashlib.sha256((identity.serial + "|lan").encode()).hexdigest()
    third = [0, 1, 4, 8, 16, 20, 50, 100][int(h[:2], 16) % 8]
    fourth = 20 + int(h[2:4], 16) % 230
    return f"192.168.{third}.{fourth}"


def apply_wlan(container: Optional[str], identity: fingerprint.DeviceIdentity,
               log=print) -> List[str]:
    if not container:
        return []
    applied: List[str] = []
    cur = _dexec(container, "ip -o link show wlan0 2>/dev/null")
    if not (cur.returncode == 0 and cur.stdout.strip()):
        mac = _mac_for(identity)
        cmd = (f"ip link add wlan0 type dummy && ip link set wlan0 address {mac} "
               f"&& ip link set wlan0 up")
        if _dexec(container, cmd).returncode == 0:
            applied.append("wlan0")
            log(f"realism: wlan0 {mac}")
    addr = _dexec(container, "ip -4 -o addr show wlan0 2>/dev/null")
    # `ip -4` still prints the link-local inet6 line on some toybox builds;
    # look for an IPv4 address, not merely for output.
    # _dexec returns bytes (no text=True) — compare as bytes.
    if b" inet " not in (addr.stdout or b""):
        ip = lan_ip_for(identity)
        if _dexec(container, f"ip addr add {ip}/24 dev wlan0").returncode == 0:
            applied.append(f"wlan0-ip={ip}")
            log(f"realism: wlan0 {ip}")
    return applied


# --------------------------------------------------------------------------
# display + identity settings (adb, unprivileged)
# --------------------------------------------------------------------------
def apply_screen(device, identity: fingerprint.DeviceIdentity, log=print) -> List[str]:
    applied: List[str] = []
    _, out, _ = device.shell("wm size", timeout=10)
    want = f"{identity.width}x{identity.height}"
    if want not in out:
        device.shell(f"wm size {want}", timeout=15)
        applied.append(f"size={want}")
    _, out, _ = device.shell("wm density", timeout=10)
    if str(identity.dpi) not in out:
        device.shell(f"wm density {identity.dpi}", timeout=15)
        applied.append(f"density={identity.dpi}")
    # Displays report a mode list; 30 Hz is below every panel in the catalogue.
    peak = max(60, int(identity.fps or 60))
    device.shell(f"settings put system peak_refresh_rate {peak}", timeout=10)
    device.shell(f"settings put system min_refresh_rate {60 if peak > 60 else peak}",
                 timeout=10)
    if applied:
        log("realism: display " + ", ".join(applied))
    return applied


def apply_net_identity(device, identity: fingerprint.DeviceIdentity,
                       log=print) -> List[str]:
    """``net.hostname`` shape — Android generates ``android-`` + 16 hex chars.

    The dashboard shipped 6 hex chars, a length no Android build produces.
    """
    host = "android-" + hashlib.sha256((identity.android_id or identity.serial).encode()).hexdigest()[:16]
    code, cur, _ = device.shell("getprop net.hostname", timeout=10)
    if code != 0 or cur.strip() != host:
        device.shell(f"setprop net.hostname {host}", timeout=10)
        return ["hostname"]
    return []


def apply(device, identity: Optional[fingerprint.DeviceIdentity] = None,
          log=print) -> Dict[str, List[str]]:
    """Harden a live device to ``identity``. Never raises."""
    out: Dict[str, List[str]] = {}
    try:
        identity = identity or fingerprint.identity_for(device)
        if identity is None:
            return out
        container = _container(device)
        out["proc"] = apply_proc(container, identity, log=log) if container else []
        out["wlan"] = apply_wlan(container, identity, log=log)
        out["display"] = apply_screen(device, identity, log=log)
        out["net"] = apply_net_identity(device, identity, log=log)
    except Exception as exc:  # noqa: BLE001 — realism is never fatal
        log(f"realism: {exc}")
    return out


# --------------------------------------------------------------------------
# audit — what a fingerprinting SDK reads
# --------------------------------------------------------------------------
def audit_device(device, identity: Optional[fingerprint.DeviceIdentity] = None) -> dict:
    identity = identity or fingerprint.identity_for(device)
    live = fingerprint.read_identity(device)
    report = fingerprint.audit(live)
    faults: List[str] = list(report["faults"])

    container = _container(device)
    checks: Dict[str, str] = {}

    def sh(cmd: str, timeout: int = 20) -> str:
        code, out, _ = device.shell(cmd, timeout=timeout)
        return out.strip() if code == 0 else ""

    # `/proc` is the container's, not the framework's.
    version = sh("cat /proc/version")
    checks["kernel"] = version
    if version and any(x in version.lower() for x in ("ubuntu", "generic", "debian", "x86_64")):
        faults.append(f"/proc/version is the host kernel: {version[:80]}")

    cpu = sh("grep -E 'model name|CPU implementer' /proc/cpuinfo | head -2")
    checks["cpuinfo"] = cpu
    if "model name" in cpu.lower():
        faults.append(f"/proc/cpuinfo reports a desktop CPU: {cpu.splitlines()[0][:70]}")

    ifaces = sh("ip -o link | awk -F': ' '{print $2}' | tr '\\n' ' '")
    checks["interfaces"] = ifaces
    if ifaces and "wlan0" not in ifaces:
        faults.append(f"no wlan0 (interfaces: {ifaces.strip()})")
    elif not sh("ip -4 -o addr show wlan0"):
        faults.append("wlan0 has no IPv4 address (a phone's Wi-Fi interface does)")

    # The transport + gateway are what ConnectivityManager reports. A Docker
    # bridge is recognisable: ETHERNET transport and a 172.17/16 gateway.
    conn = sh("dumpsys connectivity 2>/dev/null | grep -m1 NetworkAgentInfo")
    checks["connectivity"] = conn[:200]
    if "Transports: ETHERNET" in conn:
        faults.append("ConnectivityManager reports ETHERNET (phones report WIFI)")
    gw = ""
    m = re.search(r"0\.0\.0\.0/0 -> ([0-9.]+)", conn)
    if m:
        gw = m.group(1)
        checks["gateway"] = gw
        if gw.startswith("172.1") or gw.startswith("172.2") or gw.startswith("172.3"):
            faults.append(f"default gateway {gw} is a Docker bridge, not a LAN router")

    sensors = sh("dumpsys sensorservice 2>/dev/null | head -3")
    checks["sensors"] = sensors
    if "No Sensors on the device" in sensors or "devInitCheck : -19" in sensors:
        faults.append("no sensors: SensorManager reports an empty list")

    cams = sh("dumpsys media.camera 2>/dev/null | grep -m1 'Number of camera devices'")
    checks["cameras"] = cams
    if "Number of camera devices: 0" in cams:
        faults.append("no camera devices (CameraManager sees none)")

    gms = sh("pm list packages com.google.android.gms")
    checks["gms"] = gms
    if "com.google.android.gms" not in gms:
        faults.append("no com.google.android.gms (a retail handset ships it)")

    screen = sh("wm size") + " " + sh("wm density")
    checks["screen"] = screen.strip()
    if identity:
        want = f"{identity.width}x{identity.height}"
        if want not in screen:
            faults.append(f"screen {screen.strip()[:40]} != model panel {want}")

    tele = sh("dumpsys telephony.registry 2>/dev/null | grep -m1 mServiceState")
    checks["telephony"] = tele
    if "OUT_OF_SERVICE" in tele and live.get("gsm.network.type") == "LTE":
        faults.append("props advertise LTE but TelephonyManager reports OUT_OF_SERVICE")

    # SIM identity props (gsm.sim.*) are written by the dashboard and by
    # emu.fingerprint.apply_runtime so getprop readers see an inserted SIM.
    # The framework cannot agree: Redroid ships no RIL, so TelephonyManager has
    # no subscription. Reported as a residual (needs a LSPosed hook to close),
    # not as a fault — deleting the props would not make the device any more
    # phone-like.
    subs = sh("dumpsys isub 2>/dev/null | grep -m1 defaultSubId")
    checks["subscriptions"] = subs
    if live.get("gsm.sim.state") and "defaultSubId=-1" in subs:
        report["residuals"].append(
            "SIM identity is props-only: gsm.sim.state=" + live.get("gsm.sim.state", "")
            + " but TelephonyManager has no subscription (no RIL)")

    gles = sh("dumpsys SurfaceFlinger 2>/dev/null | grep -m1 'GLES:'")
    checks["gles"] = gles
    if "SwiftShader" in gles or "0x0000C0DE" in gles:
        faults.append("GLES renderer is SwiftShader (software rasterizer)")

    report["faults"] = faults
    report["score"] = max(0, 100 - 25 * len(report["tells"])
                          - 5 * len(faults) - len(report["residuals"]))
    report["checks"] = checks
    report["device"] = identity.key if identity else ""
    return report


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    from emu.adb import Device

    ap = argparse.ArgumentParser(prog="python -m emu.realism")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, help_ in (("apply", "harden a running device"),
                        ("audit", "full realism report (JSON)")):
        p = sub.add_parser(name, help=help_)
        p.add_argument("serial")
    args = ap.parse_args(argv)

    device = Device(args.serial)
    if not device.connect():
        print(json.dumps({"error": f"cannot reach {args.serial}"}))
        return 2
    if args.cmd == "apply":
        print(json.dumps(apply(device), indent=2))
        return 0
    print(json.dumps(audit_device(device), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
