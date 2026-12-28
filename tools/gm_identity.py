#!/usr/bin/env python3
"""gm_identity.py — bake a coherent device identity into a Genymotion (QEMU) VM.

Genymotion 3.3 ships an AOSP-13 GSI on a GPT disk:
    p1  BIOS boot (GRUB)          p2  ext2 /boot
    p3  ext2  kernel + ramdisk + /cmdline   <-- ro.boot.* come from here
    p4  ext4  the whole Android root (system/ vendor/ product/ odm/ ...)

Stock props are four emulator signals deep:
    ro.product.model = Phone / manufacturer = Genymobile / brand = Genymotion
    ro.build.fingerprint = google/vbox86p/vbox86p:13/...:user/release-keys,p1
    ro.genymotion.*, ro.genyd.caps.*, persist.genymotion.*, androVM.*
    ro.product.<p>.model.geny-def = "Genymotion 'Phone' version"   <-- restore
        defaults; com.genymotion.systempatcher re-applies these at boot, so a
        patch that skips the *.geny-def mirrors is reverted on the next start.

This tool materialises the VM's system image (flattening any qcow2 backing
chain so each VM can hold its own identity), rewrites the prop files in place
(keeping inode, mode and the security.selinux xattr — a plain `write` without
them makes init skip the file entirely), appends verified-boot args to the
boot cmdline, and repacks the qcow2.

    python tools/gm_identity.py list
    python tools/gm_identity.py show --seed farm-01
    python tools/gm_identity.py apply --vm "Genymotion Phone_1" --seed farm-01
    python tools/gm_identity.py apply --vm "Genymotion Phone_1" --seed farm-01 --boot
    python tools/gm_identity.py verify --vm "Genymotion Phone_1"
    python tools/gm_identity.py restore --vm "Genymotion Phone_1"

Residuals that CANNOT be removed from the image (they select HALs):
    ro.hardware / ro.board.platform = vbox86, ro.kernel.qemu = 1,
    ro.hardware.egl = emulation, gralloc/hwcomposer/vulkan = ranchu,
    ro.build.selinux permissive, no TEE (software keymaster), 0 sensors.
    See `residuals` in the printed report.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

GM_HOME = Path(os.environ.get("GENYMOTION_HOME", "~/.Genymobile/Genymotion")).expanduser()
HERE = Path(__file__).resolve().parent
REPO = HERE.parent
CATALOGUE = REPO / "emu" / "devices.json"
WORK = Path(os.environ.get("GM_WORK", "~/.cache/gm_identity")).expanduser()

PART_NAMES = ("system", "vendor", "product", "system_ext", "odm", "odm_dlkm",
              "system_dlkm", "vendor_dlkm")

# Prop files that exist in a Genymotion GSI. /product and /system_ext have no
# build.prop here; /odm is a symlink to /vendor/odm.
PROP_FILES = ("/system/build.prop", "/vendor/build.prop", "/vendor/odm/etc/build.prop")

# Keys that exist only because this is Genymotion.
#
# DO NOT add ro.genyd.caps.* / ro.genymotion.* / persist.genymotion.* here.
# Verified the hard way: genyd is the guest daemon behind the SIM, sensors,
# battery, GPS, fingerprint and systempatcher "modules". It reads
# ro.genyd.caps.* at start-up; without them it exits, the Player then sits in
# `Wait for sensors module... / Wait for systempatcher module...` forever and
# adb reports the device `offline` (adbd is up, zygote never completes).
# Those keys are functional, not identity — they stay. The identity tells that
# actually matter (model/brand/manufacturer/fingerprint/description/host/user/
# serial/bootloader/first_api_level/hardware.fingerprint + the *.geny-def
# restore mirrors) are overwritten by prop_matrix() instead.
GM_SCRUB = re.compile(r"^(androVM\..*|persist\.androVM\..*|qemu\.sf\..*)$")

# Restore-default mirrors written by post_process_props.py; systempatcher
# re-applies them, so they must carry the identity too.
GENY_DEF = re.compile(r"^(.+)\.geny-def$")


# --------------------------------------------------------------------- shell
def sh(*args: str, check: bool = True, quiet: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(args, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} -> {r.returncode}\n{r.stdout}\n{r.stderr}")
    return r


def log(msg: str) -> None:
    print(msg, flush=True)


# ----------------------------------------------------------------- catalogue
def load_catalogue() -> Tuple[List[dict], Dict[str, dict]]:
    data = json.loads(CATALOGUE.read_text(encoding="utf-8"))
    return data["devices"], data["socs"]


def _pick(seed: str, devices: List[dict]) -> dict:
    h = hashlib.sha256(seed.encode()).digest()
    return devices[int.from_bytes(h[:4], "big") % len(devices)]


def _hex(seed: str, salt: str, n: int) -> str:
    return hashlib.sha256(f"{seed}|{salt}".encode()).hexdigest()[:n]


def identity_for(seed: str) -> Dict[str, str]:
    devices, socs = load_catalogue()
    d = _pick(seed, devices)
    soc = socs.get(d["soc"], {})
    host = soc.get("build_host", "abfarm-release")
    build_user = "android-build"
    inc = d["incremental"]
    fp = (f"{d['brand']}/{d['product']}/{d['device']}:13/{d['build_id']}/{inc}:"
          f"user/release-keys")
    serial = "".join(c for c in _hex(seed, "serial", 16).upper() if c.isalnum())[:14]
    return {
        "brand": d["brand"],
        "manufacturer": d["manufacturer"],
        "model": d["model"],
        "device": d["device"],
        "product": d["product"],
        "board": d["board"],
        "platform": d["platform"],
        "chipname": d["chipname"],
        "soc_manufacturer": d["soc_manufacturer"],
        "soc_model": d["soc_model"],
        "bootloader": d["bootloader"],
        "baseband": d["baseband"],
        "build_id": d["build_id"],
        "incremental": inc,
        "date": d["date"],
        "patch": d["patch"],
        "vendor_patch": d["vendor_patch"],
        "first_api_level": d["first_api_level"],
        "fingerprint": fp,
        "description": f"{d['device']}-user 13 {d['build_id']} {inc} release-keys",
        "flavor": f"{d['device']}-user",
        "build_host": host,
        "build_user": build_user,
        "serial": serial,
    }


def prop_matrix(ident: Dict[str, str]) -> Dict[str, str]:
    """Every key the image must carry. Unscoped keys win only if no higher
    partition declares them, so the per-partition mirrors are written too."""
    m: Dict[str, str] = {
        "ro.build.id": ident["build_id"],
        "ro.build.display.id": ident["build_id"],
        "ro.build.version.incremental": ident["incremental"],
        "ro.build.version.security_patch": ident["patch"],
        "ro.build.fingerprint": ident["fingerprint"],
        "ro.build.description": ident["description"],
        "ro.build.flavor": ident["flavor"],
        "ro.build.type": "user",
        "ro.build.tags": "release-keys",
        "ro.build.user": ident["build_user"],
        "ro.build.host": ident["build_host"],
        "ro.build.product": ident["device"],
        "ro.build.date": ident["date"],
        "ro.product.brand": ident["brand"],
        "ro.product.manufacturer": ident["manufacturer"],
        "ro.product.device": ident["device"],
        "ro.product.name": ident["product"],
        "ro.product.model": ident["model"],
        "ro.product.board": ident["board"],
        "ro.build.board": ident["board"],
        "ro.board.platform": ident["platform"],
        "ro.chipname": ident["chipname"],
        "ro.hardware.chipname": ident["chipname"],
        "ro.soc.manufacturer": ident["soc_manufacturer"],
        "ro.soc.model": ident["soc_model"],
        "ro.bootloader": ident["bootloader"],
        "ro.baseband": ident["baseband"],
        "ro.product.first_api_level": ident["first_api_level"],
        "ro.vendor.build.security_patch": ident["vendor_patch"],
        "ro.serialno": ident["serial"],
        "ro.hardware.fingerprint": "goodix_fp",
        "ro.bootimage.build.fingerprint": ident["fingerprint"],
        "ro.bootimage.build.tags": "release-keys",
    }
    for p in PART_NAMES:
        m[f"ro.product.{p}.brand"] = ident["brand"]
        m[f"ro.product.{p}.manufacturer"] = ident["manufacturer"]
        m[f"ro.product.{p}.device"] = ident["device"]
        m[f"ro.product.{p}.name"] = ident["product"]
        m[f"ro.product.{p}.model"] = ident["model"]
        m[f"ro.{p}.build.fingerprint"] = ident["fingerprint"]
        m[f"ro.{p}.build.tags"] = "release-keys"
        m[f"ro.{p}.build.type"] = "user"
        m[f"ro.{p}.build.id"] = ident["build_id"]
        m[f"ro.{p}.build.version.incremental"] = ident["incremental"]
        m[f"ro.{p}.build.product"] = ident["device"]
        m[f"ro.{p}.build.date"] = ident["date"]
    return m


# ------------------------------------------------------------------- qcow2
def vm_dir(name: str) -> Path:
    p = GM_HOME / "deployed" / name
    if not p.is_dir():
        raise SystemExit(f"no such VM: {p}")
    return p


def list_vms() -> List[str]:
    d = GM_HOME / "deployed"
    return sorted(p.name for p in d.iterdir() if (p / "system.qcow2").exists()) if d.is_dir() else []


def gpt_partitions(raw: Path) -> List[Tuple[int, int, int]]:
    """[(index, start_lba, sectors)] from the primary GPT at LBA 1."""
    with raw.open("rb") as fh:
        fh.seek(512)
        hdr = fh.read(92)
        if hdr[:8] != b"EFI PART":
            raise RuntimeError(f"{raw}: no GPT header")
        part_lba = struct.unpack_from("<Q", hdr, 72)[0]
        count = struct.unpack_from("<I", hdr, 80)[0]
        esize = struct.unpack_from("<I", hdr, 84)[0]
        fh.seek(part_lba * 512)
        table = fh.read(count * esize)
    out = []
    for i in range(count):
        e = table[i * esize:(i + 1) * esize]
        if not any(e[:16]):
            continue
        start, end = struct.unpack_from("<QQ", e, 32)
        out.append((i + 1, start, end - start + 1))
    return out


def materialise(vm: str) -> Tuple[Path, Path]:
    """Flatten the VM's system.qcow2 (backing chain included) -> standalone."""
    WORK.mkdir(parents=True, exist_ok=True)
    src = vm_dir(vm) / "system.qcow2"
    flat = WORK / f"{vm.replace(' ', '_')}.qcow2"
    raw = WORK / f"{vm.replace(' ', '_')}.raw"
    log(f"[1/6] flatten {src} -> {flat.name}")
    sh("qemu-img", "convert", "-O", "qcow2", str(src), str(flat))
    log(f"[2/6] qcow2 -> raw")
    sh("qemu-img", "convert", "-O", "raw", str(flat), str(raw))
    return flat, raw


