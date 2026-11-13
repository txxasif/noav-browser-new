"""emu.ui — uiautomator dump parsing + text queries (no OCR)."""
from __future__ import annotations

import hashlib
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple

from .adb import Device


_PROF_LOCAL = threading.local()


def _prof() -> dict:
    p = getattr(_PROF_LOCAL, "d", None)
    if p is None:
        p = {"dump_n": 0, "dump_s": 0.0, "sig_n": 0, "sig_s": 0.0,
             "tap_n": 0, "wait_n": 0, "wait_s": 0.0}
        _PROF_LOCAL.d = p
    return p


PROF = {}          # kept for backwards import compatibility


def prof_reset() -> None:
    _PROF_LOCAL.d = None


def prof_report() -> str:
    d = _prof()
    return (f"dumps {d['dump_n']}x {d['dump_s']:.1f}s | "
            f"pixel-polls {d['sig_n']}x {d['sig_s']:.1f}s | "
            f"waits {d['wait_n']}x {d['wait_s']:.1f}s | taps {d['tap_n']}")


def clean_xml(out: str) -> str:
    if "<hierarchy" not in out:
        return ""
    x = out[out.index("<hierarchy"):]
    end = x.find("</hierarchy>")
    if end >= 0:
        x = x[:end + len("</hierarchy>")]
    return x


_DUMP_LOCK = threading.Lock()

# --- optional fast dumper ---------------------------------------------------
# `uiautomator dump` starts a JVM: 2.1 s (5.5 s with two slots). The
# uiautomator2 agent is a persistent on-device server: 0.07 s per dump, a 30x
# cut, and a dump is ~60 % of every account's wall time. It is purely optional:
# no module / no agent / any error -> the adb path below is used unchanged.
_FAST = {}
_FAST_LOCK = threading.Lock()
_FAST_DOWN = {}          # serial -> time of the last agent failure (cooldown)
_LAST = {}               # serial -> md5 of the previous hierarchy (staleness)
_FAST_TRIED = set()      # serials where the agent failed its proof (adb-only)
_FG = {}                 # serial -> (ts, package) foreground cache
_STRIKE = {}             # serial -> consecutive package mismatches
_FAST_COOLDOWN = 15.0    # seconds before a dead agent is retried


def _fast(dev: Device):
    if os.environ.get("EMU_FAST_DUMP", "1") != "1":
        return None
    with _FAST_LOCK:
        d = _FAST.get(dev.serial)
        if d is not None:
            return d
        if dev.serial in _FAST_TRIED:      # gave up for this process: adb only
            return None
    d = None
    try:
        import uiautomator2 as u2
        cand = u2.connect(dev.serial)
        cand.settings["wait_timeout"] = 5.0
        # Prove it twice: a half-started agent answers the first dump and then
        # returns empty forever, while holding UiAutomation (which also breaks
        # the adb dumper). Measured on the GApps images 2026-10-30.
        for _ in range(3):
            if clean_xml(cand.dump_hierarchy()):
                d = cand
                break
            time.sleep(0.4)
    except Exception:
        d = None
    with _FAST_LOCK:
        if d is None:
            _FAST_TRIED.add(dev.serial)    # never retry in this process
        _FAST[dev.serial] = d
    if d is None:
        # Free UiAutomation so the adb dumper can work.
        try:
            dev.shell("am force-stop com.github.uiautomator", timeout=10)
        except Exception:
            pass
        time.sleep(0.4)
    return d


def _fast_drop(dev: Device) -> None:
    with _FAST_LOCK:
        _FAST[dev.serial] = None
        _FAST_TRIED.add(dev.serial)


def dump_tree(dev: Device, tries: int = 3, full: bool = False) -> str:
    with _DUMP_LOCK:                      # serialise: parallel slots otherwise
        _t0 = time.time()                 # push one dump from 2.2 s to 5.5 s
        try:
            return _dump_tree_inner(dev, tries, full)
        finally:
            d = _prof()
            d["dump_n"] += 1
            d["dump_s"] += time.time() - _t0


def reset_dumper(dev: Device) -> None:
    """Drop the on-device UI agent so the next dump re-binds a fresh one.

    Call this after ``pm clear``/force-stop of the target app: the agent can
    keep serving the LAUNCHER tree it captured at boot, and every later dump
    then lies (the flow waits 30 s for a screen that is already on top).
    """
    try:
        dev.shell("am force-stop com.github.uiautomator", timeout=10)
    except Exception:
        pass
    _fast_drop(dev)


