"""engine.eng_mix_signup — legacy auth.meta.com signup wizard.

Verbatim slice from ``engine/run.py`` ``_MetaInstagramRunner`` (no logic change).
Mixed into :class:`engine._MetaInstagramRunner`; ``self`` provides the other
engine helpers (same browser session invariant unchanged). Zero local-repo
dependencies (``store`` only via function-local lazy import).
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import sys
import time

import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
try:
    from .eng_constants import _META_AI_APEX, _META_AI_URL  # package import
except ImportError:  # top-level `import run` (ENGINE_DIR on sys.path)
    from eng_constants import _META_AI_APEX, _META_AI_URL  # noqa: E402

class EngineSignupMixin:
    def _confirm_meta_details(self, p, tries: int = 4, timeout: int = 20) -> bool:
        """Tap Confirm on 'Edit your Meta AI details' and VERIFY it advanced.

        Observed 2026-09-26: every desktop slot sat on this screen for the whole
        run, wasting the account. Two independent causes, both handled here:
          1. the page body contains the word "Confirm" ("By tapping Confirm,
             you'll create a Meta account"), so a role/name lookup can resolve to
             the paragraph rather than the button — clicking text is a no-op;
          2. React can swallow the first click, and the old code then did a
             blind 2500ms sleep and continued regardless.
        So: exact-label button first, then poll for the advance (invariant 19 —
        never a blind sleep on an interactive screen) and retry. Returns True
        only when the screen is actually gone.
        """
        import time as _t

        def _on_details() -> bool:
            try:
                t = (p.inner_text("body") or "").lower()
            except Exception:
                return False
            # Swedish EU: "Redigera dina Meta AI-uppgifter" / "Namn (valfritt)"
            return ("edit your meta ai details" in t or "name (optional)" in t
                    or "redigera dina meta ai-uppgifter" in t or "namn (valfritt)" in t)

        def _raise_if_denied() -> None:
            # Meta's "Access Denied - not allowed to access this page at this time"
            # hides the Confirm button; retrying only burns ~40s per slot. IP block.
            try:
                t = (p.inner_text("body") or "").lower()
            except Exception:
                return
            if "not allowed to access this page" in t:
                from core.captcha import MetaCheckpointBlocked
                raise MetaCheckpointBlocked(
                    'Meta "Access Denied — not allowed to access this page at this time" '
                    "(IP blocked).")

        for attempt in range(max(1, int(tries or 1))):
            _raise_if_denied()
            clicked = False
            for sel in ('button:text-is("Confirm")',
                        'div[role="button"]:text-is("Confirm")',
                        'button:has-text("Confirm")',
                        'div[role="button"]:has-text("Confirm")',
                        # Swedish EU confirm label (unverified wording; safe — the
                        # label only exists on the localized details screen).
                        'button:text-is("Bekräfta")',
                        'div[role="button"]:text-is("Bekräfta")',
                        'button:has-text("Bekräfta")',
                        'div[role="button"]:has-text("Bekräfta")'):
                try:
                    el = p.locator(sel).first
                    if el.count() > 0 and el.is_visible():
                        el.click(timeout=4000)
                        clicked = True
                        break
                except Exception:
                    continue
            if not clicked:
                clicked = bool(self._try_click(p, "Confirm", timeout=3000))
            if not clicked:
                clicked = bool(self._try_click(p, "Bekräfta", timeout=3000))
            if not clicked:
                self.log(f'[⚠️] Meta AI details: Confirm button not found '
                         f'(attempt {attempt + 1}/{tries}).')
            end = _t.time() + max(5, int(timeout or 20))
            while _t.time() < end:
                _raise_if_denied()
                if not _on_details():
                    self.log('[✅] Meta AI details: Confirm accepted — advanced.')
                    return True
                p.wait_for_timeout(500)
            self.log(f'[⌨️] Meta AI details: still on the details screen after '
                     f'Confirm (attempt {attempt + 1}/{tries}).')
        return False

    @staticmethod
    def _sanitize_display_name(name: str, fallback: str = "Alex") -> str:
        """Strip non-display characters (math symbols like ×, emojis, digits, symbols) keeping valid name letters and spaces."""
        if not name:
            return fallback
        import unicodedata
        s = str(name)
        if not any(unicodedata.category(c).startswith("L") for c in s):
            return fallback
        leetspeak = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b"}
        chars = []
        for ch in s:
            if ch in leetspeak:
                chars.append(leetspeak[ch])
                continue
            cat = unicodedata.category(ch)
            if cat.startswith("L"):
                chars.append(ch)
            elif ch in ("'", "-"):
                chars.append(ch)
            else:
                chars.append(" ")
        cleaned = re.sub(r"\s+", " ", "".join(chars)).strip()
        cleaned = cleaned.strip("-' ")
        if len(cleaned) < 2:
            return fallback
        if cleaned.islower():
            cleaned = cleaned.title()
        return cleaned

    @staticmethod
    def _dob_parts(dob_month, dob_day, dob_year):
        """Normalize DOB to (month_en, month_sv, day, year, month_num).

        dob_month arrives in TWO shapes: month NAME ("October", from
        eng_mix_base._MONTHS) or month NUMBER ("10", from run_native_cycle).
        Old code did int(dob_month) which throws for names -> month empty ->
        picker keeps default October/2026 (0 years old) -> Next stays disabled
        -> stuck on "Get started on Meta AI". Handle both.
        """
        import calendar as _cal
        sv_months = ("", "januari", "februari", "mars", "april", "maj", "juni",
                     "juli", "augusti", "september", "oktober", "november", "december")
        month_en, month_sv, mi = "", "", 0
        raw = str(dob_month or "").strip()
        try:
            mi = int(raw)
            if 1 <= mi <= 12:
                month_en = _cal.month_name[mi]
                month_sv = sv_months[mi]
        except Exception:
            mi = 0
        if not month_en:
            low = raw.lower()
            for i in range(1, 13):
                if low == _cal.month_name[i].lower() or low == sv_months[i]:
                    mi = i
                    month_en = _cal.month_name[i]
                    month_sv = sv_months[i]
                    break
            if not month_en and raw:
                # unknown shape: pass through as-is (option match is tolerant)
                month_en = raw
                mi = 0
        try:
            day = str(int(str(dob_day)))
        except Exception:
            day = str(dob_day or "")
        year = str(dob_year or "")
        return month_en, month_sv, day, year, mi

    def _learned_meta_details(self, p) -> bool:
        """Drive the learned post-email screens by their exact controls.

        'Get started on Meta AI': birthday comboboxes (Month/Day/Year, default is
        today so the year must be changed) + Password textbox + Next.
        'Edit your Meta AI details': username is prefilled, Name is optional, Confirm.
        Returns True when at least one learned screen was handled.
        """
        from engine import page_state as _ps
        handled = False
        for _ in range(8):
            st = _ps.classify(p)
            if st == "get_started":
                self.log('[🎂] Learned screen: "Get started on Meta AI" (birthday + password).')
                try:
                    month, month_local, day, year, _mi = self._dob_parts(
                        self.dob_month, self.dob_day, self.dob_year)
                    # Swedish EU combobox labels: "Välj dag / Välj månad / Välj år"
                    # (2026-10-16); option values are the bare day/year number and
                    # the month name ("October" / "oktober"). matching is
                    # tolerant (exact then substring) so wrapped labels like
                    # "Dag 16" / "År 1995" also resolve.
                    for combo_labels, value_candidates in (
                        (("Select Day", "Välj dag"), (day,)),
                        (("Select Month", "Välj månad"), (month, month_local)),
                        (("Select Year", "Välj år"), (year,)),
                    ):
                        cb = None
                        for lbl in combo_labels:
                            c = p.get_by_role("combobox", name=lbl, exact=True).first
                            if c.count():
                                cb = c
                                break
                            # non-exact fallback: wrapped labels ("Dag 16")
                            c2 = p.get_by_role("combobox", name=lbl, exact=False).first
                            if c2.count():
                                cb = c2
                                break
                        if cb is None or not cb.count():
                            continue
                        picked = False
                        for val in value_candidates:
                            if not val:
                                continue
                            try:
                                cb.click(timeout=4000)
                                opt = p.get_by_role("option", name=val, exact=True).first
                                if not opt.count():
                                    opt = p.get_by_role("option", name=val, exact=False).first
                                if opt.count() and opt.is_visible():
                                    opt.click(timeout=4000)
                                    picked = True
                                    break
                            except Exception:
                                continue
                        if not picked:
                            try:
                                cb.click(timeout=3000)
                                for val in value_candidates:
                                    if val and p.evaluate(
                                        """({v}) => {
                                            const vs = String(v).trim().toLowerCase();
                                            const opts = Array.from(document.querySelectorAll('[role="option"]'));
                                            const o = opts.find(o => (o.innerText || '').trim().toLowerCase().includes(vs));
                                            if (o) { o.scrollIntoView({block:'center'}); o.click(); return true; }
                                            return false;
                                        }""", {"v": val}):
                                        picked = True
                                        break
                            except Exception:
                                pass
                    # VERIFY the picker actually moved off the default (Year 2026
                    # = 0 years old = Next disabled). Old code never checked, so a
                    # missed year click left Next dead and the run stuck here.
                    try:
                        combo_txt = p.evaluate("""() => {
                            const els = Array.from(document.querySelectorAll('div[role="combobox"]'));
                            return els.map(e => (e.innerText || '').replace(/\\n/g, ' ').trim()).join(' | ');
                        }""")
                    except Exception:
                        combo_txt = ""
                    self.log(f'[🎂] DOB set: {month} {day} {year} [{combo_txt[:120]}]')
                    if year and year not in str(combo_txt):
                        self.log(f'[⚠️] DOB year {year} not in picker ({combo_txt[:80]}) — retrying, not clicking Next.')
                        p.wait_for_timeout(1000)
                        continue
                    # Password lives on the SAME screen; Next stalls until filled.
                    # get_by_role("textbox", "Password") misses the unlabeled
                    # input[type=password], so use the robust shared helper.
                    if hasattr(self, "_prefill_getstarted_password"):
                        self._prefill_getstarted_password(p)
                    else:
                        try:
                            pw = p.get_by_role("textbox", name="Password", exact=True).first
                            if not pw.count():
                                pw = p.get_by_role("textbox", name="Lösenord", exact=True).first
                            if pw.count():
                                pw.fill(self.password, timeout=4000)
                        except Exception:
                            pass
                    p.wait_for_timeout(300)
                    # This variant renders "Continue" (not "Next") + "Save login
                    # info" checkbox. Old code only looked for Next/Nästa, found
                    # nothing, and looped back into re-picking Day forever.
                    # Dismiss any still-open listbox first: an open Day dropdown
                    # overlaps Continue and swallows the click (see screenshot).
                    try:
                        p.keyboard.press("Escape")
                        p.wait_for_timeout(300)
                    except Exception:
                        pass
                    try:
                        h = p.get_by_role("heading", name="Get started on Meta AI").first
                        if h.count() and h.is_visible():
                            h.click(timeout=2000)
                            p.wait_for_timeout(300)
                    except Exception:
                        pass
                    nxt = None
                    for _bn, _ex in (("Continue", True), ("Fortsätt", True),
                                     ("Next", True), ("Nästa", True),
                                     ("Continue", False), ("Next", False)):
                        try:
                            cand = p.get_by_role("button", name=_bn, exact=_ex).first
                            if cand.count() and cand.is_visible():
                                nxt = cand
                                break
                        except Exception:
                            continue
                    if nxt is None:
                        self.log('[⚠️] Continue/Next button not found on get_started screen.')
                        p.wait_for_timeout(1000)
                        continue
                    try:
                        nxt.click(timeout=6000)
                    except Exception:
                        try:
                            nxt.evaluate("e => e.click()")
                        except Exception:
                            pass
                    # VERIFY advance: old code blind-slept 2s and claimed handled
                    # even when Next was a no-op (age 0). Poll classify instead.
                    advanced = False
                    for _w in range(10):
                        p.wait_for_timeout(500)
                        try:
                            if _ps.classify(p) != "get_started":
                                advanced = True
                                break
                        except Exception:
                            break
                    if advanced:
                        handled = True
                    else:
                        self.log('[⚠️] Still on get_started after Next — will retry picker.')
                        continue
                except Exception as e:
                    self.log(f'[⚠️] Learned birthday/password screen failed: {e}')
                    break
            elif st == "details":
                break
            elif st == "edit_details" or (
                    p.get_by_role("heading", name="Edit your Meta AI details").count() > 0
                    or p.get_by_role("heading", name="Redigera dina Meta AI-uppgifter").count() > 0):
                self.log('[✔] Learned screen: "Edit your Meta AI details" — confirming.')
                try:
                    conf = p.get_by_role("button", name="Confirm", exact=True).first
                    if not conf.count():
                        conf = p.get_by_role("button", name="Bekräfta", exact=True).first
                    conf.click(timeout=6000)
                    handled = True
                    p.wait_for_timeout(2500)
                except Exception as e:
                    self.log(f'[⚠️] Confirm failed: {e}')
                    break
            else:
                break
        return handled

    def meta_signup(self):
        p = self.page
        if getattr(self, "name", None):
            self.name = self._sanitize_display_name(self.name)
        self.log('[🌐] Opening Meta account signup…')

        # Low-fraud funnel first; meta.ai Log-in entry on retry (never a bare
        # auth.meta.com goto — that renders a different registration variant
        # without the modal waterfall/state).
        try:
            funnel_ok = self.meta_ai_signup_funnel(p)
        except Exception:
            funnel_ok = False

        if not funnel_ok:
            # Retry through the same modal entry the funnel uses (www, then
            # apex) so the block below clicks modal "Sign up" like manual.
            landed = False
            for entry_url in (_META_AI_URL, _META_AI_APEX):
                try:
                    p.goto(entry_url, wait_until="domcontentloaded", timeout=60000)
                    p.wait_for_timeout(3000)
                except Exception:
                    continue
                try:
                    cur_u = (p.url or "").lower()
                    body = (p.inner_text("body") or "").lower()
                except Exception:
                    continue
                if "meta.ai" in cur_u and (
                    "sign in to get started" in body
                    or "where should we start" in body
                    or "what can i do for you" in body
                    or "sign up" in body
                    or "log in" in body
                ):
                    landed = True
                    break
                self.log('[⚠️] meta.ai entry did not render the modal; trying alternate entry…')
            if not landed:
                if "meta.ai" in (p.url or ""):
                    raise RuntimeError("Meta entry stalled on meta.ai (IP throttled) — cooldown or retry")
                self.log('[⚠️] meta.ai entries did not render; continuing anyway (fail-fast below will judge).')

        if funnel_ok:
            clicked_email_btn = True
        else:
            # Check if the page is rendering the Meta AI modal (as in media_1789619105619.png)
            bounced = 0
            for _ in range(3):
                tail = (p.inner_text("body") or "").lower()
                # Swedish EU modal: "Logga in för att komma igång" (2026-10-16)
                if ("sign in to get started" in tail or "log in or sign up to ask meta ai" in tail
                        or "where should we start" in tail or "logga in för att komma igång" in tail):
                    self.log('[🌐] Detected "Sign in to get started" modal — clicking "Sign up"…')
                    clicked_modal_signup = False
                    for sel in (
                        'div[role="dialog"] button:has-text("Sign up"):not(:has-text("Instagram")):not(:has-text("Facebook"))',
                        'div[role="dialog"] [role="button"]:has-text("Sign up"):not(:has-text("Instagram")):not(:has-text("Facebook"))',
                        'div[role="dialog"] a:has-text("Sign up"):not(:has-text("Instagram")):not(:has-text("Facebook"))',
                        'div[role="dialog"] div:has-text("Sign up"):not(:has-text("Instagram")):not(:has-text("Facebook"))',
                        'button:has-text("Sign up"):not(:has-text("Instagram")):not(:has-text("Facebook"))',
                        'div[role="button"]:has-text("Sign up"):not(:has-text("Instagram")):not(:has-text("Facebook"))',
                        'a:has-text("Sign up"):not(:has-text("Instagram")):not(:has-text("Facebook"))',
                        # Swedish EU "Registrera dig" (verified 2026-10-16)
                        'div[role="dialog"] button:has-text("Registrera dig"):not(:has-text("Instagram")):not(:has-text("Facebook"))',
                        'div[role="dialog"] [role="button"]:has-text("Registrera dig"):not(:has-text("Instagram")):not(:has-text("Facebook"))',
                        'button:has-text("Registrera dig"):not(:has-text("Instagram")):not(:has-text("Facebook"))',
                        'div[role="button"]:has-text("Registrera dig"):not(:has-text("Instagram")):not(:has-text("Facebook"))',
                    ):
                        try:
                            el = p.locator(sel).first
                            if el.count() > 0 and el.is_visible():
                                try:
                                    href = el.get_attribute("href")
                                    if href and href.startswith("http"):
                                        if self._is_ig_or_fb_url(href):
                                            self.log('[⚠️] "Sign up" link points to Instagram/Facebook — skipping (want Meta signup).')
                                        else:
                                            p.goto(href)
                                            clicked_modal_signup = True
                                            break
                                except Exception:
                                    pass
                                if not self._tap_or_click(p, el):
                                    el.click(force=True)
                                clicked_modal_signup = True
                                self.log(f'[✔] Clicked modal "Sign up" via {sel}')
                                break
                        except Exception:
                            pass
                    if not clicked_modal_signup:
                        try:
                            p.evaluate("""() => {
                                for (const el of document.querySelectorAll('button, div[role="button"], a, span')) {
                                    const t = (el.innerText || '').trim().toLowerCase();
                                    if (t === 'sign up' || t === 'registrera dig') {
                                        el.click(); return true;
                                    }
                                }
                                return false;
                            }""")
                        except Exception:
                            pass
                    p.wait_for_timeout(3500)
                    if self._is_ig_bounce_url(p.url):
                        bounced += 1
                        self.log(f'[⚠️] "Sign up" bounced to Instagram ({bounced}/2) — returning to the Meta entry.')
                        # Two bounces in a row is Meta gate/throttle, not a flake.
                        # Before, we returned to meta.ai and then fell through to
                        # the email step on a page that never rendered it, ending
                        # with a misleading "Could not verify email field was
                        # populated" (observed 2026-09-27 14:59). Abort with the
                        # real reason instead of burning the slot on a hot IP.
                        if bounced >= 2:
                            raise RuntimeError(
                                "Meta signup bounced to Instagram twice (IP throttled / Meta "
                                "gating) — cooldown 5-10 min, lower creators to 1-2, retry")
                        try:
                            p.goto(_META_AI_URL, wait_until="domcontentloaded", timeout=60000)
                            p.wait_for_timeout(2500)
                        except Exception:
                            pass
                        continue
                else:
                    break

            # New UI (2026-10-17): the signup modal is gone — clean meta.ai
            # shows plain "Log in" buttons leading to the auth.meta.com
            # chooser. Enter through them when still on meta.ai (the modal
            # block above is then a no-op and the email block below runs on
            # the chooser page).
            try:
                if "meta.ai" in (p.url or "").lower():
                    _login_clicked = False
                    # Role-based first: CSS :text-is("Log in") matches nothing
                    # on the live page (verified headless 2026-10-17).
                    for _nm in ("Log in", "Logga in"):
                        try:
                            if self._try_click(p, _nm, timeout=3000):
                                _login_clicked = True
                                break
                        except Exception:
                            pass
                    if not _login_clicked:
                        for _sel in (
                            'button:has-text("Log in"):not(:has-text("Facebook")):not(:has-text("Instagram"))',
                            '[role="button"]:has-text("Log in"):not(:has-text("Facebook")):not(:has-text("Instagram"))',
                            'button:has-text("Logga in"):not(:has-text("Facebook")):not(:has-text("Instagram"))',
                        ):
                            try:
                                _el = p.locator(_sel).first
                                if _el.count() > 0 and _el.is_visible():
                                    if not self._tap_or_click(p, _el):
                                        _el.click(force=True)
                                    _login_clicked = True
                                    self.log(f'[✔] Clicked meta.ai "Log in" via {_sel}')
                                    break
                            except Exception:
                                continue
                    if _login_clicked:
                        p.wait_for_timeout(3500)
            except Exception:
                pass

            # A Meta signup must never continue on an Instagram page.
            if self._is_ig_bounce_url(p.url):
                raise RuntimeError(
                    "Meta signup bounced to Instagram (IP throttled / Meta gating) — "
                    "cooldown 5-10 min, lower creators to 1-2, retry")

            # Click "Use mobile number or email" (strictly ignore Facebook / Instagram buttons)
            self.log('[🌐] Selecting "Use mobile number or email"…')
            clicked_email_btn = False
        for _attempt in range(6):
            self._dismiss_blocking_dialogs(p)
            for sel in [
                'div[role="button"]:has-text("Use mobile number or email")',
                'button:has-text("Use mobile number or email")',
                'div[role="button"]:has-text("Use email")',
                'button:has-text("Use email")',
                '[aria-label*="mobile number or email" i]',
                # Swedish EU chooser (verified 2026-10-16)
                'div[role="button"]:has-text("Använd mobilnummer eller e-post")',
                'button:has-text("Använd mobilnummer eller e-post")',
                '[aria-label*="använd mobilnummer" i]',
            ]:
                try:
                    el = p.locator(sel).first
                    if el.is_visible():
                        self._human_click(p, el, 4000)
                        clicked_email_btn = True
                        break
                except Exception:
                    pass
            if clicked_email_btn:
                break
            # Fallback by accessible role
            for btn_name in ["Use mobile number or email", "Use mobile number or email address", "Use email",
                             "Använd mobilnummer eller e-postadress", "Använd mobilnummer eller e-post"]:
                if self._try_click(p, btn_name, timeout=2000):
                    clicked_email_btn = True
                    break
            if clicked_email_btn:
                break
            p.wait_for_timeout(1000)
        p.wait_for_timeout(2500)

        # Fill email
        self._dismiss_blocking_dialogs(p)
        # Fill email — Swedish EU field accessible name is "Mobilnummer eller
        # e-post" (2026-10-16); the DOM input is type=text with inputmode=email
        # and NO aria-label/placeholder, so the label-based fill needs the
        # localized names.
        filled_email = False
        for field_name in ("Mobile number or email", "Mobile number or email address", "Email", "mobile number",
                           "Mobilnummer eller e-post", "Mobilnummer eller e-postadress", "E-post"):
            if self._try_fill(p, field_name, self.email, timeout=6000):
                filled_email = True
                break
        if not filled_email:
            try:
                inp = p.locator('input[type="email"], input[inputmode="email"], input[name*="email" i], input[name*="contact" i], input[autocomplete="email"], input[autocomplete="username"][inputmode="email"], input[aria-label*="email" i], input[aria-label*="mobil" i], input[placeholder*="email" i], input[placeholder*="e-post" i]').first
                if inp.is_visible():
                    self._clean_fill(p, inp, self.email)
                    filled_email = True
            except Exception:
                pass
        if not filled_email and self._dismiss_blocking_dialogs(p):
            # a consent modal was covering the field: retry once now that it is gone
            for field_name in ("Mobile number or email", "Mobile number or email address", "Email", "mobile number",
                               "Mobilnummer eller e-post", "Mobilnummer eller e-postadress", "E-post"):
                if self._try_fill(p, field_name, self.email, timeout=6000):
                    filled_email = True
                    break
        if filled_email:
            self.log(f'[📧] Filled Meta email: {self.email}')
        else:
            self.log('[⚠️] Could not verify email field was populated.')

        # Strictly click Continue (exclude Facebook and Instagram buttons).
        # Swedish EU button label: "Fortsätt" (verified 2026-10-16); "Fortsätt
        # med Facebook/Instagram" must never be clicked.
        clicked_continue = False
        try:
            continue_btn = p.locator('button:has-text("Continue"):not(:has-text("Facebook")):not(:has-text("Instagram")), div[role="button"]:has-text("Continue"):not(:has-text("Facebook")):not(:has-text("Instagram"))').first
            if continue_btn.is_visible():
                self._human_click(p, continue_btn, 6000)
                clicked_continue = True
        except Exception:
            pass
        if not clicked_continue:
            try:
                continue_btn = p.locator('button:has-text("Fortsätt"):not(:has-text("Facebook")):not(:has-text("Instagram")), div[role="button"]:has-text("Fortsätt"):not(:has-text("Facebook")):not(:has-text("Instagram"))').first
                if continue_btn.is_visible():
                    self._human_click(p, continue_btn, 6000)
                    clicked_continue = True
            except Exception:
                pass
        if not clicked_continue:
            self._try_click(p, "Continue", timeout=6000)
        if not clicked_continue:
            self._try_click(p, "Fortsätt", timeout=6000)
        p.wait_for_timeout(4000)

        # Mobile: "Create a new Meta account?"
        self._try_click(p, "Create new account", timeout=6000)
        p.wait_for_timeout(2000)

        # Country/risk UI variant (verified live 2026-12-19 on a US residential
        # exit): after Continue Meta renders an interstitial instead of the
        # DOB+password form —
        #   "Create a Meta Account
        #    We can't find a Meta Account for <email> ...
        #    [Get started] [I already have an account]"
        # Press the forward CTA (localized) while no form fields exist yet.
        for _inter in range(4):
            try:
                _b = (p.inner_text("body") or "").lower()
                _has_form = any(k in _b for k in (
                    "date of birth", "select day", "födelsedatum",
                    "first name", "surname", "new password", "password",
                    "lösenord", "confirmation code", "bekräftelsekod",
                    "edit your meta", "we'll create your meta account",
                ))
                _is_interstitial = any(k in _b for k in (
                    "can't find a meta account", "can’t find a meta account",
                    "couldn't find a meta account", "couldn’t find a meta account",
                    "create a meta account", "create a new meta account",
                    "create a new meta ai account", "find your account",
                    "hitta ditt konto", "kunde inte hitta",
                ))
                if _is_interstitial and not _has_form:
                    self.log('[🌐] Meta account-creation interstitial — pressing its forward CTA…')
                    _clicked = False
                    for _lbl in (
                        "Get started", "Get Started", "Create a new Meta Account",
                        "Create new Meta Account", "Create a new account", "Create new account",
                        "Kom igång", "Skapa konto", "Skapa nytt konto",
                        "Continuar", "Commencer", "Loslegen", "Inizia", "Começar",
                        "Comenzar", "Weiter",
                    ):
                        if self._try_click(p, _lbl, timeout=2500):
                            _clicked = True
                            break
                    if not _clicked:
                        try:
                            clicked = p.evaluate("""() => {
                                const vis = e => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
                                    return r.width > 2 && r.height > 2 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
                                const els = [...document.querySelectorAll('button, div[role="button"], a')].filter(vis);
                                const want = ['get started', 'create a new', 'create account', 'continue'];
                                for (const w of want) {
                                    for (const el of els) {
                                        const t = (el.innerText || '').trim().toLowerCase();
                                        if (t && t.length < 40 && t.includes(w) && !/instagram|facebook/.test(t)) {
                                            el.click(); return true;
                                        }
                                    }
                                }
                                return false;
                            }""")
                            _clicked = bool(clicked)
                        except Exception:
                            pass
                    if not _clicked:
                        break
                    p.wait_for_timeout(2500)
                    continue
            except Exception:
                pass
            break

        # Fail fast: after the email step Meta must render the next screen.
        # Throttled IPs hang here on a blank spinner; abort now instead of
        # sleepwalking through name/DOB/password into a doomed code wait.
        advanced = False
        for _ in range(10):
            # Abort the moment Meta bounces to Instagram — do not wait out the
            # full stall window on an Instagram error page.
            if self._is_ig_bounce_url(p.url):
                raise RuntimeError(
                    "Meta signup bounced to Instagram (IP throttled / Meta gating) — "
                    "cooldown 5-10 min, lower creators to 1-2, retry")
            self._dismiss_blocking_dialogs(p)
            try:
                tail = (p.inner_text("body") or "").lower()
            except Exception:
                tail = ""
            # Swedish EU keywords (live 2026-10-16): "Kom igång med Meta AI"
            # (DOB+password screen), "Födelsedatum", "Lösenord",
            # "Spara inloggningsuppgifter", "Jag har redan ett konto",
            # "Ange bekräftelsekoden".
            if any(k in tail for k in ("first name", "surname", "select day",
                                       "date of birth", "get started on meta",
                                       "kom igång med meta", "födelsedatum",
                                       "skapar ditt meta-konto", "vi skapar ditt meta-konto",
                                       "spara inloggningsuppgifter",
                                       "we'll create your meta account", "save login info",
                                       "edit your meta", "i already have an account",
                                       "jag har redan ett konto",
                                       "new password", "confirmation code",
                                       "bekräftelsekod",
                                       "create a new meta account", "save your login",
                                       "finish creating", "not now", "i agree",
                                       "key points you should know", "password",
                                       "lösenord")):
                advanced = True
                break
            p.wait_for_timeout(2000)
        if not advanced:
            try:
                tail = (p.inner_text("body") or "").strip().replace("\n", " ")[:160]
            except Exception:
                tail = ""
            raise RuntimeError(
                f"Meta signup stalled after email (page: '{tail}' / {p.url}) — "
                "likely throttled: cooldown, lower concurrency, retry")

        # Learned flow (auth.meta.com): 'Get started on Meta AI' = birthday + password
        # on one screen, then 'Edit your Meta AI details' = Confirm. Driven by the exact
        # labels seen on the live page; the older per-field path is the fallback.
        learned = self._learned_meta_details(p)
        if not learned:
            # Mobile: "What's your name?"
            if self._try_fill(p, "First name", self.first, timeout=20000):
                self.log(f'[⌨️] Name: {self.name}')
                filled_last = False
                for ln_field in ("Last name", "Surname", "last_name", "lastName"):
                    if self._try_fill(p, ln_field, self.last, timeout=4000):
                        filled_last = True
                        break
                if not filled_last:
                    try:
                        inputs = p.locator('input[type="text"]').all()
                        if len(inputs) >= 2:
                            self._clean_fill(p, inputs[1], self.last)
                    except Exception:
                        pass
                self._advance(p, ["Next"], "textbox", "First name")
                p.wait_for_timeout(2000)

            # Date of birth
            if self._try_wait_combo(p, "Select day", timeout=15000) or self._try_wait_combo(p, "Välj dag", timeout=6000):
                self.log(f'[🎂] DOB: {self.dob_year}-{self.dob_month}-{self.dob_day}')
                _month_en, _month_sv, _dob_day, _dob_year, _mi = self._dob_parts(
                    self.dob_month, self.dob_day, self.dob_year)
                for _attempt in range(3):
                    try:
                        # English UI uses word months ("October"); Swedish EU uses
                        # the local name ("oktober"). _dob_parts handles both
                        # numeric ("10") and name ("October") inputs.
                        self._combo(p, "day", _dob_day)
                        self._combo(p, "dag", _dob_day)
                        if _month_en:
                            self._combo(p, "month", _month_en)
                        if _month_sv and _month_sv != _month_en.lower():
                            self._combo(p, "månad", _month_sv)
                        if _dob_year:
                            self._combo(p, "year", _dob_year)
                            self._combo(p, "år", _dob_year)
                    except Exception as exc:
                        self.log(f'[⚠️] DOB: {exc}')
                    y_text = p.evaluate("""() => {
                        const el = document.querySelector('div[role="combobox"][aria-label*="year" i], div[role="combobox"][aria-label*="år"]');
                        return el ? (el.innerText || '') : '';
                    }""")
                    if _dob_year and _dob_year in y_text:
                        self.log(f'[🎂] DOB confirmed: {y_text.replace(chr(10), " ")}')
                        break
                    p.wait_for_timeout(1000)
                # New "Get started" funnel: password lives on the SAME screen and
                # Continue/Next goes nowhere until it is filled — pre-fill before advancing.
                self._prefill_getstarted_password(p)
                self._advance(p, ["Continue", "Next", "Fortsätt", "Nästa"], "combobox", "Select day")
                p.wait_for_timeout(2000)

            # Password (mobile "New password"; desktop "Password";
            # "Get started" funnel: unlabeled input filled directly; Swedish EU "Lösenord")
            self.log('[🔑] Setting password…')
            if not self._try_fill(p, "New password", self.password, timeout=20000):
                if not self._try_fill(p, "Password", self.password, timeout=15000):
                    if not self._try_fill(p, "Lösenord", self.password, timeout=15000):
                        self._prefill_getstarted_password(p)
            if not self._advance(p, ["Next", "Continue", "Nästa", "Fortsätt"], "textbox", "New password"):
                if not self._advance(p, ["Next", "Continue", "Nästa", "Fortsätt"], "textbox", "Password"):
                    self._advance(p, ["Next", "Continue", "Nästa", "Fortsätt"], "textbox", "Lösenord")
            self.log('[➡️] Password submitted.')

            # Desktop goes straight from password to "Edit your Meta AI details":
            # there is no "Save your login info?" and no "Create account" — those
            # belong to the MOBILE funnel. The old blind 3000 + 3000 + 5000 ms sleeps
            # meant Confirm sat visible for ~11s before we even looked for it. Poll
            # for whichever screen actually rendered and return the instant it does.
            def _next_screen():
                try:
                    t = (p.inner_text("body") or "").lower()
                except Exception:
                    return None
                # Swedish EU: "Redigera dina Meta AI-uppgifter" / "Namn (valfritt)"
                if ("edit your meta ai details" in t or "name (optional)" in t
                        or "redigera dina meta ai-uppgifter" in t or "namn (valfritt)" in t):
                    return "details"
                if ("save your login info" in t or "save login info" in t
                        or "spara inloggningsuppgifter" in t
                        or "finish creating your meta account" in t):
                    return "mobile"
                return None

            def _on_details() -> bool:
                return _next_screen() == "details"

            screen = None
            for _ in range(40):  # up to ~10s, but returns the moment a screen shows
                screen = _next_screen()
                if screen:
                    break
                p.wait_for_timeout(250)

            if screen != "details":
                # Mobile: "Save your login info?" ("Spara inloggningsuppgifter" on EU Swedish)
                if not self._try_click(p, "Not now", timeout=6000):
                    if not self._try_click(p, "Inte nu", timeout=4000):
                        if not self._try_click(p, "Save", timeout=4000):
                            self._try_click(p, "Spara", timeout=4000)
                p.wait_for_timeout(1000)

                # Mobile: "Finish creating your Meta account"
                if not self._try_click(p, "Create account", timeout=8000):
                    self._try_click(p, "Skapa konto", timeout=8000)
                # Poll for the details screen rather than a blind 5s sleep (mobile
                # also passes through it on some variants).
                for _ in range(40):
                    if _on_details():
                        break
                    p.wait_for_timeout(250)

            # Desktop-only: Meta AI username/name screen ("Edit your Meta AI details")
            has_details = False
            name_input = None
            for sel in (
                'input[aria-label*="Name (optional)" i]',
                'input[placeholder*="Name (optional)" i]',
                'input[aria-label*="Namn" i]',
                'input[placeholder*="Namn" i]',
                'input[name*="name" i]',
            ):
                try:
                    inp = p.locator(sel).first
                    if inp.count() > 0 and inp.is_visible():
                        name_input = inp
                        has_details = True
                        break
                except Exception:
                    pass
            if not has_details:
                name_input = (self._visible(p, "textbox", "Name (optional)")
                              or self._visible(p, "textbox", "Name")
                              or self._visible(p, "textbox", "Namn"))
                if name_input is not None:
                    has_details = True

            if has_details:
                # Name is optional: ALWAYS leave it blank and just Confirm. Filling
                # it buys nothing (IG takes the bot's name later) and triggers
                # "Display Name Has Invalid Characters" rejections + slow retries.
                self.log('[⌨️] Meta AI details: leaving optional Name blank, continuing…')
                try:
                    cur = name_input.input_value()
                except Exception:
                    cur = ""
                if cur:
                    try:
                        # fill("") clears the field natively — no Control+A.
                        name_input.fill("")
                    except Exception:
                        pass

                # Avatar upload. Probe first: some details variants carry no
                # photo picker, and expect_file_chooser would burn 10s waiting.
                # Timeouts kept SHORT: the avatar is optional but Confirm is the step
                # that creates the account, so the picker must never stall it.
                try:
                    _probe = p.locator('input[type="file"], button[aria-label*="photo" i], button[aria-label*="avatar" i], button[aria-label*="camera" i], button[aria-label*="profile picture" i]').first
                    _has_picker = _probe.count() > 0 and _probe.is_visible()
                except Exception:
                    _has_picker = False
                if _has_picker:
                    try:
                        _sp = getattr(self, "selfie_path", None)
                        if _sp and os.path.exists(_sp):
                            with p.expect_file_chooser(timeout=3000) as _fc:
                                if not (
                                    self._try_click(p, "Add profile photo", timeout=1500)
                                    or self._try_click(p, "Add a profile photo", timeout=1000)
                                    or self._try_click(p, "Edit", timeout=1000)
                                ):
                                    try:
                                        if _probe.count() > 0 and _probe.is_visible():
                                            _probe.click(force=True, timeout=1500)
                                    except Exception:
                                        pass
                            _fc.value.set_files(_sp)
                            p.wait_for_timeout(1200)
                            self.log('[🖼️] Details avatar uploaded.')
                    except Exception as _exc:  # noqa: BLE001
                        self.log(f'[⚠️] Details avatar skipped: {_exc}')

                # This Confirm is the step that actually CREATES the account
                # ("By tapping Confirm, you'll create a Meta account"). The old
                # single _try_click + blind 2500ms left desktop slots parked on
                # this screen. Click the exact label, then POLL until the screen
                # advances, retrying.
                self._confirm_meta_details(p)

                # Detect and dynamically resolve errors on Meta AI details screen ("Display Name Has Invalid Characters" / Username)
                for check_attempt in range(4):
                    body_tail = ""
                    try:
                        body_tail = (p.inner_text("body") or "").lower()
                    except Exception:
                        pass

                    has_name_err = (
                        "display name has invalid characters" in body_tail
                        or "invalid characters" in body_tail
                    )
                    has_uname_err = (
                        "username" in body_tail
                        and ("not available" in body_tail or "invalid" in body_tail or "already taken" in body_tail)
                    )

                    if has_name_err:
                        self.log(f'[⚠️] Meta AI details: "Display Name Has Invalid Characters" detected (attempt {check_attempt + 1}/4) — clearing optional name field…')
                        try:
                            p.evaluate("""() => {
                                const err = Array.from(document.querySelectorAll('*')).find(el => 
                                    (el.innerText || '').toLowerCase().includes('display name has invalid characters')
                                );
                                if (err) {
                                    const parent = err.closest('div, form, label') || err.parentElement;
                                    const inps = parent ? Array.from(parent.querySelectorAll('input')) : [];
                                    for (const inp of inps) {
                                        inp.value = '';
                                        inp.dispatchEvent(new Event('input', { bubbles: true }));
                                        inp.dispatchEvent(new Event('change', { bubbles: true }));
                                        inp.dispatchEvent(new Event('blur', { bubbles: true }));
                                    }
                                }
                                for (const inp of document.querySelectorAll('input')) {
                                    const l = (inp.getAttribute('aria-label') || inp.placeholder || inp.name || '').toLowerCase();
                                    if (l.includes('name') && !l.includes('user')) {
                                        inp.value = '';
                                        inp.dispatchEvent(new Event('input', { bubbles: true }));
                                        inp.dispatchEvent(new Event('change', { bubbles: true }));
                                        inp.dispatchEvent(new Event('blur', { bubbles: true }));
                                    }
                                }
                            }""")
                        except Exception:
                            pass

                        try:
                            curr_name_inp = (
                                p.locator('input[aria-label*="Name" i], input[placeholder*="Name" i], input[name*="name" i]').first
                                if p.locator('input[aria-label*="Name" i], input[placeholder*="Name" i], input[name*="name" i]').count() > 0
                                else name_input
                            )
                            if curr_name_inp:
                                # fill("") clears natively — no Control+A.
                                curr_name_inp.fill("")
                                self.name = ""
                        except Exception:
                            pass

                        p.wait_for_timeout(1000)
                        self._try_click(p, "Confirm", timeout=6000)
                        self._try_click(p, "Bekräfta", timeout=3000)
                        p.wait_for_timeout(2500)

                        # If clearing name still doesn't resolve after 2 attempts, cancel task and swap
                        if check_attempt >= 2:
                            swap_hook = getattr(self, "_on_credentials_rejected", None) or getattr(self, "_on_username_taken", None)
                            if callable(swap_hook):
                                cur_uname = getattr(self, "username", "") or getattr(self, "new_username", "")
                                self.log('[⚠️] Meta AI details name error persistent — canceling task and getting fresh credentials…')
                                replacement = swap_hook("meta_display_name_rejected", cur_uname)
                                if replacement:
                                    self.name = getattr(self, "name", "")
                                    p.wait_for_timeout(1000)
                                    self._try_click(p, "Confirm", timeout=6000)
                                    self._try_click(p, "Bekräfta", timeout=3000)
                                    p.wait_for_timeout(2500)
                        continue

                    if has_uname_err:
                        self.log('[⚠️] Meta AI details: Username rejected on screen — requesting swap…')
                        swap_hook = getattr(self, "_on_credentials_rejected", None) or getattr(self, "_on_username_taken", None)
                        if callable(swap_hook):
                            cur_uname = getattr(self, "username", "") or getattr(self, "new_username", "")
                            replacement = swap_hook("meta_username_rejected", cur_uname)
                            if replacement:
                                try:
                                    uname_inp = p.locator('input[aria-label*="Username" i], input[placeholder*="Username" i], input[aria-label*="Användarnamn" i], input[placeholder*="Användarnamn" i]').first
                                    if uname_inp.is_visible():
                                        self._clean_fill(p, uname_inp, replacement)
                                        self._try_click(p, "Confirm", timeout=6000)
                                        self._try_click(p, "Bekräfta", timeout=3000)
                                        p.wait_for_timeout(2500)
                                        continue
                                except Exception:
                                    pass
                        break

                    # If Confirm or details title is still visible, retry click
                    try:
                        conf_btn = p.locator('button:has-text("Confirm"), div[role="button"]:has-text("Confirm"), button:has-text("Bekräfta"), div[role="button"]:has-text("Bekräfta")').first
                        if conf_btn.count() > 0 and conf_btn.is_visible():
                            self._tap_or_click(p, conf_btn, timeout=2000)
                            p.wait_for_timeout(2000)
                        else:
                            break
                    except Exception:
                        break

        # Confirmation code
        self.log('[📨] Waiting for the email code screen…')
        cb = None
        # A healthy run shows the code box within seconds of Confirm; 30s is ample.
        deadline = time.time() + int(os.environ.get("META_CODE_SCREEN_WAIT_S", "30") or 30)
        _last_beat = 0.0
        while time.time() < deadline and self.w.is_running:
            cb = (self._visible(p, "textbox", "Confirmation code")
                  or self._visible(p, "textbox", "Code")
                  or self._visible(p, "textbox", "Bekräftelsekod")
                  or self._visible(p, "textbox", "Kod"))
            if cb is not None:
                break
            # Meta's "Access Denied - you are not allowed to access this page at this
            # time" is an IP block: waiting 60s+ never clears it. Fail now so the
            # VPN swap is requested immediately instead of ~250s later.
            try:
                _tail = (self._page_tail(p, 300) or "").lower()
            except Exception:
                _tail = ""
            try:
                from core import vpn_rotate as _vr
                if _vr.swap_pending():
                    raise RuntimeError("Meta confirmation code screen not found (VPN swap queued)")
            except RuntimeError:
                raise
            except Exception:
                pass
            if "not allowed to access this page" in _tail:
                from core.captcha import MetaCheckpointBlocked
                raise MetaCheckpointBlocked(
                    'Meta "Access Denied — not allowed to access this page at this time" '
                    "(IP blocked).")
            # Heartbeat: log the live screen every ~10s so a slow/odd Meta
            # screen is VISIBLE in the log (and the run is not mistaken for a
            # hang). This is where signup stalled with no output before.
            if time.time() - _last_beat >= 10:
                _last_beat = time.time()
                try:
                    self.log(f'[📨] still waiting for code screen — url={(p.url or "")[:80]} | {self._page_tail(p, 120)}')
                except Exception:
                    pass
            p.wait_for_timeout(2000)
        if cb is None:
            raise RuntimeError("Meta confirmation code screen not found")
        code = self.fetch_code("meta", timeout=int(os.environ.get("META_OTP_WAIT_S", "90") or 90))
        if not code:
            raise RuntimeError("Meta confirmation code not received")
        try:
            self.meta_code = code
        except Exception:
            pass
        self._human_type(p, cb, code, timeout=10000)
        if not self._advance(p, ["Next", "Continue", "Nästa", "Fortsätt"], "textbox", "Confirmation code"):
            if not self._advance(p, ["Next", "Continue", "Nästa", "Fortsätt"], "textbox", "Code"):
                self._advance(p, ["Next", "Continue", "Nästa", "Fortsätt"], "textbox", "Bekräftelsekod")
        p.wait_for_timeout(6000)
        self.log('<font color="#00FF00"><b>[✔] Meta account confirmed.</b></font>')

        # Do not persist the account yet.  The MetaAuto-AI pipeline stores
        # credentials only after ensure_meta_verified() has completed the
        # checkpoint/selfie flow; keeping this method side-effect free prevents
        # a pre-verification record from being reported as a successful account.

        # Post-confirm: settle the redirect, then verify human ONLY on an
        # actual checkpoint redirect. A clean landing on meta.ai logged-in
        # home ("Where should we start?", composer, no sign-in modal) means
        # success — skip verification entirely (downstream
        # ensure_meta_verified re-checks anyway).
        try:
            try:
                self._poll_checkpoint_settled(p, timeout=20)
            except Exception:
                p.wait_for_timeout(4000)
            cur_url = (p.url or "").lower()
            try:
                cur_body = (p.inner_text("body") or "").lower()
            except Exception:
                cur_body = ""
            on_checkpoint = (
                "checkpoints" in cur_url or self._has_human_check(p)
            )
            if not on_checkpoint:
                meta_home = "meta.ai" in cur_url and (
                    "where should we start" in cur_body
                    or "what can i do for you" in cur_body
                    or "ask meta ai" in cur_body
                    or "var ska vi börja" in cur_body
                    or "vad kan jag göra för dig" in cur_body
                    or "fråga meta ai" in cur_body
                )
                # Modal text both languages: on EU the modal is
                # "Logga in för att komma igång" (2026-10-16).
                modal_gone = ("sign in to get started" not in cur_body
                              and "log in or sign up to ask meta ai" not in cur_body
                              and "logga in för att komma igång" not in cur_body
                              and "logga in eller registrera dig" not in cur_body)
                # New UI (2026-10-19): logged-out meta.ai has no modal, just a
                # top-right "Log in" button, and its composer text matches the
                # home markers — a visible Log in button means NOT signed in.
                try:
                    _login_btn = p.get_by_role("button", name=re.compile(r"^(log in|logga in)$", re.I)).first
                    if _login_btn.count() > 0 and _login_btn.is_visible():
                        modal_gone = False
                except Exception:
                    pass
                if meta_home and modal_gone:
                    self.log('<font color="#00FF00"><b>[✔] Meta session live on meta.ai — deferring to the checkpoint pass (human verification + selfie).</b></font>')
                    return
            # If a clean Continue/Next button is present (excluding Facebook/Instagram), advance.
            # Swedish EU button: "Fortsätt" / "Nästa" (never "Fortsätt med Facebook/Instagram").
            try:
                cont_btn = p.locator('button:has-text("Continue"):not(:has-text("Facebook")):not(:has-text("Instagram")), div[role="button"]:has-text("Continue"):not(:has-text("Facebook")):not(:has-text("Instagram")), button:has-text("Next"):not(:has-text("Facebook")):not(:has-text("Instagram")), button:has-text("Fortsätt"):not(:has-text("Facebook")):not(:has-text("Instagram")), button:has-text("Nästa"):not(:has-text("Facebook")):not(:has-text("Instagram"))').first
                if cont_btn.is_visible():
                    self._human_click(p, cont_btn, 6000)
                    p.wait_for_timeout(3000)
            except Exception:
                pass
            if "checkpoints" in (p.url or "").lower() or self._has_human_check(p):
                self.log('[🌐] Meta human verification checkpoint detected (redirect)…')
                self._meta_selfie_checkpoint(p, timeout=300)
            else:
                self.log('[✔] No checkpoint visible yet — the checkpoint pass will drive human verification + selfie.')
        except Exception as exc:
            self.log(f'[⚠️] Meta checkpoint step: {exc}')
