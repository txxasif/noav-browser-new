"""emu.direct_signup — direct IG email signup on Redroid (English UI) with the full appeal chain.

Learned manually 2026-10-28 (grabmail account nevuky0vo5mr, ig4):
  Get started/Create new account -> Sign up with email -> email code (grabmail/
  priyo) -> birthday (age gate: 30 -> confirm dialog -> OK) -> name ->
  username (keep valid suggestion) -> I agree -> human check -> image captcha
  (RapidOCR, same band/morph recipe as emu.igv2_ar) -> phone (full +E.164 typed
  straight in; the country prefix is NOT tappable) -> Zenex SMS -> video-selfie
  screen -> Upload photo instead -> pushed DCIM selfie -> gallery pick ->
  Submit -> appeal pending (~1h) -> parked Needs_Rest.

Returns {"status", "handle", "email", "phone", ...} where status is one of:
  banked (no check, home) | appeal (parked) | dead (unrecoverable step).
New file for the v3 DIRECT tab — existing flows untouched.
"""
from __future__ import annotations

import os
import random
import re
import time
from typing import Callable, Dict, List, Optional

from .adb import ChallengeRequired, DeadPhone, Device, EmuError, PhoneWall
from . import ui as U


class RestrictedDomain(EmuError):
    """IG refused the email domain ("We restrict certain activity...").

    Throttle/domain flag — the cure is a fresh inbox on the OTHER provider
    and (optionally) a new egress, never a retry with the same address.
    """

CODE_WAIT = 70
SMS_WAIT = 40            # default SMS window (IGV3_SMS_WAIT overrides)


def _grabmail_code(email: str, timeout_s: int = CODE_WAIT) -> str:
    import re as _re
    from core.grabmail_api import list_messages
    end = time.time() + timeout_s
    while time.time() < end:
        try:
            msgs = list_messages(email)
        except Exception:
            msgs = []
        for m in msgs:
            blob = " ".join(str(v) for v in m.values())
            if _re.search(r"instagram|meta|facebook", blob, _re.I):
                codes = _re.findall(r"\b(\d{5,8})\b", blob)
                if codes:
                    return codes[0]
        time.sleep(1.5)
    return ""


def _priyo_code(email: str, timeout_s: int = CODE_WAIT) -> str:
    try:
        from core import priyo_api as P
        return P.wait_code(email, timeout_s=timeout_s)
    except Exception:
        return ""


def _code_for(provider: str):
    return _priyo_code if provider == "priyo" else _grabmail_code


def _create_inbox(provider: str) -> str:
    if provider == "priyo":
        from core.priyo_api import create_inbox
    else:
        from core.grabmail_api import create_inbox
    return create_inbox()


