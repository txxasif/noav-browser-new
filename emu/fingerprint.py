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
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional, Tuple

# Increment whenever identity_props() or the derivation changes: the image tag
# is a content hash, so without this an old cached image keeps being reused.
FP_VERSION = "3"

BASE_IMAGE = os.environ.get("IG_EMU_BASE_IMAGE", "redroid/redroid:13.0.0-latest")
IMAGE_PREFIX = os.environ.get("IG_EMU_IMAGE_PREFIX", "meta-ig-android")
DATA_ROOT = os.environ.get("IG_EMU_DATA_ROOT", os.path.expanduser("~/redroid-data"))
CACHE_ROOT = os.environ.get("IG_FP_CACHE",
                            os.path.expanduser("~/.cache/meta-creator/ig-fingerprint"))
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
_MODELS: Tuple[dict, ...] = (
    dict(brand="google", manufacturer="Google", device="panther", product="panther",
         model="Pixel 7", build_id="TQ3A.230805.001", incremental="10087126",
         soc_manufacturer="Google", soc_model="Tensor G2",
         date="Tue Aug  8 21:12:33 UTC 2023", patch="2023-08-05",
         width=1080, height=2400, dpi=420),
    dict(brand="google", manufacturer="Google", device="bluejay", product="bluejay",
         model="Pixel 6a", build_id="TQ3A.230805.001", incremental="10087126",
         soc_manufacturer="Google", soc_model="Tensor",
         date="Tue Aug  8 21:12:33 UTC 2023", patch="2023-08-05",
         width=1080, height=2400, dpi=420),
    dict(brand="google", manufacturer="Google", device="redfin", product="redfin",
         model="Pixel 5", build_id="TQ3A.230805.001", incremental="10087126",
         soc_manufacturer="Qualcomm", soc_model="SM7250",
         date="Tue Aug  8 21:12:33 UTC 2023", patch="2023-08-05",
         width=1080, height=2340, dpi=440),
    dict(brand="samsung", manufacturer="samsung", device="dm3q", product="dm3qxxx",
         model="SM-S918B", build_id="TP1A.220624.014", incremental="S918BXXS3AWF1",
         soc_manufacturer="Qualcomm", soc_model="SM8550",
         date="Mon Jun 26 04:11:07 KST 2023", patch="2023-06-01",
         width=1440, height=3088, dpi=500),
    dict(brand="samsung", manufacturer="samsung", device="a54x", product="a54xnsdx",
         model="SM-A546E", build_id="TP1A.220624.014", incremental="A546EXXS4AWF1",
         soc_manufacturer="samsung", soc_model="exynos1380",
         date="Mon Jun 26 05:02:41 KST 2023", patch="2023-06-01",
         width=1080, height=2340, dpi=405),
    dict(brand="samsung", manufacturer="samsung", device="a53x", product="a53xnsdx",
         model="SM-A536E", build_id="TP1A.220624.014", incremental="A536EXXS6CWF1",
         soc_manufacturer="samsung", soc_model="exynos1280",
         date="Mon Jun 12 06:33:19 KST 2023", patch="2023-06-01",
         width=1080, height=2400, dpi=405),
    dict(brand="Xiaomi", manufacturer="Xiaomi", device="fuxi", product="fuxi_global",
         model="2211133G", build_id="TKQ1.221114.001", incremental="V14.0.5.0.TMCMIXM",
         soc_manufacturer="Qualcomm", soc_model="SM8550",
         date="Thu Jul 20 18:41:52 CST 2023", patch="2023-07-01",
         width=1080, height=2400, dpi=440),
    dict(brand="Xiaomi", manufacturer="Xiaomi", device="spes", product="spes_global",
         model="2201117TY", build_id="TKQ1.221114.001", incremental="V14.0.2.0.TGCMIXM",
         soc_manufacturer="Qualcomm", soc_model="SM6225",
         date="Tue Jun 13 21:07:44 CST 2023", patch="2023-06-01",
         width=1080, height=2400, dpi=400),
    dict(brand="motorola", manufacturer="motorola", device="dubai", product="dubai",
         model="moto g stylus 5G (2022)", build_id="T1SJS33.25-52-9", incremental="55",
         soc_manufacturer="Qualcomm", soc_model="SM6375",
         date="Wed Jul  5 12:26:51 CDT 2023", patch="2023-07-01",
         width=1080, height=2460, dpi=400),
    dict(brand="OnePlus", manufacturer="OnePlus", device="larry", product="larry",
         model="CPH2465", build_id="TP1A.220905.001", incremental="4bf4ea5d0a",
         soc_manufacturer="Qualcomm", soc_model="SM6375",
         date="Fri Aug 18 03:22:15 CST 2023", patch="2023-08-01",
         width=1080, height=2400, dpi=409),
)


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
                             self.security_patch, self.host, self.build_user))
        return hashlib.sha256(material.encode()).hexdigest()[:12]

    @property
    def image_tag(self) -> str:
        return f"{IMAGE_PREFIX}:{self.digest}"

    @property
    def boot_args(self) -> List[str]:
        return [f"androidboot.redroid_width={self.width}",
                f"androidboot.redroid_height={self.height}",
                f"androidboot.redroid_dpi={self.dpi}",
                "androidboot.redroid_fps=30",
                # without this ro.boot.serialno is empty on a device that
                # otherwise reports a serial — a free inconsistency
                f"androidboot.serialno={self.serial}"]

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
        }


def _h(seed: str, salt: str) -> bytes:
    return hashlib.sha256(f"{seed}|{salt}".encode()).digest()


