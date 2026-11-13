#!/usr/bin/env python3
"""flow_recorder — walk the FB recovery flow in a real DevTools-attached browser and record
every screen (DOM + selectors + screenshot) so the automation can be written from evidence.

Launches the SAME context the engine uses (mobile 412x915, stealth, own profile) with
--remote-debugging-port, so what we record is what the creator sees.

    PLAYWRIGHT_BROWSERS_PATH=engine/ms-playwright .venv/bin/python tools/flow_recorder.py \
        --port 9222 --out artifacts/flow_trace [--number +39...] [--headed]

Artifacts: <out>/NN_<tag>.json  (url, text, controls, inputs)  and  <out>/NN_<tag>.png
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import otp_v2 as V                                              # noqa: E402


def controls(page) -> list[dict]:
    """Every element a human could click, with the selectors Playwright would need."""
    js = r"""
    () => {
      const out = [];
      const seen = new Set();
      const push = (e) => {
        const t = (e.innerText || e.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ');
        if (!t || t.length > 60) return;
        const key = e.tagName + '|' + t;
        if (seen.has(key)) return;
        seen.add(key);
        out.push({
          tag: e.tagName.toLowerCase(),
          role: e.getAttribute('role') || '',
          type: e.type || '',
          text: t,
          aria: e.getAttribute('aria-label') || '',
          checked: e.getAttribute('aria-checked') || (e.checked === true ? 'true' : ''),
          visible: !!(e.offsetWidth || e.offsetHeight),
        });
      };
      document.querySelectorAll('button,a,[role="button"],[role="radio"],[role="link"],input[type="submit"]').forEach(push);
      return out;
    }"""
    try:
        return page.evaluate(js)
    except Exception:                                            # noqa: BLE001
        return []


def inputs(page) -> list[dict]:
    js = r"""
    () => [...document.querySelectorAll('input,textarea')].map(e => ({
      type: e.type || e.tagName.toLowerCase(), name: e.name || '', id: e.id || '',
      ph: e.placeholder || '', value: e.value || '', visible: !!(e.offsetWidth || e.offsetHeight),
    }))"""
    try:
        return page.evaluate(js)
    except Exception:                                            # noqa: BLE001
        return []


def snapshot(page, out: Path, idx: int, tag: str, extra: dict | None = None) -> dict:
    txt = ""
    try:
        txt = page.inner_text("body")
    except Exception:                                            # noqa: BLE001
        pass
    rec = {
        "n": idx, "tag": tag, "ts": time.time(), "url": page.url,
        "title": (page.title() or "")[:120],
        "text": " | ".join([l.strip() for l in txt.splitlines() if l.strip()])[:700],
        "controls": controls(page),
        "inputs": inputs(page),
    }
    if extra:
        rec.update(extra)
    (out / f"{idx:02d}_{tag}.json").write_text(json.dumps(rec, indent=1))
    try:
        page.screenshot(path=str(out / f"{idx:02d}_{tag}.png"))
    except Exception:                                            # noqa: BLE001
        pass
    print(f"[{idx:02d}] {tag:<22} {page.url[:60]}")
    for c in rec["controls"][:8]:
        print(f"      · {c['tag']:<6} {c['role']:<8} {c['text'][:40]!r} checked={c['checked']}")
    for i in rec["inputs"]:
        if i["visible"]:
            print(f"      > input {i['type']} name={i['name']!r} ph={i['ph']!r}")
    return rec


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--number", default="")
    ap.add_argument("--out", default="artifacts/flow_trace")
    ap.add_argument("--port", type=int, default=9222)
    ap.add_argument("--headed", action="store_true")
    a = ap.parse_args()

    out = Path(a.out)
    if not out.is_absolute():
        out = ROOT / out
    out.mkdir(parents=True, exist_ok=True)

    number = a.number
    if not number:
        from tg_numbers import TgNumbers
        tg = TgNumbers(session="tg_1", service="FB NEW CREATE", country="Italy New Create",
                       mode="get", count=1, log=lambda m: None)
        d = tg.get_number()
        number = d["number"]
        print("bot number:", number)

    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx = V.make_context(pw, "slot1", not a.headed, proxy=None, country="IT",
                             slot=1, profile_mode="slot", profile_class="mobile")
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        i = 0

        def snap(tag, extra=None):
            nonlocal i
            r = snapshot(page, out, i, tag, extra)
            i += 1
            return r

        page.goto(V._identify_url({"is_mobile": True}), wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(1500)
        snap("identify")
        V.dismiss_cookies(page)
        snap("cookies_dismissed")

        f = V.number_field(page)
        if f is None:
            print("no number field — abort")
            return 2
        f.click()
        page.keyboard.type(re.sub(r"\D", "", number), delay=60)
        snap("number_typed", {"number": number})
        page.keyboard.press("Enter")
        page.wait_for_timeout(2500)
        snap("after_enter")

        # walk whatever comes: chooser / confirm-recipient / code
        for step in range(6):
            body = ""
            try:
                body = page.inner_text("body").lower()
            except Exception:                                    # noqa: BLE001
                pass
            if "choose your account" in body:
                snap(f"account_chooser_{step}")
                try:
                    page.locator('[role="button"]:has-text("Facebook")').first.click(timeout=4000)
                    page.wait_for_timeout(1200)
                except Exception:                                # noqa: BLE001
                    pass
                snap(f"account_picked_{step}")
                continue
            if "choose a way" in body:
                snap(f"choose_a_way_{step}")
                V.select_sms(page)
                page.wait_for_timeout(300)
                snap(f"sms_selected_{step}")
                V._tap(page, "Continue")
                page.wait_for_timeout(2000)
                snap(f"after_sms_continue_{step}")
                continue
            if "we'll send a code" in body or "we will send a code" in body:
                snap(f"confirm_recipient_{step}")
                V._tap(page, "Continue")
                page.wait_for_timeout(2000)
                snap(f"after_recipient_continue_{step}")
                continue
            if "enter a code" in body or "we sent a code" in body:
                snap(f"code_screen_{step}")
                break
            snap(f"unknown_{step}")
            break

        # ---- the resend chain the operator described: click 3-4x, then wait
        for k in range(4):
            clicked = False
            for label in ("Didn't get a code?", "I didn't get the code", "Didn't get the code?",
                          "Resend code", "Send code"):
                if V._tap(page, label):
                    clicked = True
                    break
            page.wait_for_timeout(1200)
            snap(f"resend_{k}_clicked", {"clicked": clicked})
        page.wait_for_timeout(10000)
        snap("after_10s_wait")
        ctx.close()

    print("\ntrace written to", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
