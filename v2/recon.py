"""v2 recon — open a page headed, walk a few clicks, dump what is actually there.

Evidence lands in ``logs/v2/<tag>_<ts>/``: PNG + HTML + JSON (url/title/text).

    python -m v2.recon --url https://www.meta.ai/ --click "Log in" --hold 45
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from v2.browser import V2Browser, click_text, log  # noqa: E402

PROBE_JS = """
() => {
  const vis = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const label = (el) => (el.getAttribute('aria-label') || el.name || el.placeholder
      || el.type || '').slice(0, 60);
  const inputs = [...document.querySelectorAll('input,textarea,select')].filter(vis)
      .map(el => ({tag: el.tagName.toLowerCase(), type: el.type || '', name: el.name || '',
                   id: el.id || '', placeholder: (el.placeholder || '').slice(0, 60),
                   aria: (el.getAttribute('aria-label') || '').slice(0, 60),
                   autocomplete: el.getAttribute('autocomplete') || ''}));
  const buttons = [...document.querySelectorAll('button,[role="button"],a[role="button"]')]
      .filter(vis).map(el => ({
        text: (el.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 60),
        aria: (el.getAttribute('aria-label') || '').slice(0, 60),
        type: el.type || '', name: el.name || ''}))
      .filter(b => b.text || b.aria).slice(0, 40);
  const forms = [...document.querySelectorAll('form')].map(f => ({
      action: f.action || '', method: f.method || '',
      fields: [...f.querySelectorAll('input')].map(i => i.name || i.type)}));
  return {url: location.href, title: document.title, inputs, buttons, forms,
          text: (document.body && document.body.innerText || '').slice(0, 4000)};
}
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--click", action="append", default=[])
    ap.add_argument("--wait", type=int, default=6, help="seconds to settle after each step")
    ap.add_argument("--scope", default="recon")
    ap.add_argument("--profile", default="v2_recon")
    ap.add_argument("--hold", type=int, default=0, help="keep the window open N seconds")
    ap.add_argument("--headless", action="store_true")
    args = ap.parse_args()

    with V2Browser(args.profile, headless=args.headless) as br:
        page = br.start()
        page.goto(args.url, wait_until="domcontentloaded", timeout=90_000)
        page.wait_for_timeout(args.wait * 1000)
        steps = [("landing", None)] + [(f"click_{i+1}_{t}", t) for i, t in enumerate(args.click)]
        for name, text in steps:
            if text:
                hit = click_text(page, [text], timeout_ms=8_000)
                log(f"click {text!r} -> {hit or 'NOT FOUND'}")
                page.wait_for_timeout(args.wait * 1000)
            data = br.dump(page, name)
            probe = {}
            try:
                probe = page.evaluate(PROBE_JS)
            except Exception as exc:
                log(f"probe failed: {exc}")
            out = os.path.join(br.ev, f"{name}.probe.json")
            with open(out, "w", encoding="utf-8") as fh:
                json.dump({"dump": data, "probe": probe}, fh, indent=2)
            print(f"\n=== {name} ===")
            print("url  :", data.get("url"))
            print("title:", data.get("title"))
            for i in (probe.get("inputs") or [])[:12]:
                print("  input:", i)
            for b in (probe.get("buttons") or [])[:20]:
                print("  button:", b.get("text") or b.get("aria"), "|", b.get("type"))
            txt = (probe.get("text") or "").replace("\n", " ⏎ ")
            print("  text :", txt[:700])
        if args.hold:
            br.hold_open(f"window stays open {args.hold}s — Ctrl-C to close early")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
