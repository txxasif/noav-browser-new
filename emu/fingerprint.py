"""emu.fingerprint — coherent per-instance Android identity for Redroid containers.

Why this exists
---------------
Every container was built from the stock ``redroid/redroid:13.0.0-latest`` image,
so every device reported the SAME identity to every app::

    ro.product.model        = redroid13_x86_64
    ro.product.manufacturer = redroid
    ro.build.fingerprint    = redroid/redroid_x86_64/redroid_x86_64:13/...:userdebug/test-keys
    ro.build.tags           = test-keys
    ro.serialno             = (empty)

That is four independent emulator signals in one shot (the ``Build.MODEL`` /
``MANUFACTURER`` / ``FINGERPRINT`` / ``TAGS`` fields Instagram reads through the
Java ``android.os.Build`` class). The 88% ``Mobile number required`` wall is the
expected outcome of presenting it.

What it does
------------
* ``for_seed(name)``      -> a **deterministic** ``DeviceIdentity``. A container
  always comes back with the SAME identity (account continuity); different
  containers get different devices. Same idea as ``tg_fingerprint.py`` for the
  web profiles, but for the Android surface.
* ``ensure_image(id)``    -> builds (once, cached) a derived image whose
  ``build.prop`` files carry that identity. A REDROID IMAGE IS REQUIRED because
  the identity lives in ``/system`` + ``/vendor`` prop files that init parses at
  boot; bind-mounting them over the stock image breaks boot (``gpu_config.sh``
  must still be able to write ``/vendor``, and an unlabeled mount stops init
  reading props at all). A derived layer costs only the few KB of the props.
* ``ensure_instance()``   -> creates the container (or reports the existing one)
  with the identity image, a per-instance ``/data`` volume and screen geometry
  that matches the emulated model.
* ``adopt(serial)``       -> rebuilds an EXISTING container onto its identity
  image while keeping its ``/data`` volume (accounts stay logged in).
* ``apply_runtime()``     -> the props that are not boot-time (``ANDROID_ID``,
  device name) plus ``verify()``, which hard-fails if the boot props did not
  take, so a broken spoof aborts the cycle instead of submitting a detectable
  account.

Deliberately NOT spoofed
------------------------
``ro.hardware`` / ``ro.board.platform`` / ``ro.product.board`` / ``ro.product.cpu.*``
are left alone. Changing them breaks EGL/gralloc selection inside Redroid
(``surfaceflinger: couldn't find an OpenGL ES implementation``) and the ABI
really is x86_64 — claiming otherwise would be a *worse* tell than the honest
value. Residual signal: ``Build.HARDWARE == "redroid"``. Everything apps read
for account trust (MODEL/BRAND/MANUFACTURER/DEVICE/FINGERPRINT/TAGS/SERIAL) is
coherent and real.

CLI
---
    python -m emu.fingerprint new <name>          # create (builds image if needed)
    python -m emu.fingerprint adopt <serial|name> # re-image an existing one
    python -m emu.fingerprint image <name>        # build the image only
    python -m emu.fingerprint show <name>         # print the identity
    python -m emu.fingerprint verify <serial>     # assert a live device
    python -m emu.fingerprint list                # containers + identities
"""
from __future__ import annotations

import shlex
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, asdict, field
from typing import Dict, List, Optional, Tuple

# Increment whenever identity_props() or the derivation changes: the image tag
# is a content hash, so without this an old cached image keeps being reused.
FP_VERSION = "4"

BASE_IMAGE = os.environ.get("IG_EMU_BASE_IMAGE", "redroid/redroid:13.0.0-latest")
IMAGE_PREFIX = os.environ.get("IG_EMU_IMAGE_PREFIX", "meta-ig-android")
DATA_ROOT = os.environ.get("IG_EMU_DATA_ROOT", os.path.expanduser("~/redroid-data"))
CACHE_ROOT = os.environ.get("IG_FP_CACHE",
                            os.path.expanduser("~/.cache/meta-creator/ig-fingerprint"))
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The dashboard stores one profile per container here; it is the source of
# truth for containers the dashboard created (server/emu/dash.js claimIdentity).
DATA_ROOT_PROFILES = os.environ.get(
    "IG_EMU_PROFILES", os.path.join(_ROOT, "data", "emu", "profiles"))
COUNTRIES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "countries.json")
ADB_PORT_BASE = int(os.environ.get("IG_EMU_ADB_PORT_BASE", "5555"))
ADB_PORT_MAX = ADB_PORT_BASE + 100
BOOT_TIMEOUT = int(os.environ.get("IG_EMU_BOOT_TIMEOUT", "180"))

# Prop files init parses, and the partition each one owns. The identity must be
# written to EVERY partition: init derives the unscoped ``ro.product.model``
# from the highest-priority partition (odm > vendor > product > system_ext >
# system), so patching only /system/build.prop changes nothing observable.
PROP_FILES: Tuple[Tuple[str, str], ...] = (
    ("/system/build.prop", "system"),
    ("/vendor/build.prop", "vendor"),
    ("/system/product/etc/build.prop", "product"),
    ("/system/system_ext/etc/build.prop", "system_ext"),
    ("/vendor/odm/etc/build.prop", "odm"),
    ("/system/system_dlkm/etc/build.prop", "system_dlkm"),
    ("/vendor/vendor_dlkm/etc/build.prop", "vendor_dlkm"),
    ("/vendor/odm_dlkm/etc/build.prop", "odm_dlkm"),
)

# Partitions that carry a ``ro.<part>.build.fingerprint`` line.
FP_PARTITIONS = ("system", "vendor", "product", "system_ext", "odm",
                 "system_dlkm", "vendor_dlkm", "odm_dlkm")


class FingerprintError(RuntimeError):
    """Any failure while building/creating/verifying an instance identity."""


# --------------------------------------------------------------------------
# Device catalogue
# --------------------------------------------------------------------------
# Coherent, real devices on Android 13 (the image's API level). Fingerprint
# grammar: <brand>/<product>/<device>:<ver>/<build_id>/<incremental>:<type>/<tags>.
# Screen geometry is the real panel, so ``wm size`` agrees with the model.
# ``patch``/``date`` are the real firmware's security patch and build stamp.
# They must agree with the ROM (patch <= build date <= increment), because the
# stock image advertises a 2024 build with a 2023 patch and that pair is one of
# the cheapest consistency checks a fraud SDK can run.
# Catalogue: SHARED with the dashboard (server/emu/spoof.js loads the same
# file), so a container created from either side reports one device. Every
# entry is internally coherent: fingerprint parts agree with the props, the
# panel is the real panel, the SoC matches platform/chipname, and the
# first_api_level is plausible for the model's launch ROM.
_CATALOGUE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "devices.json")
_REQUIRED_DEVICE_KEYS = ("brand", "manufacturer", "model", "device", "product",
                         "board", "platform", "chipname", "soc",
                         "soc_manufacturer", "soc_model", "bootloader",
                         "baseband", "build_id", "incremental", "date", "patch",
                         "first_api_level", "vendor_patch", "width", "height",
                         "dpi", "fps")


def _load_catalogue() -> Tuple[List[dict], Dict[str, dict]]:
    with open(_CATALOGUE_PATH, encoding="utf-8") as fh:
        doc = json.load(fh)
    devices = list(doc["devices"])
    socs = dict(doc.get("socs") or {})
    for d in devices:
        missing = [k for k in _REQUIRED_DEVICE_KEYS if not d.get(k)]
        if missing:
            raise FingerprintError(
                f"devices.json: {d.get('id', '?')} missing {', '.join(missing)}")
        if d["soc"] not in socs:
            raise FingerprintError(
                f"devices.json: {d['id']} references unknown soc {d['soc']}")
    return devices, socs


_MODELS, _SOCS = _load_catalogue()


