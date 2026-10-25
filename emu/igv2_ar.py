"""emu.igv2_ar — Arabic Instagram creator: fresh signup -> human check -> cookie.

Implements the verified 2026-10-25 runbook (see Obsidian:
"IG v2 Creator — Arabic Signup → WARP → Cookie Runbook"):

    pm clear -> locale ar-SA -> login -> create -> email OTP -> password
    -> birthday -> name -> username -> terms -> wall -> image captcha
    -> outcome (restored | phone wall | appeal | pre-block)
    -> onboarding (skip, allow notifications)
    -> cookie from the IG app webview jar (authorization Bearer IGT:2 decode)

The cookie is the *app* session: the jar has no plaintext ``sessionid``; it only
carries ``authorization=Bearer IGT:2:<base64 {ds_user_id, sessionid}>``. We decode
that and merge it with the browser jar's ``datr`` to build the pool line.

No Meta-list account is consumed: this creates the Instagram account itself.
"""
from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from typing import Callable, Dict, List, Optional

IG_PKG = "com.instagram.android"
APP_COOKIE_DB = f"/data/data/{IG_PKG}/app_webview/Default/Cookies"
VIA_PKG = "mark.via.gp"
VIA_COOKIE_DB = f"/data/data/{VIA_PKG}/app_webview/Default/Cookies"
WEBVIEW_COOKIE_DB = "/data/data/org.chromium.webview_shell/app_webview/Default/Cookies"

AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

# Outcome markers (exact strings from the live Arabic UI).
M_RESTORED = "تمت استعادة"
M_APPEAL = "لقد أرسلت طعنًا"
M_PHONE = ("أدخل رقم هاتفك", "أضف رقم هاتف محمول")
M_PREBLOCK = ("We restrict certain activity", "نقيّد نشاطًا معينًا",
              "نحن نقيد معدل تكرار", "حاول مرة أخرى لاحقًا",
              "حدث خطأ غير متوقع")        # generic dead-end error page after the captcha   # Arabic rate-limit page (seen 2026-10-25)
M_RATE_LIMIT = ("نحن نقيد معدل تكرار", "We limit how often")   # modal can pop on ANY signup screen
M_CAPTCHA = "تأكيد أنك إنسان"
M_WALL = "يرجى تأكيد أنك إنسان"
M_CAPTCHA_FIELD = "أدخل الرمز الظاهر في الصورة"   # NB: M_CAPTCHA is a substring of M_WALL
M_BAD_EMAIL = "غير صالح"
M_FAILED_CODE = "فشل التحقق"


class ArPreblock(RuntimeError):
    """IG's rate-limit modal ("حاول مرة أخرى لاحقًا / نحن نقيد معدل تكرار…") — dead end for this
    identity+IP; ends the try at once as status 'preblock' (seen on the terms screen 2026-10-25)."""


class ArError(RuntimeError):
    pass


