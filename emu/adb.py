"""emu.adb — minimal adb device handle (stdlib only)."""
from __future__ import annotations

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
        """Docker container whose 5555/tcp is published on this serial's port."""
        port = self.serial.rsplit(":", 1)[-1]
        try:
            ids = subprocess.run(["docker", "ps", "-aq"], capture_output=True,
                                 text=True, timeout=15).stdout.split()
            if not ids:
                return None
            fmt = '{{.Name}} {{with index .HostConfig.PortBindings "5555/tcp"}}{{(index . 0).HostPort}}{{end}}'
            out = subprocess.run(["docker", "inspect", "--format", fmt, *ids],
                                 capture_output=True, text=True, timeout=20).stdout
        except Exception:  # noqa: BLE001
            return None
        for line in out.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1] == port:
                return parts[0].lstrip("/")
        return None

    def ensure_up(self, log=print, boot_timeout: int = 150) -> bool:
        """Make the emulator reachable: adb connect, else start its stopped
        Redroid container, then wait for Android to finish booting."""
        if self.connect() and self._booted():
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

    def screenshot(self, local: str, timeout: int = 30) -> bool:
        code, data, _ = self.run("exec-out", "screencap", "-p", timeout=timeout, binary=True)
        if code == 0 and isinstance(data, bytes) and data[:4] == b"\x89PNG":
            with open(local, "wb") as fh:
                fh.write(data)
            return True
        return False
