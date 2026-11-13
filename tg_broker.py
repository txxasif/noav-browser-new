#!/usr/bin/env python3
"""tg_broker — one process owns the Telegram sessions so N workers can share them.

Why: a telethon session file is a SQLite database with an exclusive writer; two processes on
one file corrupt it ("database is locked" / "no authorized TG session"). Devices are cheap,
TG accounts are not — so the sessions live here, in one process, and workers ask over HTTP.

    python tg_broker.py --port 8099 --sessions all

    POST /number                     -> {"number": "+39...", "full_number": "39..."} | {"error": ...}
    POST /code    {"number","timeout","since"} -> {"otp": "123456"} | {"otp": ""}
    POST /done    {"number"}         -> {"ok": true}
    GET  /health                     -> {"ok": true, "sessions": [...], "served": N}

TgNumbers already serialises bot walks internally (one asyncio loop + one lock), so 10 workers
sharing 6 sessions is safe: only the *assignment* and *bot status* calls queue, code reads are
served from the local message buffer.
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

TG = None
STATS = {"number": 0, "code": 0, "done": 0, "errors": 0}
LOCK = threading.Lock()

# Prefetch: the bot answers in seconds-to-minutes and only one call can be in flight, so a
# worker asking for a number directly used to sit in that queue and time out. Keep a small
# stock ready instead — requests are then instant and the bot is walked in the background.
STOCK: "collections.deque" = collections.deque(maxlen=32)
STOCK_LOCK = threading.Lock()
STOCK_TARGET = 4
STOCK_EVENT = threading.Event()


def refill_loop():
    while True:
        try:
            if len(STOCK) < STOCK_TARGET:
                d = TG.get_number()
                with STOCK_LOCK:
                    STOCK.append(d)
                STOCK_EVENT.set()
            else:
                time.sleep(0.4)
        except Exception as exc:                      # noqa: BLE001
            print(f"broker: stock fetch failed: {type(exc).__name__}: {str(exc)[:120]}", flush=True)
            time.sleep(3)


def take_number(wait_s: float = 120) -> dict:
    end = time.time() + wait_s
    while time.time() < end:
        with STOCK_LOCK:
            if STOCK:
                return STOCK.popleft()
        STOCK_EVENT.wait(timeout=1.0)
        STOCK_EVENT.clear()
    raise TimeoutError("no number in stock")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):        # keep stdout for the event stream
        pass

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return {}

    def do_GET(self):
        if self.path.startswith("/health"):
            return self._json(200, {"ok": True, "sessions": getattr(TG, "order", []),
                                    "served": STATS})
        self._json(404, {"error": "not found"})

    def do_POST(self):
        global TG
        data = self._body()
        try:
            if self.path.startswith("/number"):
                d = take_number(float(data.get("wait") or 120))
                with LOCK:
                    STATS["number"] += 1
                return self._json(200, {"number": d["number"],
                                        "full_number": d.get("full_number") or ""})
            if self.path.startswith("/code"):
                number = str(data.get("number") or "")
                timeout = float(data.get("timeout") or 5)
                since = float(data.get("since") or 0)
                try:
                    otp = TG.wait_code(number, timeout_s=timeout, since=since)
                except Exception:                       # TimeoutError and friends
                    otp = ""
                with LOCK:
                    STATS["code"] += 1
                return self._json(200, {"otp": otp or ""})
            if self.path.startswith("/done"):
                TG.done(str(data.get("number") or ""))
                with LOCK:
                    STATS["done"] += 1
                return self._json(200, {"ok": True})
            return self._json(404, {"error": "not found"})
        except Exception as exc:                        # noqa: BLE001
            with LOCK:
                STATS["errors"] += 1
            return self._json(500, {"error": f"{type(exc).__name__}: {str(exc)[:160]}"})


def main() -> int:
    global TG
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--sessions", default="all")
    ap.add_argument("--service", default="FB NEW CREATE")
    ap.add_argument("--country", default="Italy New Create")
    ap.add_argument("--mode", default="get")
    a = ap.parse_args()

    from tg_numbers import TgNumbers
    print(f"broker: booting sessions={a.sessions}", flush=True)
    TG = TgNumbers(session=a.sessions, service=a.service, country=a.country, mode=a.mode,
                   count=1, log=lambda m: print(f"[tg] {m}", flush=True))
    print(f"broker: ready on 127.0.0.1:{a.port} sessions={TG.order}", flush=True)

    threading.Thread(target=refill_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    srv.handle_error = lambda *args: None      # clients disconnect constantly; stay quiet
    srv.daemon_threads = True
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