# Serial formats real devices actually report. A 16-hex-digit serial on a
# Samsung (which ships R58M…) is a cheap inconsistency to spot.
_SERIAL_ALPHABET = "0123456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # no I/O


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
        # these vendors commonly report an 8-char lowercase hex serial
        return raw[:8].hex()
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
    )


# --------------------------------------------------------------------------
# docker helpers
# --------------------------------------------------------------------------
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
    }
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


def ensure_image(identity: DeviceIdentity, log=print) -> str:
    """Build (once) the derived image carrying ``identity``. Returns its tag.

    The prop files are rewritten **in place** inside a throwaway container and
    the result is committed. This matters: a Dockerfile ``COPY`` replaces the
    file (new inode, mode 0664, no SELinux label) and init then refuses to read
    it — the container boots with *no properties at all* and ``system_server``
    dies on ``derive_classpath``. ``cat > file`` truncates in place, keeping the
    stock inode/mode/label. Cost of the resulting layer: ~200 kB.
    """
    tag = identity.image_tag
    if _docker("image", "inspect", tag, check=False).returncode == 0:
        return tag

    paths = _render_props(identity)
    tmp = f"ig-fp-build-{identity.digest}"

    # /data is a tmpfs: boot writes to it must never reach the committed layer,
    # and a bind-mounted host dir fills with Android-owned files that the host
    # user cannot delete afterwards.
    _docker("rm", "-f", tmp, check=False)
    log(f"building identity image {tag} ({identity.brand} {identity.model})")
    _docker("run", "-d", "--name", tmp, "--privileged",
            "--security-opt", "label=disable",
            "--tmpfs", "/data:rw,size=4g", BASE_IMAGE)
    try:
        _wait_exec(tmp)
        for path, part in PROP_FILES:
            with open(paths[part], "rb") as fh:
                p = subprocess.run(["docker", "exec", "-i", tmp, "sh", "-c", f"cat > {path}"],
                                   stdin=fh, capture_output=True, timeout=120)
            if p.returncode != 0:
                raise FingerprintError(f"patching {path} failed: "
                                       f"{p.stderr.decode('utf-8', 'replace').strip()[:200]}")
        _docker("stop", tmp, check=False)  # quiesce boot writes before committing
        _docker("commit", tmp, tag, timeout=300)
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
                    log=print) -> dict:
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
    image = ensure_image(identity, log=log)
    port = reserve_port(port)
    data_dir = data_dir or os.path.join(DATA_ROOT, name)
    os.makedirs(data_dir, exist_ok=True)

    _docker("run", "-d", "--name", name, "--privileged", "--security-opt", "label=disable",
            "--restart", "unless-stopped",
            "-p", f"{port}:5555", "-v", f"{data_dir}:/data",
            "--memory", "4g", "--cpus", "4",
            "--label", f"ig.fp.seed={seed}",
            "--label", f"ig.fp.model={identity.model}",
            "--label", f"ig.fp.fingerprint={identity.fingerprint}",
            image, *identity.boot_args)
    if not start:
        _docker("stop", name, check=False)
    log(f"instance {name} -> {identity.brand} {identity.model} ({identity.fingerprint})")
    return {"name": name, "serial": f"localhost:{port}", "port": port,
            "image": image, "identity": asdict(identity), "existed": False}


def container_for_port(port: int) -> Optional[str]:
    return _ports_in_use().get(int(port))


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
    log(f"adopting {name}: {state['image']} -> {image} (data kept at {data_dir})")
    _docker("rm", "-f", name)
    _docker("run", "-d", "--name", name, "--privileged", "--security-opt", "label=disable",
            "--restart", "unless-stopped",
            "-p", f"{port}:5555", "-v", f"{data_dir}:/data",
            "--memory", "4g", "--cpus", "4",
            "--label", f"ig.fp.seed={seed}",
            "--label", f"ig.fp.model={identity.model}",
            "--label", f"ig.fp.fingerprint={identity.fingerprint}",
            image, *identity.boot_args)
    return {"name": name, "serial": f"localhost:{port}", "image": image,
            "identity": asdict(identity), "existed": False}



# --------------------------------------------------------------------------
# runtime state + verification
# --------------------------------------------------------------------------
def apply_runtime(device, identity: DeviceIdentity, only_if_unset: bool = False,
                  log=print) -> None:
    """Props that cannot live in build.prop (stored in /data, per instance).

    ``only_if_unset`` keeps a container's identity stable: if the device already
    reports an ANDROID_ID we leave it alone, because changing it after apps have
    cached it is itself a device-change signal.
    """
    if only_if_unset:
        code, current, _ = device.shell("settings get secure android_id", timeout=15)
        if code == 0 and current.strip() not in ("", "null"):
            return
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


def ensure_identity(device, log=print) -> None:
    """Verify (first time only: provision) the container's identity.

    Resolves the owning container through the published adb port and its
    ``ig.fp.seed`` label. Stock containers carry no label and are skipped, so
    this is a no-op until an instance is created/adopted through this module.
    Set ``IG_FP_VERIFY=0`` to bypass.
    """
    if os.environ.get("IG_FP_VERIFY", "1") == "0":
        return
    serial = getattr(device, "serial", "")
    if ":" not in serial:
        return
    name = container_for_port(int(serial.rsplit(":", 1)[-1]))
    if not name:
        return
    state = _state(name)
    seed = (state or {}).get("labels", {}).get("ig.fp.seed")
    if not seed:
        return
    identity = for_seed(seed)
    apply_runtime(device, identity, only_if_unset=True, log=log)
    verify(device, identity)
    log(f"fingerprint ok: {identity.brand} {identity.model}")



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

    p_list = sub.add_parser("list", help="containers and their identities")

    args = ap.parse_args(argv)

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
