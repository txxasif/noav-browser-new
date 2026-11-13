"""emu.whatsapp — WhatsApp registration on Redroid via uiautomator (no OCR).

Flow (WA 2.26.x, English UI):
    launch -> [AGREE AND CONTINUE] -> country picker = Italy (+39) -> number -> NEXT
    -> "Is this correct?" OK -> wait for OTP (AZ panel, caller supplies it)
    -> 6-digit code -> [NEXT] -> name -> [NEXT] -> done

Helpers are also usable standalone for debugging:
    python -m emu.whatsapp --dev 127.0.0.1:5555 dump
    python -m emu.whatsapp --dev 127.0.0.1:5555 tap "AGREE AND CONTINUE"
    python -m emu.whatsapp --dev 127.0.0.1:5555 type "+39 333 1234567"
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from typing import Callable, Dict, List, Optional

from .adb import Device
from . import ui as U

PKG = "com.whatsapp"
ACT = "com.whatsapp/.Main"


class WaError(RuntimeError):
    pass


# ------------------------------------------------------------------ helpers
def nodes(dev: Device, full: bool = False) -> List[U.Node]:
    return U.parse_nodes(U.dump_tree(dev, full=full))


def texts(ns: List[U.Node]) -> List[str]:
    return [str(n["text"]) for n in ns if str(n["text"]).strip()]


def tap_text(dev: Device, queries, wait: float = 1.2, full: bool = False) -> bool:
    ns = nodes(dev, full=full)
    n = U.find_text(ns, list(queries) if not isinstance(queries, str) else [queries])
    if not n:
        return False
    dev.tap(int(n["cx"]), int(n["cy"]))
    time.sleep(wait)
    return True


def tap_res(dev: Device, needle: str, wait: float = 1.2) -> bool:
    ns = nodes(dev)
    n = next((x for x in ns if needle in str(x["res"])), None)
    if not n:
        return False
    dev.tap(int(n["cx"]), int(n["cy"]))
    time.sleep(wait)
    return True


def wait_text(dev: Device, queries, timeout: float = 20.0, poll: float = 0.6,
              full: bool = False) -> bool:
    end = time.time() + timeout
    qs = [queries] if isinstance(queries, str) else list(queries)
    while time.time() < end:
        ns = nodes(dev, full=full)
        if U.find_text(ns, qs):
            return True
        time.sleep(poll)
    return False


def launch(dev: Device) -> None:
    dev.shell(f"am start -n {ACT}", timeout=20)


def clear(dev: Device) -> None:
    dev.shell(f"am force-stop {PKG}", timeout=20)
    dev.shell(f"pm clear {PKG}", timeout=30)
    U.reset_dumper(dev)


def type_number(dev: Device, number: str) -> None:
    """Focus the phone field and type the national number (no +39, no spaces)."""
    ns = nodes(dev)
    ed = next((n for n in ns if n["edit"]), None)
    if not ed:
        raise WaError("no phone EditText on screen")
    dev.tap(int(ed["cx"]), int(ed["cy"]))
    time.sleep(0.6)
    dev.input_text(number)
    time.sleep(0.8)


def pick_country_italy(dev: Device) -> bool:
    """Country row is the '+' prefixed, non-editable node on the left."""
    ns = nodes(dev)
    cur = next((n for n in ns if str(n["text"]).startswith("+")
                and not n["edit"]), None)
    if cur and str(cur["text"]).startswith("+39"):
        return True
    if not cur:
        return False
    dev.tap(int(cur["cx"]), int(cur["cy"]))
    time.sleep(2.0)
    # search field
    ns = nodes(dev, full=True)
    se = next((n for n in ns if n["edit"]), None)
    if se:
        dev.tap(int(se["cx"]), int(se["cy"]))
        time.sleep(0.5)
        dev.input_text("Italy")
        time.sleep(1.6)
    ns = nodes(dev)
    hit = next((n for n in ns if str(n["text"]).strip().lower() == "italy"
                or ("italy" in str(n["text"]).lower() and "+39" in str(n["desc"]))), None)
    if not hit:
        return False
    dev.tap(int(hit["cx"]), int(hit["cy"]))
    time.sleep(1.6)
    return True


def enter_code(dev: Device, code: str) -> None:
    """The 6-slot code screen is usually one EditText (or 6). Type then confirm."""
    ns = nodes(dev, full=True)
    eds = [n for n in ns if n["edit"]]
    if not eds:
        raise WaError("no code field")
    dev.tap(int(eds[0]["cx"]), int(eds[0]["cy"]))
    time.sleep(0.5)
    dev.input_text(code)
    time.sleep(1.0)
    tap_text(dev, ["NEXT", "Next", "VERIFY"], wait=1.5)


# -------------------------------------------------------------------- flows
def register(dev: Device, number_full: str, otp_get: Callable[[], Optional[str]],
             log: Callable[[str], None] = print, otp_wait: float = 180.0,
             name: str = "Marco Rossi") -> Dict[str, object]:
    """number_full: digits incl. country code, e.g. 393780503769."""
    num = "".join(ch for ch in number_full if ch.isdigit())
    nat = num[2:] if num.startswith("39") else num
    log(f"[wa] register {num}")
    launch(dev)
    if wait_text(dev, "AGREE AND CONTINUE", timeout=25):
        tap_text(dev, ["AGREE AND CONTINUE"], wait=2.5)
    if not wait_text(dev, ["phone number", "Enter your phone number", "Your phone number"],
                     timeout=25):
        log(f"[wa] unexpected screen: {texts(nodes(dev))[:8]}")
        raise WaError("number screen not reached")
    if not pick_country_italy(dev):
        log("[wa] country picker: italy not found")
    type_number(dev, nat)
    tap_text(dev, ["NEXT", "Next"], wait=2.0)
    # confirmation
    if wait_text(dev, ["Is this correct", "correct?", "OK"], timeout=10):
        tap_text(dev, ["OK", "YES", "Yes"], wait=2.5)
    log("[wa] code screen waiting")
    end = time.time() + otp_wait
    code = None
    while time.time() < end and not code:
        code = otp_get()
        if not code:
            time.sleep(4)
    if not code:
        raise WaError("no OTP")
    log(f"[wa] otp {code}")
    enter_code(dev, code)
    if wait_text(dev, ["profile", "Your name", "Enter your name"], timeout=25):
        ns = nodes(dev, full=True)
        ed = next((n for n in ns if n["edit"]), None)
        if ed:
            dev.tap(int(ed["cx"]), int(ed["cy"]))
            time.sleep(0.5)
            dev.input_text(name)
            time.sleep(0.6)
        tap_text(dev, ["NEXT", "Next"], wait=2.5)
    return {"number": num, "otp": code, "texts": texts(nodes(dev))[:12]}


# ---------------------------------------------------------------------- cli
def _cli() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", default="127.0.0.1:5555")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("dump")
    sub.add_parser("start")
    sub.add_parser("clear")
    t = sub.add_parser("tap"); t.add_argument("text", nargs="+")
    ty = sub.add_parser("type"); ty.add_argument("text", nargs="+")
    r = sub.add_parser("register"); r.add_argument("number"); r.add_argument("--otp", default="")
    a = ap.parse_args()
    dev = Device(a.dev)
    if a.cmd == "dump":
        for n in nodes(dev):
            if str(n["text"]).strip() or n["edit"]:
                print(f'{n["cx"]:>5},{n["cy"]:>5} clk={int(bool(n["click"]))} ed={int(bool(n["edit"]))} '
                      f'res={str(n["res"]).split("/")[-1]:<24} {n["text"]!r}')
    elif a.cmd == "start":
        launch(dev)
    elif a.cmd == "clear":
        clear(dev)
    elif a.cmd == "tap":
        print(tap_text(dev, [" ".join(a.text)]))
    elif a.cmd == "type":
        dev.input_text(" ".join(a.text))
    elif a.cmd == "register":
        otp = [a.otp]
        print(register(dev, a.number, lambda: (otp.pop() if otp else None)))
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
