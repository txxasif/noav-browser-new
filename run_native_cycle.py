#!/usr/bin/env python3
"""One-shot Taskly 2FA task cycle: lease TG -> Start -> bot email/name/login/
password -> IG NATIVE signup (email -> bot Get-code -> code -> details) ->
"Account Registered" -> Submitted.

Learned live 2026-09-28: the bot issues ALL registration data (the Email is
ordered async after Start; its 6-digit code comes ONLY from the bot's Get-code
key — the mailbox is bot-side). NO Meta account, NO temp mailbox.

The post-lease STEPS are data-driven by :mod:`tg_flows` (single source of
truth). For the ``native`` flow that is exactly::

    ig_signup -> register

Strict: first failure cancels the TG task, releases the lease, closes the
browser, and exits nonzero with the step in the message.
"""
from __future__ import annotations

import os
import re
import sys
import threading
import time

APP_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP_DIR)
os.chdir(APP_DIR)

try:
    from ai_config import run as _engine_run
    _engine_run._point_playwright_at_browsers()
except Exception:
    pass

from ai_config import SELFIE_PATH, emit_event  # noqa: E402
# NOTE: AISlotWorker is imported lazily inside run_native_cycle_once —
# worker.py (which defines it) lazily imports this module for the TG engine
# path, so a top-level import here would be circular.
from runner import MetaInstaRunner  # noqa: E402
from tg_accounts import tg_manager  # noqa: E402
from tg_flows import steps_of, step_label  # noqa: E402
from pipelines.telegram.tg_support import (  # noqa: E402
    _boot_bot,
    _clean_username,
    _is_tg_session_lost,
    _is_valid_ig_username,
    _make_tg_bot,
    _sanitize_name,
    IGDeadEnd,
)

NATIVE_TASK = "📱 Create Inst (2FA)"
NATIVE_FLOW = "native"
TASK_WINDOW = 420  # bot TTL; fail fast past it
EMAIL_WAIT = 75    # bot orders the mailbox async after Start ("Ordering email…")


def log(slot_id, m):
    print(f"[native:{slot_id}] {m}", flush=True)


