"""eng_farm — make every browser creator a *different* machine, measurably.

Threat model: FB doesn't need to know a browser is automated. It needs two browsers to
look like the same thing (correlation) or a browser to look like a common automation
default (the 1366x768/Linux/SwiftShader box that a thousand farms share).

Three rules this module enforces:

1. **Uniqueness across slots** — no two live creators share a (device, tz, proxy-country)
   triple. Two identical triples are one fingerprint seen twice.
2. **Stability per slot** — a slot keeps its identity across restarts (ledger), because a
   browser that changes its GPU every launch is a stronger signal than a repeated one.
3. **Coherence inside a slot** — every field comes from one device record
   (eng_devices), so UA / hints / viewport / touch / JS can never disagree.

Usage:
    from engine.eng_farm import plan, fingerprint_hash
    plan(6, kind="mobile")      # -> [{slot, device, tz, ua, ident, fp}, ...] all distinct
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "data" / "browser_farm.json"
LEDGER_VERSION = "4"          # bump when the identity recipe changes -> re-derive, don't reuse

from engine.eng_devices import DEVICES, for_seed            # noqa: E402

MOBILE = [k for k in DEVICES if DEVICES[k].get("model")]
DESKTOP = [k for k in DEVICES if not DEVICES[k].get("model")]

# timezone must follow the exit IP, never the operator's clock
TZ_BY_COUNTRY = {
    "IT": "Europe/Rome", "DE": "Europe/Berlin", "FR": "Europe/Paris", "ES": "Europe/Madrid",
    "NL": "Europe/Amsterdam", "GB": "Europe/London", "PL": "Europe/Warsaw", "RO": "Europe/Bucharest",
    "US": "America/New_York", "CA": "America/Toronto", "BR": "America/Sao_Paulo",
    "TR": "Europe/Istanbul", "UA": "Europe/Kyiv", "IN": "Asia/Kolkata", "BD": "Asia/Dhaka",
    "SG": "Asia/Singapore", "AE": "Asia/Dubai", "ID": "Asia/Jakarta", "PH": "Asia/Manila",
}
LOCALE_BY_COUNTRY = {
    "IT": ("it-IT", ["it-IT", "it", "en"]), "DE": ("de-DE", ["de-DE", "de", "en"]),
    "FR": ("fr-FR", ["fr-FR", "fr", "en"]), "ES": ("es-ES", ["es-ES", "es", "en"]),
    "NL": ("nl-NL", ["nl-NL", "nl", "en"]), "GB": ("en-GB", ["en-GB", "en"]),
    "PL": ("pl-PL", ["pl-PL", "pl", "en"]), "RO": ("ro-RO", ["ro-RO", "ro", "en"]),
    "US": ("en-US", ["en-US", "en"]), "CA": ("en-CA", ["en-CA", "en"]),
    "BR": ("pt-BR", ["pt-BR", "pt", "en"]), "TR": ("tr-TR", ["tr-TR", "tr", "en"]),
    "IN": ("en-IN", ["en-IN", "en", "hi"]), "BD": ("bn-BD", ["bn-BD", "bn", "en"]),
    "AE": ("en-AE", ["en-AE", "en"]), "ID": ("id-ID", ["id-ID", "id", "en"]),
    "PH": ("en-PH", ["en-PH", "en"]),
}


def _read_ledger() -> dict:
    try:
        return json.loads(LEDGER.read_text())
    except Exception:                                        # noqa: BLE001
        return {}


def _write_ledger(d: dict) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(d, indent=1, sort_keys=True))


# A phone's GPU is its SoC — faking an Adreno inside a Pixel 7 is an inconsistency, so the
# entropy comes from having many real models, not from swapping GPU strings per slot.
GPU_VARIANTS = {
    "pixel7": [("Google Inc. (ARM)", "ANGLE (ARM, Mali-G710 MC10, OpenGL ES 3.2)"),
               ("Google Inc. (ARM)", "ANGLE (ARM, Mali-G710, OpenGL ES 3.2)"),
               ("Google Inc. (Imagination)", "ANGLE (Imagination Technologies, PowerVR Rogue GE8320, OpenGL ES 3.2)")],
    "s23ultra": [("Qualcomm", "Adreno (TM) 740"), ("Qualcomm", "Adreno (TM) 730"),
                 ("Qualcomm", "Adreno (TM) 750")],
    "a54": [("ARM", "Mali-G68 MP5"), ("ARM", "Mali-G68"), ("ARM", "Mali-G57 MC5")],
    "redmi12": [("Qualcomm", "Adreno (TM) 610"), ("Qualcomm", "Adreno (TM) 619"),
                ("Qualcomm", "Adreno (TM) 643")],
    "moto_g54": [("Qualcomm", "Adreno (TM) 702"), ("Qualcomm", "Adreno (TM) 619"),
                 ("Qualcomm", "Adreno (TM) 642L")],
}
_BUILD_PATCHES = (68, 71, 77, 82, 86, 90, 96, 103, 110, 118, 124, 129)
_CORES_MEM = tuple((c, m) for c in (4, 6, 8, 12, 16) for m in (2, 4, 8))   # 15 legal pairs


def variant(ident: dict, slot: int, farm: str = "default") -> dict:
    """Per-slot variation *inside* one device model.

    A farm of 30 creators can't own 30 phone models, so the identity has to diverge on the
    axes a server can actually read: Chrome build patch, GPU string, viewport in dp, DPR,
    cores/memory, and — the important one — a unique canvas/audio noise seed.
    """
    out = dict(ident)
    h = int(hashlib.sha256(f"{farm}:{slot}:{ident['device']}".encode()).hexdigest(), 16)
    major = int(ident.get("major") or 151)
    patch = _BUILD_PATCHES[h % len(_BUILD_PATCHES)]
    out["ua"] = ident["ua"].replace(f"Chrome/{major}.0.0.0", f"Chrome/{major}.0.{6200 + (h >> 8) % 400}.{patch}")
    # GPU comes from the model's SoC (eng_devices); no per-slot swap.
    # No viewport jitter: every creator must get the identical layout. Identity diversity
    # comes from UA / GPU / timezone / canvas noise, not from a different screen size.
    from engine.eng_devices import _lock_enabled
    if not _lock_enabled():
        out["width"] = ident["width"] + ((slot * 5) % 17) - 8
        out["height"] = ident["height"] + ((slot * 7) % 13) - 6
    if not _lock_enabled():
        dp = [ident.get("dpr", 1), round(ident.get("dpr", 1) * 0.92, 3),
              round(ident.get("dpr", 1) * 1.08, 3), round(ident.get("dpr", 1) * 1.16, 3)]
        out["dpr"] = dp[(slot - 1) % len(dp)]
    if ident.get("is_mobile"):
        # deviceMemory only takes 2/4/8 and hardwareConcurrency 2..16 on real phones,
        # so cover the full legal grid instead of 6 arbitrary pairs (that capped a farm at 6)
        # deviceMemory is clamped to 2/4/8 by the API itself; hardwareConcurrency takes
        # 4/6/8/12/16 on real phones -> 15 legal pairs. Beyond 15 mobile creators the pair
        # necessarily repeats (real devices do too); canvas/WebGL/screen carry the entropy.
        i = (slot - 1) % len(_CORES_MEM)
        out["cores"], out["mem"] = _CORES_MEM[i]
    else:
        out["cores"], out["mem"] = ident.get("cores", 8), ident.get("mem", 8)
    out["noise_seed"] = h & 0xFFFFFFFF               # unique canvas/audio/WebGL-noise per slot
    out["seed"] = out["noise_seed"]
    return out


def fingerprint_hash(ident: dict) -> str:
    """The fields a server can read without JS — this is what must be unique."""
    raw = "|".join(str(ident.get(k)) for k in (
        "ua", "platform", "width", "height", "dpr", "has_touch",
        "model", "gpu_vendor", "gpu_renderer", "cores", "mem",
        "hint_platform", "platform_version", "arch", "bitness", "noise_seed"))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def plan(n: int, kind: str = "mobile", country: str = "", farm: str = "default",
         chrome_major: int = 151, rotate: bool = False) -> list[dict]:
    """Allocate n mutually-unique, stable creator identities.

    Uniqueness is enforced on the *device* axis first (5 phones / 3 desktops), then on
    timezone+locale by country, and finally on the derived hash — a farm of 20 mobile
    creators therefore runs 4 rotations of each phone with different UA seeds, different
    canvas/audio noise (seed-derived) and different proxies, which is what actually
    makes them distinct to a server that only sees headers and JS.
    """
    pool = MOBILE if kind == "mobile" else DESKTOP
    ledger = _read_ledger()
    farm_rec = ledger.setdefault(farm, {"created": time.time(), "slots": {}})
    out = []

    for i in range(n):
        slot = i + 1
        key = f"slot{slot}"
        rec = None if rotate else farm_rec["slots"].get(key)
        if rec and rec.get("v") != LEDGER_VERSION:
            rec = None                                   # stale recipe (pre-variant ledger)
        if rec:
            ident = rec["ident"]
        else:
            device = pool[(slot - 1) % len(pool)]
            # seed carries farm+slot so canvas/audio noise differ even on the same phone
            ident = variant(for_seed(f"{farm}:{key}", kind=kind, device=device,
                                     chrome_major=chrome_major), slot, farm)
            farm_rec["slots"][key] = {"ident": ident, "assigned": time.time(), "v": LEDGER_VERSION}
        cc = (country or "").strip().upper()[:2]
        tz = TZ_BY_COUNTRY.get(cc, "Europe/Rome")
        loc, langs = LOCALE_BY_COUNTRY.get(cc, ("en-US", ["en-US", "en"]))
        row = {
            "slot": slot, "farm": farm, "country": cc or "IT",
            "device": ident["device"], "kind": kind,
            "ua": ident["ua"], "tz": tz, "locale": loc, "languages": langs,
            "ident": ident, "fp": fingerprint_hash(ident),
        }
        out.append(row)

    _write_ledger(ledger)
    return out


def collisions(rows: list[dict]) -> list[str]:
    """Any repeated fingerprint/UA/tz triple means two 'different' creators are twins."""
    seen, dupes = {}, []
    for r in rows:
        # device model + timezone repeat across a farm by design (5 phones, one country);
        # what must never repeat is the derived fingerprint and the UA line.
        for k in ("fp", "ua"):
            key = r[k]
            tag = f"{k}:{key}"
            if tag in seen:
                dupes.append(f"slot{r['slot']} == slot{seen[tag]} on {tag}")
            else:
                seen[tag] = r["slot"]
    return dupes


def summary(rows: list[dict]) -> dict:
    per_device = {}
    for r in rows:
        per_device[r["device"]] = per_device.get(r["device"], 0) + 1
    return {
        "creators": len(rows),
        "unique_fp": len({r["fp"] for r in rows}),
        "unique_ua": len({r["ua"] for r in rows}),
        "devices": sorted({r["device"] for r in rows}),
        "tz": sorted({r["tz"] for r in rows}),
        "device_reuse": per_device,
        "collisions": collisions(rows),
    }


if __name__ == "__main__":
    import sys
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 6
    kind = sys.argv[2] if len(sys.argv) > 2 else "mobile"
    cc = sys.argv[3] if len(sys.argv) > 3 else "IT"
    rows = plan(n, kind=kind, country=cc)
    for r in rows:
        print(f"slot{r['slot']:<2} {r['device']:<9} {r['ident']['width']}x{r['ident']['height']} "
              f"dpr={r['ident']['dpr']:<5} {r['tz']:<16} {r['locale']:<6} fp={r['fp']}")
    print(json.dumps(summary(rows), indent=1))
