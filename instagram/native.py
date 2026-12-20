"""IG NATIVE email signup for bot-issued tasks (Taskly 2FA).

Mixed into MetaInstaRunner via InstagramFlowMixin; ``self`` provides the
run._MetaInstagramRunner helpers (same-session invariant unchanged).

Flow (learned live 2026-09-28 on Taskly "📱 Create Inst (2FA)"):
  bot First name/Login/Password/Email (Email ordered async after Start) ->
  instagram.com/ front page -> "Create new account"/"Sign up" taps ->
  phone wall -> "Sign up with email" escape -> email -> Next -> bot Get-code
  key -> 6-digit code -> Next -> name/username/password/birthday details ->
  feed.

  Front-door entry is LOAD-BEARING (learned 2026-09-28): deep-linking
  straight to /accounts/signup/email/ gets its email codes REJECTED
  ("invalid or expired") while the identical steps driven click-by-click
  from the homepage validate fine. Never URL-jump past the front door here.

No Meta account, no temp mailbox: the email AND its code both come from the
bot. Code-freshness (the 2026-09-28 failure): the bot's mailbox can hold an
OLDER code from a previous use — IG rejects it ("invalid or has expired").
So: wait for delivery before the first Get-code press, and on a rejection
re-press Get code for a FRESH read (max 3 codes), never hammer Next.
"""
from __future__ import annotations

import os
import random
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ai_config import Urls  # noqa: E402
try:
    from .helpers import IGDeadEnd
except ImportError:
    from instagram.helpers import IGDeadEnd  # type: ignore

IG_HOME = Urls.IG_HOME
IG_LOGIN = Urls.IG_LOGIN


def _random_adult_dob() -> tuple:
    """Random adult birthday (year, month-index-1..12, day)."""
    return (random.randint(1992, 2001), random.randint(1, 12), random.randint(1, 28))


