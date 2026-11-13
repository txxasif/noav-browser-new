"""otp_v2.py — OTP Lab v2: TG bot numbers -> Facebook recovery -> OTP.

Only the TG bot supplies numbers (no Zenex).

Per number (fast path, one reused browser context per worker):
  facebook.com/login/identify -> number -> Continue -> SMS radio -> Continue
  -> "Confirm your account" -> resend at FIRST_WAIT then every RESEND_EVERY,
     hard cap MAX_WAIT -> OTP from the OWNING account's DM -> record -> next.

Human check modal: --human solve (Visual-AI extension) | --human quit (skip number).
Block: --nord-rotate rotates to a NordVPN server in --vpn-country (default IT), one retry.

Output: data/otp_v2.json (rows + status) and one JSON line per event on stdout.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import queue
import random
import re
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / "engine" / "ms-playwright"))

from telethon import TelegramClient, events  # noqa: E402

API_ID = 34865374
API_HASH = "872a5c7f57aff3defe149a39aed29897"
SESS_DIR = ROOT / "data" / "tg_sessions"
BOT = "aznumber87_bot"
GROUP = -1003867639551
OUT = ROOT / "data" / "otp_v2.json"
USED = ROOT / "data" / "otp_v2_used.json"
GATE = ROOT / "data" / "otp_v2_gate.json"
BAL = ROOT / "data" / "otp_v2_bal.json"

FIRST_WAIT, RESEND_EVERY, MAX_WAIT = 5.0, 4.0, 75.0
T0 = time.time()
OK_COUNT = [0]
FAIL_COUNT = [0]
GUARD_HITS = [0]
LAST_ROT = [0.0]
ROT_LOCK = threading.Lock()


def log(msg: str, **kw) -> None:
    rec = {"t": time.time(), "msg": msg, **kw}
    print(json.dumps(rec), flush=True)


# --------------------------------------------------------------------- results
_lock = threading.Lock()


def _read_out() -> dict:
    try:
        return json.loads(OUT.read_text())
    except Exception:
        return {"status": "idle", "started_at": 0, "rows": [], "log": []}


def save(**patch) -> dict:
    with _lock:
        d = _read_out()
        d.update(patch)
        d["rows"] = d.get("rows", [])[-2000:]
        d["log"] = d.get("log", [])[-400:]
        OUT.write_text(json.dumps(d, indent=1))
        return d


def _cache_read(path, default):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def gate_ok(acc: str, ttl: int = 3600) -> bool:
    return time.time() - _cache_read(GATE, {}).get(acc, 0) < ttl


def gate_mark(acc: str) -> None:
    d = _cache_read(GATE, {}); d[acc] = time.time()
    try: GATE.write_text(json.dumps(d))
    except Exception: pass


def bal_cached(acc: str, ttl: int = 600):
    d = _cache_read(BAL, {}).get(acc)
    if isinstance(d, dict) and time.time() - d.get("ts", 0) < ttl:
        return d.get("bal")
    return None


def bal_mark(acc: str, bal) -> None:
    d = _cache_read(BAL, {}); d[acc] = {"bal": bal, "ts": time.time()}
    try: BAL.write_text(json.dumps(d))
    except Exception: pass


def used_read() -> set:
    try:
        return set(json.loads(USED.read_text()))
    except Exception:
        return set()


def used_add(phone: str) -> None:
    s = used_read()
    s.add(re.sub(r"\D", "", phone))
    try:
        USED.write_text(json.dumps(sorted(s)))
    except Exception:
        pass


def add_row(**row) -> None:
    d = _read_out()
    rows = d.get("rows", [])
    rows.append(row)
    save(rows=rows)


def add_log(msg: str) -> None:
    d = _read_out()
    lg = d.get("log", [])
    lg.append({"t": time.strftime("%H:%M:%S"), "msg": msg})
    save(log=lg)
    log(msg)


def country_prefix(country: str) -> str:
    """Dial prefix expected for the creator (Italy New Create -> 39); '' = unknown, no filtering."""
    w = (country or "").lower().split()
    return {"italy": "39", "ethiopia": "251", "germany": "49", "cambodia": "855"}.get(w[0] if w else "", "")


# ------------------------------------------------------------------ tg side
UNLIMITED = 10 ** 6


class Hub:
    """Telegram side = tg_numbers.TgNumbers (ONE shared pool, fetched on demand, one bot walk at a time).

    Creators call next_number() whenever they are free: the pool refills itself from the next healthy
    session (Change Number = 3 numbers, bulk = a whole batch), so 40 creators work with 6 sessions.
    OTPs land in the same box (bot DM + OTP group, new and edited messages).
    """

    def __init__(self, accounts: list[str], service: str, country: str, mode: str, count: int,
                 bot: str = "az"):
        from tg_numbers import TgNumbers
        self.tg = TgNumbers(session=",".join(accounts) if accounts else "all", service=service, bot=bot,
                            country=country, mode=mode, count=count, log=add_log)
        self.clients = self.tg.clients
        self.box = self.tg.box
        self.box_lock = self.tg.lock
        self.issued = 0
        self.handed = 0
        self.issue_lock = threading.Lock()
        add_log(f"hub ready: {', '.join(self.clients)}")

    def next_number(self, total: int):
        """(phone, session-name|None) or None when the run's quota is reached / no session can give one."""
        with self.issue_lock:
            if self.issued >= total:
                return None
            self.issued += 1
        try:
            # size the next bulk batch to the numbers NOT YET HANDED OUT (requests in flight all still need one)
            self.tg.want_hint = max(1, total - self.handed)
            d = self.tg.get_number()
            with self.issue_lock:
                self.handed += 1
        except Exception as e:  # noqa: BLE001
            with self.issue_lock:
                self.issued -= 1
            add_log(f"no more numbers: {str(e)[:160]}")
            return None
        return d["number"], None

    def wait_otp(self, phone: str, since: float, secs: float, acc: str | None = None):
        full = re.sub(r"\D", "", phone)
        suffix = full[-4:]
        end = time.time() + secs
        while time.time() < end:
            with self.box_lock:
                for r in reversed(self.box):
                    if r["ts"] < since:
                        continue
                    if r.get("num") == full or (r.get("suffix") == suffix and r.get("src") == "group"):
                        return r["otp"]
            time.sleep(0.4)
        return None

    def reconnect_all(self):
        async def _re():
            for acc, c in list(self.tg.clients.items()):
                try:
                    if not c.is_connected():
                        await c.connect()
                        add_log(f"[{acc}] reconnected after VPN swap")
                except Exception as e:  # noqa: BLE001
                    add_log(f"[{acc}] reconnect failed: {type(e).__name__}")
        try:
            self.tg.call(_re(), timeout=90)
        except Exception:  # noqa: BLE001
            pass

    def press_batch(self, acc=None, which="used"):
        return self.tg.release_batch()

    def unused(self) -> int:
        return self.tg.unused()

    def done(self, phone: str) -> None:
        self.tg.done(phone)


# ------------------------------------------------------------------ browser
def _clear(page) -> None:
    try:
        page.context.clear_cookies()
        page.evaluate("() => { try { localStorage.clear(); sessionStorage.clear(); } catch(e){} }")
    except Exception:
        pass


def _txt(page) -> str:
    try:
        return page.inner_text("body")
    except Exception:
        return ""


def _tap(page, name, exact=False):
    """Click by accessible role, then by link, then by visible text.

    Mobile FB renders most actions as <div role=button> *and* as <a>, and the label sits in
    a nested span — `get_by_role("button")` alone missed "Continue" on m.facebook.com.
    """
    for attempt in (
        lambda: page.get_by_role("button", name=name, exact=exact),
        lambda: page.get_by_role("link", name=name, exact=exact),
        lambda: page.locator(f'[role="button"]:has-text("{name}")'),
        lambda: page.locator(f'div[role="button"]:text-is("{name}")'),
    ):
        try:
            loc = attempt()
            if loc.count():
                loc.first.click(timeout=5000)
                return True
        except Exception:                                      # noqa: BLE001
            continue
    return False


