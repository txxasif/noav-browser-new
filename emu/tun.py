"""emu.tun — keep /dev/tun alive inside a Redroid container (WARP / any VpnService).

The failure this fixes
----------------------
Redroid's init creates only ``/dev/net/tun``. The 1.1.1.1 (WARP) app opens
``/dev/tun`` — the classic Linux layout — so with that path missing the app
shows *Disconnected* / "There was a problem connecting to WARP" and simply
never brings up ``tun0``. Verified live 2026-11-12: the node was absent in every
container, the app was installed and IG/web traffic flowed fine, and the moment
``ln -sf /dev/net/tun /dev/tun`` existed the toggle connected on the first tap
(``ip link`` → ``tun0 … UP``, UI → "Connected / Your Internet is private").

``/dev`` is a tmpfs inside the container, so the node disappears on **every**
container start. The dashboard's ``armTun()`` repairs it — but only on the
``/api/emu/instances/:n/start`` route. A container started any other way keeps
booting without it:

* ``emu.adb.Device.ensure_up()`` — ``docker start`` from the pipeline, no arm;
* Docker's own ``--restart unless-stopped`` autostart after a host reboot;
* ``bake-all`` / ``recreateContainer`` machinery.

Two layers make that impossible now
-----------------------------------
1. **Image layer (primary).** Every identity image carries
   ``/vendor/etc/init/zz-tun.rc``::

       on boot
           symlink /dev/net/tun /dev/tun

   Android ``init`` runs it *after* ueventd has created ``/dev/net/tun``, so
   ANY start path — ``docker start``, autostart, a recreate — boots with the
   node already present. Verified live on a throwaway container of the same
   base image: ``init: processing action (boot) from
   (/vendor/etc/init/zz-tun.rc:1)`` and ``/dev/tun -> /dev/net/tun`` after a
   full restart with no host-side help.
2. **Runtime repair (fallback).** ``arm()``/``arm_serial()`` for containers
   already running from an image baked before that rc existed (and for images
   that were never baked).

CLI
---
    python -m emu.tun status            # node present? per running container
    python -m emu.tun arm              # repair every running container now
    python -m emu.tun repair           # arm + re-bake each container's image with the rc
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import time
from typing import Dict, List, Optional

TUN_RC_PATH = "/vendor/etc/init/zz-tun.rc"
TUN_RC = "on boot\n    symlink /dev/net/tun /dev/tun\n"
TUN_LABEL = "ig.tun"
ARM_SH = "[ -e /dev/tun ] || ln -sf /dev/net/tun /dev/tun"

_PORT_CACHE: Dict[str, str] = {}


def _docker(*args: str, check: bool = True, timeout: int = 120,
            input_bytes: Optional[bytes] = None) -> subprocess.CompletedProcess:
    p = subprocess.run(["docker", *args], capture_output=True, timeout=timeout,
                       input=input_bytes)
    if check and p.returncode != 0:
        raise RuntimeError(f"docker {' '.join(args[:3])} failed: "
                           f"{(p.stderr or p.stdout).decode('utf-8', 'replace').strip()[:200]}")
    return p


def running(label: str = "redroid.dashboard=1") -> List[str]:
    """Names of running emulator containers (the dashboard labels its ones)."""
    out = _docker("ps", "--filter", f"label={label}", "--format", "{{.Names}}",
                  check=False).stdout.decode().split()
    if out:
        return sorted(out)
    # Unlabelled (pipeline-created) containers: fall back to "every running one".
    return sorted(_docker("ps", "--format", "{{.Names}}", check=False).stdout.decode().split())


def container_for_serial(serial: str) -> Optional[str]:
    """Map ``localhost:PORT`` / ``127.0.0.1:PORT`` to its container name."""
    if ":" not in (serial or ""):
        return None
    port = serial.rsplit(":", 1)[-1].strip()
    if port in _PORT_CACHE:
        return _PORT_CACHE[port]
    ids = _docker("ps", "-aq", check=False).stdout.decode().split()
    if not ids:
        return None
    fmt = '{{.Name}} {{with index .HostConfig.PortBindings "5555/tcp"}}{{(index . 0).HostPort}}{{end}}'
    out = _docker("inspect", "--format", fmt, *ids, check=False).stdout.decode()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == port:
            name = parts[0].lstrip("/")
            _PORT_CACHE[port] = name
            return name
    return None


def has_node(container: str) -> bool:
    p = _docker("exec", container, "sh", "-c", "[ -e /dev/tun ]",
                check=False, timeout=25000)
    return p.returncode == 0


def arm(container: str, log=print) -> bool:
    """Idempotent runtime repair: create /dev/tun inside a RUNNING container."""
    if not container:
        return False
    p = _docker("exec", container, "sh", "-c", ARM_SH, check=False, timeout=25000)
    ok = p.returncode == 0 and has_node(container)
    if not ok:
        log(f"[tun] {container}: could not arm /dev/tun "
            f"({(p.stderr or p.stdout).decode('utf-8', 'replace').strip()[:120]})")
    elif log:
        log(f"[tun] {container}: /dev/tun present")
    return ok


def arm_serial(serial: str, log=print) -> bool:
    name = container_for_serial(serial)
    if not name:
        return False
    return arm(name, log=log)


def arm_all(log=print) -> Dict[str, bool]:
    return {name: arm(name, log=log) for name in running()}


# ---------- image layer ----------
def image_has_rc(image: str) -> bool:
    out = _docker("image", "inspect", "--format",
                  '{{index .Config.Labels "ig.tun"}}', image, check=False).stdout.decode().strip()
    return out == "1"


def ensure_image_rc(image: str, log=print) -> str:
    """Bake ``/vendor/etc/init/zz-tun.rc`` into an EXISTING image, in a new layer.

    ``docker create`` (never started) + ``docker cp`` + ``docker commit``: no
    Android boot, ~ms, and /data is not copied (it is a volume/tmpfs). The rc is
    a BRAND-NEW file, so the in-place-write rule that protects the build.prop
    inodes/labels does not apply here.
    """
    if image_has_rc(image):
        return image
    tmp = f"tun-rc-{int(time.time() * 1000) % 10_000_000}"
    _docker("rm", "-f", tmp, check=False)
    _docker("create", "--name", tmp, image)
    fd, path = tempfile.mkstemp(suffix=".rc", prefix="zz-tun-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(TUN_RC)
        _docker("cp", path, f"{tmp}:{TUN_RC_PATH}", timeout=60000)
        _docker("commit", "--change", f'LABEL {TUN_LABEL}=1', tmp, image, timeout=300)
        log(f"[tun] {image}: boot symlink baked ({TUN_RC_PATH})")
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
        _docker("rm", "-f", tmp, check=False)
    return image


def repair(log=print) -> Dict[str, str]:
    """Arm every running container AND make its image self-healing (label check)."""
    out: Dict[str, str] = {}
    for name in running():
        try:
            image = _docker("inspect", "--format", "{{.Config.Image}}", name).stdout.decode().strip()
            ensure_image_rc(image, log=log)
            ok = arm(name, log=log)
            out[name] = f"{image} rc={'yes' if image_has_rc(image) else 'NO'} node={'yes' if ok else 'NO'}"
        except Exception as exc:  # noqa: BLE001 — one bad container must not stop the fleet
            out[name] = f"error: {exc}"
    return out


def status(log=print) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for name in running():
        image = _docker("inspect", "--format", "{{.Config.Image}}", name,
                        check=False).stdout.decode().strip()
        out[name] = f"image={image} rc_in_image={'yes' if image and image_has_rc(image) else 'NO'} " \
                    f"node={'yes' if has_node(name) else 'NO'}"
    return out


def _cli(argv: List[str]) -> int:
    cmd = argv[0] if argv else "status"
    if cmd == "status":
        for k, v in status().items():
            print(f"{k}: {v}")
    elif cmd == "arm":
        for k, v in arm_all().items():
            print(f"{k}: {'ok' if v else 'FAILED'}")
    elif cmd == "repair":
        for k, v in repair().items():
            print(f"{k}: {v}")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(_cli(sys.argv[1:]))
