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


def meminfo_for(current_meminfo: str, target_kb: int = 8053064) -> str:
    """Scale host /proc/meminfo down to a phone-sized 8 GB RAM profile."""
    m = re.search(r"^MemTotal:\s+(\d+)\s+kB", current_meminfo, re.M)
    host_kb = int(m.group(1)) if m else target_kb
    ratio = target_kb / max(host_kb, 1)
    scale_keys = {
        "MemTotal", "MemFree", "MemAvailable", "Buffers", "Cached",
        "Active", "Inactive", "Shmem", "Slab", "SReclaimable", "SUnreclaim",
        "AnonPages", "Mapped", "CommitLimit", "Committed_AS",
    }
    lines: List[str] = []
    for line in current_meminfo.splitlines():
        km = re.match(r"^([A-Za-z0-9_()]+):\s+(\d+)\s+kB$", line.strip())
        if km and km.group(1) in scale_keys:
            key = km.group(1)
            val = target_kb if key == "MemTotal" else max(1024, int(int(km.group(2)) * ratio))
            lines.append(f"{key + ':':<16}{val:>8} kB")
        else:
            lines.append(line)
    return "\n".join(lines) + "\n"


def cmdline_for(identity: fingerprint.DeviceIdentity) -> str:
    """Realistic Android kernel cmdline without host GRUB / Ubuntu / redroid tells."""
    boot_hw = _boot_hw_for(identity)
    serial = shlex.quote(identity.serial or "unknown").strip("'")
    bl = (identity.bootloader or "unknown").strip()
    bb = (identity.baseband or "unknown").strip()
    return (
        f"console=ttynull androidboot.verifiedbootstate=green androidboot.flash.locked=1 "
        f"androidboot.veritymode=enforcing androidboot.vbmeta.device_state=locked "
        f"androidboot.warranty_bit=0 androidboot.hardware={boot_hw} "
        f"androidboot.hardware.platform={identity.platform or boot_hw} "
        f"androidboot.serialno={serial} androidboot.bootloader={bl} "
        f"androidboot.baseband={bb} buildvariant=user\n"
    )


GPU_CONFIG_SH = """#!/system/bin/sh
# emu-gpu-drm-fallback
setup_vulkan() {
    case "$1" in
        i915) setprop ro.hardware.vulkan intel ;;
        amdgpu) setprop ro.hardware.vulkan radeon ;;
        virtio_gpu) setprop ro.hardware.vulkan virtio ;;
        v3d|vc4) setprop ro.hardware.vulkan broadcom ;;
        msm_drm) setprop ro.hardware.vulkan freedreno ;;
        panfrost) setprop ro.hardware.vulkan panfrost ;;
    esac
}

driver_for_render() {
    n="$1"
    if [ -r "/sys/kernel/debug/dri/$n/name" ]; then
        cut -d' ' -f1 "/sys/kernel/debug/dri/$n/name"
        return 0
    fi
    if [ -r "/sys/class/drm/renderD$n/device/uevent" ]; then
        sed -n 's/^DRIVER=//p' "/sys/class/drm/renderD$n/device/uevent" | head -1
        return 0
    fi
    return 1
}

setup_render_node() {
    chmod 666 /dev/dri/* 2>/dev/null || true
    node=$(getprop ro.boot.redroid_gpu_node)
    if [ -n "$node" ]; then
        setprop gralloc.gbm.device "$node"
        chmod 666 "$node" 2>/dev/null || true
        driver=$(driver_for_render "${node#/dev/dri/renderD}")
        setup_vulkan "$driver"
        return 0
    fi
    for p in /sys/class/drm/renderD*; do
        [ -e "$p" ] || continue
        d="${p##*renderD}"
        driver=$(driver_for_render "$d")
        [ -n "$driver" ] || continue
        setup_vulkan "$driver"
        case "$driver" in
            i915|amdgpu|nouveau|virtio_gpu|v3d|vc4|msm_drm|panfrost)
                node="/dev/dri/renderD$d"
                setprop gralloc.gbm.device "$node"
                chmod 666 "$node" 2>/dev/null || true
                return 0
                ;;
        esac
    done
    return 1
}

gpu_setup_host() {
    setprop ro.hardware.egl mesa
    setprop ro.hardware.gralloc gbm
    [ -z "$(getprop ro.boot.redroid_fps)" ] && setprop ro.boot.redroid_fps 60
}

gpu_setup_guest() {
    EGL_DIR=/vendor/lib64/egl
    egl=
    if [ -f $EGL_DIR/libEGL_angle.so ]; then egl=angle
    elif [ -f $EGL_DIR/libEGL_swiftshader.so ]; then egl=swiftshader
    fi
    setprop ro.hardware.egl "$egl"
    setprop ro.hardware.gralloc redroid
    setprop ro.hardware.vulkan pastel
}

mode=$(getprop ro.boot.redroid_gpu_mode guest)
if [ "$mode" = "host" ]; then
    setup_render_node
    gpu_setup_host
elif [ "$mode" = "guest" ]; then
    gpu_setup_guest
elif [ "$mode" = "auto" ]; then
    if setup_render_node; then gpu_setup_host; else gpu_setup_guest; fi
fi
"""


