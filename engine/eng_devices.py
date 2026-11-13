"""eng_devices — one registry, everything derived from it.

The bug class this kills: a context assembled from pieces that disagree — mobile
viewport + desktop hints, Android UA + desktop WebGL, "Linux armv8l" platform with
`sec-ch-ua-arch: "x86"`. Each channel (Meta Creator, OTP v2, Via) used to pick its own
mix of UA / viewport / hints / JS overrides and they drifted apart.

Rule: pick a device here, and UA, viewport, DPR, touch, client hints, navigator, screen
and GPU all come from the same record.

    from engine.eng_devices import for_seed, DEVICES
    ident = for_seed("fb_slot_3", kind="mobile", device="pixel7")
"""
from __future__ import annotations

import hashlib

# ---------------------------------------------------------------- mobile phones
# Each record is a real UA/viewport/GPU triple. Chrome major is injected at build time
# from the bundled binary — never hardcode a version the engine isn't running.
_MOBILE = {
    "pixel7": {
        "model": "Pixel 7", "android": "14", "viewport": (412, 915), "dpr": 2.625,
        "gpu_vendor": "Google Inc. (ARM)", "gpu_renderer": "ANGLE (ARM, Mali-G710 MC10, OpenGL ES 3.2)",
        "cores": 8, "mem": 8, "max_touch": 5, "brand": "google",
    },
    "s23ultra": {
        "model": "SM-S918B", "android": "14", "viewport": (412, 915), "dpr": 3.0,
        "gpu_vendor": "Qualcomm", "gpu_renderer": "Adreno (TM) 740",
        "cores": 8, "mem": 8, "max_touch": 5, "brand": "samsung",
    },
    "a54": {
        "model": "SM-A546B", "android": "13", "viewport": (384, 854), "dpr": 2.625,
        "gpu_vendor": "ARM", "gpu_renderer": "Mali-G68 MP5",
        "cores": 8, "mem": 6, "max_touch": 5, "brand": "samsung",
    },
    "redmi12": {
        "model": "23021RAAEG", "android": "13", "viewport": (393, 873), "dpr": 2.75,
        "gpu_vendor": "Qualcomm", "gpu_renderer": "Adreno (TM) 610",
        "cores": 8, "mem": 4, "max_touch": 5, "brand": "Redmi",
    },
    "pixel8": {
        "model": "Pixel 8", "android": "14", "viewport": (412, 915), "dpr": 2.625,
        "gpu_vendor": "Google Inc. (ARM)", "gpu_renderer": "ANGLE (ARM, Mali-G715, OpenGL ES 3.2)",
        "cores": 9, "mem": 8, "max_touch": 5, "brand": "google",
    },
    "pixel6a": {
        "model": "Pixel 6a", "android": "14", "viewport": (412, 892), "dpr": 2.625,
        "gpu_vendor": "Google Inc. (ARM)", "gpu_renderer": "ANGLE (ARM, Mali-G78, OpenGL ES 3.2)",
        "cores": 8, "mem": 6, "max_touch": 5, "brand": "google",
    },
    "s22": {
        "model": "SM-S901B", "android": "13", "viewport": (360, 780), "dpr": 3.0,
        "gpu_vendor": "Qualcomm", "gpu_renderer": "Adreno (TM) 730",
        "cores": 8, "mem": 8, "max_touch": 5, "brand": "samsung",
    },
    "a34": {
        "model": "SM-A346B", "android": "14", "viewport": (385, 854), "dpr": 2.625,
        "gpu_vendor": "ARM", "gpu_renderer": "Mali-G68 MP5",
        "cores": 8, "mem": 6, "max_touch": 5, "brand": "samsung",
    },
    "a14": {
        "model": "SM-A145R", "android": "13", "viewport": (360, 800), "dpr": 2.0,
        "gpu_vendor": "ARM", "gpu_renderer": "Mali-G52 MC2",
        "cores": 8, "mem": 4, "max_touch": 5, "brand": "samsung",
    },
    "note12": {
        "model": "22111317PG", "android": "13", "viewport": (393, 873), "dpr": 2.75,
        "gpu_vendor": "Qualcomm", "gpu_renderer": "Adreno (TM) 685",
        "cores": 8, "mem": 6, "max_touch": 5, "brand": "Redmi",
    },
    "pocox5": {
        "model": "22111317PI", "android": "13", "viewport": (393, 873), "dpr": 2.75,
        "gpu_vendor": "Qualcomm", "gpu_renderer": "Adreno (TM) 619",
        "cores": 8, "mem": 6, "max_touch": 5, "brand": "POCO",
    },
    "g84": {
        "model": "moto g84 5G", "android": "14", "viewport": (393, 873), "dpr": 2.625,
        "gpu_vendor": "Qualcomm", "gpu_renderer": "Adreno (TM) 619",
        "cores": 8, "mem": 8, "max_touch": 5, "brand": "motorola",
    },
    "nordce3": {
        "model": "CPH2569", "android": "14", "viewport": (412, 919), "dpr": 2.4,
        "gpu_vendor": "Qualcomm", "gpu_renderer": "Adreno (TM) 642L",
        "cores": 8, "mem": 8, "max_touch": 5, "brand": "OnePlus",
    },
    "realme11": {
        "model": "RMX3780", "android": "13", "viewport": (393, 873), "dpr": 2.5,
        "gpu_vendor": "ARM", "gpu_renderer": "Mali-G57",
        "cores": 8, "mem": 8, "max_touch": 5, "brand": "realme",
    },
    "moto_g54": {
        "model": "moto g54 5G", "android": "14", "viewport": (393, 873), "dpr": 2.625,
        "gpu_vendor": "Qualcomm", "gpu_renderer": "Adreno (TM) 702",
        "cores": 8, "mem": 6, "max_touch": 5, "brand": "motorola",
    },
}

