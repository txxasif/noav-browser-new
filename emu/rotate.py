"""emu.rotate — give a Redroid emulator a brand-new device identity (per signup try).

Re-images the container onto a new ``fingerprint`` seed (data volume kept, so the
IG apk, the WARP app + its consent and the Arabic pack survive), then re-arms
everything the reboot wipes: adb root, ``/dev/tun``, a fresh ANDROID_ID, ar-SA.
IG itself is cleared so it forgets the old device ids.
"""
from __future__ import annotations

import secrets
import time
from typing import Callable, Dict

from emu import fingerprint
from emu.adb import Device, EmuError
from emu.warp import arm_tun

IG_PKG = "com.instagram.android"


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
    arm_tun(name)
    dev.ensure_root()
    fingerprint.apply_runtime(dev, ident, only_if_unset=False, log=log)
    # The Play-services advertising id lives in /data and survives the container re-image, so
    # it would link every try to the same "device". Drop it; GMS regenerates a new one.
    dev.shell("rm -f /data/data/com.google.android.gms/shared_prefs/adid_settings.xml "
              "/data/data/com.google.android.gms/shared_prefs/adid_settings.xml.bak; "
              "am force-stop com.google.android.gms", timeout=15)
    lang, _, country = locale.partition("-")
    dev.shell(f"setprop persist.sys.locale {locale}; setprop persist.sys.language {lang}; "
              f"setprop persist.sys.country {country}", timeout=10)
    if clear_ig:
        dev.shell(f"am force-stop {IG_PKG}; pm clear {IG_PKG}", timeout=30)
    log(f"rotate: {ident.brand} {ident.model} android_id={ident.android_id} in {time.time() - t0:.0f}s")
    return {"seed": seed, "model": ident.model, "brand": ident.brand,
            "android_id": ident.android_id, "container": name}
