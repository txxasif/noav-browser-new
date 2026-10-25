"""emu.cdp — drive the on-device WebView through Chrome DevTools Protocol.

Why: tapping coordinates is fragile (the IME relayouts the page, labels move,
buttons have no a11y label). The WebView shell exposes a devtools socket on
debuggable builds, so we can:
  * SET input values the React way (native setter + input event),
  * CLICK real DOM elements by selector/text,
  * READ cookies with Storage.getCookies — including HttpOnly `sessionid`,
    which no SQLite copy of the store gives us reliably.

Via does NOT enable WebView debugging (no socket), so this path is for
org.chromium.webview_shell.

Protocol: JSON over websocket, one id per command, replies matched by id.
"""
from __future__ import annotations

import json
import subprocess
import time
from typing import Any, Dict, List, Optional

import websocket  # websocket-client

from .adb import Device, EmuError


def _adb(serial: str, *args: str, timeout: int = 20) -> str:
    p = subprocess.run(["adb", "-s", serial, *args], capture_output=True, timeout=timeout)
    return p.stdout.decode("utf-8", "replace").strip()


def find_socket(serial: str, pkg: str) -> Optional[str]:
    """@webview_devtools_remote_<pid> for the running package, if exposed."""
    pid = _adb(serial, "shell", f"pidof {pkg}") or ""
    pid = pid.split()[0] if pid else ""
    if not pid:
        return None
    out = _adb(serial, "shell", "cat /proc/net/unix")
    for line in out.splitlines():
        if "webview_devtools_remote_" in line and line.rstrip().endswith("webview_devtools_remote_" + pid):
            return "webview_devtools_remote_" + pid
    return None


class Cdp:
    def __init__(self, serial: str, local_port: int = 9223,
                 pkg: str = "org.chromium.webview_shell"):
        self.serial = serial
        self.port = local_port
        self.pkg = pkg
        self.sock: Optional[str] = None
        self.ws = None
        self._id = 0

    # -- lifecycle ------------------------------------------------------
    def attach(self, timeout: int = 40) -> None:
        end = time.time() + timeout
        while time.time() < end:
            sock = find_socket(self.serial, self.pkg)
            if sock:
                self.sock = sock
                _adb(self.serial, "forward", "--remove", f"tcp:{self.port}")
                _adb(self.serial, "forward", f"tcp:{self.port}", f"localabstract:{sock}")
                time.sleep(0.6)
                info = self._http("/json")
                page = next((t for t in info if t.get("type") == "page"), None)
                if page:
                    # WebView rejects the default http://127.0.0.1:<port> Origin
                    # with 403; suppressing it is what devtools clients do.
                    self.ws = websocket.create_connection(
                        page["webSocketDebuggerUrl"], timeout=20,
                        max_size=None, enable_multithread=False,
                        suppress_origin=True)
                    self.call("Runtime.enable")
                    return
            time.sleep(1.0)
        raise EmuError(f"no debuggable WebView for {self.pkg} (Via/other browsers do not expose one)")

    def _http(self, path: str) -> Any:
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=8) as r:
            return json.loads(r.read().decode())

    def close(self) -> None:
        try:
            if self.ws:
                self.ws.close()
        except Exception:
            pass
        _adb(self.serial, "forward", "--remove", f"tcp:{self.port}")

    # -- commands -------------------------------------------------------
    def call(self, method: str, params: Optional[Dict] = None, timeout: int = 30) -> Dict:
        if not self.ws:
            raise EmuError("cdp not attached")
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        end = time.time() + timeout
        while time.time() < end:
            raw = self.ws.recv()
            if not raw:
                continue
            msg = json.loads(raw)
            if msg.get("id") == mid:
                if "error" in msg:
                    raise EmuError(f"cdp {method}: {msg['error'].get('message')}")
                return msg.get("result", {})
        raise EmuError(f"cdp {method} timeout")

    def eval(self, script: str, timeout: int = 20) -> Any:
        res = self.call("Runtime.evaluate", {
            "expression": script, "returnByValue": True, "awaitPromise": True,
        }, timeout=timeout)
        if res.get("exceptionDetails"):
            raise EmuError("js: " + json.dumps(res["exceptionDetails"])[:200])
        return (res.get("result") or {}).get("value")

    def goto(self, url: str, wait: float = 3.0) -> None:
        self.eval(f"location.href = {json.dumps(url)};")
        time.sleep(wait)

    def cookies(self, urls: Optional[List[str]] = None) -> List[Dict]:
        # WebView's CDP rejects Storage.getCookies ("Browser context management
        # is not supported"); Network.getCookies is implemented and returns the
        # same jar, HttpOnly values included.
        params = {"urls": urls or ["https://www.instagram.com/", "https://instagram.com/"]}
        try:
            return self.call("Network.getCookies", params).get("cookies", [])
        except EmuError:
            return self.call("Network.getAllCookies", {}).get("cookies", [])

    def cookie_header(self, domain: str = "instagram.com") -> str:
        jar = [c for c in self.cookies() if domain in (c.get("domain") or "")]
        return "; ".join(f"{c['name']}={c['value']}" for c in jar
                         if c.get("name") and c.get("value") is not None)


# --- page helpers (plain JS, React-safe) --------------------------------
FILL_JS = """
(function(sel, value){
  var el = document.querySelector(sel);
  if (!el) return 'no-field';
  var proto = el.tagName === 'TEXTAREA'
      ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
  var setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
  setter.call(el, value);
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  return 'ok';
})(%s, %s)
"""

CLICK_TEXT_JS = """
(function(texts){
  var want = texts.map(function(t){return t.toLowerCase();});
  var nodes = Array.prototype.slice.call(
      document.querySelectorAll('button,a,div[role=button],span,div'));
  for (var i = 0; i < nodes.length; i++) {
    var el = nodes[i];
    var t = (el.innerText || el.textContent || '').trim().toLowerCase();
    if (!t) continue;
    for (var j = 0; j < want.length; j++) {
      if (t === want[j] || (t.indexOf(want[j]) >= 0 && t.length < want[j].length + 25)) {
        var r = el.getBoundingClientRect();
        if (r.width > 0 && r.height > 0) {
          el.scrollIntoView({block: 'center'});
          el.click();
          return t.slice(0, 40);
        }
      }
    }
  }
  return null;
})(%s)
"""


def fill(cdp: Cdp, selector: str, value: str) -> str:
    return cdp.eval(FILL_JS % (json.dumps(selector), json.dumps(value))) or ""


def click_text(cdp: Cdp, labels: List[str]) -> Optional[str]:
    return cdp.eval(CLICK_TEXT_JS % json.dumps(labels))


def page_text(cdp: Cdp) -> str:
    return str(cdp.eval("(document.body && document.body.innerText || '').slice(0, 4000)") or "").lower()