@dataclass(frozen=True)
class DeviceIdentity:
    """Everything that makes one container look like one physical phone."""
    key: str                 # catalogue key (brand/model), stable per seed
    brand: str
    manufacturer: str
    device: str
    product: str
    model: str
    build_id: str
    incremental: str
    soc_manufacturer: str
    soc_model: str
    width: int
    height: int
    dpi: int
    serial: str
    android_id: str
    host: str
    build_user: str
    build_date: str
    security_patch: str
    # --- coherence surface (added in catalogue v4) ---------------------
    # A device that reports the right MODEL but the wrong SoC is still a
    # one-line detect (`getprop ro.board.platform` vs the fingerprint's
    # device). These are filled from emu/devices.json and must match the
    # model, not the host machine.
    board: str = ""
    platform: str = ""
    chipname: str = ""
    bootloader: str = ""
    baseband: str = ""
    first_api_level: str = "33"
    vendor_patch: str = ""
    fps: int = 60
    soc: str = ""
    gpu: str = ""
    mac_oui: tuple = ()
    # SIM identity from the dashboard profile (mcc/mnc/operator/iso/iccid/imsi).
    # Props only: Redroid ships no RIL, so ``TelephonyManager`` keeps reporting
    # no subscription whatever this says — see ``sim_props``.
    sim: dict = field(default_factory=dict)

    # -- derived -------------------------------------------------------
    @property
    def fingerprint(self) -> str:
        return (f"{self.brand}/{self.product}/{self.device}:13/"
                f"{self.build_id}/{self.incremental}:user/release-keys")

    @property
    def description(self) -> str:
        return (f"{self.product}-user 13 {self.build_id} {self.incremental} "
                f"release-keys")

    @property
    def display_id(self) -> str:
        return f"{self.product}-user 13 {self.build_id} {self.incremental} release-keys"

    @property
    def flavor(self) -> str:
        return f"{self.product}-user"

    @property
    def build_type(self) -> str:
        return "user"

    @property
    def tags(self) -> str:
        return "release-keys"

    @property
    def digest(self) -> str:
        # Must cover every baked value. Hashing only the fingerprint made two
        # seeds on the same model resolve to the same image, so the second
        # container booted with the first seed's serial.
        material = "|".join((FP_VERSION, self.fingerprint, self.serial,
                             self.android_id, self.build_date,
                             self.security_patch, self.host, self.build_user,
                             self.platform, self.first_api_level, self.vendor_patch))
        return hashlib.sha256(material.encode()).hexdigest()[:12]

    @property
    def image_tag(self) -> str:
        return f"{IMAGE_PREFIX}:{self.digest}"

    def image_tag_for(self, base: str) -> str:
        """Tag of the derived image for ``base``.

        The base matters: deriving from ``redroid:13.0.0-latest`` when the
        container ran ``redroid:13.0.0_mindthegapps`` silently strips GMS on
        every repair. The tag therefore carries the base flavour.
        """
        slug = re.sub(r"[^a-z0-9]+", "-", str(base).split(":")[-1].lower()).strip("-")[:18]
        return f"{IMAGE_PREFIX}:{self.digest}-{slug or 'base'}"

    @property
    def boot_args(self) -> List[str]:
        # fps is a real tell in the other direction: 30 Hz is below every
        # panel this catalogue emulates (phones are 60-120 Hz), and
        # Display.getRefreshRate() reports it verbatim.
        return [f"androidboot.redroid_width={self.width}",
                f"androidboot.redroid_height={self.height}",
                f"androidboot.redroid_dpi={self.dpi}",
                f"androidboot.redroid_fps={self.fps}",
                # without this ro.boot.serialno is empty on a device that
                # otherwise reports a serial — a free inconsistency
                f"androidboot.serialno={self.serial}",
                # init's kExportKernelBootProps maps these androidboot.* onto
                # ro.bootloader / ro.baseband and "unknown" otherwise — a
                # build.prop value is silently overridden.
                f"androidboot.bootloader={self.bootloader}",
                f"androidboot.baseband={self.baseband}"]

    def as_props(self) -> Dict[str, str]:
        """The unscoped props an app reads through android.os.Build."""
        return {
            "ro.product.brand": self.brand,
            "ro.product.manufacturer": self.manufacturer,
            "ro.product.device": self.device,
            "ro.product.name": self.product,
            "ro.product.model": self.model,
            "ro.build.id": self.build_id,
            "ro.build.display.id": self.display_id,
            "ro.build.fingerprint": self.fingerprint,
            "ro.build.description": self.description,
            "ro.build.flavor": self.flavor,
            "ro.build.type": self.build_type,
            "ro.build.tags": self.tags,
            "ro.build.user": self.build_user,
            "ro.build.host": self.host,
            "ro.serialno": self.serial,
            "ro.soc.manufacturer": self.soc_manufacturer,
            "ro.soc.model": self.soc_model,
            "ro.product.board": self.board,
            "ro.board.platform": self.platform,
            "ro.hardware.chipname": self.chipname,
            "ro.chipname": self.chipname,
            "ro.bootloader": self.bootloader,
            "ro.baseband": self.baseband,
            "ro.boot.baseband": self.baseband,
            # A Pixel 6 shipped Android 12 (API 31); reporting 33 means it
            # first booted three releases later, which no retail unit does.
            "ro.product.first_api_level": self.first_api_level,
            # Vendor patch level: present on every retail device and read by
            # integrity SDKs; empty on stock Redroid.
            "ro.vendor.build.security_patch": self.vendor_patch,
        }


def _h(seed: str, salt: str) -> bytes:
    return hashlib.sha256(f"{seed}|{salt}".encode()).digest()


# Serial formats real devices actually report. A 16-hex-digit serial on a
# Samsung (which ships R58M…) is a cheap inconsistency to spot.
_SERIAL_ALPHABET = "0123456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # no I/O


def serial_shape_ok(brand: str, serial: str) -> bool:
    """Does ``serial`` look like the vendor that ships ``brand``?

    ``R5C2582227`` is a Samsung shape; a Pixel reporting it is one getprop away
    from being caught, so a foreign shape is re-derived rather than trusted.
    """
    b = str(brand or "").lower()
    v = str(serial or "")
    if not v:
        return False
    if b == "samsung":
        return bool(re.fullmatch(r"R[0-9A-Z]{11}", v))
    if b in ("xiaomi", "redmi", "poco", "oneplus", "realme"):
        return bool(re.fullmatch(r"[0-9a-f]{8}", v))
    if b == "google":
        return bool(re.fullmatch(r"[0-9A-Z]{14}", v))
    if b == "motorola":
        return bool(re.fullmatch(r"Z[0-9A-Z]{11}", v))
    if re.fullmatch(r"R[0-9A-Z]{11}", v):  # Samsung shape, wrong vendor
        return False
    return bool(re.fullmatch(r"[0-9A-Z]{12,16}", v))


def _serial_for(seed: str, model: dict) -> str:
    raw = _h(seed, "serial")
    brand = str(model.get("brand", "")).lower()
    if brand == "samsung":
        return "R" + "".join(_SERIAL_ALPHABET[b % 33] for b in raw[:11])
    if brand == "google":
        return "".join(_SERIAL_ALPHABET[b % 33] for b in raw[:14])
    if brand in ("motorola",):
        return "Z" + "".join(_SERIAL_ALPHABET[b % 33] for b in raw[:11])
    if brand in ("xiaomi", "redmi", "poco", "oneplus"):
        # these vendors report an 8-CHARACTER hex serial (hex() of 8 bytes is
        # 16 characters — twice the real length)
        return raw[:4].hex()
    return "".join(_SERIAL_ALPHABET[b % 33] for b in raw[:12])


# ro.build.host/ro.build.user as the OEM's build farm actually stamps them.
_BUILD_STAMPS = {
    "google": ("android-build", "abfarm-release-%05d"),
    "samsung": ("dpi", "%012x"),
    "xiaomi": ("builder", "c3-miui-ota-bd%03d"),
    "redmi": ("builder", "c3-miui-ota-bd%03d"),
    "poco": ("builder", "c3-miui-ota-bd%03d"),
    "oneplus": ("root", "ubuntu-%04d"),
    "motorola": ("jenkins", "moto-build-%03d"),
}


def _build_stamp(seed: str, model: dict) -> Tuple[str, str]:
    raw = _h(seed, "build_stamp")
    user, fmt = _BUILD_STAMPS.get(str(model.get("brand", "")).lower(),
                                  ("android-build", "abfarm-%05d"))
    number = int.from_bytes(raw[:2], "big") % 999 + 1
    if fmt.count("%") == 1 and "x" in fmt:
        host = fmt % int.from_bytes(raw[:6], "big")
    else:
        host = fmt % number
    return host, user


def mac_for(identity: "DeviceIdentity", kind: str = "wlan") -> str:
    """Vendor-OUI MAC (globally administered) derived from the identity.

    ``02:`` (locally administered) is itself an emulator signal, so the prefix
    must come from the model's real OUI pool; ``kind`` keeps wlan0 and eth0
    distinct without ever reusing a neighbour's address.
    """
    ouis = tuple(identity.mac_oui or ("3c:28:6d",))
    idx = int(hashlib.sha256(identity.serial.encode()).hexdigest(), 16) % len(ouis)
    tail = hashlib.sha256((identity.serial + "|" + kind).encode()).hexdigest()[:6]
    return ouis[idx] + ":" + ":".join(tail[i:i + 2] for i in range(0, 6, 2))


def for_seed(seed: str) -> DeviceIdentity:
    """Deterministic identity for ``seed`` (container name / account id).

    The model is picked from the catalogue; the volatile, non-fingerprinted
    values (serial, ANDROID_ID, build host/user) are derived from the same seed
    so two containers are never twins and neither changes across reboots.
    """
    if not seed:
        raise FingerprintError("seed must be a non-empty string")
    d = _h(seed, "model")
    m = _MODELS[int.from_bytes(d[:4], "big") % len(_MODELS)]
    serial = _serial_for(seed, m)
    android_id = _h(seed, "android_id")[:8].hex()
    host, build_user = _build_stamp(seed, m)
    return DeviceIdentity(
        key=f"{m['brand']}/{m['device']}", brand=m["brand"],
        manufacturer=m["manufacturer"], device=m["device"], product=m["product"],
        model=m["model"], build_id=m["build_id"], incremental=m["incremental"],
        soc_manufacturer=m["soc_manufacturer"], soc_model=m["soc_model"],
        width=m["width"], height=m["height"], dpi=m["dpi"],
        serial=serial, android_id=android_id, host=host, build_user=build_user,
        build_date=m["date"], security_patch=m["patch"],
        board=m["board"], platform=m["platform"], chipname=m["chipname"],
        bootloader=m["bootloader"], baseband=m["baseband"],
        first_api_level=m["first_api_level"], vendor_patch=m["vendor_patch"],
        fps=m["fps"], soc=m["soc"], gpu=m.get("gpu", ""),
        mac_oui=tuple(m.get("mac_oui") or ()),
    )


