"""emu.rotate — give a Redroid emulator a brand-new device identity (per signup try).

Re-images the container onto a new ``fingerprint`` seed (data volume kept, so the
IG apk and the Arabic pack survive), then re-arms
everything the reboot wipes: adb root, a fresh ANDROID_ID, ar-SA.
IG itself is cleared so it forgets the old device ids.
"""
from __future__ import annotations

import secrets
import time
from typing import Callable, Dict

from emu import fingerprint
from emu.adb import Device, EmuError

IG_PKG = "com.instagram.android"


def _restart_ui(dev: Device, log: Callable[[str], None]) -> None:
    """Soft-restart the framework (~25-40 s) so a new persist.sys.locale takes effect."""
    log("locale changed — restarting the framework")
    dev.shell("stop; sleep 2; start", timeout=30)
    end = time.time() + 120
    time.sleep(8)
    while time.time() < end:
        try:
            if dev.connect() and dev._booted() and dev.shell("service check activity", timeout=8)[1].find("found") >= 0 \
                    and "not found" not in dev.shell("service check activity", timeout=8)[1]:
                break
        except Exception:
            pass
        time.sleep(2)
    dev.ensure_root()


def rotate(serial: str, seed: str = "", log: Callable[[str], None] = print,
           locale: str = "ar-SA", clear_ig: bool = True) -> Dict[str, str]:
    seed = seed or f"ig-{int(time.time())}-{secrets.token_hex(3)}"
    t0 = time.time()
    info = fingerprint.adopt(serial, seed=seed, log=log)
    ident = fingerprint.for_seed(seed)
    dev = Device(serial)
    name = info["name"]
    deadline = time.time() + 150
    while time.time() < deadline:
        if dev.connect() and dev._booted():
            break
        time.sleep(2)
    else:
        raise EmuError(f"{serial} did not boot after re-image")
    dev.ensure_root()
    try:
        from emu.proxy_hold import ensure_clean_unless_held
        ensure_clean_unless_held(serial)
    except Exception:  # noqa: BLE001
        pass
    fingerprint.apply_runtime(dev, ident, only_if_unset=False, log=log)
    # The Play-services advertising id lives in /data and survives the container re-image, so
    # it would link every try to the same "device". Drop it; GMS regenerates a new one.
    dev.shell("rm -f /data/data/com.google.android.gms/shared_prefs/adid_settings.xml "
              "/data/data/com.google.android.gms/shared_prefs/adid_settings.xml.bak; "
              "am force-stop com.google.android.gms", timeout=15)
    lang, _, country = locale.partition("-")
    prev = dev.shell("getprop persist.sys.locale", timeout=10)[1].strip()
    dev.shell(f"setprop persist.sys.locale {locale}; setprop persist.sys.language {lang}; "
              f"setprop persist.sys.country {country}", timeout=10)
    if prev and prev.partition("-")[0] != lang:
        _restart_ui(dev, log)                  # the UI locale only changes on a zygote restart
    if clear_ig:
        dev.shell(f"am force-stop {IG_PKG}; pm clear {IG_PKG}", timeout=30)
    log(f"rotate: {ident.brand} {ident.model} android_id={ident.android_id} in {time.time() - t0:.0f}s")
    return {"seed": seed, "model": ident.model, "brand": ident.brand,
            "android_id": ident.android_id, "container": name}