def click_text(page, labels) -> str:
    """Text-first click that works on FB's div[role=button] controls (proven over CDP)."""
    if isinstance(labels, str):
        labels = [labels]
    for label in labels:
        for sel in (f'div[role="button"]:text-is("{label}")',
                    f'[role="button"]:has-text("{label}")',
                    f'button:has-text("{label}")',
                    f'a:has-text("{label}")'):
            try:
                loc = page.locator(sel)
                if loc.count():
                    loc.first.click(timeout=3500)
                    return label
            except Exception:                                  # noqa: BLE001
                continue
    return ""


def dismiss_cookies(page) -> bool:
    """Mobile consent sheet appears *after* load and covers the form."""
    for label in ("Allow all cookies", "Decline optional cookies", "Only allow essential cookies",
                  "Essential cookies only", "Accept all", "Accept"):
        if _tap(page, label):
            page.wait_for_timeout(700)
            return True
    return False


def _anchor_frame(page):
    for f in page.frames:
        try:
            if f.locator("#recaptcha-anchor").count():
                return f
        except Exception:
            continue
    return None


def solve_human(page, secs=90) -> bool:
    """Click the anchor, let the Visual-AI extension solve, press Next."""
    f = _anchor_frame(page)
    if f is None:
        return False
    try:
        page.screenshot(path="/tmp/opencode/shots/human_check.png", full_page=True)
        frames = [f.url for f in page.frames][:6]
        add_log(f"human check frames: {frames}")
    except Exception:
        pass
    add_log("human check — solving")
    cb = f.locator("#recaptcha-anchor").first
    try:
        cb.click(timeout=5000)
    except Exception:
        try:
            cb.click(force=True, timeout=5000)
        except Exception:
            pass
    end = time.time() + secs
    while time.time() < end:
        try:
            if (cb.get_attribute("aria-checked") or "").lower() == "true":
                for n in ("Next", "Continue"):
                    if _tap(page, n):
                        break
                page.wait_for_timeout(2500)
                add_log("human check solved")
                return True
        except Exception:
            pass
        time.sleep(1.2)
    add_log("human check NOT solved")
    return False



def wait_screen(page, needle: str, secs: float = 15.0, human: str = "solve"):
    """Poll for a screen by text; handles the human-check modal if it blocks."""
    end = time.time() + secs
    solves = 0
    while time.time() < end:
        if needle in _txt(page).lower():
            return "ok"
        if _anchor_frame(page) is not None:
            if human == "quit":
                return "human-skip"
            if solves >= 3 or not solve_human(page):
                return "human-fail"
            solves += 1
            end = time.time() + secs          # the solve ate the original window: restart it so the next screen can load
            continue
        time.sleep(0.3)
    return "timeout"


SHOTS = ROOT / "artifacts" / "otp_v2" / time.strftime("%Y%m%d_%H%M%S")
_SNAP_N = {}


def snap(page, phone: str, tag: str) -> None:
    """Screenshot + URL/title/headline of the current screen — the visible trail of the flow."""
    try:
        d = re.sub(r"\D", "", phone)[-6:] or "x"
        _SNAP_N[d] = _SNAP_N.get(d, 0) + 1
        SHOTS.mkdir(parents=True, exist_ok=True)
        f = SHOTS / f"{d}_{_SNAP_N[d]:02d}_{tag}.png"
        page.screenshot(path=str(f))
        head = " | ".join(_txt(page).split("\n")[:3])[:90]
        add_log(f"  [{d}] {tag}: {page.url[:70]} :: {head}")
    except Exception:
        pass


def select_sms(page) -> bool:
    """Pick 'Get code via SMS' (WhatsApp is the default) and VERIFY it is selected. False = could not."""
    js = """() => {
        const els=[...document.querySelectorAll('[role="radio"],input[type="radio"]')];
        for (const e of els) {
            const row=e.closest('[role="radio"]')||e.closest('label')||e.parentElement;
            const t=((row&&row.innerText)||e.getAttribute('aria-label')||'').toLowerCase();
            if (t.includes('sms')) return e.getAttribute('aria-checked')==='true' || e.checked===true;
        }
        return null;
    }"""
    for attempt in range(4):
        clicked = ""
        for label in ("Get code via SMS", "Get code or link via SMS", "Get code via sms"):
            if click_text(page, [label]):
                clicked = label
                break
        if not clicked:
            try:
                page.get_by_role("radio", name=re.compile("sms", re.I)).first.click(timeout=3000)
                clicked = "radio:sms"
            except Exception:
                pass
        if clicked:
            add_log(f"  sms row clicked: {clicked}")
        page.wait_for_timeout(450)
        try:
            ok = page.evaluate(js)
        except Exception:
            ok = None
        if ok is True:
            return True
        if ok is None and attempt >= 1:
            return True            # state unreadable on this layout; the clicks went through
    return False


# ---------------------------------------------------------------- screen machine
# Every intermediate FB screen between "number" and "code". Mobile and desktop word these
# differently, and two of them ("We'll send a code to +***", "Choose a way to log in") are
# just a Continue away — the old code waited for a single string and burned the number.
_CODE_SCREEN = (
    "enter the code", "enter that code", "we sent a code", "enter code",
    "confirm your account", "confirm your profile",
)
_CONFIRM_SEND = (
    "we'll send a code to", "we will send a code to", "send a code to",
    "get a code via sms", "send code via sms",
)
_CHOOSER = ("choose a way to log in", "choose a way to confirm", "how do you want to get the code",
            "choose how to get the code")
_ACCOUNT_PICK = ("choose your account", "choose an account", "select your account")
_NOT_FOUND = ("no search results", "couldn't find your account", "we couldn't find", "isn't connected to an account")
_BLOCKED = ("available again tomorrow", "can't send sms", "we can't send", "try again later",
            "you're temporarily blocked", "confirm it's you")
_PASSWORD_ONLY = ("enter your password", "log in to use your profile")


def advance_to_code(page, human: str = "solve", budget: float = 40.0) -> str:
    """Walk the mobile/desktop funnel until the code-entry screen is up.

    Returns: code | not-found | blocked | human-skip | human-fail | timeout
    """
    end = time.time() + budget
    last = ""
    while time.time() < end:
        body = _txt(page).lower()
        if body != last:
            last = body
        if any(x in body for x in _CODE_SCREEN) and not any(x in body for x in _CONFIRM_SEND):
            return "code"
        if any(x in body for x in _NOT_FOUND):
            return "not-found"
        if any(x in body for x in _BLOCKED):
            return "blocked"
        if any(x in body for x in _PASSWORD_ONLY):
            return "password-only"
        if _anchor_frame(page) is not None:
            if human == "quit":
                return "human-skip"
            if not solve_human(page):
                return "human-fail"
            time.sleep(0.8)
            continue
        if any(x in body for x in _ACCOUNT_PICK):
            try:
                page.locator('[role="button"]:has-text("Facebook")').first.click(timeout=3000)
                page.wait_for_timeout(700)
                _tap(page, "Continue")
                add_log("  account chooser → first account")
            except Exception:                                  # noqa: BLE001
                pass
            time.sleep(0.5)
            continue
        if any(x in body for x in _CHOOSER):
            select_sms(page)
            if _tap(page, "Continue"):
                add_log("  choose a way → SMS + Continue")
            time.sleep(1.0)
            continue
        if any(x in body for x in _CONFIRM_SEND):
            if _tap(page, "Continue"):
                add_log("  confirm recipient → Continue")
            time.sleep(1.2)
            continue
        # generic one-tap screens
        for label in ("Continue", "Try another way", "Send code"):
            if _tap(page, label):
                add_log(f"  {label} →")
                break
        time.sleep(0.5)
    return "timeout"