def patch_gpu_config(container: Optional[str], log=print) -> List[str]:
    """Patch /vendor/bin/gpu_config.sh so host GPU works without /sys/kernel/debug/dri."""
    if not container:
        return []
    chk = _dexec(container, "head -n 3 /vendor/bin/gpu_config.sh 2>/dev/null")
    if chk.returncode != 0 or b"emu-gpu-drm-fallback" in (chk.stdout or b""):
        return []
    res = _dexec(container, "cat > /vendor/bin/gpu_config.sh && chmod 755 /vendor/bin/gpu_config.sh",
                 GPU_CONFIG_SH.encode())
    if res.returncode == 0:
        log("realism: patched /vendor/bin/gpu_config.sh (DRM uevent + chmod 666)")
        return ["gpu_config"]
    return []


def cpu_topology_for(identity: Optional[fingerprint.DeviceIdentity]) -> Tuple[str, str, str]:
    """Return (cpu_range, big_khz, little_khz) for sysfs cpufreq & cpu/possible masking."""
    soc_key = getattr(identity, "soc", "") if identity else ""
    soc = fingerprint._SOCS.get(soc_key) if soc_key else None
    cores = (soc or {}).get("cores") or [{"count": 8}]
    total = max(4, sum(int(c.get("count") or 1) for c in cores))
    return f"0-{total - 1}\n", "2400000\n", "2000000\n"


def apply_proc(container: str, identity: fingerprint.DeviceIdentity,
               log=print) -> List[str]:
    applied: List[str] = []
    if not container:
        return applied
    version = version_for(identity)
    cpuinfo = cpuinfo_for(identity)
    cmdline = cmdline_for(identity)
    cpu_range, freq_big, freq_little = cpu_topology_for(identity)
    want_v = version.split("Linux version ", 1)[1].split(" ", 1)[0]
    # Idempotent: the bind mount disappears with the container, and reading the
    # first token back costs one exec — cheaper than re-mounting every boot.
    cur = _dexec(container, "head -c 200 /proc/version")
    if want_v not in cur.stdout.decode("utf-8", "replace"):
        if _put(container, f"{REMOTE_DIR}/version", version) and \
                _dexec(container, f"mount --bind {REMOTE_DIR}/version /proc/version").returncode == 0:
            applied.append("proc:version")
    cur_cmd = _dexec(container, "head -c 512 /proc/cmdline").stdout.decode("utf-8", "replace").lower()
    if any(t in cur_cmd for t in ("vmlinuz", "boot_image", "crashkernel", "root=uuid", "ubuntu")) or \
            (identity.serial and identity.serial.lower() not in cur_cmd):
        if _put(container, f"{REMOTE_DIR}/cmdline", cmdline) and \
                _dexec(container, f"mount --bind {REMOTE_DIR}/cmdline /proc/cmdline").returncode == 0:
            applied.append("proc:cmdline")
    cur = _dexec(container, "grep -c 'CPU implementer' /proc/cpuinfo")
    if cur.stdout.strip() in (b"", b"0"):
        if _put(container, f"{REMOTE_DIR}/cpuinfo", cpuinfo) and \
                _dexec(container, f"mount --bind {REMOTE_DIR}/cpuinfo /proc/cpuinfo").returncode == 0:
            applied.append("proc:cpuinfo")
    # Match sysfs core count + cpufreq (IG LX/0Cwm & MediaCodecInfoReporter read cpuinfo_max_freq & possible).
    cur_rng = _dexec(container, "cat /sys/devices/system/cpu/possible 2>/dev/null").stdout.decode("utf-8", "replace").strip()
    if cur_rng and cur_rng != cpu_range.strip():
        if _put(container, f"{REMOTE_DIR}/cpu_range", cpu_range) and \
                _dexec(container, f"mount --bind {REMOTE_DIR}/cpu_range /sys/devices/system/cpu/possible; mount --bind {REMOTE_DIR}/cpu_range /sys/devices/system/cpu/present").returncode == 0:
            applied.append("sys:cpu_range")
    cur_freq = _dexec(container, "cat /sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq 2>/dev/null").stdout.decode("utf-8", "replace").strip()
    if cur_freq.isdigit() and int(cur_freq) > 3_400_000:
        if _put(container, f"{REMOTE_DIR}/freq_big", freq_big) and _put(container, f"{REMOTE_DIR}/freq_little", freq_little):
            _dexec(container, (
                f"n=0; for p in /sys/devices/system/cpu/cpufreq/policy*/cpuinfo_max_freq; do "
                f"[ -e \"$p\" ] || continue; "
                f"f={REMOTE_DIR}/freq_big; [ \"$n\" -ge 4 ] && f={REMOTE_DIR}/freq_little; "
                f"mount --bind \"$f\" \"$p\" 2>/dev/null || true; n=$((n+1)); done"
            ))
            applied.append("sys:cpufreq")
    cur_mem = _dexec(container, "cat /proc/meminfo").stdout.decode("utf-8", "replace")
    mm = re.search(r"^MemTotal:\s+(\d+)\s+kB", cur_mem, re.M)
    if mm:
        mem_kb = int(mm.group(1))
        if mem_kb > 14_000_000 or mem_kb < 2_000_000:
            if _put(container, f"{REMOTE_DIR}/meminfo", meminfo_for(cur_mem)) and \
                    _dexec(container, f"mount --bind {REMOTE_DIR}/meminfo /proc/meminfo").returncode == 0:
                applied.append("proc:meminfo")
    # Mask host SMBIOS/DMI tables (e.g. Dell Inc. / Latitude) + keep DRI readable by app UIDs.
    dmi = _dexec(container, "[ -e /sys/devices/virtual/dmi/id/sys_vendor ] && echo present || true")
    if b"present" in (dmi.stdout or b""):
        cmd = (f"mkdir -p {REMOTE_DIR}/empty_dmi && chmod 0555 {REMOTE_DIR}/empty_dmi "
               f"&& mount --bind {REMOTE_DIR}/empty_dmi /sys/devices/virtual/dmi/id")
        if _dexec(container, cmd).returncode == 0:
            applied.append("sys:dmi_masked")
    _dexec(container, "chmod 666 /dev/dri/renderD* 2>/dev/null || true")
    if applied:
        log("realism: " + ", ".join(applied))
    return applied


