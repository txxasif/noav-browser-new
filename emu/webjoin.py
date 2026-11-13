"""emu.webjoin — the WORKING IG Creator v2 path (verified live 2026-10-20).

Proven recipe, in order:
  1. WebView shell (org.chromium.webview_shell) — the only on-device browser
     that exposes a devtools socket, so we drive the DOM over CDP instead of
     tapping coordinates.
  2. Log in with the Meta credentials (native setter + input event, then a
     TRUSTED click via Input.dispatchMouseEvent — element.click() is ignored).
  3. If Instagram asks to verify the account by EMAIL ("check your email"), read
     the code from the account's own mailbox (grabmail API) and submit it. This
     is the step that replaces the phone/human wall — verified: the join then
     completes and reaches the feed.
  4. Complete the join via DOM: card -> name -> username -> Allow and create ->
     I agree.
  5. Read cookies with Network.getCookies (Storage.getCookies is unsupported in
     WebView) — HttpOnly `sessionid` included — and bank them.

Dead ends: "confirm you're human", /accounts/suspended, phone wall, device
approval ("check your notifications on another device") -> the caller removes
the account from the Meta list and moves on.
"""
from __future__ import annotations

import html
import json
import re
import time
from typing import Callable, Dict, Optional

from .adb import Device, EmuError
from .cdp import Cdp, page_text

WEBVIEW_PKG = "org.chromium.webview_shell"
WEBVIEW_ACT = f"{WEBVIEW_PKG}/.WebViewBrowserActivity"
DEVTOOLS_PORT = 9223

HUMAN_MARKERS = (
    "confirm you're human", "confirm youre human", "help us confirm",
    "/accounts/suspended", "check your notifications on another device",
    "waiting for approval", "enter your mobile number",
)
EMAIL_MARKERS = ("check your email", "enter the code we sent")

FILL_JS = """(function(sel,v){
  var el=document.querySelector(sel);
  if(!el) return 'no-field';
  var p = el.tagName==='TEXTAREA' ? window.HTMLTextAreaElement.prototype
                                  : window.HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(p,'value').set.call(el,v);
  el.dispatchEvent(new Event('input',{bubbles:true}));
  el.dispatchEvent(new Event('change',{bubbles:true}));
  return 'ok';
})(%s,%s)"""

CLICK_JS = """(function(w){
  var els=document.querySelectorAll('[role=button],button');
  for (var i=0;i<els.length;i++){
    var el=els[i], t=(el.innerText||'').trim().toLowerCase();
    if (t!==w) continue;
    // Scroll it into the viewport first: a touch at an off-screen rect lands
    // nowhere (the automated run missed a button that a manual test hit).
    try { el.scrollIntoView({block:'center'}); } catch (e) {}
    var r=el.getBoundingClientRect();
    if (r.width>15 && r.height>10 && r.top>=0 && r.bottom<=innerHeight)
      return [r.x+r.width/2, r.y+r.height/2];
  }
  return null;
})(%s)"""

TEXT_CLICK_JS = """(function(w){
  var els=document.querySelectorAll('div,span,a');
  for (var i=0;i<els.length;i++){
    var el=els[i], t=(el.innerText||'').trim().toLowerCase();
    if (t!==w) continue;
    var r=el.getBoundingClientRect();
    if (r.width>15 && r.height>10) return [Math.round(r.x+r.width/2), Math.round(r.y+r.height/2)];
  }
  return null;
})(%s)"""


def attach(dev: Device) -> Cdp:
    """Attach to the WebView shell's devtools socket (retries the lookup)."""
    cdp = Cdp(dev.serial, DEVTOOLS_PORT, WEBVIEW_PKG)
    cdp.attach()
    return cdp



