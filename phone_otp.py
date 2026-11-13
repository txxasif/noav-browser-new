"""phone_otp.py — add a phone number to a logged-in Meta account (Account Center two-factor flow), shared by
the Meta Creator (right after the account passes human verification, in the SAME browser session) and by
OTP Lab (accounts already in the Meta list).

  Account Center -> 2FA -> SMS / WhatsApp -> "Add phone number" (country picker) -> Zenex number ->
  SMS code (resend until it lands) -> type the code into Meta -> number connected.

Everything here works on a Playwright ``page`` that is already signed in; nothing logs in. Screens are decided
from the page text (US and EU layouts differ: cookie banner, intro sheet, country default), popups that can show
up at any step (cookie consent, "Save your login info?") are cleared in every wait loop.
"""
from __future__ import annotations

import os
import re
import threading
import time
from typing import Callable, Dict, List, Optional

# set by the host to stop every wait loop (OTP Lab: SIGTERM; Meta Creator: worker stop)
stop_event = threading.Event()
_log_fn: Optional[Callable[[int, str], None]] = None
_tls = threading.local()


def set_logger(fn: Callable[[int, str], None], thread_local: bool = False) -> None:
    """Route this module's log lines to the host. ``thread_local=True`` binds ``fn`` to the CALLING thread only —
    needed in the Meta Creator, where many slots (threads) share this module."""
    global _log_fn
    if thread_local:
        _tls.fn = fn
    else:
        _log_fn = fn


def log(slot: int, msg: str) -> None:
    fn = getattr(_tls, "fn", None) or _log_fn
    if fn:
        fn(slot, msg)
    else:
        print(f"[otp:{slot}] {msg}", flush=True)


TWOFA_URL = "https://accountscenter.meta.com/password_and_security/two_factor"


# ------------------------------------------------------------------ page helpers
_FIND = """([good, bad, exact]) => {
  const els = document.querySelectorAll('button,a,[role="button"],[role="radio"],[role="option"],[role="menuitem"],label,div[tabindex="0"],span');
  for (const el of els) {
    const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
    if (r.width < 2 || r.height < 2 || cs.visibility === 'hidden' || cs.display === 'none') continue;   // NOT offsetParent: fixed overlays have none
    const t = (el.innerText || '').toLowerCase().trim();
    if (!t || t.length > 80) continue;
    if (bad.some(b => t.includes(b))) continue;
    if (good.some(g => exact ? t === g : t.includes(g))) return el;
  }
  return null;
}"""


def click_words(page, good, bad=()) -> bool:
    """Click the first visible control matching ``good``: exact label first (so "Continue" beats a sentence that
    merely contains "log in"), then substring, in priority order, skipping ``bad``."""
    for exact in (True, False):
        for g in good:
            try:
                el = page.evaluate_handle(_FIND, [[g], list(bad), exact]).as_element()
                if el:
                    el.scroll_into_view_if_needed(timeout=3000)
                    el.click(timeout=5000)
                    return True
            except Exception:  # noqa: BLE001
                continue
    return False


def first_visible(page, selectors):
    for s in selectors:
        try:
            loc = page.locator(s)
            for i in range(min(loc.count(), 6)):
                if loc.nth(i).is_visible():
                    return loc.nth(i)
        except Exception:  # noqa: BLE001
            continue
    return None


def type_into(page, selectors, text) -> bool:
    el = first_visible(page, selectors)
    if not el:
        return False
    el.click()
    el.press("Control+A")                                  # vendor: click -> Ctrl+A -> Backspace -> send_keys
    el.press("Backspace")
    el.type(text, delay=40)
    return True


_SHOTS_ON = None


def _shots_enabled() -> bool:
    """Step screenshots are a dev aid: the Windows build writes "screenshots": false to build_mode.json."""
    global _SHOTS_ON
    if _SHOTS_ON is None:
        try:
            import json
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "build_mode.json"), encoding="utf-8") as fh:
                _SHOTS_ON = json.load(fh).get("screenshots") is not False
        except Exception:  # noqa: BLE001
            _SHOTS_ON = True
    return _SHOTS_ON


def shot(page, slot, tag, run_dir) -> None:
    if not _shots_enabled():
        return
    try:
        page.screenshot(path=os.path.join(run_dir, f"{slot}_{tag}.png"))
    except Exception:  # noqa: BLE001
        pass