def from_profile(profile: dict, name: str = "") -> DeviceIdentity:
    """Build a ``DeviceIdentity`` from a dashboard profile (``profiles/<n>.json``).

    The dashboard is the source of truth for containers it created: it stores
    the full build block, the claimed identifiers and the network identity.
    Re-deriving from the seed instead made ``verify`` compare a device against
    a DIFFERENT model than the one it was booted with (observed: live Pixel 6
    vs expected SM-A546E), i.e. the pipeline's identity gate silently failed
    open on every dashboard-created container.
    """
    b = dict(profile.get("build") or {})
    ids = dict(profile.get("ids") or {})
    net = dict(profile.get("net") or {})
    if not b.get("model"):
        raise FingerprintError(f"{name or 'profile'}: build.model missing")
    device = b.get("device") or b.get("product") or ""
    product = b.get("product") or device
    # The catalogue is authoritative for the COHERENCE fields (SoC, board,
    # platform, panel, fps, first_api_level). A dashboard profile written
    # before catalogue v4 still carries the merge leftovers that made a Pixel
    # report MediaTek (`ro.board.platform=mt6833`), so trusting it blindly
    # would keep verifying the wrong device.
    m = next((d for d in _MODELS
              if d["device"] == device or d["model"] == b.get("model")), None)
    src = dict(m or {})
    if not m:
        src = {
            "brand": b.get("brand"), "manufacturer": b.get("manufacturer"),
            "model": b.get("model"), "device": device, "product": product,
            "board": b.get("board") or device,
            "platform": b.get("platform") or device,
            "chipname": b.get("chipname") or b.get("platform") or device,
            "soc": b.get("soc") or "", "soc_manufacturer": b.get("socManufacturer") or "",
            "soc_model": b.get("socModel") or "", "bootloader": b.get("bootloader") or "",
            "baseband": b.get("baseband") or "", "build_id": b.get("buildId") or "",
            "incremental": b.get("displayId") or "", "date": b.get("buildDate") or "",
            "patch": b.get("securityPatch") or "", "first_api_level": b.get("firstApiLevel") or "33",
            "vendor_patch": b.get("vendorPatch") or b.get("securityPatch") or "",
            "width": b.get("width") or 1080, "height": b.get("height") or 2400,
            "dpi": b.get("dpi") or 420, "fps": b.get("fps") or 60,
            "gpu": b.get("gpu") or "", "mac_oui": b.get("macOui") or [],
        }
    brand_raw = str(src.get("brand", ""))
    serial = str(ids.get("serialno") or b.get("serialno") or "")
    if not serial_shape_ok(brand_raw, serial):
        # Deterministic: derived from the (stable) ANDROID_ID, never random, so
        # a repair + verify round-trip cannot disagree with itself.
        serial = _serial_for(str(ids.get("androidId") or serial or name or "device"),
                             {"brand": brand_raw})
    return DeviceIdentity(
        key=f"{str(src.get('brand', '')).lower()}/{src.get('device')}",
        brand=str(src.get("brand", "")),
        manufacturer=str(src.get("manufacturer", "")),
        device=str(src.get("device", "")), product=str(src.get("product", "")),
        model=str(src.get("model", "")),
        build_id=str(b.get("buildId") or src.get("build_id") or ""),
        incremental=str(b.get("displayId") or src.get("incremental") or ""),
        soc_manufacturer=str(src.get("soc_manufacturer", "")),
        soc_model=str(src.get("soc_model", "")),
        width=int(src.get("width") or 1080), height=int(src.get("height") or 2400),
        dpi=int(src.get("dpi") or 420),
        serial=serial,
        android_id=str(ids.get("androidId") or ""),
        host=str(b.get("buildHost") or b.get("host") or "android-build"),
        build_user=str(b.get("buildUser") or b.get("user") or "android-build"),
        build_date=str(b.get("buildDate") or src.get("date") or ""),
        security_patch=str(b.get("securityPatch") or src.get("patch") or ""),
        board=str(src.get("board", "")), platform=str(src.get("platform", "")),
        chipname=str(src.get("chipname", "")),
        bootloader=str(src.get("bootloader", "")),
        baseband=str(src.get("baseband", "")),
        first_api_level=str(src.get("first_api_level", "33")),
        vendor_patch=str(src.get("vendor_patch", "")),
        fps=int(src.get("fps") or 60), soc=str(src.get("soc", "")),
        gpu=str(src.get("gpu", "")),
        mac_oui=tuple(src.get("mac_oui") or ()),
        sim=dict(profile.get("sim") or {}),
    )


# --------------------------------------------------------------------------
# docker helpers
# --------------------------------------------------------------------------
LAN_NETWORK = "redroid-lan"
LAN_SUBNET = "192.168.60.0/24"
LAN_GATEWAY = "192.168.60.1"


def ensure_network(name: str = LAN_NETWORK, subnet: str = LAN_SUBNET,
                   gateway: str = LAN_GATEWAY) -> Optional[str]:
    """Ensure the realistic LAN bridge network exists (avoids 172.17.0.1 Docker bridge)."""
    if _docker("network", "inspect", name, check=False).returncode == 0:
        return name
    p = _docker("network", "create", "--driver", "bridge",
                "--subnet", subnet, "--gateway", gateway, name, check=False)
    if p.returncode == 0 or _docker("network", "inspect", name, check=False).returncode == 0:
        return name
    return None


def _gpu_flags() -> Tuple[List[str], List[str]]:
    """Return (docker_device_args, boot_args) for host GPU passthrough when /dev/dri exists."""
    if os.path.exists("/dev/dri"):
        return ["--device", "/dev/dri"], ["androidboot.redroid_gpu_mode=host"]
    return [], []


def _docker(*args: str, timeout: int = 120, check: bool = True) -> subprocess.CompletedProcess:
    try:
        p = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:  # noqa: F841
        raise FingerprintError("docker is not installed / not on PATH") from None
    except subprocess.TimeoutExpired:
        raise FingerprintError(f"docker {' '.join(args[:3])} timed out")
    if check and p.returncode != 0:
        raise FingerprintError(f"docker {' '.join(args[:3])} failed: "
                               f"{(p.stderr or p.stdout).strip()[:300]}")
    return p


def _base_props_dir() -> str:
    """Cache an unmodified copy of every prop file from the stock image.

    Keyed by the image ID, so a pulled/updated base image invalidates it.
    """
    image_id = _docker("inspect", "--format", "{{.Id}}", BASE_IMAGE,
                       check=False).stdout.strip()[:12] or "unknown"
    d = os.path.join(CACHE_ROOT, "base",
                     re.sub(r"[^a-z0-9]+", "-", BASE_IMAGE.lower()) + "-" + image_id)
    done = os.path.join(d, ".ok")
    if os.path.exists(done):
        return d
    os.makedirs(d, exist_ok=True)
    tmp = "ig-fp-extract"
    _docker("rm", "-f", tmp, check=False)
    _docker("create", "--name", tmp, BASE_IMAGE)
    try:
        for path, part in PROP_FILES:
            _docker("cp", f"{tmp}:{path}", os.path.join(d, f"{part}.prop"))
    finally:
        _docker("rm", "-f", tmp, check=False)
    with open(done, "w", encoding="utf-8") as fh:
        fh.write("ok\n")
    return d


# time.strptime cannot parse the OEM zone names real ROMs stamp, and an
# unparsed date silently left the stock 2024 epoch next to a 2023 date string.
_TZ_HOURS = {"UTC": 0, "GMT": 0, "KST": 9, "JST": 9, "CST": 8, "HKT": 8,
             "PDT": -7, "PST": -8, "CDT": -5, "CST6CDT": -6, "EDT": -4 }


def _epoch(build_date: str) -> str:
    """'Tue Aug  8 21:12:33 UTC 2023' -> '1691529153'.

    Any known OEM zone is folded into the epoch so ``ro.build.date.utc`` and
    ``ro.build.date`` can never disagree (Samsung/MIUI stamp KST/CST).
    """
    import calendar, time as _time
    norm = re.sub(r"\s+", " ", str(build_date).strip())
    m = re.match(r"^\w{3} (\w{3}) (\d{1,2}) (\d{2}:\d{2}:\d{2}) (\w+) (\d{4})$", norm)
    if not m:
        return ""
    mon, day, clock, tz, year = m.groups()
    try:
        stamp = _time.strptime(f"{mon} {day} {clock} {year}", "%b %d %H:%M:%S %Y")
    except ValueError:
        return ""
    return str(calendar.timegm(stamp) - _TZ_HOURS.get(tz.upper(), 0) * 3600)


