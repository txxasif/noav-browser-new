#!/usr/bin/env python3
r"""tg_task_scanner.py — discover NEW Telegram task-bot ecosystems (read-only).

Why
---
The task-bot niche moves: a bot gets banned, the operator relaunches under a
look-alike handle (@tasklyBux_bot -> @Taskl1_bot), a new payout bot appears,
a whole language region (RU/BN/AR) has its own supply chain.  Sitting on three
hardcoded bots in ``ai_config.TG_BOTS`` means you find out months late.

What it does (never sends anything, never joins anything)
---------------------------------------------------------
1. ``contacts.SearchRequest`` — global Telegram search for public channels /
   groups matching payment vocabulary in EN / RU / BN / AR / HI.
2. For every public channel found, pulls the last N messages
   (``channels.GetHistoryRequest``) and scores them:
     - bot handles          @(\w+_?bot)
     - payment signals      $0.0x, ৳, ₽, "оплата", "payout", "per account"
     - task vocabulary      "создай аккаунт", "create insta", "задание", "task"
3. Emits one JSON line per candidate to stdout + ``data/tg_task_scan.json``:
     {"channel": "@x", "title": ..., "score": N, "bots": [...],
      "samples": ["...message text...", ...]}

Then probe each discovered bot with the normal stack:
    python tg_task_probe.py --bot @handle      # menu + task list
    python worker.py --tg-bot <id>  ...        # after adding it to ai_config

Usage
-----
    .venv/bin/python tools/tg_task_scanner.py --session tg_1
    .venv/bin/python tools/tg_task_scanner.py --session tg_1 --terms "оплата аккаунт" ...
    .venv/bin/python tools/tg_task_scanner.py --session tg_1 --depth 120 --out data/scan2.json

Read-only guarantees: no ``send_message``, no ``join``, no ``SubscribeRequest``.
Only search + history on already-public channels.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from telethon import TelegramClient                              # noqa: E402
from telethon.tl import functions, types                         # noqa: E402

API_ID = 34865374
API_HASH = "872a5c7f57aff3defe149a39aed29897"
SESS = ROOT / "data" / "tg_sessions"
OUT = ROOT / "data" / "tg_task_scan.json"

# --- signal vocabulary ------------------------------------------------------
DEFAULT_TERMS = [
    # RU (the largest supply side for this niche)
    "оплата за аккаунт", "задания бот оплата", "аккаунты instagram оптом",
    "регистрация аккаунтов оплата", "приём смс оплата", "сдать аккаунт",
    "заработок на аккаунтах", "аккаунты tiktok оптом",
    # EN
    "create account task pay", "account creation payout bot",
    "sms otp payment", "account farm jobs", "instagram account supplier",
    # BN / HI (Bangladesh / India supply side — closest to your own operation)
    "একাউন্ট বিক্রি", "টাকা ইনকাম বট", "अकाउंट बेचना",
    # AR
    "حسابات انستقرام للبيع",
]

BOT_RE = re.compile(r"@([A-Za-z][A-Za-z0-9_]{4,31}[Bb]ot)\b")
MONEY_RE = re.compile(
    r"(\$\s?0?[.,]\d{2,4}|\d+[.,]\d{2}\s?\$|৳\s?\d+|₽\s?\d+|\d+\s?₽|"
    r"per\s+acc|за\s+аккаунт|per\s+otp|за\s+смс)", re.I)
TASK_RE = re.compile(
    r"(созда|регистрац|зарегистр|create|sign[\s-]?up|register|аккаунт|account|"
    r"task|задани|otp|код|sms|смс|cookie|2fa)", re.I)
TARGET_RE = re.compile(
    r"(instagram|инстаг|insta|tiktok|тикток|facebook|фейсбук|gmail|google|"
    r"twitter|x\.com|whatsapp|telegram|telega|youtube|tinder|discord|snapchat|"
    r"авито|vinted|paypal|binance|bybit)", re.I)


def norm(t: str) -> str:
    return (t or "").lower().replace("ё", "е")


def score_text(txt: str):
    """(score, bots, money_hits) for one message body."""
    if not txt:
        return 0, [], []
    n = norm(txt)
    s = 0
    bots = set(BOT_RE.findall(txt))
    money = MONEY_RE.findall(txt)
    if bots:
        s += 3
    if money:
        s += 3
    if TASK_RE.search(n):
        s += 1
    if TARGET_RE.search(n):
        s += 2
    # strong combos: money + target + task
    if money and TARGET_RE.search(n) and TASK_RE.search(n):
        s += 4
    return s, sorted(bots), money


async def run(args):
    sess_file = str(SESS / f"{args.session}.session")
    if not os.path.exists(sess_file):
        sys.exit(f"no session: {sess_file}")
    client = TelegramClient(sess_file, API_ID, API_HASH,
                            device_model="Samsung SM-G991B", system_version="SDK 33")
    await client.connect()
    if not await client.is_user_authorized():
        sys.exit("session not authorized")

    terms = args.terms or DEFAULT_TERMS
    seen_peers: dict[str, dict] = {}
    print(f"[scan] {len(terms)} terms, depth={args.depth}", file=sys.stderr)

    for i, q in enumerate(terms):
        try:
            res = await client(functions.contacts.SearchRequest(q=q, limit=args.limit))
        except Exception as e:                                    # noqa: BLE001
            print(f"[term] {q!r} search failed: {type(e).__name__}: {e}", file=sys.stderr)
            await asyncio.sleep(3)
            continue
        chats = list(getattr(res, "chats", []) or [])
        print(f"[term] {q!r} -> {len(chats)} chats", file=sys.stderr)
        for ch in chats:
            uname = getattr(ch, "username", None)
            if not uname or getattr(ch, "bot", False):
                continue
            if uname in seen_peers:
                seen_peers[uname]["terms"].append(q)
                continue
            seen_peers[uname] = {
                "channel": "@" + uname,
                "title": getattr(ch, "title", "") or "",
                "id": getattr(ch, "id", None),
                "megagroup": bool(getattr(ch, "megagroup", False)),
                "broadcast": bool(getattr(ch, "broadcast", False)),
                "participants": getattr(ch, "participants_count", None),
                "terms": [q],
                "score": 0, "bots": [], "samples": [], "n_msgs": 0,
                "entity": ch,
            }
        await asyncio.sleep(args.pause)

    # --- history pass -------------------------------------------------------
    out = []
    for uname, rec in seen_peers.items():
        ent = rec.pop("entity")
        total, bots, samples = 0, set(), []
        try:
            async for m in client.iter_messages(ent, limit=args.depth):
                txt = m.message or ""
                if not txt:
                    continue
                total += 1
                sc, b, _money = score_text(txt)
                if b:
                    bots.update(b)
                if sc >= 6 and len(samples) < 5:
                    samples.append(txt.replace("\n", " ")[:300])
                rec["score"] += min(sc, 8)
        except Exception as e:                                    # noqa: BLE001
            if args.verbose:
                print(f"[hist] {uname}: {type(e).__name__}: {e}", file=sys.stderr)
        rec["n_msgs"] = total
        rec["bots"] = sorted(bots)
        rec["samples"] = samples
        if rec["score"] or bots:
            out.append(rec)
        await asyncio.sleep(0.6)

    out.sort(key=lambda r: (-r["score"], -(r["participants"] or 0)))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    for r in out:
        line = {k: v for k, v in r.items() if k != "terms" or True}
        print(json.dumps(line, ensure_ascii=False))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"[scan] wrote {OUT} ({len(out)} candidates from {len(seen_peers)} channels)",
          file=sys.stderr)

    # bot rollup — the actual deliverable
    roll: dict[str, int] = {}
    for r in out:
        for b in r["bots"]:
            roll["@" + b] = roll.get("@" + b, 0) + r["score"]
    print("\n=== BOT HANDLES FOUND ===", file=sys.stderr)
    for b, s in sorted(roll.items(), key=lambda x: -x[1]):
        print(f"{b:<34} score={s}", file=sys.stderr)
    await client.disconnect()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--session", default="tg_1")
    p.add_argument("--terms", nargs="*", default=None)
    p.add_argument("--limit", type=int, default=30, help="chats per term")
    p.add_argument("--depth", type=int, default=60, help="messages per channel")
    p.add_argument("--pause", type=float, default=2.5, help="sleep between searches")
    p.add_argument("--out", default=str(OUT))
    p.add_argument("--verbose", action="store_true")
    args = p.parse_args()
    globals()["OUT"] = Path(args.out)
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