def goto(page, url, tries=3) -> None:
    """page.goto with retries — network blips (ERR_NETWORK_CHANGED, resets) are common on this machine."""
    for i in range(tries):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            return
        except Exception:  # noqa: BLE001
            if i == tries - 1:
                raise
            time.sleep(2 + 2 * i)


CONSENT = ["allow all cookies", "accept all", "allow essential and optional cookies", "only allow essential cookies",
           "decline optional cookies"]


def dismiss_consent(page, slot) -> bool:
    """EU IPs get a "Allow the use of cookies from Meta on this browser?" modal before anything else
    (vendor tool: 'allow all cookies' / 'accept all' / 'only allow essential')."""
    try:
        body = page.inner_text("body").lower()
    except Exception:  # noqa: BLE001
        return False
    if "cookies" not in body or not any(w in body for w in CONSENT):
        return False
    if click_words(page, CONSENT):
        log(slot, "cookie consent dismissed")
        time.sleep(1.2)
        return True
    return False


CAPTCHA_JS = """() => {
  const q = (s) => document.querySelector(s);
  if (q('iframe[src*="recaptcha"]') || q('div.g-recaptcha')) return 'recaptcha';
  if (q('iframe[src*="hcaptcha.com"]') || q('div.h-captcha')) return 'hcaptcha';
  if (q('iframe[src*="challenges.cloudflare.com"]') || q('div.cf-turnstile')) return 'turnstile';
  for (const f of document.querySelectorAll('iframe')) {
    const src = (f.src || '').toLowerCase(), r = f.getBoundingClientRect();
    if ((src.includes('captcha') || src.includes('challenge')) && r.width > 100 && r.height > 50) return 'iframe_captcha';
  }
  return '';
}"""


def has_human_check(page) -> bool:
    """auth.meta.com/checkpoints/... ("Confirm you're human to use your account"). The EU cookie page also
    carries 'checkpoints' in its QUERY, so only the PATH counts (same rule as core/captcha.py)."""
    try:
        path = page.url.split("?")[0]
        if "/checkpoints/" in path:
            return True
        return "confirm you're human" in page.inner_text("body").lower() or "confirm you’re human" in page.inner_text("body").lower()
    except Exception:  # noqa: BLE001
        return False


def upload_selfie(page, slot) -> bool:
    from ai_config import get_random_selfie
    path = get_random_selfie()
    try:
        for fr in page.frames:
            inp = fr.locator("input[type='file']")
            if inp.count():
                inp.first.set_input_files(path)
                log(slot, "selfie uploaded")
                return True
        with page.expect_file_chooser(timeout=8000) as fc:
            click_words(page, ["upload image", "upload", "choose file", "add photo"], ["cancel", "back"])
        fc.value.set_files(path)
        log(slot, "selfie uploaded (file chooser)")
        return True
    except Exception as e:  # noqa: BLE001
        log(slot, f"selfie upload failed: {str(e)[:80]}")
        return False


def solve_human_check(page, slot, run_dir, timeout: float = 240) -> bool:
    """Same approach as the Meta Creator: click Continue, let the bundled Visual-AI captcha extension solve the
    widget (we only wait for it to disappear), upload the verification selfie when asked, repeat until the
    page leaves the checkpoint. Needs the solver browser (extension loaded)."""
    t0, clicks, waited_log, selfied = time.time(), 0, False, 0
    shot(page, slot, "human_check", run_dir)
    log(slot, "human check: solving")
    while time.time() - t0 < timeout and not stop_event.is_set():
        if dismiss_popups(page, slot):
            continue
        if not has_human_check(page):
            log(slot, f"human check passed in {time.time() - t0:.0f}s")
            time.sleep(1.5)
            return True
        try:
            body = " ".join(page.inner_text("body").lower().split())
            cap = page.evaluate(CAPTCHA_JS)
        except Exception:  # noqa: BLE001
            time.sleep(1)
            continue
        if cap:
            if not waited_log:
                waited_log = True
                log(slot, f"captcha widget: {cap} — waiting for the solver extension")
                shot(page, slot, "captcha", run_dir)
            time.sleep(3)
            continue
        if ("verification selfie" in body or "upload a selfie" in body or "upload image" in body) and selfied < 3:
            selfied += 1
            upload_selfie(page, slot)
            time.sleep(2)
            click_words(page, ["continue", "next", "submit"], ["back", "cancel"])
            time.sleep(2)
            continue
        if clicks < 8:
            clicks += 1
            if click_words(page, ["continue", "next", "confirm", "verify", "start", "submit", "i'm not a robot"],
                           ["back", "cancel", "facebook", "instagram"]):
                time.sleep(2.5)
                continue
        time.sleep(2)
    shot(page, slot, "human_check_timeout", run_dir)
    return False