def apply_hide_binaries(container: Optional[str], log=print) -> List[str]:
    """Hide /sbin/magisk, /system/xbin/su, and com.topjohnwu.magisk from app UIDs."""
    if not container:
        return []
    out: List[str] = []
    if _dexec(container, "chmod 0700 /sbin 2>/dev/null").returncode == 0:
        out.append("sbin=0700")
    xbin = _dexec(container, "[ -e /system/xbin/su ] && echo present || true")
    if b"present" in (xbin.stdout or b""):
        cmd = (f"mkdir -p {REMOTE_DIR}/empty_xbin && chmod 0700 {REMOTE_DIR}/empty_xbin "
               f"&& mount --bind {REMOTE_DIR}/empty_xbin /system/xbin")
        if _dexec(container, cmd).returncode == 0:
            out.append("xbin=hidden")
    if _dexec(container, "pm path com.topjohnwu.magisk >/dev/null 2>&1 && pm uninstall com.topjohnwu.magisk >/dev/null 2>&1").returncode == 0:
        out.append("magisk_apk=removed")
    if out:
        log("realism: " + ", ".join(out))
    return out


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
def _parse_wm(out: str) -> Tuple[str, str]:
    """Return (physical, override) values from `wm size` or `wm density` output."""
    phys, over = "", ""
    for line in str(out or "").splitlines():
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        kl = k.strip().lower()
        if kl.startswith("physical"):
            phys = v.strip()
        elif kl.startswith("override"):
            over = v.strip()
    return phys, over


def apply_screen(device, identity: fingerprint.DeviceIdentity, log=print) -> List[str]:
    applied: List[str] = []
    _, out, _ = device.shell("wm size", timeout=10)
    want = f"{identity.width}x{identity.height}"
    phys_sz, over_sz = _parse_wm(out)
    if phys_sz == want:
        if over_sz:
            device.shell("wm size reset", timeout=15)
            applied.append("size=reset")
    elif (over_sz or phys_sz) != want:
        device.shell(f"wm size {want}", timeout=15)
        applied.append(f"size={want}")

    _, out, _ = device.shell("wm density", timeout=10)
    want_dpi = str(identity.dpi)
    phys_dn, over_dn = _parse_wm(out)
    if phys_dn == want_dpi:
        if over_dn:
            device.shell("wm density reset", timeout=15)
            applied.append("density=reset")
    elif (over_dn or phys_dn) != want_dpi:
        device.shell(f"wm density {want_dpi}", timeout=15)
        applied.append(f"density={want_dpi}")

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


def _battery_for(seed: str) -> Tuple[int, int, int]:
    h = hashlib.sha256((seed + "|bat").encode()).hexdigest()
    level = 63 + (int(h[:2], 16) % 32)       # 63..94 %
    temp = 285 + (int(h[2:4], 16) % 50)      # 28.5..33.4 C
    volt = 3950 + (int(h[4:6], 16) % 300)    # 3950..4249 mV
    return level, temp, volt


def apply_battery(device, identity: fingerprint.DeviceIdentity,
                  log=print) -> List[str]:
    """Set realistic per-device battery telemetry (not 100% AC charging at 0C)."""
    code, out, _ = device.shell("dumpsys battery", timeout=10)
    if code != 0 or not out:
        return []
    ac_on = "AC powered: true" in out
    lvl_100 = bool(re.search(r"^\s*level:\s*100\b", out, re.M))
    temp_0 = bool(re.search(r"^\s*temperature:\s*0\b", out, re.M))
    if not (ac_on or lvl_100 or temp_0):
        return []
    level, temp, volt = _battery_for(identity.serial)
    cmd = (
        f"dumpsys battery set ac 0 && dumpsys battery set usb 0 "
        f"&& dumpsys battery set status 3 && dumpsys battery set level {level} "
        f"&& dumpsys battery set temp {temp} && dumpsys battery set voltage {volt}"
    )
    rc, _, _ = device.shell(cmd, timeout=15)
    if rc == 0:
        log(f"realism: battery {level}% {temp / 10:.1f}C")
        return [f"battery={level}%"]
    return []


