"""v2 browser launcher — headed-first, one persistent profile per account.

Why a separate launcher instead of `engine/eng_mix_launch.py`:

* engine/ is the account-CREATION funnel (mobile emulation, captcha extension,
  low-end resource caps, V8 heap clamp). v2 logs into EXISTING accounts, so it
  wants a normal desktop Chrome identity, a visible window by default, and zero
  renderer limits.
* the browser must survive the script: `hold_open()` keeps the window up after
  the flow finishes so the operator can look at / take over the session.

Everything is plain Playwright sync API — same runtime as the rest of the repo.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from typing import Any, Iterable, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright  # noqa: E402

PROFILES_DIR = os.path.join(ROOT, "profiles")
LOG_ROOT = os.path.join(ROOT, "logs", "v2")

# Desktop Chrome 157 identity — matches the host Chrome build, so the JA3/TLS
# and the UA agree.
DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36")

# Never let Chrome re-open the previous session or restore a crashed tab: the
# login flow needs a deterministic single tab.
BASE_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-features=Translate,MediaRouter,OptimizationHints",
    "--disable-popup-blocking",
    "--start-maximized",
    "--lang=en-US",
]

# Reports "no webdriver" plus the usual headless tells before any page script
# runs. Not a full antidetect stack — v2 logs into accounts we already own; it
# only has to stop the trivial `navigator.webdriver === true` flag.
STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
window.chrome = window.chrome || { runtime: {} };
const origQuery = window.navigator.permissions && window.navigator.permissions.query;
if (origQuery) {
  window.navigator.permissions.query = (p) => (
    p && p.name === 'notifications'
      ? Promise.resolve({ state: Notification.permission })
      : origQuery(p)
  );
}
"""


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} [v2] {msg}", flush=True)


def profile_dir(name: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name) or "v2"
    path = os.path.join(PROFILES_DIR, safe)
    os.makedirs(path, exist_ok=True)
    # Stale singleton locks from a killed run block the next launch.
    for f in ("SingletonLock", "SingletonCookie", "SingletonSocket", "lockfile"):
        try:
            os.remove(os.path.join(path, f))
        except OSError:
            pass
    return path