def dismiss_save_login(page, slot) -> bool:
    """auth.meta.com "Save your login info?" modal -> Not now (never Save)."""
    try:
        body = page.inner_text("body").lower()
    except Exception:  # noqa: BLE001
        return False
    if "save your login info" not in body and "save login info" not in body:
        return False
    if click_words(page, ["not now", "inte nu"], ["save your"]):
        log(slot, "save-login dialog: Not now")
        time.sleep(1.0)
        return True
    for ws in ("Not now", "Inte nu"):                         # styled div: real mouse click at its centre
        try:
            loc = page.get_by_text(ws, exact=True).last
            box = loc.bounding_box() if loc.count() else None
            if box:
                page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                log(slot, "save-login dialog: Not now (mouse)")
                time.sleep(1.0)
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def saved_acct_tile(page, email) -> bool:
    """Click the masked saved-account row ("u********l@t*********.org") when it is OUR account; else do nothing."""
    local, _, dom = (email or "").lower().partition("@")
    try:
        loc = page.get_by_text(re.compile(r"\*+.*@.*\*+"))
        for i in range(min(loc.count(), 4)):
            el = loc.nth(i)
            if not el.is_visible():
                continue
            m = " ".join((el.inner_text() or "").lower().split())
            lm, _, dm = m.partition("@")
            if local and lm[:1] == local[:1] and lm[-1:] == local[-1:] and dm[:1] == dom[:1] and dm.rsplit(".", 1)[-1] == dom.rsplit(".", 1)[-1]:
                el.click(timeout=5000)
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def resolve_saved_chooser(page, email, slot=0) -> bool:
    """"Log in with your Meta Account" chooser (saved cookies, session not active): tap OUR saved account, or
    "Use another account" when it is someone else's. True when a click was made."""
    try:
        body = (page.inner_text("body") or "").lower()
    except Exception:  # noqa: BLE001
        return False
    if "log in with your meta account" not in body or "use another account" not in body:
        return False
    if saved_acct_tile(page, email):
        log(slot, "saved account chooser -> continuing as the saved account")
        return True
    return click_words(page, ["use another account"])


def dismiss_popups(page, slot) -> bool:
    """Random interstitials that can show up at any step: EU cookie consent, "Save your login info?"."""
    return dismiss_consent(page, slot) or dismiss_save_login(page, slot)


POPUPS = (["not now", "skip", "dismiss", "close", "later"], ["facebook", "instagram"])


DIAL = ("880", "977", "224", "223", "228", "229", "236", "237", "255", "261", "374", "44", "62", "63", "84", "91",
        "92", "60", "65", "66", "94", "95", "32", "47", "49", "1", "7")


# the names Meta's country picker shows ("Cameroon (+237)", "Guinea (+224)"): the row is found by name AND code, so a
# shared calling code can never pick the wrong country
COUNTRY = {"880": "Bangladesh", "977": "Nepal", "224": "Guinea", "223": "Mali", "228": "Togo", "229": "Benin",
           "236": "Central African Republic", "237": "Cameroon", "255": "Tanzania", "261": "Madagascar",
           "374": "Armenia", "44": "United Kingdom", "62": "Indonesia", "63": "Philippines", "84": "Vietnam",
           "91": "India", "92": "Pakistan", "60": "Malaysia", "65": "Singapore", "66": "Thailand",
           "94": "Sri Lanka", "95": "Myanmar", "32": "Belgium", "47": "Norway", "49": "Germany",
           "1": "United States", "7": "Russia"}


def dial_of(rng: str) -> str:
    """Country calling code of a Zenex range (longest prefix wins)."""
    for c in sorted(DIAL, key=len, reverse=True):
        if str(rng).startswith(c):
            return c
    return ""


