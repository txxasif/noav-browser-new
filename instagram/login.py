"""Instagram authentication & direct login. Mixed into MetaInstaRunner via InstagramFlowMixin; ``self`` provides run._MetaInstagramRunner helpers."""
from __future__ import annotations

import os
import sys
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ai_config import Urls  # noqa: E402
try:
    from .helpers import IGDeadEnd
except ImportError:  # pragma: no cover - top-level import path
    from instagram.helpers import IGDeadEnd  # type: ignore


class IgLoginMixin:
    """Instagram authentication & direct login."""

    def _ig_has_login_form(self, p) -> bool:
        try:
            for sel in ('input[name="username"]', 'input[autocomplete="username"]'):
                el = p.locator(sel).first
                if el.count() > 0 and el.is_visible():
                    return True
        except Exception:
            pass
        return False

    def _ig_open_login_form(self, p) -> bool:
        """Front-door entry to the login form (homepage taps, no deep link).

        A straight goto to /accounts/login/ is the same deep-landing signal
        as the signup URL (learned 2026-09-28: deep-landed sessions get
        rejected downstream while click-through validates). Walk in via the
        homepage "Log in" entry; the login URL itself stays as the fallback
        (it is the normal auth entry, not a funnel deep link), and a blocked
        entry fails loud instead of spinning the stall loop.
        """
        try:
            p.goto(Urls.IG_HOME, wait_until="domcontentloaded", timeout=60000)
            p.wait_for_timeout(3000)
        except Exception:
            pass
        for _ in range(4):
            if self._ig_has_login_form(p):
                return True
            handled = False
            for bt in (
                "Allow all cookies", "Only allow essential cookies", "Decline optional cookies",
                # Live EU Swedish IG cookie sheet (2026-10-16): allow = "Tillåt
                # alla cookies", decline = "Neka valfria cookies".
                "Tillåt alla cookies", "Neka valfria cookies",
                "Alle Cookies erlauben", "Autoriser tous les cookies", "Permitir todas las cookies"
            ):
                try:
                    if self._try_click(p, bt, timeout=2500):
                        p.wait_for_timeout(1000)
                        handled = True
                        break
                except Exception:
                    pass
            if handled:
                continue
            tapped = False
            for role in ("button", "link"):
                try:
                    if self._try_click(p, "Log in", role=role, timeout=3000):
                        self.log('[➡️] Instagram: tapped front-door "Log in".')
                        tapped = True
                        break
                except Exception:
                    pass
            p.wait_for_timeout(3000 if tapped else 2000)
        try:
            p.goto(Urls.IG_LOGIN, wait_until="domcontentloaded", timeout=60000)
            p.wait_for_timeout(3000)
            return self._ig_has_login_form(p)
        except Exception:
            return False

    def ig_login(self):
        """Open Instagram and log in with the Meta email/password."""
        p = self._ig_tab()
        self.log('[🌐] Instagram: opening login…')
        if not self._ig_open_login_form(p):
            raise RuntimeError("Instagram login entry blocked (no login form) — refusing blind stall loop")
        self._require_ig_rendered(p, "Instagram login")

        # 1. Cookie banners & sheets
        for bt in (
            "Allow all cookies", "Only allow essential cookies", "Decline optional cookies", "Allow",
            "Tillåt alla cookies", "Neka valfria cookies",
            "Alle Cookies erlauben", "Autoriser tous les cookies", "Permitir todas las cookies", "Consenti tutti i cookie"
        ):
            if self._try_click(p, bt, timeout=3000):
                p.wait_for_timeout(1000)
                break
        self._dismiss_ig_sheets(p)

        # 1b. Check if Instagram immediately prompts with active Meta session (Continue as [Name])
        for sel in (
            'button:has-text("Continue as")',
            'div[role="button"]:has-text("Continue as")',
            '[aria-label*="Continue as" i]',
        ):
            try:
                cont_btn = p.locator(sel).first
                if cont_btn.count() > 0 and cont_btn.is_visible():
                    txt = (cont_btn.inner_text() or "").strip()
                    if "facebook" not in txt.lower():
                        self.log(f'[➡️] Found active Meta session prompt: "{txt}". Tapping…')
                        try:
                            cont_btn.tap(timeout=3000)
                        except Exception:
                            cont_btn.click(force=True, timeout=3000)
                        p.wait_for_timeout(4000)
                        return
            except Exception:
                pass

        # 2. Fill Email / Username — Swedish EU field label:
        # "Mobilnummer, användarnamn eller e-post" (verified 2026-10-16).
        filled_email = False
        for nm in (
            "Username, email or mobile number",
            "Mobile number, username or email",
            "Phone number, username, or email",
            "Mobilnummer, användarnamn eller e-post",
            "username",
            "email",
        ):
            if self._try_fill(p, nm, self.email, timeout=6000):
                filled_email = True
                break
        if not filled_email:
            for sel in ('input[name="username"]', 'input[type="text"]', 'input[autocomplete="username"]', 'input[aria-label*="email" i]'):
                try:
                    el = p.locator(sel).first
                    if el.count() > 0 and el.is_visible():
                        try:
                            self._human_type(el, self.email)
                            self._dispatch_react_events(p, el)
                        except Exception:
                            self._clean_fill(p, el, self.email, timeout=6000)
                        filled_email = True
                        break
                except Exception:
                    pass
        self.log(f'[✉️] IG login email filled: {self.email}')

        # 3. Fill Password — Swedish EU label: "Lösenord" (verified 2026-10-16)
        filled_pwd = False
        for nm in ("Password", "password", "Lösenord"):
            if self._try_fill(p, nm, self.password, timeout=6000):
                filled_pwd = True
                break
        if not filled_pwd:
            for sel in ('input[name="password"]', 'input[type="password"]'):
                try:
                    el = p.locator(sel).first
                    if el.count() > 0 and el.is_visible():
                        try:
                            self._human_type(el, self.password)
                            self._dispatch_react_events(p, el)
                        except Exception:
                            self._clean_fill(p, el, self.password, timeout=6000)
                        filled_pwd = True
                        break
                except Exception:
                    pass

        # 3b. Force-enable the Log in button: without synced React state it
        # stays dimmed and the tap lands on a disabled button (the stall).
        try:
            p.evaluate("""() => {
              document.querySelectorAll('input').forEach(el => {
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
              });
            }""")
        except Exception:
            pass

        # 3c. "Filled form, disabled submit". Two causes, one symptom:
        #   (1) the Bloks/React page is still HYDRATING — the submit is disabled
        #       by design until the app boots (the loading bar in the screenshot);
        #   (2) the values were written without React seeing them (the
        #       select-all-on-a-wrapper bug) — controlled state is empty, so the
        #       button never enables.
        # Either way a blind tap is a silent no-op and we just spin the stall
        # loop. So: wait for the control to ENABLE (hydration grace), then if it
        # is still disabled re-dispatch input/change, and finally force-enable it
        # before clicking.
        def _login_btn_disabled():
            try:
                return p.evaluate("""() => {
                    const cands = Array.from(document.querySelectorAll('button, div[role="button"]'))
                      .filter(el => /^log ?in$/i.test((el.innerText || el.textContent || '').trim()));
                    const b = cands[0];
                    if (!b) return null;
                    return !!(b.disabled) || (b.getAttribute('aria-disabled') === 'true');
                }""")
            except Exception:
                return None

        _btn = None
        for _ in range(10):          # ~10s hydration grace
            _btn = _login_btn_disabled()
            if _btn is False:        # control found and ENABLED
                break
            p.wait_for_timeout(1000)
        if _btn is True:
            self.log('[🖱️] Log in button stayed DISABLED — re-syncing React form state…')
            try:
                p.evaluate("""() => {
                    document.querySelectorAll('input').forEach(el => {
                        el.dispatchEvent(new Event('input', { bubbles: true }));
                        el.dispatchEvent(new Event('change', { bubbles: true }));
                        el.dispatchEvent(new Event('blur', { bubbles: true }));
                    });
                }""")
            except Exception:
                pass
            p.wait_for_timeout(600)
            if _login_btn_disabled() is True:
                self.log('[🖱️] Still disabled — force-enabling the Log in control.')
                try:
                    p.evaluate("""() => {
                        const cands = Array.from(document.querySelectorAll('button, div[role="button"]'))
                          .filter(el => /^log ?in$/i.test((el.innerText || el.textContent || '').trim()));
                        for (const b of cands) {
                            try { b.disabled = false; } catch (e) {}
                            b.removeAttribute('disabled');
                            b.setAttribute('aria-disabled', 'false');
                        }
                    }""")
                except Exception:
                    pass
                p.wait_for_timeout(300)

        # 4. Blur input and trigger submit on Log in button
        try:
            p.evaluate("document.activeElement && document.activeElement.blur()")
        except Exception:
            pass

        # 4b. Defensive: clear any document-wide selection and RE-ASSERT the
        # field values before submitting. A stray select-all (Control+A on a
        # non-input) leaves the page highlighted and the form unsynced, so the
        # Log in tap is a no-op — the "odd/selecting" screen operators see.
        try:
            p.evaluate("""() => {
              const s = window.getSelection && window.getSelection();
              if (s && s.rangeCount) s.removeAllRanges();
            }""")
        except Exception:
            pass
        try:
            for _sel, _val in (('input[name="username"]', self.email),
                               ('input[name="password"]', self.password)):
                _el = p.locator(_sel).first
                if _el.count() > 0 and _el.is_visible():
                    _cur = ""
                    try:
                        _cur = _el.input_value()
                    except Exception:
                        _cur = ""
                    if _cur != _val:
                        _el.fill(_val, timeout=4000)
                        self.log(f'[✉️] IG login: re-asserted {_sel} (was emptied by a selection glitch).')
        except Exception:
            pass

        # 5. Tap submit / Log in button
        if not self._click_ig_login_btn(p):
            try:
                p.keyboard.press("Enter")
            except Exception:
                pass

        # 6. Verify submission & handle stuck login
        for attempt in range(10):
            p.wait_for_timeout(2500)

            # Fast fail checks: account rejected or phone wall -> quit immediately
            _text = (self._page_text(p) if hasattr(self, "_page_text") else self._page_tail(p, 1000)).lower()
            if "can't find account" in _text or p.get_by_text("Can't find account", exact=False).count() > 0:
                # Dynamic route (fresh Meta, no IG profile yet): the dialog
                # offers Sign up — that IS the onboarding entry. Click through
                # and return "needs_join" so the caller proceeds to the Meta
                # link card + join wizard instead of killing the whole run.
                # Returns None (old behavior: raise) only when no signup path.
                joined = False
                for sel in (
                    'button:has-text("Sign up")',
                    'div[role="button"]:has-text("Sign up")',
                    'button:has-text("Create new account")',
                    'div[role="button"]:has-text("Create new account")',
                ):
                    try:
                        el = p.locator(sel).first
                        if el.count() > 0 and el.is_visible():
                            self._tap_or_click(p, el) if hasattr(self, "_tap_or_click") else el.click(force=True, timeout=4000)
                            joined = True
                            break
                    except Exception:
                        continue
                if joined:
                    self.log('[➡️] Instagram: fresh Meta (no IG profile) — routed to Sign up / join wizard.')
                    p.wait_for_timeout(4000)
                    return "needs_join"
                self.log('[❌] Instagram: "Can\'t find account" detected — Meta account not recognized. Quitting immediately.')
                raise RuntimeError("Instagram: Can't find account (Meta credentials invalid or rejected)")

            if "what's your mobile number" in _text or p.get_by_text("What's your mobile number", exact=False).count() > 0:
                self.log('[❌] Instagram: "What\'s your mobile number?" phone wall detected. Quitting immediately.')
                raise RuntimeError("Instagram: Phone number verification required (What's your mobile number)")

            # Wrong password -> fail fast with a clear error (no blind rounds).
            if "password was incorrect" in _text or "incorrect password" in _text:
                self.log('[❌] Instagram: wrong password rejected. Quitting immediately.')
                raise RuntimeError("Instagram: incorrect password (login rejected)")

            if (
                p.get_by_text("No Instagram account found", exact=False).count() > 0
                or p.get_by_text("No Instagram profile found", exact=False).count() > 0
                or "no instagram profile found" in _text
                or p.locator('[aria-label*="View Meta account details" i]').count() > 0
                or p.locator('button:has-text("View Meta account details")').count() > 0
                or p.get_by_text("Meta Horizon", exact=False).count() > 0
                or "sessionid" in self._ig_cookie_names()
                or "/accounts/login" not in p.url
            ):
                break

            # DEAD END: the saved-account CHOOSER ('Continue' + 'Use another
            # profile' + 'Create new account', profile named in the screenshot
            # style frankvasquezvr13940 / teresa_thompsonokl_47769). The browser
            # is logged OUT — abort instead of tapping "Continue" into a session
            # that will never link (operator decision 2026-09-28).
            try:
                if self._is_ig_dead_end_chooser(p):
                    raise IGDeadEnd("IG saved-account chooser (logged out — session dropped) — dead end")
            except IGDeadEnd:
                raise
            except Exception:
                pass

            # One-tap prompt check
            try:
                _tail = self._page_tail(p, 300)
                if ("Continue as" in _tail or ("Continue" in _tail and "Use another profile" in _tail)):
                    for c_sel in (
                        'button:has-text("Continue as")',
                        'div[role="button"]:has-text("Continue as")',
                        'button:has-text("Continue")',
                        'div[role="button"]:has-text("Continue")',
                    ):
                        c_btn = p.locator(c_sel).first
                        if c_btn.count() > 0 and c_btn.is_visible():
                            try:
                                c_btn.tap(timeout=3000)
                            except Exception:
                                c_btn.click(force=True, timeout=3000)
                            self.log('[➡️] Tapped "Continue" (one-tap login).')
                            p.wait_for_timeout(3000)
                            break
                    continue
            except Exception:
                pass

            # Stalled on /accounts/login: swipe down + re-tap Log In (manual recovery parity)
            if attempt in (1, 3, 5, 7):
                self.log('[➡️] Login sheet stalled — swiping down and re-tapping Log In…')
                try:
                    self._swipe_down(p)
                except Exception:
                    pass
                p.wait_for_timeout(800)
                try:
                    p.keyboard.press("Enter")
                except Exception:
                    pass
                self._click_ig_login_btn(p)
                p.wait_for_timeout(2000)

            # If still stuck after several rounds on login screen, refresh page
            if attempt == 7:
                self.log('[⚠️] Log in screen stalled — refreshing to trigger active Meta session…')
                try:
                    p.goto(Urls.IG_LOGIN, wait_until="domcontentloaded", timeout=30000)
                    p.wait_for_timeout(3000)
                    self._dismiss_ig_sheets(p)
                except Exception:
                    pass

        p.wait_for_timeout(2000)
        self.log('[➡️] Instagram credentials submitted.')

    def ig_direct_login(self, username: str, password: str, twofa_secret: Optional[str] = None) -> bool:
        """Log directly into Instagram web without touching Meta.
        Handles: credentials input, 2FA code generation (TOTP via pyotp),
        and dismissing the 'Save your login info?' prompt.
        """
        p = self._ig_tab()
        self.log(f'[🌐] Instagram direct login for user: {username}…')
        if not self._ig_open_login_form(p):
            self.log('[❌] Instagram: login entry blocked (no login form).')
            return False
        self._require_ig_rendered(p, "Instagram login")
        self._dismiss_ig_sheets(p)

        # 1. Fill username / email
        filled_user = False
        for sel in ('input[name="username"]', 'input[type="text"]', 'input[autocomplete="username"]', 'input[aria-label*="username" i]'):
            try:
                el = p.locator(sel).first
                if el.count() and el.is_visible():
                    self._clean_fill(p, el, username, timeout=6000)
                    filled_user = True
                    break
            except Exception:
                pass
        if not filled_user:
            self._try_fill(p, "Username", username, timeout=6000)

        # 2. Fill password
        filled_pw = False
        for sel in ('input[name="password"]', 'input[type="password"]'):
            try:
                el = p.locator(sel).first
                if el.count() and el.is_visible():
                    self._clean_fill(p, el, password, timeout=6000)
                    filled_pw = True
                    break
            except Exception:
                pass
        if not filled_pw:
            self._try_fill(p, "Password", password, timeout=6000)

        # 2b. Force-enable the submit control: mobile Bloks renders Log in as
        # div[role="button"] (no <button>), and React state can leave it dimmed.
        try:
            p.evaluate("""() => {
              document.querySelectorAll('input').forEach(el => {
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
              });
            }""")
        except Exception:
            pass

        # 3. Submit (div[role="button"] FIRST: Bloks mobile has no <button>)
        try:
            p.keyboard.press("Enter")
        except Exception:
            pass
        for btn_sel in ('div[role="button"]:has-text("Log in")', 'div[role="button"]:has-text("Log In")',
                        'button[type="submit"]', 'button:has-text("Log in")', 'button:has-text("Log In")',
                        'div[role="button"]:has-text("Logga in")',
                        'button:has-text("Logga in")'):
            try:
                btn = p.locator(btn_sel).first
                if btn.count() and btn.is_visible():
                    btn.click(force=True, timeout=3000)
                    break
            except Exception:
                pass

        # 3b. Stuck-sheet + Meta-link dialog recovery (same as ig_login):
        # the login POST may hang on spinner, land on the
        # "No Instagram account found" sheet, render a one-tap
        # "Continue as <user>" screen (restored session recognized!), or drop
        # into an unfinished join wizard — handle all three inline.
        for attempt in range(8):
            p.wait_for_timeout(2500)
            if "sessionid" in self._ig_cookie_names() or "/accounts/login" not in p.url:
                break
            try:
                _tail = self._page_tail(p, 300)
                if self._is_ig_dead_end_chooser(p):
                    raise IGDeadEnd("IG saved-account chooser detected during login (session dropped) — aborting immediately")
                # (i) One-tap "Continue as <user>" — ONLY if not the dead-end chooser
                if "Continue as" in _tail and "Use another profile" not in _tail:
                    if self._try_click(p, f"Continue as {username}", timeout=4000):
                        self.log(f'[➡️] Tapped "Continue as {username}".')
                    elif self._try_click(p, "Continue", timeout=4000):
                        self.log('[➡️] Tapped "Continue" (one-tap login).')
                    p.wait_for_timeout(3000)
                    continue
                # (ii) Unfinished join wizard (fresh account) — complete it here.
                if "What's your name?" in _tail or "Create a username" in _tail:
                    self.log('[➡️] Landed in join wizard; completing it inline.')
                    try:
                        self.ig_complete_join()
                    except Exception:
                        pass
                    continue
            except Exception:
                pass
            # Fast fail check: account rejected, wrong password, or phone wall
            if "can't find account" in _tail or p.get_by_text("Can't find account", exact=False).count() > 0:
                self.log('[❌] Instagram: "Can\'t find account" detected — quitting direct login.')
                return False
            if "password was incorrect" in _tail or "incorrect password" in _tail:
                self.log('[❌] Instagram: wrong password rejected — quitting direct login.')
                return False
            if "what's your mobile number" in _tail or p.get_by_text("What's your mobile number", exact=False).count() > 0:
                self.log('[❌] Instagram: "What\'s your mobile number?" phone wall detected — quitting direct login.')
                return False

            if (
                p.get_by_text("No Instagram account found", exact=False).count() > 0
                or p.get_by_text("No Instagram profile found", exact=False).count() > 0
                or "no instagram profile found" in _tail
                or p.get_by_text("Meta Horizon", exact=False).count() > 0
                or p.locator('div[role="dialog"]').count() > 0
            ):
                try:
                    self.ig_click_meta_card()
                except Exception:
                    pass
                break
            if attempt > 0:
                try:
                    self._swipe_down(p)
                except Exception:
                    pass
                p.wait_for_timeout(1000)
            try:
                p.keyboard.press("Enter")
                self._click_ig_login_btn(p)
            except Exception:
                pass
        p.wait_for_timeout(3000)

        # 4. Handle 2FA prompt if present
        tail = self._page_tail(p, 400).lower()
        if (
            any(w in tail for w in ("two-factor", "security code", "enter the 6-digit code", "login code", "verification code"))
            or p.locator('input[name="verificationCode"], input[placeholder*="Security Code" i]').count() > 0
        ):
            self.log('[🔐] Instagram 2FA checkpoint detected.')
            secret = twofa_secret or getattr(self, "insta_secret", None)
            if not secret:
                self.log('[⚠️] No 2FA secret available for direct login!')
                return False
            import pyotp
            totp_code = pyotp.TOTP(secret).now()
            self.log(f'[🔑] Submitting TOTP code: {totp_code}')
            code_filled = False
            for sel in (
                'input[name="verificationCode"]',
                'input[placeholder*="Security Code" i]',
                'input[aria-label*="Security Code" i]',
                'input[type="tel"]',
                'input[type="text"]',
            ):
                try:
                    inp = p.locator(sel).first
                    if inp.count() and inp.is_visible():
                        inp.fill(totp_code)
                        code_filled = True
                        break
                except Exception:
                    pass
            if code_filled:
                for btn_sel in ('button[type="submit"]', 'button:has-text("Confirm")', 'button:has-text("Next")', 'button:has-text("Continue")'):
                    try:
                        b = p.locator(btn_sel).first
                        if b.count() and b.is_visible():
                            b.click(force=True, timeout=4000)
                            break
                    except Exception:
                        pass
                p.wait_for_timeout(4000)

        # 5. Dismiss "Save your login info?"
        self._try_click(p, "Save info", role="button", timeout=3000) or self._try_click(p, "Not now", role="button", timeout=3000)
        # follow=False: this runs BEFORE the Meta card is joined, so there is no
        # feed and no suggested accounts yet. The post-join call (tg_worker /
        # core/lifecycle.py) is where the follow pass belongs.
        self.ig_dismiss_onboarding(follow=False)

        logged_in = "sessionid" in self._ig_cookie_names()
        if not logged_in:
            # Name the blocker so failures are diagnosable, not opaque.
            try:
                tail = self._page_tail(p, 300).lower()
                self.log(f'[⚠️] Direct login stuck at url={p.url} | tail={self._page_tail(p, 160)}')
                if "codeentry" in (p.url or "") or "enter the code we sent" in tail or "check your email" in tail:
                    self.log('[⚠️] Direct login hit an EMAIL-code checkpoint (temp inbox gone — unrecoverable downstream).')
                elif any(w in tail for w in ("sorry, your password was incorrect", "password was incorrect")):
                    self.log('[⚠️] Direct login rejected: incorrect password.')
            except Exception:
                pass
        self.log(f'[🌐] Direct login result: logged_in={logged_in}')
        return logged_in