# ---------------------------------------------------------------- desktops
_DESKTOP = {
    "win11": {
        "ua_os": "Windows NT 10.0; Win64; x64", "platform": "Win32",
        "viewport": (1536, 864), "dpr": 1.25, "hint_platform": "Windows",
        "platform_version": "15.0.0", "arch": "x86", "bitness": "64",
        "gpu_vendor": "Google Inc. (NVIDIA)",
        "gpu_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "cores": 12, "mem": 8, "max_touch": 0, "sizes": [(1536, 864), (1920, 1080), (1440, 900)],
    },
    "mac14": {
        "ua_os": "Macintosh; Intel Mac OS X 10_15_7", "platform": "MacIntel",
        "viewport": (1440, 900), "dpr": 2.0, "hint_platform": "macOS",
        "platform_version": "14.6.1", "arch": "arm", "bitness": "64",
        "gpu_vendor": "Google Inc. (Apple)", "gpu_renderer": "ANGLE (Apple, Apple M1 Pro, OpenGL 4.1)",
        "cores": 10, "mem": 8, "max_touch": 0, "sizes": [(1440, 900), (1680, 1050), (1280, 800)],
    },
    "linux": {
        "ua_os": "X11; Linux x86_64", "platform": "Linux x86_64",
        "viewport": (1366, 768), "dpr": 1.0, "hint_platform": "Linux",
        "platform_version": "6.5.0", "arch": "x86", "bitness": "64",
        "gpu_vendor": "Google Inc. (Intel)",
        "gpu_renderer": "ANGLE (Intel, Mesa Intel(R) UHD Graphics 630 (CFL GT2), OpenGL 4.6)",
        "cores": 8, "mem": 8, "max_touch": 0, "sizes": [(1366, 768), (1600, 900), (1280, 800)],
    },
}

DEVICES = {**_MOBILE, **_DESKTOP}