def set_country(page, cc: str, slot, run_dir) -> bool:
    """The phone dialog defaults to the account's country; click Change and pick the one for ``cc``."""
    pat = re.compile(r"\(\+%s\)" % re.escape(cc))                    # any "(+237)" row
    name = COUNTRY.get(cc, "")
    named = re.compile(r"%s\s*\(\+%s\)" % (re.escape(name), re.escape(cc))) if name else pat   # "Cameroon (+237)"
    try:
        if named.search(page.inner_text("body")):
            return True
    except Exception:  # noqa: BLE001
        pass
    if not click_words(page, ["change"], ["password", "profile"]):
        shot(page, slot, "no_change_link", run_dir)
        return False
    time.sleep(1.5)
    shot(page, slot, "country_picker", run_dir)
    box = first_visible(page, ["input[type='search']", "input[placeholder*='earch' i]", "input[type='text']"])
    if box:                                   # filter the list by the dial code when there is a search box
        try:
            box.fill(name or ("+" + cc))
            time.sleep(1)
        except Exception:  # noqa: BLE001
            pass
    for _ in range(25):                        # the list can be long: scroll until the row shows up
        try:
            for want in ((named, pat) if named is not pat else (pat,)):      # the named row first, any "(+cc)" row after
                loc = page.get_by_text(want)
                for i in range(min(loc.count(), 5)):
                    if loc.nth(i).is_visible():
                        loc.nth(i).click(timeout=4000)
                        time.sleep(1)
                        shot(page, slot, "country_set", run_dir)
                        click_words(page, ["done", "confirm", "save", "continue", "ok"], ["cancel", "back"])
                        time.sleep(1)
                        return bool(pat.search(page.inner_text("body")))
        except Exception:  # noqa: BLE001
            pass
        page.mouse.wheel(0, 700)
        time.sleep(0.4)
    shot(page, slot, "country_not_found", run_dir)
    return False


TEL_SEL = ["input[type='tel']", "input[name='phone']", "input[name='phone_number']",
           "input[inputmode='tel']", "input[autocomplete='tel']", "input[placeholder*='phone' i]"]


SMS_WORDS = ["sms or whatsapp", "text message", "sms", "whatsapp"]


SMS_BAD = ["email", "authentication app", "authenticator", "duo", "security key"]


def reach_phone_screen(page, slot, run_dir, timeout: float = 75,
                       on_human_check: Optional[Callable[[object], bool]] = None) -> bool:
    """Account Center -> 2FA -> the "Add phone number" screen, whichever way this account/IP shows it:
    consent banner (EU) -> intro sheet ("Set up extra protection", Get started) -> profile -> method
    chooser (SMS / WhatsApp) -> phone field. Decides from the page text every time; unknown screens are
    screenshotted once so the next run can learn them."""
    t0, seen = time.time(), set()
    last = {}                                               # key -> time of the last press (retry every few seconds)

    def due(key: str, gap: float = 3.5) -> bool:
        if time.time() - last.get(key, 0) >= gap:
            last[key] = time.time()
            return True
        return False

    while time.time() - t0 < timeout and not stop_event.is_set():
        time.sleep(0.8)
        if dismiss_popups(page, slot):
            continue
        if first_visible(page, TEL_SEL):
            return True
        if has_human_check(page):
            # inside the Meta Creator the host's own (proven) checkpoint solver is used
            solved = on_human_check(page) if on_human_check else solve_human_check(page, slot, run_dir)
            if not solved:
                return False
            continue
        try:
            body = " ".join(page.inner_text("body").lower().split())
        except Exception:  # noqa: BLE001
            continue
        key = body[:90]
        if key not in seen:
            seen.add(key)
            shot(page, slot, f"nav{len(seen)}", run_dir)
            log(slot, f"screen: {body[:90]}")
        # A press can be lost while the sheet is still hydrating, so these are retried every few seconds for as
        # long as the screen is still showing — never "3 tries and give up".
        if "get started" in body or "set up extra protection" in body:
            if due("intro"):
                click_words(page, ["get started", "set up"], ["facebook", "instagram", "back"])
            continue
        if any(w in body for w in ("sms", "whatsapp", "text message")) and any(w in body for w in ("authentication", "security method", "choose", "method")):
            if due("method"):
                click_words(page, SMS_WORDS, SMS_BAD)
                time.sleep(0.6)
                click_words(page, ["next", "continue"], ["back", "cancel"])
            continue
        if "add phone number" in body:
            continue                                        # the field is about to render
        if due("generic", 2.5):
            click_words(page, ["continue", "next"], ["facebook", "instagram", "back", "cancel", "change"])
    shot(page, slot, "nav_timeout", run_dir)
    return False