def _boot_hw_for(identity: Optional[fingerprint.DeviceIdentity]) -> str:
    if not identity:
        return "qcom"
    mfr = (identity.soc_manufacturer or "").lower()
    if "qualcomm" in mfr:
        return "qcom"
    if "mediatek" in mfr:
        return identity.platform or "mtk"
    if "samsung" in mfr:
        return identity.platform or "exynos"
    if "google" in mfr:
        return identity.platform or "gs201"
    return identity.platform or "qcom"


def _oem_boot_props(identity: Optional[fingerprint.DeviceIdentity]) -> Dict[str, str]:
    if not identity:
        return {}
    out: Dict[str, str] = {}
    if identity.platform:
        out["ro.boot.hardware.platform"] = identity.platform
    board_id = identity.board or identity.device
    if board_id:
        out["ro.boot.board_id"] = board_id
    brand = (identity.brand or "").lower()
    if brand == "samsung":
        out["ro.build.version.oneui"] = "50100"
    elif brand in ("oppo", "oneplus", "realme"):
        out["ro.build.version.oplusrom"] = "V13.1.0"
    if "mediatek" in (identity.soc_manufacturer or "").lower():
        if identity.platform:
            out["ro.mediatek.platform"] = identity.platform
        if identity.chipname or identity.platform:
            out["ro.mediatek.hardware"] = identity.chipname or identity.platform
    return out


def apply_resetprop(container: Optional[str],
                    identity: Optional[fingerprint.DeviceIdentity] = None,
                    log=print) -> List[str]:
    """Scrub residual redroid/qemu boot props and align verified-boot props."""
    if not container:
        return []
    rp = _dexec(container, "command -v resetprop || ls /sbin/resetprop /system/bin/resetprop 2>/dev/null | head -1")
    bin_path = rp.stdout.decode("utf-8", "replace").strip()
    if rp.returncode != 0 or not bin_path:
        return []
    qbin = shlex.quote(bin_path)
    props_out = _dexec(
        container,
        "getprop | grep -oE '\\[(ro\\.boot\\.redroid[^]]*|ro\\.redroid[^]]*|ro\\.boot\\.qemu|ro\\.kernel\\.qemu)\\]' | tr -d '[]'",
    ).stdout.decode("utf-8", "replace")
    del_keys = [k.strip() for k in props_out.splitlines() if k.strip()]
    cmds = [f"{qbin} --delete {shlex.quote(k)}" for k in del_keys]

    boot_hw = _boot_hw_for(identity)
    cur_hw = _dexec(container, "getprop ro.boot.hardware").stdout.decode("utf-8", "replace").strip().lower()
    set_count = 0
    if any(t in cur_hw for t in ("redroid", "goldfish", "qemu", "vbox")):
        cmds.append(f"{qbin} ro.boot.hardware {shlex.quote(boot_hw)}")
        set_count += 1
    # Only reset ro.hardware post-boot so hwcomposer.redroid loads safely at init.
    booted = _dexec(container, "getprop sys.boot_completed").stdout.decode("utf-8", "replace").strip() == "1"
    cur_ro_hw = _dexec(container, "getprop ro.hardware").stdout.decode("utf-8", "replace").strip().lower()
    if booted and any(t in cur_ro_hw for t in ("redroid", "goldfish", "qemu", "vbox")):
        cmds.append(f"{qbin} ro.hardware {shlex.quote(boot_hw)}")
        set_count += 1

    boot_ok = {
        "ro.boot.verifiedbootstate": "green",
        "ro.boot.flash.locked": "1",
        "ro.boot.veritymode": "enforcing",
        "ro.boot.warranty_bit": "0",
    }
    boot_ok.update(_oem_boot_props(identity))
    if booted:
        boot_ok["ro.debuggable"] = "0"
        boot_ok["ro.adb.secure"] = "1"
        boot_ok["ro.build.selinux"] = "1"
    for bk, bv in boot_ok.items():
        cur_v = _dexec(container, f"getprop {bk}").stdout.decode("utf-8", "replace").strip()
        if cur_v != bv:
            cmds.append(f"{qbin} {bk} {shlex.quote(bv)}")
            set_count += 1

    if not cmds:
        return []
    if _dexec(container, " && ".join(cmds)).returncode == 0:
        total = len(del_keys) + set_count
        log(f"realism: scrubbed {len(del_keys)} redroid props, aligned {set_count} boot props")
        return [f"resetprop={total}"]
    return []