def _fill_verified(cdp: Cdp, selector: str, value: str,
                   log: Callable[[str], None] = print, tries: int = 3) -> bool:
    """Focus the field via JS, then type with TRUSTED key events.

    Setting `.value` through the prototype setter is wiped by React's next
    render (the field looked filled, then the submit validated against empty
    state). `Input.insertText` produces real key events, so React keeps the
    value — verified live (24-char email, 12-char password persisted).
    """
    for _ in range(tries):
        state = cdp.eval("(function(s){var e=document.querySelector(s);"
                         "if(!e) return 'no-field'; e.focus();"
                         "return e===document.activeElement?'focused':'not-focused';})(%s)"
                         % json.dumps(selector))
        if state == "no-field":
            time.sleep(0.5)
            continue
        # select-all + backspace so a previous value can't be appended to
        try:
            cdp.call("Input.dispatchKeyEvent",
                     {"type": "keyDown", "modifiers": 2, "windowsVirtualKeyCode": 65, "key": "a"})
            cdp.call("Input.dispatchKeyEvent",
                     {"type": "keyUp", "modifiers": 2, "windowsVirtualKeyCode": 65, "key": "a"})
            cdp.call("Input.dispatchKeyEvent",
                     {"type": "rawKeyDown", "windowsVirtualKeyCode": 8, "key": "Backspace"})
            cdp.call("Input.dispatchKeyEvent",
                     {"type": "keyUp", "windowsVirtualKeyCode": 8, "key": "Backspace"})
            cdp.call("Input.insertText", {"text": value})
        except Exception:
            pass
        time.sleep(0.6)
        got = cdp.eval("(function(s){var e=document.querySelector(s);return e?e.value:'';})(%s)"
                       % json.dumps(selector))
        if str(got) == value:
            return True
    log(f"  field {selector} did not hold the expected value")
    return False



def logout_appeal(dev: Device, log: Callable[[str], None] = print) -> bool:
    """Log out from the appeal-gated screens WITHOUT wiping app data.

    Learned 2026-10-28 (Layla, ig4): the appeal-pending screen has NO working
    logout — hamburger is dead, Back is trapped, and ``pm clear`` is both
    overkill AND ineffective (the app silently re-auths on relaunch while the
    device ids are stable). What works is surgical token removal:
      force-stop -> rm AuthHeaderPrefs/PasswordEncryption/RoutingHeader prefs
      + app_webview + WebView cache -> relaunch -> deny notifications ->
      "You've been logged out" -> OK -> welcome screen.
    App data (identity, prefs, caches) is preserved; only the session dies.
    Needs adb root (Redroid default image allows it).
    """
    from .ui import dump_tree, parse_nodes, hay, find_text
    # The human/appeal screens DO open a hamburger menu with
    # "Log out <user>" (verified live) — try it before surgery.
    try:
        ns = parse_nodes(dump_tree(dev))
        menu = find_text(ns, ["menu"])
        if menu:
            dev.tap(int(menu["cx"]), int(menu["cy"]))
            time.sleep(3)
            ns = parse_nodes(dump_tree(dev))
            lo = next((x for x in ns if x["click"] and "log out" in
                       (str(x["text"]) + " " + str(x["desc"])).lower()), None)
            if lo:
                dev.tap(int(lo["cx"]), int(lo["cy"]))
                time.sleep(3)
                ns = parse_nodes(dump_tree(dev))
                cf = next((x for x in ns if x["click"] and "log out" in
                           (str(x["text"]) + " " + str(x["desc"])).lower()), None)
                if cf:
                    dev.tap(int(cf["cx"]), int(cf["cy"]))
                    time.sleep(4)
                state = hay(parse_nodes(dump_tree(dev)))
                if ("join instagram" in state or "get started" in state
                        or ("username" in state and "password" in state)
                        or ("continue" in state and "use another profile" in state)):
                    log("logout-appeal: done via menu")
                    return True
    except Exception:
        pass
    dev.ensure_root()
    dev.shell("am force-stop com.instagram.android", timeout=20)
    dev.shell("rm -f /data/data/com.instagram.android/shared_prefs/AuthHeaderPrefs.xml "
              "/data/data/com.instagram.android/shared_prefs/PasswordEncryptionKeyStorePrefs.xml "
              "/data/data/com.instagram.android/shared_prefs/RoutingHeaderPrefs.xml; "
              "rm -rf /data/data/com.instagram.android/app_webview "
              "/data/data/com.instagram.android/cache/WebView", timeout=20)
    dev.shell("am start -n com.instagram.android/.activity.MainTabActivity", timeout=30)
    log("logout-appeal: session killed, app relaunched")
    return True


def approve_via_app(dev: Device, log: Callable[[str], None] = print) -> bool:
    """Approve a pending browser login from the already-signed-in IG app.

    When the app owns the session, the browser login raises
    "Check your notifications on another device" and the app shows
    "This was me trying to log in". Tapping it validates the browser, after
    which the browser login completes and cookies exist.
    """
    from .ui import dump_tree, parse_nodes, hay, find_text
    dev.shell("am start -W -n com.instagram.android/.activity.MainTabActivity", timeout=60)
    time.sleep(6)
    for _ in range(4):
        ns = parse_nodes(dump_tree(dev))
        n = find_text(ns, ["this was me", "was me trying"])
        if n:
            dev.tap(int(n["cx"]), int(n["cy"]))
            log("approve: tapped 'This was me trying to log in'")
            time.sleep(5)
            return True
        # some builds surface it under the notifications tab / an activity row
        n = find_text(ns, ["suspicious login", "review login", "notification"])
        if n:
            dev.tap(int(n["cx"]), int(n["cy"]))
            time.sleep(4)
            continue
        time.sleep(2)
    log("approve: no approval prompt in the app")
    return False