CONTACT_URL = "https://accountscenter.meta.com/youraccount/contact_points/"


def reach_contact_add(page, slot, run_dir, timeout: float = 45) -> bool:
    """Contact info -> Add new contact info -> Add mobile number.

    This is the path that keeps working AFTER a number is already on the account
    (the 2FA intro sheet is gone by then). Verified live on Account Center.
    """
    t0 = time.time()
    if "contact_points" not in (page.url or ""):
        goto(page, CONTACT_URL)
        time.sleep(2.5)
    last = 0.0
    while time.time() - t0 < timeout and not stop_event.is_set():
        if first_visible(page, TEL_SEL):
            return True
        if dismiss_popups(page, slot):
            continue
        try:
            body = " ".join(page.inner_text("body").lower().split())
        except Exception:  # noqa: BLE001
            time.sleep(0.6)
            continue
        if time.time() - last > 3:
            last = time.time()
            if "add mobile number" in body:
                if click_words(page, ["add mobile number"], ["change", "back", "cancel"]):
                    time.sleep(1.5)
                    continue
            if "add new contact info" in body:
                click_words(page, ["add new contact info"], ["see notification", "back"])
                time.sleep(1.5)
                continue
        time.sleep(0.6)
    return first_visible(page, TEL_SEL)


def open_phone_dialog(page, slot, run_dir, cc: str = "", on_human_check=None) -> bool:
    """Everything up to a READY "Add phone number" dialog: Account Center, any human check / cookie banner /
    intro sheet on the way, SMS option, and the dialog's country switched to +cc. Nothing is bought yet — the
    caller buys the number only once this is True (a number bought before this point is wasted)."""
    if "two_factor" not in (page.url or ""):
        goto(page, TWOFA_URL)
        time.sleep(3)
    if not reach_phone_screen(page, slot, run_dir, on_human_check=on_human_check):
        # the 2FA intro sheet is gone once the account HAS a number -> use Contact info
        log(slot, "2FA add-screen not found — trying Contact info → Add mobile number")
        if not reach_contact_add(page, slot, run_dir):
            return False
    if cc and not set_country(page, cc, slot, run_dir):
        log(slot, f"could not switch the dialog to +{cc}")
        return False
    return True


def enter_phone(page, typed: str, slot, run_dir) -> bool:
    """Type the (already country-stripped) number into the open dialog and press Next."""
    if not type_into(page, TEL_SEL, typed):
        shot(page, slot, "no_phone_input", run_dir)
        return False
    shot(page, slot, "phone_filled", run_dir)
    return click_words(page, ["continue", "next", "send", "verify"], ["back", "cancel", "change"]) or True


def add_phone(page, number_full: str, slot, run_dir, cc: str = "") -> bool:
    """Account Center -> 2FA -> SMS / WhatsApp -> type the number -> continue."""
    if "two_factor" not in page.url:
        goto(page, TWOFA_URL)
        time.sleep(3)
    if not reach_phone_screen(page, slot, run_dir):
        return False
    sel = TEL_SEL
    if cc and not set_country(page, cc, slot, run_dir):
        log(slot, f"could not switch the dialog to +{cc}; typing the full +number instead")
        number_full = "+" + cc + number_full
    if not type_into(page, sel, number_full):
        shot(page, slot, "no_phone_input", run_dir)
        return False
    shot(page, slot, "phone_filled", run_dir)
    return click_words(page, ["continue", "next", "send", "verify"], ["back", "cancel", "change"]) or True


def click_resend(page) -> bool:
    return click_words(page, ["resend code", "resend sms", "resend", "send again", "send new code", "get new code"],
                       ["cancel", "back", "change", "different", "wrong"])


# ------------------------------------------------------------------ one account
ERR_WORDS = ("isn't right", "isn’t right", "incorrect", "expired", "invalid code", "wrong code", "try again later")


DONE_WORDS = ("phone number added", "number added", "you're all set", "you’re all set", "two-factor authentication is on",
              "turned on", "confirmed", "success", "all done")