def install_boot_persist(container: Optional[str], identity: fingerprint.DeviceIdentity,
                         log=print) -> List[str]:
    """Install idempotent Magisk boot scripts so realism survives plain docker restarts."""
    if not container:
        return []
    has_adb = _dexec(container, "[ -d /data/adb/post-fs-data.d ] && [ -d /data/adb/service.d ]").returncode == 0
    if not has_adb:
        return []
    boot_hw = _boot_hw_for(identity)
    mac = _mac_for(identity)
    ip = lan_ip_for(identity)
    host = "android-" + hashlib.sha256((identity.android_id or identity.serial).encode()).hexdigest()[:16]
    level, temp, volt = _battery_for(identity.serial)
    cpu_range, freq_big, freq_little = cpu_topology_for(identity)
    _put(container, f"{REMOTE_DIR}/boot_hw", boot_hw + "\n")
    _put(container, f"{REMOTE_DIR}/wlan.env", f"MAC={mac}\nIP={ip}\nHOST={host}\n")
    _put(container, f"{REMOTE_DIR}/battery.env", f"LEVEL={level}\nTEMP={temp}\nVOLT={volt}\n")
    _put(container, f"{REMOTE_DIR}/cmdline", cmdline_for(identity))
    _put(container, f"{REMOTE_DIR}/cpu_range", cpu_range)
    _put(container, f"{REMOTE_DIR}/freq_big", freq_big)
    _put(container, f"{REMOTE_DIR}/freq_little", freq_little)

    # post-fs-data runs BEFORE early-boot (gpu_config.sh) and hwcomposer!
    # Keep ro.boot.redroid_* and ro.hardware intact here so GPU passthrough &
    # native resolution load cleanly, then scrub them in service.d after boot.
    post_fs = (
        "#!/system/bin/sh\n"
        f"D={REMOTE_DIR}\n"
        "[ -f \"$D/version\" ] && mount --bind \"$D/version\" /proc/version 2>/dev/null\n"
        "[ -f \"$D/cpuinfo\" ] && mount --bind \"$D/cpuinfo\" /proc/cpuinfo 2>/dev/null\n"
        "[ -f \"$D/meminfo\" ] && mount --bind \"$D/meminfo\" /proc/meminfo 2>/dev/null\n"
        "[ -f \"$D/cmdline\" ] && mount --bind \"$D/cmdline\" /proc/cmdline 2>/dev/null\n"
        "[ -f \"$D/cpu_range\" ] && mount --bind \"$D/cpu_range\" /sys/devices/system/cpu/possible 2>/dev/null\n"
        "[ -f \"$D/cpu_range\" ] && mount --bind \"$D/cpu_range\" /sys/devices/system/cpu/present 2>/dev/null\n"
        "if [ -f \"$D/freq_big\" ]; then\n"
        "  n=0; for p in /sys/devices/system/cpu/cpufreq/policy*/cpuinfo_max_freq; do\n"
        "    [ -e \"$p\" ] || continue\n"
        "    f=\"$D/freq_big\"; [ \"$n\" -ge 4 ] && f=\"$D/freq_little\"\n"
        "    mount --bind \"$f\" \"$p\" 2>/dev/null || true; n=$((n+1))\n"
        "  done\n"
        "fi\n"
        "mkdir -p \"$D/empty_dmi\" && chmod 0555 \"$D/empty_dmi\"\n"
        "[ -e /sys/devices/virtual/dmi/id/sys_vendor ] && mount --bind \"$D/empty_dmi\" /sys/devices/virtual/dmi/id 2>/dev/null\n"
        "[ -x \"$D/bin/app_process64_wrap\" ] && [ -x \"$D/librealism64.so\" ] && mount --bind \"$D/bin/app_process64_wrap\" /system/bin/app_process64 2>/dev/null || true\n"
        "[ -x \"$D/bin/app_process32_wrap\" ] && [ -x \"$D/librealism32.so\" ] && mount --bind \"$D/bin/app_process32_wrap\" /system/bin/app_process32 2>/dev/null || true\n"
        "chmod 666 /dev/dri/renderD* 2>/dev/null || true\n"
        "RP=$(ls /data/adb/magisk/resetprop /sbin/resetprop /system/bin/resetprop 2>/dev/null | head -1)\n"
        "if [ -n \"$RP\" ]; then\n"
        "  [ -f \"$D/boot_hw\" ] && \"$RP\" ro.boot.hardware \"$(cat \"$D/boot_hw\")\" 2>/dev/null\n"
        "  \"$RP\" ro.boot.verifiedbootstate green 2>/dev/null\n"
        "  \"$RP\" ro.boot.flash.locked 1 2>/dev/null\n"
        "  \"$RP\" ro.boot.veritymode enforcing 2>/dev/null\n"
        "  \"$RP\" ro.boot.warranty_bit 0 2>/dev/null\n"
        "fi\n"
    )
    service = (
        "#!/system/bin/sh\n"
        f"D={REMOTE_DIR}\n"
        "chmod 666 /dev/dri/renderD* 2>/dev/null || true\n"
        "if [ -f \"$D/wlan.env\" ]; then\n"
        "  . \"$D/wlan.env\"\n"
        "  if ! ip -o link show wlan0 >/dev/null 2>&1; then\n"
        "    ip link add wlan0 type dummy 2>/dev/null && ip link set wlan0 address \"$MAC\" 2>/dev/null && ip link set wlan0 up 2>/dev/null\n"
        "  fi\n"
        "  if ! ip -4 -o addr show wlan0 2>/dev/null | grep -q ' inet '; then\n"
        "    ip addr add \"$IP/24\" dev wlan0 2>/dev/null\n"
        "  fi\n"
        "  [ -n \"$HOST\" ] && setprop net.hostname \"$HOST\" 2>/dev/null\n"
        "fi\n"
        "(\n"
        "  n=0; while [ \"$n\" -lt 35 ] && [ \"$(getprop sys.boot_completed)\" != \"1\" ]; do sleep 1; n=$((n+1)); done\n"
        "  chmod 666 /dev/dri/renderD* 2>/dev/null || true\n"
        "  if [ -f \"$D/battery.env\" ]; then\n"
        "    . \"$D/battery.env\"\n"
        "    dumpsys battery set ac 0 2>/dev/null; dumpsys battery set usb 0 2>/dev/null\n"
        "    dumpsys battery set status 3 2>/dev/null; dumpsys battery set level \"$LEVEL\" 2>/dev/null\n"
        "    dumpsys battery set temp \"$TEMP\" 2>/dev/null; dumpsys battery set voltage \"$VOLT\" 2>/dev/null\n"
        "  fi\n"
        "  RP=\"\"; [ -x /data/adb/magisk/magisk ] && RP=\"/data/adb/magisk/magisk resetprop\"\n"
        "  [ -z \"$RP\" ] && RP=$(command -v resetprop || ls /sbin/resetprop /system/bin/resetprop 2>/dev/null | head -1)\n"
        "  if [ -n \"$RP\" ]; then\n"
        "    for k in $(getprop | grep -oE '\\[(ro\\.boot\\.redroid[^]]*|ro\\.redroid[^]]*|ro\\.boot\\.qemu|ro\\.kernel\\.qemu)\\]' | tr -d '[]'); do\n"
        "      $RP --delete \"$k\" 2>/dev/null\n"
        "    done\n"
        "    [ -f \"$D/boot_hw\" ] && $RP ro.hardware \"$(cat \"$D/boot_hw\")\" 2>/dev/null\n"
        "    $RP ro.debuggable 0 2>/dev/null\n"
        "    $RP ro.adb.secure 1 2>/dev/null\n"
        "    $RP ro.build.selinux 1 2>/dev/null\n"
        "  fi\n"
        "  chmod 0700 /sbin 2>/dev/null\n"
        "  mkdir -p \"$D/empty_xbin\" && chmod 0700 \"$D/empty_xbin\"\n"
        "  [ -e /system/xbin/su ] && mount --bind \"$D/empty_xbin\" /system/xbin 2>/dev/null\n"
        "  for w in 1 2 3; do pm path com.topjohnwu.magisk >/dev/null 2>&1 && pm uninstall com.topjohnwu.magisk >/dev/null 2>&1; sleep 2; done\n"
        ") &\n"
    )
    p1 = _dexec(container, "cat > /data/adb/post-fs-data.d/99-emu-realism.sh && chmod 755 /data/adb/post-fs-data.d/99-emu-realism.sh", post_fs.encode()).returncode == 0
    p2 = _dexec(container, "cat > /data/adb/service.d/99-emu-realism.sh && chmod 755 /data/adb/service.d/99-emu-realism.sh", service.encode()).returncode == 0
    if p1 and p2:
        return ["boot-persist"]
    return []


