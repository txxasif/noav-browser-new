#!/usr/bin/env python3
"""Create Insta 2FA — parallel PayGo native IG signup + 2FA worker.

One worker slot = one Telegram profile leased from the TG manager pool:
  PayGo  📱 Create Inst (2FA)
    -> bot-issued First name / Login / Password / Email
    -> Android Web Engine (Patchright):
       IG native email signup (bot email + Get-code OTP)
       -> Accounts Center 2FA -> "Check your email" solved with the bot's
          "📧 Get extra email code for 2FA" button
       -> Authentication app key -> submit key to bot -> one-time code on IG
       -> Account registered
Only PayGo is wired to this workspace (Taskly has no working native 2FA path).

Output protocol (read by server/routes-insta2fa.js):
  __EVENT__{"type": "...", ...}   structured events (same shape as worker.py)
  normal lines                    human logs
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
import time

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)
os.chdir(APP_DIR)

# The Android Web Engine backend is mandatory for this workspace.
os.environ.setdefault("META_BROWSER_ENGINE", "awe")
# Native 2FA tasks do not follow suggested profiles.
os.environ.setdefault("INSTA_NATIVE_FOLLOW", "0")

TASK_CANON = "insta_2fa"
TASK_LABEL = "📱 Create Inst (2FA)"
BOT_ID = "paygo"
# Instagram anti-bot / IP-block failures worth a NordVPN swap. Rotating only on
# these keeps normal task errors from moving the whole machine's tunnel.
IG_BLOCK_MARKERS = (
    "confirm you're human", "human checkpoint", "terms screen did not advance",
    "use_instrumented_renderer", "suspect automated", "phone wall",
    "mobile number required", "throttled", "try again later",
    "something went wrong", "automated queries", "429", "temporarily blocked",
    "access denied", "checkpoint",
)


def _emit(obj) -> None:
    try:
        print("__EVENT__" + json.dumps(obj, ensure_ascii=False), flush=True)
    except Exception:
        pass


def _log(msg: str) -> None:
    print(f"[insta2fa] {msg}", flush=True)


class FleetState:
    def __init__(self, target: int):
        self.lock = threading.Lock()
        self.done = 0
        self.failed = 0
        self.active = 0
        self.target = max(0, int(target or 0))
        self.stop = threading.Event()

    def stats(self) -> dict:
        return {"done": self.done, "failed": self.failed, "active": self.active,
                "target": self.target}


_PROXY_TRANSPORT_MARKERS = (
    "err_proxy_connection_failed", "err_tunnel_connection_failed",
    "err_proxy_auth", "407 proxy", "402 payment", "proxy connection",
)
_VPN_PREP_LOCK = threading.Lock()
_VPN_PREPARED = False
_WP_POOL = None


def _get_wp_pool():
    global _WP_POOL
    if _WP_POOL is None:
        from core.nord_wireproxy import WireproxyPool
        _WP_POOL = WireproxyPool(countries=("US", "CA"))
    return _WP_POOL


def _ensure_vpn_prepared(vpn_mod, log_fn) -> None:
    """Connect/prepare NordVPN lazily — ONLY when actually needed (e.g. once all
    global proxies are dead), never upfront while proxies are still alive."""
    global _VPN_PREPARED
    if _VPN_PREPARED or vpn_mod is None:
        return
    with _VPN_PREP_LOCK:
        if _VPN_PREPARED:
            return
        try:
            log_fn("initializing NordVPN fallback now…")
            vpn_mod.prepare(log=log_fn)
            _VPN_PREPARED = True
        except Exception as exc:  # noqa: BLE001
            log_fn(f"NordVPN lazy init failed: {exc}")


def _acquire_healthy_global_proxy(country: str, log_fn) -> tuple[str | None, str | None]:
    """Pick a healthy proxy from the Global Proxy Pool BEFORE leasing a TG account.

    - Runs a ~180-byte CONNECT pre-flight check.
    - Immediately marks any rejected/out-of-data/dead proxy as 'balance' | 'auth' | 'down'
      in emu.proxy_pool so no future worker ever wastes a cycle on it.
    - Loops through remaining usable proxies; returns (None, None) only when
      ALL proxies in the pool are exhausted (caller then falls back to VPN or direct).
    """
    try:
        from emu import proxy_pool as _gp
        from core.switch_proxy import normalize_proxy, preflight_proxy
    except Exception as exc:  # noqa: BLE001
        log_fn(f"global proxy import failed: {exc}")
        return None, None

    cc = (country or "").strip().upper()
    pick_cc = "" if cc in ("", "DEFAULT", "ORIGINAL", "ASIS", "RANDOM") else cc
    tried: list[str] = []
    for _ in range(30):
        row, wait_s = _gp.pick(exclude=tuple(tried), country=pick_cc)
        if not row or wait_s > 0:
            break
        pid = str(row["id"])
        tried.append(pid)
        raw = f"http://{row['user']}:{row['pass']}@{row['host']}:{row['port']}"
        url = normalize_proxy(raw, country=cc)
        if not url:
            _gp.mark_status(pid, "down")
            log_fn(f"proxy {pid} ({row['host']}:{row['port']}) invalid URL — marked down")
            continue
        ok, status, detail = preflight_proxy(url, timeout=8.0)
        if ok:
            if row.get("status") != "ok":
                _gp.mark_status(pid, "ok")
            return pid, url
        _gp.mark_status(pid, status)
        log_fn(f"proxy {pid} ({row['host']}:{row['port']}) rejected [{status}: {detail}] — marked dead, trying next…")
    return None, None


def _slot_thread(idx: int, args, state: FleetState, allowed_accounts) -> None:
    from run_native_cycle import run_native_cycle_once

    slot_id = 700 + idx
    vpn = None
    wp_mode = False
    if getattr(args, "nord_rotate", False):
        try:
            from core import nord_wireproxy as _nwp
            wp_ok, _wp_reason = _nwp.is_available()
            if wp_ok:
                wp_mode = True
                _log(f"slot {idx}: using isolated userspace NordVPN (wireproxy — laptop & MTProto untouched)")
            else:
                from core import vpn_rotate as _vpn
                vpn = _vpn
        except Exception as exc:
            _log(f"slot {idx}: NordVPN rotate import failed: {exc}")

    def vlog(m, _i=idx):
        _log(f"slot {_i}: {m}")

    while not state.stop.is_set():
        with state.lock:
            if state.target and state.done >= state.target:
                state.stop.set()
                break
            state.active += 1
        ok = False
        detail = ""
        vpn_entered = False
        wp_used = False
        stopped_run = False
        try:
            # 1. If proxy is ON, acquire a verified healthy proxy BEFORE leasing TG.
            #    Dead / out-of-quota proxies are marked permanently dead and skipped.
            #    If ALL proxies are exhausted: fall back to NordVPN (only if enabled),
            #    otherwise continue direct — NEVER stop the worker.
            chosen_proxy_id = None
            chosen_proxy = None
            proxy_metrics: dict = {}
            if getattr(args, "use_proxy", False):
                chosen_proxy_id, chosen_proxy = _acquire_healthy_global_proxy(
                    getattr(args, "proxy_country", "") or "", vlog
                )
                if not chosen_proxy:
                    if wp_mode:
                        vlog("all global proxies exhausted — falling back to isolated wireproxy NordVPN")
                    elif vpn is not None:
                        vlog("all global proxies exhausted — falling back to NordVPN")
                    else:
                        vlog("all global proxies exhausted (NordVPN off) — continuing direct")

            # 2a. Preferred: per-worker userspace wireproxy NordVPN (laptop/MTProto untouched).
            if wp_mode and not chosen_proxy:
                try:
                    wp_url, _wp_srv = _get_wp_pool().acquire_for_slot(
                        slot_id, country=getattr(args, "proxy_country", "") or "", log_fn=vlog
                    )
                    if wp_url:
                        chosen_proxy = wp_url
                        wp_used = True
                except Exception as exc:  # noqa: BLE001
                    _log(f"slot {idx}: wireproxy acquire failed: {exc}")

            # 2b. Legacy fallback: system-wide nordvpn CLI only if wireproxy is not configured.
            if not wp_mode and vpn is not None and not chosen_proxy:
                try:
                    _ensure_vpn_prepared(vpn, vlog)
                    vpn.enter_cycle(log=vlog)
                    vpn_entered = True
                except Exception as exc:  # noqa: BLE001
                    _log(f"slot {idx}: NordVPN enter_cycle failed: {exc}")

            # tg_task = insta_2fa -> tg_flows native -> ig_signup -> 2fa -> register
            ok, detail = run_native_cycle_once(
                slot_id=slot_id,
                is_headless=bool(args.headless),
                captcha_mode=args.captcha,
                stop_event=state.stop,
                tg_task=TASK_CANON,
                tg_bot=BOT_ID,
                allowed_accounts=allowed_accounts,
                proxy_url=chosen_proxy,
                disconnect_proxy_after_signup=bool(chosen_proxy) and not bool(getattr(args, "keep_proxy_full", False)),
                proxy_metrics=proxy_metrics,
            )
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, f"{type(exc).__name__}: {str(exc)[:200]}"
        finally:
            with state.lock:
                state.active = max(0, state.active - 1)
                if ok:
                    state.done += 1
                elif state.stop.is_set():
                    # Operator Stop / server shutdown tears down the browser
                    # mid-cycle — that is not a real task failure and must not
                    # inflate the Failed counter.
                    stopped_run = True
                else:
                    state.failed += 1
                st = state.stats()
                if state.target and state.done >= state.target:
                    state.stop.set()
                if vpn is not None and vpn_entered:
                    try:
                        vpn.finish_cycle(ok, "" if ok else str(detail), log=vlog)
                    except Exception as exc:  # noqa: BLE001
                        _log(f"slot {idx}: NordVPN finish_cycle failed: {exc}")
        _exit_tag = ""
        if proxy_metrics.get("exit_ip"):
            _exit_tag = f" [ip={proxy_metrics.get('exit_ip')} {proxy_metrics.get('exit_country')} {proxy_metrics.get('exit_tz')}]"
        _log(f"slot {idx} [{BOT_ID}] {'OK' if ok else ('STOPPED' if stopped_run else 'FAIL')}{_exit_tag}: {str(detail)[:200]}")
        # Report traffic, dead-status, & outcome back to the Global Proxy Pool
        if chosen_proxy_id and not stopped_run:
            try:
                from emu import proxy_pool as _gp
                low_d = str(detail or "").lower()
                up_err = str(proxy_metrics.get("upstream_error") or "")
                up_det = str(proxy_metrics.get("upstream_detail") or "")
                if up_err in ("balance", "auth", "down"):
                    _gp.mark_status(chosen_proxy_id, up_err)
                    vlog(f"proxy {chosen_proxy_id} failed mid-cycle [{up_err}: {up_det}] — marked dead permanently")
                    outcome = "dead"
                elif not ok and any(m in low_d for m in _PROXY_TRANSPORT_MARKERS):
                    _gp.mark_status(chosen_proxy_id, "down")
                    vlog(f"proxy {chosen_proxy_id} transport error — marked dead permanently")
                    outcome = "dead"
                elif ok:
                    outcome = "banked"
                elif any(m in low_d for m in IG_BLOCK_MARKERS):
                    outcome = "preblock"
                else:
                    outcome = "crashed"
                _gp.record(chosen_proxy_id, outcome, nbytes=int(proxy_metrics.get("proxied_bytes", 0)))
            except Exception:
                pass
        _emit({"type": "insta2fa_stats", "slot_id": slot_id, **st,
               "last_ok": bool(ok), "last_stopped": bool(stopped_run),
               "last_bot": BOT_ID, "last_detail": str(detail)[:200]})
        if wp_used and not ok:
            low = str(detail or "").lower()
            if any(m in low for m in IG_BLOCK_MARKERS):
                try:
                    _get_wp_pool().rotate_slot(slot_id, country=getattr(args, "proxy_country", "") or "", log_fn=vlog)
                except Exception as exc:  # noqa: BLE001
                    _log(f"slot {idx}: wireproxy rotate failed: {exc}")
        elif vpn is not None and not chosen_proxy and not ok:
            low = str(detail or "").lower()
            if any(m in low for m in IG_BLOCK_MARKERS):
                try:
                    if not vpn.swap_pending():
                        vpn.request_swap(f"Instagram block: {str(detail)[:90]}", log=vlog)
                except Exception as exc:  # noqa: BLE001
                    _log(f"slot {idx}: NordVPN request_swap failed: {exc}")
        if state.stop.is_set():
            break
        # Back off briefly when the pool gave us nothing / the task is not selectable.
        time.sleep(1.0 if not ok else 0.3)


def main() -> int:
    ap = argparse.ArgumentParser(description="Create Insta 2FA — parallel PayGo native IG signup + 2FA")
    ap.add_argument("--parallel", type=int, default=2, help="concurrent Telegram/IG worker slots")
    ap.add_argument("--target", type=int, default=0, help="successful accounts to create (0 = unlimited)")
    ap.add_argument("--accounts", default="", help="comma-separated TG pool ids to use (empty = all)")
    ap.add_argument("--headless", action="store_true", help="run the AWE browser headless")
    ap.add_argument("--captcha", default="extension", choices=("extension", "audio"))
    ap.add_argument("--nord-rotate", action="store_true",
                    help="rotate NordVPN between USA and Canada on Instagram IP blocks")
    ap.add_argument("--use-proxy", action="store_true",
                    help="use saved Insta2FA proxy pool for signup, then auto-disconnect after IG session")
    ap.add_argument("--proxy-country", default="DEFAULT",
                    help="proxy country code (DEFAULT, RANDOM, US, CA, GB, DE, FR, etc.)")
    ap.add_argument("--keep-proxy-full", action="store_true",
                    help="keep proxy connected through 2FA instead of disconnecting after clean feed")
    args = ap.parse_args()

    if args.nord_rotate:
        # Configure NordVPN env vars; only connect immediately if proxy mode is OFF.
        # When --use-proxy is ON, NordVPN stays disconnected until all proxies are dead
        # (_ensure_vpn_prepared() fires lazily on fallback).
        os.environ["NORD_ROTATE"] = "1"
        os.environ["VPN_PROVIDER"] = "nord"
        os.environ["VPN_COUNTRY"] = "US,CA"
        os.environ.setdefault("NORD_WEIGHT_CANADA", "13.75")
        if not args.use_proxy:
            try:
                from core import vpn_rotate
                _ensure_vpn_prepared(vpn_rotate, _log)
            except Exception as exc:  # noqa: BLE001
                _log(f"NordVPN rotate init failed: {exc}")
        else:
            _log("NordVPN fallback armed (standby — will only connect if all proxies die)")

    # Clean leases left by a dead worker (never touches live owners).
    try:
        from tg_accounts import tg_manager
        tg_manager.reset_all(skip_live_owners=True)
    except Exception as exc:
        _log(f"lease reset skipped: {exc}")

    allowed = [s.strip() for s in str(args.accounts or "").split(",") if s.strip()]
    allowed_accounts = allowed or None

    state = FleetState(args.target)

    def _on_signal(signum, _frame):
        _log(f"signal {signum} — finishing current leases then stopping")
        state.stop.set()

    try:
        signal.signal(signal.SIGTERM, _on_signal)
        signal.signal(signal.SIGINT, _on_signal)
    except Exception:
        pass

    n = max(1, min(20, int(args.parallel or 1)))
    gp_summary = {}
    if args.use_proxy:
        try:
            from emu import proxy_pool as _gp
            gp_summary = _gp.summary()
        except Exception:
            gp_summary = {}
        if not gp_summary.get("usable"):
            _log("WARNING: --use-proxy enabled but Global Proxy Pool has 0 usable proxies — running direct")
    pool_note = ",".join(allowed) if allowed else "all"
    _log(f"start parallel={n} target={args.target} paygo accounts={pool_note} headless={args.headless} "
         f"nord_rotate={bool(args.nord_rotate)} use_proxy={bool(args.use_proxy)} "
         f"proxy_country={args.proxy_country} global_proxies={gp_summary.get('usable', 0)}/{gp_summary.get('proxies', 0)}")
    _emit({"type": "insta2fa_status", "running": True, "parallel": n,
           "target": args.target, "bot": BOT_ID, "headless": bool(args.headless),
           "accounts": allowed, "nord_rotate": bool(args.nord_rotate),
           "use_proxy": bool(args.use_proxy), "proxy_country": str(args.proxy_country or "DEFAULT")})
    _emit({"type": "insta2fa_stats", **state.stats()})

    threads = [threading.Thread(target=_slot_thread,
                                args=(i, args, state, allowed_accounts),
                                daemon=True, name=f"insta2fa-{i}") for i in range(n)]
    for t in threads:
        t.start()

    # Stop when target is reached or every slot has exited.
    while any(t.is_alive() for t in threads):
        if state.stop.is_set():
            break
        time.sleep(0.5)
    if state.stop.is_set():
        deadline = time.time() + 12
        while time.time() < deadline and any(t.is_alive() for t in threads):
            time.sleep(0.3)
    if _WP_POOL is not None:
        try:
            _WP_POOL.stop_all()
        except Exception:
            pass
    _log(f"end done={state.done} failed={state.failed}")
    _emit({"type": "insta2fa_status", "running": False, **state.stats()})
    return 0 if state.done > 0 or not state.target else 1


if __name__ == "__main__":
    sys.exit(main())
