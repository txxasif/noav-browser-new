"""emu.ar_browser — browser login + in-app approval + cookies for an UNDER-REVIEW account.

When the Arabic signup ends on "under verification" (appeal / review) instead of a
phone wall, the account still exists and IG's app session is alive. The plan the
operator specified:

    load the IG app  ->  browser login (same creds)  ->  IG asks the already
    logged-in app to approve the login  ->  approve in the app  ->  read the
    browser cookies (sessionid, csrftoken, ds_user_id, ...)

DevTools (``emu.cdp``) drives the on-device WebView shell: selector fills and
clicks are immune to the IME relayout that breaks coordinate taps, and
``Network.getCookies`` returns HttpOnly ``sessionid``.
"""
from __future__ import annotations

import time
from typing import Callable, Dict

from emu import cdp as C
from emu.adb import Device, EmuError

WEBVIEW_PKG = "org.chromium.webview_shell"
WEBVIEW_ACT = f"{WEBVIEW_PKG}/.WebViewBrowserActivity"
IG_PKG = "com.instagram.android"
LOGIN_URL = "https://www.instagram.com/accounts/login/"

USER_SEL = ('input[name="username"]', 'input[name="email"]', 'input[autocomplete="username"]')
PASS_SEL = ('input[name="password"]', 'input[name="pass"]', 'input[type="password"]')
LOGIN_BTN = ["log in", "login", "تسجيل الدخول", "دخول", "войти", "iniciar sesión", "entrar"]
# page text that means "approve it on the other device"
WAIT_APPROVAL = ("check your notifications", "waiting for approval", "approve",
                 "تحقق من الإشعارات", "في انتظار الموافقة", "الموافقة على",
                 "проверьте уведомления", "ожидание подтверждения", "подтвердите",
                 "revisa tus notificaciones", "esperando aprobación", "esperando la aprobación", "aprueba")
# in-app prompt labels (English + Arabic)
APP_APPROVE = ("كنت أنا من حاول تسجيل الدخول", "this was me", "was me trying", "كنت أنا", "هذا أنا",
               "это был я", "это я", "fui yo", "era yo", "sí, fui yo")
NOT_FOUND = ("аккаунт не найден", "не удается найти аккаунт", "user not found", "find an account with",
             "no se encontró la cuenta", "no encontramos una cuenta", "no podemos encontrar una cuenta",
             "لم يتم العثور على مستخدم", "لا يمكننا العثور على حساب")
BAD_PASSWORD = ("password was incorrect", "sorry, your password", "كلمة السر غير صحيحة", "كلمة السر التي أدخلتها",
                "неверный пароль", "введенный вами пароль", "contraseña es incorrecta", "contraseña que ingresaste")
HUMAN = ("confirm you're human", "confirm you’re human", "تأكيد أنك إنسان")


RECT_JS = """
(function(texts){
  var want = texts.map(function(t){return t.toLowerCase();});
  var nodes = Array.prototype.slice.call(document.querySelectorAll('[role=button],button,a,div,span'));
  var best = null;
  for (var i = 0; i < nodes.length; i++) {
    var el = nodes[i], t = (el.innerText || '').trim().toLowerCase();
    if (!t || t.length > 40) continue;
    for (var j = 0; j < want.length; j++) {
      if (t === want[j]) {
        var r = el.getBoundingClientRect();
        if (r.width > 40 && r.height > 20 && (!best || r.width * r.height < best.w * best.h))
          best = {x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height};
      }
    }
  }
  return best;
})(%s)
"""

CODE_INPUT_JS = ("(function(){var i=document.querySelector('input[name=verificationCode],input[name=email_code],"
                 "input[autocomplete=one-time-code],input[inputmode=numeric]');return !!i})()")
CODE_FILL_SEL = ('input[name="verificationCode"]', 'input[name="email_code"]',
                 'input[autocomplete="one-time-code"]', 'input[inputmode="numeric"]')


def tap_text(cdp: C.Cdp, labels) -> bool:
    """REAL mouse press/release on the smallest element whose text == a label.

    The IG web login button is a styled div, not a <button>: a synthetic JS click does not
    submit it, a trusted pointer event does (verified on the device 2026-10-25).
    """
    import json as _json
    rect = cdp.eval(RECT_JS % _json.dumps(list(labels)))
    if not rect:
        return False
    for typ in ("mousePressed", "mouseReleased"):
        cdp.call("Input.dispatchMouseEvent", {"type": typ, "x": rect["x"], "y": rect["y"],
                                              "button": "left", "clickCount": 1})
    return True


def _first_fill(cdp: C.Cdp, sels, value: str) -> bool:
    for sel in sels:
        if C.fill(cdp, sel, value) == "ok":
            return True
    return False