_JS_STATE = r"""() => {
  const t = (document.body ? document.body.innerText : '').toLowerCase();
  if (t.includes("you'll need to enter a code") || t.includes("need to enter a code to continue")) return 'modal';
  if (t.includes('get code via sms') || t.includes('choose a way')) return 'way';
  if (t.includes("we'll send a code to") || t.includes('we will send a code to')) return 'recipient';
  if (t.includes('we sent a code via sms') || t.includes('enter that code')) return 'code';
  if (t.includes('enter your password') || document.querySelector('input[type="password"]')
      || (t.includes(' log in') && t.includes('password'))) return 'password';
  if (t.includes("couldn't find") || t.includes('no search results')) return 'notfound';
  if (t.includes("can't send sms") || t.includes('available again tomorrow')) return 'blocked';
  return 'other';
}"""

_JS_CLICK = r"""([labels]) => {
  const want = labels.map(l => l.toLowerCase());
  const els = [...document.querySelectorAll('div[role="button"],button,a,[role="button"]')];
  const fire = (el) => {
    for (const ev of ['pointerdown','mousedown','pointerup','mouseup','click']) {
      el.dispatchEvent(new MouseEvent(ev, {bubbles: true, cancelable: true, view: window}));
    }
    try { el.click(); } catch (e) {}
  };
  for (const el of els) {
    const t = (el.innerText || el.getAttribute('aria-label') || '').trim().toLowerCase();
    if (!t || t.length > 70) continue;
    for (const w of want) if (t === w || t === w + '?') { fire(el); return t; }
  }
  for (const el of els) {
    const t = (el.innerText || '').trim().toLowerCase();
    for (const w of want) if (t.includes(w) && t.length < 70) { fire(el); return t; }
  }
  return '';
}"""


def fb_state(page) -> str:
    try:
        return page.evaluate(_JS_STATE)
    except Exception:                                           # noqa: BLE001
        return "other"


def fb_click(page, labels) -> str:
    if isinstance(labels, str):
        labels = [labels]
    try:
        return page.evaluate(_JS_CLICK, [list(labels)]) or ""
    except Exception:                                           # noqa: BLE001
        return ""


def peek_otp(hub, phone: str, since: float, wait: float = 0.25) -> str:
    try:
        return hub.wait_code(phone, timeout_s=wait, since=since) or ""
    except Exception:                                           # noqa: BLE001
        return ""


_OCR = {}
_PRESEND_CAPTCHA = ("enter these letters and numbers", "before we send the code",
                    "enter the code from the image", "characters from the image")


def _ocr_engine():
    if "e" not in _OCR:
        try:
            from rapidocr_onnxruntime import RapidOCR
            _OCR["e"] = RapidOCR()
        except Exception as exc:                                # noqa: BLE001
            add_log(f"  OCR unavailable: {type(exc).__name__}")
            _OCR["e"] = None
    return _OCR["e"]


_VOSK = {}
_VOSK_DIR = ROOT / "engine" / "models" / "vosk-model-small-en-us-0.15"


def _transcribe(path: str) -> str:
    """Vosk (bundled small en-us model) on a 16 kHz mono wav. Returns digits+letters only."""
    import json as _json, wave as _wave
    if "m" not in _VOSK:
        try:
            import vosk
            vosk.SetLogLevel(-1)
            _VOSK["m"] = vosk.Model(str(_VOSK_DIR))
        except Exception as exc:                                # noqa: BLE001
            add_log(f"  vosk unavailable: {type(exc).__name__}")
            _VOSK["m"] = None
    if _VOSK["m"] is None:
        return ""
    try:
        import vosk
        wf = _wave.open(path, "rb")
        rec = vosk.KaldiRecognizer(_VOSK["m"], wf.getframerate())
        out = []
        while True:
            data = wf.readframes(4000)
            if not data:
                break
            if rec.AcceptWaveform(data):
                out.append(_json.loads(rec.Result()).get("text", ""))
        out.append(_json.loads(rec.FinalResult()).get("text", ""))
        txt = " ".join(out)
    except Exception as exc:                                   # noqa: BLE001
        add_log(f"  vosk failed: {type(exc).__name__}")
        return ""
    return "".join(ch for ch in txt.lower() if ch.isalnum())


def solve_audio_captcha(page, tries: int = 2) -> str:
    """Click "Play audio" and grab the clip from the network (FB plays it via Audio(), not
    an <audio> element, so looking for the tag always failed)."""
    import base64, os, subprocess, tempfile
    for attempt in range(1, tries + 1):
        body = _txt(page).lower()
        if "play audio" not in body and "audio" not in body:
            return ""
        grabbed = []

        def _on_response(resp):
            try:
                ct = (resp.headers or {}).get("content-type", "") or ""
                u = resp.url.lower()
                if "audio" in ct or any(x in u for x in (".mp3", ".m4a", ".ogg", "audio")):
                    grabbed.append(resp)
            except Exception:                                  # noqa: BLE001
                pass

        try:
            page.on("response", _on_response)
        except Exception:                                      # noqa: BLE001
            pass
        if not fb_click(page, ["Play audio", "Can't read it? Play audio"]):
            try:
                page.get_by_text(re.compile(r"play audio", re.I)).first.click(timeout=3000)
            except Exception:                                  # noqa: BLE001
                pass
        page.wait_for_timeout(2600)
        data = ""
        if grabbed:
            try:
                data = base64.b64encode(grabbed[-1].body()).decode()
            except Exception:                                  # noqa: BLE001
                data = ""
        if not data:
            try:
                data = page.evaluate("""async () => {
                    const els = [...document.querySelectorAll('audio,audio source')];
                    for (const a of els) {
                        const src = a.src || a.getAttribute('src');
                        if (!src) continue;
                        const r = await fetch(src);
                        const b = await r.arrayBuffer();
                        let bin = '';
                        const bytes = new Uint8Array(b);
                        for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
                        return btoa(bin);
                    }
                    return '';
                }""")
            except Exception:                                  # noqa: BLE001
                data = ""
        try:
            page.remove_listener("response", _on_response)
        except Exception:                                      # noqa: BLE001
            pass
        if not data:
            add_log("  no audio clip captured")
            return ""
        raw = os.path.join(tempfile.gettempdir(), f"otp2_cap_{attempt}.bin")
        wav = os.path.join(tempfile.gettempdir(), f"otp2_cap_{attempt}.wav")
        with open(raw, "wb") as f:
            f.write(base64.b64decode(data))
        try:
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", raw,
                            "-ar", "16000", "-ac", "1", wav], check=True, timeout=60)
        except Exception as exc:                               # noqa: BLE001
            add_log(f"  ffmpeg failed: {type(exc).__name__}")
            return ""
        text = _transcribe(wav)
        add_log(f"  audio captcha '{text}' (try {attempt}/{tries})")
        if text:
            return text
        fb_click(page, ["Get a new one", "Try another"])
        page.wait_for_timeout(1200)
    return ""


def dismiss_security_check(page) -> bool:
    """'Please Complete Security Check' dialog -> OK (then the challenge page shows)."""
    if "security check" not in _txt(page).lower():
        return False
    if fb_click(page, ["OK"]):
        add_log("  security-check dialog → OK")
        page.wait_for_timeout(1400)
        return True
    return False


