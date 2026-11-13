"""emu.appsession — save / restore the Instagram app's logged-in state on Redroid.

A snapshot is the app's private data dir (tokens, device ids, prefs) plus the
box's android_id. Restoring it on another emulator brings the account up logged
in, with no password or code. Take the snapshot while the app is still logged
in: an in-app logout revokes the session server-side, so a snapshot taken after
it is dead.

  save(dev, rec_id)     -> bool   (data/app_sessions/<id>.tar + <id>.json)
  restore(dev, rec_id)  -> bool   (wipes the app, extracts, fixes owner/labels, launches)
  has(rec_id)           -> bool
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Callable

from .adb import Device

PKG = "com.instagram.android"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SESS_DIR = os.path.join(ROOT, "data", "app_sessions")
_REMOTE = "/data/local/tmp/igsess.tar"
# Rebuilt by the app on launch (lib-compressed alone is ~137 MB; `lib` is a symlink into
# /data/app that pm recreates and tar cannot overwrite). Everything else is kept.
_EXCLUDES = ("cache", "code_cache", "lib", "lib-compressed", "no_backup/androidx.work.workdb")


def _safe(rec_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(rec_id))


def _paths(rec_id: str):
    base = os.path.join(SESS_DIR, _safe(rec_id))
    return base + ".tar", base + ".json"


def has(rec_id: str) -> bool:
    tar, meta = _paths(rec_id)
    return os.path.isfile(tar) and os.path.getsize(tar) > 1024 and os.path.isfile(meta)


def _root(dev: Device) -> None:
    try:
        dev.ensure_root()
    except Exception:  # noqa: BLE001 — Redroid shells are usually root already
        pass


def save(dev: Device, rec_id: str, log: Callable[[str], None] = print) -> bool:
    """Snapshot the logged-in app. Leaves the app force-stopped (data stays valid)."""
    try:
        os.makedirs(SESS_DIR, exist_ok=True)
        tar, meta = _paths(rec_id)
        _root(dev)
        dev.shell(f"am force-stop {PKG}", timeout=20)
        time.sleep(1.0)  # let sqlite/prefs flush before reading the files
        ex = " ".join(f"--exclude={PKG}/{e}" for e in _EXCLUDES)
        code, out, err = dev.shell(
            f"cd /data/data && tar -cf {_REMOTE} {ex} {PKG} && ls -l {_REMOTE}", timeout=120)
        if code != 0:
            log(f"appsession: tar failed rc={code} {(err or out)[:120]}")
            return False
        if not dev.pull(_REMOTE, tar):
            log("appsession: pull failed")
            return False
        dev.shell(f"rm -f {_REMOTE}", timeout=15)
        _, aid, _ = dev.shell("settings get secure android_id", timeout=10)
        _, model, _ = dev.shell("getprop ro.product.model", timeout=10)
        with open(meta, "w", encoding="utf-8") as fh:
            json.dump({"android_id": (aid or "").strip(), "model": (model or "").strip(),
                       "serial": getattr(dev, "serial", ""), "saved_at": int(time.time())}, fh)
        ok = os.path.getsize(tar) > 1024
        log(f"appsession: saved {os.path.getsize(tar) // 1024} KB for {rec_id}" if ok
            else "appsession: snapshot too small — not usable")
        return ok
    except Exception as exc:  # noqa: BLE001
        log(f"appsession: save failed: {type(exc).__name__}: {exc}")
        return False


def restore(dev: Device, rec_id: str, log: Callable[[str], None] = print) -> bool:
    """Bring a saved account up logged in on `dev`. Wipes whatever IG state it had."""
    tar, meta = _paths(rec_id)
    if not has(rec_id):
        log(f"appsession: no snapshot for {rec_id}")
        return False
    try:
        info = json.load(open(meta, encoding="utf-8"))
        _root(dev)
        dev.shell(f"am force-stop {PKG}", timeout=20)
        dev.shell(f"pm clear {PKG}", timeout=30)          # fresh dir with the right uid / label
        if not dev.push(tar, _REMOTE):
            log("appsession: push failed")
            return False
        _, uid, _ = dev.shell(f"stat -c %u /data/data/{PKG}", timeout=10)
        uid = (uid or "").strip()
        if not uid.isdigit():
            log(f"appsession: could not read the app uid ({uid!r})")
            return False
        code, out, err = dev.shell(f"cd /data/data && tar -xf {_REMOTE}", timeout=120)
        if code != 0:
            log(f"appsession: extract failed rc={code} {(err or out)[:120]}")
            return False
        dev.shell(f"chown -R {uid}:{uid} /data/data/{PKG}", timeout=60)
        dev.shell(f"restorecon -R /data/data/{PKG}", timeout=60)
        dev.shell(f"rm -f {_REMOTE}", timeout=15)
        aid = (info.get("android_id") or "").strip()
        if aid:
            dev.shell(f"settings put secure android_id {aid}", timeout=10)
        dev.shell(f"am start -W -n {PKG}/.activity.MainTabActivity", timeout=90)
        log(f"appsession: restored {rec_id} on {getattr(dev, 'serial', '?')} "
            f"(saved on {info.get('model', '?')})")
        return True
    except Exception as exc:  # noqa: BLE001
        log(f"appsession: restore failed: {type(exc).__name__}: {exc}")
        return False
