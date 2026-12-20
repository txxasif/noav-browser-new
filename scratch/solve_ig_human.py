#!/usr/bin/env python3
"""scratch/solve_ig_human.py — clear the IG app "Confirm you're human" image captcha.

Layout is read from uiautomator every round (never blind-tapped). OCR = the emu recipe:
big upscale for the raw read, then inverse + morphological-open variants (k=5,7,3) that
strip IG's scribble lines; majority vote, and a fresh image ("Get a new code") whenever the
vote has no majority.

  .venv/bin/python scratch/solve_ig_human.py --serial 127.0.0.1:5561 --rounds 8
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR

ROOT = Path(__file__).resolve().parent.parent
SERIAL = "127.0.0.1:5561"
OCR = RapidOCR()


def sh(*a, timeout=60, binary=False):
    p = subprocess.run(["adb", "-s", SERIAL, *a], capture_output=True, timeout=timeout)
    return p.stdout if binary else (p.stdout or b"").decode("utf-8", "ignore") + (p.stderr or b"").decode("utf-8", "ignore")


def shell(cmd, **kw):
    return sh("shell", cmd, **kw)


def dump():
    shell("uiautomator dump /sdcard/ui.xml", timeout=40)
    xml = shell("cat /sdcard/ui.xml", timeout=30)
    nodes = []
    for m in re.finditer(r"<node [^>]*>", xml):
        d = dict(re.findall(r'([\w-]+)="([^"]*)"', m.group(0)))
        t, c, b = d.get("text", ""), d.get("content-desc", ""), d.get("bounds", "")
        mm = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b or "")
        if not mm or not (t or c):
            continue
        x1, y1, x2, y2 = map(int, mm.groups())
        nodes.append((t, c, (x1 + x2) // 2, (y1 + y2) // 2, (x1, y1, x2, y2)))
    return nodes


def tap_xy(x, y):
    shell(f"input tap {x} {y}")


def find(nodes, *needles, field="desc"):
    """Match text OR content-desc (IG puts the code field's only label in `text`)."""
    for n in nodes:
        v = ((n[1] if field == "desc" else n[0]) or "").lower()
        alt = ((n[0] if field == "desc" else n[1]) or "").lower()
        if any(x.lower() in v or x.lower() in alt for x in needles):
            return n
    return None


def grab_band():
    png = sh("exec-out", "screencap", "-p", timeout=60, binary=True)
    img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
    h, w = img.shape[:2]
    return img, h, w


def read_code(img, h, w) -> tuple[str, int]:
    """Same band as the emu recipe: the glyphs sit between the title and the helper text."""
    band = img[int(h * 0.150):int(h * 0.300), int(w * 0.08):int(w * 0.62)]

    def rd(im):
        try:
            res, _ = OCR(im)
        except Exception:
            return ""
        digits = re.sub(r"\D", "", "".join(str(r[1]) for r in (res or [])))
        return digits[:6] if len(digits) >= 6 else ""

    votes = []
    raw = rd(cv2.resize(band, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC))
    if raw:
        votes.append(raw)
    inv = 255 - band
    for k in (5, 7, 3, 9):
        ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        op = 255 - cv2.morphologyEx(inv, cv2.MORPH_OPEN, ker)
        im = cv2.copyMakeBorder(cv2.resize(op, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC),
                                20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
        c = rd(im)
        if c:
            votes.append(c)
    if not votes:
        return "", 0
    best, n = Counter(votes).most_common(1)[0]
    return best, n


def main() -> int:
    global SERIAL
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", default=SERIAL)
    ap.add_argument("--rounds", type=int, default=8)
    a = ap.parse_args()
    SERIAL = a.serial

    nodes = dump()
    cont = find(nodes, "continue")
    if cont:
        print("challenge intro -> Continue", flush=True)
        tap_xy(cont[2], cont[3])
        end = time.time() + 40
        while time.time() < end:                     # the button spins while the challenge loads
            n2 = dump()
            if find(n2, "enter the code from the image", "code input entry field"):
                break
            time.sleep(2)

    for rnd in range(1, a.rounds + 1):
        nodes = dump()
        if any("feed_tab" in (n[0] + n[1]) for n in nodes):
            print("FEED reached", flush=True)
            return 0
        fld = find(nodes, "enter the code from the image", "code input entry field")
        if not fld:
            time_text = " ".join(n[0] or n[1] for n in nodes)[:200]
            print(f"round {rnd}: no captcha field -> {time_text}", flush=True)
            return 2
        img, h, w = grab_band()
        code, votes = read_code(img, h, w)
        print(f"round {rnd}: ocr={code!r} votes={votes}", flush=True)
        if not code:
            getnew = find(nodes, "get a new code")
            if getnew:
                tap_xy(getnew[2], getnew[3])
                time.sleep(3)
            continue
        tap_xy(fld[2], fld[3])
        time.sleep(0.8)
        shell("input keyevent 123")
        shell("input keyevent " + " ".join(["67"] * 8))
        shell(f"input text '{code}'")
        time.sleep(0.8)
        nxt = find(nodes, "next")
        if nxt:
            tap_xy(nxt[2], nxt[3])
        time.sleep(7)
        after = dump()
        if any("feed_tab" in (n[0] + n[1]) for n in after):
            print("FEED reached after code", code, flush=True)
            return 0
        if not find(after, "enter the code from the image"):
            print("captcha screen gone:", " | ".join((n[0] or n[1])[:40] for n in after[:6]), flush=True)
            return 0
        getnew = find(after, "get a new code")
        if getnew:
            tap_xy(getnew[2], getnew[3])
            time.sleep(3)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