def identity_props(identity: DeviceIdentity) -> Dict[str, str]:
    """The COMPLETE prop matrix the image must carry.

    init resolves an unscoped prop as odm > vendor > product > system_ext >
    system, and additionally exposes per-partition mirrors
    (``ro.product.<p>.model``, ``ro.<p>.build.fingerprint``). Patching only the
    unscoped keys leaves ``redroid13_x86_64`` and ``…test-keys`` readable in
    every one of those mirrors — verified live on a half-patched image.
    """
    epoch = _epoch(identity.build_date)
    base = {
        "ro.build.id": identity.build_id,
        "ro.build.display.id": identity.display_id,
        "ro.build.version.incremental": identity.incremental,
        "ro.build.version.security_patch": identity.security_patch,
        "ro.build.version.release": "13",
        "ro.build.fingerprint": identity.fingerprint,
        "ro.build.description": identity.description,
        "ro.build.flavor": identity.flavor,
        "ro.build.type": identity.build_type,
        "ro.build.tags": identity.tags,
        "ro.build.user": identity.build_user,
        "ro.build.host": identity.host,
        "ro.build.product": identity.device,
        "ro.build.date": identity.build_date,
        "ro.build.characteristics": "default",
        "ro.bootimage.build.fingerprint": identity.fingerprint,
        "ro.bootimage.build.tags": identity.tags,
        "ro.product.brand": identity.brand,
        "ro.product.manufacturer": identity.manufacturer,
        "ro.product.device": identity.device,
        "ro.product.name": identity.product,
        "ro.product.model": identity.model,
        "ro.serialno": identity.serial,
        "ro.soc.manufacturer": identity.soc_manufacturer,
        "ro.soc.model": identity.soc_model,
        # Coherence surface: without these the device keeps the image's
        # `redroid` board/platform while reporting a Pixel fingerprint.
        "ro.product.board": identity.board,
        "ro.build.board": identity.board,
        "ro.board.platform": identity.platform,
        "ro.chipname": identity.chipname,
        "ro.hardware.chipname": identity.chipname,
        "ro.boot.hardware": identity.device,
        "ro.bootloader": identity.bootloader,
        "ro.baseband": identity.baseband,
        "ro.boot.baseband": identity.baseband,
        "ro.product.first_api_level": identity.first_api_level,
        "ro.vendor.build.security_patch": identity.vendor_patch,
        "ro.config.low_ram": "false",
        # Verified-boot trio: empty on stock Redroid and read by every
        # integrity check as "unlocked / unknown device".
        "ro.boot.verifiedbootstate": "green",
        "ro.boot.flash.locked": "1",
        "ro.boot.veritymode": "enforcing",
        "ro.boot.hardware.platform": identity.platform,
        "ro.boot.board_id": identity.board,
    }
    _brand_l = (identity.brand or "").lower()
    if _brand_l == "samsung":
        base["ro.build.version.oneui"] = "50100"
    elif _brand_l in ("oppo", "oneplus", "realme"):
        base["ro.build.version.oplusrom"] = "V13.1.0"
    if "mediatek" in (identity.soc_manufacturer or "").lower():
        base["ro.mediatek.platform"] = identity.platform
        base["ro.mediatek.hardware"] = identity.chipname or identity.platform
    if epoch:
        base["ro.build.date.utc"] = epoch
        base["ro.bootimage.build.date.utc"] = epoch
    for p in FP_PARTITIONS:
        base[f"ro.product.{p}.brand"] = identity.brand
        base[f"ro.product.{p}.manufacturer"] = identity.manufacturer
        base[f"ro.product.{p}.device"] = identity.device
        base[f"ro.product.{p}.name"] = identity.product
        base[f"ro.product.{p}.model"] = identity.model
        base[f"ro.{p}.build.fingerprint"] = identity.fingerprint
        base[f"ro.{p}.build.tags"] = identity.tags
        base[f"ro.{p}.build.type"] = identity.build_type
        base[f"ro.{p}.build.id"] = identity.build_id
        base[f"ro.{p}.build.version.incremental"] = identity.incremental
        base[f"ro.{p}.build.product"] = identity.device
        base[f"ro.{p}.build.date"] = identity.build_date
        if epoch:
            base[f"ro.{p}.build.date.utc"] = epoch
    return base


def _rewrite_props(text: str, identity: DeviceIdentity, part: str) -> str:
    """Apply the identity to one prop file, preserving comments and order."""
    mapping = identity_props(identity)
    out, seen = [], set()
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k = line.split("=", 1)[0].strip()
            if k in mapping:
                out.append(f"{k}={mapping[k]}")
                seen.add(k)
                continue
        out.append(line)
    # Only the system partition invents missing keys; the others rewrite what
    # they already declare (an added key there would be shadowed or wrong).
    if part == "system":
        for k, v in mapping.items():
            if k not in seen:
                out.append(f"{k}={v}")
    return "\n".join(out) + "\n"


def _render_props(identity: DeviceIdentity) -> Dict[str, str]:
    """Write the identity's prop files into a cache dir; return {partition: path}."""
    base = _base_props_dir()
    out_dir = os.path.join(CACHE_ROOT, "rendered", identity.digest)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir, exist_ok=True)
    paths: Dict[str, str] = {}
    for _path, part in PROP_FILES:
        src = os.path.join(base, f"{part}.prop")
        if not os.path.exists(src):
            raise FingerprintError(f"missing base prop cache entry {src}")
        with open(src, encoding="utf-8") as fh:
            text = fh.read()
        dst = os.path.join(out_dir, f"{part}.prop")
        with open(dst, "w", encoding="utf-8") as fh:
            fh.write(_rewrite_props(text, identity, part))
        paths[part] = dst
    return paths


def _wait_exec(container: str, timeout: int = 90) -> None:
    """Wait until ``docker exec`` can spawn a shell in the container."""
    import time
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _docker("exec", container, "sh", "-c", "true", check=False, timeout=15).returncode == 0:
            return
        time.sleep(0.4)
    raise FingerprintError(f"{container}: shell never became available")


def ensure_image(identity: DeviceIdentity, log=print,
                 base: Optional[str] = None) -> str:
    """Build (once) the derived image carrying ``identity``. Returns its tag.

    The prop files are rewritten **in place** inside a throwaway container and
    the result is committed. This matters: a Dockerfile ``COPY`` replaces the
    file (new inode, mode 0664, no SELinux label) and init then refuses to read
    it — the container boots with *no properties at all* and ``system_server``
    dies on ``derive_classpath``. ``cat > file`` truncates in place, keeping the
    stock inode/mode/label. Cost of the resulting layer: ~200 kB.
    """
    base = base or BASE_IMAGE
    tag = identity.image_tag_for(base)
    if _docker("image", "inspect", tag, check=False).returncode == 0:
        return tag
    # Images derived before the base-aware tag existed are still correct when
    # the base IS the default — reuse them instead of rebuilding (and forcing
    # another container recreate) on every upgrade.
    if base == BASE_IMAGE and _docker("image", "inspect", identity.image_tag,
                                      check=False).returncode == 0:
        return identity.image_tag

    paths = _render_props(identity)
    tmp = f"ig-fp-build-{identity.digest}"

    # /data is a tmpfs: boot writes to it must never reach the committed layer,
    # and a bind-mounted host dir fills with Android-owned files that the host
    # user cannot delete afterwards.
    _docker("rm", "-f", tmp, check=False)
    log(f"building identity image {tag} ({identity.brand} {identity.model})")
    _docker("run", "-d", "--name", tmp, "--privileged",
            "--security-opt", "label=disable",
            "--tmpfs", "/data:rw,size=4g", base)
    try:
        _wait_exec(tmp)
        for path, part in PROP_FILES:
            with open(paths[part], "rb") as fh:
                p = subprocess.run(["docker", "exec", "-i", tmp, "sh", "-c", f"cat > {path}"],
                                   stdin=fh, capture_output=True, timeout=120)
            if p.returncode != 0:
                raise FingerprintError(f"patching {path} failed: "
                                       f"{p.stderr.decode('utf-8', 'replace').strip()[:200]}")
        # /dev/tun -> /dev/net/tun at boot (WARP / any VpnService). /dev is a
        # container tmpfs, so the node only survives a start if init makes it:
        # emu.tun repairs images baked before this rc existed.
        from emu import realism as _realism_mod, tun as tunmod
        p = subprocess.run(["docker", "exec", "-i", tmp, "sh", "-c",
                            f"cat > {tunmod.TUN_RC_PATH}"],
                           input=tunmod.TUN_RC.encode(), capture_output=True, timeout=120)
        if p.returncode != 0:
            raise FingerprintError(f"patching {tunmod.TUN_RC_PATH} failed: "
                                   f"{p.stderr.decode('utf-8', 'replace').strip()[:200]}")
        pg = subprocess.run(["docker", "exec", "-i", tmp, "sh", "-c",
                             "cat > /vendor/bin/gpu_config.sh && chmod 755 /vendor/bin/gpu_config.sh"],
                            input=_realism_mod.GPU_CONFIG_SH.encode(), capture_output=True, timeout=120)
        if pg.returncode != 0:
            raise FingerprintError(f"patching /vendor/bin/gpu_config.sh failed: "
                                   f"{pg.stderr.decode('utf-8', 'replace').strip()[:200]}")
        _docker("stop", tmp, check=False)  # quiesce boot writes before committing
        # Record the base: a later repair must rebuild on the SAME flavour
        # (a GApps container repaired onto the stock base loses GMS).
        _docker("commit", "--change", f'LABEL ig.fp.base={base}',
                "--change", f'LABEL {tunmod.TUN_LABEL}=1',
                "--change", 'LABEL ig.gpu=1', tmp, tag, timeout=300)
    finally:
        _docker("rm", "-f", tmp, check=False)
    return tag



def _ports_in_use() -> Dict[int, str]:
    """adb port -> container name, including STOPPED containers.

    ``docker ps --format {{.Ports}}`` is empty for a stopped container, but the
    binding is kept and will collide the moment it is started again — which is
    exactly what ``Device.ensure_up`` does.
    """
    ids = _docker("ps", "-aq", check=False).stdout.split()
    if not ids:
        return {}
    out = _docker("inspect", "--format",
                  '{{.Name}} {{json .HostConfig.PortBindings}}', *ids, check=False).stdout
    used: Dict[int, str] = {}
    for line in out.splitlines():
        name, _, raw = line.partition(" ")
        try:
            bindings = json.loads(raw or "{}") or {}
        except ValueError:
            continue
        for binding in bindings.get("5555/tcp") or ():
            if binding.get("HostPort"):
                used[int(binding["HostPort"])] = name.lstrip("/")
    return used


