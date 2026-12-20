"""emu.hooks — can this image run Magisk modules / Zygisk / LSPosed at all?

Why this exists
---------------
Redroid is installed with a **bootless** Magisk patch. Root works (`adb root`,
`magisk -V` -> 30400) but that says nothing about the *module lifecycle*, and a
module that never runs is indistinguishable from a hook that silently failed.
Everything the device-trust layer wants beyond props is built on that lifecycle:

* LSPosed / Xposed — framework-level ``TelephonyManager`` SIM identity
* TrickyStore / TEESimulator — keybox for Play Integrity DEVICE
* Shamiko / DenyList — hiding root from DroidGuard

So the fleet has to be able to answer "can hooks work on this image?" in one
probe, instead of after an hour of building an APK that installs into a void.

The probe is deliberately dumb and therefore trustworthy: install a marker
module whose ``post-fs-data.sh`` and ``service.sh`` write a file, reboot the
container, then look for the file.

* marker present -> module lifecycle runs; the hook tier is open
* marker absent  -> modules are inert; the hook tier is closed on this image

Usage
-----
    python -m emu.hooks status localhost:5564          # read-only, never reboots
    python -m emu.hooks probe  localhost:5564          # install + reboot + verify
    python -m emu.hooks probe  localhost:5564 --no-reboot   # install, check later

``probe`` is **disruptive**: it reboots the container (whatever is running in it
dies). Never point it at a slot mid-cycle. ``status`` is safe anywhere.
"""
from __future__ import annotations

import json
import sys
import time
from typing import Dict, List, Optional, Tuple

from emu.adb import Device

MODULE_ID = "emu_hookprobe"
MODULE_DIR = f"/data/adb/modules/{MODULE_ID}"
MARKER_DIR = "/data/local/tmp/.emu_hookprobe"

_MODULE_PROP = """id={mid}
name=emu hook capability probe
version=v1
versionCode=1
author=emu.hooks
description=Writes markers at post-fs-data and service so the harness can tell \
whether Magisk modules execute on this image.
"""

_POST_FS_DATA = """#!/system/bin/sh
# Runs only if Magisk's module lifecycle is alive on this image.
mkdir -p {md}
date > {md}/post-fs-data
getprop ro.build.fingerprint >> {md}/post-fs-data
"""

_SERVICE = """#!/system/bin/sh
mkdir -p {md}
date > {md}/service
ps -A 2>/dev/null | grep -c '[z]ygote' >> {md}/service
"""


def _sh(dev: Device, cmd: str, timeout: int = 20) -> str:
    code, out, _ = dev.shell(cmd, timeout=timeout)
    return out if code == 0 else ""


