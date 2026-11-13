from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from typing import Optional

from ai_config import TG_DEFAULT_TASK, Urls, get_random_selfie  # noqa: E402


def _fast_mode_enabled() -> bool:
    """Nova speed parity: instant clicks/fills, no human mouse/typing delays.

    Enabled by default (INSTA_FAST_MODE=1). Set INSTA_FAST_MODE=0 to restore
    the human-like mouse moves + per-char typing in the bundled engine.
    reCAPTCHA clicks intentionally stay human-like via _human_click_recaptcha.
    """
    return os.environ.get("INSTA_FAST_MODE", "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


class MetaBaseMixin:
    def __init__(
        self,
        worker,
        twofa: bool = False,
        new_password: Optional[str] = None,
        new_username: Optional[str] = None,
        telegram: bool = False,
        tg_task: str = TG_DEFAULT_TASK,
        tg_id: Optional[str] = None,
        tg_profile_dir: Optional[str] = None,
        captcha_mode: str = "extension",
        mail_provider: str = "mailtd",
        target: str = "telegram",
    ):
        super().__init__(worker)
        self.target = target              # pipeline target: "telegram" or "nitro"
        self.twofa = twofa
        self.new_password = new_password
        self.new_username = new_username
        self.telegram = telegram          # submit to Taskly bot
        self.tg_task = tg_task
        self.tg_id = tg_id                # leased Telegram account id
        self.tg_profile_dir = tg_profile_dir
        # ordered: Visual AI first (audio on fallback). The choice only
        # sets attempt ORDER — both solvers stay loaded (see _launch).
        self.captcha_mode = (captcha_mode or "extension").lower()
        if self.captcha_mode not in Urls.CAPTCHA_MODES:
            self.captcha_mode = "extension"
        # Mailbox provider: yamin, mailtd, mailfish or mailcf
        norm_mail = str(mail_provider or Urls.MAIL_PROVIDER_DEFAULT).lower()
        if norm_mail in ("yamin", "yaminbd", "email_yamin", "epicz", "liseller"):
            self.mail_provider = "yamin"
        elif norm_mail in ("mailcf", "cloudflare", "cf"):
            self.mail_provider = "mailcf"
        elif norm_mail in ("mailfish", "tempmail_fish", "fish"):
            self.mail_provider = "mailfish"
        elif norm_mail in ("grabmail", "grabmail_io", "grab"):
            self.mail_provider = "grabmail"
        elif norm_mail in ("priyo", "priyo_email", "priyo.email"):
            self.mail_provider = "priyo"
        elif norm_mail in ("tmailor", "tmailor_com"):
            self.mail_provider = "tmailor"
        # elif norm_mail in ("guerrilla", "guerrillamail", "gm"):
        #     self.mail_provider = "guerrilla"
        else:
            self.mail_provider = "mailtd"
        # The provider chosen in the dashboard: every account starts here; a failed inbox falls back to the
        # next provider for THAT account only (core/mailbox.py open_mail).
        self._mail_primary = self.mail_provider
        self.insta_secret = None          # 2FA base32 secret (space-stripped)
        self.device_model = None          # pinned phone model (Nova parity; set from record before resume)
        self.device_ua = None             # pinned full UA string
        self.ig_username = None           # confirmed Instagram username
        self.tg = None                    # TelegramTasklyBot
        self.tg_creds = {}                # bot-provided first_name/login/password
        self.tg_code = None               # bot-provided one-time code
        self.tg_submitted = False
        self.last_record_id = None        # id of the record this run saved
        self.meta_name = getattr(self, "name", None)  # preserved Meta account name across task renames

    def _launch(self):
        """Configure anti-detect captcha environment before launching Playwright browser context.

        ordered: the Visual AI extension is bundled when present AND the
        browser is headed — headless shell silently ignores --load-extension,
        so Background mode runs Audio STT first (Visual on Visible fallback).
        The dashboard captcha choice only sets the attempt ORDER.
        """
        from ai_config import CAPTCHA_EXT_DIR
        is_headless = bool(getattr(getattr(self, "w", None), "is_headless", False))
        # Headless now uses Chrome's NEW headless (channel="chromium", see
        # eng_mix_launch.py) which DOES support unpacked extensions, so the
        # Visual AI extension loads headless too — unless INSTA_HEADLESS_EXTENSION=0.
        # Previously this set INSTA_NO_EXTENSION=1 whenever headless, which
        # silently defeated the channel="chromium" load.
        headless_ext_ok = (not is_headless) or os.environ.get("INSTA_HEADLESS_EXTENSION", "1") != "0"
        if os.path.isdir(CAPTCHA_EXT_DIR) and headless_ext_ok:
            os.environ.pop("INSTA_NO_EXTENSION", None)
            os.environ["RECAPTCHA_EXT_DIR"] = CAPTCHA_EXT_DIR
        else:
            os.environ["INSTA_NO_EXTENSION"] = "1"
            os.environ.pop("RECAPTCHA_EXT_DIR", None)
        if is_headless:
            self.log('[🧩] Captcha solver: Background mode — Visual AI extension via new-headless (channel=chromium)')
        else:
            self.log('[🧩] Captcha solver: Visual AI (JA YOLOv5 ONNX)')
        super()._launch()
        self.selfie_path = get_random_selfie()
        # Only the Meta creation leg uploads a selfie. Pool drains (existing IG accounts)
        # never reach that checkpoint, so don't log an assignment they will never use.
        if os.path.exists(self.selfie_path) and not str(getattr(self, "current_mode", "")).startswith(
                ("pool", "paygo_pool", "fastpay_pool")):
            self.log(f'[🖼️] Verification selfie assigned: {os.path.basename(self.selfie_path)}')

    # ------------------------------------------------------------------ #
    # Nova speed parity — instant clicks/fills, no human delays.
    # Mirrors Nova-Browser-Linux/core/metaInstaWorker.py:563-575. Every
    # _try_click/_try_fill/_advance call routes through these, so this
    # covers the whole Meta wizard. reCAPTCHA keeps its own human-like
    # _human_click_recaptcha path (fraud-sensitive), untouched here.
    # ------------------------------------------------------------------ #
    def _pause(self, page, lo=0.4, hi=1.4):  # noqa: ARG002
        if _fast_mode_enabled():
            return
        return super()._pause(page, lo, hi)

    def _human_click(self, page, locator, timeout=25000):  # noqa: ARG002
        if _fast_mode_enabled():
            try:
                locator.click(timeout=timeout)
                return
            except Exception:
                pass
        return super()._human_click(page, locator, timeout)

    def _clean_fill(self, page, locator, text, timeout=25000):  # noqa: ARG002
        if _fast_mode_enabled():
            try:
                locator.fill(text, timeout=timeout)
            except Exception:
                try:
                    locator.fill(text, timeout=timeout)
                except Exception:
                    return super()._clean_fill(page, locator, text, timeout)
            try:
                if locator.input_value() == text:
                    return True
            except Exception:
                return True
            try:
                self._react_set_value(locator, text)
            except Exception:
                pass
            try:
                return locator.input_value() == text
            except Exception:
                return True
        return super()._clean_fill(page, locator, text, timeout)

    def _human_type(self, *args, **kwargs):
        """Polymorphic human-like typing supporting both (locator, text) and (page, locator, text)."""
        if len(args) >= 3:
            page, locator, text = args[0], args[1], args[2]
            timeout = kwargs.get("timeout", args[3] if len(args) > 3 else 25000)
        elif len(args) == 2:
            locator, text = args[0], args[1]
            page = getattr(locator, "page", None)
            timeout = kwargs.get("timeout", 25000)
        elif len(args) == 1 and "text" in kwargs:
            locator = args[0]
            text = kwargs["text"]
            page = getattr(locator, "page", None)
            timeout = kwargs.get("timeout", 25000)
        else:
            return None

        # If it's an Instagram locator with press_sequentially, prefer realistic keystrokes
        if hasattr(self, "_ig_human_type") and hasattr(locator, "press_sequentially"):
            try:
                return self._ig_human_type(locator, str(text))
            except Exception:
                pass

        if _fast_mode_enabled():
            return self._clean_fill(page, locator, text, timeout)

        sup = getattr(super(), "_human_type", None)
        if sup and callable(sup):
            try:
                return sup(page, locator, text, timeout=timeout)
            except TypeError:
                try:
                    return sup(locator, str(text))
                except Exception:
                    pass
        return self._clean_fill(page, locator, text, timeout)

    def _dispatch_react_events(self, page, locator):
        """Dispatch explicit synthetic React events (input, change, blur) to synchronize Fiber tree."""
        try:
            locator.evaluate("""(el) => {
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
                el.dispatchEvent(new Event('blur', { bubbles: true }));
            }""")
        except Exception:
            pass