def reserve_port(preferred: Optional[int] = None) -> int:
    used = _ports_in_use()
    if preferred:
        if preferred in used:
            raise FingerprintError(f"port {preferred} already used by {used[preferred]}")
        return preferred
    for port in range(ADB_PORT_BASE, ADB_PORT_MAX):
        if port not in used:
            return port
    raise FingerprintError(f"no free adb port in {ADB_PORT_BASE}-{ADB_PORT_MAX}")


def instance_name(seed: str) -> str:
    """docker name for a seed — lowercase, docker-safe, stable."""
    slug = re.sub(r"[^a-z0-9_.-]+", "-", seed.lower()).strip("-")
    return slug or f"ig-{hashlib.sha256(seed.encode()).hexdigest()[:8]}"


def _state(name: str) -> Optional[dict]:
    """Inspect a container into the small dict this module cares about."""
    if _docker("inspect", name, check=False).returncode != 0:
        return None
    raw = _docker("inspect", "--format",
                  "{{json .HostConfig.PortBindings}}|{{json .Config.Labels}}|"
                  "{{.Config.Image}}|{{range .HostConfig.Binds}}{{.}} {{end}}",
                  name).stdout.strip()
    ports, labels, image, binds = (raw.split("|", 3) + ["", "", "", ""])[:4]
    port = None
    try:
        for binding in (json.loads(ports or "{}") or {}).get("5555/tcp") or ():
            if binding.get("HostPort"):
                port = int(binding["HostPort"])
    except (ValueError, TypeError):
        pass
    try:
        labels = json.loads(labels or "{}") or {}
    except ValueError:
        labels = {}
    data = None
    for b in binds.split():
        host, _, target = b.rpartition(":")
        if target == "/data" and host:
            data = host
    return {"name": name, "port": port, "labels": labels, "image": image, "data": data}


def ensure_instance(seed: str, name: Optional[str] = None, port: Optional[int] = None,
                    data_dir: Optional[str] = None, start: bool = True,
                    base: Optional[str] = None, log=print) -> dict:
    """Create a container carrying a coherent identity. Idempotent.

    Returns ``{"name", "serial", "port", "image", "identity"}``. An existing
    container is returned untouched (use ``adopt`` to re-image it).
    """
    name = name or instance_name(seed)
    state = _state(name)
    if state:
        bound = state["port"] or ADB_PORT_BASE
        seed_label = state["labels"].get("ig.fp.seed") or name
        return {"name": name, "serial": f"localhost:{bound}", "port": bound,
                "image": state["image"], "identity": asdict(for_seed(seed_label)),
                "existed": True}

    identity = for_seed(seed)
    # `base` selects the flavour: redroid/redroid:13.0.0_mindthegapps ships GMS,
    # and a handset with no com.google.android.gms is itself a tell.
    image = ensure_image(identity, log=log, base=base)
    port = reserve_port(port)
    data_dir = data_dir or os.path.join(DATA_ROOT, name)
    os.makedirs(data_dir, exist_ok=True)

    net = ensure_network()
    dev_args, gpu_boot = _gpu_flags()
    run_args = ["run", "-d", "--name", name, "--privileged", "--security-opt", "label=disable",
                "--restart", "unless-stopped"]
    if net:
        run_args += ["--network", net]
    run_args += dev_args
    run_args += ["-p", f"{port}:5555", "-v", f"{data_dir}:/data",
                 # Docker's default MAC is 02:… (locally administered) — itself an
                 # emulator signal; derive a vendor-OUI one from the identity.
                 "--mac-address", mac_for(identity, "eth0"),
                 "--memory", "4g", "--cpus", "4",
                 "--label", f"ig.fp.seed={seed}",
                 "--label", f"ig.fp.model={identity.model}",
                 "--label", f"ig.fp.fingerprint={identity.fingerprint}",
                 image, *gpu_boot, *identity.boot_args]
    _docker(*run_args)
    if not start:
        _docker("stop", name, check=False)
    log(f"instance {name} -> {identity.brand} {identity.model} ({identity.fingerprint})")
    return {"name": name, "serial": f"localhost:{port}", "port": port,
            "image": image, "identity": asdict(identity), "existed": False}


def container_for_port(port: int) -> Optional[str]:
    """Container publishing ``port`` — the RUNNING one wins.

    ``_ports_in_use`` intentionally includes stopped containers (their binding
    still collides on restart), so it can hold several names for one port. Two
    containers published 5555 here, and the dict's last writer made
    ``container_for_port(5555)`` return a stopped ``cm-miner1`` — the identity
    gate then resolved the wrong container, found no profile, and **passed
    silently**. Never accept a stopped container when a live one answers.
    """
    port = int(port)
    ids = _docker("ps", check=False).stdout.split()  # running only
    if ids:
        fmt = ('{{.Name}} {{with index .HostConfig.PortBindings "5555/tcp"}}'
               '{{(index . 0).HostPort}}{{end}}')
        for line in _docker("inspect", "--format", fmt, *ids, check=False).stdout.splitlines():
            name, _, host_port = line.partition(" ")
            if host_port.strip() == str(port):
                return name.lstrip("/")
    return _ports_in_use().get(port)


def adopt(target: str, seed: Optional[str] = None, log=print) -> dict:
    """Re-image an existing container onto a fingerprint, keeping its /data.

    ``target`` is a container name or an ``adb`` serial (``localhost:5555``).
    Accounts already logged in survive: only the read-only prop layer changes.
    """
    if ":" in target:
        port = int(target.rsplit(":", 1)[-1])
        name = container_for_port(port)
        if not name:
            raise FingerprintError(f"no container publishes adb port {port}")
    else:
        name = target
        if _state(name) is None:
            raise FingerprintError(f"no such container: {name}")

    state = _state(name)
    port = state["port"] or ADB_PORT_BASE
    seed = seed or state["labels"].get("ig.fp.seed") or name
    identity = for_seed(seed)
    image = ensure_image(identity, log=log)

    if state["image"] == image:
        log(f"{name} already on {image}")
        return {"name": name, "serial": f"localhost:{port}", "image": image,
                "identity": asdict(identity), "existed": True}

    data_dir = state["data"] or os.path.join(DATA_ROOT, name)
    # Keep the container's MAC: a changed MAC is a device change, and the
    # address is already part of the identity ledger.
    old_mac = _docker("inspect", "-f", "{{.Config.MacAddress}}", name,
                      check=False).stdout.strip()
    log(f"adopting {name}: {state['image']} -> {image} (data kept at {data_dir})")
    net = ensure_network()
    dev_args, gpu_boot = _gpu_flags()
    _docker("rm", "-f", name)
    run_args = ["run", "-d", "--name", name, "--privileged", "--security-opt", "label=disable",
                "--restart", "unless-stopped"]
    if net:
        run_args += ["--network", net]
    run_args += dev_args
    run_args += ["-p", f"{port}:5555", "-v", f"{data_dir}:/data",
                 "--mac-address", old_mac if len(old_mac.split(":")) == 6 else mac_for(identity, "eth0"),
                 "--memory", "4g", "--cpus", "4",
                 "--label", f"ig.fp.seed={seed}",
                 "--label", f"ig.fp.model={identity.model}",
                 "--label", f"ig.fp.fingerprint={identity.fingerprint}",
                 image, *gpu_boot, *identity.boot_args]
    _docker(*run_args)
    return {"name": name, "serial": f"localhost:{port}", "image": image,
            "identity": asdict(identity), "existed": False}



def _base_for(name: str, image: str) -> str:
    """The Redroid base image this container's identity layer sits on."""
    for label in ("ig.fp.base", "emu.base"):
        val = _docker("image", "inspect", "-f",
                      f'{{{{index .Config.Labels "{label}"}}}}', image,
                      check=False).stdout.strip()
        if val and val != "<no value>":
            return val
    if str(image).startswith("redroid/"):
        return image
    return BASE_IMAGE


