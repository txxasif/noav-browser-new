"""engine.eng_mix_meta — meta.ai low-fraud entry funnel + GetStarted helpers.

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
    from .eng_constants import _META_AI_URL, _META_AUTH_URL  # package import
except ImportError:  # top-level `import run` (ENGINE_DIR on sys.path)
    from eng_constants import _META_AI_URL, _META_AUTH_URL  # noqa: E402

# Adaptive meta.ai funnel gate (shared across slots in this process).
# When the funnel keeps failing ("did not leave meta.ai" — IP throttled), skip
# it for a cooldown so we don't burn ~10-20s per slot on a doomed path.
_funnel_fail_streak = 0
_funnel_cooldown_until = 0.0
_FUNNEL_FAIL_LIMIT = 3
_FUNNEL_COOLDOWN_SECS = 120

class EngineMetaMixin:
    def _try_wait_combo(self, page, name, timeout=8000):
        end = time.time() + timeout / 1000.0
        while time.time() < end:
            if self._visible(page, "combobox", name) is not None:
                return True
            page.wait_for_timeout(500)
        return False

    def _prefill_getstarted_password(self, page):
        """Fill the unlabeled password field of the 'Get started on Meta AI'
        screen (DOB + password share one screen; Next stalls until filled).
        No-op on any other screen. Returns True when a password is in place.
        """
        try:
            pinp = page.locator('input[type="password"]').first
            if not pinp.is_visible():
                return False
            if self._try_fill(page, "New password", self.password, timeout=4000):
                return True
            if self._try_fill(page, "Password", self.password, timeout=4000):
                return True
            self._clean_fill(page, pinp, self.password)
            self.log('[🔑] Filled password on the Get started screen.')
            return True
        except Exception:
            return False

    def _meta_signup_control(self, page):
        """Return the visible meta.ai ENTRY control (a real button / link / role).

        New UI first (verified live via MCP 2026-10-17, clean session): the
        "Sign up" modal is gone — meta.ai shows plain "Log in" buttons that
        navigate to the auth.meta.com "Log in or create an account" chooser.
        The legacy "Sign up" modal selectors stay as fallback (gated/EU
        variants may still render it).

        Do NOT include a bare ``div:has-text(...)`` alternative. A dialog is
        itself a ``<div>`` whose text contains the label, and Playwright
        resolves a comma selector's ``.first`` in DOM order — so the match
        was the DIALOG CONTAINER (an ancestor), not the button. The funnel
        then "clicked" the container (a no-op), waited ~7s for an auth step
        that never came, returned False, and only the fallback in
        ``meta_signup`` finally clicked the real button. Verified live via
        MCP on meta.ai (2026-09-27): the dialog holds a real
        ``<button>Sign up</button>`` (77x36) plus a header button (72x32).
        """
        # New UI entry first, role-based: CSS :text-is("Log in") matches
        # nothing on the live page (verified headless 2026-10-17) while the
        # a11y tree used by get_by_role finds the buttons. _visible returns
        # the first *visible* match and already excludes Facebook/Instagram.
        entry_btn = self._find_login_entry(page)
        if entry_btn is not None:
            return entry_btn
        control_selector = (
            # Legacy modal entry: Swedish EU "Registrera dig" (verified live
            # 2026-10-16, Stockholm); the old English-only set matched nothing
            # there and silently fell back to direct auth entry.
            'button:text-is("Registrera dig"), '
            '[role="button"]:text-is("Registrera dig"), '
            'a:text-is("Registrera dig"), '
            'button:text-is("Sign up"), '
            '[role="button"]:text-is("Sign up"), '
            'a:text-is("Sign up"), '
            'button:has-text("Registrera dig"):not(:has-text("Instagram")):not(:has-text("Facebook")), '
            '[role="button"]:has-text("Registrera dig"):not(:has-text("Instagram")):not(:has-text("Facebook")), '
            'a:has-text("Registrera dig"):not(:has-text("Instagram")):not(:has-text("Facebook")), '
            'button:has-text("Sign up"):not(:has-text("Instagram")):not(:has-text("Facebook")), '
            '[role="button"]:has-text("Sign up"):not(:has-text("Instagram")):not(:has-text("Facebook")), '
            'a:has-text("Sign up"):not(:has-text("Instagram")):not(:has-text("Facebook"))'
        )
        try:
            dialog = page.locator('div[role="dialog"]').first
            if dialog.count() > 0 and dialog.is_visible():
                sign_btn = dialog.locator(control_selector).first
                if sign_btn.count() > 0 and sign_btn.is_visible():
                    return sign_btn
        except Exception:
            pass
        try:
            sign_btn = page.locator(control_selector).first
            if sign_btn.count() > 0 and sign_btn.is_visible():
                return sign_btn
        except Exception:
            pass
        return None

    _BLOCKING_DIALOG_JS = """() => {
        for (const d of document.querySelectorAll('[role="dialog"]')) {
            const r = d.getBoundingClientRect();
            if (!r.width || !r.height) continue;
            const t = (d.innerText || '').slice(0, 600).toLowerCase();
            // NAMED GATES FIRST (checked before the generic cookie heuristic):
            // the live EU welcome dialog itself says "Vi använder cookies …" and
            // "Meta", so a generic cookies&&meta match would misclassify it and
            // never press Fortsätt (verified 2026-10-16, Stockholm IP).
            // NEVER match if this is the registration form (Get started, birthday, mobile/email)
            if (t.indexOf('get started on meta') >= 0 || t.indexOf('birthday') >= 0 || t.indexOf('why do i need to provide') >= 0 || t.indexOf("what's your mobile number") >= 0) {
                continue;
            }
            if (t.indexOf('welcome to meta ai') >= 0 ||
                t.indexOf('välkommen till meta ai') >= 0 ||
                t.indexOf('willkommen bei meta ai') >= 0 ||
                t.indexOf('bienvenue dans meta ai') >= 0 ||
                t.indexOf('bienvenue sur meta ai') >= 0 ||
                t.indexOf('te damos la bienvenida a meta ai') >= 0 ||
                t.indexOf('benvenuto su meta ai') >= 0) return 'welcome';
            if (t.indexOf('save your login info') >= 0 || t.indexOf('save login info') >= 0 ||
                t.indexOf("we'll save the login info") >= 0 ||
                t.indexOf('spara inloggningsuppgifter') >= 0) return 'save_login';
            if (t.indexOf('allow the use of cookies from') >= 0 ||
                t.indexOf('tillåt användning av cookies') >= 0 ||
                t.indexOf('tillåta användning av cookies') >= 0 ||
                t.indexOf('cookies von meta') >= 0 ||
                t.indexOf('utilisation de cookies par meta') >= 0 ||
                t.indexOf('uso de cookies de meta') >= 0 ||
                (t.indexOf('cookies') >= 0 && (t.indexOf('meta') >= 0 || t.indexOf('tillåt') >= 0 || t.indexOf('erlauben') >= 0 || t.indexOf('autoriser') >= 0))) return 'cookie';
        }
        return '';
    }"""
    _COOKIE_BUTTONS = (
        "Decline optional cookies", "Neka valfria cookies", "Only allow essential cookies",
        "Allow essential and optional cookies", "Allow all cookies", "Allow",
        # Localized EU variants (Swedish, German, French, Spanish, Italian)
        # "Neka valfria cookies" is the REAL Swedish decline on the live EU modal
        # (2026-10-16); "Tillåt alla cookies" the real allow.
        "Avvisa valfria cookies", "Tillåt endast nödvändiga cookies", "Tillåt alla cookies",
        "Optionale Cookies ablehnen", "Nur essenzielle Cookies erlauben", "Alle Cookies erlauben",
        "Refuser les cookies optionnels", "Autoriser tous les cookies",
        "Rechazar cookies opcionales", "Permitir todas las cookies",
        "Rifiuta cookie facoltativi", "Consenti tutti i cookie",
    )

    def _dismiss_blocking_dialogs(self, page, rounds=4) -> int:
        """Clear whatever consent modal covers the signup form, however many stack up.

        EU sessions (e.g. Sweden) can show "Allow the use of cookies from Meta on this browser?"
        on auth.meta.com and, behind or after it, a second cookie modal and/or the "Welcome to Meta AI"
        gate. One cheap evaluate per call; with nothing to clear it returns 0 immediately, so the
        non-EU flow pays ~1 ms. Returns how many modals were dismissed."""
        cleared = 0
        for _ in range(max(1, rounds)):
            try:
                kind = page.evaluate(self._BLOCKING_DIALOG_JS)
            except Exception:
                return cleared
            if not kind:
                return cleared
            if kind == "welcome":
                if not self._dismiss_meta_welcome_gate(page):
                    return cleared
                cleared += 1
                continue
            if kind == "save_login":
                clicked = False
                dlg = page.locator('[role="dialog"]')
                for nm in ("Save", "Not now", "Spara", "Inte nu"):
                    for scope in (dlg, page):
                        try:
                            btn = scope.get_by_role("button", name=nm, exact=True).first
                            if btn.count() and btn.is_visible():
                                btn.click(timeout=4000)
                                clicked = True
                                break
                        except Exception:
                            continue
                    if clicked:
                        break
                if not clicked:
                    try:
                        clicked = bool(page.evaluate("""() => {
                            const targets = ['save', 'not now', 'spara', 'inte nu'];
                            for (const b of document.querySelectorAll('button, div[role="button"], span')) {
                                const t = (b.innerText || '').trim().toLowerCase();
                                if (targets.includes(t)) {
                                    b.click(); return true;
                                }
                            }
                            const x = document.querySelector('[aria-label="Close"], [aria-label="close"]');
                            if (x) { x.click(); return true; }
                            return false;
                        }"""))
                    except Exception:
                        pass
                if not clicked:
                    return cleared
                cleared += 1
                self.log('[💾] "Save your login info?" dialog dismissed.')
                for _w in range(8):
                    page.wait_for_timeout(350)
                    try:
                        if page.evaluate(self._BLOCKING_DIALOG_JS) != "save_login":
                            break
                    except Exception:
                        return cleared
                continue
            clicked = False
            dlg = page.locator('[role="dialog"]')
            for nm in self._COOKIE_BUTTONS:
                for scope in (dlg, page):
                    try:
                        btn = scope.get_by_role("button", name=nm, exact=True).first
                        if btn.count() and btn.is_visible():
                            btn.click(timeout=4000)
                            clicked = True
                            break
                        _ex = scope.get_by_role("button", name=nm, exact=False).first
                        if _ex.count() and _ex.is_visible():
                            _ex.click(timeout=4000)
                            clicked = True
                            break
                    except Exception:
                        continue
                if clicked:
                    break
            if not clicked:
                return cleared
            cleared += 1
            self.log('[🍪] Cookie modal dismissed.')
            for _w in range(8):                       # wait (<=3s) for it to go away or a 2nd one to stack
                page.wait_for_timeout(350)
                try:
                    if page.evaluate(self._BLOCKING_DIALOG_JS) != "cookie":
                        break
                except Exception:
                    return cleared
        return cleared

    def _click_modal_signup(self, page) -> bool:
        """Press "Sign up" in the meta.ai "Sign in to get started" modal (never the Instagram/Facebook
        variants). True when it was pressed."""
        try:
            dialog = page.locator('div[role="dialog"]').first
            if dialog.count() == 0 or not dialog.is_visible():
                return False
            # has-text, not text-is: the live button wraps its label in child nodes, so text-is matches
            # nothing (verified 2026-10-12). Instagram/Facebook variants are excluded.
            # Swedish EU button label is "Registrera dig" (verified 2026-10-16).
            btn = dialog.locator(
                'button:has-text("Sign up"):not(:has-text("Instagram")):not(:has-text("Facebook")), '
                '[role="button"]:has-text("Sign up"):not(:has-text("Instagram")):not(:has-text("Facebook")), '
                'button:has-text("Registrera dig"):not(:has-text("Instagram")):not(:has-text("Facebook")), '
                '[role="button"]:has-text("Registrera dig"):not(:has-text("Instagram")):not(:has-text("Facebook"))'
            ).first
            if btn.count() == 0 or not btn.is_visible():
                return False
            try:
                btn.tap(timeout=3000)
            except Exception:
                btn.click(force=True, timeout=3000)
            self.log('[✔] Pressed modal "Sign up" again after the consent gate.')
            return True
        except Exception:
            return False

    def _find_login_entry(self, page, names=("Log in", "Logga in")):
        """Visible meta.ai "Log in" control. The mobile layout (Android UA,
        app-install banner above the header) can render it as a link or a
        plain element instead of role=button, so try button, link, then exact
        visible text. Never matches Facebook/Instagram variants."""
        for name in names:
            for role in ("button", "link"):
                for exact in (True, False):
                    try:
                        el = self._visible(page, role, name, exact=exact)
                    except Exception:
                        el = None
                    if el is not None:
                        return el
            try:
                loc = page.get_by_text(name, exact=True)
                for i in range(min(loc.count(), 6)):
                    el = loc.nth(i)
                    if el.is_visible():
                        return el
            except Exception:
                pass
        return None

    def _click_meta_login_entry(self, page) -> bool:
        """Press "Log in" on the meta.ai landing page (new UI, no signup modal).

        Verified live via MCP 2026-10-17 (clean session): meta.ai renders
        plain "Log in" buttons (Swedish EU: "Logga in"); clicking navigates to
        the auth.meta.com "Log in or create an account" chooser with the
        waterfall params (a bare auth.meta.com goto renders a different
        variant, so the click-through matters). Never follows
        Instagram/Facebook hrefs. True when it was pressed.

        Role-based match: CSS :text-is("Log in") matches nothing on the live
        page (verified headless 2026-10-17) while get_by_role finds the
        buttons — same a11y tree the MCP snapshot uses.
        """
        try:
            for name in ("Log in", "Logga in"):
                btn = self._find_login_entry(page, (name,))
                if btn is None:
                    continue
                try:
                    href = btn.get_attribute("href")
                    if href and href.startswith("http"):
                        if self._is_ig_or_fb_url(href):
                            self.log('[⚠️] "Log in" link points to Instagram/Facebook — skipping (want Meta signup).')
                            continue
                        page.goto(href)
                        return True
                except Exception:
                    pass
                # Dispatch order matters (verified live 2026-10-17):
                # mouse clicks can be swallowed without navigating (trusted
                # click returns ok, SPA stays put), while keyboard Enter on
                # the focused button navigates with full waterfall params.
                # Settle first: Enter in the same tick as page load/click
                # races React and is lost. Each path is verified by URL
                # before trying the next; step-2 judges the final outcome.
                try:
                    page.wait_for_timeout(1500)
                except Exception:
                    pass
                try:
                    btn.focus(timeout=2000)
                    page.keyboard.press("Enter")
                except Exception:
                    pass
                for _ in range(6):
                    try:
                        page.wait_for_timeout(500)
                    except Exception:
                        break
                    try:
                        if "meta.ai" not in (page.url or ""):
                            self.log('[✔] Pressed "Log in" on meta.ai (keyboard); awaiting auth step…')
                            return True
                    except Exception:
                        break
                try:
                    btn.tap(timeout=3000)
                except Exception:
                    try:
                        btn.click(force=True, timeout=3000)
                    except Exception:
                        try:
                            self._human_click(page, btn, 3000)
                        except Exception:
                            pass
                for _ in range(6):
                    try:
                        page.wait_for_timeout(500)
                    except Exception:
                        break
                    try:
                        if "meta.ai" not in (page.url or ""):
                            self.log('[✔] Pressed "Log in" on meta.ai (mouse); awaiting auth step…')
                            return True
                    except Exception:
                        break
                self.log('[✔] Pressed "Log in" on meta.ai; awaiting auth step…')
                return True
        except Exception:
            pass
        return False

    def _click_meta_entry(self, page) -> bool:
        """Press whichever meta.ai entry control is showing: new "Log in"
        first, legacy "Sign up" modal as fallback."""
        try:
            if self._click_meta_login_entry(page):
                return True
        except Exception:
            pass
        try:
            return bool(self._click_modal_signup(page))
        except Exception:
            return False

    @staticmethod
    def _close_stray_privacy_tabs(page):
        """The EU gate's focused "AI at Meta" link can open facebook.com/privacy/... in a new tab on
        Continue. Close only such privacy tabs (never the signup page or any other tab)."""
        try:
            for other in list(page.context.pages):
                if other is page:
                    continue
                u = (other.url or "").lower()
                if "facebook.com/privacy" in u or "facebook.com/legal" in u:
                    other.close()
        except Exception:
            pass

    def _dismiss_meta_welcome_gate(self, page):
        """Click through the "Welcome to Meta AI" -> Continue gate.

        Desktop meta.ai renders it on load; EU sessions (also mobile) get it ~2s AFTER "Sign up",
        stacked on the sign-in dialog. Scoped to that dialog's text so a "Continue" anywhere else
        is never touched. After the click the gate stays in the DOM for a moment with Continue
        disabled: wait for it to close instead of clicking again (re-clicks fell through to the
        runner's 25s fallback timeouts and hung the funnel for minutes, 2026-10-12).
        Returns True when the gate was dismissed (gone from the page)."""
        try:
            gate = page.locator('div[role="dialog"]:has-text("Welcome to Meta AI")').first
            if gate.count() == 0 or not gate.is_visible():
                for welc in ("Välkommen till Meta AI", "Willkommen bei Meta AI", "Bienvenue dans Meta AI", "Bienvenue sur Meta AI", "Te damos la bienvenida a Meta AI", "Benvenuto su Meta AI"):
                    g = page.locator(f'div[role="dialog"]:has-text("{welc}")').first
                    if g.count() > 0 and g.is_visible():
                        gate = g
                        break
                else:
                    return False
            btn = None
            for nm in ("Continue", "Fortsätt", "Weiter", "Continuer", "Continuar", "Continua"):
                b = gate.get_by_role("button", name=nm).first
                if b.count() > 0 and b.is_visible():
                    btn = b
                    break
            if not btn:
                return False
            if btn.is_enabled():
                try:
                    btn.click(timeout=2500)
                except Exception:
                    btn.click(force=True, timeout=1500)
            for _ in range(20):                      # <= ~5s for the gate to close
                page.wait_for_timeout(250)
                try:
                    if gate.count() == 0 or not gate.is_visible():
                        break
                except Exception:
                    break
            else:
                return False
            self._close_stray_privacy_tabs(page)
            return True
        except Exception:
            pass
        return False

    def _wait_for_meta_signup_control(self, page, timeout=8000):
        """Wait for consent/signup UI instead of sleeping a fixed 3 seconds."""
        try:
            timeout_ms = int(os.environ.get("META_SIGNUP_READY_TIMEOUT_MS", timeout))
        except (TypeError, ValueError):
            timeout_ms = int(timeout)
        timeout_ms = max(2000, min(timeout_ms, 15000))
        deadline = time.monotonic() + timeout_ms / 1000.0
        consent_names = (
            "Decline optional cookies", "Only allow essential cookies", "Neka valfria cookies",
            "Allow all cookies", "Allow essential and optional cookies", "Allow",
            # Localized EU variants — "Neka valfria cookies" is the real Swedish
            # decline (live EU modal 2026-10-16); "Tillåt alla cookies" the real allow.
            "Tillåt alla cookies", "Tillåt endast nödvändiga cookies", "Avvisa valfria cookies",
            "Alle Cookies erlauben", "Autoriser tous les cookies",
            "Permitir todas las cookies", "Consenti tutti i cookie",
        )
        while time.monotonic() < deadline:
            # Consent can cover the page and prevent the signup button from
            # becoming actionable. Handle it as soon as it appears, then resume
            # the same readiness wait.
            consent_clicked = False
            for btn_text in consent_names:
                try:
                    btn = page.get_by_role("button", name=btn_text).first
                    if btn.count() > 0 and btn.is_visible():
                        btn.click(timeout=1500)
                        consent_clicked = True
                        break
                except Exception:
                    pass
            if consent_clicked:
                page.wait_for_timeout(250)
                continue
            # Desktop "Welcome to Meta AI" gate covers the same UI — dismiss
            # it here too so the wait below can't stall on it.
            if self._dismiss_meta_welcome_gate(page):
                continue
            control = self._meta_signup_control(page)
            if control is not None:
                return control
            # Short adaptive poll while React hydrates; unlike the old fixed
            # sleep this returns immediately when the control is ready.
            page.wait_for_timeout(200)
        return None

    def meta_ai_signup_funnel(self, page):
        """Always enter via meta.ai (low-fraud consumer funnel)."""
        return self._meta_ai_signup_funnel_inner(page)

    def _meta_ai_signup_funnel_inner(self, page):
        """PC low-fraud entry: meta.ai -> Log in -> Use mobile number or email address.

        New UI (verified live via MCP 2026-10-17): the "Sign up" modal is
        gone — meta.ai shows plain "Log in" buttons leading to the
        auth.meta.com chooser. The legacy "Sign up" modal stays as fallback.

        Returns True when the email step is reached (caller skips the legacy
        "Use mobile number or email" click block), False to use the legacy
        ``auth.meta.com`` path unchanged. Never raises.
        """
        try:
            self.log('[🌐] Trying meta.ai entry funnel (low-fraud path)…')
            page.goto(_META_AI_URL, wait_until="domcontentloaded", timeout=60000)

            # Desktop renders a "Welcome to Meta AI" → Continue gate over the
            # signup UI (mobile skips it). Clear it before anything else.
            self._dismiss_meta_welcome_gate(page)

            # Wait for the hydrated signup UI (and consent dialog, if shown)
            # instead of unconditionally sleeping before every attempt.
            if self._wait_for_meta_signup_control(page) is None:
                self.log('[⏳] Signup control was not visible during the adaptive wait; using bounded fallback retries.')

            # 1. Enter via "Log in" (new UI — the signup modal is gone), with
            # the legacy "Sign up" modal as fallback.
            signed = False
            for _ in range(4):
                # The welcome gate can render late; never let it cover the
                # entry control during the retry loop.
                self._dismiss_meta_welcome_gate(page)
                # New UI first: plain "Log in" buttons -> auth.meta.com chooser.
                try:
                    if self._click_meta_login_entry(page):
                        signed = True
                        break
                except Exception:
                    pass
                # Check for explicit dialog modal first (highest priority)
                try:
                    dialog = page.locator('div[role="dialog"]').first
                    if dialog.count() > 0 and dialog.is_visible():
                        # NEVER match "Sign up with Instagram/Facebook": those
                        # are different products and navigating to them is the
                        # "Sign up bounces to instagram.com" bug. Also NO bare
                        # `div:has-text("Sign up")`: the dialog is itself a div
                        # containing the text, and DOM-order `.first` returns the
                        # container (a no-op click) instead of the button.
                        sign_btn = dialog.locator(
                            'button:text-is("Sign up"), '
                            '[role="button"]:text-is("Sign up"), '
                            'a:text-is("Sign up"), '
                            'button:has-text("Sign up"):not(:has-text("Instagram")):not(:has-text("Facebook")), '
                            '[role="button"]:has-text("Sign up"):not(:has-text("Instagram")):not(:has-text("Facebook")), '
                            'a:has-text("Sign up"):not(:has-text("Instagram")):not(:has-text("Facebook"))'
                        ).first
                        if sign_btn.count() > 0 and sign_btn.is_visible():
                            try:
                                href = sign_btn.get_attribute("href")
                                if href and href.startswith("http"):
                                    if self._is_ig_or_fb_url(href):
                                        self.log('[⚠️] "Sign up" link points to Instagram/Facebook — skipping (want Meta signup).')
                                    else:
                                        page.goto(href)
                                        signed = True
                                        break
                            except Exception:
                                pass
                            try:
                                sign_btn.tap(timeout=3000)
                                signed = True
                                break
                            except Exception:
                                try:
                                    sign_btn.click(force=True, timeout=3000)
                                    signed = True
                                    break
                                except Exception:
                                    self._human_click(page, sign_btn, 3000)
                                    signed = True
                                    break
                except Exception:
                    pass

                # Fallback to accessible role or text across the page
                for name in ("Sign up", "Sign Up"):
                    try:
                        if self._try_click(page, name, timeout=3000):
                            signed = True
                            break
                    except Exception:
                        pass
                if signed:
                    break

                try:
                    hit = page.evaluate("""() => {
                        const all = document.querySelectorAll('a, button, div[role="button"], span, div');
                        for (const el of all) {
                            const t = (el.innerText || '').trim().toLowerCase();
                            const r = el.getBoundingClientRect();
                            if ((t === 'sign up' || t === 'sign in to get started' || t === 'registrera dig' || t === 'logga in f\\u00f6r att komma ig\\u00e5ng') && r.width > 0 && r.height > 0) {
                                if (t === 'sign up' || t === 'registrera dig') {
                                    const h = el.getAttribute('href') || (el.querySelector('a') ? el.querySelector('a').getAttribute('href') : null);
                                    if (h && h.startsWith('http')) {
                                        if (/instagram\\.com|facebook\\.com|fb\\.com/i.test(h)) { return false; }
                                        window.location.href = h; return true;
                                    }
                                    el.click(); return true;
                                }
                            }
                        }
                        return false;
                    }""")
                    if hit:
                        signed = True
                        break
                except Exception:
                    pass
                page.wait_for_timeout(1500)

            if not signed:
                self.log('[⚠️] Could not locate a meta.ai entry ("Log in" / "Sign up"); falling back to direct auth entry.')
                return False

            self.log('[✅] Entered via meta.ai; awaiting auth step…')
            reached_step = False
            _resign = 0
            # The meta.ai entry is a <button> with no href: it can open the
            # auth step IN PLACE (no URL change). Waiting the full 12s for a
            # redirect then re-loading meta.ai wasted ~18s EVERY run. Poll every
            # 600ms and accept either a real redirect OR the same-page method
            # chooser / email field as success.
            for _ in range(24):          # exits at the redirect; EU needs the extra room (gate ~2s, re-press, redirect)
                page.wait_for_timeout(600)
                # EU (e.g. Sweden): the "Welcome to Meta AI" gate opens AFTER "Sign up" and blocks the
                # redirect until Continue is pressed (non-EU never shows it: one cheap locator count).
                if self._dismiss_blocking_dialogs(page):
                    # The gate's Continue drops back to the meta.ai entry: press
                    # it again (capped, so a stuck page cannot loop here).
                    if _resign < 2 and "meta.ai" in (page.url or "") and self._click_meta_entry(page):
                        _resign += 1
                    continue
                cur = page.url or ""
                if "meta.ai" not in cur:
                    # Meta sometimes bounces the signup to Instagram (aymh
                    # redirect-cycle / IP gating). That is NOT the Meta auth
                    # step — bounce back and let the caller retry instead of
                    # walking the run into an Instagram session.
                    if self._is_ig_bounce_url(cur):
                        self.log('[⚠️] Sign-up redirected to Instagram — returning to the Meta entry.')
                        try:
                            page.goto(_META_AI_URL, wait_until="domcontentloaded", timeout=60000)
                            page.wait_for_timeout(2500)
                        except Exception:
                            pass
                        return False
                    if "auth.meta.com" in cur or "facebook.com" in cur:
                        reached_step = True
                        break
                try:
                    if (page.get_by_text("Use mobile number or email", exact=False).first.is_visible()
                            or page.get_by_text("Continue with email", exact=False).first.is_visible()
                            or page.get_by_text("Använd mobilnummer eller e-post", exact=False).first.is_visible()
                            or page.get_by_text("Fortsätt med e-post", exact=False).first.is_visible()
                            or page.locator('input[type="email"], input[name*="email" i], input[inputmode="email" i]').first.is_visible()):
                        reached_step = True
                        break
                except Exception:
                    pass
            if not reached_step:
                # The click-through can be swallowed without navigating
                # (verified headless 2026-10-17: trusted click returns ok but
                # the SPA stays on meta.ai, a 403 API hints at bot-gating).
                # A direct auth.meta.com goto now renders the SAME chooser
                # (verified 2026-10-17: bare goto mints ?rcs= and shows "Log
                # in or create an account" + "Use mobile number or email"),
                # so continue through it — steps 3-4 below drive the chooser.
                try:
                    page.goto(_META_AUTH_URL, wait_until="domcontentloaded", timeout=60000)
                    page.wait_for_timeout(2500)
                    cur = page.url or ""
                    if self._is_ig_bounce_url(cur):
                        self.log('[⚠️] Direct auth entry bounced to Instagram — aborting Meta entry.')
                        return False
                    if "auth.meta.com" in cur or "facebook.com" in cur:
                        self.log('[🌐] Click-through stalled; continued via direct auth.meta.com entry.')
                        reached_step = True
                except Exception:
                    pass
            if not reached_step:
                self.log('[⚠️] meta.ai entry did not reach auth (throttled); falling back to direct auth entry.')
                return False

            # 3. Handle method selection on auth.meta.com redirect ("Use mobile number or email address" /
            #    "Continue with email"; Swedish EU: "Använd mobilnummer eller e-postadress", verified 2026-10-16)
            method_clicked = False
            for _ in range(6):
                # Check if remembered profile chooser appeared ("Use another profile" / "Use another account")
                for prof_sel in [
                    'button:has-text("Use another profile")',
                    'div[role="button"]:has-text("Use another profile")',
                    'button:has-text("Use another account")',
                    'div[role="button"]:has-text("Use another account")',
                    'button:has-text("Log into another account")',
                    'div[role="button"]:has-text("Log into another account")',
                ]:
                    try:
                        prof_el = page.locator(prof_sel).first
                        if prof_el.count() and prof_el.is_visible():
                            self.log('[🔄] Profile chooser detected on redirect — clicking "Use another profile"…')
                            self._human_click(page, prof_el, 3000)
                            page.wait_for_timeout(2000)
                            break
                    except Exception:
                        pass

                for sel in [
                    'div[role="button"]:has-text("Use mobile number or email")',
                    'button:has-text("Use mobile number or email")',
                    'div:has-text("Use mobile number or email address")',
                    'div[role="button"]:has-text("Use email")',
                    'button:has-text("Use email")',
                    'button:has-text("Continue with email")',
                    'div[role="button"]:has-text("Continue with email")',
                    # Swedish EU (auth.meta.com chooser, verified 2026-10-16)
                    'div[role="button"]:has-text("Använd mobilnummer eller e-post")',
                    'button:has-text("Använd mobilnummer eller e-post")',
                    'div:has-text("Använd mobilnummer eller e-postadress")',
                    'button:has-text("Använd e-post")',
                ]:
                    try:
                        el = page.locator(sel).first
                        if el.is_visible():
                            self._human_click(page, el, 3000)
                            method_clicked = True
                            break
                    except Exception:
                        pass
                if method_clicked:
                    break

                for name in (
                    "Use mobile number or email address", "Use mobile number or email",
                    "Continue with email", "Use email",
                    "Använd mobilnummer eller e-postadress", "Använd mobilnummer eller e-post",
                ):
                    try:
                        if self._try_click(page, name, timeout=2500):
                            method_clicked = True
                            break
                    except Exception:
                        pass
                if method_clicked:
                    break
                page.wait_for_timeout(1000)

            page.wait_for_timeout(2000)

            # 4. Probe for the email input field (email-specific ONLY — the
            # meta.ai chat composer is a generic input and false-positived here).
            # The live field was renamed to type=text autocomplete=username
            # inputmode=email (verified 2026-09-28), so the strict set below
            # only matches via its inputmode alternative. The fallback accepts
            # the renamed shape, but ONLY while the email-step heading is
            # showing — otherwise a login page's username field would
            # false-positive here.
            for _ in range(6):
                self._dismiss_blocking_dialogs(page)
                # Never accept an Instagram page as the Meta email step.
                if self._is_ig_bounce_url(page.url):
                    self.log('[⚠️] Meta funnel landed on Instagram — aborting Meta entry.')
                    return False
                try:
                    probe = page.locator(
                        'input[type="email"], input[name*="email" i], input[name*="contact" i], '
                        'input[autocomplete="email"], input[inputmode="email"]'
                    ).first
                    if probe.is_visible():
                        self.log('[✅] meta.ai funnel reached the email step.')
                        return True
                except Exception:
                    pass
                try:
                    head = page.get_by_role(
                        "heading", name=re.compile(r"mobile number or email|mobilnummer eller", re.IGNORECASE)
                    ).first
                    if head.count() > 0 and head.is_visible():
                        fb = page.locator('input[autocomplete="username"]').first
                        if fb.count() > 0 and fb.is_visible():
                            self.log('[✅] meta.ai funnel reached the email step (renamed input).')
                            return True
                        tb = page.get_by_role(
                            "textbox", name=re.compile(r"mobile number or email|mobilnummer|e-post", re.IGNORECASE)
                        ).first
                        if tb.count() > 0 and tb.is_visible():
                            self.log('[✅] meta.ai funnel reached the email step (textbox role).')
                            return True
                except Exception:
                    pass
                page.wait_for_timeout(1000)

            self.log('[⚠️] meta.ai funnel did not expose email field within expected timeout.')
            return False
        except Exception as exc:
            self.log(f'[⚠️] meta.ai funnel failed: {exc}')
            return False

