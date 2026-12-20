#!/usr/bin/env python3
"""One Italy-IG number from OtpReciversbot as JSON, in its own process (telethon-safe)."""
import json, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tg_numbers import TgNumbers

bot = sys.argv[1] if len(sys.argv) > 1 else "otpreciver"
service = sys.argv[2] if len(sys.argv) > 2 else "Instagram"
country = sys.argv[3] if len(sys.argv) > 3 else "Italy V1"
tg = TgNumbers(session="all", bot=bot, service=service, country=country, mode="get",
               log=lambda m, **k: print(f"[tg] {m}", file=sys.stderr, flush=True))
try:
    print(json.dumps(tg.get_number()))
finally:
    try:
        tg.close()
    except Exception:
        pass
