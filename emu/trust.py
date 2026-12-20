"""emu.trust — device-trust audit: how much of the layer IG reads is *real*?

Companion to `emu.fingerprint` (identity props). This answers the next question:
given a live device, which trust signals does Instagram actually see, and which
of them are missing or self-reporting?

Evidence for the checks (APK `com.instagram.android` 453.0.0.55.79, 2026-10-28):
  * telemetry it uploads — `MobileDeviceIsEmulator`, `MobileDeviceJailBroken`,
    `MobileGsfId`, `MobileDeviceCanSendText`, `MobileDeviceRadioType`,
    `MobileDeviceVPN`, `MobileDeviceProxySet`, `MobileIpAddresses`
  * attestation — `com.instagram.security.attestation.keystore`,
    `attestation/create_android_keystore/`,
    `FOA_KEYSTORE_ATTESTATION_PLAY_INTEGRITY_ATTESTATION`,
    `PlayIntegrity`, `getZcaPlayIntegrityLastAttestedErrorCodes`

Usage:
    python -m emu.trust localhost:5565
    python -m emu.trust localhost:5565 --json

Read-only: props, package list and one `dumpsys sensorservice`. No writes, no
`pm clear`, safe to run against a live farm slot.
"""
from __future__ import annotations

import json
import re
import sys
from typing import Dict, List, Optional

from .adb import Device

EMULATOR_MARKERS = (
    "redroid", "generic", "goldfish", "sdk_gphone", "google_sdk",
    "test-keys", "userdebug", "vbox", "genymotion", "emulator",
)

GMS_PKGS = ("com.google.android.gms", "com.android.vending", "com.google.android.gsf")
KEYBOX_PATHS = (
    "/data/adb/teesim/keybox.xml",
    "/data/adb/tricky_store/keybox.xml",
    "/data/misc/keystore/omk/keybox.xml",
)
TEE_MODULES = ("teesim", "tricky_store", "oh_my_keymint")


def _sh(dev: Device, cmd: str, timeout: int = 20) -> str:
    code, out, err = dev.shell(cmd, timeout=timeout)
    return (out or "") if code == 0 else ""


def _prop(dev: Device, name: str) -> str:
    return _sh(dev, f"getprop {name}").strip()


def _exists(dev: Device, path: str) -> bool:
    # /data/adb and /data/data are root-only; prefer docker exec when local so
    # unrooted adbd does not trigger Magisk shell-uid su rejections.
    if _sh(dev, f"ls -d {path} 2>/dev/null").strip():
        return True
    try:
        from emu import hooks as _hooks
        res = _hooks._docker_root(dev, f"ls -d {path} 2>/dev/null", timeout=15)
        if res is not None:
            return res[0] == 0 and bool(res[1].strip())
    except Exception:  # noqa: BLE001
        pass
    return bool(_sh(dev, f"su 0 ls -d {path} 2>/dev/null").strip())