def slice_partition(raw: Path, start: int, sectors: int, out: Path) -> Path:
    if out.exists():
        out.unlink()
    sh("dd", f"if={raw}", f"of={out}", "bs=512", f"skip={start}",
       f"count={sectors}", "status=none")
    return out


def splice_partition(raw: Path, start: int, img: Path) -> None:
    sh("dd", f"if={img}", f"of={raw}", "bs=512", f"seek={start}",
       "conv=notrunc", "status=none")


# ----------------------------------------------------------------- debugfs
def dbg(img: Path, request: str, write: bool = False) -> str:
    args = ["debugfs"] + (["-w"] if write else []) + ["-R", request, str(img)]
    r = subprocess.run(args, capture_output=True)
    return r.stdout.decode("utf-8", "replace").replace("\x00", "")


def read_file(img: Path, path: str) -> Optional[str]:
    txt = dbg(img, f"cat {path}")
    if "File not found" in txt or not txt.strip():
        return None
    return txt


def file_attrs(img: Path, path: str) -> Dict[str, str]:
    st = dbg(img, f"stat {path}")
    mode = re.search(r"Mode:\s+(\d+)", st)
    uid = re.search(r"User:\s+(\d+)", st)
    gid = re.search(r"Group:\s+(\d+)", st)
    ea_raw = dbg(img, f"ea_list {path}")
    ea = re.search(r'security\.selinux \(\d+\) = "([^"]*)"', ea_raw)
    return {
        "mode": mode.group(1) if mode else "0600",
        "uid": uid.group(1) if uid else "0",
        "gid": gid.group(1) if gid else "0",
        "selinux": ea.group(1).replace("\\000", "") if ea else "",
    }


