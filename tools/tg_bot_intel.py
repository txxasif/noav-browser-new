#!/usr/bin/env python3
r"""tg_bot_intel.py — cheap read-only fingerprint of a Telegram bot before you wire it in.

Why
---
``tg_task_probe.py`` sends /start and walks the menu — that is the ground truth
but it costs a message to an unknown bot from a real session (spam signals,
and some operators ban first / log later).  Most of the answer is available
for free: ``ResolveUsername`` returns the bot's public ``about`` text, which in
this niche nearly always contains the task list and the payout rates
("📱 Create Inst (2FA) $0.022", "Gmail $0.15", "OTP $0.05").

What it prints per handle
-------------------------
    @handle  title | verified | description
    rates:   [(label, money)]        <- parsed from about + recent messages
    verdict: TASK_BOT | MARKETPLACE | UNKNOWN | DEAD

``--start`` additionally sends /start (opt-in, rate-limited) and dumps the
returned buttons — same signal as tg_task_probe but without the ledger writes.

Usage
-----
    .venv/bin/python tools/tg_bot_intel.py --session tg_1 @KingdoriaBot @Foo_bot
    .venv/bin/python tools/tg_bot_intel.py --session tg_1 --from-scan data/tg_task_scan_full.json
    .venv/bin/python tools/tg_bot_intel.py --session tg_1 @Foo_bot --start
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from telethon import TelegramClient          # noqa: E402
from telethon.tl import functions, types     # noqa: E402
from telethon import errors                  # noqa: E402

API_ID = 34865374
API_HASH = "872a5c7f57aff3defe149a39aed29897"
SESS = ROOT / "data" / "tg_sessions"

RATE_RE = re.compile(
    r"(?P<label>[^\n$৳₽]{3,60}?)\s*[:(–-]?\s*(?P<cur>[$৳₽])\s?(?P<amt>\d+[.,]?\d*)")
TASK_HINT = re.compile(
    r"(task|задани|тапсырма|topshiriq|create|созда|регистр|sign[\s-]?up|register|"
    r"inst|tiktok|gmail|otp|cookie|2fa|acc)", re.I)
MKT_HINT = re.compile(r"(shop|магазин|store|market|buy|sell|продаж|оптом|bulk)", re.I)


def parse_rates(text: str):
    out = []
    for m in RATE_RE.finditer(text or ""):
        label = re.sub(r"\s+", " ", m.group("label")).strip(" :•-–")
        if len(label) < 3:
            continue
        out.append((label[-60:], f"{m.group('cur')}{m.group('amt').replace(',', '.')}"))
    return out[:25]


async def one(client, handle: str, do_start: bool):
    h = handle.lstrip("@")
    rec = {"handle": "@" + h}
    try:
        full = await client(functions.users.GetFullUserRequest(h))
        user, fu = full.users[0], full.full_user
        rec.update(
            title=" ".join(filter(None, [user.first_name, user.last_name])),
            bot=bool(user.bot),
            verified=bool(user.verified),
            fake=bool(user.fake),
            about=fu.about or "",
        )
        extra = []
        if getattr(fu, "bot_info", None):
            extra.append(getattr(fu.bot_info, "description", "") or "")
            extra.append(getattr(fu.bot_info, "about", "") or "")
        rec["desc"] = "\n".join(x for x in extra if x)
    except Exception as e:                                    # noqa: BLE001
        rec["error"] = f"{type(e).__name__}: {e}"
        return rec

    blob = (rec.get("about", "") + "\n" + rec.get("desc", ""))
    rec["rates"] = parse_rates(blob)
    if rec.get("rates") and TASK_HINT.search(blob):
        rec["verdict"] = "TASK_BOT"
    elif MKT_HINT.search(blob):
        rec["verdict"] = "MARKETPLACE"
    elif TASK_HINT.search(blob):
        rec["verdict"] = "UNKNOWN(tasky)"
    else:
        rec["verdict"] = "UNKNOWN"

    if do_start:
        try:
            ent = await client.get_entity(h)
            async with client.conversation(ent, timeout=20) as conv:
                await conv.send_message("/start")
                msg = await conv.get_response()
                btns = []
                if msg.reply_markup and getattr(msg.reply_markup, "rows", None):
                    btns = [b.text for r in msg.reply_markup.rows for b in r.buttons]
                rec["menu_text"] = (msg.message or "")[:600]
                rec["menu_buttons"] = btns
                blob2 = rec["menu_text"] + " " + " ".join(btns)
                rec["rates"] = (rec["rates"] + parse_rates(blob2))[:40]
                if any(re.search(r"(task|задани|create|inst|tiktok|gmail|otp)", b, re.I)
                       for b in btns):
                    rec["verdict"] = "TASK_BOT"
        except Exception as e:                                # noqa: BLE001
            rec["start_error"] = f"{type(e).__name__}: {e}"
        await asyncio.sleep(4)
    return rec


async def run(a):
    client = TelegramClient(str(SESS / f"{a.session}.session"), API_ID, API_HASH,
                            device_model="Samsung SM-G991B", system_version="SDK 33")
    await client.connect()
    if not await client.is_user_authorized():
        sys.exit("session not authorized")

    handles = list(a.handles or [])
    if a.from_scan:
        for r in json.load(open(a.from_scan, encoding="utf-8")):
            for b in r.get("bots", []):
                handles.append("@" + b)
    seen, uniq = set(), []
    for h in handles:
        k = h.lower().lstrip("@")
        if k not in seen:
            seen.add(k)
            uniq.append(h)

    print(f"[intel] {len(uniq)} handles, start={a.start}", file=sys.stderr)
    out = []
    for h in uniq:
        rec = await one(client, h, a.start)
        out.append(rec)
        print(json.dumps(rec, ensure_ascii=False))
        await asyncio.sleep(a.pause)
    if a.out:
        json.dump(out, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    await client.disconnect()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("handles", nargs="*")
    p.add_argument("--session", default="tg_1")
    p.add_argument("--from-scan")
    p.add_argument("--start", action="store_true")
    p.add_argument("--pause", type=float, default=2.0)
    p.add_argument("--out")
    a = p.parse_args()
    asyncio.run(run(a))


if __name__ == "__main__":
    main()
