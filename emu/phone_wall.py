"""emu.phone_wall — pass IG's "What's your mobile number?" wall (English app) with a Zenex virtual number.

    ob.phone_handler = lambda o: pass_phone_wall(o, Zenex(key), dial="224")

Number comes from the busiest live Zenex range whose code starts with ``dial`` (default: Guinea, +224).
"""
from __future__ import annotations

import os
import time

from . import ui as U


def _pick_range(zenex, dial: str):
    rows = zenex.ranges("INSTAGRAM") + zenex.ranges("FACEBOOK")
    rows = [r for r in rows if str(r.get("range", "")).startswith(dial)]
    rows.sort(key=lambda r: -int(r.get("hits") or 0))
    return rows[0]["range"] if rows else ""


def _txt(ob) -> str:
    return U.hay(ob.nodes())


def _tap_text(ob, queries, wait=1.5) -> bool:
    n = U.find_text(ob.nodes(), queries)
    if not n:
        return False
    ob.dev.tap(int(n["cx"]), int(n["cy"]))
    time.sleep(wait)
    return True


def _pick_country(ob, dial: str, name: str) -> bool:
    """Open the country sheet and scroll until the +<dial> row is on screen."""
    cur = next((n for n in ob.nodes() if "+" in str(n["t"]) and int(n["cx"]) < 300
                and "EditText" not in str(n["c"])), None)
    if not cur:
        return False
    ob.dev.tap(int(cur["cx"]), int(cur["cy"]))
    time.sleep(2.0)
    w, h = ob.dev.screen_size()
    for _ in range(90):
        ns = ob.nodes()
        hit = next((n for n in ns if str(n["t"]).strip() == "+" + dial
                    or (name.lower() in str(n["t"]).lower() and "+" + dial in str(n["t"]))), None)
        if hit:
            ob.dev.tap(int(hit["cx"]), int(hit["cy"]))
            time.sleep(1.5)
            return True
        ob.dev.swipe(w // 2, int(h * 0.82), w // 2, int(h * 0.37), 250)
        time.sleep(0.5)
    return False


def pass_phone_wall(ob, zenex, dial: str = "224", name: str = "Guinea", wait_s: int = 150) -> bool:
    rng = _pick_range(zenex, dial)
    if not rng:
        ob.log(f"zenex: no live +{dial} range")
        return False
    num = zenex.get_number(rng)["full_number"]
    nat = num[len(dial):]
    ob.log(f"zenex: number +{dial} {nat} from range {rng}")
    if not _pick_country(ob, dial, name):
        ob.log(f"zenex: country +{dial} not found in the list")
        return False
    ed = next((n for n in ob.nodes() if "EditText" in str(n["c"])), None)
    if not ed:
        return False
    U.fill_edit(ob.dev, 0, nat)
    ob.snap("wall_number")
    if not (_tap_text(ob, ["send code", "next", "continue"], 4.0)):
        ob.log("zenex: no send/next button")
        return False
    low = _txt(ob)
    if "whatsapp" in low and "sms" in low:
        _tap_text(ob, ["send code via sms", "send via sms", "sms"], 3.0)
    code = zenex.wait_code(num, wait_s)
    ob.log(f"zenex: sms {'arrived' if code else 'did NOT arrive'}")
    if not code:
        return False
    U.fill_edit(ob.dev, 0, code)
    ob.snap("wall_code")
    _tap_text(ob, ["next", "confirm", "continue"], 4.0)
    end = time.time() + 20
    while time.time() < end:
        low = _txt(ob)
        if "mobile number" not in low and "confirmation code" not in low:
            return True
        time.sleep(1.0)
    return False