def write_file(img: Path, path: str, text: str, attrs: Dict[str, str]) -> None:
    tmp = WORK / ("inject_" + Path(path).name)
    tmp.write_text(text, encoding="utf-8")
    dbg(img, f"rm {path}", write=True)
    dbg(img, f"write {tmp} {path}", write=True)
    # Leading "0" is required so debugfs parses octal (without it, "100600" is
    # read as decimal > 65535 and silently ignored). OR in S_IFREG (0100000) so
    # the inode stays a regular file.
    regular_mode = 0o100000 | int(attrs["mode"], 8)
    dbg(img, f"sif {path} mode 0{regular_mode:o}", write=True)
    dbg(img, f"sif {path} uid {attrs['uid']}", write=True)
    dbg(img, f"sif {path} gid {attrs['gid']}", write=True)
    if attrs.get("selinux"):
        lab = WORK / "selinux.bin"
        lab.write_bytes(attrs["selinux"].encode() + b"\x00")
        dbg(img, f"ea_set -f {lab} {path} security.selinux", write=True)


def rewrite_props(text: str, ident: Dict[str, str], part: str) -> Tuple[str, List[str]]:
    matrix = prop_matrix(ident)
    out: List[str] = []
    dropped: List[str] = []
    seen = set()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            out.append(line)
            continue
        key = stripped.split("=", 1)[0].strip()
        if GM_SCRUB.match(key):
            dropped.append(key)
            continue
        gd = GENY_DEF.match(key)
        if gd:
            base = gd.group(1)
            if base in matrix:
                out.append(f"{key}={matrix[base]}")
                seen.add(base)
                continue
            if base.startswith("ro.build.display.id"):
                out.append(f"{key}={ident['build_id']}")
                continue
        if key in matrix:
            out.append(f"{key}={matrix[key]}")
            seen.add(key)
            continue
        out.append(line)
    if part == "system":
        for k, v in matrix.items():
            if k not in seen:
                out.append(f"{k}={v}")
    return "\n".join(out) + "\n", dropped


