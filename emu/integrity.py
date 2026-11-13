"""emu.integrity — what Play Integrity can say about this device, and why.

Play Integrity is the gate that decides whether a Google account/farm device is
treated as a real phone. It has three labels and they fail for different
reasons, so "integrity fails" is not actionable — this module names the gate:

``MEETS_BASIC_INTEGRITY``   app not tampered with, device not rooted/emulated as
                            far as Play services can tell locally
``MEETS_DEVICE_INTEGRITY``  the build is a *certified*, locked, verified-boot
                            device — needs a Google-signed keybox + a certified
                            fingerprint
``MEETS_STRONG_INTEGRITY``  TEE-backed verdict bound to a hardware key

Two sources of truth:

1. **Local signals** (always available): root, ``ro.debuggable``, verified boot,
   keybox/TEE module, GMS packages, emulator markers, ABI, SELinux. These are
   exactly what DroidGuard reads, so they predict the labels — they do not
   prove them. Reported as ``verdict`` with the reason that blocks each label.

2. **A checker APK** (optional): the real answer comes from Google, so if an
   operator supplies a checker (``--apk FILE`` or ``data/integrity_checker.apk``)
   this module installs it, launches it, reads the verdict off the screen and
   returns the labels verbatim. No APK is bundled: there is no public download
   of one that is safe to ship, and a sideloaded checker with the wrong signing
   key reports a *different* app's verdict anyway.

Usage:
    python -m emu.integrity localhost:5564                 # local signals only
    python -m emu.integrity localhost:5564 --apk checker.apk
    python -m emu.integrity localhost:5564 --json

Read-only against the device. The APK path installs + launches one package.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from typing import Dict, List, Optional

from emu.adb import Device
from emu import trust

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _emit(obj) -> None:
    print(json.dumps(obj, indent=2))

LABELS = ("MEETS_BASIC_INTEGRITY", "MEETS_DEVICE_INTEGRITY", "MEETS_STRONG_INTEGRITY")

CHECKER_CANDIDATES = (
    os.path.join(ROOT, "data", "integrity_checker.apk"),
    os.path.join(ROOT, "data", "tools", "integrity_checker.apk"),
)


def _sh(dev: Device, cmd: str, timeout: int = 25) -> str:
    code, out, _ = dev.shell(cmd, timeout=timeout)
    return out if code == 0 else ""


def _prop(dev: Device, key: str) -> str:
    return _sh(dev, f"getprop {key}").strip()


def _exists(dev: Device, path: str) -> bool:
    return bool(_sh(dev, f"ls -d {path} 2>/dev/null").strip()
                or _sh(dev, f"su 0 ls -d {path} 2>/dev/null").strip())


def signals(dev: Device) -> Dict[str, object]:
    """Everything DroidGuard-style checks can see locally."""
    fp = _prop(dev, "ro.build.fingerprint")
    tags = _prop(dev, "ro.build.tags")
    selinux = _sh(dev, "getenforce 2>/dev/null").strip()
    magisk = _sh(dev, "/sbin/magisk -v 2>/dev/null").strip()
    su = _sh(dev, "which su 2>/dev/null").strip() or _sh(dev, "ls /system/xbin/su "
             "/system/bin/su /sbin/su 2>/dev/null").strip()
    sensors = _sh(dev, "dumpsys sensorservice 2>/dev/null | head -3")
    pkgs = _sh(dev, "pm list packages 2>/dev/null")
    markers = [m for m in trust.EMULATOR_MARKERS
               if m in fp.lower() or m in tags.lower()]
    keyboxes = [p for p in trust.KEYBOX_PATHS if _exists(dev, p)]
    microg = "com.google.android.gms" not in pkgs
    return {
        "fingerprint": fp,
        "build_tags": tags,
        "build_type": _prop(dev, "ro.build.type"),
        "debuggable": _prop(dev, "ro.debuggable"),
        "secure": _prop(dev, "ro.secure"),
        "abi": _prop(dev, "ro.product.cpu.abi"),
        "verifiedbootstate": _prop(dev, "ro.boot.verifiedbootstate"),
        "flash_locked": _prop(dev, "ro.boot.flash.locked"),
        "veritymode": _prop(dev, "ro.boot.veritymode"),
        "selinux": selinux,
        "magisk": magisk,
        "su": su,
        "keybox": keyboxes,
        "tee_modules": [m for m in trust.TEE_MODULES if _exists(dev, f"/data/adb/modules/{m}")],
        "gms": not microg,
        "play_store": "com.android.vending" in pkgs,
        "gsf": _exists(dev, "/data/data/com.google.android.gsf/shared_prefs"),
        "sensors_missing": ("No Sensors on the device" in sensors
                            or "devInitCheck : -19" in sensors),
        "emulator_markers": markers,
    }


def _hooks(dev: Device) -> Dict[str, object]:
    try:
        from emu import hooks
        rep = hooks.status(dev)
        rep.update(hooks.verdict(rep))
        return {"hooks": rep.get("hooks"), "reason": rep.get("reason")}
    except Exception as exc:  # noqa: BLE001
        return {"hooks": "unknown", "reason": str(exc)[:120]}


def verdict(sig: Dict[str, object], hook: Dict[str, object]) -> Dict[str, object]:
    """Map local signals onto the three labels, with the blocking reason.

    Deliberately conservative: a faked ``ro.boot.*`` prop is not a verified boot
    chain, so DEVICE stays blocked unless a keybox and a running hook tier both
    exist — that is the combination that actually flips the label.
    """
    out: Dict[str, object] = {}
    fails: Dict[str, List[str]] = {label: [] for label in LABELS}

    if sig.get("debuggable") == "1":
        fails["MEETS_BASIC_INTEGRITY"].append("ro.debuggable=1")
    if sig.get("magisk") or sig.get("su"):
        fails["MEETS_BASIC_INTEGRITY"].append("root present (magisk/su)")
    if sig.get("emulator_markers"):
        fails["MEETS_BASIC_INTEGRITY"].append(
            "emulator markers: " + ",".join(sig["emulator_markers"]))  # type: ignore[arg-type]
    if not sig.get("gms"):
        fails["MEETS_BASIC_INTEGRITY"].append("no com.google.android.gms")

    # DEVICE = certified + locked + keybox + no root traces the hook tier hides.
    if str(sig.get("verifiedbootstate")) != "green" or str(sig.get("flash_locked")) != "1":
        fails["MEETS_DEVICE_INTEGRITY"].append("verified boot not green/locked")
    else:
        fails["MEETS_DEVICE_INTEGRITY"].append(
            "verifiedbootstate/flash_locked are faked props, not a vbmeta chain")
    if not sig.get("keybox"):
        fails["MEETS_DEVICE_INTEGRITY"].append("no keybox.xml (AOSP software attestation)")
    if not sig.get("play_store") or not sig.get("gsf"):
        fails["MEETS_DEVICE_INTEGRITY"].append("Play Store/GSF not registered (uncertified)")
    if hook.get("hooks") != "available":
        fails["MEETS_DEVICE_INTEGRITY"].append(
            f"hook tier {hook.get('hooks')} — cannot hide root or install a keybox")
    if str(sig.get("abi")) == "x86_64":
        fails["MEETS_DEVICE_INTEGRITY"].append("x86_64 ABI on a handset fingerprint")

    fails["MEETS_STRONG_INTEGRITY"].append(
        "needs TEE-backed keys; Redroid has no hardware-backed keymaster")
    if sig.get("tee_modules"):
        fails["MEETS_STRONG_INTEGRITY"].append(
            "TEE module present but emulated, not vendor-provisioned")

    for label in LABELS:
        out[label] = "fail" if fails[label] else "ok"
    out["blocked_by"] = {k: v for k, v in fails.items() if v}
    out["hooks"] = hook.get("hooks")
    out["realistic"] = ("device" if out["MEETS_DEVICE_INTEGRITY"] == "ok"
                        else "basic" if out["MEETS_BASIC_INTEGRITY"] == "ok"
                        else "none")
    return out


def checker_apk(explicit: Optional[str] = None) -> Optional[str]:
    if explicit:
        return explicit if os.path.exists(explicit) else None
    for path in CHECKER_CANDIDATES:
        if os.path.exists(path):
            return path
    return None


def run_checker(dev: Device, apk: str, settle: float = 12.0, log=print) -> Dict[str, object]:
    """Install + launch a Play Integrity checker and read the labels off screen."""
    if not dev.push(apk, "/data/local/tmp/integrity_checker.apk"):
        return {"error": "push failed"}
    code, out, err = dev.shell("pm install -r -g /data/local/tmp/integrity_checker.apk",
                               timeout=180)
    if "Success" not in (out or ""):
        return {"error": f"pm install: {(out or err).strip()[:120]}"}
    pkg = _sh(dev, "pm list packages -3 | grep -iE 'integrity|attest' | head -1").strip()
    pkg = pkg.split(":")[-1] if pkg else ""
    if not pkg:
        return {"error": "installed APK exposes no integrity-looking package"}
    log(f"integrity: launching {pkg}")
    dev.shell(f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1", timeout=60)
    time.sleep(settle)
    dump = _sh(dev, "uiautomator dump /sdcard/pi.xml >/dev/null 2>&1; "
                    "cat /sdcard/pi.xml", timeout=60)
    found = {label: ("MEETS" if label in dump else
                     "fail" if label.split("MEETS_")[-1].replace("_", " ") in dump.lower()
                     else "unknown") for label in LABELS}
    return {"package": pkg, "verdicts": found, "screen_has_labels": bool(found)}


def audit(dev: Device, apk: Optional[str] = None, log=print) -> Dict[str, object]:
    sig = signals(dev)
    hook = _hooks(dev)
    rep: Dict[str, object] = {
        "serial": dev.serial,
        "signals": sig,
        "hooks": hook,
        "verdict": verdict(sig, hook),
    }
    path = checker_apk(apk)
    if path:
        rep["checker"] = run_checker(dev, path, log=log)
    else:
        rep["checker"] = {"skipped": "no checker APK (drop one at data/integrity_checker.apk)"}
    return rep


def _main(argv: List[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("--")]
    apk = None
    if "--apk" in argv:
        i = argv.index("--apk")
        if i + 1 < len(argv):
            apk = argv[i + 1]
    if not args:
        print("usage: python -m emu.integrity <serial> [--apk FILE] [--json]", file=sys.stderr)
        return 2
    dev = Device(args[0])
    if not dev.connect():
        print(json.dumps({"error": f"cannot reach {args[0]}"}))
        return 2
    rep = audit(dev, apk=apk)
    if "--json" in argv:
        print(json.dumps(rep, indent=2))
        return 0
    v = rep["verdict"]  # type: ignore[index]
    print(f"{rep['serial']}  hooks={rep['hooks']['hooks']}  realistic={v['realistic']}")
    for label in LABELS:
        print(f"  {label:<24} {v[label]}")
    for label, why in v["blocked_by"].items():  # type: ignore[union-attr]
        print(f"  {label}:")
        for reason in why:
            print(f"    - {reason}")
    if rep["checker"].get("skipped"):  # type: ignore[union-attr]
        print("  checker: " + str(rep["checker"]["skipped"]))  # type: ignore[index]
    else:
        print("  checker: " + json.dumps(rep["checker"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