PLAY_ATTRIB_PKGS = (
    "com.instagram.android",
    "com.instagram.lite",
    "com.facebook.lite",
    "com.facebook.katana",
)


def fix_play_installers(container: Optional[str], log=print) -> List[str]:
    """Re-attribute sideloaded Meta/IG packages to com.android.vending without wiping data."""
    if not container:
        return []
    has_vending = _dexec(container, "pm path com.android.vending >/dev/null 2>&1").returncode == 0
    if not has_vending:
        return []
    fixed: List[str] = []
    for pkg in PLAY_ATTRIB_PKGS:
        info = _dexec(container, f"pm list packages -i {pkg} 2>/dev/null").stdout.decode("utf-8", "replace").strip()
        if f"package:{pkg}" not in info or "installer=com.android.vending" in info:
            continue
        script = f"""
set -e
P=$(pm path {pkg} 2>/dev/null | head -n1 | cut -d: -f2 | tr -d '\\r')
[ -n "$P" ] || exit 1
DIR=$(dirname "$P")
STAGE=/data/local/tmp/_reinst_{pkg.replace('.', '_')}
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp "$DIR"/*.apk "$STAGE"/
chmod 0755 "$STAGE" && chmod 0644 "$STAGE"/*.apk
TOT=0
for f in "$STAGE"/*.apk; do
  SZ=$(wc -c < "$f" | tr -d ' \\r\\n')
  TOT=$((TOT + SZ))
done
RUN_PM=""
if [ -x /sbin/su ]; then RUN_PM="/sbin/su 2000"
elif [ -x /data/adb/magisk/magisk ]; then RUN_PM="/data/adb/magisk/magisk su 2000"
fi
run_cmd() {{
  if [ -n "$RUN_PM" ]; then $RUN_PM -c "$1"; else sh -c "$1"; fi
}}
SID=$(run_cmd "pm install-create -r -g -i com.android.vending -S $TOT" | grep -oE '[0-9]+' | head -n1)
[ -n "$SID" ] || {{ rm -rf "$STAGE"; exit 1; }}
for f in "$STAGE"/*.apk; do
  BN=$(basename "$f")
  SZ=$(wc -c < "$f" | tr -d ' \\r\\n')
  run_cmd "pm install-write -S $SZ $SID $BN $f" >/dev/null || {{ rm -rf "$STAGE"; exit 1; }}
done
run_cmd "pm install-commit $SID" >/dev/null
rm -rf "$STAGE"
"""
        res = _dexec(container, "sh -s", stdin=script.encode("utf-8"))
        if res.returncode == 0:
            fixed.append(pkg)
            log(f"realism: attributed {pkg} -> installer=com.android.vending")
    return fixed