# ------------------------------------------------------------------ cmdline
BOOT_ARGS = (
    "androidboot.verifiedbootstate=green",
    "androidboot.flash.locked=1",
    "androidboot.veritymode=enforcing",
    "androidboot.warranty_bit=0",
)


def patch_cmdline_partition(img: Path, ident: Dict[str, str]) -> Optional[str]:
    txt = read_file(img, "/cmdline")
    if txt is None:
        return None
    line = txt.strip()
    args = line.split()
    have = {a.split("=", 1)[0] for a in args}
    for a in BOOT_ARGS:
        if a.split("=", 1)[0] not in have:
            args.append(a)
    if "androidboot.serialno" not in have:
        args.append(f"androidboot.serialno={ident['serial']}")
    if "androidboot.bootloader" not in have:
        args.append(f"androidboot.bootloader={ident['bootloader']}")
    new = " ".join(args) + "\n"
    attrs = file_attrs(img, "/cmdline")
    write_file(img, "/cmdline", new, attrs)
    return new


# ------------------------------------------------------------------ verify
def verify(vm: str, serial_override: Optional[str] = None) -> dict:
    serial = serial_override or adb_serial_for(vm)
    if not serial:
        raise SystemExit(f"{vm}: not visible to adb (pass --serial 127.0.0.1:PORT)")
    props = {}
    for key in ("ro.product.model", "ro.product.manufacturer", "ro.product.brand",
                "ro.build.fingerprint", "ro.build.host", "ro.boot.verifiedbootstate",
                "ro.boot.flash.locked", "ro.serialno", "ro.hardware.fingerprint",
                "ro.genymotion.version", "ro.hardware", "ro.board.platform",
                "ro.kernel.qemu"):
        props[key] = sh("adb", "-s", serial, "shell", f"getprop {key}").stdout.strip()
    return {"serial": serial, "props": props}


def adb_serial_for(vm: str) -> Optional[str]:
    out = sh("adb", "devices").stdout
    for line in out.splitlines()[1:]:
        if not line.strip() or "\t" not in line:
            continue
        ser = line.split("\t")[0].strip()
        model = sh("adb", "-s", ser, "shell", "getprop ro.product.model", check=False).stdout.strip()
        host = sh("adb", "-s", ser, "shell", "getprop ro.build.host", check=False).stdout.strip()
        if vm in (model, host):
            return ser
    return None


# -------------------------------------------------------------------- main
def cmd_list(_a) -> int:
    for name in list_vms():
        d = vm_dir(name)
        q = d / "system.qcow2"
        info = sh("qemu-img", "info", "--output=json", str(q), check=False).stdout
        backing = ""
        try:
            backing = json.loads(info).get("backing-filename", "") or ""
        except Exception:
            pass
        log(f"{name:<24} {q.stat().st_size/1e6:8.1f} MB"
            f"{'  (overlay -> ' + Path(backing).name + ')' if backing else '  (standalone)'}")
    return 0


