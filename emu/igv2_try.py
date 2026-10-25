"""emu.igv2_try — one account, many tries: rotate identity -> route -> signup -> branch.

The learned process (live 2026-10-25, see Obsidian "IG v2 Creator" runbook):

    every try:  new device identity (container re-image, data kept)
                -> pack-preserving IG hard reset
                -> route on (WARP | attached proxy | direct)
                -> Arabic email signup -> image captcha
    outcome:    restored/home  -> cookie from the app jar         => BANKED
                phone wall     -> dead end for this identity       => next try
                appeal/review  -> load app, browser login, approve
                                  from the app, cookies from the
                                  browser                          => BANKED
                pre-block      -> burn identity+route              => next try
    order:      WARP x WARP_TRIES, then the proxy x PROXY_TRIES.
"""
from __future__ import annotations

import os
import time
from typing import Callable, Dict, List, Optional

from emu.adb import Device
from emu.rotate import rotate
from emu.warp import Warp

WARP_TRIES = int(os.environ.get("IGV2_WARP_TRIES", "4"))
PROXY_TRIES = int(os.environ.get("IGV2_PROXY_TRIES", "3"))
DIRECT_TRIES = int(os.environ.get("IGV2_DIRECT_TRIES", "3"))
# these end an account's life on this identity — do not retry the SAME inbox
DEAD_END = ("phone", "preblock", "dead", "no_login_screen")


def routes(proxy: Optional[dict]) -> List[str]:
    out = ["warp"] * WARP_TRIES
    if proxy:
        out += ["proxy"] * PROXY_TRIES
    return out + ["direct"] * DIRECT_TRIES      # plain ISP was the best performer in the runbook


def usable_proxies(proxies: List[dict], log: Callable[[str], None] = print) -> List[dict]:
    """Probe each upstream ONCE (before any identity is burned). Dead ones are dropped."""
    from emu.proxy_relay import ProxyRelay
    good = []
    for p in proxies:
        r = ProxyRelay(p["host"], p["port"], p["user"], p["pass"]).start()   # plain probe, no sticky
        try:
            verdict = r.check()
        finally:
            r.stop()
        log(f"proxy {p['user'][:8]}…@{p['host']}: {verdict}")
        if verdict == "ok":
            good.append(p)
    return good


class RouteSetup:
    """Turns a route name on/off on one emulator and tells you if it is REAL."""

    def __init__(self, dev: Device, log: Callable[[str], None], proxy: Optional[dict] = None):
        self.dev, self.log, self.proxy = dev, log, proxy
        self.warp = Warp(dev, log=log)
        self.relay = None
        self.bytes_used = 0                      # relay traffic of the last proxy route (usage accounting)

    def up(self, route: str) -> bool:
        if route == "warp":
            self._proxy_off()
            return self.warp.on()
        self.warp.off()
        if route == "proxy" and self.proxy:
            from emu import proxy_relay
            import secrets
            fmt = self.proxy.get("sticky_fmt", "")
            sticky = fmt.format(secrets.token_hex(4)) if fmt else ""
            self.relay = proxy_relay.ProxyRelay(self.proxy["host"], self.proxy["port"],
                                                self.proxy["user"], self.proxy["pass"],
                                                sticky=sticky).start()
            verdict = self.relay.check()
            if verdict != "ok":
                self.log(f"proxy unusable ({verdict}) — skipping route")
                self._proxy_off()
                return False
            proxy_relay.attach(self.dev, self.relay.port)
            return True
        return route == "direct"

    def _proxy_off(self) -> None:
        if self.relay:
            from emu import proxy_relay
            proxy_relay.detach(self.dev)
            self.bytes_used += self.relay.bytes_used
            self.relay.stop()
            self.relay = None

    def down(self) -> None:
        self._proxy_off()
        self.warp.off()


LOCALES = {"ar": "ar-SA", "ru": "ru-RU"}


def prep(serial: str, route: str, log: Callable[[str], None],
         proxy: Optional[dict] = None, creator=None, lang: str = "ar"):
    """New identity + clean IG + route up. Returns (RouteSetup, rotate_info) or raises."""
    t0 = time.time()
    info = rotate(serial, log=log, clear_ig=False, locale=LOCALES.get(lang, "ar-SA"))
    dev = Device(serial)
    dev.ensure_up(log=log)
    if creator is not None:
        creator.hard_reset()
        creator.skip_clean = True
    rs = RouteSetup(dev, log, proxy)
    if not rs.up(route):
        raise RuntimeError(f"route {route} did not come up")
    log(f"prep done in {time.time() - t0:.0f}s ({route}, {info['brand']} {info['model']})")
    return rs, info


def attempt(serial: str, route: str, make_account: Callable[[], Dict[str, str]],
            code_fetcher_for: Callable[[str], Callable[[], str]], log: Callable[[str], None],
            art_root: str, proxy: Optional[dict] = None, lang: str = "ar",
            login_fetcher_for: Optional[Callable[[str], Callable[[], str]]] = None) -> Dict[str, str]:
    """One full try. Returns the creator result dict + {email, password, route, handle}."""
    acct = make_account()
    art_dir = os.path.join(art_root, f"igv2_{lang}_{int(time.time())}")
    if lang == "ru":
        from emu.igv2_ru import RussianCreator as Creator
    else:
        from emu.igv2_ar import ArabicCreator as Creator
    creator = Creator(serial, log=log, art_dir=art_dir)
    rs = None
    try:
        rs, info = prep(serial, route, log, proxy=proxy, creator=creator, lang=lang)
        log(f"account: {acct['email']} | @{acct['username']} | {acct['password']}")   # recoverable if a run dies
        extra = {"login_code_fetcher": login_fetcher_for(acct["email"])} if (lang == "ru" and login_fetcher_for) else {}
        res = creator.run(acct["email"], acct["password"], acct["display"], acct["username"],
                          code_fetcher=code_fetcher_for(acct["email"]), **extra)
        res.update(email=acct["email"], password=acct["password"], route=route, display=acct["display"],
                   handle=res.get("handle") or acct["username"], model=info["model"],
                   via=res.get("via") or "app", lang=lang)
        # "under verification" (appeal / no app token): the account EXISTS and the app is logged
        # in. Do the browser login + in-app approval NOW — same device, same proxy IP, before any
        # rotation — then read the cookies from the browser.
        if res.get("status") in ("appeal", "no_cookie") and not res.get("skip_verify"):
            res = verify_in_browser(serial, acct, res, log)
        return res
    finally:
        if rs is not None:
            rs.down()
        if proxy and proxy.get("id"):
            try:
                from emu import proxy_pool
                status = (locals().get("res") or {}).get("status")
                outcome = ("banked" if status == "banked" else "phone" if status == "phone"
                           else "preblock" if status in ("preblock", "no_email_code") else "dead" if status else "crashed")
                proxy_pool.record(proxy["id"], outcome, rs.bytes_used if rs is not None else 0)
            except Exception as exc:  # noqa: BLE001
                log(f"proxy usage not recorded: {exc}")


def verify_in_browser(serial: str, acct: Dict[str, str], res: Dict[str, str],
                      log: Callable[[str], None]) -> Dict[str, str]:
    from emu import ar_browser
    try:
        got = ar_browser.login_and_export(Device(serial), acct["username"], acct["password"], log=log)
    except Exception as exc:  # noqa: BLE001
        log(f"browser verify failed: {exc}")
        res["detail"] = f"{res.get('detail', '')}; browser verify: {exc}"[:200]
        return res
    res.update(status="banked", cookie=got["cookie"], via="browser",
               detail=f"browser cookie {len(got['cookie'])} chars")
    return res
