"""emu.ui — uiautomator dump parsing + text queries (no OCR)."""
from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple

from .adb import Device


def clean_xml(out: str) -> str:
    if "<hierarchy" not in out:
        return ""
    x = out[out.index("<hierarchy"):]
    end = x.find("</hierarchy>")
    if end >= 0:
        x = x[:end + len("</hierarchy>")]
    return x


def dump_tree(dev: Device, tries: int = 3) -> str:
    for _ in range(tries):
        code, _, _ = dev.shell("uiautomator dump /sdcard/ui.xml", timeout=30)
        if code == 0:
            code2, out, _ = dev.run("exec-out", "cat /sdcard/ui.xml", timeout=30)
            if code2 == 0:
                x = clean_xml(out)
                if x:
                    return x
        code, out, _ = dev.run("exec-out", "uiautomator", "dump", "/dev/tty", timeout=30)
        if code == 0:
            x = clean_xml(out)
            if x:
                return x
        time.sleep(1.5)
    return ""


Node = Dict[str, object]


def parse_nodes(xml: str) -> List[Node]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return []
    nodes: List[Node] = []
    for n in root.iter("node"):
        a = n.attrib
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", a.get("bounds", ""))
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        nodes.append({
            "text": a.get("text", "") or "", "desc": a.get("content-desc", "") or "",
            "res": a.get("resource-id", "") or "", "cls": a.get("class", "") or "",
            "pkg": a.get("package", "") or "",
            "click": a.get("clickable", "") == "true",
            "edit": "EditText" in (a.get("class", "") or ""),
            "focused": a.get("focused", "") == "true",
            "password": a.get("password", "") == "true",
            "x1": x1, "y1": y1, "x2": x2, "y2": y2,
            "cx": (x1 + x2) // 2, "cy": (y1 + y2) // 2,
        })
    return nodes


def hay(nodes: List[Node]) -> str:
    return " ".join((str(n["text"]) + " " + str(n["desc"])) for n in nodes).lower()


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def find_text(nodes: List[Node], queries: List[str]) -> Optional[Node]:
    qs = [q.lower() for q in queries]
    for want_click in (True, False):
        for n in nodes:
            blob = (str(n["text"]) + " " + str(n["desc"])).lower()
            if n["click"] == want_click and any(q in blob for q in qs):
                return n
    return None


def find_email(nodes: List[Node]) -> Tuple[Optional[Node], Optional[str]]:
    for n in sorted(nodes, key=lambda m: (int(m["y1"]), int(m["x1"]))):
        for field in (str(n["text"]), str(n["desc"])):
            t = field.strip()
            if "@" in t and " " not in t and "." in t.split("@", 1)[-1] and len(t) < 80:
                return n, t
    return None, None


def edits(nodes: List[Node]) -> List[Node]:
    return sorted([n for n in nodes if n["edit"]], key=lambda m: (int(m["y1"]), int(m["x1"])))


def on_home(nodes: List[Node]) -> bool:
    low = hay(nodes)
    return sum(1 for t in ("home", "search", "reels") if t in low) >= 2


def capture_handle(nodes: List[Node]) -> Optional[str]:
    best = None
    for n in nodes:
        t = (str(n["text"]) or "").strip()
        y = int(n["y1"])
        if 200 <= y <= 600 and re.fullmatch(r"@?[A-Za-z0-9._]{3,30}", t or ""):
            if best is None or len(t) > len(best):
                best = t
    return (best or "").lstrip("@") or None


def wait_focused_edit(dev: Device, timeout: int = 5) -> bool:
    """Poll for keyboard focus. 0.25 s granularity (was 1 s per try)."""
    end = time.time() + timeout
    while time.time() < end:
        try:
            root = ET.fromstring(dump_tree(dev))
            for nd in root.iter("node"):
                a = nd.attrib
                if "EditText" in a.get("class", "") and a.get("focused") == "true":
                    return True
        except ET.ParseError:
            pass
        time.sleep(0.25)
    return False


def key_many(dev: Device, code: int, times: int) -> None:
    """Send N key events in ONE adb call (`input keyevent 67 67 …`).

    One call per key was the single biggest time sink: 80 separate adb
    round-trips (~80 ms each) = ~6 s just to clear a field.
    """
    if times <= 0:
        return
    dev.shell("input keyevent " + " ".join([str(int(code))] * int(times)), timeout=25)


def fill_edit(dev: Device, index: int, value: str, attempts: int = 3) -> bool:
    """Fill the index-th EditText, re-locating it on EVERY attempt.

    Coordinates MUST be re-read after each field: focusing a box raises the IME,
    which scrolls/relayouts the form, so a position captured before the first
    fill points at the keyboard (or nothing) for the second field — that is why
    the password step silently typed into the void.
    """
    for _ in range(attempts):
        ns = parse_nodes(dump_tree(dev))
        eds = edits(ns)
        if index >= len(eds):
            time.sleep(0.4)
            continue
        target = eds[index]
        dev.tap(int(target["cx"]), int(target["cy"]))
        if not wait_focused_edit(dev, timeout=4):
            continue
        dev.key(123)                    # MOVE_END
        key_many(dev, 67, 60)           # clear residue in ONE call
        dev.input_text(value)
        time.sleep(0.25)
        # Verify: focused box must be non-empty (password boxes report dots/"").
        ns2 = parse_nodes(dump_tree(dev))
        focused = [n for n in ns2 if n["edit"] and n["focused"]]
        if focused:
            f = focused[0]
            if f.get("password") or len(str(f["text"])) > 0:
                dev.key(111)            # ESC dismiss keyboard
                time.sleep(0.15)
                return True
    return False


def fill_field(dev: Device, x: int, y: int, value: str) -> None:
    """Legacy positional fill (kept for callers that already have live coords)."""
    dev.tap(x, y)
    wait_focused_edit(dev, timeout=10)
    time.sleep(0.5)
    dev.key(123)
    time.sleep(0.2)
    for _ in range(80):
        dev.key(67)
    dev.input_text(value)
    time.sleep(1.0)
    dev.key(111)
    time.sleep(0.4)