def solve_presend_captcha(page, tries: int = 3) -> bool:
    """FB's pre-SMS challenge: "Before we send the code, enter these letters and numbers".

    This is the wall that made every number end as no-code-screen. It is an image the DOM
    exposes as <img>; OCR it with the engine already used for the IG captcha and type the
    characters into the visible field.
    """
    import tempfile, os
    dismiss_security_check(page)
    audio = solve_audio_captcha(page)
    if audio:
        f = number_field(page)
        if f is not None:
            try:
                f.click()
                page.keyboard.type(audio, delay=40)
                if not fb_click(page, ["Continue", "Submit", "Send code"]):
                    page.keyboard.press("Enter")
                page.wait_for_timeout(1800)
                if not any(x in _txt(page).lower() for x in _PRESEND_CAPTCHA):
                    add_log("  audio captcha accepted")
                    return True
            except Exception:                                  # noqa: BLE001
                pass
    eng = _ocr_engine()
    if eng is None:
        return False
    for attempt in range(1, tries + 1):
        body = _txt(page).lower()
        if not any(x in body for x in _PRESEND_CAPTCHA):
            return False
        best, area = None, 0
        try:
            for img in page.locator("img").all():
                box = img.bounding_box()
                if box and box["width"] > 60 and box["height"] > 25:
                    a = box["width"] * box["height"]
                    if a > area:
                        best, area = img, a
        except Exception:                                      # noqa: BLE001
            pass
        if best is None:
            add_log("  captcha image not found")
            return False
        tmp = os.path.join(tempfile.gettempdir(), f"otp2_cap_{attempt}.png")
        try:
            best.screenshot(path=tmp)
            res, _ = eng(tmp)
            text = "".join((r[1] or "") for r in (res or [])).replace(" ", "")
        except Exception as exc:                               # noqa: BLE001
            add_log(f"  OCR failed: {type(exc).__name__}")
            return False
        if not text:
            add_log("  OCR read nothing")
            return False
        f = number_field(page)
        if f is None:
            return False
        try:
            f.click()
            page.keyboard.type(text, delay=40)
            add_log(f"  captcha → '{text}' (try {attempt}/{tries})")
            if not fb_click(page, ["Continue", "Submit", "Send code"]):
                page.keyboard.press("Enter")
        except Exception:                                      # noqa: BLE001
            return False
        page.wait_for_timeout(1800)
        if not any(x in _txt(page).lower() for x in _PRESEND_CAPTCHA):
            return True
    return False


def reach_code(page, human: str = "solve", budget: float = 40.0) -> str:
    """Port of the sequence that produced OTPs twice in a row over live DevTools:

        identify -> Continue
        choose your account      -> first card
        choose a way to confirm  -> tick SMS -> Continue
        whatsapp default         -> Try another way -> tick SMS -> Continue
        password prompt          -> Try another way -> tick SMS -> Continue
        we'll send a code to     -> Continue
        code screen              -> return "code"
    """
    end = time.time() + budget
    while time.time() < end:
        st = fb_state(page)
        if st == "notfound":
            return "not-found"
        if st == "blocked":
            return "blocked"
        if _anchor_frame(page) is not None:
            if human == "quit":
                return "human-skip"
            if not solve_human(page):
                return "human-fail"
            page.wait_for_timeout(500)
            continue
        b = _txt(page).lower()
        if "choose your account" in b or "choose an account" in b:
            if not fb_click(page, ["Facebook"]):
                try:
                    page.locator('div[role="button"], div[role="radio"]').first.click(timeout=2500)
                except Exception:                               # noqa: BLE001
                    pass
            add_log("  account chooser → first account")
            page.wait_for_timeout(800)
            fb_click(page, ["Continue"])
            page.wait_for_timeout(700)
            continue
        if st == "modal":
            # pressing Continue on an *empty code screen* raises this sheet; TRY AGAIN
            # returns to the way list, which is the only path back to a fresh SMS.
            fb_click(page, ["Try again"])
            add_log("  sheet → TRY AGAIN")
            page.wait_for_timeout(700)
            continue
        if st == "way":
            ok = _sms_ticked(page) or select_sms(page)
            add_log(f"  way list → SMS={ok}")
            page.wait_for_timeout(500)
            nxt_state = fb_state(page)          # the screen may already have moved on
            if nxt_state in ("code", "recipient", "modal"):
                continue                        # a Continue here would submit an empty code
            fb_click(page, ["Continue"])
            page.wait_for_timeout(1300)
            continue
        if st == "password" or "enter your password" in b:
            if fb_click(page, ["Try another way", "Try another"]):
                add_log("  password prompt → Try another way")
            page.wait_for_timeout(900)
            continue
        if "via whatsapp" in b:
            if fb_click(page, ["Try another way", "Try another"]):
                add_log("  whatsapp default → Try another way")
            page.wait_for_timeout(900)
            continue
        if st == "recipient" or "we'll send a code to" in b:
            if fb_click(page, ["Continue"]):
                add_log("  recipient confirm → Continue")
            page.wait_for_timeout(1300)
            continue
        if any(x in b for x in _PRESEND_CAPTCHA):
            if solve_presend_captcha(page):
                add_log("  pre-send captcha solved")
                continue
            add_log("  pre-send captcha NOT solved")
            return "captcha"
        if st == "code":
            return "code"
        page.wait_for_timeout(450)
    return "timeout"


def resend_burst(page, taps: int = 3, probe=None, linger: float = 0.2) -> int:
    """Three immediate taps on "Didn't get a code?", each followed by whatever it opened.

    Proven sequence (live DevTools, 2/2 OTPs):
        code    -> Didn't get a code?
        sheet   -> TRY AGAIN        (this is what the link opens)
        way     -> Continue         (SMS stays ticked)
        whatssp -> Try another way -> way -> Continue
        passwrd -> Try another way -> way -> Continue
    """
    fired = 0
    for tap in range(1, taps + 1):
        if probe and probe():
            return fired
        st = fb_state(page)
        if st == "code":
            if fb_click(page, ["Didn't get a code?", "I didn't get the code", "Didn't get the code?"]):
                fired += 1
                add_log(f"  didn't get a code ({tap}/{taps})")
            page.wait_for_timeout(250)
            st = fb_state(page)
        if st == "modal":
            if fb_click(page, ["Try again"]):
                fired += 1
                add_log(f"  sheet → TRY AGAIN ({tap}/{taps})")
            page.wait_for_timeout(220)
            st = fb_state(page)
        if st == "way":
            if not _sms_ticked(page):
                select_sms(page)
            if fb_click(page, ["Continue"]):
                fired += 1
                add_log(f"  way → Continue ({tap}/{taps})")
            page.wait_for_timeout(300)
        elif st in ("password",) or "enter your password" in _txt(page).lower():
            fb_click(page, ["Try another way", "Try another"])
            page.wait_for_timeout(300)
        elif st == "recipient":
            fb_click(page, ["Continue"])
            page.wait_for_timeout(300)
        elif st in ("notfound", "blocked"):
            return fired
    return fired


def _sms_ticked(page) -> bool:
    js = """() => {
        const els=[...document.querySelectorAll('[role="radio"],input[type="radio"]')];
        for (const e of els) {
            const row = e.closest('[role="radio"]') || e.closest('label') || e.parentElement;
            const t = ((row && row.innerText) || '').toLowerCase();
            if (t.includes('sms')) return e.getAttribute('aria-checked') === 'true' || e.checked === true;
        }
        return null;
    }"""
    try:
        return page.evaluate(js) is True
    except Exception:                                           # noqa: BLE001
        return False


def _identify_url(cfg) -> str:
    return ("https://m.facebook.com/login/identify/" if cfg.get("is_mobile")
            else "https://www.facebook.com/login/identify/")


_FIELD_SEL = ('input:not([type=checkbox]):not([type=radio]):not([type=hidden]):not([type=submit]), '
              'input[type="tel"], input[name="email"]')


def number_field(page):
    """The visible text/tel input that takes the phone number.

    `page.locator("input").first` used to grab the hidden cookie checkbox on m.facebook.com:
    typing went into nothing, the page "loaded" and the number was burned.
    """
    loc = page.locator(_FIELD_SEL)
    n = loc.count()
    for i in range(n):
        el = loc.nth(i)
        try:
            if el.is_visible():
                return el
        except Exception:                                       # noqa: BLE001
            continue
    return None