def submit_sms_code(page, code: str, slot, run_dir) -> bool:
    """Type the SMS code into Meta's confirmation step and Continue. True when Meta accepted it (the code
    screen is gone, or a success text shows) — i.e. the number is now connected to the account."""
    time.sleep(1.0)
    dismiss_popups(page, slot)
    box = first_visible(page, ["input[name='code']:not([disabled])", "input[autocomplete='one-time-code']:not([disabled])",
                                "input[inputmode='numeric']:not([disabled])", "input[type='text']:not([disabled])",
                                "input[type='tel']:not([disabled])"])
    if not box:
        log(slot, "no code field on screen — cannot confirm the number")
        shot(page, slot, "no_code_field", run_dir)
        return False
    box.click()
    box.press("Control+A")
    box.press("Backspace")
    box.type(code, delay=60)
    shot(page, slot, "sms_code_typed", run_dir)
    click_words(page, ["next", "continue", "confirm", "done", "submit"], ["back", "cancel", "resend", "change"])
    t_end = time.time() + 40
    while time.time() < t_end:
        time.sleep(1.5)
        if dismiss_popups(page, slot):
            continue
        try:
            txt = " ".join(page.inner_text("body").lower().split())
        except Exception:  # noqa: BLE001
            return True                                      # navigated away
        if any(w in txt for w in ERR_WORDS):
            log(slot, "SMS code rejected")
            shot(page, slot, "sms_code_rejected", run_dir)
            return False
        if any(w in txt for w in DONE_WORDS) or not first_visible(page, ["input[name='code']", "input[autocomplete='one-time-code']"]):
            shot(page, slot, "number_connected", run_dir)
            return True
    shot(page, slot, "sms_code_timeout", run_dir)
    return False


CONTACT_URL = "https://accountscenter.meta.com/personal_info/contact_points/"
_KNOWN_LINES = ("contact info", "see notification preferences", "add new contact info", "home")


def existing_numbers(page, slot: int, run_dir: str) -> List[str]:
    """Phone numbers already on the account: Account Center -> Contact info lists the email and, when there is
    one, the number as a second row (seen live: an account with no number shows only its email and "Add new contact
    info"). Free — nothing is bought. A line counts when it has no '@' and carries a number (6+ digits)."""
    goto(page, CONTACT_URL)
    time.sleep(4)
    for _ in range(4):
        if dismiss_popups(page, slot):
            time.sleep(1)
    try:
        txt = page.inner_text("body")
    except Exception:  # noqa: BLE001
        return []
    shot(page, slot, "contact_points", run_dir)
    found = []
    for line in (ln.strip() for ln in txt.split("\n")):
        low = line.lower()
        if not line or "@" in line or low in _KNOWN_LINES or low.startswith(("use this info", "manage your")):
            continue
        if len(re.sub(r"\D", "", line)) >= 6 or re.match(r"^\+\s?\d", line):
            found.append(line[:40])
    return found


def pick_range(ranges: List[str], counter: List[int]) -> str:
    """Round-robin over the selected ranges (``counter`` is a one-item list shared by the workers)."""
    rng = ranges[counter[0] % len(ranges)]
    counter[0] += 1
    return rng


FINAL_GRACE_S = 60.0     # wait this long after the LAST allowed resend before giving up (bounded by the account timeout)