def logout_app(dev: Device, log: Callable[[str], None] = print) -> bool:
    """Sign out of the IG app after onboarding.

    Then the browser login uses the SAME credentials on the SAME device — which
    is the sequence that logs in without any OTP (verified: the device stays
    trusted after the app session existed).
    """
    from .ui import dump_tree, parse_nodes, hay, find_text, sig, wait_change_fast, wait_stable
    dev.shell("am start -W -n com.instagram.android/.activity.MainTabActivity", timeout=60)
    wait_stable(dev, timeout=6.0, quiet=0.4)          # was a blind 5 s
    # profile tab -> menu
    for _ in range(3):
        ns = parse_nodes(dump_tree(dev))
        n = find_text(ns, ["profile"])
        if n:
            s0 = sig(dev)
            dev.tap(int(n["cx"]), int(n["cy"]))
            wait_change_fast(dev, s0, timeout=6.0)
            wait_stable(dev, timeout=3.0, quiet=0.25)
            break
        time.sleep(0.4)
    ns = parse_nodes(dump_tree(dev))
    n = find_text(ns, ["menu", "settings and activity"])
    if n:
        s0 = sig(dev)
        dev.tap(int(n["cx"]), int(n["cy"]))
        wait_change_fast(dev, s0, timeout=6.0)
        wait_stable(dev, timeout=3.0, quiet=0.25)
    # scroll to the bottom for Log out
    logout = None
    for _ in range(8):
        ns = parse_nodes(dump_tree(dev))
        logout = next((x for x in ns if x["click"]
                       and (str(x["text"]) + " " + str(x["desc"])).strip().lower() in ("log out", "logout")), None)
        if logout:
            break
        s0 = sig(dev)
        dev.swipe(540, 2000, 540, 900, 400)
        wait_change_fast(dev, s0, timeout=4.0)
    if not logout:
        log("logout: 'Log out' not found")
        return False
    s0 = sig(dev)
    dev.tap(int(logout["cx"]), int(logout["cy"]))
    wait_change_fast(dev, s0, timeout=6.0)
    wait_stable(dev, timeout=3.0, quiet=0.25)
    ns = parse_nodes(dump_tree(dev))
    confirm = next((x for x in ns if x["click"]
                    and (str(x["text"]) + " " + str(x["desc"])).strip().lower() in ("log out", "logout")), None)
    if confirm:
        s0 = sig(dev)
        dev.tap(int(confirm["cx"]), int(confirm["cy"]))
        wait_change_fast(dev, s0, timeout=8.0)
        wait_stable(dev, timeout=4.0, quiet=0.3)
    ns = parse_nodes(dump_tree(dev))
    nn = find_text(ns, ["not now"])
    if nn:
        s0 = sig(dev)
        dev.tap(int(nn["cx"]), int(nn["cy"]))
        wait_change_fast(dev, s0, timeout=6.0)
    state = hay(parse_nodes(dump_tree(dev)))
    # Logged out = login form OR the account switcher ("Continue" + "Use
    # another profile": session ended, chip remains — learned 2026-10-28).
    ok = ("username" in state or "log in" in state
          or ("continue" in state and "use another profile" in state))
    log(f"logout: {'done' if ok else 'unclear'}")
    return ok


def _open(dev: Device, url: str, fresh: bool = True) -> None:
    """Open the browser at *url*. fresh=True wipes the previous account's
    session first — without it Instagram redirects straight to the feed of the
    last account and no login form ever renders (observed live)."""
    dev.shell(f"am force-stop {WEBVIEW_PKG}")
    if fresh:
        dev.shell(f"pm clear {WEBVIEW_PKG}")
        time.sleep(1.5)
    dev.shell(f'am start -n {WEBVIEW_ACT} -d "{url}"')
    # IG is slow on a cold WebView: wait for the document, not a fixed sleep
    # (a spinner page has no inputs, which looked exactly like a broken submit).
    time.sleep(5)
    try:
        c = attach(dev)
        for _ in range(30):
            try:
                ready = c.eval("document.readyState")
                if ready in ("interactive", "complete"):
                    break
            except Exception:
                pass
            time.sleep(1.0)
        c.close()
    except Exception:
        pass
    time.sleep(2)