# One canonical display for every creator. Mixed viewports (360x800 / 385x854 / 393x873 /
# 412x915) made FB render *different layouts* depending on which model a slot drew — one
# creator saw the compact form, another the wide one. The competitor tools
# (confirm_WEB / forgetWEB) ship a single screen: 412x915 (their itbrowser_fingerprint
# binary carries exactly those two numbers). Set FP_LOCK_VIEWPORT=0 to get per-model sizes back.
LOCK_VIEWPORT = (412, 915)
LOCK_DPR = 2.625


def _lock_enabled() -> bool:
    import os
    return os.environ.get("FP_LOCK_VIEWPORT", "1").strip().lower() not in ("0", "false", "no", "off")


def _pick(seed: str, pool) -> str:
    h = int(hashlib.sha256(str(seed or "").encode()).hexdigest(), 16)
    return list(pool)[h % len(pool)]


def for_seed(seed: str, kind: str = "mobile", device: str = "", chrome_major: int = 151) -> dict:
    """Build the full, self-consistent identity dict used by eng_stealth."""
    if device and device in DEVICES:
        key = device
    else:
        key = _pick(seed, _MOBILE if kind == "mobile" else _DESKTOP)
    d = DEVICES[key]
    major = int(chrome_major)

    if key in _MOBILE:
        model = d["model"]
        ua = (f"Mozilla/5.0 (Linux; Android {d['android']}; {model}) AppleWebKit/537.36 "
              f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Mobile Safari/537.36")
        w, h = d["viewport"]
        dpr = d["dpr"]
        if _lock_enabled():
            w, h, dpr = LOCK_VIEWPORT[0], LOCK_VIEWPORT[1], LOCK_DPR
        return {
            "device": key, "kind": "mobile", "is_mobile": True,
            "ua": ua, "os": f"Android {d['android']}", "platform": "Linux armv8l",
            "major": major, "width": w, "height": h, "dpr": dpr, "has_touch": True,
            "model": model, "android_version": d["android"], "brand": d["brand"],
            "gpu_vendor": d["gpu_vendor"], "gpu_renderer": d["gpu_renderer"],
            "cores": d["cores"], "mem": d["mem"], "max_touch": d["max_touch"],
            "ch_ua": f'"Not=A?Brand";v="99", "Chromium";v="{major}", "Google Chrome";v="{major}"',
        }

    sizes = d["sizes"]
    hsh = int(hashlib.sha256(str(seed or "").encode()).hexdigest(), 16)
    w, h = sizes[hsh % len(sizes)]
    ua = (f"Mozilla/5.0 ({d['ua_os']}) AppleWebKit/537.36 (KHTML, like Gecko) "
          f"Chrome/{major}.0.0.0 Safari/537.36")
    return {
        "device": key, "kind": "desktop", "is_mobile": False,
        "ua": ua, "os": d["ua_os"].split(";")[0], "platform": d["platform"],
        "major": major, "width": w, "height": h, "dpr": d["dpr"], "has_touch": False,
        "gpu_vendor": d["gpu_vendor"], "gpu_renderer": d["gpu_renderer"],
        "cores": d["cores"], "mem": d["mem"], "max_touch": 0,
        "hint_platform": d["hint_platform"], "platform_version": d["platform_version"],
        "arch": d["arch"], "bitness": d["bitness"],
        "ch_ua": f'"Not=A?Brand";v="99", "Chromium";v="{major}", "Google Chrome";v="{major}"',
    }


def launch_kwargs(ident: dict) -> dict:
    """Exactly the Playwright context arguments that must move together."""
    return {
        "user_agent": ident["ua"],
        "viewport": {"width": ident["width"], "height": ident["height"]},
        "device_scale_factor": ident.get("dpr", 1),
        "is_mobile": bool(ident.get("is_mobile")),
        "has_touch": bool(ident.get("has_touch")),
        "screen": {"width": ident["width"], "height": ident["height"]},
    }