class IgNativeMixin:
    """IG native email signup with bot-issued credentials."""

    def ig_signup_native(self, email, first_name, login, password,
                         request_code=None, max_codes: int = 3, dob=None) -> str:
        """Run native signup; return the IG username live on the feed.

        ``request_code`` — zero-arg callable returning a fresh 6-digit email
        code from the bot (each call re-presses Get code). Raises on phone
        wall without escape, human checkpoint, TTL-safe bounds left to caller.
        """
        p = self._ig_tab()
        self.log('[🌐] IG native signup: front-door entry (homepage taps, no deep link)…')
        # Front door only: homepage -> "Create new account"/"Sign up" taps.
        # A deep jump straight to the signup URL gets its email codes rejected
        # ("invalid or expired") while click-through validates fine — so a
        # failed entry FAILS LOUD instead of silently deep-linking.
        entered = self._native_front_door(p)
        if not entered:
            raise RuntimeError("native signup front-door entry blocked (no Sign up control)")

        dob = dob or _random_adult_dob()
        codes_tried = 0
        tried_codes = set()
        email_sent = False
        email_taps = 0
        terms_since = 0.0
        terms_last_click = 0.0
        terms_clicks = 0
        failed_load_since = 0.0
        failed_load_reloaded = False
        deadline = time.time() + 300  # hard bound: one signup attempt, 5 min
        _last_key = ""
        _beat = time.time()

        while time.time() < deadline and self._native_running():
            low = self._native_page_text(p)
            url = p.url or ""
            # Heartbeat: the waits below are silent by design (bot delivery,
            # React hydration) — narrate the current screen so a healthy run
            # is never mistaken for a stuck one.
            _key = (url[-40:] + "|" + low[:60]).replace("\n", " ")
            if _key != _last_key:
                _last_key = _key
                _beat = time.time()
                self.log(f'[🌐] native signup @ {_key[:100]}')
                if "use_instrumented_renderer" in url.lower():
                    self.log(f'[🌐] native signup instrumented URL: {url[:260]}')
            elif time.time() - _beat >= 30:
                _beat = time.time()
                self.log(f'[🌐] native signup still working @ {_key[:100]}')

            # --- human verification checkpoint (terminal dead end) -----------
            _url_low = (url or "").lower()
            if ("confirm you're human" in low or "suspect automated" in low
                    or "accounts/suspended" in _url_low
                    or "__coig_ufac=1" in _url_low
                    or "/challenge/" in _url_low
                    or "/checkpoint/" in _url_low):
                self.log('[🛡️] "Confirm you\'re human" / ufac / suspended checkpoint detected — dead end; exiting.')
                raise IGDeadEnd("Instagram 'Confirm you're human' checkpoint — dead end")

            # --- stuck "failed to load" screen (fast reload once, then fail fast) ---
            if "failed to load" in low and "/accounts/signup" in _url_low:
                if not failed_load_since:
                    failed_load_since = time.time()
                if not failed_load_reloaded and time.time() - failed_load_since >= 4:
                    failed_load_reloaded = True
                    self.log('[↻] Signup screen showed "failed to load" — reloading once…')
                    try:
                        p.reload(wait_until="domcontentloaded", timeout=20000)
                        p.wait_for_timeout(2500)
                        continue
                    except Exception:
                        pass
                if time.time() - failed_load_since >= 18:
                    raise IGDeadEnd("Instagram signup screen stuck on 'failed to load' — fast abort")
            else:
                failed_load_since = 0.0

            if self._native_phone_walled(p, low):
                raise IGDeadEnd("Instagram phone wall without email escape — dead end")
            if self._native_live(p, low, url):
                self.log('[✔] IG native signup live.')
                return self._native_settle(p)

            # --- phone wall WITH the email escape ----------------------------
            if "what's your mobile number" in low and "sign up with email" in low:
                self._tap_text(p, ("Sign up with email",))
                p.wait_for_timeout(2500)
                continue
            # --- email -------------------------------------------------------
            # Order matters: fill -> tap Next FIRST (IG sends the code on
            # Next), THEN the delivery wait. Waiting before the tap left a
            # filled form staring at an enabled Next for 25s (operator
            # report 2026-09-28).
            if self._native_on_email(low):
                if not email_sent:
                    if not self._fill_first(p, ('input[name="email"]', 'input[type="email"]',
                                                'input[inputmode="email"]', 'input[autocomplete="email"]',
                                                'input[type="text"]'), email):
                        self._try_fill(p, "Email", email, timeout=6000)
                    email_sent = True
                if email_taps < 2:
                    email_taps += 1
                    self._tap_text(p, ("Next",))
                    if email_taps == 1:
                        # Delivery window: the bot reads a SHARED mailbox —
                        # give IG time to deliver before the first Get-code
                        # press, or the bot returns someone else's/previous
                        # code ("invalid or expired").
                        self.log('[✉️] Email submitted — waiting 25s for IG delivery before Get-code…')
                        p.wait_for_timeout(25000)
                p.wait_for_timeout(2500)
                continue
            # --- code --------------------------------------------------------
            if "enter the confirmation code" in low or "confirmation code" in low:
                if codes_tried >= max_codes:
                    raise RuntimeError("email code rejected 3× (stale mailbox?) — refusing to hammer Next")
                if self._native_code_rejected(low):
                    self.log('[⚠️] IG rejected the code ("invalid or expired") — fetching a FRESH one…')
                if request_code is None:
                    raise RuntimeError("no code source (bot Get-code) for native signup")
                # Freshness rule: the bot's shared mailbox can re-issue the
                # SAME (someone else's/previous) code — never submit a code
                # twice. A duplicate means newer mail hasn't landed yet: wait
                # 20s and re-press (bounded; then abort, don't burn TTL).
                fresh = ""
                for _gp in range(3):
                    c = (request_code() or "").strip()
                    if re.fullmatch(r"\d{6}", c or "") and c not in tried_codes:
                        fresh = c
                        break
                    self.log(f'[⚠️] bot re-issued {"nothing" if not c else "a repeat code"} — '
                             f'waiting 20s for newer mail (try {_gp + 1}/3)…')
                    p.wait_for_timeout(20000)
                if not fresh:
                    raise RuntimeError("bot keeps returning the same/old code — mailbox race, aborting")
                tried_codes.add(fresh)
                codes_tried += 1
                inp_loc = None
                for sel in ('input[name="confirmationCode"]', 'input[inputmode="numeric"]',
                            'input[type="tel"]', 'input[name="email_confirmation_code"]', 'input[type="text"]'):
                    try:
                        el = p.locator(sel).first
                        if el.count() > 0 and el.is_visible():
                            inp_loc = el
                            break
                    except Exception:
                        continue
                if inp_loc:
                    if hasattr(self, "_human_type"):
                        self._human_type(inp_loc, fresh)
                    else:
                        self._clean_fill(p, inp_loc, fresh, timeout=6000)
                    try:
                        inp_loc.evaluate("(el, v) => { el.value = v; el.dispatchEvent(new Event('input',{bubbles:true})); el.dispatchEvent(new Event('change',{bubbles:true})); }", fresh)
                    except Exception:
                        pass
                    try:
                        inp_loc.press("Enter")
                    except Exception:
                        pass
                else:
                    self._fill_first(p, ('input[name="confirmationCode"]', 'input[inputmode="numeric"]',
                                         'input[type="tel"]', 'input[type="text"]'), fresh)
                if hasattr(self, "_human_pause"):
                    self._human_pause(0.2, 0.4)
                self._tap_text(p, ("Next", "Continue"))
                self.log(f'[✉️] Confirmation code {fresh} submitted — waiting for screen to advance…')
                for _sec in range(25):
                    p.wait_for_timeout(1000)
                    try:
                        cur_low = (p.inner_text("body") or "").lower()
                    except Exception:
                        cur_low = ""
                    if any(s in cur_low for s in ("what's your name", "create a username",
                                                 "password", "birthday", "birth date",
                                                 "save your login info", "agree to instagram")):
                        self.log(f'[✔] Screen advanced past confirmation code in {_sec + 1}s.')
                        break
                    if self._native_code_rejected(cur_low):
                        self.log('[⚠️] IG explicitly rejected the confirmation code.')
                        break
                    if _sec in (6, 12, 18):
                        self._tap_text(p, ("Next", "Continue"))
                continue
            # --- name --------------------------------------------------------
            if "what's your name" in low:
                fn_val = first_name or "Alex Smith"
                if not self._fill_first(p, ('input[name="fullName"]', 'input[placeholder*="Name" i]',
                                            'input[type="text"]'), fn_val):
                    self._try_fill(p, "Full name", fn_val, timeout=5000)
                self._tap_text(p, ("Next",))
                p.wait_for_timeout(3000)
                continue
            # --- username (task REQUIRES the bot login — never keep a suggestion)
            if "create a username" in low or "add a username" in low:
                self._native_set_username(p, login)
                p.wait_for_timeout(2500)
                self._tap_text(p, ("Next",))
                p.wait_for_timeout(3500)
                continue
            # --- password ----------------------------------------------------
            if self._native_on_password(low):
                self._fill_first(p, ('input[type="password"]', 'input[name="password"]'), password)
                self._tap_text(p, ("Next",))
                p.wait_for_timeout(3500)
                continue
            # --- birthday confirmation (age gate result) ----------------------
            # This modal sits ON TOP of the "How old are you?" screen, so the
            # combined frame text still contains "how old are you" and "age
            # next...". Check the confirmation FIRST or the loop keeps filling
            # the age field underneath instead of pressing OK (observed live
            # 2026-12-20: 6 identical "[age] filled Age=31" lines).
            if "setting your birthday" in low or "you're setting your birthday" in low:
                clicked = self._native_click_button(p, ("ok", "okay", "confirm"))
                self.log(f"[age] birthday confirmation OK clicked={clicked}")
                p.wait_for_timeout(3000)
                continue
            # --- age gate (new US/social variant) ----------------------------
            # Seen live 2026-12-20 through US VPN: "What's your birthday?"
            # advances to "How old are you? Age [input] Next · Use date of
            # birth · I already have…". The date-field helper logs nothing
            # there, Next lands on this screen, and without an age branch the
            # old loop sat on it until the 300 s deadline (same class of dead
            # stop as the terms screen). The mobile app fills the Age edit and
            # taps Next (emu/direct_signup.py:birthday).
            if "how old are you" in low:
                try:
                    age = max(21, min(40, 2026 - int(dob[0])))
                except Exception:
                    age = 30
                if not getattr(self, "_native_age_gate_logged", False):
                    self._native_age_gate_logged = True
                    self.log("[age-debug] screen: " + low[:500].replace("\n", " | "))
                if not self._native_age_gate(p, age):
                    self.log('[age] age gate could not be filled in main/child frames')
                p.wait_for_timeout(3500)
                continue
            # --- birthday ----------------------------------------------------
            if "birthday" in low or "birth date" in low or "birthdate" in low:
                self._native_set_dob(p, dob)
                self._tap_text(p, ("Next",))
                p.wait_for_timeout(3500)
                continue
            # --- consent -----------------------------------------------------
            # CRITICAL: Do NOT disconnect the proxy here while IG is still
            # completing the /accounts/signup -> /accounts/registered/ redirect.
            # Killing the tunnel mid-redirect causes an instant continent jump
            # (US -> host IP) which triggers __coig_ufac=1 human checkpoints.
            # Disconnect happens cleanly in run_native_cycle.py AFTER the feed
            # loads cleanly and passes the checkpoint check.
            if "agree to instagram" in low or "allow the following" in low:
                now_t = time.time()
                if not terms_since:
                    terms_since = now_t
                # Do NOT re-click while Instagram's registration spinner is submitting
                # (proof: 4.5s retry caused 3x duplicate clicks during the 10-14s redirect).
                if terms_clicks == 0 or (now_t - terms_last_click) >= 12.0:
                    if terms_clicks < 4 and self._native_accept_terms(p):
                        terms_clicks += 1
                        terms_last_click = time.time()
                p.wait_for_timeout(2500)
                if time.time() - terms_since > 150:
                    raise IGDeadEnd("IG terms screen did not advance after 150s — dead cycle")
                continue
            terms_since = 0.0
            terms_clicks = 0
            terms_last_click = 0.0
            # --- save-login modal --------------------------------------------
            if "save your login info" in low or "save login info" in low:
                self._tap_text(p, ("Not now", "Save"))
                p.wait_for_timeout(2000)
                continue
            # --- optional add-phone (has Skip; NOT the wall) ------------------
            if "add phone number" in low and "adding your number" in low:
                self._tap_text(p, ("Skip",))
                p.wait_for_timeout(2000)
                continue
            p.wait_for_timeout(2000)

        raise RuntimeError("native signup loop exhausted without reaching the feed")

    # -- helpers (screen predicates + micro-actions) -------------------------
    def _native_front_door(self, p) -> bool:
        """Walk homepage -> signup taps; True once a signup screen shows."""
        for entry in (IG_HOME, IG_LOGIN):
            try:
                p.goto(entry, wait_until="domcontentloaded", timeout=60000)
                p.wait_for_timeout(3000)
            except Exception:
                continue
            for _ in range(4):
                try:
                    low = (p.inner_text("body") or "").lower()
                except Exception:
                    low = ""
                if ("what's your mobile number" in low or "what's your email" in low
                        or "enter the confirmation code" in low
                        or "enter the email where you can be contacted" in low):
                    return True
                # Cookie wall first (it covers the entry buttons).
                if not self._tap_text(p, ("Allow all cookies", "Only allow essential cookies")):
                    if self._tap_text(p, ("Create new account", "Sign up", "Sign up with email")):
                        self.log('[➡️] Native signup: tapped front-door entry.')
                    else:
                        if not low.strip():
                            p.wait_for_timeout(3000)
                        else:
                            p.wait_for_timeout(2000)
                        continue
                p.wait_for_timeout(3500)
        return False

    def _native_running(self) -> bool:
        try:
            w = getattr(self, "w", None)
            return bool(getattr(w, "is_running", True))
        except Exception:
            return True

    def _native_live(self, p, low: str, url: str) -> bool:
        try:
            names = {c.get("name") for c in self.w.context.cookies()}
        except Exception:
            names = set()
        if "sessionid" not in names:
            return False
        # If on human check or challenge page, not live yet
        if hasattr(self, "_has_human_check") and self._has_human_check(p):
            return False
        u = (url or "").lower()
        if "challenge" in u or "checkpoint" in u:
            return False
        return ("suggested for you" in low or "accounts/registered" in url
                or "/accounts/signup" not in url)

    def _native_phone_walled(self, p, low: str) -> bool:
        """Mandatory wall = phone screen with NO email escape."""
        return ("what's your mobile number" in low
                and "sign up with email" not in low)

    def _native_page_text(self, p) -> str:
        """Visible text from the page AND its child frames (lowercase).

        The mobile signup sometimes swaps to an instrumented-renderer shell
        where the main document's body is empty while the real content is in
        a frame. Reading only p.inner_text('body') made the loop blind and
        left every slot "still working" until the 300 s deadline.
        """
        main_text = ""
        try:
            main_text = p.inner_text("body", timeout=3000) or ""
        except Exception:
            pass
        # Fast path: a normal page always has its text in the main document.
        # Do NOT poll all frames on every loop — a hidden/slow child frame can
        # burn the default 30 s timeout and wedge the whole signup loop (seen
        # 2026-12-19: stuck at "create a password" for 70 s+).
        if len(main_text.strip()) >= 20:
            return main_text.lower()
        parts = [main_text]
        try:
            main = p.main_frame
            for fr in p.frames:
                if fr == main:
                    continue
                try:
                    t = fr.inner_text("body", timeout=900) or ""
                    if t.strip():
                        parts.append(t)
                except Exception:
                    continue
        except Exception:
            pass
        return " ".join(parts).lower()

    def _native_accept_terms(self, p) -> bool:
        """Scroll the terms page and click "I agree" with a REAL mouse click.

        Learned live: the mobile terms screen's I-agree control is a DIV that
        swallows the first 1-2 JS-dispatched taps; the vault runbook says
        "DIV[role=button] -> real mouse click, retried up to 3x, loop until
        URL leaves /accounts/signup". The old _tap_text() path only dispatched
        synthetic pointer events, so every slot sat on "agree to instagram's
        terms and policies" until the signup deadline.
        """
        try:
            p.evaluate(
                """() => {
                    try {
                        document.querySelectorAll('div,[role="dialog"],section,body').forEach(el => {
                            try {
                                if (el.scrollHeight > el.clientHeight + 8) el.scrollTop = el.scrollHeight;
                            } catch (e) {}
                        });
                        window.scrollTo(0, document.body.scrollHeight);
                    } catch (e) {}
                }"""
            )
        except Exception:
            pass
        p.wait_for_timeout(250)
        wants = {
            "i agree", "agree", "agree and continue", "i agree and continue",
            "allow and continue", "allow and create", "allow the following",
            "continue",
        }
        targets = [p]
        try:
            main = p.main_frame
            targets += [fr for fr in p.frames if fr != main]
        except Exception:
            pass
        for tgt in targets:
            try:
                controls = tgt.locator(
                    'button, [role="button"], input[type="button"], input[type="submit"]'
                ).all()
            except Exception:
                continue
            for el in controls:
                try:
                    if not el.is_visible():
                        continue
                    try:
                        txt = (el.inner_text() or "").strip()
                    except Exception:
                        txt = ""
                    if not txt:
                        try:
                            txt = el.get_attribute("value") or ""
                        except Exception:
                            txt = ""
                    label = " ".join(txt.lower().split())
                    if not label or len(label) > 32 or label not in wants:
                        continue
                    try:
                        if (el.get_attribute("aria-disabled") or "").lower() == "true":
                            continue
                        if (el.get_attribute("aria-busy") or "").lower() == "true":
                            continue
                    except Exception:
                        pass
                    try:
                        if el.is_disabled():
                            continue
                    except Exception:
                        pass
                    try:
                        el.scroll_into_view_if_needed(timeout=1500)
                    except Exception:
                        pass
                    box = None
                    try:
                        box = el.bounding_box()
                    except Exception:
                        pass
                    if box and box.get("width", 0) > 0 and box.get("height", 0) > 0:
                        cx = box["x"] + box["width"] / 2.0
                        cy = box["y"] + box["height"] / 2.0
                        p.mouse.click(cx, cy)
                        self.log(f"[terms] real mouse click on '{txt.strip()}' at ({int(cx)},{int(cy)})")
                    else:
                        el.click(force=True, timeout=2500)
                        self.log(f"[terms] forced click on '{txt.strip()}'")
                    return True
                except Exception:
                    continue
        # Last resort: the terms page sometimes renders the I-agree control as
        # a styled DIV without role=button. Click the smallest visible element
        # whose exact text matches; a trusted mouse click still bubbles to the
        # React handler on its parent.
        try:
            hit = p.evaluate(
                """(wants) => {
                    const els = Array.from(document.querySelectorAll('button,a,div,span,p'));
                    let best = null;
                    for (const el of els) {
                        const t = ((el.innerText || el.textContent || '').trim().toLowerCase()).replace(/\\s+/g, ' ');
                        if (!t || !wants.includes(t)) continue;
                        if (el.getAttribute && (el.getAttribute('aria-disabled') === 'true' || el.getAttribute('aria-busy') === 'true')) continue;
                        const r = el.getBoundingClientRect();
                        if (r.width <= 0 || r.height <= 0) continue;
                        const st = getComputedStyle(el);
                        if (st.display === 'none' || st.visibility === 'hidden' || st.pointerEvents === 'none') continue;
                        if (el.querySelector && el.querySelector('button,[role="button"],a')) continue;
                        const area = r.width * r.height;
                        if (!best || area < best.area) {
                            best = { x: r.left + r.width / 2, y: r.top + r.height / 2,
                                     label: t, area: area };
                        }
                    }
                    return best;
                }""",
                sorted(wants),
            )
            if hit and hit.get("label"):
                p.mouse.click(hit["x"], hit["y"])
                self.log(f"[terms] real mouse click on '<{hit['label']}>' element at ({int(hit['x'])},{int(hit['y'])})")
                return True
        except Exception:
            pass
        now = time.time()
        if now - getattr(self, "_native_terms_warn_at", 0.0) > 15:
            self._native_terms_warn_at = now
            self.log("[terms] I-agree control not visible yet — will retry")
        return False

    def _native_click_button(self, p, labels, targets=None) -> bool:
        """Click an exact-label button in the main page or any child frame.

        Coordinates come from the locator's bounding box and the click is a
        trusted ``page.mouse.click`` (Bloks / React controls ignore synthetic
        events). Returns True when a control was clicked.
        """
        wants = {" ".join(str(x).lower().split()) for x in (labels or ())}
        if targets is None:
            targets = [p]
            try:
                targets += [fr for fr in p.frames if fr != p.main_frame]
            except Exception:
                pass
        for tgt in targets:
            try:
                controls = tgt.locator(
                    'button, [role="button"], input[type="button"], input[type="submit"], a[role="button"]'
                ).all()
            except Exception:
                continue
            for el in controls:
                try:
                    if not el.is_visible():
                        continue
                    try:
                        txt = (el.inner_text() or "").strip()
                    except Exception:
                        txt = ""
                    if not txt:
                        try:
                            txt = el.get_attribute("value") or ""
                        except Exception:
                            txt = ""
                    label = " ".join(txt.lower().split())
                    if not label or label not in wants:
                        continue
                    try:
                        if (el.get_attribute("aria-disabled") or "").lower() == "true":
                            continue
                        if (el.get_attribute("aria-busy") or "").lower() == "true":
                            continue
                    except Exception:
                        pass
                    try:
                        if el.is_disabled():
                            continue
                    except Exception:
                        pass
                    try:
                        el.scroll_into_view_if_needed(timeout=1500)
                    except Exception:
                        pass
                    box = None
                    try:
                        box = el.bounding_box()
                    except Exception:
                        pass
                    if box and box.get("width", 0) > 0 and box.get("height", 0) > 0:
                        p.mouse.click(box["x"] + box["width"] / 2.0,
                                      box["y"] + box["height"] / 2.0)
                    else:
                        el.click(force=True, timeout=2500)
                    return True
                except Exception:
                    continue
        return False

    def _native_age_gate(self, p, age) -> bool:
        """Fill the "How old are you?" age input and tap Next (frames included).

        This screen appears after "What's your birthday?" on the US/locale
        variant. Its edit + Next button can live in a child frame, which the
        old main-page helpers never saw; the loop then re-filled nothing and
        sat here until the signup deadline.
        """
        targets = [p]
        try:
            targets += [fr for fr in p.frames if fr != p.main_frame]
        except Exception:
            pass
        selectors = (
            'input[name="age"]',
            'input[aria-label*="Age" i]',
            'input[placeholder*="Age" i]',
            'input[inputmode="numeric"]',
            'input[type="number"]',
            'input[type="tel"]',
            'input[type="text"]',
        )
        for tgt in targets:
            for sel in selectors:
                try:
                    cands = tgt.locator(sel).all()
                except Exception:
                    continue
                for inp in cands:
                    try:
                        if not inp.is_visible():
                            continue
                        itype = (inp.get_attribute("type") or "").lower()
                        if itype in ("hidden", "password", "checkbox", "radio",
                                     "submit", "button", "email"):
                            continue
                        val = ""
                        try:
                            self._human_type(inp, str(age))
                            val = inp.input_value(timeout=800) or ""
                        except Exception:
                            val = ""
                        if val.strip() != str(age):
                            try:
                                inp.click(force=True, timeout=1500)
                            except Exception:
                                pass
                            try:
                                inp.fill(str(age))
                                val = inp.input_value(timeout=800) or ""
                            except Exception:
                                pass
                        if val.strip() != str(age):
                            try:
                                self._react_set_value(inp, str(age))
                                val = inp.input_value(timeout=800) or ""
                            except Exception:
                                pass
                        frame_note = "main" if tgt is p else "child-frame"
                        self.log(f"[age] filled Age={age} via {sel} (val={val!r}, {frame_note})")
                        clicked = self._native_click_button(p, ("next",), targets=[tgt])
                        if not clicked:
                            clicked = self._native_click_button(p, ("next",))
                            if not clicked:
                                try:
                                    inp.press("Enter")
                                except Exception:
                                    pass
                        self.log(f"[age] next clicked={clicked}")
                        return True
                    except Exception:
                        continue
        return False

    def _native_on_email(self, low: str) -> bool:
        return ("what's your email" in low or "enter the email where you can be contacted" in low)

    def _native_code_rejected(self, low: str) -> bool:
        return ("invalid or has expired" in low or "invalid or expired" in low
                or "wrong code" in low or "incorrect" in low)

    def _native_on_password(self, low: str) -> bool:
        return ("create a password" in low or "choose a password" in low
                or "set a password" in low)

    def _tap_text(self, p, names) -> bool:
        """Tap the first visible control whose exact text matches.

        Scans button/div[role=button]/a: the front-door "Sign up" entry and
        the registered-cards Back control both render as plain links.
        """
        want = {str(n).lower() for n in names}
        try:
            for loc in (p.locator("button"), p.locator('div[role="button"]'), p.locator("a")):
                try:
                    btns = loc.all()
                except Exception:
                    continue
                for b in btns:
                    try:
                        if (b.inner_text() or "").strip().lower() in want and b.is_visible():
                            if hasattr(self, "_human_pause"):
                                self._human_pause(0.2, 0.4)
                            if self._tap_or_click(p, b):
                                if hasattr(self, "_human_pause"):
                                    self._human_pause(0.2, 0.5)
                                return True
                    except Exception:
                        continue
        except Exception:
            pass
        return False

    def _fill_first(self, p, selectors, value) -> bool:
        for sel in selectors:
            try:
                el = p.locator(sel).first
                if el.count() > 0 and el.is_visible():
                    if hasattr(self, "_human_type"):
                        self._human_type(el, str(value))
                    else:
                        self._clean_fill(p, el, str(value), timeout=6000)
                    return True
            except Exception:
                continue
        return False

    def _native_set_username(self, p, login: str) -> None:
        cur = ""
        try:
            u = p.get_by_role("textbox", name=re.compile("username", re.I)).first
            if u.count() > 0 and u.is_visible():
                try:
                    cur = u.input_value() or ""
                except Exception:
                    cur = ""
                if cur.strip().lower() != login.strip().lower():
                    if hasattr(self, "_human_type"):
                        self._human_type(u, login)
                    else:
                        self._clean_fill(p, u, login, timeout=8000)
                    self._dispatch_react_events(p, u)
                    self.log(f'[📝] Native signup username set to bot login "{login}" (was suggestion "{cur}").')
                return
        except Exception:
            pass
        self._fill_first(p, ('input[name="username"]', 'input[placeholder*="Username" i]'), login)

    def _native_set_dob(self, p, dob) -> None:
        """Set a Bloks ``input[type=date]`` the way its shadow segments listen.

        The segments reject programmatic clicks AND synthetic value sets (the
        parent carries ``pointer-events: none``; a JS-set value leaves the
        "0 years old" label and Next answers "wrong info"). Trusted arrow keys
        DO move the segments — but focus/segment order is unreliable, so every
        pass READS ``input.value``, computes the signed per-segment delta, and
        steps exactly that far, verifying afterwards (max 3 passes). Learned
        live 2026-09-28: blind arrow counts walk the date the wrong way.
        """
        import datetime as _dt
        want_y, want_m, want_d = int(dob[0]), int(dob[1]), int(dob[2])
        try:
            field = p.locator('input[type="date"]').first
            if field.count() == 0 or not field.is_visible():
                return
        except Exception:
            return
        for _pass in range(3):
            try:
                cur = (field.input_value() or "")[:10]
                cy, cm, cd = [int(x) for x in cur.split("-")]
            except Exception:
                return
            if (cy, cm, cd) == (want_y, want_m, want_d):
                break
            self.log(f'[🎂] Birthday now {cur} → want {want_y}-{want_m:02d}-{want_d:02d} (pass {_pass + 1}).')
            try:
                field.click(timeout=3000)
            except Exception:
                pass
            p.wait_for_timeout(300)
            # Month (Home = first segment), then day, then year — each call
            # re-reads and steps the short way round, verifying afterwards.
            self._native_step_segment(p, "Home", want_m, 1, 12, short=False)
            self._native_step_segment(p, None, want_d, 1, 31, short=False)
            self._native_step_segment(p, None, want_y, 1876, 2027, short=True)
            p.wait_for_timeout(400)
        try:
            cur = (field.input_value() or "")[:10]
        except Exception:
            cur = "?"
        self.log(f'[🎂] Native signup birthday set {cur}.')

    def _native_step_segment(self, p, home_key, want: int, lo: int, hi: int, short: bool) -> None:
        """Move the focused date segment to ``want`` (wrap-aware, verified)."""
        span = hi - lo + 1
        for _ in range(3):
            try:
                cur = (p.locator('input[type="date"]').first.input_value() or "")[:10]
                y, m, d = [int(x) for x in cur.split("-")]
            except Exception:
                return
            cur_v = (m if span == 12 else d) if not short else y
            if cur_v == want:
                return
            if home_key:
                try:
                    p.keyboard.press(home_key)
                except Exception:
                    pass
            # Step the short way round the wrap.
            fwd = (want - cur_v) % span
            key = "ArrowUp" if fwd <= span // 2 else "ArrowDown"
            steps = fwd if fwd <= span // 2 else span - fwd
            try:
                for _ in range(min(steps, span)):
                    p.keyboard.press(key)
                    p.wait_for_timeout(random.randint(70, 140))
                # Advance focus to the next segment for the following call.
                if not short:
                    p.keyboard.press("ArrowRight")
            except Exception:
                return

    def _native_settle(self, p) -> str:
        """Modal-first settle, then Back-out of the registered cards (never Skip)."""
        try:
            low = (p.inner_text("body") or "").lower()
        except Exception:
            low = ""
        if "save your login info" in low or "save login info" in low:
            self._tap_text(p, ("Not now", "Save"))
            p.wait_for_timeout(2000)
        try:
            if "/accounts/registered" in (p.url or ""):
                for sel in ('nav a[href="/"]', 'a[aria-label="Back"]', 'a:has-text("Back")'):
                    try:
                        el = p.locator(sel).first
                        if el.count() > 0 and el.is_visible() \
                                and "instagram" not in (el.inner_text() or "").lower():
                            if self._tap_or_click(p, el):
                                p.wait_for_timeout(4000)
                                break
                    except Exception:
                        continue
        except Exception:
            pass
        try:
            # Native 2FA tasks do NOT need the follow warm-up. The old default
            # (follow=True) burned 2 follows on suggested profiles right after
            # signup; the new "Create Insta 2FA" workspace opts out explicitly.
            _follow = str(os.environ.get("INSTA_NATIVE_FOLLOW", "0")).strip().lower() \
                not in ("0", "false", "no", "off", "")
            self.ig_dismiss_onboarding(follow=_follow)
        except Exception:
            pass
        try:
            tail = self._page_tail(p, 300)
        except Exception:
            tail = ""
        self.log(f'[🏠] Native account on feed ({(p.url or "")[:60]}… | {tail[:80]})')
        return self._native_whoami(p)

    def _native_whoami(self, p) -> str:
        """Best-effort own-username read (profile link); "" when unknown."""
        for sel in ('a[href^="/"][aria-label*="profile" i]', 'nav a:last-child'):
            try:
                el = p.locator(sel).first
                if el.count() > 0:
                    href = (el.get_attribute("href") or "").strip()
                    # Real profile hrefs are "/<username>/". Reject nav placeholders
                    # such as "#", "/explore/", "/reels/" — returning "#" made the
                    # caller think the live username differed from the bot login
                    # and abort AFTER the account had already been created.
                    if (href.startswith("/") and href != "/"
                            and not href.startswith("//") and "/" not in href[1:].rstrip("/")
                            and "." not in href[1:].strip("/")):
                        who = href.strip("/")
                        if who and who not in ("explore", "reels", "direct",
                                               "notifications", "accounts", "stories"):
                            return who
            except Exception:
                continue
        return ""