def ensure_identify(page, cfg, tries: int = 2) -> bool:
    """Land on the identify *form*, not the mobile home shell.

    m.facebook.com/login/identify/ sometimes redirects to `m.facebook.com/?wtsid=…`, which
    has no number field — the worker then "fills" nothing and the number is wasted.
    """
    for i in range(tries):
        try:
            if number_field(page) is not None:
                return True
        except Exception:                                       # noqa: BLE001
            pass
        try:
            page.goto(_identify_url(cfg), wait_until="domcontentloaded", timeout=40000)
            page.wait_for_timeout(900 + i * 600)
        except Exception as e:                                  # noqa: BLE001
            add_log(f"  identify reload {i + 1}/{tries} failed: {str(e).splitlines()[0][:110]}")
    try:
        return number_field(page) is not None
    except Exception:                                           # noqa: BLE001
        return False


def submit_number(page, phone, cfg) -> bool:
    """Mobile FB submits on Enter, and then shows an account chooser.

    `fill()` + clicking "Continue" left the form untouched on m.facebook.com; typing into the
    field and pressing Enter advanced to "Choose your account".
    """
    f = number_field(page)
    if f is None:
        return False

    def _advanced(wait: float = 0.0) -> bool:
        """True when the identify form is gone (password / choose-a-way / code / not-found)."""
        end = time.time() + max(wait, 0)
        while True:
            try:
                b = _txt(page).lower()
            except Exception:                                   # noqa: BLE001
                b = ""
            if b and not ("enter your mobile number" in b and "find your profile" in b):
                return True
            if time.time() >= end:
                return False
            page.wait_for_timeout(350)

    try:
        f.click()
        page.keyboard.type(re.sub(r"\D", "", phone), delay=random.randint(40, 90))
    except Exception as e:                                      # noqa: BLE001
        add_log(f"  typing failed: {str(e).splitlines()[0][:100]}")
        return False
    # Enter is not reliable (recorded: the form stayed put), so try every submit route and
    # only accept the one that actually changes the screen.
    for route in ("enter", "continue", "enter"):
        try:
            if route == "enter":
                page.keyboard.press("Enter")
            else:
                if not _tap(page, "Continue"):
                    page.locator('div[role="button"]:has-text("Continue")').first.click(timeout=3000)
        except Exception:                                       # noqa: BLE001
            continue
        if _advanced(wait=5.0):          # FB takes 1-4 s to swap the screen, not 1.4
            add_log(f"  submitted via {route}")
            break
    page.wait_for_timeout(1500)
    body = ""
    try:
        body = page.inner_text("body").lower()
    except Exception:                                           # noqa: BLE001
        pass
    if "choose your account" in body or "choose an account" in body:
        # recovery farm: any listed account is fine — take the first and continue
        try:
            page.locator('[role="button"]:has-text("Facebook")').first.click(timeout=4000)
            page.wait_for_timeout(900)
            _tap(page, "Continue")
            add_log("  account chooser → first account + Continue")
        except Exception:                                       # noqa: BLE001
            add_log("  account chooser click failed")
    return True