NATIVE_BIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "native", "bin")
_DEEP_ARTIFACTS = (
    ("app_process64_wrap", f"{REMOTE_DIR}/bin/app_process64_wrap", 0o755),
    ("app_process32_wrap", f"{REMOTE_DIR}/bin/app_process32_wrap", 0o755),
    ("librealism64.so", f"{REMOTE_DIR}/librealism64.so", 0o755),
    ("librealism32.so", f"{REMOTE_DIR}/librealism32.so", 0o755),
    ("realism.dex", f"{REMOTE_DIR}/realism.dex", 0o644),
)


def _gpu_vendor_renderer(identity: fingerprint.DeviceIdentity) -> Tuple[str, str]:
    gpu = (identity.gpu or "").strip()
    gl = gpu.lower()
    if "adreno" in gl:
        renderer = gpu if "(TM)" in gpu else gpu.replace("Adreno ", "Adreno (TM) ")
        return "Qualcomm", renderer
    if "xclipse" in gl:
        return "Samsung", gpu
    if "mali" in gl:
        return "ARM", gpu
    if "qualcomm" in (identity.soc_manufacturer or "").lower():
        return "Qualcomm", "Adreno (TM) 642L"
    return "ARM", gpu or "Mali-G68"


def realism_env_for(identity: fingerprint.DeviceIdentity) -> str:
    """Per-device environment consumed by libigrealism & IgRealismHooks inside apps."""
    gl_vendor, gl_renderer = _gpu_vendor_renderer(identity)
    boot_hw = _boot_hw_for(identity)
    soc = fingerprint._SOCS.get(identity.soc) or {}
    kernel_rel = soc.get("kernel") or "5.10.107-android13-8-00019-g0000000000-ab9967125"
    mac = _mac_for(identity)
    h = hashlib.sha256((identity.serial or "seed").encode()).hexdigest()
    bssid = f"dc:ef:09:{h[0:2]}:{h[2:4]}:{h[4:6]}"
    ssid = f"HomeNet-{h[6:10].upper()}"
    ip = lan_ip_for(identity)
    sim = identity.sim or {}
    mcc_mnc = str(sim.get("mcc_mnc") or "310260")
    carrier = str(sim.get("operator") or "T-Mobile")
    iccid = str(sim.get("iccid") or ("8901260" + str(int(h[:12], 16))[:12]))
    imsi = str(sim.get("imsi") or (mcc_mnc + str(int(h[12:24], 16))[:9]))
    phone = str(sim.get("phone") or ("+1202555" + str(int(h[24:28], 16) % 10000).zfill(4)))
    imei = str(sim.get("imei") or ("35824005" + str(int(h[28:35], 16))[:7]))
    iso = str(sim.get("iso") or "us").lower()
    bat_level, _, bat_volt = _battery_for(identity.serial)
    return (
        f"GL_VENDOR={gl_vendor}\n"
        f"GL_RENDERER={gl_renderer}\n"
        f"BOOT_HW={boot_hw}\n"
        f"BOARD={identity.board or boot_hw}\n"
        f"BRAND={identity.brand or 'generic'}\n"
        f"WIDTH={identity.width or 1080}\n"
        f"HEIGHT={identity.height or 2400}\n"
        f"BATTERY_LEVEL={bat_level}\n"
        f"BATTERY_VOLT={bat_volt}\n"
        f"KERNEL_REL={kernel_rel}\n"
        f"MAC={mac}\n"
        f"BSSID={bssid}\n"
        f"SSID={ssid}\n"
        f"IP={ip}\n"
        f"MCC_MNC={mcc_mnc}\n"
        f"CARRIER={carrier}\n"
        f"ICCID={iccid}\n"
        f"IMSI={imsi}\n"
        f"PHONE={phone}\n"
        f"IMEI={imei}\n"
        f"ISO={iso}\n"
    )


def apply_deep_hooks(container: Optional[str], identity: fingerprint.DeviceIdentity,
                     log=print) -> List[str]:
    """Install in-process preload + Java proxy realism hooks into /data/.realism."""
    if not container or not os.path.isdir(NATIVE_BIN_DIR):
        return []
    for src_name, _, _ in _DEEP_ARTIFACTS:
        if not os.path.isfile(os.path.join(NATIVE_BIN_DIR, src_name)):
            return []

    prep = (
        f"mkdir -p {REMOTE_DIR}/bin && chmod 0711 {REMOTE_DIR} {REMOTE_DIR}/bin && "
        f"([ -x {REMOTE_DIR}/bin/app_process64.orig ] || cp -f /system/bin/app_process64 {REMOTE_DIR}/bin/app_process64.orig) && "
        f"([ -x {REMOTE_DIR}/bin/app_process32.orig ] || cp -f /system/bin/app_process32 {REMOTE_DIR}/bin/app_process32.orig) && "
        f"chmod 0755 {REMOTE_DIR}/bin/*.orig && "
        "rm -f /data/adb/post-fs-data.d/98-ig-shim.sh && "
        "([ ! -x /sbin/magisk ] || /sbin/magisk --sqlite \"REPLACE INTO settings (key,value) VALUES('zygisk',0);\" 2>/dev/null || true)"
    )
    if _dexec(container, prep).returncode != 0:
        return []

    for src_name, remote_path, mode in _DEEP_ARTIFACTS:
        local_path = os.path.join(NATIVE_BIN_DIR, src_name)
        with open(local_path, "rb") as fh:
            data = fh.read()
        tmp_path = f"{remote_path}.tmp"
        p = _dexec(
            container,
            f"cat > {tmp_path} && chown 0:0 {tmp_path} && chmod {mode:04o} {tmp_path} && mv -f {tmp_path} {remote_path}",
            stdin=data,
        )
        if p.returncode != 0:
            return []

    _put(container, f"{REMOTE_DIR}/realism.env", realism_env_for(identity))
    _dexec(container, f"chown 0:0 {REMOTE_DIR}/realism.env && chmod 0644 {REMOTE_DIR}/realism.env")
    log(f"realism: deep hooks installed ({_gpu_vendor_renderer(identity)[1]})")
    return ["deep-hooks"]


