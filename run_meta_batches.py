"""run_meta_batches.py — N consecutive Meta batches.

Each batch:
  1. pull `--size` numbers from the TG bot (bulk first, Get Number as fallback)
  2. pick `--size` unused Meta accounts (no number attached)
  3. run otp_lab --source tg with those exact numbers, `--workers` in parallel
  4. press "Used All" so the next batch starts clean

usage: run_meta_batches.py --batches 3 --size 10 --workers 10 [--headless]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / "engine" / "ms-playwright"))

PY = sys.executable


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def pick_accounts(n: int, used: set) -> list[str]:
    import otp_lab as O
    rec = {}
    try:
        rec = json.loads((ROOT / "data" / "otp_lab.json").read_text()).get("accounts", {})
    except Exception:
        rec = {}
    bad = {"error", "phone_failed", "rate_limited"}
    out = []
    for a in O.meta_list():
        if a["connected"] or a["id"] in used:
            continue
        if (rec.get(a["id"]) or {}).get("status") in bad:
            continue                      # already failed in an earlier batch — don't waste a slot
        out.append(a["id"])
        if len(out) >= n:
            break
    return out


def pull_numbers(size: int) -> list[str]:
    from tg_numbers import TgNumbers
    got: list[str] = []
    tg = TgNumbers(session="all", mode="bulk", count=size, log=log)
    deadline = time.time() + 180
    while len(got) < size and time.time() < deadline:
        try:
            n = tg.get_number()
        except Exception as e:  # noqa: BLE001
            log(f"no number: {e}")
            break
        num = n["number"]
        if num not in got:
            got.append(num)
    return got


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batches", type=int, default=3)
    ap.add_argument("--size", type=int, default=10)
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--timeout", type=int, default=150)
    ap.add_argument("--headless", action="store_true")
    a = ap.parse_args()

    used_accounts: set[str] = set()
    summary = []
    for b in range(1, a.batches + 1):
        log(f"=== batch {b}/{a.batches}")
        nums = pull_numbers(a.size)
        log(f"numbers ({len(nums)}): {' '.join(nums)}")
        if not nums:
            log("no numbers — stopping")
            break
        ids = pick_accounts(len(nums), used_accounts)
        used_accounts.update(ids)
        log(f"accounts ({len(ids)}): {','.join(ids)}")
        if not ids:
            log("no unused Meta accounts — stopping")
            break

        args = [PY, "-u", str(ROOT / "otp_lab.py"), "--source", "tg",
                "--tg-session", "all", "--tg-numbers", " ".join(nums), "--tg-consume",
                "--numbers-per-account", "1", "--ids", ",".join(ids),
                "--workers", str(min(a.workers, len(ids))), "--timeout", str(a.timeout)]
        if a.headless:
            args.append("--headless")
        env = dict(os.environ, PYTHONUNBUFFERED="1",
                   PLAYWRIGHT_BROWSERS_PATH=str(ROOT / "engine" / "ms-playwright"))
        p = subprocess.run(args, cwd=str(ROOT), env=env, text=True,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = p.stdout or ""
        try:
            rec = json.loads((ROOT / "data" / "otp_lab.json").read_text()).get("accounts", {})
        except Exception:
            rec = {}
        ok = sum(1 for i in ids if (rec.get(i) or {}).get("status") == "connected")
        log(f"batch {b}: connected {ok}/{len(ids)}")
        for line in out.splitlines():
            if any(k in line for k in ("no_otp", "rate_limit", "phone_failed", "stop after")):
                log("   " + line.strip()[:110])
        summary.append({"batch": b, "numbers": nums, "accounts": ids, "connected": ok})
        Path("/tmp/opencode/batches.json").write_text(json.dumps(summary, indent=1))
        time.sleep(5)

    log("=== summary")
    for s in summary:
        log(f"  batch {s['batch']}: {s['connected']}/{len(s['accounts'])} connected")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