def warm_page(page, cfg) -> bool:
    """Load the identify page so the browser is visibly up while the bot hands out a number.

    Previously the worker called hub.get_number() *before* launching anything: no number
    from the bot (30-90 s) meant no browser at all, which is why Start looked dead.
    """
    try:
        page.goto(_identify_url(cfg), wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(600)
        ensure_identify(page, cfg, tries=1)
        dismiss_cookies(page)
        return True
    except Exception as e:                                       # noqa: BLE001
        add_log(f"  warm load failed: {str(e).splitlines()[0][:120]}")
        return False


def run_number(page, hub, phone, acc, cfg) -> dict:
    """One number end-to-end. Returns a result row."""
    from ai_config import CAPTCHA_EXT_DIR  # noqa: F401  (sanity: extension shipped)
    human = cfg.get("human", "solve")
    first_wait = cfg.get("first_wait", FIRST_WAIT)
    resend_every = cfg.get("resend_every", RESEND_EVERY)
    max_wait = cfg.get("max_wait", MAX_WAIT)
    max_resends = cfg.get("max_resends", 3)
    full = re.sub(r"\D", "", phone)
    if cfg.get("clear_profile"):
        # opt-in only: clearing the jar also throws away the warmed identity (datr/_fbp)
        # that makes a returning profile look like the same browser.
        _clear(page)
    if cfg.get("warmup") and not cfg.get("page_ready"):
        # warm_page() already opened the identify form; navigating to the mobile home shell
        # here redirected the page and the number got typed into the search box.
        try:
            page.goto("https://m.facebook.com/" if cfg.get("is_mobile") else "https://www.facebook.com/",
                      wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1200 + random.randint(0, 900))
            for n in ("Decline optional cookies", "Allow all cookies"):
                if _tap(page, n):
                    page.wait_for_timeout(600)
                    break
        except Exception:                                       # noqa: BLE001
            pass
    for _try in (1, 2):                  # one retry: first load through a fresh proxy/VPN exit often stalls
        try:
            if cfg.get("page_ready") and _try == 1:
                break                    # warm_page() already opened the identify form
            page.goto(_identify_url(cfg), wait_until="domcontentloaded", timeout=40000)
            break
        except Exception as e:                                  # noqa: BLE001
            add_log(f"  identify load try{_try} failed: {str(e).splitlines()[0][:140]}")
            if _try == 2:
                return {"phone": phone, "status": "error:load-timeout"}
    page.wait_for_timeout(1000)
    for n in ("Decline optional cookies", "Allow all cookies"):
        if _tap(page, n):
            page.wait_for_timeout(800)
            break
    snap(page, phone, "identify_loaded")
    dismiss_cookies(page)
    if not submit_number(page, phone, cfg):
        add_log("  no usable number field — reloading the identify page once")
        page.goto(_identify_url(cfg), wait_until="domcontentloaded", timeout=40000)
        page.wait_for_timeout(1800)
        dismiss_cookies(page)
        if not submit_number(page, phone, cfg):
            return {"phone": phone, "status": "error:no-number-field"}
    snap(page, phone, "number_filled")

    # 1) exactly what a human does: password? → Try another way → SMS → Continue
    res = reach_code(page, human, budget=35)
    if res == "not-found":
        snap(page, phone, "no_account")
        return {"phone": phone, "status": "no-account"}
    if res == "blocked":
        snap(page, phone, "blocked")
        return {"phone": phone, "status": "blocked"}
    if res == "human-skip":
        return {"phone": phone, "status": "human-check-skip"}
    if res == "human-fail":
        snap(page, phone, "human_check_failed")
        return {"phone": phone, "status": "human-check-failed"}
    if res != "code":
        snap(page, phone, "no_code_screen")
        add_log(f"  could not reach the SMS step: {_txt(page)[:110]!r}")
        return {"phone": phone, "status": res}

    add_log("  code screen up")
    snap(page, phone, "code_screen")
    since = time.time()
    code = hub.wait_otp(phone, since, first_wait, acc)
    clicks = 0
    t0 = time.time()
    while not code and clicks < max(1, max_resends) and (time.time() - t0) < max_wait:
        clicks += max(1, resend_burst(page, taps=3, linger=0.9,
                                      probe=lambda: peek_otp(hub, phone, since)))
        code = peek_otp(hub, phone, since) or hub.wait_otp(phone, since, 10.0, acc)
    if not code:
        left = max_wait - (time.time() - t0)
        if left > 0:
            code = hub.wait_otp(phone, since, left, acc)
    snap(page, phone, "final_" + ("otp" if code else "timeout"))
    if not code:
        return {"phone": phone, "status": "otp-timeout", "resends": clicks}
    return {"phone": phone, "status": "ok", "otp": code, "resends": clicks}



# Desktop identities: one distinct profile per creator, but a DESKTOP browser
# (Meta Creator parity: no mobile emulation in v2).
CHROME_MAJOR = 151          # = engine/ms-playwright chromium 151.0.7922.34

_DESKTOP_OS = (
    "Windows NT 10.0; Win64; x64",
    "Windows NT 11.0; Win64; x64",
    "Macintosh; Intel Mac OS X 10_15_7",
    "X11; Linux x86_64",
)
_DESKTOP_SIZES = ((1280, 800), (1366, 768), (1440, 900), (1536, 864), (1600, 900), (1920, 1080))


def desktop_identity(phone: str) -> dict:
    """Deterministic desktop identity per number: OS + window size differ per creator."""
    key = re.sub(r"\D", "", phone) or "otp2"
    h = int(hashlib.sha256(key.encode()).hexdigest(), 16)
    os_part = _DESKTOP_OS[h % len(_DESKTOP_OS)]
    w, hgt = _DESKTOP_SIZES[(h // 7) % len(_DESKTOP_SIZES)]
    # the UA major MUST match the bundled engine, or TLS/HTTP2 + JS surface disagree
    major = int(os.environ.get("OTP2_CHROME_MAJOR") or CHROME_MAJOR)
    ua = (f"Mozilla/5.0 ({os_part}) AppleWebKit/537.36 (KHTML, like Gecko) "
          f"Chrome/{major}.0.0.0 Safari/537.36")
    # sec-ch-ua must match the spoofed major, otherwise Chromium advertises its real
    # bundled version and the UA/client-hint pair contradicts itself (bot tell).
    platform = ("\"Windows\"" if "Windows" in os_part else
                "\"macOS\"" if "Macintosh" in os_part else "\"Linux\"")
    return {
        "ua": ua, "width": w, "height": hgt, "os": os_part.split(";")[0],
        "major": major, "platform": platform,
        "ch_ua": (f'"Not=A?Brand";v="99", "Chromium";v="{major}", '
                  f'"Google Chrome";v="{major}"'),
    }


# exit-IP -> timezone for the pools we actually use (fb reads tz vs ip mismatches)
_TZ_BY_COUNTRY = {
    "US": "America/New_York", "CA": "America/Toronto", "GB": "Europe/London",
    "IT": "Europe/Rome", "DE": "Europe/Berlin", "FR": "Europe/Paris",
    "NL": "Europe/Amsterdam", "ES": "Europe/Madrid", "PL": "Europe/Warsaw",
    "BD": "Asia/Dhaka", "IN": "Asia/Kolkata", "SG": "Asia/Singapore",
    "BR": "America/Sao_Paulo", "TR": "Europe/Istanbul", "UA": "Europe/Kyiv",
}


def _ctx_headers(ident: dict) -> dict:
    """Only the language here — every sec-ch-ua/* hint comes from eng_stealth so the mobile
    and desktop branches can never disagree, and fetch-metadata headers (sec-fetch-*,
    Upgrade-Insecure-Requests) are left to Chromium: pinning them broke FB's module loader
    and the page stayed a blank 282 kB shell."""
    return {"Accept-Language": "en-US,en;q=0.9"}


def _pick_proxy(wid: int = 0):
    """Playwright proxy dict from the shared proxy pool (None = run on the host IP)."""
    try:
        from emu import proxy_pool as PP
    except Exception:                                          # noqa: BLE001
        return None
    rec, wait_s = PP.pick()
    if rec is None:
        add_log(f"w{wid} proxy pool empty — falling back to host/VPN egress")
        return None
    if wait_s:
        add_log(f"w{wid} all proxies cooling — waiting {wait_s}s")
        time.sleep(min(wait_s, 90))
        rec, wait_s = PP.pick()
        if rec is None:
            return None
    if rec.get("status") != "ok":
        add_log(f"w{wid} proxy {rec['id']} is {rec.get('status')} — skipping it")
        return None
    return {"server": f"http://{rec['host']}:{rec['port']}",
            "username": rec.get("user", ""), "password": rec.get("pass", "")}


def _clear_stale_locks(prof: "Path") -> None:
    """Remove Singleton* left behind by a killed browser.

    Chromium treats those as "another instance owns this profile": the new process either
    attaches to nothing or renders a blank window. Only clear when the owning pid is gone.
    """
    import socket as _socket
    lock = prof / "SingletonLock"
    try:
        target = os.readlink(lock) if lock.is_symlink() else ""
    except OSError:
        target = ""
    pid = None
    if "-" in str(target):
        try:
            pid = int(str(target).rsplit("-", 1)[1])
        except ValueError:
            pid = None
    alive = False
    if pid:
        try:
            os.kill(pid, 0)
            alive = True
        except OSError:
            alive = False
    if alive and pid != os.getpid():
        return
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        try:
            (prof / name).unlink()
        except OSError:
            pass


def _engine_profile(slot: int) -> "Path":
    """profiles/fb_slot_<n> — same parent dir and lifecycle as the Meta/IG engine profiles."""
    base = ROOT / "profiles"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"fb_slot_{slot}"
    d.mkdir(parents=True, exist_ok=True)
    try:
        from engine.resource_runtime import register_profile
        register_profile(str(d))
    except Exception:                                          # noqa: BLE001
        pass
    return d


def make_context(pw, phone: str, headless: bool, proxy: dict | None = None,
                 country: str = "", slot: int = 0, profile_mode: str = "slot",
                 device: str = "", profile_class: str = "mobile"):
    """One persistent profile + one desktop identity per number (never shared).

    ``proxy`` is a Playwright proxy dict ({"server","username","password"}).  Without it
    every number exits on the host IP (or the single system-wide VPN tunnel), which is
    exactly what makes FB start refusing after a handful of recovery lookups.
    """
    from engine.eng_constants import _NOVA_FLAGS
    from ai_config import CAPTCHA_EXT_DIR
    digits = re.sub(r"\D", "", phone) or str(int(time.time()))
    if profile_mode == "slot" and slot:
        prof = _engine_profile(slot)              # reused across numbers: a returning device
        label = prof.name
    else:
        prof = ROOT / "profiles" / f"otp2_{digits}"
        prof.mkdir(parents=True, exist_ok=True)
        label = prof.name
    try:
        from engine.eng_devices import for_seed as _for_seed
        ident = _for_seed(f"slot{slot}" if profile_mode == "slot" else phone,
                          kind=profile_class, device=device, chrome_major=CHROME_MAJOR)
    except Exception:                                          # noqa: BLE001
        ident = desktop_identity(phone if profile_mode != "slot" else f"slot{slot}")
    add_log(f"profile {label} ({profile_mode}) · {ident['os']} · {ident['width']}x{ident['height']}"
            f" · {proxy['server'] if proxy else 'host-ip'}")
    try:
        from engine.eng_stealth import stealth_script, client_hint_headers
        headers = client_hint_headers(ident)
        stealth = stealth_script(ident)
    except Exception:                                          # noqa: BLE001
        headers, stealth = {}, ""
    _clear_stale_locks(prof)
    ctx = pw.chromium.launch_persistent_context(
        str(prof), headless=headless,
        viewport={"width": ident["width"], "height": ident["height"]},
        device_scale_factor=ident.get("dpr", 1),
        is_mobile=bool(ident.get("is_mobile")),
        has_touch=bool(ident.get("has_touch")),
        screen={"width": ident["width"], "height": ident["height"]},
        locale="en-US", user_agent=ident["ua"],
        extra_http_headers={**_ctx_headers(ident), **headers},
        proxy=proxy or None,
        args=list(_NOVA_FLAGS) + ["--disable-notifications", "--noerrdialogs",
                                  f"--load-extension={CAPTCHA_EXT_DIR}",
                                  f"--disable-extensions-except={CAPTCHA_EXT_DIR}"],
        ignore_default_args=["--enable-automation"])
    if stealth:
        try:
            ctx.add_init_script(stealth)
        except Exception:                                      # noqa: BLE001
            pass
    tz = _TZ_BY_COUNTRY.get((country or "").strip().upper()[:2])
    if tz:
        try:
            ctx.set_timezone_id(tz)
        except Exception:                                       # noqa: BLE001
            pass
    return ctx


def browser_worker(nxt, hub, args, wid: int):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        # Stagger only enough to avoid a launch spike — 1.5 s/slot up to 60 s meant creator
        # 20 didn't even have a window for half a minute.
        time.sleep(min(12.0, (wid - 1) * 0.6))
        # Browser first, number second. The context/profile is slot-based, so it does not need
        # the phone number; waiting for the bot before launching made Start look frozen.
        warm_ctx = None
        warm_page_obj = None
        try:
            warm_ctx = make_context(pw, f"slot{wid}", args.headless, proxy=_pick_proxy(wid) if args.proxy_pool else None,
                                    country=args.country, slot=wid,
                                    profile_mode=getattr(args, "profile_mode", "slot"),
                                    device=getattr(args, "device", "") or "",
                                    profile_class=getattr(args, "profile_class", "mobile"))
            warm_page_obj = warm_ctx.pages[0] if warm_ctx.pages else warm_ctx.new_page()
            add_log(f"w{wid} browser ready ({round(time.time() - T0, 1)}s)")
        except Exception as e:                                     # noqa: BLE001
            add_log(f"w{wid} warm launch failed: {str(e).splitlines()[0][:160]}")
        while True:
            if args.stop_flag.exists():
                break
            if args.max_otp and OK_COUNT[0] >= args.max_otp:
                add_log(f"w{wid} max OTP reached ({args.max_otp}) — stopping")
                break
            if args.max_fails and FAIL_COUNT[0] >= args.max_fails:
                add_log(f"w{wid} max consecutive failures ({args.max_fails}) — stopping")
                break
            # VPN: a queued swap is performed HERE (only when no creator is mid-number); then this creator counts as running
            t_enter = time.time()
            try:
                from core import vpn_rotate as _vr
                _vr.enter_cycle(log=lambda m: add_log(f"w{wid} vpn: {m}"))
                in_cycle = _vr.enabled()
            except Exception as e:  # noqa: BLE001
                _vr, in_cycle = None, False
                add_log(f"w{wid} vpn enter failed: {e}")
            if time.time() - t_enter > 5:
                hub.reconnect_all()               # a swap happened while we waited: make sure Telegram is back
            item = nxt()
            if item is None:
                if in_cycle:
                    _vr.finish_cycle(True, "", log=lambda m: add_log(f"w{wid} vpn: {m}"))
                break
            phone, acc = item
            if args.pacing:
                time.sleep(args.pacing)

            used_add(phone)                       # mark at hand-out: a crash/stop must never re-issue this number
            add_log(f"w{wid} {phone} ({acc})")
            row = {"ts": time.time(), "account": acc, "creator": f"{args.service} / {args.country}"}
            cfg = {"human": args.human, "first_wait": args.first_wait,
                   "resend_every": args.resend_every, "max_wait": args.max_wait,
                   "max_resends": args.max_resends,
                   "clear_profile": args.clear_profile, "warmup": args.warmup,
                   "is_mobile": getattr(args, "profile_class", "mobile") == "mobile"}
            ctx = None
            try:
                if warm_ctx is not None:
                    ctx, page = warm_ctx, warm_page_obj
                    cfg["page_ready"] = bool(warm_page_obj and not warm_page_obj.is_closed()
                                             and "identify" in warm_page_obj.url)
                    warm_ctx, warm_page_obj = None, None
                else:
                    px = _pick_proxy(wid) if args.proxy_pool else None
                    ctx = make_context(pw, phone, args.headless, proxy=px, country=args.country,
                                       slot=wid, profile_mode=getattr(args, "profile_mode", "slot"),
                                       device=getattr(args, "device", "") or "",
                                       profile_class=getattr(args, "profile_class", "mobile"))
                    page = ctx.pages[0] if ctx.pages else ctx.new_page()
                    cfg["page_ready"] = False
                if not cfg["page_ready"]:
                    cfg["page_ready"] = warm_page(page, cfg)
                row.update(run_number(page, hub, phone, acc, cfg))
            except Exception as e:  # noqa: BLE001
                add_log(f"w{wid} {phone} error: {str(e).splitlines()[0][:200] if str(e) else type(e).__name__}")
                row.update({"phone": phone, "status": f"error:{type(e).__name__}"})
            finally:
                try:
                    if ctx:
                        ctx.close()
                except Exception:
                    pass
                if getattr(args, "profile_mode", "slot") == "slot":
                    try:
                        from engine.resource_runtime import unregister_profile
                        unregister_profile(str(ROOT / "profiles" / f"fb_slot_{wid}"))
                    except Exception:                          # noqa: BLE001
                        pass

            try:
                hub.done(phone)                   # the batch can close only when ALL its numbers are finished
            except Exception:  # noqa: BLE001
                pass
            if in_cycle:
                try:
                    _vr.finish_cycle(row.get("status") == "ok", "" if row.get("status") == "ok" else str(row.get("status")),
                                     log=lambda m: add_log(f"w{wid} vpn: {m}"))
                except Exception as e:  # noqa: BLE001
                    add_log(f"w{wid} vpn finish failed: {e}")
            if row.get("status") == "ok":
                OK_COUNT[0] += 1
                FAIL_COUNT[0] = 0
            else:
                FAIL_COUNT[0] += 1
            if args.record == "all" or row.get("status") == "ok":
                add_row(**row)
            if row.get("phone"):
                used_add(row["phone"])
            add_log(f"w{wid} {phone} -> {row.get('status')} {row.get('otp', '')}")

            GUARD = ("human-check-failed", "no-code-screen", "no-picker")
            with ROT_LOCK:
                if row.get("status") in GUARD:
                    GUARD_HITS[0] += 1
                else:
                    GUARD_HITS[0] = 0
            if (row.get("status") in GUARD and (args.nord_rotate or args.proton_rotate)
                    and GUARD_HITS[0] >= args.rotate_after
                    and time.time() - LAST_ROT[0] > 60):
                try:
                    from core import vpn_rotate
                    if vpn_rotate.enabled():
                        vpn_rotate.request_swap(f"FB guard x{GUARD_HITS[0]} ({row.get('status')})",
                                                log=lambda m: add_log(f"w{wid} vpn: {m}"))
                        add_log(f"w{wid} VPN swap queued — performed before the next number (new exit IP)")
                        LAST_ROT[0] = time.time()
                        with ROT_LOCK:
                            GUARD_HITS[0] = 0
                    else:
                        add_log(f"w{wid} guard x{GUARD_HITS[0]} — VPN rotate is off")
                except Exception as e:  # noqa: BLE001
                    add_log(f"w{wid} vpn rotate failed: {e}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--accounts", default="all")
    ap.add_argument("--bot", default="az", help="number source: az | otpreciver (AzNumberBot | Otpreciversbot)")
    ap.add_argument("--service", default="FB NEW CREATE")
    ap.add_argument("--country", default="Italy New Create")
    ap.add_argument("--mode", choices=["get", "bulk"], default="get")
    ap.add_argument("--count", type=int, default=3)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--human", choices=["solve", "quit"], default="solve")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--nord-rotate", action="store_true")
    ap.add_argument("--proton-rotate", action="store_true")
    ap.add_argument("--vpn-country", default="")
    ap.add_argument("--rotate-after", type=int, default=3,
                    help="rotate the VPN only after N consecutive guard hits")
    ap.add_argument("--first-wait", type=float, default=FIRST_WAIT)
    ap.add_argument("--resend-every", type=float, default=RESEND_EVERY)
    ap.add_argument("--max-wait", type=float, default=MAX_WAIT)
    ap.add_argument("--max-resends", type=int, default=3, help="resend clicks before giving up on a number")
    ap.add_argument("--pacing", type=float, default=8.0, help="seconds between starts on one account")
    ap.add_argument("--max-otp", type=int, default=0)
    ap.add_argument("--max-fails", type=int, default=0)
    ap.add_argument("--record", choices=["all", "ok"], default="all")
    ap.add_argument("--proxy-pool", action="store_true",
                    help="route every number through the shared proxy pool (one exit per profile)")
    ap.add_argument("--profile-class", choices=["desktop", "mobile"], default="mobile",
                    help="mobile = Android phone profile + m.facebook.com (device registry)")
    ap.add_argument("--device", default="",
                    help="pixel7 | s23ultra | a54 | redmi12 | moto_g54 | win11 | mac14 | linux")
    ap.add_argument("--profile-mode", choices=["slot", "per-number"], default="slot",
                    help="slot = one persistent profile per creator (engine-style, reused); "
                         "per-number = legacy profiles/otp2_<digits>")
    ap.add_argument("--clear-profile", action="store_true",
                    help="wipe cookies/localStorage before each number (default: keep the warm jar)")
    ap.add_argument("--no-warmup", action="store_true",
                    help="skip the facebook.com warm-up visit before /login/identify")
    ap.add_argument("--numbers", default="", help="comma/space separated numbers — skip the bot")
    ap.add_argument("--consume", action="store_true", help="release the pending bulk batch after the run")
    ap.add_argument("--no-ledger", action="store_true", help="re-run numbers already used")
    ap.add_argument("--limit", type=int, default=0, help="cap the queue size (0 = no cap)")
    ap.add_argument("--min-balance", type=float, default=0.0,
                    help="skip accounts below this balance (0 = never skip; the bot decides)")
    a = ap.parse_args()
    a.warmup = not a.no_warmup
    a.stop_flag = ROOT / "data" / "otp_v2.stop"
    if a.stop_flag.exists():
        a.stop_flag.unlink()

    os.environ["VPN_ROLE"] = "otp"
    if a.nord_rotate and a.proton_rotate:
        ap.error("--nord-rotate and --proton-rotate cannot be combined (one system-wide tunnel)")
    if a.nord_rotate:
        os.environ["NORD_ROTATE"] = "1"
        os.environ["VPN_PROVIDER"] = "nord"
    elif a.proton_rotate:
        os.environ["PROTON_ROTATE"] = "1"
        os.environ["VPN_PROVIDER"] = "proton"
    vpn_countries = ",".join(dict.fromkeys(
        c.strip().upper() for c in str(a.vpn_country or "").split(",")
        if len(c.strip()) == 2 and c.strip().isalpha()))
    if vpn_countries:
        os.environ["VPN_COUNTRY"] = vpn_countries
    if a.nord_rotate or a.proton_rotate:
        try:
            from core import vpn_rotate
            have = vpn_rotate.pool_countries()
            want = [c for c in (a.vpn_country or "").split(",") if c.strip()]
            add_log(f"vpn pool ({vpn_rotate.provider()}): {have} | requested {want or 'any'}")
            if want and not any(w.strip().upper() in have for w in want):
                add_log(f"WARNING: {vpn_rotate.provider()} has no {want} server — rotation will fall back to "
                        f"{sorted(have) or 'nothing'}")
            vpn_rotate.prepare(log=add_log)
            if not vpn_rotate.ensure_on_pool(log=add_log):
                add_log("vpn: NOT on a pool server — numbers will run on the current exit")
        except Exception as e:  # noqa: BLE001
            add_log(f"vpn prepare failed: {e}")

    accs = ([p.stem for p in sorted(SESS_DIR.glob("tg_*.session"))]
            if a.accounts == "all" else [x.strip() for x in a.accounts.split(",") if x.strip()])
    save(status="running", started_at=time.time(), rows=[], log=[])
    add_log(f"start accounts={accs} mode={a.mode} creator={a.service}/{a.country} "
            f"count={a.count} workers={a.workers} headless={a.headless} human={a.human}")

    # per-bot menu defaults: AzNumberBot -> FB NEW CREATE / Italy New Create, Otpreciversbot -> Instagram / France
    _bot = getattr(a, "bot", "az")
    _svc, _ctry = a.service, a.country
    if _bot not in ("", "az") and (_svc, _ctry) == ("FB NEW CREATE", "Italy New Create"):
        _svc, _ctry = "Instagram", "France"
    hub = Hub(accs, _svc, _ctry, a.mode, a.count, bot=_bot)

    pasted = [n.strip() for n in re.split(r"[,\s]+", a.numbers) if n.strip()]
    if pasted:
        seen = set() if a.no_ledger else used_read()
        queue = [(n if n.startswith("+") else "+" + n, None)
                 for n in pasted if re.sub(r"\D", "", n) not in seen]
        add_log(f"pasted numbers: {len(pasted)} total, {len(queue)} new (ledger skipped {len(pasted) - len(queue)})")
        total = len(queue)
        qlock = threading.Lock()

        def nxt():
            with qlock:
                return queue.pop(0) if queue else None
    else:
        if not hub.clients:
            add_log("no authorized Telegram session — stopping")
            save(status="done")
            return 3
        # Numbers are fetched ON DEMAND from one shared pool: workers can outnumber sessions.
        # total = what the run will process: --limit, else at least one number per creator.
        # --limit N = stop after N numbers; 0 = keep going until Stop / max-otp / max-fails / every TG session is out
        total = a.limit or UNLIMITED
        add_log(f"on-demand numbers: total={total if a.limit else 'until stopped'} creators={a.workers} sessions={len(hub.clients)} mode={a.mode}"
                + (" (bulk batches are >=5; every number of a batch is used)" if a.mode == "bulk" else ""))

        _seen = set()

        # On-demand only: a number is pulled when a creator is actually ready to type it.
        # (The prefetch buffer bought numbers while workers were still booting — those were
        # paid for and never used.)
        def nxt():
            return hub.next_number(total)

    if not total:
        add_log("no numbers — stopping")
        save(status="done")
        return 3

    nw = max(1, min(a.workers, total))
    add_log(f"creators={nw} total numbers={total if total < UNLIMITED else 'until stopped'}")
    threads = [threading.Thread(target=browser_worker, args=(nxt, hub, a, i + 1), daemon=True)
               for i in range(nw)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # ---- late-OTP reconciliation: a code that lands after the per-number window still counts
    try:
        d = _read_out()
        rows = d.get("rows", [])
        fixed = 0
        with hub.box_lock:
            box = list(hub.box)
        for r in rows:
            if r.get("status") == "ok":
                continue
            digits = re.sub(r"\D", "", r.get("phone") or "")
            if not digits:
                continue
            for ev in box:
                if ev.get("num") == digits or (ev.get("suffix") == digits[-4:] and ev.get("src") == "group"):
                    r["status"] = "ok"
                    r["otp"] = ev["otp"]
                    r["late"] = True
                    fixed += 1
                    break
        if fixed:
            save(rows=rows)
            add_log(f"reconciled {fixed} late OTP(s)")
    except Exception as e:  # noqa: BLE001
        add_log(f"reconcile failed: {e}")

    left = hub.unused() if not pasted else 0
    if left:
        add_log(f"{left} number(s) were fetched but never used (still in the bot batch)")
    if a.consume or a.mode == "bulk":
        try:
            add_log(f"Used All -> {hub.press_batch()}")
        except Exception as e:  # noqa: BLE001
            add_log(f"Used All failed: {e}")
    save(status="done")
    add_log("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
