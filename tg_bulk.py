"""tg_bulk.py — one state machine for pulling a BULK batch from @aznumber87_bot.

Shared by tg_numbers.TgNumbers (OTP Lab v3) and otp_v2.Hub (OTP Lab v2).

Rules that stop the "stuck getting numbers" loops:
  * only the NEWEST bot message is ever read or pressed (old messages keep dead buttons
    like a stale "Yes, I used" / "type a number (5-20)" forever);
  * after every action we wait for the bot's screen to CHANGE (poll), not a fixed sleep;
  * every state has a try budget and the whole walk has a wall-clock deadline;
  * terminal answers (sold out, limit, no balance...) end the walk at once;
  * an unused pending batch ("Did you use them?") is released with "Yes, I used", and the bot
    then issues a fresh batch on its own, so the menu is not re-walked.
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Callable, List, Optional, Tuple

PRESS_LOG: list = []          # last callback answers (alert texts) — debugging
TERMINAL = (("sold out", "SOLD OUT"), ("limit is reached", "HOURLY LIMIT"), ("insufficient", "NO BALANCE"),
            ("not enough balance", "NO BALANCE"), ("no numbers", "NO STOCK"), ("invalid range", "BAD RANGE"))


async def newest(c, bot):
    async for m in c.iter_messages(bot, limit=6):
        if not getattr(m, "out", False):
            return m
    return None


def _names(m) -> List[str]:
    from tg.gate import btn_payloads
    return [p["text"] or "" for p in btn_payloads(m)]


def _sig(m) -> Tuple:
    return (m.id, (m.message or "")[:200], tuple(_names(m))) if m is not None else (None,)


async def press(c, m, hint: str, exact: bool = False) -> Optional[str]:
    """Press a button on THIS message only."""
    from tg.gate import btn_payloads
    from telethon import functions
    for p in btn_payloads(m):
        t = p["text"] or ""
        ok = (t.strip().lower() == hint.strip().lower()) if exact else (hint.lower() in t.lower())
        if not ok:
            continue
        try:
            if p.get("data"):
                peer = await c.get_input_entity(m.chat_id)
                r = await c(functions.messages.GetBotCallbackAnswerRequest(peer=peer, msg_id=m.id, data=p["data"]))
                if getattr(r, "message", None):
                    PRESS_LOG.append(f"{t!r} -> bot says {r.message!r}")
            else:
                await m.click(text=t)
            return t
        except Exception as e:  # noqa: BLE001
            PRESS_LOG.append(f"{t!r} press failed: {type(e).__name__} {str(e)[:80]}")
            continue
    return None


async def _settle(c, bot, before: Tuple, secs: float = 7.0):
    """Wait until the newest bot message differs from `before` (new message or edited in place)."""
    end = time.time() + secs
    while time.time() < end:
        await asyncio.sleep(0.5)
        m = await newest(c, bot)
        if _sig(m) != before:
            await asyncio.sleep(0.4)          # let a follow-up edit land
            return await newest(c, bot)
    return await newest(c, bot)


async def read_batch(c, m) -> List[str]:
    try:
        raw = await c.download_media(m, file=bytes)
        text = raw.decode("utf-8", "ignore") if isinstance(raw, (bytes, bytearray)) else ""
    except Exception:  # noqa: BLE001
        return []
    return ["+" + n for n in re.findall(r"\d{9,15}", text)]


async def acquire_bulk(c, bot, service: str, country: str, want: int,
                       log: Callable[[str], None] = print, tag: str = "tg",
                       deadline: float = 75.0) -> Tuple[List[str], Optional[int]]:
    """Walk the bulk flow. Returns (numbers, batch_message_id) — ([], None) on failure."""
    want = max(5, min(20, int(want or 5)))
    t0 = time.time()
    tries = {"count": 0, "service": 0, "country": 0, "pending": 0, "menu": 0, "start": 0, "confirm": 0}
    m = await newest(c, bot)
    for step in range(16):
        if time.time() - t0 > deadline:
            log(f"[{tag}] bulk: deadline {deadline:.0f}s hit — giving up")
            return [], None
        if m is None:
            if tries["start"] >= 2:
                return [], None
            tries["start"] += 1
            await c.send_message(bot, "/start")
            m = await _settle(c, bot, (None,))
            continue
        txt = (m.message or "").lower()
        names = _names(m)
        low = [n.lower() for n in names]
        before = _sig(m)
        log(f"[{tag}] step {step}: {txt[:55]!r} {names[:3]}")

        # 0) "All numbers marked as used" = the old batch is closed and the bot issued NOTHING: ask again from the top
        if "marked as used" in txt or "all numbers" in txt and "used" in txt and not names:
            if tries.get("restart", 0) >= 2:
                log(f"[{tag}] bulk: still no batch after closing the old one")
                return [], None
            tries["restart"] = tries.get("restart", 0) + 1
            tries.update(count=0, service=0, country=0, pending=0, confirm=0, menu=0)
            await c.send_message(bot, "/start")
            m = await _settle(c, bot, before, 5)
            continue

        # 1) batch ready -> download
        if any("used all" in n for n in low):
            nums = await read_batch(c, m)
            if nums:
                log(f"[{tag}] bulk batch [{len(nums)}] in {step} step(s)")
                return nums, m.id
            log(f"[{tag}] batch message has no readable file")
            return [], m.id

        # 2) terminal answers
        hit = next((lab for key, lab in TERMINAL if key in txt), None)
        if hit:
            log(f"[{tag}] bulk: {hit} — {txt[:70]!r}")
            return [], None

        # 2b) "Are you sure you used all N numbers?" (shown after Used All / Yes, I used) -> Yes, Confirm
        if "are you sure you used all" in txt or any("yes, confirm" in n for n in low):
            if tries["confirm"] >= 3:
                log(f"[{tag}] bulk: confirm dialog will not clear")
                return [], None
            tries["confirm"] += 1
            if await press(c, m, "Yes, Confirm", exact=True):
                log(f"[{tag}] confirmed: used all")
                m = await _settle(c, bot, before)
                continue
            m = await _settle(c, bot, before, 3)
            continue

        # 3) pending batch -> "Yes, I used" releases it and the bot issues a fresh one
        if "pending numbers" in txt or "did you use" in txt or "have you used" in txt:
            if tries["pending"] >= 3:
                log(f"[{tag}] bulk: pending prompt will not clear")
                return [], None
            tries["pending"] += 1
            if await press(c, m, "Yes, I used", exact=True):
                log(f"[{tag}] released the unused pending batch")
                m = await _settle(c, bot, before)
                continue
            m = await _settle(c, bot, before, 3)
            continue

        # 4) count prompt -> type the amount, wait for the bot to answer
        if "how many numbers do you need" in txt or "type a number (5-20)" in txt or "(5-20)" in txt:
            if tries["count"] >= 2:
                log(f"[{tag}] bulk count prompt keeps returning — giving up")
                return [], None
            tries["count"] += 1
            await c.send_message(bot, str(want))
            log(f"[{tag}] bulk count -> {want}")
            m = await _settle(c, bot, before, 9)
            continue

        # 5) service list / 6) country list
        if any(service.lower() in n for n in low) and tries["service"] < 2:
            tries["service"] += 1
            if await press(c, m, service):
                m = await _settle(c, bot, before)
                continue
        if any(country.lower() in n for n in low) and tries["country"] < 2:
            tries["country"] += 1
            if await press(c, m, country):
                m = await _settle(c, bot, before)
                continue

        # 7) main menu -> Bulk Number
        if any(n.strip().lower() == "bulk number" for n in low) and tries["menu"] < 2:
            tries["menu"] += 1
            if await press(c, m, "Bulk Number", exact=True):
                m = await _settle(c, bot, before)
                continue

        # 8) unknown screen -> Back once, else /start once
        if any(n.strip().lower().endswith("back") for n in low) and tries["menu"] < 4:
            tries["menu"] += 1
            if await press(c, m, "Back"):
                m = await _settle(c, bot, before, 4)
                continue
        if tries["start"] < 2:
            tries["start"] += 1
            await c.send_message(bot, "/start")
            m = await _settle(c, bot, before, 5)
            continue
        break
    log(f"[{tag}] bulk: no batch after the walk")
    return [], None


async def release(c, bot, batch_id: Optional[int] = None, log: Callable[[str], None] = print, tag: str = "tg") -> bool:
    """Close a batch: press 'Used All', then answer the bot's 'Are you sure you used all N numbers?' with 'Yes, Confirm'.

    True only when the batch is really closed (confirm pressed, or no confirm was asked)."""
    msgs = []
    if batch_id:
        try:
            mm = await c.get_messages(bot, ids=batch_id)
            if mm:
                msgs = [mm]
        except Exception:  # noqa: BLE001
            pass
    if not msgs:
        msgs = [x for x in await c.get_messages(bot, limit=8) if not x.out]
    for m in msgs:
        if not await press(c, m, "Used All"):
            continue
        confirmed = False
        for _ in range(4):
            await asyncio.sleep(1.3)
            cur = await newest(c, bot)
            low = [n.lower() for n in _names(cur)] if cur else []
            if cur is not None and any("yes, confirm" in n for n in low):
                if await press(c, cur, "Yes, Confirm", exact=True):
                    confirmed = True
                    await asyncio.sleep(1.3)
                break
            if cur is not None and not any("used all" in n for n in low):
                break                      # the batch message no longer offers Used All: closed without a question
        log(f"[{tag}] batch closed (Used All{' + confirm' if confirmed else ''})")
        return True
    log(f"[{tag}] Used All not pressed — {PRESS_LOG[-2:] or 'no Used All button on the checked messages'}")
    return False
