#!/usr/bin/env python3
"""horizon_lab.py — turn EXISTING Meta-list accounts into Meta Horizon profiles.

Per account: restore its saved Meta session (data/sessions/<id>_meta.json) in a fresh mobile browser
context (the account's own device UA), run core.horizon.connect_horizon, then flag the record
(horizon_connected / horizon_username). No password is typed — the saved session logs in.

Protocol: `__EVENT__` JSON lines for the dashboard (route horizon), plain lines are log text.
Exit: 0 done, 1 fatal.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import sys
import threading
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

DEFAULT_UA = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0.0.0 Mobile Safari/537.36")


_lock = threading.Lock()


def emit(obj: dict) -> None:
    with _lock:
        print("__EVENT__" + json.dumps(obj), flush=True)


def candidates(ids: list, count: int) -> list:
    """Meta-list accounts (MetaCreated, saved session on disk) that have no Horizon profile yet."""
    import store
    out = []
    for a in store.list_all():
        if str(a.get("status")) != "MetaCreated" or not a.get("email") or a.get("horizon_connected"):
            continue
        if ids and a["id"] not in ids:
            continue
        sf = a.get("session_file") or ""
        if not sf or not os.path.exists(sf):
            continue
        out.append(a)
    out.sort(key=lambda a: str(a.get("created_at") or ""), reverse=True)     # newest first
    return out if ids or not count else out[:count]


def run_account(pw, a: dict, headless: bool) -> dict:
    from core.horizon import connect_horizon
    cookies = (json.load(open(a["session_file"], encoding="utf-8")) or {}).get("cookies") or []
    ua = a.get("device_ua") or DEFAULT_UA
    browser = pw.chromium.launch(headless=headless, args=["--disable-blink-features=AutomationControlled"])
    try:
        ctx = browser.new_context(user_agent=ua, viewport={"width": 412, "height": 860}, device_scale_factor=2.6,
                                  is_mobile=True, has_touch=True, locale="en-US")
        ctx.add_cookies(cookies)
        page = ctx.new_page()
        return connect_horizon(page, a.get("name") or "", log=lambda m: print(f"[horizon:{a['id']}] {m}", flush=True))
    finally:
        try:
            browser.close()
        except Exception:
            pass


class Feed:
    """Hands out the next account to whichever worker is free. With no explicit ids it never runs dry:
    when the list is exhausted it rescans (new accounts keep arriving) until the process is stopped."""

    def __init__(self, ids: list):
        self.ids = ids
        self.seen: set = set()
        self.lock = threading.Lock()
        self.pending: list = []
        self.n = 0

    def next(self):
        while True:
            with self.lock:
                if not self.pending:
                    self.pending = [a for a in candidates(self.ids, 0) if a["id"] not in self.seen]
                if self.pending:
                    a = self.pending.pop(0)
                    self.seen.add(a["id"])
                    self.n += 1
                    return self.n, a
                if self.ids:                          # explicit selection: done when it is done
                    return None
            time.sleep(20)                            # nothing left right now — wait for new accounts


def worker(feed: "Feed", headless: bool, res: dict) -> None:
    """One worker = its own Playwright; a fresh browser per account, forever (until stopped)."""
    import store
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        while True:
            nxt = feed.next()
            if nxt is None:
                return
            i, a = nxt
            emit({"type": "horizon_event", "kind": "account", "id": a["id"], "email": a["email"], "n": i})
            try:
                info = run_account(pw, a, headless)
            except Exception as exc:  # noqa: BLE001
                info = {"status": "failed", "note": str(exc)[:160]}
            ok = info.get("status") == "connected"
            if ok:
                res["done"] += 1
                store.set_extra(a["id"], {"horizon_connected": True, "horizon_username": info.get("username", ""),
                                          "horizon_connected_at": int(time.time())})
            else:
                store.set_extra(a["id"], {"horizon_status": info.get("note") or "failed"})
            with _lock:
                print(f"[horizon] {a['email']}: {'connected @' + info.get('username', '') if ok else 'failed ' + str(info.get('note', ''))}", flush=True)
            emit({"type": "horizon_event", "kind": "result", "id": a["id"], "ok": ok, "username": info.get("username", ""),
                  "note": info.get("note", "")})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", default="")
    ap.add_argument("--workers", type=int, default=5)       # accounts running at the same time
    ap.add_argument("--headless", action="store_true")
    args = ap.parse_args()
    ids = [x for x in args.ids.split(",") if x]
    try:
        import store  # noqa: F401
        import playwright  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        print(f"[horizon] fatal: {exc}", flush=True)
        return 1
    workers = max(1, min(args.workers, 10))
    print(f"[horizon] {workers} account(s) at a time" + (f", {len(ids)} selected" if ids else ", runs until stopped") + ".", flush=True)
    emit({"type": "horizon_event", "kind": "start"})
    feed = Feed(ids)
    res = {"done": 0}
    threads = [threading.Thread(target=worker, args=(feed, args.headless, res), daemon=True) for _ in range(workers)]
    for t in threads:
        t.start()
        time.sleep(1.5)                                   # stagger launches
    for t in threads:
        t.join()
    print(f"[horizon] done: {res['done']} connected.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
