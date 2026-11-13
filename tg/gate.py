"""tg.gate — clear a bot's "join these channels, then press Verify" gate.

Telegram now ships inline buttons as ``KeyboardInlineButton`` with a ``type``
object (``InlineButtonTypeUrl`` / ``InlineButtonTypeCallback``). Telethon's
``Message.click()`` cannot press those (``button`` is ``None``), so we read the
raw payload with ``to_dict()`` and act directly:

  * URL button      -> messages.ImportChatInvite / channels.JoinChannel
  * Callback button -> messages.GetBotCallbackAnswer(data=...)

Used by OTP Lab v2 and by the "Join + Verify" action in the TG panel.
"""
from __future__ import annotations

import asyncio
import re
from typing import Callable, Dict, List, Optional

from telethon import functions


def btn_payloads(msg) -> List[Dict[str, Optional[str]]]:
    """[{text, url, data}] for both new (type=) and classic (url=/data=) buttons."""
    out: List[Dict[str, Optional[str]]] = []
    rm = getattr(msg, "reply_markup", None)
    if not rm or not getattr(rm, "rows", None):
        return out
    for row in rm.rows:
        for b in row.buttons:
            url = data = None
            try:
                t = (b.to_dict() or {}).get("type") or {}
                if t.get("_") == "InlineButtonTypeUrl":
                    url = t.get("url")
                elif t.get("_") == "InlineButtonTypeCallback":
                    data = t.get("data")
            except Exception:
                pass
            if url is None:
                url = getattr(b, "url", None)
            if data is None:
                data = getattr(b, "data", None)
            out.append({"text": b.text, "url": url, "data": data})
    return out


async def join_url(client, url: Optional[str]) -> str:
    """Join an invite link or a public channel. Idempotent."""
    try:
        m = re.search(r"t\.me/\+([A-Za-z0-9_-]+)", url or "")
        if m:
            await client(functions.messages.ImportChatInviteRequest(m.group(1)))
            return "joined"
        m = re.search(r"t\.me/([A-Za-z0-9_]+)", url or "")
        if m:
            ent = await client.get_entity(m.group(1))
            await client(functions.channels.JoinChannelRequest(channel=ent))
            return "joined"
        return "no-link"
    except Exception as e:  # noqa: BLE001
        s = str(e).lower()
        if "already" in s or "participant" in s:
            return "already"
        if "flood" in s:
            return "flood"
        return f"err:{type(e).__name__}"


async def press(client, msg, data) -> str:
    try:
        peer = await client.get_input_entity(msg.chat_id)
        await client(functions.messages.GetBotCallbackAnswerRequest(
            peer=peer, msg_id=msg.id, data=data))
        return "pressed"
    except Exception as e:  # noqa: BLE001
        return f"err:{type(e).__name__}"


async def find_gate(client, bot, limit: int = 8):
    """Newest non-outgoing message that carries a Verify button."""
    async for m in client.iter_messages(bot, limit=limit):
        if getattr(m, "out", False):
            continue
        if any(p["text"].strip().lower() == "verify" for p in btn_payloads(m)):
            return m
    return None


async def ensure_gate(client, bot, log: Callable[[str], None] = print,
                      rounds: int = 3) -> bool:
    """Join every channel the gate lists, then press Verify. True when cleared."""
    for _ in range(rounds):
        gate = await find_gate(client, bot)
        if gate is None:
            return True
        payloads = btn_payloads(gate)
        for p in payloads:
            if p["url"]:
                r = await join_url(client, p["url"])
                log(f"  [{p['text']}] {r}")
                await asyncio.sleep(1.5)
        for p in payloads:
            if p["data"]:
                r = await press(client, gate, p["data"])
                log(f"  [Verify] {r}")
                await asyncio.sleep(3.5)
    return await find_gate(client, bot) is None