def _approve_in_app(dev: Device, log: Callable[[str], None]) -> bool:
    """Bring the IG app forward and press the approve/'this was me' prompt."""
    from emu import ui as U
    dev.shell(f"am start -n {IG_PKG}/.activity.MainTabActivity", timeout=30)
    for _ in range(6):
        time.sleep(2)
        ns = U.parse_nodes(U.dump_tree(dev))
        hay = U.hay(ns)
        n = U.find_text(ns, list(APP_APPROVE))
        if n and any(k in hay for k in ("محاولة تسجيل دخول مريبة", "suspicious", "login", "تسجيل الدخول", "كنت أنا")):
            dev.tap(int(n["cx"]), int(n["cy"]))
            log("browser-verify: approved login in the app")
            time.sleep(3)
            return True
    return False


def login_and_export(dev: Device, username: str, password: str,
                     log: Callable[[str], None] = print, timeout_s: int = 120,
                     code_fetcher=None) -> Dict[str, str]:
    """Returns {"cookie": "<header>", "sessionid": ..., "ds_user_id": ...}. Raises EmuError."""
    dev.ensure_root()
    dev.shell(f"am force-stop {WEBVIEW_PKG}", timeout=10)
    dev.shell(f'am start -n {WEBVIEW_ACT} -a android.intent.action.VIEW -d "{LOGIN_URL}"', timeout=30)
    cdp = C.Cdp(dev.serial)
    cdp.attach(timeout=40)
    try:
        for i in range(45):                      # wait for the form (proxy loads take 5-30s)
            if cdp.eval("!!document.querySelector('input')"):
                break
            if i == 22:                          # still blank: reload once
                cdp.eval("location.reload()")
            time.sleep(1.0)
        if not _first_fill(cdp, USER_SEL, username) or not _first_fill(cdp, PASS_SEL, password):
            raise EmuError(f"browser-verify: login form not found ({C.page_text(cdp)[:80]})")
        time.sleep(0.4)
        # The styled login div ignores synthetic clicks and Enter on some pages (seen on the Russian
        # one). A REAL tap on the blue pill found in a screenshot is language/layout independent.
        from emu import via_login

        _log, _serial = log, dev.serial

        class _Shim:                                   # the bits tap_blue_button needs
            serial = _serial
            log = staticmethod(_log)

            @staticmethod
            def tap(x, y, wait=0.5):
                dev.tap(int(x), int(y))
                time.sleep(wait)
        time.sleep(0.8)
        if not via_login.tap_blue_button(_Shim) and not tap_text(cdp, LOGIN_BTN):
            cdp.eval("(document.querySelector('button[type=submit]')||{click(){}}).click()")
        log("browser-verify: credentials submitted")

        approved, coded, end, txt, seen = False, False, time.time() + timeout_s, "", ""
        last_approve = 0.0
        while time.time() < end:
            time.sleep(2.5)
            txt = C.page_text(cdp)
            if txt[:90] != seen:                       # log every distinct page state
                seen = txt[:90]
                log(f"browser-verify: page: {txt[:140]!r}")
            jar = {c["name"]: c["value"] for c in cdp.cookies()
                   if "instagram" in (c.get("domain") or "") and c.get("value")}
            if jar.get("sessionid"):
                names = ("datr", "ig_did", "mid", "csrftoken", "sessionid", "ds_user_id", "rur", "ig_nrcb")
                header = "; ".join(f"{k}={jar[k]}" for k in names if jar.get(k))
                log(f"browser-verify: sessionid in jar ({len(header)} chars)")
                return {"cookie": header, "sessionid": jar["sessionid"],
                        "ds_user_id": jar.get("ds_user_id", "")}
            if any(m in txt for m in NOT_FOUND):
                raise EmuError("browser-verify: account not found (hidden until IG's review finishes)")
            if any(m in txt for m in BAD_PASSWORD):
                raise EmuError("browser-verify: password rejected")
            if any(m in txt for m in HUMAN):
                raise EmuError("browser-verify: human check in the browser")
            if code_fetcher and not coded and cdp.eval(CODE_INPUT_JS):
                code = code_fetcher()
                if code and _first_fill(cdp, CODE_FILL_SEL, code):
                    coded = True
                    log("browser-verify: emailed code entered")
                    time.sleep(0.8)
                    if not via_login.tap_blue_button(_Shim):
                        tap_text(cdp, ["تأكيد", "confirm", "continue", "متابعة", "التالي", "next"])
                    continue
            if any(m in txt for m in WAIT_APPROVAL) and time.time() - last_approve > 20:
                last_approve = time.time()                               # the prompt can lag: retry every 20 s
                approved = _approve_in_app(dev, log) or approved
                dev.shell(f"am start -n {WEBVIEW_ACT}", timeout=30)    # back to the browser
                time.sleep(2)
            if "использовать другой профиль" in txt or "use another profile" in txt or "usar otro perfil" in txt:
                via_login.tap_blue_button(_Shim)                          # "continue as <user>"
                time.sleep(2)
            if "сохранить данные" in txt or "save your login info" in txt or "guardar tu información" in txt:
                tap_text(cdp, ["не сейчас", "not now", "ahora no"])
                time.sleep(2)
        raise EmuError(f"browser-verify: no sessionid in {timeout_s}s (page: {txt[:100]})")
    finally:
        cdp.close()