def _stale(dev: Device, fd, xml: str) -> bool:
    """True when the agent's tree belongs to a different app than the one on top."""
    now = time.time()
    ts, pkg = _FG.get(dev.serial, (0.0, ""))
    if now - ts > 1.0:
        try:
            pkg = str((fd.app_current() or {}).get("package") or "")
        except Exception:
            pkg = ""
        _FG[dev.serial] = (now, pkg)
    if not pkg:
        return False
    m = re.search(r'package="([^"]+)"', xml)
    seen = m.group(1) if m else ""
    if not seen or seen == pkg or pkg in xml:
        _STRIKE[dev.serial] = 0
        return False
    _STRIKE[dev.serial] = _STRIKE.get(dev.serial, 0) + 1
    return _STRIKE[dev.serial] >= 2


def _dump_tree_inner(dev: Device, tries: int = 3, full: bool = False) -> str:
    fd = _fast(dev)
    if fd is not None:
        # A freshly (re)connected agent needs a moment to bind accessibility;
        # its first dump is often empty. Give it up to 3 s instead of dropping
        # it immediately — falling through to the adb path while the agent is
        # alive is worse: the agent holds UiAutomation and the adb dump fails.
        deadline = time.time() + 3.0
        while time.time() < deadline:
            try:
                x = clean_xml(fd.dump_hierarchy())
            except Exception:
                x = ""
            if x:
                if _stale(dev, fd, x):
                    _fast_drop(dev)
                    break
                return x
            time.sleep(0.3)
        else:
            _fast_drop(dev)
    for _ in range(tries):
        # --compressed measured 0.44-0.70 s vs 1.15-3.00 s plain on Redroid,
        # and keeps every text/content-desc/clickable node these flows use.
        # `--compressed` DROPS nodes with no text/desc — including an empty
        # EditText (the confirmation-code box). `full=True` asks for the
        # uncompressed tree when a caller needs the editable field.
        cmd = "uiautomator dump /sdcard/ui.xml" if full \
            else "uiautomator dump --compressed /sdcard/ui.xml"
        code, _, _ = dev.shell(cmd, timeout=40)
        if code != 0 and not full:
            code, _, _ = dev.shell("uiautomator dump /sdcard/ui.xml", timeout=40)
        if code == 0:
            code2, out, _ = dev.run("exec-out", "cat", "/sdcard/ui.xml", timeout=30)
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

    def walk(el, parent_idx: int) -> None:
        for child in list(el):
            if child.tag != "node":
                continue
            a = child.attrib
            i = len(nodes)
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", a.get("bounds", ""))
            if not m:
                nodes.append({"text": "", "desc": "", "res": "", "cls": "", "pkg": "",
                              "click": False, "enabled": False, "edit": False,
                              "focused": False, "password": False,
                              "x1": 0, "y1": 0, "x2": 0, "y2": 0, "cx": 0, "cy": 0,
                              "parent": parent_idx})
                walk(child, i)
                continue
            x1, y1, x2, y2 = map(int, m.groups())
            nodes.append({
                "text": a.get("text", "") or "", "desc": a.get("content-desc", "") or "",
                "res": a.get("resource-id", "") or "", "cls": a.get("class", "") or "",
                "pkg": a.get("package", "") or "",
                "click": a.get("clickable", "") == "true",
                "enabled": a.get("enabled", "true") == "true",
                "edit": "EditText" in (a.get("class", "") or ""),
                "focused": a.get("focused", "") == "true",
                "password": a.get("password", "") == "true",
                "x1": x1, "y1": y1, "x2": x2, "y2": y2,
                "cx": (x1 + x2) // 2, "cy": (y1 + y2) // 2,
                "parent": parent_idx,
            })
            walk(child, i)

    walk(root, -1)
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


# ---------------------------------------------------------------------------
# Fast screen polling. A uiautomator dump costs ~1.9 s on Redroid; a screencap
# costs ~0.12 s. So: poll PIXELS for change/stability, then dump ONCE to read
# the nodes. This is what makes a 20-step onboarding take seconds, not minutes.
# ---------------------------------------------------------------------------

def sig(dev: Device, timeout: int = 20) -> str:
    """Fingerprint of the current frame (cheap)."""
    _t0 = time.time()
    try:
        return _sig_inner(dev, timeout)
    finally:
        d = _prof()
        d["sig_n"] += 1
        d["sig_s"] += time.time() - _t0


def _sig_inner(dev: Device, timeout: int = 20) -> str:
    fd = _fast(dev)
    if fd is not None:                    # 0.07 s text hash beats 0.13 s pixels
        try:
            import hashlib
            txt = hay(parse_nodes(dump_tree(dev)))
            return "t" + hashlib.md5(txt.encode("utf-8", "replace")).hexdigest()
        except Exception:
            _fast_drop(dev)
    code, out, _ = dev.run("exec-out", "screencap", "-p", timeout=timeout, binary=True)
    if code != 0 or not isinstance(out, (bytes, bytearray)) or len(out) < 8192:
        return ""
    import hashlib
    return hashlib.md5(bytes(out[2048:-2048])).hexdigest()