class ArabicCreator:
    def __init__(self, serial: str, log: Optional[Callable[[str], None]] = None,
                 art_dir: Optional[str] = None, timeout: int = 90):
        self.serial = serial
        self.log = log or (lambda m: print(m, flush=True))
        self.art_dir = art_dir
        self.timeout = timeout
        self._n = 0
        if art_dir:
            os.makedirs(art_dir, exist_ok=True)

    # ---------------- adb plumbing ----------------
    def sh(self, *args: str, timeout: Optional[int] = None) -> str:
        """adb with one self-heal retry.

        Containers get restarted (or adb drops) mid-cycle; without this the run
        dies with "device offline" / "not found" instead of reconnecting.
        """
        cmd = ["adb", "-s", self.serial, *args]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=timeout or self.timeout)
            out = p.stdout or ""
            err = (p.stderr or "") + out
        except subprocess.TimeoutExpired:
            return ""
        if "device offline" in err or "device not found" in err or "no devices" in err:
            self.log("adb dropped — reconnecting")
            try:
                subprocess.run(["adb", "connect", self.serial], capture_output=True, timeout=30)
                subprocess.run(["adb", "wait-for-device"], capture_output=True, timeout=120)
                p = subprocess.run(cmd, capture_output=True, text=True,
                                   timeout=timeout or self.timeout)
                out = p.stdout or ""
            except Exception:
                return ""
        return out

    def nodes(self) -> List[Dict[str, object]]:
        xml = self.sh("shell", "uiautomator dump /sdcard/ui.xml >/dev/null 2>&1; cat /sdcard/ui.xml")
        i = xml.find("<?xml")
        xml = xml[i:] if i >= 0 else xml
        out: List[Dict[str, object]] = []
        try:
            root = ET.fromstring(xml)
        except Exception:
            return out
        for e in root.iter("node"):
            a = e.attrib
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", a.get("bounds", ""))
            if not m:
                continue
            x1, y1, x2, y2 = map(int, m.groups())
            out.append({
                "t": a.get("text", "") or "", "d": a.get("content-desc", "") or "",
                "c": a.get("class", "") or "", "res": a.get("resource-id", "") or "",
                "clk": a.get("clickable") == "true", "foc": a.get("focused") == "true",
                "cx": (x1 + x2) // 2, "cy": (y1 + y2) // 2,
            })
        return out

    def snap(self, tag: str) -> None:
        if not self.art_dir:
            return
        self._n += 1
        base = os.path.join(self.art_dir, f"{self._n:02d}_{tag}")
        try:
            png = subprocess.run(["adb", "-s", self.serial, "exec-out", "screencap", "-p"],
                                 capture_output=True, timeout=self.timeout).stdout
            with open(base + ".png", "wb") as fh:
                fh.write(png)
            with open(base + ".xml", "w", encoding="utf-8") as fh:
                fh.write(self.sh("exec-out", "cat", "/sdcard/ui.xml"))
        except Exception:
            pass

    def tap(self, x: int, y: int, wait: float = 1.2) -> None:
        self.sh("shell", "input", "tap", str(x), str(y))
        time.sleep(wait)

    def type_text(self, text: str) -> None:
        self.sh("shell", "input", "text", text)

    def key(self, code: str, n: int = 1, gap: float = 0.06) -> None:
        if n <= 1:
            self.sh("shell", "input", "keyevent", code)
            return
        self.sh("shell", f"for i in $(seq 1 {n}); do input keyevent {code}; sleep {gap}; done",
                timeout=max(self.timeout, n))

    @staticmethod
    def screen_text(ns: List[Dict[str, object]]) -> str:
        return " ".join(str(n["t"]) + str(n["d"]) for n in ns)

    def find(self, ns, text: Optional[str] = None, desc: Optional[str] = None,
             clickable: Optional[bool] = True):
        for n in ns:
            if clickable is not None and n["clk"] != clickable:
                continue
            if text is not None and text not in str(n["t"]):
                continue
            if desc is not None and desc not in str(n["d"]):
                continue
            return n
        return None

    def _check_blocked(self, low: str) -> None:
        if any(m in low for m in M_RATE_LIMIT):
            raise ArPreblock(low[:80])

    def wait_for(self, needles, timeout_s: float = 12.0, poll: float = 0.8) -> bool:
        """Poll the screen until one of ``needles`` appears (replaces blind sleeps)."""
        end = time.time() + timeout_s
        while time.time() < end:
            low = self.screen_text(self.nodes())
            if any(n in low for n in needles):
                return True
            self._check_blocked(low)
            time.sleep(poll)
        return False

    def tap_label(self, label: str, tries: int = 4, wait: float = 2.5) -> bool:
        for _ in range(tries):
            ns = self.nodes()
            n = self.find(ns, desc=label) or self.find(ns, text=label)
            if not n:
                # Some identities label only a NON-clickable child View ("أوافق"/"التالي") and
                # leave the clickable Button unlabeled; the child's centre is inside the button.
                n = self.find(ns, desc=label, clickable=None) or self.find(ns, text=label, clickable=None)
            if n:
                self.tap(int(n["cx"]), int(n["cy"]), wait)
                return True
            time.sleep(0.5)
        return False

    def fill_first_edit(self, value: str, clear: int = 0, min_y: int = 0) -> bool:
        eds = [n for n in self.nodes() if "EditText" in str(n["c"]) and int(n["cy"]) > min_y]
        if not eds:
            return False
        self.tap(int(eds[0]["cx"]), int(eds[0]["cy"]), 0.5)
        if clear:
            self.key("123")            # MOVE_END
            self.key("67", n=clear)    # DEL
        self.type_text(value)
        time.sleep(0.4)
        return True

    # ---------------- device prep ----------------
    def ensure_arabic(self, reboot: bool = True) -> bool:
        loc = self.sh("shell", "getprop", "persist.sys.locale").strip()
        self.log(f"locale: {loc or '(unset)'}")
        if loc.startswith("ar"):
            return True
        if not reboot:
            return False
        self.log("switching device to ar-SA (reboot required)")
        self.sh("shell", "setprop persist.sys.locale ar-SA; setprop persist.sys.language ar; "
                         "setprop persist.sys.country SA")
        self.sh("shell", "reboot")
        time.sleep(10)
        subprocess.run(["adb", "-s", self.serial, "wait-for-device"], timeout=300)
        for _ in range(60):
            if self.sh("shell", "getprop", "sys.boot_completed").strip() == "1":
                break
            time.sleep(3)
        return self.sh("shell", "getprop", "persist.sys.locale").strip().startswith("ar")

    def clean_state(self) -> None:
        self.log("clean state: force-stop + pm clear IG")
        self.sh("shell", "am force-stop", IG_PKG)
        self.sh("shell", "pm", "clear", IG_PKG)
        time.sleep(2)

    def launch(self) -> None:
        for attempt in range(3):
            self.sh("shell", "am", "force-stop", IG_PKG)
            time.sleep(1)
            self.sh("shell", "am", "start", "-W", "-n", f"{IG_PKG}/.activity.MainTabActivity")
            for _ in range(20):
                time.sleep(2)
                foc = self._focus()
                if "permissioncontroller" in foc:
                    # A leftover system permission sheet covers IG and makes
                    # "am start" a no-op ("intent delivered to top-most instance").
                    self.log("dismissing system permission dialog")
                    self.sh("shell", "input", "keyevent", "4")
                    time.sleep(2)
                    self.sh("shell", "am", "start", "-n", f"{IG_PKG}/.activity.MainTabActivity")
                    continue
                if IG_PKG in foc and "WaitingForStringsActivity" not in foc:
                    return
                if "WaitingForStringsActivity" in foc:
                    self.log("launch: Arabic strings still installing")
                    break
            self.log(f"launch attempt {attempt + 1} not ready — retrying")
        raise ArError("IG did not come to foreground")

    # ---------------- signup ----------------
    def _focus(self) -> str:
        out = self.sh("shell", "dumpsys", "window")
        for line in out.splitlines():
            if "mCurrentFocus" in line:
                return line.strip()
        return ""

    def wait_ready(self, timeout_s: int = 200) -> str:
        """Wait for the signed-out login screen after launch.

        Two traps, both observed live:
          * ``WaitingForStringsActivity`` — IG re-downloads the Arabic pack
            (``pm clear`` wipes it) and the app *restarts*; taps during this
            window land nowhere and the dump shows the previous screen.
          * stale activity content right after ``am start``.
        So: require the focus to be the login activity AND the login strings
        to be present, and tolerate the strings-wait for a long time.
        """
        end = time.time() + timeout_s
        hard = getattr(self, "_deadline", None)
        if hard:
            end = min(end, hard)
        low = ""
        while time.time() < end:
            foc = self._focus()
            if "WaitingForStringsActivity" in foc:
                self.log("waiting: Arabic strings download (app restarting)")
                time.sleep(5)
                continue
            ns = self.nodes()
            low = self.screen_text(ns)
            if "إنشاء حساب جديد" in low or "تسجيل الدخول" in low or "بدء الاستخدام" in low:
                return low
            if any(m in low for m in M_PREBLOCK):
                return low
            if "كلمة سر" in low or "رمز التأكيد" in low:
                self.log("stale signup screen — forcing back to login")
                self.sh("shell", "am", "force-stop", IG_PKG)
                time.sleep(2)
                self.sh("shell", "am", "start", "-n", f"{IG_PKG}/.activity.MainTabActivity")
                time.sleep(8)
                continue
            time.sleep(2)
        return low

    def logout_if_signed_in(self) -> bool:
        """Real logout via deep link (keeps the 19 MB Arabic pack intact).

        ``pm clear`` is deliberately NOT used: it wipes the downloaded Arabic
        strings, so IG restarts into WaitingForStringsActivity and re-downloads
        ~19 MB on every cycle (that was the "app opens and closes" loop).
        """
        self.sh("shell", "am", "start", "-a", "android.intent.action.VIEW",
                "-d", "instagram://settings", IG_PKG)
        time.sleep(5)
        low = self.screen_text(self.nodes())
        if "تسجيل الخروج" not in low:
            for _ in range(10):
                self.sh("shell", "input", "swipe", "540", "1900", "540", "700", "280")
                time.sleep(1.2)
                low = self.screen_text(self.nodes())
                if "تسجيل الخروج" in low:
                    break
        n = self.find(self.nodes(), text="تسجيل الخروج") or self.find(self.nodes(), desc="تسجيل الخروج")
        if not n:
            return False
        self.log("logout: tapping تسجيل الخروج")
        self.tap(int(n["cx"]), int(n["cy"]), 4)
        conf = self.find(self.nodes(), text="تسجيل الخروج")
        if conf:
            self.tap(int(conf["cx"]), int(conf["cy"]), 8)
        self.log("logout: done")
        return True

    def rotate_identity(self) -> None:
        """New android_id + device name, WITHOUT touching app data.

        ``pm clear`` would reset identity too, but it also wipes the downloaded
        Arabic language pack (~19 MB re-download, and IG restarts into
        ``WaitingForStringsActivity`` — the "app opens and closes" loop).
        So identity is rotated via ``emu.fingerprint`` instead, which keeps
        ``/data/data/com.instagram.android`` intact.
        """
        try:
            from emu import fingerprint as fp
        except Exception as exc:  # noqa: BLE001
            self.log(f"identity: fingerprint module unavailable ({exc})")
            return
        try:
            seed = f"{self.serial}-{int(time.time())}"
            ident = fp.for_seed(seed)
            fp.apply_runtime(self._dev(), ident, only_if_unset=False,
                             log=lambda m: self.log(f"identity: {m}"))
            self.log(f"identity rotated: android_id={ident.android_id} model={ident.model}")
        except Exception as exc:  # noqa: BLE001
            self.log(f"identity rotation failed: {exc}")

    def _dev(self):
        from emu.adb import Device
        return Device(self.serial)

    PACK_KEEP = "/sdcard/igkeep"

    def hard_reset(self) -> bool:
        """True 'fresh device' for the app WITHOUT losing the Arabic pack.

        ``pm clear`` is the only reliable reset when an account is wedged at the
        phone gate (logout via settings is unreachable there) — but it deletes
        ``modules/i18n_ar_AR_*`` and IG then re-downloads ~19 MB and restarts
        into ``WaitingForStringsActivity`` (the "loading forever" loop).
        So: stash the Arabic pack, pm clear, restore it with the app's uid.
        """
        self.sh("shell", "root")
        time.sleep(2)
        app_dir = f"/data/data/{IG_PKG}"
        uid = self.sh("shell", "stat", "-c", "%u:%g", app_dir).strip() or "10077:10077"
        self.log(f"hard reset (keep Arabic pack, uid={uid})")
        self.sh("shell", f"rm -rf {self.PACK_KEEP}; mkdir -p {self.PACK_KEEP}")
        self.sh("shell", f"cp -a {app_dir}/modules/. {self.PACK_KEEP}/ 2>/dev/null")
        self.sh("shell", f"cp -a {app_dir}/app_strings {self.PACK_KEEP}/ 2>/dev/null")
        self.sh("shell", "am", "force-stop", IG_PKG)
        self.sh("shell", "pm", "clear", IG_PKG)
        time.sleep(2)
        self.sh("shell", f"mkdir -p {app_dir}/modules")
        self.sh("shell", f"cp -a {self.PACK_KEEP}/. {app_dir}/modules/ 2>/dev/null")
        self.sh("shell", f"[ -d {self.PACK_KEEP}/app_strings ] && cp -a {self.PACK_KEEP}/app_strings {app_dir}/ 2>/dev/null")
        self.sh("shell", f"chown -R {uid} {app_dir}/modules 2>/dev/null; "
                         f"chown -R {uid} {app_dir}/app_strings 2>/dev/null; "
                         f"restorecon -R {app_dir} 2>/dev/null")
        self.sh("shell", f"rm -rf {self.PACK_KEEP}")
        self.log("hard reset done")
        return True

    def clean_state(self) -> None:
        """Sign out + rotate identity; keep app data (Arabic pack survives).

        Falls back to ``hard_reset()`` when logout is impossible — which is the
        normal case once an account is parked on the phone gate.
        """
        if getattr(self, "skip_clean", False):      # caller already rotated + hard-reset
            return
        self.log("clean state: check state -> logout/reset -> identity rotate")
        self.sh("shell", "am", "force-stop", IG_PKG)
        time.sleep(1)
        # Fast path: already signed out -> nothing to clear, just rotate identity.
        self.sh("shell", "am", "start", "-n", f"{IG_PKG}/.activity.MainTabActivity")
        time.sleep(6)
        pre = self.screen_text(self.nodes())
        if "إنشاء حساب جديد" in pre or "تسجيل الدخول" in pre:
            self.log("already signed out — skipping logout/reset")
            self.rotate_identity()
            self.sh("shell", "am", "force-stop", IG_PKG)
            return
        ok = False
        try:
            ok = self.logout_if_signed_in()
        except Exception as exc:  # noqa: BLE001
            self.log(f"logout failed ({exc})")
        if not ok:
            self.log("logout unavailable (likely phone gate) — hard reset")
            self.hard_reset()
        self.rotate_identity()
        self.sh("shell", "am", "force-stop", IG_PKG)
        time.sleep(1)

    def advance(self, markers, timeout: float = 25.0, label: str = "التالي") -> bool:
        """Tap Next and wait for the NEXT screen's marker; re-tap if it has not moved.

        Through a proxy IG's async checks (username availability, OTP verify) leave Next
        inert for a few seconds — a single tap is silently dropped. The marker is checked
        BEFORE re-tapping, so a screen that already advanced is never tapped again.
        """
        end = time.time() + timeout
        while time.time() < end:
            self.tap_label(label, tries=1, wait=0.6)
            if self.wait_for(markers, 5.0, poll=0.4):    # also raises ArPreblock on the rate-limit modal
                return True
        return False

    def open_email_signup(self) -> None:
        for attempt in range(1, 4):
            # two entry variants: "إنشاء حساب جديد" (classic) / "بدء الاستخدام" (Join Instagram welcome)
            if not self.tap_label("إنشاء حساب جديد", tries=2, wait=0.8):
                self.tap_label("بدء الاستخدام", tries=2, wait=0.8)
            self.wait_for(["تسجيل بالبريد الإلكتروني", "ما بريدك"], 10, poll=0.4)
            for _ in range(6):
                self.tap_label("تسجيل بالبريد الإلكتروني", tries=1, wait=0.8)
                if self.wait_for(["ما بريدك الإلكتروني"], 5, poll=0.4):
                    return
            self.log(f"email screen not reached (attempt {attempt}) — retrying")
            low = self.screen_text(self.nodes())
            if "ما رقم هاتفك المحمول" in low:
                continue
            time.sleep(3)
        raise ArError("email screen not reached")

    def submit_email(self, email: str) -> None:
        self.fill_first_edit(email)
        if not self.advance(["رمز التأكيد", "إدخال رمز"], 25):
            raise ArError("email screen: next did not advance")

    def submit_code(self, code: str) -> None:
        self.fill_first_edit(code, clear=0)
        self.advance(["إنشاء كلمة سر", "تاريخ ميلادك"], 25)

    def set_password(self, password: str) -> None:
        self.fill_first_edit(password, clear=20)
        self.advance(["تاريخ ميلادك"], 25)

    def set_birthday(self, year: int = 1995) -> None:
        n = self.find(self.nodes(), desc="تاريخ الميلاد")
        if n:
            self.tap(int(n["cx"]), int(n["cy"]), 3)

        def year_now():
            for x in self.nodes():
                if "numberpicker_input" in str(x["res"]):
                    v = str(x["t"]).translate(AR_DIGITS)
                    if v.isdigit() and int(v) > 1900:
                        return int(v), x
            return None, None

        cur, node = year_now()
        for _ in range(5):                  # picker animates in; poll, re-tap once if absent
            if node:
                break
            time.sleep(1.0)
            cur, node = year_now()
            if not node and _ == 2:
                n = self.find(self.nodes(), desc="تاريخ الميلاد")
                if n:
                    self.tap(int(n["cx"]), int(n["cy"]), 2)
        if not node:
            raise ArError("birthday picker did not open")
        # Measured 2026-10-25: a swipe-down fling moves ~4 years; a keyevent burst
        # is swallowed by the scroll animation (30 presses = 1 year) but ONE press
        # per 0.4 s moves exactly 1 year (19 = older, 20 = newer). So: coarse
        # swipes in a single shell, then exact spaced presses, verify, repeat.
        # Taking focus (tap) opens the soft keyboard and MOVES the whole dialog, so the
        # picker position is re-read from every dump and the focus tap is only done
        # right before key presses.
        t_b = time.time()
        for rnd in range(6):
            cur, node = year_now()
            if cur is None or cur == year:
                break
            cx, cy = int(node["cx"]), int(node["cy"])
            diff = cur - year
            if abs(diff) > 6:
                n_sw = (abs(diff) - 2) // 4
                y1, y2 = (cy - 200, cy + 200) if diff > 0 else (cy + 200, cy - 200)
                self.sh("shell", f"for i in $(seq 1 {n_sw}); do input swipe {cx} {y1} {cx} {y2} 80; "
                                 f"sleep 0.7; done", timeout=max(self.timeout, n_sw * 2))
                time.sleep(0.9)
                self.log(f"birthday: round {rnd} swiped x{n_sw} from {cur} ({time.time() - t_b:.0f}s)")
                continue
            self.tap(cx, cy, 0.5)
            key = "19" if diff > 0 else "20"
            self.sh("shell", f"for i in $(seq 1 {abs(diff)}); do input keyevent {key}; sleep 0.4; done",
                    timeout=max(self.timeout, abs(diff)))
            time.sleep(0.8)
            self.log(f"birthday: round {rnd} pressed {key} x{abs(diff)} from {cur} ({time.time() - t_b:.0f}s)")
        final, _ = year_now()
        self.log(f"birthday year: {final}")
        if final != year:
            raise ArError(f"birthday year did not land on {year} (got {final})")
        self.tap_label("تعيين", wait=2.5)
        # The form can still show 'خطأ' after Set (stale/invalid combination);
        # reopen and re-apply once before giving up.
        # NB: "خطأ" is ALWAYS in that field's a11y label ("...,خطأ: ,,"), valid or not;
        # the real invalid signal is an age of ٠.
        if "(٠ عام)" in self.screen_text(self.nodes()):
            self.log("birthday shows خطأ after Set — re-applying")
            n = self.find(self.nodes(), desc="تاريخ الميلاد")
            if n:
                self.tap(int(n["cx"]), int(n["cy"]), 3)
                cur2, node2 = year_now()
                if node2:
                    self.tap(int(node2["cx"]), int(node2["cy"]), 1.0)
                    if cur2 is not None:
                        key = "19" if cur2 > year else "20"
                        if cur2 != year:
                            self.key(key, n=min(abs(cur2 - year) * 3, 60), gap=0.06)
                            time.sleep(1.2)
                self.tap_label("تعيين", wait=2.5)
        self.advance(["ما اسمك"], 20)

    def set_name(self, display: str) -> None:
        self.fill_first_edit(display)
        self.advance(["اسم المستخدم"], 25)

    def set_username(self, username: str) -> None:
        self.fill_first_edit(username, clear=40)
        self.advance(["أوافق", "الموافقة"], 30)

    def accept_terms(self) -> None:
        if not self.tap_label("أوافق", wait=3):
            self._check_blocked(self.screen_text(self.nodes()))
            raise ArError("terms accept button not found")

    def pass_wall(self) -> None:
        """The 'confirm you're human' interstitial before the captcha.

        M_CAPTCHA is a substring of the wall text, so the wall must NOT be waited on
        with it: the button can take ~30 s to appear (spinner), then tap it and wait
        for the captcha's own input hint (or an immediate outcome).
        """
        end = time.time() + 60
        while time.time() < end:
            ns = self.nodes()
            low = self.screen_text(ns)
            self._check_blocked(low)                      # the rate-limit modal can cover this screen too
            if M_CAPTCHA_FIELD in low or M_RESTORED in low or any(m in low for m in M_PHONE):
                return
            n = self.find(ns, desc="متابعة") or self.find(ns, text="متابعة")
            if n and M_WALL in low:
                self.tap(int(n["cx"]), int(n["cy"]), 0.8)
                self.wait_for([M_CAPTCHA_FIELD, M_RESTORED, *M_PHONE], 25, poll=0.5)
                return
            time.sleep(0.7)

    # ---------------- captcha ----------------
    def _ocr(self):
        try:
            from rapidocr_onnxruntime import RapidOCR  # noqa: WPS433
        except Exception as exc:  # pragma: no cover
            raise ArError(
                "rapidocr_onnxruntime missing — install it in the runtime that runs the "
                f"creator (pip install rapidocr-onnxruntime): {exc}") from exc
        return RapidOCR()

    def _capture_gray(self):
        import cv2
        import numpy as np
        png = subprocess.run(["adb", "-s", self.serial, "exec-out", "screencap", "-p"],
                             capture_output=True, timeout=self.timeout).stdout
        return cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)

    @staticmethod
    def _six(res) -> str:
        digits = re.sub(r"\D", "", "".join(str(r[1]) for r in (res or [])))
        for i in range(0, max(1, len(digits) - 5)):
            if len(digits[i:i + 6]) == 6:
                return digits[i:i + 6]
        return ""

    def read_captcha(self, ocr) -> str:
        """Glyphs sit at ~20-33% of the screen height.

        1. RAW upscale (x3) — accurate on the lighter generation; thresholding kills it.
        2. Heavier strike-through variants return nothing raw. The digits are bold and the
           strike lines thin, so a morphological OPENING (5/7 px) erases the lines and
           keeps the digits; read x2 with padding and take the majority (verified live
           2026-10-25: raw '', open5/open7 -> the true 6 digits at 0.81+).
        """
        import cv2
        from collections import Counter
        img = self._capture_gray()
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
                return c                          # two reads agree — stop early
        if not votes:
            return ""
        best, n = Counter(votes).most_common(1)[0]
        # no agreement: a morph read beats the raw one (raw reads the strike lines as digits)
        return best if n > 1 else votes[-1]

    def _band_sig(self):
        import cv2
        img = self._capture_gray()
        h, w = img.shape[:2]
        band = img[int(h * 0.20):int(h * 0.335), int(w * 0.083):int(w * 0.926)]
        return cv2.resize(band, (64, 16), interpolation=cv2.INTER_AREA).astype("int16")

    def solve_captcha(self, attempts: int = 8) -> str:
        """Returns 'passed' | 'phone' | 'appeal' | 'dead'."""
        ocr = self._ocr()
        last = ""
        for i in range(1, attempts + 1):
            ns = self.nodes()
            low = self.screen_text(ns)
            if M_CAPTCHA_FIELD not in low:
                return self._classified(low)
            code = self.read_captcha(ocr)
            self.log(f"captcha {i}: read {code or '(none)'}")
            if not code:
                self.tap_label("الحصول على رمز جديد", wait=4)
                continue
            if code == last:
                self.log("captcha image not advancing — refreshing once")
                self.tap_label("الحصول على رمز جديد", wait=4)
                last = ""
                continue
            last = code
            self.fill_first_edit(code, clear=0, min_y=300)
            nx = self.find(self.nodes(), desc="التالي") or self.find(self.nodes(), text="التالي")
            if not nx:
                self.log("captcha: no next button")
                return "dead"
            before = self._band_sig()
            self.tap(int(nx["cx"]), int(nx["cy"]), 0.8)
            end = time.time() + 14
            while time.time() < end:
                low = self.screen_text(self.nodes())
                if M_CAPTCHA_FIELD not in low:
                    return self._classified(low)
                if "فشل التحقق" in low and abs(self._band_sig() - before).mean() > 6:
                    break                           # rejected + fresh image: read it right away
                time.sleep(0.4)
        return "dead"

    def _classified(self, low: str) -> str:
        """classify() + diagnostics: an unrecognised screen is logged and snapshotted."""
        res = self.classify(low)
        if res == "dead":
            self.log(f"post-captcha screen not recognised: {low[:160]!r}")
            self.snap("post_captcha")
        return res

    @staticmethod
    def classify(low: str) -> str:
        if M_RESTORED in low:
            return "passed"
        if any(m in low for m in M_PHONE):
            return "phone"
        if M_APPEAL in low:
            return "appeal"
        if any(m in low for m in M_PREBLOCK):
            return "preblock"
        return "dead"

    # ---------------- onboarding ----------------
    def finish_onboarding(self) -> str:
        """Skip everything; deny contacts, allow notifications (v2 policy).

        Returns 'home' | 'phone' | 'unknown' — the phone gate often appears
        AFTER onboarding, so it must be classified here too.
        """
        self.tap_label("تم", wait=5, tries=2)
        for _ in range(22):
            ns = self.nodes()
            low = self.screen_text(ns)
            if M_APPEAL in low:
                self.log("onboarding: account is under verification (appeal screen)")
                return "appeal"
            if any(m in low for m in M_PHONE):
                self.log("onboarding: phone wall")
                return "phone"
            if "التالي" not in low and ("تم" not in low) and \
                    any(k in low for k in ("ريلز", "الرئيسية", "بحث")):
                self.log("onboarding: home reached")
                return "home"
            # skip-first: never match bare متابعة on onboarding (it is the
            # "follow friends" CTA and launches Facebook OAuth).
            n = self.find(ns, desc="تخطي") or self.find(ns, text="تخطي")
            if n:
                self.tap(int(n["cx"]), int(n["cy"]), 4)
                continue
            n = self.find(ns, text="عدم السماح") or self.find(ns, desc="عدم السماح")
            if n:                                    # contacts permission
                self.tap(int(n["cx"]), int(n["cy"]), 4)
                continue
            n = self.find(ns, text="سماح") or self.find(ns, desc="سماح")
            if n:                                    # notifications permission
                self.tap(int(n["cx"]), int(n["cy"]), 4)
                continue
            n = self.find(ns, desc="التالي")
            if n:
                self.tap(int(n["cx"]), int(n["cy"]), 5)
                continue
            n = self.find(ns, text="تم")
            if n:
                self.tap(int(n["cx"]), int(n["cy"]), 5)
                continue
            time.sleep(2)
        self.log("onboarding: stopped after step budget")
        return "unknown"

    # ---------------- cookie ----------------
    def _read_jar(self, remote: str) -> Dict[str, str]:
        self.sh("root")
        time.sleep(2)
        tmp = os.path.join(tempfile.gettempdir(), f"jar_{int(time.time())}.db")
        self.sh("shell", f"cp {remote} /sdcard/_jar.db 2>/dev/null; chmod 644 /sdcard/_jar.db")
        subprocess.run(["adb", "-s", self.serial, "pull", "/sdcard/_jar.db", tmp],
                       capture_output=True, timeout=self.timeout)
        out: Dict[str, str] = {}
        try:
            conn = sqlite3.connect(tmp)
            for name, value in conn.execute(
                    "select name,value from cookies where host_key like '%instagram%'"):
                if value:
                    out[name] = value
        except Exception:
            pass
        finally:
            try:
                os.unlink(tmp)
            except Exception:
                pass
        return out

    def extract_cookie(self, username: str, password: str) -> str:
        """Return ONLY the cookie pairs (datr=..; ig_did=..; sessionid=..; ...).

        The DB ``cookies`` column must hold the bare cookie string because the
        pool/rename/submit code sends it as a Cookie header. The one-line
        ``username|password|<cookies>`` form is composed at display time.
        """
        app = self._read_jar(APP_COOKIE_DB)
        auth = app.get("authorization", "")
        if not auth.startswith("Bearer IGT:2:"):
            return ""
        tok = auth.split("Bearer IGT:2:", 1)[1]
        try:
            payload = json.loads(base64.b64decode(tok + "=" * (-len(tok) % 4)))
        except Exception:
            return ""
        sid = payload.get("sessionid", "")
        dsid = payload.get("ds_user_id", "")
        if not sid:
            return ""
        datr = self._read_jar(VIA_COOKIE_DB).get("datr", "")
        parts = [f"datr={datr}" if datr else ""]
        if app.get("ig_did"):
            parts.append(f"ig_did={app['ig_did']}")
        parts.append(f"sessionid={sid}")
        parts.append(f"ds_user_id={dsid}")
        if app.get("rur"):
            parts.append(f"rur={app['rur']}")
        return "; ".join(p for p in parts if p)

    # ---------------- orchestration ----------------
    def run(self, *a, **kw) -> Dict[str, str]:
        try:
            return self._run(*a, **kw)
        except ArPreblock as exc:
            self.snap("ratelimit")
            self.log(f"rate-limit modal — dead end: {exc}")
            return {"status": "preblock", "handle": "", "cookie": "",
                    "detail": "rate-limit modal during signup (dead end)"}

    def _run(self, email: str, password: str, display: str, username: str,
             code_fetcher: Optional[Callable[[], str]] = None,
             year: int = 1995, deadline_s: int = 900) -> Dict[str, str]:
        """Full pipeline. Returns {status, handle, cookie, detail}.

        ``deadline_s`` is a hard ceiling: a wedged screen must never spin
        forever ("loading and loading").
        """
        self._deadline = time.time() + deadline_s
        self.ensure_arabic()
        self.clean_state()
        self.launch()
        low = self.wait_ready()
        self.snap("login")
        if M_PREBLOCK[0] in low:
            return {"status": "preblock", "handle": "", "cookie": "",
                    "detail": "device restricted before signup"}
        if "إنشاء حساب جديد" not in low and "بدء الاستخدام" not in low:
            return {"status": "no_login_screen", "handle": "", "cookie": "",
                    "detail": f"login screen never appeared: {low[:80]}"}

        self.open_email_signup()
        self.snap("email")
        self.submit_email(email)
        self.snap("code")
        if not code_fetcher:
            raise ArError("code_fetcher required")
        code = code_fetcher()
        if not code:
            return {"status": "no_email_code", "handle": "", "cookie": "",
                    "detail": f"no OTP arrived for {email}"}
        self.submit_code(code)
        self.snap("password")
        self.set_password(password)
        self.snap("birthday")
        self.set_birthday(year)
        self.snap("name")
        self.set_name(display)
        self.snap("username")
        self.set_username(username)
        self.snap("terms")
        self.accept_terms()
        self.snap("wall")
        self.pass_wall()

        outcome = self.solve_captcha()
        self.log(f"signup outcome: {outcome}")
        if outcome != "passed":
            return {"status": outcome, "handle": "", "cookie": "",
                    "detail": f"post-captcha outcome: {outcome}"}

        self.snap("restored")
        ob = self.finish_onboarding()
        self.snap("onboarded")
        if ob == "phone":
            return {"status": "phone", "handle": username, "cookie": "",
                    "detail": "phone wall after onboarding (no skip exists)"}
        if ob == "appeal":
            return {"status": "appeal", "handle": username, "cookie": "",
                    "detail": "under verification (appeal screen)"}

        cookie = self.extract_cookie(username, password)
        if not cookie:
            # Restored but parked on "we'll take another look" (appeal): the app holds no
            # token yet — the caller finishes it through the browser.
            appeal = M_APPEAL in self.screen_text(self.nodes())
            return {"status": "appeal" if appeal else "no_cookie", "handle": username, "cookie": "",
                    "detail": "under verification (appeal screen)" if appeal
                    else "app jar had no authorization/sessionid"}
        return {"status": "banked", "handle": username, "cookie": cookie,
                "detail": f"cookie {len(cookie)} chars"}