def _trusted_click(cdp: Cdp, box) -> None:
    """Click a DOM element by TOUCH.

    Input.dispatchMouseEvent is silently ignored by the Android WebView here —
    the login button never fired with mouse or JS click (verified repeatedly).
    A touchStart/touchEnd pair at viewport coordinates submits reliably.
    Coordinates are CSS px from getBoundingClientRect (the viewport is 423x794
    CSS at DPR 2.556), so no device-pixel conversion is needed.
    """
    x, y = float(box[0]), float(box[1])
    try:
        cdp.call("Input.dispatchTouchEvent",
                 {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]}, timeout=5)
        cdp.call("Input.dispatchTouchEvent",
                 {"type": "touchEnd", "touchPoints": []}, timeout=5)
    except Exception:
        # Navigation tears the CDP socket down mid-call (expected on submit).
        pass
    time.sleep(1.2)


def _click_label(cdp: Cdp, label: str, by_text: bool = False, timeout: int = 6) -> bool:
    """Click by visible label. Never blocks the caller: a lost CDP socket (the
    page navigates and the target is replaced) raises, and we return False so
    the caller can reconnect."""
    try:
        js = (TEXT_CLICK_JS if by_text else CLICK_JS) % json.dumps(label.lower())
        box = cdp.eval(js, timeout=timeout)
        if not box:
            return False
        _trusted_click(cdp, box)
        return True
    except Exception:
        return False


def fetch_email_code(email: str, keyword: str = "verify", timeout: int = 180,
                     log: Callable[[str], None] = print) -> Optional[str]:
    """Poll the account's own mailbox for a 6-digit code.

    priyo.email FIRST (Meta-list accounts live there), grabmail as the
    fallback. Learned 2026-10-28: the Sora account's "Verify your profile"
    mail sat in its priyo inbox while the grabmail-only reader saw nothing.
    """
    end = time.time() + timeout
    seen = set()
    while time.time() < end:
        try:
            from core import priyo_api as _priyo
            c = _priyo.code_in(_priyo.list_messages(email) or [])
            if c:
                log(f"mail: priyo code {c}")
                return c
        except Exception:
            pass
        try:
            from core import grabmail_api as gm
        except Exception as exc:  # noqa: BLE001
            log(f"mail: grabmail api unavailable ({exc})")
            time.sleep(5)
            continue
        try:
            msgs = gm.list_messages(email) or []
        except Exception:
            msgs = []
        for m in msgs:
            mid = str(m.get("id") or "")
            subj = str(m.get("subject") or "").lower()
            if not mid or mid in seen:
                continue
            seen.add(mid)
            if keyword and keyword not in subj and keyword != "":
                continue
            try:
                body = gm.read_message(email, mid) or {}
            except Exception:
                continue
            blob = " ".join(str(body.get(k) or "") for k in
                            ("text", "html", "body", "html_body", "text_body"))
            blob = html.unescape(re.sub(r"<[^>]+>", " ", blob))
            codes = re.findall(r"\b\d{6}\b", blob)
            if codes:
                log(f"mail: code {codes[0]} from '{subj[:40]}'")
                return codes[0]
        time.sleep(5)
    return None


