"""emu.warp — Cloudflare WARP (1.1.1.1) on/off for a Redroid emulator, no manual UI.

Verified live 2026-10-25 on ig3:
  * off  = ``am force-stop`` the app; Android tears the VpnService down at once (~0.2 s).
  * on   = start MainActivity + tap the home switch (540,748); ~5-14 s to a real tunnel.
  * "up" must mean the app says Connected AND Android lists a VPN network — ``tun0``
    alone appears before the handshake finishes.
  * ``/dev/tun`` is a tmpfs symlink (Redroid only makes ``/dev/net/tun``) and dies on
    every container restart, so ``arm_tun`` runs before each connect.
The app must have been onboarded once (consent + system VPN dialog).
"""
from __future__ import annotations

import subprocess
import time
from typing import Callable, Optional

from emu.adb import Device, EmuError

PKG = "com.cloudflare.onedotonedotonedotone"
MAIN = f"{PKG}/com.cloudflare.app.presentation.main.MainActivity"
SPLASH = f"{PKG}/com.cloudflare.app.presentation.main.SplashActivity"
SWITCH_FRAC = (0.5, 0.3117)       # home switch as a fraction of the screen (748/2400 on 1080x2400)
_CONNECTED_TEXT = ("متصل", "Connected")          # exact node text; "غير متصل" must not match


class WarpError(EmuError):
    pass


def _docker_exec(container: str, cmd: str) -> bool:
    r = subprocess.run(["docker", "exec", container, "sh", "-c", cmd],
                       capture_output=True, text=True, timeout=20)
    return r.returncode == 0


def arm_tun(container: Optional[str]) -> None:
    """Re-create ``/dev/tun`` (lost on every container restart)."""
    if container:
        _docker_exec(container, "[ -e /dev/tun ] || ln -sf /dev/net/tun /dev/tun")


class Warp:
    def __init__(self, dev: Device, container: Optional[str] = None,
                 log: Callable[[str], None] = print):
        self.dev = dev
        self.container = container or dev._container_for_port()
        self.log = log

    # -- state ---------------------------------------------------------
    def _tun(self) -> bool:
        _, out, _ = self.dev.shell("ip -4 addr show tun0 2>/dev/null | grep -c inet", timeout=8)
        return out.strip() not in ("", "0")

    def _vpn_net(self) -> bool:
        _, out, _ = self.dev.shell("dumpsys connectivity | grep -cE 'VPN CONNECTED|Transports: [A-Z_|]*VPN'",
                                   timeout=12)
        return out.strip() not in ("", "0")

    def _ui_connected(self) -> bool:
        _, xml, _ = self.dev.shell("uiautomator dump /sdcard/w.xml >/dev/null 2>&1; cat /sdcard/w.xml", timeout=15)
        return any(f'text="{t}"' in xml for t in _CONNECTED_TEXT)

    def is_up(self) -> bool:
        """System-level truth (does not need the app in the foreground)."""
        return self._tun() and self._vpn_net()

    # -- control -------------------------------------------------------
    def off(self) -> bool:
        self.dev.shell(f"am force-stop {PKG}", timeout=10)
        for _ in range(6):
            if not self._tun():
                return True
            time.sleep(0.5)
        return False

    def onboard(self) -> bool:
        """One-time consent walk (Next → Accept → Install profile → system OK)."""
        self.dev.shell(f"am start -n {SPLASH}", timeout=10)
        time.sleep(4)
        for x, y in ((540, 2157), (840, 2157), (540, 2157), (899, 1449)):
            self.dev.tap_base(x, y) if hasattr(self.dev, "tap_base") else self.dev.tap(x, y)
            time.sleep(2.5)
        return True

    def on(self, timeout_s: int = 40, tries: int = 3) -> bool:
        """Connect and wait for a REAL tunnel. Returns True when verified."""
        arm_tun(self.container)
        for attempt in range(1, tries + 1):
            if self.is_up():
                self.dev.shell(f"am start -n {MAIN}", timeout=10)
                time.sleep(1.5)
                if self._ui_connected():
                    self.dev.key(3)
                    return True
                self.dev.shell(f"am force-stop {PKG}", timeout=10)   # half state: reset it
                time.sleep(1.5)
            self.dev.shell(f"am start -n {MAIN}", timeout=10)
            time.sleep(2.5)
            w, h = self.dev.screen_size()
            self.dev.tap(int(w * SWITCH_FRAC[0]), int(h * SWITCH_FRAC[1]))
            end = time.time() + timeout_s / tries
            while time.time() < end:
                if self.is_up() and self._ui_connected():
                    self.dev.key(3)
                    self.log(f"warp: connected (attempt {attempt})")
                    return True
                time.sleep(1.0)
            self.log(f"warp: attempt {attempt} did not connect — resetting")
            self.dev.shell(f"am force-stop {PKG}", timeout=10)
            time.sleep(1.5)
        return False

    def ensure(self, want_on: bool) -> bool:
        return self.on() if want_on else self.off()

    def status(self) -> str:
        if self.is_up():
            return "on"
        return "half" if self._tun() else "off"
