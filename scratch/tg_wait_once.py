#!/usr/bin/env python3
"""Wait for the OTP of one number (own process, telethon-safe). Prints the code or empty."""
import sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tg_numbers import TgNumbers

full = sys.argv[1]
timeout = float(sys.argv[2]) if len(sys.argv) > 2 else 120.0
tg = TgNumbers(session="all", bot="otpreciver", mode="get",
               log=lambda m, **k: print(f"[tg] {m}", file=sys.stderr, flush=True))
try:
    print(tg.wait_code(full, timeout_s=timeout, since=time.time() - 15))
except Exception as e:
    print("")
finally:
    try:
        tg.close()
    except Exception:
        pass
