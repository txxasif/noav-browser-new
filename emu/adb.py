"""emu.adb — minimal adb device handle (stdlib only)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from typing import List, Optional, Tuple


def find_adb() -> str:
    for cand in (shutil.which("adb"), "/usr/bin/adb", "/usr/local/bin/adb",
                 os.path.expanduser("~/.local/bin/adb")):
        if cand and os.path.exists(cand):
            return cand
    return "adb"


# --- Coin Miner separation ---------------------------------------------------
# The Coin Miner fleet (server/emu/miner.js) runs on the same docker host: every
# miner container is `cm-<name>` and labelled `redroid.miner=1`. An IG pipeline
# must never claim one — it used to (a miner pointed at by port got an identity
# baked onto it and then surfaced inside the IG Creator). Mirrors
# server/emu/fleet.js; set IG_ALLOW_MINER=1 to deliberately drive a miner.
MINER_PREFIX = "cm-"
MINER_LABEL_KEY = "redroid.miner"


def container_labels(name: str) -> Optional[dict]:
    """`.Config.Labels` of a container (None when docker cannot answer)."""
    try:
        out = subprocess.run(["docker", "inspect", "--format", "{{json .Config.Labels}}", name],
                             capture_output=True, text=True, timeout=15).stdout.strip()
        if not out or out == "null":
            return {}
        return json.loads(out) or {}
    except Exception:  # noqa: BLE001
        return None


def is_miner_container(name: Optional[str], labels: Optional[dict] = None) -> bool:
    """True for a Coin Miner container: `cm-` name OR `redroid.miner=1` label."""
    bare = str(name or "").lstrip("/")
    if bare.startswith(MINER_PREFIX):
        return True
    if labels is None:
        labels = container_labels(bare) if bare else None
    return str((labels or {}).get(MINER_LABEL_KEY) or "") == "1"


def _allow_miner() -> bool:
    return os.environ.get("IG_ALLOW_MINER", "0") == "1"


class EmuError(RuntimeError):
    """Any emulator-phase failure (strict: aborts the account, never submits)."""


class UsernameTaken(EmuError):
    def __init__(self, bad_login: str):
        super().__init__(f"username taken in-app: {bad_login}")
        self.bad_login = bad_login


class PhoneWall(EmuError):
    pass


class DeadSession(EmuError):
    pass


class ChallengeRequired(EmuError):
    """IG wants more than a password (checkpoint/OTP) — set aside, not dead."""
    pass


class AlreadyUsed(EmuError):
    """The Meta account already created IG before ("Choose a way to confirm
    it's you" / device-approval gate at login) — delete it from the Meta
    list and move on. Retrying never clears it."""
    pass


class DeadPhone(PhoneWall):
    """No SMS inside the configured window (default 40 s).

    The number was already paid for and the account produced nothing, so the
    caller DELETES the row and takes the next account instead of parking it
    (a parked row is re-claimed later and burns a second number).
    """
    pass


class ForeignSmsCode(ChallengeRequired):
    """Meta asks for an SMS code sent to a masked number we do not own.

    The account is not recoverable (no code can arrive), so the caller DELETES
    the row instead of parking it. Subclasses ChallengeRequired so any older
    handler still treats it as "set aside", never as a crash.
    """
    pass


class Device:
    def __init__(self, serial: str, adb_bin: Optional[str] = None):
        self.serial = serial
        self.adb_bin = adb_bin or find_adb()

    # -- raw -----------------------------------------------------------
    def run(self, *args: str, timeout: int = 30, binary: bool = False) -> Tuple[int, str, str]:
        try:
            p = subprocess.run([self.adb_bin, "-s", self.serial, *args],
                               capture_output=True, timeout=timeout)
            # Network serials (host:port) drop out of `adb devices` after an adb
            # server restart / container restart: reconnect once and retry.
            if p.returncode != 0 and b"not found" in p.stderr and ":" in self.serial:
                subprocess.run([self.adb_bin, "connect", self.serial],
                               capture_output=True, timeout=15)
                p = subprocess.run([self.adb_bin, "-s", self.serial, *args],
                                   capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return -1, "", "adb timeout"
        except Exception as exc:  # noqa: BLE001
            return -1, "", str(exc)
        if binary:
            return p.returncode, p.stdout, p.stderr.decode("utf-8", "replace")
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")

    def shell(self, cmd: str, timeout: int = 30) -> Tuple[int, str, str]:
        return self.run("shell", cmd, timeout=timeout)

    def connect(self) -> bool:
        # `adb connect` is a server command: it must NOT go through `-s <serial>`.
        try:
            p = subprocess.run([self.adb_bin, "connect", self.serial],
                               capture_output=True, timeout=15)
        except Exception:  # noqa: BLE001
            return False
        out = (p.stdout or b"").decode("utf-8", "replace").lower()
        return p.returncode == 0 and ("connected" in out) and "cannot" not in out

    def _booted(self) -> bool:
        code, out, _ = self.shell("getprop sys.boot_completed", timeout=10)
        return code == 0 and out.strip() == "1"

    def _container_for_port(self) -> Optional[str]:
        """Docker container whose 5555/tcp is published on this serial's port.

        Attribution must follow the *live* mapping, not the config: a binding in
        ``HostConfig`` is a claim, not a fact. The failing case is a coin miner
        sitting on 5555 while an IG instance still carries the 5555 claim — every
        `adb -s localhost:5555` then talks to the MINER while the pipeline thinks
        it is talking to ig1, which is how miners got IG identities baked onto
        them. So: runtime mapping first, stopped-container claim second, and the
        miner refusal is left to ``_refuse_miner`` instead of being papered over.
        """
        port = self.serial.rsplit(":", 1)[-1]
        try:
            live = subprocess.run(["docker", "ps", "--format", "{{.Names}}\t{{.Ports}}"],
                                  capture_output=True, text=True, timeout=15).stdout
            for line in live.splitlines():
                name, _, ports = line.partition("\t")
                if name and f":{port}->5555/tcp" in ports:
                    return name.strip().lstrip("/")
            fmt = '{{.Name}} {{with index .HostConfig.PortBindings "5555/tcp"}}{{(index . 0).HostPort}}{{end}}'
            ids = subprocess.run(["docker", "ps", "-aq"], capture_output=True,
                                 text=True, timeout=15).stdout.split()
            if not ids:
                return None
            out = subprocess.run(["docker", "inspect", "--format", fmt, *ids],
                                 capture_output=True, text=True, timeout=20).stdout
            for line in out.splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[1] == port:
                    return parts[0].lstrip("/")
            return None
        except Exception:  # noqa: BLE001
            return None

    def _refuse_miner(self, name: Optional[str]) -> None:
        """An IG pipeline must not drive a Coin Miner container.

        Claiming one hands a mining phone an IG identity (baked image + seed)
        and, from then on, it shows up in the IG Creator fleet. Opt out with
        IG_ALLOW_MINER=1.
        """
        if not name or _allow_miner():
            return
        labels = container_labels(name)
        if is_miner_container(name, labels):
            raise EmuError(
                f"{name} is a Coin Miner instance ({MINER_PREFIX}* / {MINER_LABEL_KEY}=1), "
                "not an IG device — pick an IG Creator instance, or manage it in "
                "Emulator → Coin Miner (IG_ALLOW_MINER=1 to override)"
            )

    def ensure_up(self, log=print, boot_timeout: int = 150) -> bool:
        """Make the emulator reachable: adb connect, else start its stopped
        Redroid container, then wait for Android to finish booting."""
        self._refuse_miner(self._container_for_port() if ":" in self.serial else None)
        if self.connect() and self._booted():
            # A container that is already up can still be missing /dev/tun (tmpfs
            # is rebuilt on every start), which is the whole WARP failure mode.
            self._arm_tun(log)
            return self._check_identity(log)
        name = self._container_for_port() if ":" in self.serial else None
        if name:
            st = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", name],
                                capture_output=True, text=True, timeout=15).stdout.strip()
            if st != "true":
                log(f"emulator {name} ({self.serial}) is stopped — starting it")
                r = subprocess.run(["docker", "start", name], capture_output=True,
                                   text=True, timeout=60)
                if r.returncode != 0:
                    log(f"docker start {name} failed: {(r.stderr or r.stdout).strip()[:160]}")
                    return False
            self._arm_tun(log, container=name)
        else:
            log(f"no Redroid container found for {self.serial}")
        deadline = time.time() + boot_timeout
        while time.time() < deadline:
            if self.connect() and self._booted():
                log(f"emulator {self.serial} is up")
                return self._check_identity(log)
            time.sleep(4)
        log(f"emulator {self.serial} did not become ready in {boot_timeout}s")
        return False

    def _arm_tun(self, log=print, container: Optional[str] = None) -> None:
        """Guarantee ``/dev/tun`` (WARP / any VpnService) before an account runs.

        ``/dev`` is a tmpfs inside the container, so the node vanishes on every
        start; the identity image recreates it from init (``zz-tun.rc``) and this
        is the runtime repair for images baked before that rc existed. Never
        fatal: a device without a VPN node still signs up.
        """
        try:
            from emu.tun import arm, container_for_serial, ensure_image_rc
            name = container or container_for_serial(self.serial)
            if not name:
                return
            image = subprocess.run(["docker", "inspect", "--format", "{{.Config.Image}}", name],
                                   capture_output=True, text=True, timeout=20).stdout.strip()
            if image:
                ensure_image_rc(image, log=log)
            arm(name, log=log)
        except Exception as exc:  # noqa: BLE001
            log(f"tun repair skipped: {exc}")

    def _check_identity(self, log=print) -> bool:
        """Fail the account if the device did not come up with its fingerprint.

        A container that silently kept the stock ``redroid`` props is exactly
        what gets an account phone-walled, so a mismatch is fatal here (like
        every other EmuError) instead of being logged and ignored.
        """
        try:
            from emu.fingerprint import ensure_identity
            ensure_identity(self, log=log)
        except EmuError:
            raise
        except Exception as exc:  # noqa: BLE001 — FingerprintError and friends
            raise EmuError(f"fingerprint: {exc}") from exc
        try:
            from emu.proxy_hold import ensure_clean_unless_held
            ensure_clean_unless_held(self.serial)
        except Exception:  # noqa: BLE001
            pass
        return True

    def ensure_root(self, timeout: int = 30) -> bool:
        """Best-effort `adb root` (Redroid default image allows it)."""
        self.run("root", timeout=timeout)
        time.sleep(2)
        self.connect()
        code, out, _ = self.shell("whoami", timeout=10)
        return code == 0 and out.strip() == "root"

    # -- input ---------------------------------------------------------
    @staticmethod
    def _q(value: str) -> str:
        return "'" + str(value).replace("'", "'\\''") + "'"

    # Calibration baseline for every coordinate in this package: the flows were
    # written against a 720x1280 screen. Devices spoof a real model now
    # (1080x2400 for the Redmi preset), so all taps scale by the real size.
    BASE_W, BASE_H = 720, 1280
    _size = None

    def screen_size(self) -> tuple:
        if self._size:
            return self._size
        try:
            _, out, _ = self.shell("wm size", timeout=10)
            import re as _re
            ov = _re.findall(r"Override size:\s*(\d+)x(\d+)", out)
            ph = _re.findall(r"Physical size:\s*(\d+)x(\d+)", out)
            hit = ov or ph
            if hit:
                self._size = (int(hit[0][0]), int(hit[0][1]))
                return self._size
        except Exception:
            pass
        self._size = (self.BASE_W, self.BASE_H)
        return self._size

    def sx(self, x: int) -> int:
        return int(round(int(x) * self.screen_size()[0] / self.BASE_W))

    def sy(self, y: int) -> int:
        return int(round(int(y) * self.screen_size()[1] / self.BASE_H))

    def tap(self, x: int, y: int) -> None:
        """Tap REAL pixels (uiautomator bounds are already real pixels)."""
        self.shell(f"input tap {int(x)} {int(y)}", timeout=10)

    def tap_base(self, x: int, y: int) -> None:
        """Tap a 720x1280-baseline coordinate (scaled to the real screen)."""
        self.shell(f"input tap {self.sx(x)} {self.sy(y)}", timeout=10)

    def key(self, code: int) -> None:
        self.shell(f"input keyevent {int(code)}", timeout=10)

    def back(self) -> None:
        self.key(4)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
        """Swipe in REAL pixels."""
        self.shell(f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(ms)}", timeout=10)

    def swipe_base(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
        self.shell(f"input swipe {self.sx(x1)} {self.sy(y1)} {self.sx(x2)} {self.sy(y2)} {int(ms)}",
                   timeout=10)

    def input_text(self, value: str, timeout: int = 30) -> None:
        safe = str(value or "").replace(" ", "%s")
        self.shell(f"input text {self._q(safe)}", timeout=timeout)

    # -- files ---------------------------------------------------------
    def pull(self, remote: str, local: str, timeout: int = 120) -> bool:
        code, _, _ = self.run("pull", remote, local, timeout=timeout)
        return code == 0 and os.path.exists(local)

    def push(self, local: str, remote: str, timeout: int = 120) -> bool:
        code, _, _ = self.run("push", local, remote, timeout=timeout)
        return code == 0

    def push_bytes(self, data: bytes, remote: str, timeout: int = 120) -> bool:
        """Push raw bytes without a temp file on the host.

        ``adb push`` has no stdin mode; ``adb shell 'cat > file'`` does, and the
        harness (``emu/hooks.py``) writes tiny scripts straight into
        ``/data/adb/modules`` where a host temp file would be one more way for
        the install to break.
        """
        try:
            p = subprocess.run([self.adb_bin, "-s", self.serial, "shell",
                                f"cat > {remote}"], input=data, capture_output=True,
                               timeout=timeout)
        except Exception:  # noqa: BLE001
            return False
        return p.returncode == 0

    def screenshot(self, local: str, timeout: int = 30) -> bool:
        code, data, _ = self.run("exec-out", "screencap", "-p", timeout=timeout, binary=True)
        if code == 0 and isinstance(data, bytes) and data[:4] == b"\x89PNG":
            with open(local, "wb") as fh:
                fh.write(data)
            return True
        return False