def evidence_dir(tag: str) -> str:
    path = os.path.join(LOG_ROOT, f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', tag)}_{int(time.time())}")
    os.makedirs(path, exist_ok=True)
    return path


class V2Browser:
    """Headed persistent-context Chrome with a per-account profile."""

    def __init__(self, profile: str = "v2_default", *, headless: bool = False,
                 channel: str = "chrome", locale: str = "en-US",
                 timezone: str = "Asia/Dhaka", proxy: Optional[str] = None,
                 ua: Optional[str] = None, slow_mo: int = 0,
                 viewport: Optional[dict] = None) -> None:
        self.profile = profile
        self.headless = headless
        self.channel = channel
        self.locale = locale
        self.timezone = timezone
        self.proxy = proxy
        self.ua = ua or DEFAULT_UA
        self.slow_mo = slow_mo
        self.viewport = viewport
        self.ev = evidence_dir(profile)
        self._pw: Optional[Playwright] = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None

    # -- lifecycle ---------------------------------------------------------
    def __enter__(self) -> "V2Browser":
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def start(self) -> Page:
        # Idempotent: `with V2Browser(...) as br:` already started the context,
        # and a second sync_playwright() launch would see the first one's event
        # loop ("using Playwright Sync API inside the asyncio loop").
        if self.context is not None and self.page is not None:
            return self.page
        self._pw = sync_playwright().start()
        kwargs: dict[str, Any] = dict(
            user_data_dir=profile_dir(self.profile),
            headless=self.headless,
            args=BASE_ARGS,
            locale=self.locale,
            timezone_id=self.timezone,
            user_agent=self.ua,
            accept_downloads=True,
            slow_mo=self.slow_mo,
            ignore_https_errors=False,
        )
        if self.channel:
            kwargs["channel"] = self.channel
        if self.proxy:
            kwargs["proxy"] = {"server": self.proxy}
        if self.viewport:
            kwargs["viewport"] = self.viewport
            kwargs["no_viewport"] = False
        else:
            kwargs["no_viewport"] = True  # real window size in headed mode
        try:
            self.context = self._pw.chromium.launch_persistent_context(**kwargs)
        except Exception as exc:  # channel missing -> bundled chromium fallback
            log(f"launch with channel={self.channel!r} failed ({exc}); retrying bundled chromium")
            kwargs.pop("channel", None)
            self.context = self._pw.chromium.launch_persistent_context(**kwargs)
        self.context.add_init_script(STEALTH_JS)
        self.context.set_default_timeout(30_000)
        self.context.set_default_navigation_timeout(60_000)
        self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
        log(f"profile={os.path.basename(profile_dir(self.profile))} headless={self.headless} "
            f"channel={self.channel or 'bundled'} evidence={os.path.relpath(self.ev, ROOT)}")
        return self.page

    def close(self) -> None:
        try:
            if self.context:
                self.context.close()
        except Exception:
            pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass
        self.context = None
        self.page = None
        self._pw = None

    def hold_open(self, note: str = "press Enter to close the browser") -> None:
        """Keep the window alive so the operator can watch / take over."""
        print(f"\n[v2] {note} ", end="", flush=True)
        try:
            input()
        except (EOFError, KeyboardInterrupt):
            pass

    # -- helpers -----------------------------------------------------------
    def new_page(self) -> Page:
        assert self.context is not None
        return self.context.new_page()

    def goto(self, url: str, *, wait: str = "domcontentloaded", timeout: int = 60_000) -> Page:
        page = self.page or self.start()
        page.goto(url, wait_until=wait, timeout=timeout)  # type: ignore[arg-type]
        return page

    def shot(self, page: Page, name: str) -> str:
        path = os.path.join(self.ev, f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', name)}.png")
        try:
            page.screenshot(path=path, full_page=False)
        except Exception:
            return ""
        return path

    def dump(self, page: Page, name: str, *, html: bool = True) -> dict[str, str]:
        """Snapshot url + title + visible text (+ html) for flow discovery."""
        out = {"name": name, "url": page.url, "title": ""}
        try:
            out["title"] = page.title()
        except Exception:
            pass
        try:
            out["text"] = page.evaluate(
                "() => (document.body && document.body.innerText || '').slice(0, 8000)")
        except Exception:
            out["text"] = ""
        path = os.path.join(self.ev, f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', name)}.json")
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(out, fh, indent=2)
        except Exception:
            pass
        if html:
            try:
                with open(os.path.join(self.ev, f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', name)}.html"),
                          "w", encoding="utf-8") as fh:
                    fh.write(page.content())
            except Exception:
                pass
        self.shot(page, name)
        return out  # type: ignore[return-value]


def first_visible(page: Page, selectors: Iterable[str], timeout_ms: int = 1_000):
    """Return (selector, locator) for the first visible match, else (None, None)."""
    deadline = time.time() + timeout_ms / 1000.0
    while True:
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_visible():
                    return sel, loc
            except Exception:
                continue
        if time.time() >= deadline:
            return None, None
        page.wait_for_timeout(250)


def click_text(page: Page, texts: Iterable[str], timeout_ms: int = 4_000) -> Optional[str]:
    """Click the first button/link/role=button whose accessible text matches."""
    for text in texts:
        for role in ("button", "link"):
            try:
                loc = page.get_by_role(role, name=re.compile(text, re.I)).first  # type: ignore[arg-type]
                if loc.count() > 0 and loc.is_visible():
                    loc.click(timeout=timeout_ms)
                    return f"{role}:{text}"
            except Exception:
                continue
    return None


def fill_react(locator, value: str) -> None:
    """Set an input through the native prototype setter (React swallows .fill)."""
    locator.click()
    locator.evaluate(
        """(el, v) => {
            const proto = el instanceof HTMLTextAreaElement
                ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
            const d = Object.getOwnPropertyDescriptor(proto, 'value');
            if (d && d.set) d.set.call(el, v); else el.value = v;
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.dispatchEvent(new Event('change', { bubbles: true }));
        }""",
        value,
    )