def repair(target: str, seed: Optional[str] = None, start: bool = True,
           base: Optional[str] = None, log=print) -> dict:
    """Rebuild a container onto its coherent identity, KEEPING /data and MAC.

    Why a full recreate and not a prop patch: the panel, the refresh rate and
    the baked prop matrix are fixed at ``docker run``. Containers created
    before catalogue v4 keep 720x1280@30 and the merge leftovers
    (``ro.board.platform=mt6833`` on a Pixel), which no live ``setprop`` can
    fix because they are read-only after boot.

    Identity source order: the dashboard profile (source of truth for its own
    containers) -> explicit ``seed`` -> the container's ``ig.fp.seed`` label.
    """
    state = _state(target)
    if state is None:
        raise FingerprintError(f"no such container: {target}")
    name = state["name"]
    prof = dashboard_profile(name)
    if prof:
        identity = from_profile(prof, name)
    else:
        identity = for_seed(seed or state["labels"].get("ig.fp.seed") or name)
    # Preserve what makes the device continuous: same /data (logged-in
    # accounts), same port, same MAC (a changed MAC is a device change).
    old_mac = _docker("inspect", "-f", "{{.Config.MacAddress}}", name,
                      check=False).stdout.strip()
    mem = _docker("inspect", "-f", "{{.HostConfig.Memory}}", name, check=False).stdout.strip()
    cpus = _docker("inspect", "-f", "{{.HostConfig.NanoCpus}}", name, check=False).stdout.strip()
    port = state["port"] or ADB_PORT_BASE
    data_dir = state["data"] or os.path.join(DATA_ROOT, name)

    if prof:
        # One source of truth: the profile must reflect what the device now
        # reports, otherwise the dashboard would re-bake the old fields.
        prof.setdefault("ids", {})["serialno"] = identity.serial
        pb = prof.setdefault("build", {})
        pb.update({
            "brand": identity.brand, "manufacturer": identity.manufacturer,
            "model": identity.model, "device": identity.device,
            "product": identity.product, "board": identity.board,
            "platform": identity.platform, "chipname": identity.chipname,
            "soc": identity.soc, "socManufacturer": identity.soc_manufacturer,
            "socModel": identity.soc_model, "bootloader": identity.bootloader,
            "baseband": identity.baseband,
            "fingerprint": identity.fingerprint,
            "description": identity.description,
            "buildId": identity.build_id, "displayId": identity.incremental,
            "securityPatch": identity.security_patch,
            "buildDate": identity.build_date,
            "firstApiLevel": identity.first_api_level,
            "vendorPatch": identity.vendor_patch,
            "width": identity.width, "height": identity.height,
            "dpi": identity.dpi, "fps": identity.fps,
            "gpu": identity.gpu, "macOui": list(identity.mac_oui),
        })
        try:
            with open(os.path.join(DATA_ROOT_PROFILES, f"{name}.json"), "w",
                      encoding="utf-8") as fh:
                json.dump(prof, fh, indent=2)
        except OSError as exc:
            log(f"profile write-back failed: {exc}")

    base = base or _base_for(name, state["image"])
    image = ensure_image(identity, log=log, base=base)
    current = _docker("inspect", "-f", "{{json .Config.Cmd}}", name,
                      check=False).stdout.strip()
    net_mode = _docker("inspect", "-f", "{{.HostConfig.NetworkMode}}", name,
                       check=False).stdout.strip()
    on_bridge = net_mode in ("", "default", "bridge")
    if state["image"] == image and all(a in current for a in identity.boot_args) and not on_bridge:
        # Already coherent: re-applying the live surface is enough. Recreating
        # anyway would churn 10 containers on every `repair-all`.
        from emu.adb import Device
        device = Device(f"localhost:{port}")
        ok = device.ensure_up(log=log) if start else False
        return {"name": name, "image": image, "port": port,
                "identity": asdict(identity), "started": ok, "unchanged": True}
    log(f"repairing {name}: {state['image']} -> {image} ({identity.model})")
    net = ensure_network() if on_bridge else net_mode
    dev_args, gpu_boot = _gpu_flags()
    _docker("rm", "-f", name, check=False)
    args = ["run", "-d", "--name", name, "--privileged",
            "--security-opt", "label=disable", "--restart", "unless-stopped"]
    if net:
        args += ["--network", net]
    args += dev_args
    args += ["-p", f"{port}:5555", "-v", f"{data_dir}:/data"]
    if old_mac and len(old_mac.split(":")) == 6:
        args += ["--mac-address", old_mac]
    else:
        args += ["--mac-address", mac_for(identity, "eth0")]
    if mem and mem.isdigit() and int(mem) > 0:
        args += ["--memory", f"{max(512, int(mem) // (1024 * 1024))}m"]
    if cpus and cpus.isdigit() and int(cpus) > 0:
        args += ["--cpus", str(max(1, int(cpus) // 1_000_000_000))]
    args += ["--label", f"ig.fp.seed={seed or name}",
             "--label", f"ig.fp.model={identity.model.replace(' ', '_')}",
             image, *gpu_boot, *identity.boot_args]
    _docker(*args, timeout=300)
    if not start:
        _docker("stop", name, check=False)
        return {"name": name, "image": image, "port": port,
                "identity": asdict(identity), "started": False}
    from emu.adb import Device  # local import: avoids a cycle at module load
    device = Device(f"localhost:{port}")
    # ensure_up() runs the same gate a cycle does: connect/start, identity
    # verify, then the realism surfaces. A container that is not ready yet is
    # reported, never silently accepted (a skipped check is a fail-open gate).
    if not device.ensure_up(log=log):
        log(f"{name}: recreated but not ready — apply realism later with "
            f"`python -m emu.realism apply localhost:{port}`")
    return {"name": name, "image": image, "port": port,
            "identity": asdict(identity), "started": True}


def repair_all(start: bool = True, base: Optional[str] = None,
               log=print) -> List[dict]:
    """Migrate every running/stopped container this module can identify."""
    ids = _docker("ps", "-aq", check=False).stdout.split()
    out: List[dict] = []
    for cid in ids:
        name = _docker("inspect", "-f", "{{.Name}}", cid, check=False).stdout.strip().lstrip("/")
        if not name or name.startswith("buildx_"):
            continue
        state = _state(name)
        if not state or not state.get("port"):
            continue  # not a Redroid instance (no published adb port)
        # Preserve the container's state: a stopped instance must not be
        # started just because it was migrated.
        running = _docker("inspect", "-f", "{{.State.Running}}", name,
                          check=False).stdout.strip() == "true"
        try:
            out.append(repair(name, start=start and running, base=base, log=log))
        except FingerprintError as exc:
            log(f"skip {name}: {exc}")
    return out


# --------------------------------------------------------------------------
# runtime state + verification
# --------------------------------------------------------------------------
def sim_props(sim: dict) -> Dict[str, str]:
    """SIM *identity* props from a dashboard profile's ``sim`` block.

    Scope is deliberate and narrow:

    * identity only — state, PLMN (numeric/alpha), country, ICCID, IMSI. That
      is what an inserted SIM contributes to ``getprop`` readers.
    * **no** ``gsm.operator.*`` (network registration) and **no**
      ``gsm.network.type``: the modem does not exist, so claiming a live
      network contradicts ``dumpsys telephony.registry`` (OUT_OF_SERVICE) and
      is a free detect — see ``emu/realism.py``.
    * **no** ``gsm.sim.line1`` / ``line1Number`` / ``ro.phone.number``: an
      MSISDN the modem cannot serve is worse than an empty one. Google's
      signup pre-fills the SIM number and then expects an SMS that will never
      arrive, and any caller with READ_PHONE_NUMBERS reads a dead number.

    This surface is cosmetic. ``TelephonyManager.getSimState()`` reads the
    modem (absent here) and keeps returning 0/no-subscription regardless;
    only a framework hook (Magisk + Zygisk + LSPosed) can make the two agree.
    """
    mcc = str(sim.get("mcc") or "")
    mnc = str(sim.get("mnc") or "")
    if not mcc or not mnc:
        return {}
    props = {
        "gsm.sim.state": str(sim.get("state") or "READY"),
        "gsm.sim.operator.numeric": mcc + mnc,
        "gsm.sim.operator.alpha": str(sim.get("operator") or ""),
        "gsm.sim.operator.iso-country": str(sim.get("iso") or "").lower(),
    }
    iccid = str(sim.get("iccid") or "")
    if iccid:
        props["gsm.sim.serial"] = iccid
    imsi = str(sim.get("imsi") or "")
    if imsi:
        props["gsm.sim.imsi"] = imsi
    return props


_COUNTRIES_CACHE: Optional[List[dict]] = None


def _load_countries() -> List[dict]:
    """Load the shared ``emu/countries.json`` country & carrier catalogue."""
    global _COUNTRIES_CACHE
    if _COUNTRIES_CACHE is None:
        with open(COUNTRIES_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        _COUNTRIES_CACHE = list(data.get("countries") or [])
    return _COUNTRIES_CACHE


def country_meta(target: str, carrier_id: str = "") -> Tuple[dict, dict]:
    """Resolve an ISO (``fr``), name (``France``), carrier id (``fr_org``) or MCC -> (country, carrier)."""
    key = str(target or "").strip().lower()
    countries = _load_countries()
    for c in countries:
        if str(c.get("iso", "")).lower() == key or str(c.get("name", "")).lower() == key:
            carriers = c.get("carriers") or []
            ca = next((x for x in carriers if x.get("id") == carrier_id), carriers[0]) if carriers else {}
            return c, ca
    for c in countries:
        for ca in (c.get("carriers") or []):
            cid = str(ca.get("id", "")).lower()
            if cid == key or cid.replace("_", "-") == key.replace("_", "-") or str(ca.get("mcc", "")) == key:
                return c, ca
    raise FingerprintError(f"unknown country/carrier target: {target!r}")


def _luhn_complete(body: str) -> str:
    """Compute the Luhn check digit for numeric string ``body``."""
    total = 0
    full = len(body) + 1
    for i, ch in enumerate(body):
        d = int(ch)
        if (full - i) % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return str((10 - (total % 10)) % 10)


def sim_for_country(target: str, seed: Optional[str] = None, carrier_id: str = "") -> dict:
    """Build a fully aligned ``{sim, locale, country}`` bundle from ``emu/countries.json``."""
    import random as _rnd
    c, ca = country_meta(target, carrier_id=carrier_id)
    rng = _rnd.Random(f"sim:{seed}:{c['iso']}:{ca.get('id','')}") if seed else _rnd.SystemRandom()

    def digits(n: int) -> str:
        return "".join(str(rng.randrange(10)) for _ in range(n))

    mcc = str(ca.get("mcc") or "310")
    mnc = str(ca.get("mnc") or "260")
    msin_len = max(8, min(10, 15 - len(mcc) - len(mnc)))
    msin = digits(msin_len)
    imsi = mcc + mnc + msin

    iin = re.sub(r"\D", "", str(ca.get("iin") or c.get("iccid_prefix") or "89"))[:10] or "89"
    iccid_body = iin + digits(max(1, 18 - len(iin)))
    iccid = iccid_body + _luhn_complete(iccid_body)

    pfxs = c.get("phone_prefixes") or []
    pfx = str(rng.choice(pfxs)) if pfxs else ""
    phone_len = int(c.get("phone_len") or 10)
    phone = f"{c.get('dial_code', '+1')}{pfx}{digits(max(4, phone_len - len(pfx)))}"

    return {
        "iso": c["iso"],
        "country": c.get("name"),
        "carrier_id": ca.get("id"),
        "sms_example": c.get("sms_example"),
        "sim": {
            "mcc": mcc,
            "mnc": mnc,
            "operator": ca.get("operator", ""),
            "network": ca.get("network", ""),
            "iso": c["iso"],
            "msin": msin,
            "imsi": imsi,
            "iccid": iccid,
            "phone": phone,
            "state": "READY",
            "networkType": "LTE",
        },
        "locale": {
            "locale": c.get("locale", "en-US"),
            "timezone": c.get("timezone", "America/New_York"),
        },
    }


def apply_country(target_instance, country_target: str, carrier_id: str = "",
                  seed: Optional[str] = None, apply_live: bool = True, log=print) -> dict:
    """Switch a container/device's SIM, phone, ICCID, IMSI, timezone & locale atomically."""
    from emu.adb import Device
    if isinstance(target_instance, str):
        if ":" in target_instance:
            dev = Device(target_instance)
            name = container_for_port(int(target_instance.rsplit(":", 1)[-1])) or target_instance
        else:
            name = target_instance
            st = _state(name) or {}
            port = st.get("port")
            dev = Device(f"localhost:{port}") if port else None
    else:
        dev = target_instance
        serial = getattr(dev, "serial", "")
        name = (container_for_port(int(serial.rsplit(":", 1)[-1])) if ":" in serial else None) or serial

    bundle = sim_for_country(country_target, seed=seed, carrier_id=carrier_id)
    prof = dashboard_profile(name) or {}
    prof["sim"] = bundle["sim"]
    prof["locale"] = bundle["locale"]
    os.makedirs(DATA_ROOT_PROFILES, exist_ok=True)
    pfile = os.path.join(DATA_ROOT_PROFILES, f"{name}.json")
    tmp = pfile + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(prof, fh, indent=2)
    os.replace(tmp, pfile)

    live_applied = False
    if apply_live and dev is not None and dev.connect():
        ident = from_profile(prof, name)
        apply_runtime(dev, ident, only_if_unset=True, log=log)
        tz = bundle["locale"]["timezone"]
        loc = bundle["locale"]["locale"]
        for cmd in (
            f"settings put global time_zone {shlex.quote(tz)}",
            f"setprop persist.sys.timezone {shlex.quote(tz)}",
            f"setprop persist.sys.locale {shlex.quote(loc)}",
            f"settings put system system_locales {shlex.quote(loc)}",
        ):
            dev.shell(cmd, timeout=12)
        try:
            from emu import realism
            realism.apply(dev, ident, log=log)
        except Exception as exc:  # noqa: BLE001
            log(f"realism: {exc}")
        live_applied = True
    return {"instance": name, "live_applied": live_applied, **bundle}


def apply_runtime(device, identity: DeviceIdentity, only_if_unset: bool = False,
                  log=print) -> None:
    """Props that cannot live in build.prop (stored in /data, per instance).

    ``only_if_unset`` keeps a container's identity stable: if the device already
    reports an ANDROID_ID we leave it alone, because changing it after apps have
    cached it is itself a device-change signal. SIM props are NOT gated by that:
    they are per-boot state that disappears with the container.
    """
    seeded = True
    if only_if_unset:
        code, current, _ = device.shell("settings get secure android_id", timeout=15)
        if code == 0 and current.strip() not in ("", "null"):
            seeded = False
    if seeded:
        model = shlex.quote(identity.model)
        cmds = [
            f"settings put secure android_id {identity.android_id}",
            f"settings put secure bluetooth_name {model}",
            f"settings put global device_name {model}",
            f"settings put system device_name {model}",
        ]
        for cmd in cmds:
            code, _, err = device.shell(cmd, timeout=15)
            if code != 0:
                log(f"runtime prop failed ({cmd.split()[0]}): {err.strip()[:100]}")
        log(f"android_id -> {identity.android_id}")

    # SIM identity is a runtime prop: it vanishes with the container, so it is
    # re-applied on every boot here (the dashboard path does the same through
    # server/emu/spoof.js liveCommands).
    sim = sim_props(identity.sim)
    if not sim:
        return
    applied, failed = 0, []
    for key, value in sim.items():
        code, _, err = device.shell(f"setprop {key} {shlex.quote(value)}", timeout=15)
        if code == 0:
            applied += 1
        else:
            failed.append(f"{key}: {err.strip()[:60]}")
    log(f"sim identity -> {applied}/{len(sim)} props"
        + (f" (failed: {'; '.join(failed)})" if failed else ""))



def dashboard_profile(name: str) -> Optional[dict]:
    """The dashboard's stored profile for ``name`` (``data/emu/profiles/*.json``).

    One identity source per container: the dashboard writes the profile and
    claims the identifiers, so the pipeline must read THAT instead of deriving
    a second, different device from the seed.
    """
    path = os.path.join(DATA_ROOT_PROFILES, f"{name}.json")
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def identity_for(device, name: Optional[str] = None) -> Optional[DeviceIdentity]:
    """Identity of a live device: dashboard profile first, then ``ig.fp.seed``."""
    serial = getattr(device, "serial", "")
    name = name or (container_for_port(int(serial.rsplit(":", 1)[-1]))
                    if ":" in serial else None)
    if not name:
        return None
    prof = dashboard_profile(name)
    if prof:
        return from_profile(prof, name)
    state = _state(name)
    seed = (state or {}).get("labels", {}).get("ig.fp.seed")
    return for_seed(seed) if seed else None


def ensure_identity(device, log=print) -> Optional[DeviceIdentity]:
    """Verify (first time only: provision) the container's identity.

    Identity source: the dashboard profile when the container has one (its
    labels use ``emu.*``, not ``ig.fp.seed`` — deriving from the seed there
    compared the live Pixel 6 against an unrelated catalogue entry and the
    gate failed open). Stock containers with neither are skipped.
    Set ``IG_FP_VERIFY=0`` to bypass.
    """
    if os.environ.get("IG_FP_VERIFY", "1") == "0":
        return None
    identity = identity_for(device)
    if identity is None:
        return None
    apply_runtime(device, identity, only_if_unset=True, log=log)
    verify(device, identity)
    log(f"fingerprint ok: {identity.brand} {identity.model}")
    # Device-realism surface props cannot express (kernel string, cpuinfo,
    # wlan0). Never fatal: a missing mount must not cost an account.
    try:
        from emu import realism
        realism.apply(device, identity, log=log)
    except Exception as exc:  # noqa: BLE001
        log(f"realism: {exc}")
    return identity



def read_identity(device) -> Dict[str, str]:
    """All props in ONE adb call (a per-key loop cost 10 x 15s on a busy box)."""
    code, out, _ = device.shell("getprop", timeout=45)
    live: Dict[str, str] = {}
    if code == 0:
        for line in out.splitlines():
            line = line.strip()
            if not line.startswith("[") or "]:" not in line:
                continue
            key, _, value = line[1:].partition("]: [")
            live[key.strip()] = value.rstrip("]").strip()
    code, value, _ = device.shell("settings get secure android_id", timeout=15)
    live["android_id"] = value.strip() if code == 0 else ""
    return live


# Values that betray the stock container. They must never survive on an
# instance that claims a physical identity.
_TELL_PATTERNS = ("redroid", "test-keys", "userdebug", "eng.", "goldfish", "qemu")
# Hardware facts this platform cannot fake; reported, never fatal.
_RESIDUAL_KEYS = ("ro.hardware", "ro.hardware.gralloc", "ro.hardware.egl",
                  "ro.boot.hardware", "ro.product.cpu.abilist")


def audit(live: Dict[str, str]) -> dict:
    """Score a live prop set: hard tells, soft residuals, consistency faults."""
    tells, residuals = [], []
    for key, value in live.items():
        low = str(value).lower()
        if key in _RESIDUAL_KEYS:
            if any(p in low for p in _TELL_PATTERNS):
                residuals.append(f"{key}={value}")
            continue
        if key.startswith(("ro.boot.redroid", "ro.redroid")):
            residuals.append(f"{key}={value}")
            continue
        for pat in _TELL_PATTERNS:
            if pat in low:
                tells.append(f"{key}={value}")
                break
    faults = []
    date, epoch = live.get("ro.build.date", ""), live.get("ro.build.date.utc", "")
    if date and epoch:
        want = _epoch(date)
        if want and want != epoch:
            faults.append(f"ro.build.date.utc={epoch} contradicts ro.build.date={date}")
        elif not want:
            faults.append(f"ro.build.date is unparseable: {date!r}")
    patch = live.get("ro.build.version.security_patch", "")
    built_epoch = _epoch(date) if date else ""
    if built_epoch and patch:
        import time as _t
        built_day = _t.strftime("%Y-%m-%d", _t.gmtime(int(built_epoch)))
        if patch > built_day:
            faults.append(f"security_patch {patch} is after build date {date}")
    models = {live.get(f"ro.product.{p}.model") for p in FP_PARTITIONS}
    models.discard(None)
    models.discard("")
    if len(models) > 1:
        faults.append(f"ro.product.<partition>.model disagree: {sorted(models)}")
    # Coherence surface — cheap checks an SDK runs before it trusts anything.
    if live:
        if not live.get("ro.product.first_api_level"):
            faults.append("ro.product.first_api_level missing (retail devices report it)")
        if not live.get("ro.vendor.build.security_patch"):
            faults.append("ro.vendor.build.security_patch missing")
        abi = live.get("ro.product.cpu.abi", "")
        if "x86" in abi or "x86" in live.get("ro.product.cpu.abilist", ""):
            faults.append(f"ABI {abi} is x86 on a handset fingerprint")
        if live.get("ro.debuggable") == "1" and live.get("ro.build.type") == "user":
            faults.append("ro.debuggable=1 on a user/release-keys build")
        host = live.get("net.hostname", "")
        if host.startswith("android-") and len(host) != len("android-") + 16:
            faults.append(f"net.hostname {host} is not android-<16 hex>")
    score = max(0, 100 - 25 * len(tells) - 5 * len(faults) - len(residuals))
    return {"score": score, "tells": tells, "faults": faults, "residuals": residuals}


def verify(device, identity: DeviceIdentity, strict_android_id: bool = False) -> Dict[str, str]:
    """Assert the live device is carrying ``identity``. Raises on any mismatch.

    Called after boot and before a cycle: submitting an account from a device
    that silently kept the stock ``redroid`` props is exactly the failure this
    module exists to prevent, so it fails loudly. The audit additionally rejects
    leaked stock markers anywhere in the prop set — a half-patched image (only
    /system/build.prop rewritten) looks correct in ``Build.MODEL`` yet still
    reports ``ro.product.vendor.model=redroid13_x86_64``.
    """
    live = read_identity(device)
    expected = {
        "ro.product.model": identity.model,
        "ro.product.brand": identity.brand,
        "ro.product.manufacturer": identity.manufacturer,
        "ro.product.device": identity.device,
        "ro.product.name": identity.product,
        "ro.build.fingerprint": identity.fingerprint,
        "ro.build.tags": identity.tags,
        "ro.build.type": identity.build_type,
        "ro.build.description": identity.description,
        "ro.build.flavor": identity.flavor,
        "ro.build.version.security_patch": identity.security_patch,
        "ro.build.date": identity.build_date,
        "ro.serialno": identity.serial,
    }
    for p in FP_PARTITIONS:
        expected[f"ro.product.{p}.model"] = identity.model
        expected[f"ro.{p}.build.fingerprint"] = identity.fingerprint
    # Coherence props added in catalogue v4. Tolerated when absent so images
    # baked before the upgrade keep working (the audit flags them and the next
    # bake/adopt fixes them); a WRONG value is still fatal.
    coherent = {
        "ro.product.board": identity.board,
        "ro.board.platform": identity.platform,
        "ro.chipname": identity.chipname,
        "ro.bootloader": identity.bootloader,
        "ro.product.first_api_level": identity.first_api_level,
        "ro.vendor.build.security_patch": identity.vendor_patch,
    }
    for k, want in coherent.items():
        if not want:
            continue
        got = live.get(k, "")
        if got and got != want:
            expected[k] = want
    if strict_android_id:
        expected["android_id"] = identity.android_id

    bad = {k: (expected[k], live.get(k, "")) for k in expected if live.get(k, "") != expected[k]}
    report = audit(live)
    if bad:
        detail = "; ".join(f"{k}: expected {e!r} got {g!r}" for k, (e, g) in bad.items())
        raise FingerprintError(f"fingerprint mismatch on {getattr(device, 'serial', '?')}: {detail}")
    if report["tells"]:
        raise FingerprintError(
            "stock identity leaked on %s: %s" % (getattr(device, "serial", "?"),
                                                 "; ".join(report["tells"][:6])))
    live["_audit"] = report
    return live


def wait_ready(device, timeout: int = BOOT_TIMEOUT, log=print) -> bool:
    """adb connect + wait for sys.boot_completed (non-fatal; returns success)."""
    import time
    deadline = time.time() + timeout
    while time.time() < deadline:
        if device.connect():
            code, out, _ = device.shell("getprop sys.boot_completed", timeout=10)
            if code == 0 and out.strip() == "1":
                return True
        time.sleep(4)
    log(f"{device.serial} did not boot in {timeout}s")
    return False


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def _print(obj) -> None:
    print(json.dumps(obj, indent=2, sort_keys=True))


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    from emu.adb import Device  # local import: CLI-only dependency

    ap = argparse.ArgumentParser(prog="python -m emu.fingerprint")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_new = sub.add_parser("new", help="create a container with a coherent identity")
    p_new.add_argument("seed", help="seed (container name / account id)")
    p_new.add_argument("--name")
    p_new.add_argument("--port", type=int)
    p_new.add_argument("--data-dir")
    p_new.add_argument("--no-start", action="store_true")

    p_adopt = sub.add_parser("adopt", help="re-image an existing container, keep /data")
    p_adopt.add_argument("target", help="container name or localhost:PORT serial")
    p_adopt.add_argument("--seed")

    p_img = sub.add_parser("image", help="build the identity image only")
    p_img.add_argument("seed")

    p_show = sub.add_parser("show", help="print the identity for a seed")
    p_show.add_argument("seed")

    p_ver = sub.add_parser("verify", help="verify a live device")
    p_ver.add_argument("serial")
    p_ver.add_argument("--seed", help="defaults to the container that owns the port")

    p_rep = sub.add_parser("repair", help="recreate onto the coherent identity (keeps /data)")
    p_rep.add_argument("target")
    p_rep.add_argument("--seed")
    p_rep.add_argument("--no-start", action="store_true")
    p_rep.add_argument("--base", help="Redroid base image (use one with GMS)")

    p_repall = sub.add_parser("repair-all", help="repair every container")
    p_repall.add_argument("--no-start", action="store_true")
    p_repall.add_argument("--base", help="Redroid base image (use one with GMS)")

    p_list = sub.add_parser("list", help="containers and their identities")

    p_apply = sub.add_parser("apply", help="apply runtime + SIM props to a live device (no reboot)")
    p_apply.add_argument("serial")

    p_cc = sub.add_parser("country", help="align SIM, phone, ICCID, IMSI, timezone & locale to a country/carrier")
    p_cc.add_argument("target", help="container name or adb serial (e.g. ig4 or localhost:5559)")
    p_cc.add_argument("country", help="ISO (fr), country name, or carrier preset (fr_org)")
    p_cc.add_argument("--carrier", default="")
    p_cc.add_argument("--no-live", action="store_true")

    args = ap.parse_args(argv)

    if args.cmd == "repair":
        _print(repair(args.target, seed=args.seed, start=not args.no_start,
                      base=args.base))
        return 0
    if args.cmd == "repair-all":
        _print(repair_all(start=not args.no_start, base=args.base))
        return 0
    if args.cmd == "new":
        _print(ensure_instance(args.seed, name=args.name, port=args.port,
                               data_dir=args.data_dir, start=not args.no_start))
        return 0

    if args.cmd == "adopt":
        _print(adopt(args.target, seed=args.seed))
        return 0

    if args.cmd == "image":
        _print({"seed": args.seed, "image": ensure_image(for_seed(args.seed))})
        return 0

    if args.cmd == "show":
        ident = for_seed(args.seed)
        payload = asdict(ident)
        payload.update(fingerprint=ident.fingerprint, image=ident.image_tag,
                       boot_args=ident.boot_args)
        _print(payload)
        return 0

    if args.cmd == "verify":
        port = int(args.serial.rsplit(":", 1)[-1])
        seed = args.seed or container_for_port(port) or args.serial
        ident = for_seed(seed)
        dev = Device(args.serial)
        if not wait_ready(dev):
            return 2
        _print(verify(dev, ident))
        return 0

    if args.cmd == "apply":
        dev = Device(args.serial)
        if not dev.connect():
            _print({"error": f"cannot reach {args.serial}"})
            return 2
        ident = identity_for(dev)
        if ident is None:
            _print({"error": "no identity (no dashboard profile and no ig.fp.seed label)"})
            return 2
        apply_runtime(dev, ident, only_if_unset=True, log=print)
        _print({"device": ident.key, "android_id": ident.android_id,
                "sim": sim_props(ident.sim)})
        return 0

    if args.cmd == "country":
        _print(apply_country(args.target, args.country, carrier_id=args.carrier,
                             apply_live=not args.no_live, log=print))
        return 0

    if args.cmd == "list":
        used = _ports_in_use()
        rows = []
        for port, name in sorted(used.items()):
            state = _state(name) or {}
            labels = state.get("labels") or {}
            image = state.get("image") or ""
            seed = labels.get("ig.fp.seed") or ""
            if image.startswith(IMAGE_PREFIX):
                model = labels.get("ig.fp.model") or for_seed(seed or name).model
            else:
                model = "(stock)"
            rows.append({"container": name, "serial": f"localhost:{port}",
                         "image": image, "seed": seed, "model": model})
        _print(rows)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