def add_number_flow(page, zx, ranges: List[str], slot: int, run_dir: str, *, counter: Optional[List[int]] = None,
                    strip_cc: str = "", max_resend: int = 20, first_wait: float = 25, resend_every: float = 20,
                    timeout: float = 240, confirm: bool = True, precheck: bool = False,
                    on_step: Optional[Callable[..., None]] = None,
                    on_human_check: Optional[Callable[[object], bool]] = None) -> Dict[str, object]:
    """The whole number part on an already signed-in ``page``.

    Returns {status, range, number, otp, secs, resends} with status one of
      connected   Meta accepted the SMS code — the number is on the account
      otp         the code arrived but Meta did not accept it (or ``confirm`` is off)
      no_otp      no SMS within ``timeout`` (after ``max_resend`` resends)
      phone_failed  the phone screen could not be reached / the number not entered
      error       anything else (message in ``note``)
    ``on_step(name, **info)`` is called for progress markers: number, code (with resends).
    """
    step = on_step or (lambda *a, **k: None)
    rng = pick_range(ranges, counter if counter is not None else [0])
    out: Dict[str, object] = {"status": "error", "range": rng}
    try:
        if precheck:                                   # an account that already has a number must not buy another
            have = existing_numbers(page, slot, run_dir)
            if have:
                out.update(status="has_number", number=have[0])
                log(slot, f"account already has a number ({have[0]}) — nothing bought")
                return out
        # 1) get the phone dialog READY first (human checks, banners, country) — buy only after that
        cc = dial_of(re.sub(r"\D", "", rng)) or strip_cc          # the range decides the country; strip_cc only when the range is unknown
        step("dialog", range=rng)
        if not open_phone_dialog(page, slot, run_dir, cc, on_human_check=on_human_check):
            out["status"] = "phone_failed"
            out["note"] = "could not open the Add phone number dialog (no number was bought)"
            log(slot, out["note"])
            return out
        # 2) now buy the number
        step("number", range=rng)
        num = zx.get_number(rng)
        full = num.get("number") or num.get("full_number")           # vendor order: "number" first
        if not str(full).startswith("+"):
            full = "+" + str(full)
        out["number"] = full
        log(slot, f"number {full} from {rng}")
        step("number_ok", number=full, range=rng)
        digits = re.sub(r"\D", "", full)
        if cc and digits.startswith(cc):
            typed = digits[len(cc):]
        else:
            typed = digits
            log(slot, f"number does not start with the dialog country +{cc} — typing it whole")
        log(slot, f"dialog country +{cc or '?'}, typing {typed}")
        if not enter_phone(page, typed, slot, run_dir):
            out["status"] = "phone_failed"
            return out
        step("code", number=full)
        t_sent, resends, code = time.time(), 0, ""
        next_resend = t_sent + first_wait
        last_poll = 0.0
        while time.time() - t_sent < timeout and not stop_event.is_set():
            dismiss_popups(page, slot)
            # Meta refuses to send after a few adds in a row (per-account throttle, not a hard cap)
            try:
                body = page.inner_text("body").lower()
            except Exception:  # noqa: BLE001
                body = ""
            if "temporary error sending your confirmation text" in body:
                out["status"] = "rate_limited"
                out["note"] = "Meta: temporary error sending your confirmation text"
                log(slot, "Meta refused to send the SMS (temporary error) — account throttled, moving on")
                return out
            if time.time() - last_poll >= 3:                    # Zenex is polled every 3 s; the resend clock ticks every second
                last_poll = time.time()
                try:
                    msgs = zx.messages(full)
                except Exception:  # noqa: BLE001
                    msgs = []
                for m in msgs:
                    c = re.findall(r"\b(\d{5,8})\b", str(m.get("otp", "")))
                    if c:
                        code = c[0]
                        break
                if code:
                    break
            if time.time() >= next_resend:
                if resends >= max_resend:                  # every allowed resend used and the last one had its wait: give up now
                    log(slot, f"max resends ({max_resend}) reached, no code — moving on")
                    break
                if click_resend(page):
                    resends += 1
                    log(slot, f"resend #{resends}")
                    step("code", resends=resends)
                # after the last allowed resend: a final grace for its SMS (codes land ~45-55 s after the number is typed), then give up
                next_resend = time.time() + (FINAL_GRACE_S if resends >= max_resend else resend_every)
            time.sleep(1)
        out["secs"] = round(time.time() - t_sent, 1)
        out["resends"] = resends
        if not code:
            log(slot, f"no OTP in {out['secs']}s ({resends} resends)")
            out["status"] = "no_otp"
            return out
        out["otp"] = code
        log(slot, f"OTP {code} after {out['secs']}s ({resends} resends)")
        out["status"] = "otp"
        if confirm and submit_sms_code(page, code, slot, run_dir):
            tail = re.sub(r"\D", "", full)[-7:]
            listed = existing_numbers(page, slot, run_dir)
            digs = [re.sub(r"\D", "", x) for x in listed]
            digs = [d for d in digs if len(d) >= 7]
            if not digs:                                   # Contact info unreadable (login/blank page) — the code was accepted
                log(slot, f"number {full} connected (code accepted; Account Center list unreadable)")
                out["status"] = "connected"
                out["note"] = "unverified"
            elif any(d.endswith(tail) or tail.endswith(d[-7:]) for d in digs):
                log(slot, f"number {full} connected (verified in Account Center)")
                out["status"] = "connected"
            else:
                log(slot, f"code accepted but {full} not in Account Center list {listed} — not counted")
                out["note"] = "code accepted, number not listed"
        return out
    except Exception as e:  # noqa: BLE001
        out["status"] = "error"
        out["note"] = str(e)[:200]
        log(slot, f"error: {str(e)[:120]}")
        return out