def run_login_only(dev: Device, email: str, password: str,
                   mailbox_email: Optional[str] = None,
                   log: Callable[[str], None] = print,
                   max_steps: int = 24) -> Dict[str, str]:
    """Log in to instagram.com and return cookies — join NOT attempted.

    Used by the "app -> browser cookies" mode: the IG profile already exists
    (created in the app), so the browser only has to authenticate and hand back
    the session cookie. Handles the email-OTP gate the same way as run().
    """
    # Human path: land on instagram.com, then click "Log in" on that page.
    # Going straight to /accounts/login is a bot tell and IG throttles it harder.
    _open(dev, "https://www.instagram.com/")
    cdp = Cdp(dev.serial, DEVTOOLS_PORT, WEBVIEW_PKG)
    cdp.attach()
    for _ in range(20):
        try:
            if cdp.eval("!!document.querySelector('a[href*=\"/accounts/login\"]')"):
                break
        except EmuError:
            pass
        time.sleep(1.0)
    box = cdp.eval("""(function(){
      var a=document.querySelector('a[href*="/accounts/login"]');
      if(!a) return null;
      var r=a.getBoundingClientRect();
      return (r.width>5&&r.height>5)?[r.x+r.width/2,r.y+r.height/2]:null;})()""")
    if box:
        _trusted_click(cdp, box)
        log("browser-login: clicked Log in on the landing page")
        time.sleep(6)
    else:
        # Learned 2026-10-28: the landing renders "Log in" as a text link
        # (no href), so the selector above misses — click by visible text.
        if _click_label(cdp, "log in", by_text=True):
            log("browser-login: clicked Log in (text link) on the landing page")
            time.sleep(6)

    ready = False
    for _ in range(25):
        try:
            if cdp.eval("!!document.querySelector('input[name=\"username\"]')"):
                ready = True
                break
        except EmuError:
            pass
        time.sleep(1.0)
    if not ready:
        # already authenticated (persisted session) -> cookies are still valid
        hdr = cdp.cookie_header()
        cdp.close()
        return {"status": "banked" if "sessionid=" in hdr else "error",
                "cookie": hdr, "handle": "", "detail": "already-signed-in"}

    try:
        log("browser-login: filling credentials")
        if not _fill_verified(cdp, 'input[name="username"]', email, log=log):
            raise EmuError("username field did not hold the value")
        if not _fill_verified(cdp, 'input[name="password"]', password, log=log):
            raise EmuError("password field did not hold the value")
        clicked = False
        for _ in range(4):
            if _click_label(cdp, "log in"):
                clicked = True
                break
            log("  login button not found on attempt")
            time.sleep(1.5)
        log(f"  login click sent={clicked}")
        if not clicked:
            raise EmuError("login button not found")
        # Learned 2026-10-28: the touch-tap sometimes doesn't navigate (form
        # keeps its values, no error, no navigation). Re-verify and resubmit:
        # re-click up to 3x, then an Enter key inside the password field.
        submitted = False
        for attempt in range(4):
            time.sleep(8)
            try:
                still_form = bool(cdp.eval('!!document.querySelector(\'input[name="username"]\')'))
            except EmuError:
                submitted = True           # target gone = navigation happened
                break
            if not still_form:
                submitted = True
                break
            log(f"  still on login form (attempt {attempt + 1}) — resubmitting")
            if attempt < 2:
                _click_label(cdp, "log in")
            else:
                try:
                    cdp.eval("(function(){var e=document.querySelector('input[name=\"password\"]');if(e){e.focus();}})()")
                    cdp.call("Input.dispatchKeyEvent",
                             {"type": "rawKeyDown", "windowsVirtualKeyCode": 13, "key": "Enter"})
                    cdp.call("Input.dispatchKeyEvent",
                             {"type": "keyUp", "windowsVirtualKeyCode": 13, "key": "Enter"})
                except Exception:
                    pass
        time.sleep(2)
        # The submit navigates; the old target is gone. Reconnect so the outcome
        # loop reads the NEW page instead of timing out on a dead socket.
        try:
            cdp.close()
        except Exception:
            pass
        cdp = attach(dev)

        code_used = False
        approved = False
        for _ in range(max_steps):
            t = page_text(cdp)
            if ("check your notifications" in t or "waiting for approval" in t) and not approved:
                log("browser-login: device approval required — approving from the app")
                if approve_via_app(dev, log=log):
                    approved = True
                    # back to the browser and reload so the approval is picked up
                    dev.shell(f"am start -n {WEBVIEW_ACT}", timeout=30)
                    time.sleep(4)
                    try:
                        cdp.call("Page.reload", {}, timeout=8)
                    except Exception:
                        pass
                    time.sleep(6)
                    continue
            if any(m in t for m in HUMAN_MARKERS):
                return {"status": "human_check", "cookie": "", "handle": "", "detail": t[:120]}
            if "search" in t and "reels" in t:
                hdr = cdp.cookie_header()
                return {"status": "banked" if "sessionid=" in hdr else "error",
                        "cookie": hdr, "handle": ""}
            if any(m in t for m in EMAIL_MARKERS):
                code = None
                if not code_used:
                    code = fetch_email_code(mailbox_email or email, log=log)
                    code_used = True
                if not code:
                    return {"status": "error", "cookie": "", "handle": "",
                            "detail": "email code not received"}
                cdp.eval(FILL_JS % (json.dumps('input[aria-label="Enter code"]'), json.dumps(code)))
                _click_label(cdp, "continue")
                time.sleep(8)
                continue
            if "no instagram profile found" in t:
                # profile does not exist yet -> caller should use run() (join)
                return {"status": "no_profile", "cookie": "", "handle": "", "detail": t[:100]}
            log(f"  login-step: {t[:90].replace(chr(10), ' ')}")
            time.sleep(3)
        return {"status": "error", "cookie": "", "handle": "", "detail": "timeout"}
    finally:
        try:
            cdp.close()
        except Exception:
            pass


