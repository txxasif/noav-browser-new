import time
import unittest

from engine.eng_mix_interact import EngineInteractMixin
from engine.eng_mix_meta import EngineMetaMixin


class _Locator:
    def __init__(self, visible=False, count=1, page=None, text=""):
        self.visible = visible
        self._count = count
        self.page = page
        self._text = text
        self.clicks = 0
        self.focused = False

    @property
    def first(self):
        return self

    def count(self):
        return self._count

    def nth(self, _i):
        return self

    def is_visible(self):
        return self.visible

    def inner_text(self):
        return self._text

    def get_attribute(self, _name):
        return None

    def click(self, **kwargs):
        self.clicks += 1
        self.visible = False
        if self.page is not None:
            self.page.consent_clicks += 1

    def focus(self, **kwargs):
        self.focused = True


class _Page:
    def __init__(self, consent=False, login=False, signup=True):
        self.consent = _Locator(visible=consent, count=1 if consent else 0, page=self)
        self.dialog = _Locator(visible=False, count=0)
        self.login = _Locator(visible=login, count=1 if login else 0, page=self, text="Log in")
        self.signup = _Locator(visible=signup, count=1 if signup else 0)
        self.waits = []
        self.consent_clicks = 0
        self.keys_pressed = []

    @property
    def keyboard(self):
        outer = self

        class _Keyboard:
            def press(self, key):
                outer.keys_pressed.append(key)

        return _Keyboard()

    def locator(self, selector):
        if selector == 'div[role="dialog"]':
            return self.dialog
        if 'Log in' in selector:
            return self.login
        if 'Sign up' in selector:
            return self.signup
        return _Locator(visible=False, count=0)

    def get_by_role(self, role, name, exact=False):
        if name in ("Log in", "Logga in"):
            return self.login
        return self.consent

    def wait_for_timeout(self, timeout):
        self.waits.append(timeout)


class MetaFunnelReadinessTests(unittest.TestCase):
    def test_ready_signup_returns_without_sleep(self):
        page = _Page()
        started = time.monotonic()
        result = EngineMetaMixin()._wait_for_meta_signup_control(page, timeout=8000)
        self.assertIs(result, page.signup)
        self.assertLess(time.monotonic() - started, 0.2)
        self.assertEqual(page.waits, [])

    def test_consent_is_dismissed_before_signup(self):
        page = _Page(consent=True)
        result = EngineMetaMixin()._wait_for_meta_signup_control(page, timeout=8000)
        self.assertIs(result, page.signup)
        self.assertEqual(page.consent_clicks, 1)
        self.assertEqual(page.waits, [250])


class _MetaEntryHelpers(EngineMetaMixin, EngineInteractMixin):
    """Entry helpers with logging captured; needs the interact mixin for the
    role-based _visible() match used by the new-UI login entry."""

    def __init__(self):
        self.logs = []

    def log(self, msg, *_a, **_k):
        self.logs.append(str(msg))


class MetaLoginEntryTests(unittest.TestCase):
    """New UI (2026-10-17): the signup modal is gone, meta.ai shows plain
    "Log in" buttons leading to the auth.meta.com chooser."""

    def test_new_ui_login_control_returned_first(self):
        page = _Page(login=True, signup=False)
        started = time.monotonic()
        result = _MetaEntryHelpers()._wait_for_meta_signup_control(page, timeout=8000)
        self.assertIs(result, page.login)
        self.assertLess(time.monotonic() - started, 0.2)
        self.assertEqual(page.waits, [])

    def test_legacy_signup_still_returned_without_login(self):
        page = _Page(login=False, signup=True)
        result = EngineMetaMixin()._wait_for_meta_signup_control(page, timeout=8000)
        self.assertIs(result, page.signup)

    def test_login_entry_click_presses_login(self):
        page = _Page(login=True, signup=False)
        m = _MetaEntryHelpers()
        self.assertTrue(m._click_meta_login_entry(page))
        self.assertEqual(page.login.clicks, 1)
        # Mouse click alone is swallowed headless (2026-10-17): Enter is the
        # dispatch that actually navigates.
        self.assertTrue(page.login.focused)
        self.assertEqual(page.keys_pressed, ["Enter"])
        self.assertTrue(any('Log in' in s for s in m.logs))

    def test_login_entry_absent_is_a_no_op(self):
        page = _Page(login=False, signup=False)
        m = _MetaEntryHelpers()
        self.assertFalse(m._click_meta_login_entry(page))
        self.assertEqual(page.login.clicks, 0)

    def test_meta_entry_falls_back_to_modal_signup(self):
        page = _Page(login=False, signup=False)
        m = _MetaEntryHelpers()
        # No login control and no dialog: both entries miss.
        self.assertFalse(m._click_meta_entry(page))


if __name__ == "__main__":
    unittest.main()