class DirectSignup:
    def __init__(self, dev: Device, log=None, art_dir: Optional[str] = None,
                 provider: str = "grabmail"):
        from .flow import Onboarder
        self.dev = dev
        self.log = log or (lambda m: print(m, flush=True))
        self.provider = provider if provider in ("grabmail", "priyo") else "grabmail"
        try:
            self.sms_wait = max(10, min(600, int(os.environ.get("IGV3_SMS_WAIT", "40"))))
        except Exception:
            self.sms_wait = 40
        self.ob = Onboarder(dev, log=self.log, art_dir=art_dir)
        # Every tap on this chain is followed by a marker await (await_screen /
        # wait_change), so Onboarder's 2.5 s post-tap settle is dead time here.
        self.ob.settle_s = 0.8
        self.code_for = _code_for(self.provider)

    def low(self) -> str:
        return U.hay(U.parse_nodes(U.dump_tree(self.dev)))

    def wait_change(self, before: str = "", timeout: float = 10.0,
                    markers: Optional[List[str]] = None) -> str:
        """Return as soon as the screen changes (or shows a marker).

        Replaces fixed sleeps: polling a dump costs ~1s, so this is never
        slower than sleep-and-hope and usually 3-6s faster per step.
        """
        end = time.time() + timeout
        if not before:
            before = self.low()
        start_sig = U.sig(self.dev)
        while time.time() < end:
            # Pixels first (~0.12 s); the expensive dump only once the screen
            # actually moved (or right at the end).
            if U.wait_change_fast(self.dev, start_sig, timeout=min(2.0, timeout),
                                  poll=0.12):
                start_sig = U.sig(self.dev)
            try:
                low = self.low()
            except Exception:
                continue
            if markers and any(m in low for m in markers):
                return low
            if low != before:
                return low
        return self.low()

    def tap(self, label: str, timeout: int = 8) -> str:
        """Exact-button tap + wait for the screen to move. Returns the new hay."""
        before = self.low()
        ok = self.ob.tap_exact_button(label, timeout=timeout)
        if not ok:
            return before
        return self.wait_change(before, timeout=10.0)

    def await_screen(self, markers: List[str], timeout: float = 25.0,
                     fail: Optional[Dict[str, str]] = None, what: str = "next screen") -> str:
        """Poll until one of `markers` shows. Raises on a known error text in `fail`
        ({text: reason}); returns the last dump on timeout so the caller decides."""
        end = time.time() + timeout
        low = ""
        while time.time() < end:
            try:
                low = self.low()
            except Exception:
                time.sleep(0.25)
                continue
            if any(m in low for m in markers):
                return low
            for text, reason in (fail or {}).items():
                if text in low:
                    raise EmuError(f"{what}: {reason}")
            # A dump is 0.07 s through the uiautomator2 agent (2 s without it),
            # so the poll interval is what decides how fast a screen is seen.
            time.sleep(0.25)
        return low

    # -- email ------------------------------------------------------
    def signup_email(self, email: str) -> None:
        """Welcome/login -> create -> email form. Raises EmuError when lost."""
        # Poll for whichever entry screen renders (cold boxes are slow).
        ns = None
        # Cold start on a GApps box brings GMS/Play Services up with the app, so
        # the first screen can still be the launcher well past 5 s — poll on a
        # wall-clock budget, and re-issue the launch if the launcher is on top.
        deadline = time.time() + 30.0
        ns = None
        while time.time() < deadline:
            ns = U.parse_nodes(U.dump_tree(self.dev))
            low = U.hay(ns)
            if ("get started" in low or "create new account" in low
                    or "sign up with email" in low or "what's your email" in low):
                break
            if "battery charging" in low or "ethernet." in low:
                self.dev.shell("am start -W -n com.instagram.android/.activity.MainTabActivity",
                               timeout=60)
            time.sleep(0.5)
        if ns is None or not ("get started" in low or "create new account" in low
                              or "sign up with email" in low or "what's your email" in low):
            raise EmuError("signup entry never rendered")
        low = U.hay(ns)
        if "get started" in low and "already have a profile" in low:
            n = U.find_text(ns, ["get started"])
            if n:
                self.dev.tap(int(n["cx"]), int(n["cy"]))
                low = self.wait_change(markers=["create new account", "what's your mobile number"],
                                       timeout=12.0)
                ns = U.parse_nodes(U.dump_tree(self.dev))
        # "Create new account" lands on the PHONE screen; email signup is a link
        # at the bottom of it — and on a cold GApps box that screen can take
        # several seconds. Budget by wall clock, not by a fixed 6 tries.
        deadline = time.time() + 25.0
        low = U.hay(ns)
        while time.time() < deadline:
            if "sign up with email" in low or "what's your email" in low:
                break
            ns = U.parse_nodes(U.dump_tree(self.dev))
            low = U.hay(ns)
            if "sign up with email" in low or "what's your email" in low:
                break
            n = U.find_text(ns, ["create new account"])
            if n:
                self.dev.tap(int(n["cx"]), int(n["cy"]))
                time.sleep(2.0)
            time.sleep(0.4)
        if "sign up with email" not in low and "what's your email" not in low:
            raise EmuError("email form never appeared: " + self.low()[:120])
        low = self.low()
        if "sign up with email" in low and "what's your email" not in low:
            low = self.tap("Sign up with email")
            if "sign up with email" in low and "what's your email" not in low:
                raise EmuError("email signup entry not tappable")
        low = self.low()
        if "what's your email" not in low and "whats your email" not in low.replace("'", ""):
            raise EmuError("email form never appeared: " + low[:120])
        if not U.fill_edits(self.dev, [(0, email)], fast=True):
            raise EmuError("email field did not accept input")
        self.dev.key(111)
        time.sleep(0.3)
        self.ob.tap_exact_button("Next", timeout=8)
        try:
            low = self.await_screen(
                ["confirmation code", "enter the code", "birthday", "how old are you"], timeout=30.0,
                fail={"already taken": "email already used", "already linked": "email already used",
                      "enter a valid email": "email rejected as invalid",
                      "can't use this email": "email domain blocked", "can’t use this email": "email domain blocked",
                      "we restrict certain activity": "RESTRICT_DOMAIN",
                      "try again later": "rate limited", "something went wrong": "IG error after email"},
                what="email submit")
        except EmuError as exc:
            if "RESTRICT_DOMAIN" in str(exc):
                raise RestrictedDomain("domain flagged: " + email.split("@")[-1])
            raise
        if "confirmation code" not in low and "enter the code" not in low \
                and "birthday" not in low and "how old are you" not in low:
            raise EmuError("email submit went nowhere (30s): " + low[:120])

    def submit_email_code(self, email: str) -> None:
        low = self.low()
        if "confirmation code" not in low and "enter the code" not in low:
            return  # no code gate
        code = self.code_for(email)
        if not code:
            raise EmuError("no email OTP for " + email[:3] + "***")
        # Fetching the OTP takes seconds; IG can auto-advance in the meantime
        # (observed: the password screen was up and we typed the code into it).
        low = self.low()
        if "confirmation code" not in low and "enter the code" not in low:
            return
        # The field can take a beat to appear after the screen renders: retry
        # instead of failing on a single empty tree.
        ok = False
        for _ in range(8):
            if U.fill_edits(self.dev, [(0, code)], fast=True):
                ok = True
                break
            time.sleep(0.7)
        if not ok:
            raise EmuError("code field did not accept input")
        self.dev.key(111)
        time.sleep(0.5)
        # IG often AUTO-SUBMITS the code the moment the last digit lands. A
        # blind Next tap then hits the NEXT screen's button (observed on ig9:
        # "Create a password" -> "Password can't be empty"). Only press Next
        # while the code form is still on screen.
        here = self.low()
        if "confirmation code" in here or "enter the code" in here:
            self.ob.tap_exact_button("Next", timeout=8)
        low = self.await_screen(
            ["create a password", "birthday", "how old are you", "what's your name", "add your name",
             "create a username"],
            timeout=25.0,
            fail={"code isn't right": "email code rejected", "code isn’t right": "email code rejected",
                  "incorrect": "email code rejected", "expired": "email code expired"},
            what="email code")
        if "confirmation code" in low or "enter the code" in low:
            raise EmuError("email code rejected")

    # -- password (shown between the email code and the birthday) -------
    def create_password(self) -> str:
        """The app asks for a password right after the emailed code. Returns it ('' if no such screen)."""
        low = self.await_screen(["create a password", "birthday", "how old are you"], timeout=12.0,
                                what="password screen")
        if "create a password" not in low:
            return ""
        import random
        import string
        while True:
            pw = "".join(random.choice(string.ascii_letters + string.digits) for _ in range(11))
            if any(c.islower() for c in pw) and any(c.isupper() for c in pw) and any(c.isdigit() for c in pw):
                break
        if not U.fill_edits(self.dev, [(0, pw)], fast=True):
            raise EmuError("password field did not accept input")
        self.dev.key(111)
        time.sleep(0.3)
        if "create a password" in self.low():      # don't tap Next on the next screen
            self.ob.tap_exact_button("Next", timeout=8)
        low = self.await_screen(["birthday", "how old are you", "what's your name"], timeout=20.0,
                                what="password submit")
        if "create a password" in low:
            raise EmuError("password was not accepted")
        return pw

    # -- birthday (age gate) -----------------------------------------
    def birthday(self, age: int = 30) -> None:
        low = self.low()
        if "birthday" not in low and "how old are you" not in low:
            return
        # Learned live: the FIRST Next only raises the red "wrong info" error
        # state — the "How old are you?" age gate appears after the SECOND Next.
        for _ in range(3):
            if "how old are you" in low:
                break
            self.ob.tap_exact_button("Next", timeout=6)
            low = self.wait_change(low, timeout=8.0)
        if "how old are you" in low:
            if not U.fill_edits(self.dev, [(0, str(age))], fast=True):
                raise EmuError("age field did not accept input")
            self.dev.key(111)
            time.sleep(0.5)
            if not self.ob.tap_exact_button("Next", timeout=8):
                raise EmuError("age Next missing")
            low = self.wait_change(low, timeout=8.0)
            ns = U.parse_nodes(U.dump_tree(self.dev))
            ok = U.find_text(ns, ["ok"])
            if ok and "setting your birthday" in U.hay(ns):
                self.dev.tap(int(ok["cx"]), int(ok["cy"]))
                self.wait_change(timeout=8.0)

    # -- name / username / terms --------------------------------------
    def name_username_terms(self, display: str) -> str:
        low = self.low()
        if "what's your name" in low or "add your name" in low:
            if not U.fill_edits(self.dev, [(0, display)], fast=True):
                raise EmuError("name field did not accept input")
            self.dev.key(111)
            time.sleep(0.5)
            if not self.ob.tap_exact_button("Next", timeout=8):
                raise EmuError("name Next missing")
            low = self.wait_change(low, timeout=10.0)
        handle = ""
        if "create a username" in low or "choose username" in low:
            ns = U.parse_nodes(U.dump_tree(self.dev))
            eds = U.edits(ns)
            sug = str((eds[0].get("text") if eds else "") or "")
            if re.fullmatch(r"[A-Za-z0-9._]{3,30}", sug):
                handle = sug  # keep the valid suggestion (fill-once rule)
            else:
                handle = ("user" + sug[-6:] if sug else "user" + str(int(time.time()))[-6:])
                if not U.fill_edits(self.dev, [(0, handle)], fast=True):
                    raise EmuError("username field did not accept input")
                self.dev.key(111)
                time.sleep(0.5)
            if not self.ob.tap_exact_button("Next", timeout=8):
                raise EmuError("username Next missing")
            low = self.wait_change(low, timeout=10.0)
        if "agree to instagram" in low or ("i agree" in low and "finish creating" not in low):
            # The terms webview can flake ("Page isn't available") while the
            # account is still created server-side — tap, wait, move on.
            self.ob.tap_exact_button("I agree", timeout=8)
            self.wait_change(timeout=12.0, markers=["confirm you're human", "upload a verification selfie",
                                                   "video selfie", "mobile number", "instagrams"])
        return handle or display.replace(" ", "").lower()[:20]

    # -- captcha (RapidOCR, igv2_ar recipe) -----------------------------
    _OCR = None

    def _ocr(self):
        # One RapidOCR instance per process: loading the ONNX models costs
        # 3-5 s, and the meta + direct paths each solve a captcha per account.
        if DirectSignup._OCR is None:
            from rapidocr_onnxruntime import RapidOCR
            DirectSignup._OCR = RapidOCR()
        return DirectSignup._OCR

    @staticmethod
    def _six(res) -> str:
        digits = re.sub(r"\D", "", "".join(str(r[1]) for r in (res or [])))
        for i in range(0, max(1, len(digits) - 5)):
            if len(digits[i:i + 6]) == 6:
                return digits[i:i + 6]
        return ""

    def read_captcha(self, ocr) -> str:
        import cv2
        from collections import Counter
        _rc, out, _err = self.dev.run("exec-out", "screencap", "-p", timeout=30, binary=True)
        import numpy as np
        img = cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return ""
        h, w = img.shape[:2]
        band = img[int(h * 0.20):int(h * 0.335), int(w * 0.083):int(w * 0.926)]

        def read(im):
            try:
                res, _ = ocr(im)
            except Exception:
                return ""
            return self._six(res)

        votes = []
        raw = read(cv2.resize(band, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC))
        if raw:
            votes.append(raw)
        inv = 255 - band
        for k in (5, 7, 3):
            ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
            op = 255 - cv2.morphologyEx(inv, cv2.MORPH_OPEN, ker)
            im = cv2.copyMakeBorder(cv2.resize(op, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC),
                                    20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
            c = read(im)
            if c:
                votes.append(c)
            if len(votes) >= 2 and votes[-1] == votes[-2]:
                return c
        if not votes:
            return ""
        best, n = Counter(votes).most_common(1)[0]
        return best if n > 1 else votes[-1]

    def _band_sig(self):
        """Tiny signature of the captcha band — detects a refreshed image."""
        import cv2
        import numpy as np
        code, out, _ = self.dev.run("exec-out", "screencap", "-p", timeout=30, binary=True)
        img = cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return None
        h, w = img.shape[:2]
        band = img[int(h * 0.20):int(h * 0.335), int(w * 0.083):int(w * 0.926)]
        return cv2.resize(band, (64, 16), interpolation=cv2.INTER_AREA).astype("int16")

    def solve_captcha(self, attempts: int = 8) -> bool:
        """True when the captcha screen is gone (passed or moved on).

        v2 recipe (emu.igv2_ar): empty read -> "Get a new code"; same code
        twice -> stale image, refresh once; after submit watch up to 14s for
        the field to vanish or a rejection with a FRESH image (read at once).
        False when the image field never appears.
        """
        import numpy as _np
        try:
            ocr = self._ocr()
        except Exception as exc:  # noqa: BLE001
            raise EmuError(f"captcha OCR unavailable: {exc}")
        last = ""
        saw_field = False
        for i in range(1, attempts + 1):
            low = self.low()
            if "enter the code from the image" not in low and "confirm you're human" not in low.replace("'", ""):
                return saw_field  # gone: passed only if we actually solved one
            if "enter the code from the image" not in low:
                time.sleep(3)
                continue
            saw_field = True
            code = self.read_captcha(ocr)
            self.log(f"captcha {i}: read {code or '(none)'}")
            if not code:
                n = U.find_text(U.parse_nodes(U.dump_tree(self.dev)), ["get a new code"])
                if n:
                    self.dev.tap(int(n["cx"]), int(n["cy"]))
                    time.sleep(4)
                continue
            if code == last:
                self.log("captcha image not advancing — refreshing once")
                n = U.find_text(U.parse_nodes(U.dump_tree(self.dev)), ["get a new code"])
                if n:
                    self.dev.tap(int(n["cx"]), int(n["cy"]))
                    time.sleep(4)
                last = ""
                continue
            last = code
            if not U.fill_edits(self.dev, [(0, code)], fast=True):
                continue
            self.dev.key(111)
            time.sleep(0.5)
            before = self._band_sig()
            self.ob.tap_exact_button("Next", timeout=6)
            end = time.time() + 14
            while time.time() < end:
                low = self.low()
                if "enter the code from the image" not in low:
                    return True
                after = self._band_sig()
                if (before is not None and after is not None
                        and abs(after - before).mean() > 6):
                    break  # rejected + fresh image: read it right away
                time.sleep(0.5)
        low = self.low()
        return saw_field and "enter the code from the image" not in low

    # -- phone (Zenex) --------------------------------------------------
    # Guinea Republic ONLY (operator policy): preferred ranges in order,
    # override with IGV3_ZENEX_RANGES="224XXX,224YYY". No fallback to other
    # countries — a missing Guinea range fails loudly instead of spending
    # credit on a route the operator didn't approve.
    GUINEA_RANGES = ("224651XXX", "224657XXX", "224655XXX")

    def phone_wall(self) -> str:
        """Submit a fresh Guinea Zenex number, return it. Raises on failure."""
        low = self.low()
        if "mobile number" not in low and "phone number" not in low:
            return ""
        import json as _json
        key = ""
        try:
            key = (_json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                "..", "data", "igv2_zenex.json"))) or {}).get("key", "")
        except Exception:
            pass
        if not key:
            key = os.environ.get("IGV2_ZENEX_KEY", "")
        if not key:
            raise PhoneWall("no Zenex key for the phone wall")
        from .zenex import Zenex, BASE
        import requests as _rq
        z = Zenex(key)
        want = [r.strip() for r in os.environ.get("IGV3_ZENEX_RANGES", "").split(",") if r.strip()] \
            or list(self.GUINEA_RANGES)
        try:
            resp = _rq.get(f"{BASE}/v1/active-ranges", headers=z.h,
                           timeout=z.timeout).json()
            rows = (resp.get("data") or {}).get("active_ranges") or []
        except Exception:
            rows = []
        live = {str(r.get("range")): r for r in rows}
        # Match leniently: the operator pastes "393XXX7006", Zenex may publish
        # the same range in mixed case or with different trailing X padding.
        def _norm(rg: str) -> str:
            return str(rg or "").strip().upper()
        live_norm = {_norm(k): k for k in live}
        picked = None
        for rg in want:
            if _norm(rg) in live_norm:
                picked = live_norm[_norm(rg)]
                break
        if picked is None:
            # Operator typo / range rotated out: say so loudly, show what IS
            # live for that prefix, and let the caller put the row back.
            pref = _norm(want[0])[:3]
            near = [k for k in live_norm if _norm(k).startswith(pref)][:12]
            self.log(f"phone wall: range {want[0]!r} is NOT live on Zenex"
                     + (f" — live {pref}* : {', '.join(near)}" if near
                        else f" — no live range starts with {pref}; live examples: "
                             + ", ".join(list(live_norm)[:8])))
            raise PhoneWall("RANGE_NOT_LIVE want=%s live_%s=%s"
                            % (",".join(want), pref, ",".join(near) or "-"))
        self.log(f"phone wall: range {picked} chosen"
                 + ("" if os.environ.get("IGV3_ZENEX_RANGES") else " (Guinea default)"))
        num = z.get_number(picked)
        full = num["full_number"]
        self.log(f"phone wall: using {full[:6]}*** ({num.get('country', '')})")
        if not U.fill_edits(self.dev, [(0, "+" + full)], fast=True):
            raise EmuError("phone field did not accept input")
        self.dev.key(111)
        time.sleep(0.3)
        if not self.ob.tap_exact_button("Send code", timeout=8):
            raise EmuError("Send code missing")
        self.wait_change(timeout=12.0, markers=["confirmation code", "6-digit", "enter the code"])
        # SMS window: 40 s by default, operator-settable (IGV3_SMS_WAIT / the
        # v3 "SMS wait" field). No code inside the window -> the account is
        # dropped and deleted (DeadPhone), never parked on the code screen.
        wait_s = self.sms_wait
        self.log(f"phone wall: waiting {wait_s}s for the SMS")
        code = z.wait_code(full, timeout_s=wait_s)
        if not code:
            low_now = self.low()
            if any(k in low_now for k in ("too many", "couldn't send", "can’t send",
                                          "try again later", "blocked")):
                raise DeadPhone("SMS refused by Meta: " + low_now[:80])
            raise DeadPhone(f"no SMS in {wait_s}s for {full[:6]}***")
        if not U.fill_edits(self.dev, [(0, code)], fast=True):
            raise EmuError("sms field did not accept input")
        self.dev.key(111)
        time.sleep(0.3)
        self.ob.tap_exact_button("Next", timeout=6)
        self.wait_change(timeout=15.0, markers=["video selfie", "real person", "verification selfie",
                                                "home", "search"])
        return full

    # -- selfie ----------------------------------------------------------
    # Markers per selfie variant (learned live 2026-10-29 from a real dump):
    #   video intro : "Confirm you're a real person with a video selfie"
    #                 -> "Start video selfie" (bottom) + "Upload photo instead"
    #   photo screen: "Upload a verification selfie" -> "Upload a photo" button
    #                 -> bottom sheet ("Choose From Gallery" / "Take photo")
    #                 -> picker -> preview -> Submit (disabled until attached).
    SELFIE_MARKERS = ("upload a verification selfie", "upload a photo",
                      "record video instead", "video selfie", "real person")
    SHEET_MARKERS = ("choose from gallery", "take photo")
    PREVIEW_MARKERS = ("choose another photo", "change photo", "retake",
                       "remove photo", "photo selected")
    APPEAL_DONE = ("submitted an appeal", "we'll review", "we’ll review",
                   "review your appeal", "we received your", "thanks for confirming")
    # Labels that are never a gallery thumbnail.
    PICKER_SKIP = ("cancel", "albums", "photos", "back", "dismiss", "menu", "search",
                   "take photo", "choose from gallery", "more options", "download your",
                   "log out", "record video instead", "submit", "get a new code",
                   "allow", "next", "done", "add", "folders", "recent")

    def on_selfie_screen(self, low: Optional[str] = None) -> bool:
        low = self.low() if low is None else low
        return any(k in low for k in self.SELFIE_MARKERS)

    def push_selfie(self) -> str:
        try:
            from ai_config import get_random_selfie
            src = os.environ.get("IGV3_SELFIE_SRC") or get_random_selfie()
        except Exception:
            import sys as _sys
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            if root not in _sys.path:
                _sys.path.insert(0, root)
            from ai_config import get_random_selfie as _g
            src = os.environ.get("IGV3_SELFIE_SRC") or _g()
        # Fast single-file gallery add: one push + one MediaStore scan.
        # Old code spent ~60s+ here (2x broadcast 15s + 3x query 25s + sleeps).
        # Verified live 2026-11-08: push 52KB in 0.05s + one scan_file = picker-ready.
        if not self.dev.push(src, "/sdcard/DCIM/verify_selfie.jpg", timeout=30):
            raise EmuError("selfie push failed")
        self.dev.shell("content call --uri content://media/external/file "
                       "--method scan_file --arg /sdcard/DCIM/verify_selfie.jpg", timeout=10)
        self._ensure_media("/sdcard/DCIM/verify_selfie.jpg")
        return src

    def _ensure_media(self, dev_path: str) -> bool:
        """Guarantee a MediaStore row for the pushed file.

        `MEDIA_SCANNER_SCAN_FILE` is a no-op on some builds; an unscanned file
        is INVISIBLE in the picker (the sheet then only offers "Take photo").
        Verified live: `content call … --method scan_file --arg <path>` works
        on Redroid 13 when the broadcast is ignored.
        Fast: scan already done in push_selfie; one re-query only.
        """
        flat = dev_path.replace("/sdcard/", "/storage/emulated/0/")
        q = "content query --uri content://media/external/images/media --projection _data"
        _, out, _ = self.dev.shell(q, timeout=10)
        if flat in (out or ""):
            return True
        self.dev.shell(f"content call --uri content://media/external/file "
                       f"--method scan_file --arg {dev_path}", timeout=10)
        time.sleep(1.0)
        _, out, _ = self.dev.shell(q, timeout=10)
        if flat in (out or ""):
            return True
        self.log(f"selfie: {flat} not in MediaStore — the picker may show no photo")
        return False

    def _selfie_nodes(self) -> List[U.Node]:
        return U.parse_nodes(U.dump_tree(self.dev))

    def _flattened(self, nodes: List[U.Node]) -> str:
        return U.hay(nodes)

    def _open_photo_sheet(self, tries: int = 3) -> bool:
        """Video intro -> Upload photo instead; photo screen -> Upload a photo.
        True once the gallery sheet (Choose From Gallery / Take photo) is up.

        The sheet rows are `Button clickable="false"` inside a clickable row
        ViewGroup (dumped live) — so match the LABEL and tap its centre; the
        old `if x["click"]` filter saw no row at all and declared the binding
        dead on a screen that was working the whole time.
        """
        for _ in range(tries):
            ns = self._selfie_nodes()
            low = self._flattened(ns)
            if any(k in low for k in self.SHEET_MARKERS):
                return True
            n = U.find_text(ns, ["upload photo instead", "upload a photo",
                                 "upload photo", "choose a photo"])
            if n:
                label = str(n["desc"] or n["text"])
                self.dev.tap(int(n["cx"]), int(n["cy"]))
                # "Upload photo instead" goes to the photo screen (one more tap
                # needed); "Upload a photo" opens the sheet. Only the latter
                # can produce the sheet, so do not wait for it on the former.
                after = self.wait_change(low, timeout=6.0, markers=list(self.SHEET_MARKERS))
                if any(k in after for k in self.SHEET_MARKERS):
                    return True
                if "instead" not in label.lower():
                    self.log(f"selfie: tapped {label!r} — no sheet yet")
            else:
                time.sleep(2.0)
        return False

    @classmethod
    def _first_picker_cell(cls, nodes: List[U.Node], size: tuple):
        """Where to tap for the first gallery thumbnail (or None).

        Learned live 2026-10-29 — the two pickers differ:
          * system PhotoPicker: the whole cell is clickable
            (`FrameLayout`, desc "Photo taken on …") → tap its centre.
          * DocumentsUI (IG's GET_CONTENT picker): the cell itself is NOT
            clickable; the only clickable node is the ZOOM icon
            (`FrameLayout [244,773][367,896]`, desc "Preview the file X") inside
            `LinearLayout [61,773][367,1079]`. Tapping the icon enlarges the
            photo instead of selecting it (observed live), so climb to the
            containing cell and tap THAT.
        """
        w_screen, h_screen = size
        cands = []
        for n in nodes:
            if not n["click"]:
                continue
            blob = (str(n["text"]) + " " + str(n["desc"])).strip().lower()
            if any(k in blob for k in cls.PICKER_SKIP):
                continue
            cls_name = str(n["cls"]).rsplit(".", 1)[-1]
            if cls_name in ("EditText", "TextView", "CheckBox", "Switch", "Button"):
                continue
            w = int(n["x2"]) - int(n["x1"])
            h = int(n["y2"]) - int(n["y1"])
            if w < 100 or h < 100:
                continue                       # icons / ticks / drag handle
            if w > 0.7 * w_screen or h > 0.7 * h_screen:
                continue                       # scrim / whole page
            target = n
            if blob.startswith("preview the file") or "preview the file" in blob:
                target = cls._cell_of(nodes, n) or n
            named = any(k in blob for k in ("taken on", "photo", "image", "jpg", "png", "img_"))
            cands.append((0 if named else 1, int(target["y1"]), int(target["x1"]), target))
        if not cands:
            return None
        cands.sort(key=lambda t: (t[0], t[1], t[2]))
        return cands[0][3]

    @staticmethod
    def _cell_of(nodes: List[U.Node], node: U.Node) -> Optional[U.Node]:
        """Climb to the grid cell that contains `node` (the biggest ancestor that
        still looks like one item, not the whole page)."""
        best = None
        idx = int(node.get("parent", -1))
        seen = 0
        while 0 <= idx < len(nodes) and seen < 6:
            p = nodes[idx]
            pw = int(p["x2"]) - int(p["x1"])
            ph = int(p["y2"]) - int(p["y1"])
            if pw * ph > 0.5 * 1080 * 2400:
                break
            if pw > 0 and ph > 0:
                best = p
            idx = int(p.get("parent", -1))
            seen += 1
        return best

    def _pick_from_gallery(self, timeout: float = 45.0) -> bool:
        """Sheet -> Choose From Gallery -> picker -> preview. True once attached."""
        n = U.find_text(self._selfie_nodes(), ["choose from gallery"])
        if not n:
            self.log("selfie: no Choose From Gallery row in the sheet")
            return False
        self.dev.tap(int(n["cx"]), int(n["cy"]))
        self.log("selfie: tapped Choose From Gallery")
        self._last_sig = U.sig(self.dev)
        end = time.time() + timeout
        picked = False
        logged_ui = False
        while time.time() < end:
            # Cheap first: only dump when the pixels actually moved (a dump is
            # ~2 s solo / ~5 s with a second slot running).
            if not U.wait_change_fast(self.dev, self._last_sig, timeout=1.2):
                continue
            self._last_sig = U.sig(self.dev)
            ns = self._selfie_nodes()
            low = self._flattened(ns)
            if any(k in low for k in self.PREVIEW_MARKERS):
                return True
            # Media permission dialog (first run on a fresh box).
            if "allow" in low and ("photos" in low or "media" in low or "access" in low):
                a = U.find_text(ns, ["allow"])
                if a:
                    self.dev.tap(int(a["cx"]), int(a["cy"]))
                    self.log("selfie: media permission allowed")
                    continue
            if not picked:
                cell = self._first_picker_cell(ns, self.dev.screen_size())
                if cell:
                    if not logged_ui:
                        _, out, _ = self.dev.shell("dumpsys window | grep -m1 mCurrentFocus",
                                                   timeout=15)
                        self.log(f"selfie: picker up ({out.strip()[:80]})")
                        logged_ui = True
                    self.log(f"selfie: picking first cell "
                             f"({str(cell['desc'] or cell['text'])[:40]!r})")
                    self.dev.tap(int(cell["cx"]), int(cell["cy"]))
                    picked = True
                    end = max(end, time.time() + 25)
                    continue
                # No grid yet: the picker may still be loading — keep polling.
        self.log("selfie: picker never produced a preview")
        return False

    def _submit_selfie(self, timeout: float = 40.0) -> bool:
        """Tap the (now enabled) Submit and confirm the appeal went through."""
        end = time.time() + timeout
        tapped = False
        while time.time() < end:
            ns = self._selfie_nodes()
            low = self._flattened(ns)
            if any(k in low for k in self.APPEAL_DONE):
                return True
            if any(k in low for k in ("couldn't process", "can’t upload", "can't upload",
                                      "something went wrong")) and tapped:
                return False
            btn = next((x for x in ns if x["click"]
                        and str(x["desc"] or x["text"]).strip().lower() == "submit"), None)
            # Submit sits UNDER the sheet while it is open: never blind-tap it
            # (its centre collides with the "Choose From Gallery" row).
            if btn and btn.get("enabled", True) and not any(
                    k in low for k in self.SHEET_MARKERS):
                self.dev.tap(int(btn["cx"]), int(btn["cy"]))
                self.log("selfie: Submit pressed")
                tapped = True
                time.sleep(6)
                continue
            time.sleep(2.0)
        low = self.low()
        if any(k in low for k in self.APPEAL_DONE):
            return True
        # The checkpoint may clear without the appeal wording (it moves on to
        # the next screen) — that is still a submit, not a failure.
        return tapped and not self.on_selfie_screen(low)

    def selfie_appeal(self) -> bool:
        """Photo-instead path through the gallery. True once submitted.

        Chain (each leg evidence-backed from a live dump):
          video intro -> "Upload photo instead" -> photo screen ->
          "Upload a photo" -> bottom sheet -> "Choose From Gallery" ->
          system picker -> first cell -> preview -> "Submit".

        One force-stop + relaunch is still spent when the sheet never opens
        (that reseats the webview), but a screen that simply shows the sheet
        must never be reported as a dead binding.
        """
        self.push_selfie()
        for round_no in range(2):
            if self._open_photo_sheet():
                if self._pick_from_gallery():
                    return self._submit_selfie()
                # Sheet opened but the picker leg failed: retry once with a
                # fresh photo (a rejected/unscanned file is the usual cause).
                self.push_selfie()
                if self._open_photo_sheet(tries=1) and self._pick_from_gallery():
                    return self._submit_selfie()
                self.log(f"selfie: gallery leg failed (round {round_no + 1})")
            else:
                self.log(f"selfie: photo sheet never opened (round {round_no + 1})")
            if round_no > 0:
                break
            self.dev.shell("am force-stop com.instagram.android", timeout=20)
            time.sleep(8)
            self.dev.shell("am start -n com.instagram.android/.activity.MainTabActivity",
                           timeout=60)
            time.sleep(10)
        return False

    # -- full run ---------------------------------------------------------
    def run(self, display: str, max_steps: int = 60) -> Dict:
        """Direct signup end-to-end. See module docstring for result shape."""
        provider = self.provider
        if provider == "mailtm":
            from core.mailtm_api import create_inbox as _mk
        elif provider == "priyo":
            from core.priyo_api import create_inbox as _mk
        else:
            from core.grabmail_api import create_inbox as _mk
        email = _mk()
        if not email:
            raise EmuError("inbox provider returned no address")
        self.log(f"direct signup as {email[:3]}*** via {provider}")
        password = ""  # Meta email signup sets no password up front
        self.ob.hygiene()
        self.ob.snap("00_fresh")
        self.signup_email(email)
        self.ob.snap("01_email_submitted")
        self.submit_email_code(email)
        self.ob.snap("02_after_code")
        password = self.create_password() or password
        self.ob.snap("02b_after_password")
        self.birthday()
        self.ob.snap("03_after_birthday")
        handle = self.name_username_terms(display)
        self.ob.snap("04_after_terms")
        # Settle: the post-terms transition can take 10s+ (spinner/webview).
        # Branching on a mid-transition dump skips the human block and dies.
        low = ""
        for _ in range(14):
            low = self.low()
            if "page isn't available" in low or "page isn’t available" in low:
                # Seen live: the terms webview errors out; the human check only
                # appears after Refresh. Waiting here never gets past it.
                self.ob.tap_exact_button("Refresh", timeout=4)
                time.sleep(4)
                continue
            if ("confirm you're human" in low or "confirm youre human" in low.replace("'", "")
                    or U.on_home(U.parse_nodes(U.dump_tree(self.dev)))
                    or "enter the code from the image" in low
                    or "mobile number" in low or "phone number" in low
                    or "video selfie" in low or "real person" in low
                    or "upload a verification selfie" in low):
                break
            time.sleep(0.4)
        self.ob.snap("05_settled")
        phone = ""
        # Branch on WHICH human-check screen is up — the settle loop can stop
        # directly on the captcha / phone / selfie screen, not only on the
        # "confirm you're human" intro (that mismatch quit right at the captcha).
        human = ("confirm you're human" in low or "confirm youre human" in low.replace("'", "")
                 or "enter the code from the image" in low or "mobile number" in low
                 or "phone number" in low or self.on_selfie_screen(low))
        if human:
            if "enter the code from the image" not in low:
                for _ in range(5):
                    if ("mobile number" in low or "phone number" in low
                            or self.on_selfie_screen(low)):
                        break
                    n = U.find_text(U.parse_nodes(U.dump_tree(self.dev)), ["continue"])
                    if n:
                        self.dev.tap(int(n["cx"]), int(n["cy"]))
                    time.sleep(6)
                    low = self.low()
                    if "enter the code from the image" in low:
                        break
                self.ob.snap("06_after_continue")
            if "enter the code from the image" in low:
                if not self.solve_captcha():
                    raise ChallengeRequired("image captcha unsolved")
                self.ob.snap("07_captcha_done")
            phone = self.phone_wall()
            self.ob.snap("08_after_phone")
            low = self.low()
            if self.on_selfie_screen(low):
                if not self.selfie_appeal():
                    # Upload binding dead (seen live): park for a later retry
                    # instead of burning the number + account.
                    return {"status": "appeal_blocked", "handle": handle, "email": email,
                            "password": password, "phone": phone, "cookie": "",
                            "detail": "selfie upload binding dead"}
                return {"status": "appeal", "handle": handle, "email": email,
                        "password": password, "phone": phone, "cookie": "",
                        "detail": "selfie appeal submitted (~1h review)"}
        if U.on_home(U.parse_nodes(U.dump_tree(self.dev))):
            return {"status": "banked", "handle": handle, "email": email,
                    "password": password, "phone": phone, "cookie": "",
                    "detail": "direct signup reached home"}
        self.ob.snap("99_stalled")
        raise ChallengeRequired("direct signup stalled: " + self.low()[:120])