def run(dev: Device, email: str, password: str, display_name: str, username: str,
        mailbox_email: Optional[str] = None,
        log: Callable[[str], None] = print,
        max_steps: int = 40) -> Dict[str, str]:
    """Full browser join. Returns {'status', 'handle', 'cookie'}.

    status: 'banked' | 'human_check' | 'error'
    """
    _open(dev, "https://www.instagram.com/accounts/login/")
    cdp = Cdp(dev.serial, DEVTOOLS_PORT, WEBVIEW_PKG)
    cdp.attach()

    # The SPA renders the form after the shell paints: poll for the field
    # instead of filling into a page that is still blank.
    ready = False
    for _ in range(25):
        try:
            if cdp.eval("!!document.querySelector('input[name=\"username\"]')"):
                ready = True
                break
        except EmuError:
            pass
        time.sleep(1.0)
    if not ready:
        raise EmuError("login form never rendered")

    def step_text() -> str:
        return page_text(cdp)

    try:
        log("webjoin: filling credentials")
        if not _fill_verified(cdp, 'input[name="username"]', email, log=log):
            raise EmuError("username field did not hold the value")
        if not _fill_verified(cdp, 'input[name="password"]', password, log=log):
            raise EmuError("password field did not hold the value")
        clicked = False
        for _ in range(12):
            if _click_label(cdp, "log in"):
                clicked = True
                break
            time.sleep(1.5)
        if not clicked:
            raise EmuError("login button not found")
        time.sleep(8)

        handle = username
        email_used = False
        for step in range(max_steps):
            t = step_text()
            if any(m in t for m in HUMAN_MARKERS):
                return {"status": "human_check", "handle": handle, "cookie": "", "detail": t[:120]}
            if "search" in t and "reels" in t:
                hdr = cdp.cookie_header()
                if "sessionid=" in hdr:
                    return {"status": "banked", "handle": handle, "cookie": hdr}
                return {"status": "error", "handle": handle, "cookie": "", "detail": "no sessionid"}
            if any(m in t for m in EMAIL_MARKERS):
                if not email_used:
                    code = fetch_email_code(mailbox_email or email, log=log)
                    email_used = True
                else:
                    code = None
                if not code:
                    return {"status": "error", "handle": handle, "cookie": "",
                            "detail": "email code not received"}
                cdp.eval(FILL_JS % (json.dumps('input[aria-label="Enter code"]'), json.dumps(code)))
                _click_label(cdp, "continue")
                time.sleep(8)
                continue
            if "no instagram profile found" in t or "join instagram" in t:
                box = cdp.eval("""(function(e){var els=document.querySelectorAll('div,span');
                    for(var i=0;i<els.length;i++){var tx=(els[i].innerText||'').trim();
                      if(tx.indexOf(e)>=0 && tx.length<120){var r=els[i].getBoundingClientRect();
                        if(r.width>15&&r.height>10) return [Math.round(r.x+r.width/2),Math.round(r.y+r.height/2)];}}
                    return null;})(%s)""" % json.dumps(email))
                if box:
                    _trusted_click(cdp, box)
                time.sleep(6)
                continue
            if "what's your name" in t:
                cdp.eval(FILL_JS % (json.dumps('input[aria-label="Full name"]'),
                                    json.dumps(display_name)))
                _click_label(cdp, "next")
                time.sleep(6)
                continue
            if "create a username" in t:
                cdp.eval(FILL_JS % (json.dumps('input[aria-label="Username"]'), json.dumps(username)))
                _click_label(cdp, "next")
                time.sleep(7)
                continue
            if "finish creating your instagram profile" in t:
                _click_label(cdp, "allow and create")
                time.sleep(7)
                continue
            if "agree to instagram" in t:
                _click_label(cdp, "i agree")
                time.sleep(7)
                continue
            log(f"  step {step}: {t[:90].replace(chr(10), ' ')}")
            time.sleep(3)
        return {"status": "error", "handle": handle, "cookie": "", "detail": "timeout"}
    finally:
        try:
            cdp.close()
        except Exception:
            pass