def _docker_root(dev: Device, cmd: str, timeout: int = 20) -> Optional[Tuple[int, str, str]]:
    """Run ``cmd`` as root via ``docker exec`` when the serial maps to a local container."""
    name = _container(dev)
    if not name:
        return None
    import subprocess
    try:
        p = subprocess.run(["docker", "exec", name, "sh", "-c", cmd],
                           capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout or "", p.stderr or ""
    except Exception:  # noqa: BLE001
        return None


def _is_root(dev: Device) -> bool:
    """True when adbd already runs as root (`adb root`), so `su 0` is unnecessary.

    Redroid's Magisk may refuse `su` for the shell uid; after `adb root` the
    shell *is* root, and prefixing `su 0` then fails with "Permission denied"
    on exactly the paths this module must write.
    """
    cached = getattr(dev, "_hooks_root", None)
    if cached is None:
        cached = _sh(dev, "id -u 2>/dev/null").strip() == "0"
        setattr(dev, "_hooks_root", cached)
    return cached


def _reset_root(dev: Device) -> None:
    """Forget the cached root state — adbd drops back to shell on reboot."""
    if hasattr(dev, "_hooks_root"):
        delattr(dev, "_hooks_root")


def _root_shell(dev: Device, cmd: str, timeout: int = 20) -> Tuple[int, str, str]:
    """Execute ``cmd`` as root without triggering Magisk shell-uid `su` rejections."""
    res = _docker_root(dev, cmd, timeout=timeout)
    if res is not None:
        return res
    if _is_root(dev):
        return dev.shell(cmd, timeout=timeout)
    try:
        if dev.ensure_root(timeout=min(timeout, 15)):
            setattr(dev, "_hooks_root", True)
            return dev.shell(cmd, timeout=timeout)
    except Exception:  # noqa: BLE001
        pass
    return dev.shell(f"su 0 {cmd}", timeout=timeout)


def _sh_root(dev: Device, cmd: str, timeout: int = 20) -> str:
    code, out, _ = _root_shell(dev, cmd, timeout=timeout)
    return out if code == 0 else ""


def _prop(dev: Device, key: str) -> str:
    return _sh(dev, f"getprop {key}").strip()


def _exists(dev: Device, path: str) -> bool:
    return bool(_sh_root(dev, f"ls -d {path} 2>/dev/null").strip())


def _container(device: Device) -> Optional[str]:
    """Docker container that publishes this device's adb port (None if unknown)."""
    try:
        from emu.fingerprint import container_for_port
    except Exception:  # noqa: BLE001
        return None
    serial = getattr(device, "serial", "")
    if ":" not in serial:
        return None
    try:
        return container_for_port(int(serial.rsplit(":", 1)[-1]))
    except Exception:  # noqa: BLE001
        return None


def _zygote_exe(dev: Device) -> str:
    """What the zygote process is actually running.

    Zygisk works by replacing ``app_process64`` before zygote starts. If the
    link resolves to the stock AOSP binary (a few KB, no Magisk mount) then
    Zygisk is not injected, whatever the Magisk setting says.
    """
    pid = _sh(dev, "pidof zygote64 2>/dev/null || pidof zygote 2>/dev/null").strip()
    pid = pid.split()[0] if pid else ""
    if not pid:
        return "no-zygote-pid"
    return _sh_root(dev, f"readlink /proc/{pid}/exe 2>/dev/null").strip() or "unknown"


def status(device: Device) -> Dict[str, object]:
    """Read-only capability snapshot. Never reboots, never writes."""
    version = _sh_root(
        device,
        "(/sbin/magisk -v || /data/adb/magisk/magisk -v) 2>/dev/null",
    ).strip()
    setting = ""
    if version:
        out = _sh_root(
            device,
            "(/sbin/magisk --sqlite \"SELECT value FROM settings WHERE key='zygisk'\" "
            "|| /data/adb/magisk/magisk --sqlite \"SELECT value FROM settings WHERE key='zygisk'\") 2>/dev/null",
        )
        setting = out.strip().split("=")[-1].strip()
    zygote = _zygote_exe(device)
    pid_zygiskd = _sh_root(device, "pidof zygiskd 2>/dev/null").strip()
    app_process = _sh(device, "ls -l /system/bin/app_process64 2>/dev/null").strip()
    modules = [m for m in _sh_root(device, "ls /data/adb/modules 2>/dev/null").split() if m]
    pending = [m for m in _sh_root(device, "ls /data/adb/modules_update 2>/dev/null").split() if m]
    marker = {
        "post_fs_data": _exists(device, f"{MARKER_DIR}/post-fs-data"),
        "service": _exists(device, f"{MARKER_DIR}/service"),
    }
    lspd = _exists(device, "/data/adb/lspd") or bool(
        _sh(device, "pidof lspd 2>/dev/null").strip())
    nb_zygisk = bool(_sh_root(
        device,
        "Z=$(pidof zygote64 2>/dev/null | awk '{print $1}'); "
        "[ -n \"$Z\" ] && grep -q 'libzygisk' /proc/$Z/maps 2>/dev/null && echo 1",
    ).strip())
    ig_shim = _exists(device, "/data/.realism/librealism64.so")
    # Zygisk is live if app_process is replaced, zygiskd runs, or Magisk maps
    # libzygisk via native bridge inside zygote64.
    zygisk_active = bool(pid_zygiskd) or ("magisk" in zygote and "app_process" in zygote) or nb_zygisk
    return {
        "serial": device.serial,
        "container": _container(device),
        "magisk": version,
        "zygisk_setting": setting or "unset",
        "zygisk_active": zygisk_active,
        "zygiskd_pid": pid_zygiskd,
        "zygote_exe": zygote,
        "app_process64": app_process,
        "modules": modules,
        "modules_pending_merge": pending,
        "marker": marker,
        "lsposed": lspd,
        "ig_realism_shim": ig_shim,
    }


def install_marker(device: Device, log=print) -> bool:
    """Write the marker module straight into /data/adb/modules (no zip needed).

    Direct directory install is what ``magisk --install-module`` ends up doing
    anyway, minus the zip parser — fewer moving parts on a box where the
    installer itself may be broken.
    """
    files = {
        f"{MODULE_DIR}/module.prop": _MODULE_PROP.format(mid=MODULE_ID),
        f"{MODULE_DIR}/post-fs-data.sh": _POST_FS_DATA.format(md=MARKER_DIR),
        f"{MODULE_DIR}/service.sh": _SERVICE.format(md=MARKER_DIR),
    }
    ok = True
    _root_shell(device, f"rm -rf {MARKER_DIR} && mkdir -p {MODULE_DIR} {MARKER_DIR}", timeout=20)
    for path, body in files.items():
        tmp = f"/data/local/tmp/{path.rsplit('/', 1)[-1]}"
        if not device.push_bytes(body.encode(), tmp):
            log(f"hooks: cannot push {tmp}")
            ok = False
            continue
        code, out, err = _root_shell(
            device, f"cp {tmp} {path} && chmod 644 {path} && rm -f {tmp}", timeout=20)
        if code != 0 or not _exists(device, path):
            log(f"hooks: cannot install {path}: {(err or out).strip()[:80]}")
            ok = False
    _root_shell(device, f"chmod 755 {MODULE_DIR}/post-fs-data.sh {MODULE_DIR}/service.sh", timeout=20)
    log(f"hooks: marker module installed at {MODULE_DIR}" if ok
        else "hooks: marker module install INCOMPLETE")
    return ok


def reboot_container(device: Device, wait: int = 180, log=print) -> bool:
    """`docker restart` the container behind this serial, then wait for boot."""
    import subprocess

    name = _container(device)
    if not name:
        log("hooks: cannot map serial to a container — reboot it yourself")
        return False
    log(f"hooks: docker restart {name}")
    try:
        subprocess.run(["docker", "restart", name], capture_output=True,
                       text=True, timeout=180)
    except Exception as exc:  # noqa: BLE001
        log(f"hooks: docker restart failed: {exc}")
        return False
    time.sleep(3)
    for _ in range(3):
        device.connect()
        time.sleep(4)
    _reset_root(device)
    try:
        device.ensure_root()
    except Exception:  # noqa: BLE001 — best effort; status falls back to su 0
        pass
    _reset_root(device)
    try:
        from emu.fingerprint import wait_ready
        return wait_ready(device, timeout=wait, log=log)
    except Exception:  # noqa: BLE001 — never fatal: the caller reads the marker
        time.sleep(15)
        return True


def cleanup_marker(device: Device, log=print) -> None:
    _root_shell(device, f"rm -rf {MODULE_DIR} {MARKER_DIR}", timeout=30)
    log("hooks: marker module removed")


def verdict(rep: Dict[str, object]) -> Dict[str, object]:
    """Turn a status snapshot into an answer, not a pile of facts."""
    marker = rep.get("marker") or {}
    ran = bool(marker.get("post_fs_data") or marker.get("service"))
    if ran:
        answer = "available"
        reason = ("Magisk module lifecycle runs on this image; Zygisk/LSPosed, "
                  "TrickyStore/TEESim and Shamiko can be used")
    elif rep.get("zygisk_active"):
        answer = "partial"
        reason = "Zygisk injected but module scripts did not run (marker missing)"
    else:
        answer = "blocked"
        reasons = []
        if not rep.get("magisk"):
            reasons.append("no Magisk")
        if rep.get("zygisk_setting") in ("unset", "0", ""):
            reasons.append("Zygisk setting off")
        if rep.get("zygote_exe", "").endswith("app_process64"):
            reasons.append("zygote runs the stock app_process64 (no Zygisk overlay)")
        if rep.get("modules_pending_merge"):
            reasons.append("modules stuck in modules_update (never merged)")
        reason = "; ".join(reasons) or "module lifecycle inert"
    return {
        "hooks": answer,
        "reason": reason,
        "marker_ran": ran,
        "framework_hooks_possible": answer in ("available", "partial"),
    }


def enable_zygisk(device: Device, log=print) -> bool:
    """Set Magisk's own Zygisk switch so the probe tests that path too.

    The switch alone proves nothing (verified: zygote kept running the stock
    ``app_process64``), which is exactly why the probe reports injection and
    module execution separately instead of trusting this flag.
    """
    _root_shell(
        device,
        "/sbin/magisk --sqlite \"REPLACE INTO settings (key,value) "
        "VALUES('zygisk',1);\"",
        timeout=30,
    )
    ok = _sh_root(
        device,
        "/sbin/magisk --sqlite \"SELECT value FROM settings WHERE key='zygisk'\"",
        timeout=30,
    ).strip().endswith("1")
    log(f"hooks: zygisk setting -> {'1' if ok else 'failed'}")
    return ok


def probe(device: Device, should_reboot: bool = True, enable_zyg: bool = False,
          log=print) -> Dict[str, object]:
    """Install the marker, (optionally) reboot, then report the verdict."""
    before = status(device)
    installed = install_marker(device, log=log)
    if enable_zyg:
        enable_zygisk(device, log=log)
    if not installed:
        before["install"] = False
        before.update(verdict(before))
        return before
    if not should_reboot:
        before["install"] = True
        before["note"] = "reboot the container, then run `status` to read the marker"
        return before
    reboot_container(device, log=log)
    time.sleep(2)
    device.connect()
    after = status(device)
    after["install"] = True
    after.update(verdict(after))
    return after


def _main(argv: List[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("--")]
    if len(args) < 2 or args[0] not in ("status", "probe"):
        print(__doc__.strip().split("Usage")[-1].strip(), file=sys.stderr)
        return 2
    cmd, serial = args[0], args[1]
    dev = Device(serial)
    if not dev.connect():
        print(json.dumps({"error": f"cannot reach {serial}"}))
        return 2
    if cmd == "status":
        rep = status(dev)
        rep.update(verdict(rep))
    else:
        rep = probe(dev, should_reboot="--no-reboot" not in argv,
                    enable_zyg="--enable-zygisk" in argv)
        # Always clean up: the verdict is already captured, and a stray module
        # left in /data/adb/modules outlives the probe (it also silently
        # changes the next module-lifecycle test). `--keep` for post-mortems.
        if "--keep" not in argv and rep.get("install"):
            cleanup_marker(dev)
    print(json.dumps(rep, indent=2))
    return 0 if rep.get("framework_hooks_possible") else 1


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