def apply(device, identity: Optional[fingerprint.DeviceIdentity] = None,
          log=print) -> Dict[str, List[str]]:
    """Harden a live device to ``identity``. Never raises."""
    out: Dict[str, List[str]] = {}
    try:
        identity = identity or fingerprint.identity_for(device)
        if identity is None:
            return out
        container = _container(device)
        out["gpu_config"] = patch_gpu_config(container, log=log) if container else []
        out["proc"] = apply_proc(container, identity, log=log) if container else []
        out["wlan"] = apply_wlan(container, identity, log=log)
        out["display"] = apply_screen(device, identity, log=log)
        out["net"] = apply_net_identity(device, identity, log=log)
        out["battery"] = apply_battery(device, identity, log=log)
        out["resetprop"] = apply_resetprop(container, identity=identity, log=log)
        out["binaries"] = apply_hide_binaries(container, log=log) if container else []
        out["installer"] = fix_play_installers(container, log=log) if container else []
        out["deep_hooks"] = apply_deep_hooks(container, identity, log=log) if container else []
        out["persist"] = install_boot_persist(container, identity, log=log)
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

    mem_line = sh("head -1 /proc/meminfo")
    checks["meminfo"] = mem_line
    mm = re.search(r"MemTotal:\s+(\d+)\s+kB", mem_line)
    if mm and int(mm.group(1)) > 14_000_000:
        faults.append(f"/proc/meminfo reports host RAM ({int(mm.group(1)) // 1048576} GB)")

    bat = sh("dumpsys battery 2>/dev/null")
    checks["battery"] = ", ".join(l.strip() for l in bat.splitlines() if any(k in l for k in ("AC powered", "level:", "temperature:")))
    if "AC powered: true" in bat and re.search(r"^\s*level:\s*100\b", bat, re.M):
        faults.append("battery stuck at 100% AC charging (emulator default)")

    cmdline = sh("cat /proc/cmdline 2>/dev/null")
    checks["cmdline"] = cmdline[:140]
    if cmdline and any(t in cmdline.lower() for t in ("vmlinuz", "boot_image", "crashkernel", "root=uuid", "redroid", "qemu")):
        faults.append("/proc/cmdline exposes host/emulator boot args")

    dmi_vendor = sh("cat /sys/class/dmi/id/sys_vendor 2>/dev/null")
    checks["dmi"] = dmi_vendor or "hidden"
    if dmi_vendor and any(t in dmi_vendor.lower() for t in ("dell", "lenovo", "hp", "asus", "acer", "qemu", "vmware", "virtualbox", "innotek", "bochs")):
        faults.append(f"desktop SMBIOS DMI vendor exposed: {dmi_vendor}")

    su_vis = sh("su 10000 -c 'test -e /system/xbin/su || test -e /sbin/magisk && echo exposed || true' 2>/dev/null")
    checks["su_app_visible"] = "exposed" if "exposed" in su_vis else "hidden"
    if "exposed" in su_vis:
        faults.append("/system/xbin/su or /sbin/magisk readable by unprivileged app UIDs")

    freq_line = sh("cat /sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq 2>/dev/null")
    checks["cpufreq_max"] = freq_line or "none"
    if freq_line.isdigit() and int(freq_line) > 3_500_000:
        faults.append(f"desktop cpufreq max exposed: {int(freq_line) / 1e6:.2f} GHz")

    magisk_pkg = sh("pm list packages com.topjohnwu.magisk 2>/dev/null")
    checks["magisk_apk"] = "installed" if "com.topjohnwu.magisk" in magisk_pkg else "hidden"
    if "com.topjohnwu.magisk" in magisk_pkg:
        faults.append("com.topjohnwu.magisk package visible to apps")

    if container:
        dh = _dexec(
            container,
            f"test -x {REMOTE_DIR}/librealism64.so -a -f {REMOTE_DIR}/realism.dex -a -x {REMOTE_DIR}/bin/app_process64_wrap && echo active || echo absent",
        ).stdout.decode("utf-8", "replace").strip()
        checks["deep_hooks"] = dh or "absent"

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