def wait_change_fast(dev: Device, before: str = "", timeout: float = 8.0,
                     poll: float = 0.12) -> bool:
    """True as soon as the screen pixels differ from `before`."""
    _t0 = time.time()
    _prof()["wait_n"] += 1
    try:
        return _wait_inner(dev, before, timeout, poll)
    finally:
        _prof()["wait_s"] += time.time() - _t0


def _wait_inner(dev: Device, before: str = "", timeout: float = 8.0,
                poll: float = 0.12) -> bool:
    before = before or sig(dev)
    end = time.time() + timeout
    while time.time() < end:
        time.sleep(poll)
        s = sig(dev)
        if s and s != before:
            return True
    return False


def wait_stable(dev: Device, timeout: float = 6.0, quiet: float = 0.4,
                poll: float = 0.12) -> str:
    """Block until the screen stops changing for `quiet` seconds."""
    end = time.time() + timeout
    last = sig(dev)
    stable_since = time.time()
    while time.time() < end:
        time.sleep(poll)
        s = sig(dev)
        if s != last:
            last, stable_since = s, time.time()
        elif time.time() - stable_since >= quiet:
            break
    return last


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


def fill_edits_fast(dev: Device, pairs, verify: bool = True) -> bool:
    """Set each EditText through the uiautomator2 agent (ACTION_SET_TEXT).

    Measured on Redroid 2026-10-30, one field, 16 chars:
      adb path (tap + 0.55 s settle + 90 backspaces + `input text` + verify)
      = 3.5 s;  this path (click + set_text + info read) = 0.2 s.  The clear
      alone costs ~1 s and is pure waste on an empty box, and `input text`
      types on-device at ~65 ms/char.

    Returns False (never raises) whenever the agent is missing or a field does
    not take the text, so callers can fall back to the proven adb path.
    """
    fd = _fast(dev)
    if fd is None:
        return False
    todo = [(int(i), str(v)) for i, v in pairs]
    try:
        for idx, raw in todo:
            el = fd(className="android.widget.EditText", instance=idx)
            el.set_text(raw)               # ACTION_SET_TEXT: no IME, no keystrokes
        if not verify:
            return True
        # One hierarchy read (0.09 s) proves every field at once — asking the
        # agent per field costs ~0.25 s each and was most of the remaining time.
        eds = edits(parse_nodes(clean_xml(fd.dump_hierarchy())))
        for idx, raw in todo:
            if idx >= len(eds):
                return False
            got = str(eds[idx]["text"] or "")
            # Password boxes report dots, not the secret — length still matches.
            if len(got) != len(raw) and not (eds[idx].get("password") and got):
                return False
        return True
    except Exception:
        return False


def fill_edits(dev: Device, pairs, verify: bool = True, retries: int = 2,
               nodes=None, fast: bool = False) -> bool:
    """Fill EditTexts and PROVE the text landed (length check, then refill).

    Two hard-won facts (measured 2026-10-29):
      * Coordinates must be re-read per field: focusing a box raises the IME and
        the whole form shifts, so a cached coordinate types into empty space.
      * `input text` DROPS characters if it is sent while the IME is still
        animating (a 12-char password arrived as 9 dots -> "wrong password" ->
        the account looked dead). So: pause before typing, then verify the
        field LENGTH from one dump and refill only the fields that came short.

    `fast=True` tries the uiautomator2 set_text path first (see fill_edits_fast)
    and falls through to the adb path unchanged when it cannot prove the fill.
    """
    if fast and fill_edits_fast(dev, pairs, verify=verify):
        return True
    todo = [(int(i), str(v)) for i, v in pairs]
    reuse = nodes
    for attempt in range(max(1, retries)):
        eds = edits(reuse) if reuse else edits(parse_nodes(dump_tree(dev)))
        reuse = None
        if not eds:
            # An empty EditText (e.g. IG's 6-digit code box) disappears from the
            # compressed tree — ask for the full one before giving up.
            eds = edits(parse_nodes(dump_tree(dev, full=True)))
        if not eds:
            return False
        for idx, raw in todo:
            if idx >= len(eds):
                return False
            e = eds[idx]
            dev.tap(int(e["cx"]), int(e["cy"]))
            time.sleep(0.55)                       # let the IME settle first
            if str(e["text"] or ""):               # clear only a non-empty box
                dev.shell("input keyevent 123", timeout=10)   # MOVE_END
                key_many(dev, 67, 90)                          # clear in ONE call
            dev.input_text(raw)
            time.sleep(0.2)
        if not verify:
            return True
        eds2 = edits(parse_nodes(dump_tree(dev)))
        short = []
        for idx, raw in todo:
            if idx >= len(eds2):
                return False
            got = str(eds2[idx]["text"] or "")
            if len(got) != len(raw):
                short.append((idx, raw))
        if not short:
            return True
        # refill only the fields that lost characters (fresh dump next round)
        todo = short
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
