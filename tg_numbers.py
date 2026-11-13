"""tg_numbers.py — Zenex-compatible number source backed by ALL AZ TG bot sessions.

otp_lab.py (OTP Lab 1/3) needs only two calls from a number provider:

    zx.get_number(rng)                    -> {"number": "+39...", "full_number": "39..."}
    zx.wait_code(full_number, timeout_s)  -> "123456"

Numbers come from @aznumber87_bot: Get Number / Change Number (mode=get) or a bulk
batch file (mode=bulk), spread round-robin across every authorized tg_*.session.
Codes come from whichever account owns the number: bot DM ("Number: … / Copy OTP: …")
or the AZ OTP group (masked 393XXX<last4>).
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from telethon import TelegramClient, events

API_ID = 34865374
API_HASH = "872a5c7f57aff3defe149a39aed29897"
ROOT = Path(__file__).resolve().parent
BOT = "aznumber87_bot"          # default source
# Service preference for BOTH bots (read live from the menu, never hardcoded per bot):
# Instagram first; if the bot withdrew it, take a Facebook number; anything else is last resort.
SERVICE_ORDER = ("instagram", "fb new create", "facebook", "new create", "fb forget",
                 "fb", "tiktok", "whatsapp")


def service_rank(label: str) -> int:
    low = (label or "").lower()
    for i, token in enumerate(SERVICE_ORDER):
        if token in low:
            return i
    return len(SERVICE_ORDER)


BOTS = {
    "az":          {"user": "aznumber87_bot",  "menu": "Get Number", "panel": 3,
                    # the live menu dropped INSTAGRAM (2026-11-11 → FACEBOOK / FB NEW CREATE / TIKTOK);
                    # _pick_service falls back to what is offered and logs the substitution
                    "services": ["INSTAGRAM", "FB NEW CREATE", "FACEBOOK", "TIKTOK"],
                    "countries": {"INSTAGRAM": ["Italy IG"]}},
    "otpreciver":  {"user": "OtpReciversbot",  "menu": "GET NUMBER", "panel": 2,
                    "services": ["Fb Forget", "New Create", "Instagram", "Whatsapp"],
                    "countries": {"Instagram": ["Italy V1", "Italy V2"]}},
}


def resolve_bot(name: str) -> str:
    """'az' | 'otpreciver' | a raw @username -> bot username."""
    key = (name or "").strip().lstrip("@").lower()
    for k, v in BOTS.items():
        if key == k or key == v["user"].lower():
            return v["user"]
    return name.strip().lstrip("@") or BOT
GROUP = -1003867639551
DEAD_FOR = 600.0      # seconds a failing session sits out before it is tried again
LEDGER = ROOT / "data" / "tg_used_numbers.json"     # every number ever handed out — never reused
PANEL_TTL = 600.0     # absolute max age of a panel we will ever use
PANEL_FRESH = 150.0   # a panel older than this is stale: the bot has already recycled its numbers
                      # (03:0x run: +393300479823 was handed from an old panel, submitted at 02:06 →
                      #  no SMS; the bot re-assigned the same number at 02:16 and the code came instantly)
PANEL_WAIT = 900.0    # how long a caller waits for other creators' pending OTPs before giving up


class TgNumbers:
    def __init__(self, session: str = "all", service: str = "FB NEW CREATE",
                 country: str = "Italy New Create", mode: str = "get", count: int = 1,
                 preload: str = "", log=print, bot: str = "az"):
        self.log = log
        self.bot = resolve_bot(bot)
        _k = (bot or "az").strip().lstrip("@").lower()
        self.bot_key = _k if _k in BOTS else next((k for k, v in BOTS.items() if v["user"].lower() == self.bot.lower()), "az")
        self.service = service
        self.service_used = service
        self.country = country
        self.mode = (mode or "get").lower()
        self.count = max(1, int(count or 1))
        names = ([p.stem for p in sorted((ROOT / "data" / "tg_sessions").glob("tg_*.session"))]
                 if str(session).lower() in ("all", "", "*")
                 else [x.strip() for x in str(session).split(",") if x.strip()])
        self.sessions = names
        self.clients: Dict[str, TelegramClient] = {}
        self.order: List[str] = []
        self._rr = 0
        self.box: List[Dict] = []
        self.lock = threading.RLock()
        self.pending: List[str] = [p for p in re.split(r"[,\s]+", preload or "") if p.strip()]
        # per-session panel reservation: the bot hands 3 (az) / 2 (otpreciver) numbers per click and
        # rotating the panel KILLS the OTP for the numbers still on it, so a panel is held until every
        # one of its numbers is finished (`done()`), never rotated while something is still pending.
        self.panels: Dict[str, Dict] = {}
        self.batch_id: Optional[int] = None
        self.batch_owner: Optional[str] = None
        self.want_hint: Optional[int] = None          # set by the caller: numbers still needed
        # bulk: ONE batch per session ({"left": [...], "out": {numbers in use}, "bid": msg id}); a session asks for a
        # new batch only after its previous one is completely finished and closed (Used All + Yes, Confirm)
        self.batches: Dict[str, Dict] = {}
        self.owner: Dict[str, str] = {}               # full number -> session that holds its batch
        self.dead: Dict[str, float] = {}              # session -> time until which it is skipped
        self.handed: Dict[str, float] = {}            # full number -> time it was handed out (OTP floor)
        self._lock = asyncio.Lock()                   # ONE bot walk at a time (10 workers share the chats)
        self.batch_used = 0
        self._adopted: set = set()                    # sessions whose open batch was already looked at
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()
        if not self.ready.wait(90):
            raise RuntimeError("TgNumbers: telethon not ready")

    # ------------------------------------------------------------------ thread
    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._boot())
        self.loop.run_forever()

    LOCK_RETRIES = 4          # SQLite busy while another process still holds the session file
    LOCK_SLEEP = 2.5

    async def _boot(self):
        self.locked = []      # sessions skipped because their .session sqlite is busy

        async def one(name: str):
            f = ROOT / "data" / "tg_sessions" / f"{name}.session"
            if not f.exists():
                return
            c = TelegramClient(str(f), API_ID, API_HASH)
            for attempt in range(1, self.LOCK_RETRIES + 1):
                try:
                    await c.connect()
                    if not await c.is_user_authorized():
                        return
                    break
                except Exception as e:  # noqa: BLE001
                    busy = "lock" in str(e).lower() or "OperationalError" in type(e).__name__
                    if busy and attempt < self.LOCK_RETRIES:
                        self.log(f"[tg] {name} session busy (sqlite lock) — retry {attempt}/{self.LOCK_RETRIES} "
                                 f"in {self.LOCK_SLEEP}s")
                        try:
                            await c.disconnect()
                        except Exception:
                            pass
                        await asyncio.sleep(self.LOCK_SLEEP)
                        continue
                    self.log(f"[tg] {name} connect failed: {type(e).__name__} {str(e)[:80]}")
                    if busy:
                        self.locked.append(name)
                    return
            try:
                c._bot = await c.get_entity(self.bot)
                # the bot's join gate (channels + Verify) is data-driven: clear it per session
                try:
                    from tg.gate import ensure_gate, find_gate
                    if await find_gate(c, c._bot) is not None:
                        self.log(f"[{name}] join gate detected — joining channels + Verify")
                        ok = await ensure_gate(c, c._bot, log=lambda m: self.log(f"[{name}] {m}"))
                        self.log(f"[{name}] gate {'cleared' if ok else 'STILL LOCKED'}")
                except Exception as e:  # noqa: BLE001
                    self.log(f"[{name}] gate check failed: {type(e).__name__}")
                try:
                    c._grp = await c.get_entity(GROUP)
                except Exception:
                    c._grp = None
            except Exception as e:  # noqa: BLE001
                self.log(f"[tg] {name} setup failed: {type(e).__name__} {str(e)[:80]}")
                return
            self.clients[name] = c

        await asyncio.gather(*(one(n) for n in self.sessions), return_exceptions=True)
        if not self.clients:
            hint = (" — session file(s) locked by another igv4 run: "
                    + ", ".join(self.locked)) if getattr(self, "locked", None) else ""
            raise RuntimeError("TgNumbers: no authorized TG session" + hint)
        self.order = sorted(self.clients)

        def code_of(m):
            rm = m.reply_markup
            if not rm or not getattr(rm, "rows", None):
                return None
            for r in rm.rows:
                for b in r.buttons:
                    t = (b.text or "").strip()
                    mm = re.search(r"(\d{4,8})", t)
                    if mm and ("OTP" in t.upper() or re.fullmatch(r"\d{4,8}", t)):
                        return mm.group(1)
            return None

        for name, c in self.clients.items():
            def make(name=name, c=c):
                async def dm(ev):
                    t = ev.message.message or ""
                    # AzNumberBot: "Number: 39330…" · OtpReciversbot: "🇫🇷 📸  +3365…" (no label)
                    mm = re.search(r"Number:\s*(\d{6,15})", t)
                    if not mm:
                        mm = re.search(r"\+\s?(\d{8,15})", t)
                    if not mm:
                        mm = re.search(r"\b(\d{9,15})\b", t)
                    code = code_of(ev.message)
                    if mm and code:
                        with self.lock:
                            self.box.append({"ts": time.time(), "num": mm.group(1), "otp": code, "acc": name})
                        self.log(f"[{name}] OTP {mm.group(1)} = {code}")

                async def grp(ev):
                    t = ev.message.message or ""
                    g = re.search(r"(\d{3})XXX(\d{4})", t)
                    code = code_of(ev.message)
                    if g and code:
                        with self.lock:
                            self.box.append({"ts": time.time(), "suffix": g.group(2),
                                             "otp": code, "src": "group", "acc": name})
                return dm, grp

            dm, grp = make()
            try:
                c.add_event_handler(dm, events.NewMessage(chats=c._bot))
                c.add_event_handler(dm, events.MessageEdited(chats=c._bot))
                if getattr(c, "_grp", None) is not None:
                    c.add_event_handler(grp, events.NewMessage(chats=c._grp))
                    c.add_event_handler(grp, events.MessageEdited(chats=c._grp))
            except Exception as e:  # noqa: BLE001
                self.log(f"[tg] {name} handler failed: {e}")

        self.log(f"[tg] sessions ready: {', '.join(self.order)}")
        self.ready.set()

    def call(self, coro, timeout=180):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def _prefix(self) -> str:
        """Country prefix expected for this creator (Italy New Create -> +39)."""
        c = (self.country or "").lower()
        return {"italy": "39", "italia": "39", "ethiopia": "251", "germany": "49",
                "cambodia": "855", "france": "33", "belgium": "32",
                "usa": "1", "united": "1"}.get(c.split()[0] if c else "", "")

    def _match(self, num: str) -> bool:
        pre = self._prefix()
        d = re.sub(r"\D", "", num or "")
        return (not pre) or d.startswith(pre)

    def _next(self) -> str:
        name = self.order[self._rr % len(self.order)]
        self._rr += 1
        return name

    # ------------------------------------------------------------- bot helpers
    async def _click(self, c, hint, exact=False):
        from tg.gate import btn_payloads
        from telethon import functions
        async for m in c.iter_messages(c._bot, limit=12):
            if getattr(m, "out", False):
                continue
            for p in btn_payloads(m):
                t = p["text"] or ""
                ok = (t.strip().lower() == hint.strip().lower()) if exact else (hint.lower() in t.lower())
                if not ok:
                    continue
                try:
                    if p.get("data"):
                        peer = await c.get_input_entity(m.chat_id)
                        await c(functions.messages.GetBotCallbackAnswerRequest(
                            peer=peer, msg_id=m.id, data=p["data"]))
                    else:
                        await m.click(text=t)
                    return t
                except Exception:
                    continue
        return None

    async def _panel(self, c):
        from tg.gate import btn_payloads
        async for m in c.iter_messages(c._bot, limit=8):
            if getattr(m, "out", False):
                continue
            nums = [p["text"] for p in btn_payloads(m) if (p["text"] or "").startswith("+")]
            if nums:
                return m, nums
        return None, []

    async def _bulk_file(self, c) -> List[str]:
        from tg.gate import btn_payloads
        async for m in c.iter_messages(c._bot, limit=8):
            if getattr(m, "out", False):
                continue
            if any("Used All" in (p["text"] or "") for p in btn_payloads(m)):
                try:
                    raw = await c.download_media(m, file=bytes)
                    text = raw.decode("utf-8", "ignore") if isinstance(raw, (bytes, bytearray)) else ""
                except Exception:
                    return []
                return ["+" + n for n in re.findall(r"\d{9,15}", text)]
        return []

    async def _newest(self, c):
        async for m in c.iter_messages(c._bot, limit=6):
            if getattr(m, "out", False):
                continue
            return m
        return None

    async def _bulk_fetch(self, c, name: str) -> List[str]:
        """Bulk batch via the shared state machine (tg_bulk) — newest-message-only, bounded."""
        import tg_bulk
        want = self.want_hint or self.count            # how many numbers the run still needs (bot minimum 5, max 20)
        nums, bid = await tg_bulk.acquire_bulk(c, c._bot, self.service, self.country, want,
                                               log=self.log, tag=name)
        self.batch_id, self.batch_owner = bid, name
        return nums

    @property
    def panel_size(self) -> int:
        return int(BOTS.get(getattr(self, "bot_key", "az"), {}).get("panel", 3) or 3)

    def capacity(self) -> int:
        """numbers one full round of panels can hand out: sessions x panel size (6x3=18 / 6x2=12)."""
        return len(self.order) * self.panel_size

    async def _pick_service(self, c, name: str) -> str:
        """Click the service button the bot CURRENTLY offers.

        The bots reshuffle this menu (AzNumberBot replaced `INSTAGRAM` with `TIKTOK` on
        2026-11-11), so a hardcoded label dead-ends the panel. Preference: the configured
        service -> any alias in BOTS[...]["services"] -> the first button offered.
        """
        from tg.gate import btn_payloads
        offered = []
        async for m in c.iter_messages(c._bot, limit=5):
            if getattr(m, "out", False):
                continue
            cand = [p["text"] for p in btn_payloads(m)
                    if not re.search(r"\[\d+\]|\(\d+\)", p["text"] or "")]
            txt = (m.message or "").lower()
            if cand and ("service" in txt or len(cand) >= 2):
                offered = [t for t in cand if "back" not in t.lower()]
                break
        want = (self.service or "").strip()
        if offered:
            pick = next((t for t in offered if want and t.strip().lower() == want.lower()), None)
            if pick is None:
                pick = next((t for t in offered if want and want.lower() in t.lower()), None)
            if pick is None:
                # Instagram -> Facebook -> else, the same ladder for az and otpreciver
                pick = sorted(offered, key=service_rank)[0]
            if want and pick.lower() != want.lower():
                self.log(f"[tg] {name}: service '{want}' not offered (menu: {offered[:4]}) "
                         f"— fallback '{pick}' ({'Instagram' if 'instagram' in pick.lower() else 'Facebook' if 'fb' in pick.lower() or 'facebook' in pick.lower() else 'other'})")
            await self._click(c, pick)
            self.service_used = pick
            return pick
        await self._click(c, self.service)
        self.service_used = self.service
        return self.service

    async def _open_panel(self, name: str) -> Optional[Dict]:
        """Adopt the panel already sitting in the chat, or buy a fresh one (Get Number -> service -> country)."""
        c = self.clients[name]
        panel, nums = await self._panel(c)
        age = (time.time() - panel.date.timestamp()) if panel is not None and getattr(panel, "date", None) else 1e9
        if nums and age < PANEL_FRESH:
            p = {"nums": [re.sub(r"\D", "", n) for n in nums], "pending": set(),
                 "at": panel.date.timestamp(), "msg": panel.id}
            self.panels[name] = p
            self.log(f"[tg] {name}: adopted open panel ({len(p['nums'])} numbers, {int(age)}s old)")
            return p
        if nums:
            self.log(f"[tg] {name}: panel is {int(age)}s old — stale, asking the bot for a fresh one")
        await c.send_message(c._bot, "/start")
        await asyncio.sleep(1.8)
        if not await self._click(c, "Get Number", exact=True):
            await self._click(c, "Back", exact=True)
            await asyncio.sleep(1)
            await self._click(c, "Get Number", exact=True)
        await asyncio.sleep(1.5)
        await self._pick_service(c, name)
        await asyncio.sleep(1.8)
        # the country list is the bot's live menu ("Italy V1 [2017]", "France [50929]" …) — never
        # hardcode it: pick what is actually offered, preferring the configured label
        from tg.gate import btn_payloads
        offered, panel_msg = [], None
        async for m in c.iter_messages(c._bot, limit=6):
            if getattr(m, "out", False):
                continue
            cand = [p["text"] for p in btn_payloads(m)
                    if re.search(r"\[\d+\]|\(\d+\)", p["text"] or "")]
            if cand:
                offered, panel_msg = cand, m
                break
        want = (self.country or "").strip()
        # preference: the configured label -> any Italy entry -> first offered.
        # (the bot flips its menu: Italy V1/V2 delivers in seconds, France is dead right now)
        pick = next((t for t in offered if want and want.lower() in t.lower()), None)
        if pick is None:
            # preference order matters: Italy V1/V2 delivered in 1-3s (03:29 run) while the newer
            # "Italy A1" stock produced 0 codes in 20 numbers, so V-entries win when both exist.
            def rank(t):
                low = t.lower()
                if "italy v1" in low:
                    return 0
                if "italy v2" in low:
                    return 1
                if "italy" in low:
                    return 2
                return 3
            pick = sorted(offered, key=rank)[0] if offered else want
            if offered and "italy v" not in (pick or "").lower():
                self.log(f"[tg] {name}: WARNING '{pick}' has not delivered any OTP today — "
                         f"it is the only Italy stock offered")
            if offered:
                self.log(f"[tg] {name}: menu {[t.split()[0] for t in offered][:4]} → picking '{pick}'"
                         + (f" (configured '{want}' not offered)" if want else ""))
        if pick:
            await self._click(c, pick)
            await asyncio.sleep(2)
        else:
            await self._click(c, self.country)
            await asyncio.sleep(2)
        panel, nums = await self._panel(c)
        if not nums:
            return None
        p = {"nums": [re.sub(r"\D", "", n) for n in nums], "pending": set(),
             "at": time.time(), "msg": panel.id if panel is not None else None}
        self.panels[name] = p
        self.log(f"[tg] {name}: new panel with {len(p['nums'])} number(s) "
                 f"(capacity {self.capacity()} across {len(self.order)} session(s))")
        return p

    async def _rotate_panel(self, name: str) -> Optional[Dict]:
        """Change Number — ONLY legal when the current panel has no pending OTP left."""
        c = self.clients[name]
        p = self.panels.get(name)
        if p and p["pending"]:
            self.log(f"[tg] {name}: refusing to rotate — {len(p['pending'])} number(s) still waiting for OTP")
            return None
        try:
            panel, _ = await self._panel(c)
            if panel is not None:
                await panel.click(text="Change Number")
                await asyncio.sleep(2.0)
                panel2, nums = await self._panel(c)
                if nums and panel2 is not None and panel2.id != panel.id:
                    q = {"nums": [re.sub(r"\D", "", n) for n in nums], "pending": set(),
                         "at": time.time(), "msg": panel2.id}
                    self.panels[name] = q
                    self.log(f"[tg] {name}: rotated panel — {len(q['nums'])} fresh number(s)")
                    return q
        except Exception as e:  # noqa: BLE001
            self.log(f"[{name}] change-number failed: {e}")
        self.panels.pop(name, None)
        return await self._open_panel(name)

    async def _one_number(self, name: str) -> Optional[str]:
        """One number from this session's panel. None = this session has pending OTPs, try another one."""
        p = self.panels.get(name)
        if p is None:
            p = await self._open_panel(name)
            if p is None:
                return None
        # a number already in the used-ledger can never deliver again — an adopted panel from an
        # earlier run is full of those (run C, 2026-11-10: every slot re-consumed the same 5 numbers
        # and got 0 OTPs)
        stale = [n for n in p["nums"] if n not in p["pending"] and not self._fresh(n)]
        if stale:
            with self.lock:
                p["nums"] = [n for n in p["nums"] if n not in stale]
            self.log(f"[tg] {name}: dropped {len(stale)} already-used number(s) from the panel")
        free = [n for n in p["nums"] if n not in p["pending"]]
        if free:
            n = free[0]
            with self.lock:
                p["pending"].add(n)
            self.log(f"[tg] {name}: hand +{n} ({len(p['pending'])}/{len(p['nums'])} of this panel in flight)"
                     + (f" via {self.service_used}" if self.service_used else ""))
            return "+" + n
        if p["pending"]:
            # every number of the panel is in flight: rotating now would void their OTPs
            return None
        # panel fully consumed → rotate, then fall back to a brand-new panel
        q = await self._rotate_panel(name)
        if not (q and q["nums"]):
            self.panels.pop(name, None)
            q = await self._open_panel(name)
        if q and q["nums"]:
            n = q["nums"][0]
            with self.lock:
                q["pending"].add(n)
            self.log(f"[tg] {name}: hand +{n} (fresh panel)"
                     + (f" via {self.service_used}" if self.service_used else ""))
            return "+" + n
        self.log(f"[tg] {name}: panel refresh FAILED — no numbers from the bot")
        return None

    async def _release_batch(self, c=None) -> bool:
        """'Used All' on the batch we finished, on the account that OWNS it."""
        import tg_bulk
        owner = getattr(self, "batch_owner", None)
        c = self.clients.get(owner) if owner in self.clients else (c or next(iter(self.clients.values())))
        ok = await tg_bulk.release(c, c._bot, self.batch_id, log=self.log, tag=owner or "tg")
        if ok:
            self.batch_id = None
        return ok

    @staticmethod
    def _used() -> set:
        try:
            return set(json.loads(LEDGER.read_text()))
        except Exception:  # noqa: BLE001
            return set()

    def _hand(self, num: str) -> Dict[str, str]:
        """Mark the number as used (ledger) and start its OTP clock."""
        full = re.sub(r"\D", "", num)
        with self.lock:
            u = self._used()
            u.add(full)
            try:
                LEDGER.parent.mkdir(parents=True, exist_ok=True)
                LEDGER.write_text(json.dumps(sorted(u)))
            except Exception:  # noqa: BLE001
                pass
            self.handed[full] = time.time()
        return {"number": num, "full_number": full, "country": self.country}

    def _fresh(self, num: str) -> bool:
        return self._match(num) and re.sub(r"\D", "", num) not in self._used()

    async def _get_number(self) -> Dict[str, str]:
        if self.mode != "bulk":
            async with self._lock:
                return await self._get_number_locked()
        t0 = time.time()
        while True:
            async with self._lock:
                r = await self._bulk_take()
            if r:
                return r
            if time.time() - t0 > 900:
                raise RuntimeError("tg: waited 15 min for a batch to free up")
            await asyncio.sleep(2.0)                  # every session still has numbers in use: wait outside the lock

    async def _adopt_open(self) -> int:
        """Numbers already CLAIMED (a batch still open in a bot chat: Used All never pressed) are reused before any
        new batch is bought. Fresh numbers of every session's newest open batch go straight into its batch slot."""
        import tg_bulk
        from tg.gate import btn_payloads
        got = 0
        for name in self.order:
            if name in self._adopted or name in self.batches or name not in self.clients:
                continue
            self._adopted.add(name)
            c = self.clients[name]
            try:
                async for m in c.iter_messages(c._bot, limit=15):
                    if getattr(m, "out", False) or not any("used all" in (p["text"] or "").lower() for p in btn_payloads(m)):
                        continue
                    good = [n for n in await tg_bulk.read_batch(c, m) if self._fresh(n)]
                    if good:
                        with self.lock:
                            self.batches[name] = {"left": good, "out": set(), "bid": m.id}
                        got += len(good)
                        self.log(f"[tg] {name}: reusing {len(good)} already-claimed number(s) from an open batch")
                    break
            except Exception as e:  # noqa: BLE001
                self.log(f"[tg] {name} adopt failed: {type(e).__name__}")
        return got

    def _session_free(self, name: str) -> bool:
        b = self.batches.get(name)
        return b is None or (not b["left"] and not b["out"])

    async def _bulk_take(self) -> Optional[Dict[str, str]]:
        """A number from any open batch; else close a FINISHED batch and open a new one on that session.
        None = every healthy session still has numbers in use (caller waits)."""
        import tg_bulk
        await self._adopt_open()
        with self.lock:
            for name, b in self.batches.items():
                while b["left"]:
                    n = b["left"].pop(0)
                    if self._fresh(n):
                        full = re.sub(r"\D", "", n)
                        b["out"].add(full)
                        self.owner[full] = name
                        return self._hand(n)
        now = time.time()
        cands = [n for n in self.order if self.dead.get(n, 0) <= now and self._session_free(n)]
        if not cands:
            busy = any(b["out"] for b in self.batches.values())
            if busy or any(self.dead.get(n, 0) <= now for n in self.order):
                return None
            raise RuntimeError("tg: every session is out of numbers")
        errs = []
        for name in cands:
            c = self.clients[name]
            old = self.batches.pop(name, None)
            if old is not None:                       # its numbers are all done: close it before asking for the next
                await tg_bulk.release(c, c._bot, old.get("bid"), log=self.log, tag=name)
            want = self.want_hint or self.count
            nums, bid = await tg_bulk.acquire_bulk(c, c._bot, self.service, self.country, want, log=self.log, tag=name)
            good = [n for n in nums if self._fresh(n)]
            if not good:
                self.dead[name] = time.time() + DEAD_FOR
                errs.append(name)
                self.log(f"[tg] {name} gave no usable batch — out for {int(DEAD_FOR)}s")
                if nums:                              # it did hand us a batch (all used/foreign): close it
                    await tg_bulk.release(c, c._bot, bid, log=self.log, tag=name)
                continue
            first = good[0]
            full = re.sub(r"\D", "", first)
            with self.lock:
                self.batches[name] = {"left": good[1:], "out": {full}, "bid": bid}
                self.owner[full] = name
            self.log(f"[tg] batch from {name}: {len(good)} fresh of {len(nums)} — all go to the pool")
            return self._hand(first)
        if any(b["out"] for b in self.batches.values()):
            return None
        raise RuntimeError("tg: no session could open a batch (" + ", ".join(errs) + ")")

    def done(self, number: str) -> None:
        """A creator finished with this number (OTP got or given up).

        Frees the panel reservation so the session can hand out its next number (or rotate once the
        whole panel is consumed) — this is the ONLY way a panel stops being "in flight".
        """
        full = re.sub(r"\D", "", number or "")
        with self.lock:
            b = self.batches.get(self.owner.get(full, ""))
            if b is not None:
                b["out"].discard(full)
            for name, p in self.panels.items():
                if full in p["pending"]:
                    p["pending"].discard(full)
                    p["nums"] = [x for x in p["nums"] if x != full]
                    self.log(f"[tg] {name}: +{full} finished ({len(p['pending'])}/{len(p['nums'])} still in flight)")
                    if not p["nums"]:
                        self.log(f"[tg] {name}: panel fully consumed — it may rotate on the next request")

    async def _release_all(self) -> int:
        import tg_bulk
        closed = 0
        for name, b in list(self.batches.items()):
            if name in self.clients:
                if [n for n in b["left"] if self._fresh(n)]:
                    self.log(f"[tg] {name}: batch left OPEN — {len(b['left'])} claimed number(s) unused, next run reuses them")
                    continue
                if await tg_bulk.release(self.clients[name], self.clients[name]._bot, b.get("bid"), log=self.log, tag=name):
                    closed += 1
            self.batches.pop(name, None)
        return closed

    def waiting(self) -> int:
        """numbers handed out whose OTP has not finished yet (dependencies other creators must respect)."""
        with self.lock:
            return sum(len(p["pending"]) for p in self.panels.values())

    async def _get_number_locked(self) -> Dict[str, str]:
        # buffered numbers first (right country, never handed out before)
        with self.lock:
            while self.pending:
                num = self.pending.pop(0)
                if self._fresh(num):
                    return self._hand(num)
                self.log(f"[tg] skip {num} (wrong country or already used)")

        # every session is walked; a session with numbers still in flight returns None and the NEXT
        # session is used. When ALL sessions are in flight we WAIT — rotating a panel with a pending
        # OTP silently kills that number ("if we get new number then the old otp won't come").
        t0, errs = time.time(), []
        while time.time() - t0 < PANEL_WAIT:
            busy = 0
            for _ in range(max(1, len(self.order))):
                name = self._next()
                if self.dead.get(name, 0) > time.time():
                    continue
                try:
                    got = await self._fetch_from(name)
                except Exception as e:  # noqa: BLE001
                    errs.append(f"{name}: {str(e)[:70]}")
                    self.dead[name] = time.time() + DEAD_FOR
                    self.log(f"[tg] {name} out for {int(DEAD_FOR)}s — {str(e)[:90]}")
                    continue
                if got:
                    return got
                if self.waiting():
                    busy += 1
            if busy:
                self.log(f"[tg] {busy} panel(s) waiting on OTP ({self.waiting()} number(s) in flight) — "
                         f"not rotating, retry in 2s")
                await asyncio.sleep(2.0)
                continue
            if errs:
                raise RuntimeError("tg: no session could hand a number (" + "; ".join(errs[-2:]) + ")")
            await asyncio.sleep(2.0)
            continue
            # nothing busy and nothing handed out: real exhaustion
            if len(self.order) and all(self.dead.get(n, 0) > time.time() for n in self.order):
                raise RuntimeError(f"tg: every session is out ({self.waiting()} number(s) still in flight)")
            await asyncio.sleep(2.0)
        raise RuntimeError(f"tg: waited {int(PANEL_WAIT)}s for pending OTPs ({self.waiting()} still in flight)")

    async def _fetch_from(self, name: str) -> Optional[Dict[str, str]]:
        """Refill the pool from ONE session and return the first number; every other number goes to the pool."""
        c = self.clients[name]
        if self.mode == "bulk":
            for attempt in range(2):
                if self.batch_used > 0 or self.batch_id:
                    await self._release_batch()       # pool empty: close the previous batch on ITS account
                    self.batch_used = 0
                nums = await self._bulk_fetch(c, name)
                good = [n for n in nums if self._fresh(n)]
                if good:
                    with self.lock:
                        self.pending.extend(good[1:])
                    self.batch_used += 1
                    self.log(f"[tg] batch from {name}: {len(good)} fresh of {len(nums)} — all go to the pool")
                    return self._hand(good[0])
                if not nums:
                    break
                self.log(f"[tg] batch from {name} has no fresh {self._prefix()} number ({len(nums)} seen) — releasing, refetching")
            raise RuntimeError("bulk gave no numbers")
        num = await self._one_number(name)
        if num is None:
            return None                      # this panel is fully in flight — caller waits, never rotates
        return self._hand(num)

    def unused(self) -> int:
        """Numbers fetched from the bot but never handed to a creator."""
        with self.lock:
            return (len([n for n in self.pending if self._fresh(n)])
                    + sum(len([n for n in b["left"] if self._fresh(n)]) for b in self.batches.values()))

    def release_batch(self) -> bool:
        """Press Used All on the batch we consumed (bulk only)."""
        try:
            if self.mode == "bulk":
                return self.call(self._release_all(), timeout=180) > 0
            return bool(self.call(self._release_batch()))
        except Exception:
            return False

    # -------------------------------------------------------------- public API
    def get_number(self, rng: str = "") -> Dict[str, str]:
        return self.call(self._get_number(), timeout=960)

    def messages(self, full_number: str) -> List[Dict[str, str]]:
        """Zenex-compatible inbox: [{"otp": "123456", "number": ...}] for this number."""
        full = re.sub(r"\D", "", str(full_number))
        suffix = full[-4:]
        out: List[Dict[str, str]] = []
        with self.lock:
            floor = self.handed.get(full, 0) - 2
            for r in self.box:
                if r["ts"] < floor:
                    continue
                if r.get("num") == full or (r.get("suffix") == suffix and r.get("src") == "group"):
                    out.append({"otp": r["otp"], "number": full})
        return out

    def ranges(self, service: str = "FACEBOOK") -> List[Dict[str, str]]:
        """Not a panel: the bot's creators are the 'ranges'. Kept for API parity."""
        return [{"range": "tg", "service": service, "tag": "AZ bot", "hits": 1}]

    def wait_code(self, full_number: str, timeout_s: float = 120, skip: int = 0,
                  since: float = 0.0) -> str:
        """Wait for the OTP of `full_number`.

        `since` (epoch seconds) is the lease start: codes that arrived before the number was
        (re)assigned are ignored, so a resumed lease never picks up a stale code.
        """
        full = re.sub(r"\D", "", str(full_number))
        suffix = full[-4:]
        end = time.time() + timeout_s
        while time.time() < end:
            with self.lock:
                floor = max(self.handed.get(full, 0) - 2, since - 2)
                for r in reversed(self.box):
                    if r["ts"] < floor:
                        continue
                    if r.get("num") == full or (r.get("suffix") == suffix and r.get("src") == "group"):
                        return r["otp"]
            time.sleep(0.5)
        raise TimeoutError(f"tg: no OTP for {full_number} in {timeout_s}s")