def run_native_cycle_once(slot_id=92, worker_factory=None, is_headless=False,
                          captcha_mode="extension", mail_provider="mailtd",
                          stop_event=None, add_email=False,
                          tg_task=None, tg_bot="taskly", allowed_accounts=None,
                          proxy_url=None, disconnect_proxy_after_signup=True,
                          proxy_metrics=None):
    """Run ONE native Taskly-2FA cycle. Returns ``(ok, detail)``.

    ``add_email``/``mail_provider`` are accepted for call-site stability but
    IGNORED: the native flow has no mailbox of its own (email + code are
    bot-issued). Import-safe for ``worker.py`` (lazy ``AISlotWorker``
    import — no import cycle).
    """
    task = tg_task or NATIVE_TASK
    bot_id = str(tg_bot or "taskly")
    try:
        from tg_flows import resolve_steps as _resolve_steps
        flow_steps = _resolve_steps(bot_id, task)
    except Exception:
        flow_steps = ["ig_signup", "2fa", "register"]

    if worker_factory is None:
        from worker import AISlotWorker as _W
        worker_factory = _W

    def _stopped():
        try:
            return bool(stop_event and stop_event.is_set())
        except Exception:
            return False

    if _stopped():
        return False, "stopped"

    if add_email or (mail_provider or "mailtd") != "mailtd":
        log(slot_id, "[i] No local mailbox in the native flow (bot email+code) — "
                     "mail flags ignored.")

    worker = worker_factory(slot_id=slot_id, is_headless=is_headless)
    switch_proxy = None
    if proxy_url:
        try:
            from core.switch_proxy import SwitchableProxyBridge, mask_proxy
            switch_proxy = SwitchableProxyBridge(proxy_url)
            local_srv = switch_proxy.start()
            worker._override_proxy_cfg = {"server": local_srv}
            worker._switch_proxy = switch_proxy
            log(slot_id, f"[🌐] Proxy ON: {mask_proxy(proxy_url)} (via {local_srv}; auto-disconnect after IG session)")
        except Exception as _pe:
            log(slot_id, f"[⚠️] Switchable proxy init failed ({_pe}) — falling back to direct")
            switch_proxy = None
    runner = MetaInstaRunner(
        worker, twofa=False, telegram=False, tg_task=task,
        captcha_mode=captcha_mode, mail_provider="mailtd", target="telegram",
    )
    if os.path.exists(SELFIE_PATH):
        runner.selfie_path = SELFIE_PATH

    bot = None
    tg_acct = None
    lease_stop = None
    t0 = None
    ok = False
    rec_id = None

    def window_left():
        return TASK_WINDOW - (time.monotonic() - t0) if t0 else TASK_WINDOW

    def require_window(phase):
        left = window_left()
        log(slot_id, f"[TTL] {phase} — {max(0, int(left))}s left of ~{TASK_WINDOW}s")
        if left <= 0:
            raise RuntimeError(f"Bot task window exceeded before {phase}")

    def emit_step(stage, **extra):
        """Live worker-stage event for the Create Insta 2FA dashboard cards."""
        try:
            ev = {"type": "insta2fa_step", "pipeline": "insta2fa",
                  "slot_id": slot_id, "stage": stage, "ts": time.time()}
            if tg_acct:
                ev["tg"] = tg_acct.get("id") or ""
            ev.update(extra)
            emit_event(ev)
        except Exception:
            pass

    try:
        # -- Preamble: lease FIRST (no Meta in this flow) -----------------
        if _stopped():
            return False, "stopped"
        if not tg_manager.usable():
            raise RuntimeError("No logged-in Telegram profile available")
        emit_step("lease", detail="Leasing a free TG profile…")
        tg_acct = tg_manager.acquire(timeout=60, bot=bot_id,
                                     allowed_ids=allowed_accounts)
        if not tg_acct:
            raise RuntimeError("No Telegram profile slot available")
        log(slot_id, f"leased {tg_acct['id']}")
        emit_step("lease", tg=tg_acct["id"], detail=f"Leased {tg_acct['id']}")

        clog = lambda m, _id=tg_acct["id"]: print(f"[tg:{_id}:{bot_id}] {m}", flush=True)
        bot = _make_tg_bot(tg_acct, bot_id, is_headless, clog)
        ok_boot, msg_boot = _boot_bot(bot)
        if not ok_boot:
            raise RuntimeError(f"bot boot: {msg_boot}")

        lease_stop = threading.Event()
        lid = tg_acct["id"]

        def _beat(_stop=lease_stop, _lid=lid):
            while not _stop.wait(300):
                try:
                    tg_manager.heartbeat(_lid)
                except Exception:
                    break

        threading.Thread(target=_beat, daemon=True).start()

        # Fresh lease = any task still open in this chat is an ORPHAN from a
        # killed/previous run (the old worker is gone; the lease is exclusive).
        # The leftover ACTIVE prompt hides the task menu and reset/cancel refuse
        # it (invariant 23), so the cycle spins on "not available / had: main
        # menu". clear_orphan_task() is the explicit startup-only exception; it
        # still refuses report-received/under-review tasks.
        _clear = getattr(bot, "clear_orphan_task", None)
        if callable(_clear):
            try:
                _clear()
            except Exception:
                pass

        # Clear a possible orphan ACTIVE task (killed run) so choose_task
        # starts from a clean menu instead of talking into a dead task.
        try:
            bot.reset_to_main_menu()
        except Exception:
            pass
        try:
            bot.cancel_task()
        except Exception:
            pass
        if not bot.choose_task(task):
            _v = getattr(bot, "last_task_verdict", None) or "hidden"
            raise RuntimeError(f"Could not select {task} in {bot_id} [task_unavailable:{_v}]")
        emit_step("task", detail=f"Selected {task}")
        creds = bot.start_task() or {}
        t0 = time.monotonic()  # bot TTL anchor: counts from task Start
        login = _clean_username(creds.get("login") or "")
        email = str(creds.get("email") or "").strip("`_* ")
        if not email:
            # The mailbox is ordered ASYNC ("Ordering email, please wait…"):
            # creds can arrive first, Email: follows in another message
            # (observed live 2026-09-28). Wait for it, don't re-Start.
            clog("no Email: in first creds — waiting for the follow-up email message…")
            emit_event({"type": "slot_event", "slot_id": slot_id, "status": "waiting_email",
                        "detail": "Bot is ordering the mailbox (up to ~75s) — do NOT press Stop."})
            dl = time.time() + EMAIL_WAIT
            _beat = time.time()
            while time.time() < dl and not email:
                time.sleep(2)
                if time.time() - _beat >= 12:
                    _beat = time.time()
                    left = max(0, int(dl - time.time()))
                    clog(f"still waiting for bot email… {left}s left (bot orders it async after Start)")
                try:
                    texts = bot._call("_recent_texts", n=6)
                except Exception:
                    texts = []
                for t in texts or []:
                    m = re.search(r"Email:\s*(\S+)", t or "", re.I)
                    if m:
                        email = m.group(1).strip("`_* ")
                        break
            clog(f"email wait done: {email!r}")
        if not (login and _is_valid_ig_username(login) and creds.get("password") and email):
            raise RuntimeError(f"{bot_id} returned no usable credentials+email")
        creds["login"] = login
        creds["email"] = email
        cname = _sanitize_name(creds.get("first_name") or "")
        clog(f"creds: name='{creds.get('first_name')}' login='{login}' email='{email}'")
        emit_step("creds", login=login, email=email,
                  detail=f"Bot issued @{login}")
        runner.tg_creds = creds
        runner.new_username = login
        runner.new_password = creds["password"]
        runner.email = email
        runner.username = login
        runner.password = creds["password"]
        if cname:
            runner.name = cname
        runner.tg_id = tg_acct["id"]
        runner.tg_bot = bot_id
        import random as _rnd
        runner.dob_year, runner.dob_month, runner.dob_day = (
            str(_rnd.randint(1992, 2001)), str(_rnd.randint(1, 12)), str(_rnd.randint(1, 28)))

        # -- Browser (no mail tab, no Meta) --------------------------------
        emit_event({"type": "slot_event", "slot_id": slot_id, "status": "launching",
                    "detail": "Native cycle: launching browser (no Meta)…"})
        emit_step("browser", detail="Launching Android Web Engine…")
        runner._install_screenshot_hooks()
        runner._launch()

        # -- Flow steps (data-driven via tg_flows) -------------------------
        def _step_ig_signup(ctx):
            emit_event({"type": "slot_event", "slot_id": slot_id, "status": "onboarding",
                        "detail": f"IG native signup with bot email ({login})…"})
            require_window("native signup")
            emit_step("signup", detail="Creating Instagram account…")

            def _code():
                emit_step("signup", detail="Fetching Instagram email code from bot…")
                c = bot.request_email_code(timeout=45)
                emit_step("signup", detail="Instagram email code received")
                return c

            live_user = runner.ig_signup_native(
                email, creds.get("first_name") or runner.name, login,
                creds["password"], request_code=_code, max_codes=3,
                dob=(int(runner.dob_year), int(runner.dob_month), int(runner.dob_day)))
            if live_user and live_user.strip().lower() != login.strip().lower():
                raise RuntimeError(
                    f"IG live username {live_user!r} != bot login {login!r} — "
                    "report would be REJECTED, refusing to submit")
            runner.ig_username = login
            runner.new_username = login
            ctx["live_user"] = live_user or login
            try:
                page = runner._ig_tab()
                if runner._has_human_check(page):
                    log(slot_id, "[🛡️] Instagram 'Confirm you're human' checkpoint detected — dead end; exiting immediately.")
                    raise IGDeadEnd(f"Instagram human checkpoint ({page.url}) — dead end")
            except IGDeadEnd:
                raise
            except Exception:
                pass
            # Only disconnect the proxy AFTER the feed is live AND verified clean
            # (no __coig_ufac=1 / human checkpoint) — never mid-redirect at "I agree".
            # Set AWE_KEEP_PROXY_FULL=1 to keep proxy active through 2FA too.
            _keep_full = os.environ.get("AWE_KEEP_PROXY_FULL", "0").strip().lower() in ("1", "true", "yes", "on")
            if switch_proxy is not None and disconnect_proxy_after_signup and not _keep_full and switch_proxy.using_upstream:
                try:
                    _ck_names = {c.get("name") for c in runner.w.context.cookies()}
                except Exception:
                    _ck_names = set()
                if "sessionid" in _ck_names:
                    used_mb = switch_proxy.disconnect_upstream()
                    log(slot_id, f"[💸] IG feed verified clean (no ufac/checkpoint) — proxy disconnected (used {used_mb:.2f} MB); continuing direct for 2FA!")
                    emit_step("signup", detail=f"Feed clean — proxy off ({used_mb:.2f} MB used), 2FA direct")

        def _step_2fa(ctx):
            emit_event({"type": "slot_event", "slot_id": slot_id, "status": "twofa",
                        "detail": "Instagram 2FA setup + TG submit…"})
            require_window("2FA submit")
            emit_step("2fa", detail="Opening Accounts Center 2FA…")
            # Accounts Center asks "Check your email — Enter the code we sent to
            # <bot email>" BEFORE showing the Authentication-app key. No local
            # mailbox exists for these native tasks (the bot owns the inbox), so
            # hook Accounts Center's email-challenge solver to the bot's
            # "📧 Get extra email code for 2FA" button (verified live on PayGo
            # 2026-12-19: the bot answers "Requesting the code from email…" then
            # sends the 8-digit code). Same hook works for Taskly's 2FA screen.
            if hasattr(bot, "request_extra_email_code"):
                def _bot_extra_email_code(*_args, **_kwargs):
                    emit_step("2fa_mail", detail="Requesting extra 2FA email code from bot…")
                    left = window_left()
                    if left <= 45:
                        raise IGDeadEnd(
                            f"bot task window nearly over ({max(0, int(left))}s) before 2FA email code"
                        )
                    # PayGo says "wait up to 2 minutes"; cap the wait to the
                    # remaining bot TTL so a late mailbox answer cannot push
                    # the cycle past the task-cancel point. Keep ~70 s for
                    # submit_2fa_key + confirming the one-time code.
                    wait = max(30.0, min(150.0, left - 70.0))
                    try:
                        return bot.request_extra_email_code(timeout=wait)
                    except TypeError:
                        return bot.request_extra_email_code()
                    except RuntimeError as exc:
                        msg = str(exc)
                        if msg.startswith(("bot_task_expired", "bot_2fa_prompt_missing")):
                            # Propagate as IGDeadEnd: AC's fetch_code handler
                            # re-raises it instead of retrying an expired task.
                            raise IGDeadEnd(msg) from exc
                        raise
                runner.fetch_code = _bot_extra_email_code
            try:
                # Let the 2FA page loops (direct entry retries / section walk)
                # abort before PayGo's task TTL instead of hammering an
                # expired bot keyboard for minutes.
                runner._2fa_deadline = time.monotonic() + max(5.0, window_left() - 55.0)
            except Exception:
                pass
            secret = runner.ig_2fa_begin()
            if not secret:
                raise RuntimeError("Could not retrieve 2FA secret key from Instagram")
            emit_step("2fa_key", detail="2FA key captured; submitting to bot…")
            code = bot.submit_2fa_key(secret, allow_local_fallback=False)
            if not code:
                raise RuntimeError(f"{bot.bot_name} did not return OTP code for 2FA key")
            log(slot_id, f"Received OTP from {bot.bot_name}; confirming on IG…")
            emit_step("confirm", detail="Confirming OTP on Instagram…")
            if not runner.ig_2fa_confirm(code):
                raise RuntimeError("Instagram rejected the 2FA code")
            emit_step("confirm", detail="2FA enabled on Instagram")

        def _step_register(ctx):
            nonlocal ok, rec_id
            emit_event({"type": "slot_event", "slot_id": slot_id, "status": "twofa",
                        "detail": "Confirming Account Registered with TasklyBot…"})
            require_window("register confirm")
            emit_step("register", detail="Confirming Account registered with bot…")
            submitted = bot.mark_registered()
            if not submitted:
                log(slot_id, "register receipt not seen — one more tap…")
                submitted = bot.mark_registered()
            if not submitted:
                raise RuntimeError("Taskly registration not confirmed — not recording Submitted")
            runner.tg_submitted = submitted
            from tg_stats import record_submission
            rec_id = f"tg_{int(time.time()*1000)}"
            record_submission(bot_id or "taskly")
            runner.last_record_id = rec_id
            emit_event({"type": "account_submitted", "pipeline": "telegram",
                        "tg_account": tg_acct["id"], "tg_bot": bot_id,
                        "account_id": rec_id})
            log(slot_id, f"SUBMITTED ({rec_id})")
            emit_step("done", ok=True, detail=f"Submitted {rec_id}")
            ok = True

        _STEPS = {
            "ig_signup": _step_ig_signup,
            "2fa": _step_2fa,
            "register": _step_register,
        }
        ctx = {}
        for _step in flow_steps:
            require_window(step_label(_step))
            _fn = _STEPS.get(_step)
            if _fn is None:
                raise RuntimeError(
                    f"flow for {bot_id}/{task!r}: step '{_step}' has no implementation")
            _fn(ctx)
        return True, rec_id

    except Exception as exc:
        detail = str(exc)
        log(slot_id, f"FAILED: {exc}")
        emit_step("error", ok=False, detail=detail[:240])
        emit_event({"type": "slot_event", "slot_id": slot_id, "status": "error",
                    "detail": f"Native cycle error: {exc}"})
        if bot is not None:
            try:
                bot.cancel_task()
            except Exception:
                pass
        return False, detail
    finally:
        try:
            if lease_stop is not None:
                lease_stop.set()
        except Exception:
            pass
        if bot is not None:
            try:
                bot.close(ok=ok)
            except Exception:
                pass
        # Close the Telegram session BEFORE returning the profile to the pool.
        # Releasing first let another slot lease the same TG id and enqueue a
        # command on the warm owner before this cycle's close ran — the close
        # then disconnected the NEW cycle mid-task, or two cycles overlapped
        # on one auth key (Telethon "Server replied with a wrong session ID"
        # flood, observed 2026-12-20).
        if tg_acct:
            try:
                tg_manager.release(tg_acct["id"], ok=ok,
                                   account_id=rec_id if ok else None)
            except Exception:
                pass
        try:
            runner.finish()
        except Exception:
            pass
        if switch_proxy is not None:
            try:
                _g = getattr(runner, "_awe_geo", None) or {}
                if isinstance(proxy_metrics, dict):
                    proxy_metrics["proxied_bytes"] = int(switch_proxy.proxied_bytes)
                    proxy_metrics["direct_bytes"] = int(switch_proxy.direct_bytes)
                    proxy_metrics["upstream_error"] = str(switch_proxy.last_upstream_error or "")
                    proxy_metrics["upstream_detail"] = str(switch_proxy.last_upstream_detail or "")
                    proxy_metrics["upstream_failures"] = int(switch_proxy.upstream_failures or 0)
                    proxy_metrics["exit_ip"] = str(_g.get("ip") or "")
                    proxy_metrics["exit_country"] = str(_g.get("country") or "")
                    proxy_metrics["exit_tz"] = str(_g.get("timezone") or "")
            except Exception:
                pass
            try:
                switch_proxy.stop()
            except Exception:
                pass
        try:
            worker._cleanup_browser_resources()
        except Exception:
            pass


def main():
    import argparse
    ap = argparse.ArgumentParser(description="One-shot Taskly 2FA native task cycle")
    ap.add_argument("--slot", type=int, default=92)
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--captcha", default="extension", choices=("extension", "audio"))
    ap.add_argument("--task", default=NATIVE_TASK,
                    help='task label, e.g. "📱 Create Inst (2FA)"')
    ap.add_argument("--bot", default="taskly", help="bot id (taskly)")
    args = ap.parse_args()
    ok, _detail = run_native_cycle_once(
        slot_id=args.slot, is_headless=args.headless,
        captcha_mode=args.captcha, tg_task=args.task, tg_bot=args.bot)
    return ok


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