def audit(serial: str, adb_bin: Optional[str] = None) -> Dict[str, object]:
    dev = Device(serial, adb_bin=adb_bin)
    dev.connect()

    pkgs = _sh(dev, "pm list packages")
    present = {p: (f"package:{p}" in pkgs) for p in GMS_PKGS}

    fingerprint = _prop(dev, "ro.build.fingerprint")
    low_fp = fingerprint.lower()
    markers = sorted({m for m in EMULATOR_MARKERS if m in low_fp})

    sensors_txt = _sh(dev, "dumpsys sensorservice 2>/dev/null", timeout=30)
    no_sensors = ("no sensors on the device" in sensors_txt.lower()) or (not sensors_txt.strip())

    tee_modules: List[str] = []
    for mod in TEE_MODULES:
        if _exists(dev, f"/data/adb/modules/{mod}"):
            tee_modules.append(mod)
    keyboxes = [p for p in KEYBOX_PATHS if _exists(dev, p)]

    # Licensing: Play Integrity omits MEETS_BASIC/STRONG labels on Android 13+
    # unless the app was installed/updated by Google Play (appLicensingVerdict).
    ig_line = _sh(dev, "pm list packages -i com.instagram.android").strip()
    ig_installer = ""
    if "installer=" in ig_line:
        ig_installer = ig_line.split("installer=")[-1].strip()
    automation_pkgs = [
        p for p in ("com.github.uiautomator", "com.github.uiautomator.test",
                    "io.appium.uiautomator2.server", "com.github.uiautomator2")
        if f"package:{p}" in pkgs
    ]

    report: Dict[str, object] = {
        "serial": serial,
        "build": {
            "fingerprint": fingerprint,
            "tags": _prop(dev, "ro.build.tags"),
            "type": _prop(dev, "ro.build.type"),
            "model": _prop(dev, "ro.product.model"),
            "security_patch": _prop(dev, "ro.build.version.security_patch"),
            "emulator_markers": markers,
        },
        "boot": {
            "verifiedbootstate": _prop(dev, "ro.boot.verifiedbootstate"),
            "flash_locked": _prop(dev, "ro.boot.flash.locked"),
            "veritymode": _prop(dev, "ro.boot.veritymode"),
            "debuggable": _prop(dev, "ro.debuggable"),
        },
        "gms": present,
        "gsf_id": _exists(dev, "/data/data/com.google.android.gsf/shared_prefs"),
        "hardware_keystore": _prop(dev, "ro.hardware.keystore"),
        "tee_modules": tee_modules,
        "keybox": keyboxes,
        "sensors": {
            "missing": no_sensors,
            "count": len(re.findall(r"^\s*\d+\)", sensors_txt, re.M)),
        },
        "telephony": {
            "baseband": _prop(dev, "gsm.version.baseband"),
            "default_network": _prop(dev, "ro.telephony.default_network"),
        },
        "licensing": {
            "ig_installer": ig_installer or "null (sideloaded)",
            "play_licensed": ig_installer == "com.android.vending",
        },
        "automation_pkgs": automation_pkgs,
    }

    # --- verdicts ------------------------------------------------------
    v: Dict[str, str] = {}
    v["identity"] = ("FAIL emulator markers: " + ",".join(markers)) if markers else "ok"
    if report["boot"]["verifiedbootstate"] != "green" or report["boot"]["flash_locked"] != "1":
        v["boot_state"] = "FAIL verifiedbootstate/flash_locked not green/1"
    else:
        v["boot_state"] = "ok"
    v["debuggable"] = "WARN ro.debuggable=1 (root tell)" if report["boot"]["debuggable"] == "1" else "ok"
    v["gms"] = "ok" if all(present.values()) else "FAIL missing: " + ",".join(p for p, ok in present.items() if not ok)
    v["gsf_id"] = "ok" if report["gsf_id"] else "WARN no GSF prefs (null MobileGsfId)"
    if keyboxes:
        v["keystore"] = "ok (keybox present; revocation status unverified)"
    elif tee_modules:
        v["keystore"] = ("WARN " + ",".join(tee_modules)
                         + " installed but no keybox -> AOSP software root")
    elif not report["hardware_keystore"]:
        v["keystore"] = "FAIL no hardware keystore (software keymaster)"
    else:
        v["keystore"] = "ok (hardware keystore, no TEE module)"
    v["sensors"] = "FAIL no sensors" if no_sensors else f"ok ({report['sensors']['count']} listed)"
    v["telephony"] = "WARN no radio props" if not report["telephony"]["baseband"] else "partial"
    if report["licensing"]["play_licensed"]:
        v["licensing"] = "ok (installed by com.android.vending)"
    else:
        v["licensing"] = ("FAIL IG installer=" + report["licensing"]["ig_installer"]
                          + " -> BASIC/STRONG labels omitted on A13+")
    v["automation"] = ("WARN automation pkgs: " + ",".join(automation_pkgs)) if automation_pkgs else "ok"

    # Hook tier: everything past props (LSPosed SIM hooks, keybox/TEE modules,
    # root hiding) runs on the Magisk module lifecycle. A bootless redroid
    # patch can have working root and a dead lifecycle, so this is a verdict of
    # its own — see `python -m emu.hooks probe <serial>` for the reboot test.
    try:
        from emu import hooks as _hooks
        hook_rep = _hooks.status(dev)
        hook_rep.update(_hooks.verdict(hook_rep))
        report["hooks"] = hook_rep
        if hook_rep.get("hooks") == "available":
            v["hooks"] = "ok (module lifecycle runs)"
        else:
            v["hooks"] = (f"FAIL {hook_rep.get('hooks')}: {hook_rep.get('reason')}"
                          " -> LSPosed/keybox/TEE modules cannot run")
    except Exception as exc:  # noqa: BLE001
        v["hooks"] = f"unknown ({str(exc)[:60]})"
    # Play Integrity is decided by these signals — not by props. Basic is
    # blocked by root/debuggable, DEVICE additionally by the dead hook tier.
    if v.get("hooks", "").startswith("FAIL") and v["debuggable"].startswith("WARN"):
        v["play_integrity"] = ("FAIL BASIC+DEVICE (root visible, no way to hide it "
                               "and no keybox -> run `python -m emu.integrity` for the breakdown)")
    else:
        v["play_integrity"] = "unknown (run `python -m emu.integrity` for the breakdown)"

    report["verdict"] = v
    report["blockers"] = [k for k, s in v.items() if s.startswith("FAIL")]
    return report


def _main(argv: List[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("--")]
    if not args:
        print("usage: python -m emu.trust <serial> [--json]", file=sys.stderr)
        return 2
    rep = audit(args[0])
    if "--json" in argv:
        print(json.dumps(rep, indent=2))
        return 0
    b = rep["build"]
    print(f"{rep['serial']}  {b['model']}  {b['fingerprint'][:70]}")
    for k, s in rep["verdict"].items():
        print(f"  {k:<12} {s}")
    print("  blockers: " + (", ".join(rep["blockers"]) or "none"))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
