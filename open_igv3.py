#!/usr/bin/env python3
"""open_igv3.py — open a banked v3 account's IG session on a (free) emulator.

Logout revokes the app session, so there is nothing to restore: this re-runs the
app login with the stored Meta creds (emailed code fetched via emu.mailwatch)
and leaves the app on the logged-in home screen. The box is wiped first.

  python open_igv3.py --id <account id> --serial localhost:5559
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import store  # noqa: E402
from emu.adb import Device, EmuError  # noqa: E402
from emu.flow import Onboarder  # noqa: E402
from emu import mailwatch  # noqa: E402
import db  # noqa: E402


def out(msg: str) -> None:
    print(msg, flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True)
    ap.add_argument("--serial", required=True)
    args = ap.parse_args()

    row = store._conn().execute("SELECT * FROM accounts WHERE id = ?", (args.id,)).fetchone()
    if not row:
        out(f"[open] account {args.id} not found")
        return 2
    rec = db.dict_from_row(row)
    email = rec.get("email") or ""
    password = rec.get("meta_password") or rec.get("password") or ""
    user = rec.get("instagram_username") or rec.get("username") or ""
    dev = Device(args.serial)
    if not dev.ensure_up(log=out):
        out(f"[open] emulator {args.serial} not reachable")
        return 3
    # Same-to-same: a saved app session beats any login (no password or code needed).
    from emu import appsession
    if appsession.has(args.id):
        out(f"[open] restoring the saved session of @{user or args.id}")
        if appsession.restore(dev, args.id, log=lambda m: out(f"[open] {m}")):
            time.sleep(8)  # let the app reach the server; a revoked token shows a dialog
            dev.shell("uiautomator dump /sdcard/o.xml", timeout=30)
            _, xml, _ = dev.shell("cat /sdcard/o.xml", timeout=15)
            if "been logged out" in (xml or "").lower():
                out("[open] restored, but Instagram revoked this session (\"You've Been Logged Out\")"
                    + (" — falling back to login" if (email and password) else
                       " and no password is stored, so it cannot be reopened"))
                if not (email and password):
                    return 4
            else:
                out(f"[open] session restored on {args.serial}")
                return 0
        else:
            out("[open] restore failed — falling back to login")
    if not email or not password:
        out("[open] no saved session and no password for this account — nothing to log in with")
        return 2
    art = os.path.join(ROOT, "artifacts", "igv3", f"open_{args.id}_{int(time.time())}")
    ob = Onboarder(dev, log=lambda m: out(f"[open] {m}"), art_dir=art)
    ob.code_provider = lambda: mailwatch.latest(email).get("code", "")
    try:
        handle = ob.run(email, password, rec.get("name") or "Alex Smith", user)
    except EmuError as exc:
        out(f"[open] failed: {type(exc).__name__}: {exc}")
        return 1
    out(f"[open] logged in as @{handle} on {args.serial}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