def cmd_show(a) -> int:
    ident = identity_for(a.seed or "farm-01")
    log(json.dumps(ident, indent=2))
    return 0


def cmd_apply(a) -> int:
    vm = a.vm
    seed = a.seed or vm
    ident = identity_for(seed)
    d = vm_dir(vm)
    backup = d / "system.qcow2.pre-identity"
    if backup.exists() and not a.force:
        raise SystemExit(f"{backup} exists — refusing to overwrite (use --force)")
    log(f"identity seed={seed!r} -> {ident['manufacturer']} {ident['model']} "
        f"({ident['device']})")
    if a.dry_run:
        log(json.dumps(prop_matrix(ident), indent=2)[:2000])
        return 0

    flat, raw = materialise(vm)
    parts = gpt_partitions(raw)
    big = max(parts, key=lambda p: p[2])
    log(f"[3/6] system partition = p{big[0]} @ {big[1]} (+{big[2]} sectors)")
    ext4 = slice_partition(raw, big[1], big[2], WORK / "sys.ext4")

    for path in PROP_FILES:
        txt = read_file(ext4, path)
        if txt is None:
            log(f"      skip {path} (absent)")
            continue
        attrs = file_attrs(ext4, path)
        new, dropped = rewrite_props(txt, ident, path.split("/")[1])
        write_file(ext4, path, new, attrs)
        log(f"      patched {path} (mode {attrs['mode']}, -{len(dropped)} genymotion keys)")

    for idx, start, sectors in parts:
        if (idx, start, sectors) == big:
            continue
        if sectors > 200000:
            continue
        small = slice_partition(raw, start, sectors, WORK / f"p{idx}.img")
        new_cmd = patch_cmdline_partition(small, ident)
        if new_cmd:
            splice_partition(raw, start, small)
            log(f"[4/6] cmdline (p{idx}) -> {new_cmd.strip()[:120]}")

    log("[5/6] splice system partition back")
    splice_partition(raw, big[1], ext4)
    log("[6/6] repack qcow2")
    out = WORK / f"{vm.replace(' ', '_')}.patched.qcow2"
    sh("qemu-img", "convert", "-O", "qcow2", str(raw), str(out))
    sh("qemu-img", "check", str(out), check=False)

    shutil.copy2(d / "system.qcow2", backup)
    shutil.copy2(out, d / "system.qcow2")
    log(f"      installed {d/'system.qcow2'} (backup: {backup.name})")
    log("residuals: ro.hardware/ro.board.platform=vbox86, ro.kernel.qemu=1, "
        "EGL/gralloc ranchu, no TEE, 0 sensors, selinux permissive")
    if a.boot:
        log("booting…")
        sh("gmtool", "admin", "start", vm, check=False)
        time.sleep(a.boot_wait)
        log(json.dumps(verify(vm), indent=2))
    return 0


def cmd_verify(a) -> int:
    log(json.dumps(verify(a.vm, a.serial), indent=2))
    return 0


def cmd_restore(a) -> int:
    d = vm_dir(a.vm)
    backup = d / "system.qcow2.pre-identity"
    if not backup.exists():
        raise SystemExit(f"no backup at {backup}")
    shutil.copy2(backup, d / "system.qcow2")
    log(f"restored {d/'system.qcow2'} from {backup.name}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("list", help="VMs + whether their system image is standalone")
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("show", help="print the identity a seed produces")
    s.add_argument("--seed", default="farm-01")
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("apply", help="bake the identity into a VM's system image")
    s.add_argument("--vm", required=True)
    s.add_argument("--seed")
    s.add_argument("--boot", action="store_true", help="start the VM and print props")
    s.add_argument("--boot-wait", type=int, default=45)
    s.add_argument("--force", action="store_true")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_apply)

    s = sub.add_parser("verify", help="read the live props back")
    s.add_argument("--vm", required=True)
    s.add_argument("--serial", help="adb serial, e.g. 127.0.0.1:6562")
    s.set_defaults(func=cmd_verify)

    s = sub.add_parser("restore", help="put the pre-patch image back")
    s.add_argument("--vm", required=True)
    s.set_defaults(func=cmd_restore)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
