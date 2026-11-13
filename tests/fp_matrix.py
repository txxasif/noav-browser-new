#!/usr/bin/env python3
"""fp_matrix — prove browser creators are actually distinct.

Runs N engine identities through a real Chromium (same flags/stealth wiring as the
channels) and hashes what a server can read: request headers, canvas, WebGL, audio,
navigator/screen. Two slots sharing any of those is a correlation the server can use.

    PLAYWRIGHT_BROWSERS_PATH=engine/ms-playwright .venv/bin/python tests/fp_matrix.py 5

Exit code 0 = all distinct, 1 = collisions found.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.eng_farm import plan, collisions                 # noqa: E402
from engine.eng_stealth import client_hint_headers, stealth_script  # noqa: E402

JS_FP = r"""
() => {
  const c = document.createElement('canvas'); c.width = 240; c.height = 60;
  const x = c.getContext('2d');
  x.textBaseline = 'top'; x.font = '14px Arial';
  x.fillStyle = '#f60'; x.fillRect(0,0,240,60);
  x.fillStyle = '#069'; x.fillText('fingerprint 1234', 4, 20);
  const canvas = c.toDataURL();
  const gl = document.createElement('canvas').getContext('webgl');
  const dbg = gl && gl.getExtension('WEBGL_debug_renderer_info');
  return {
    canvas: canvas,
    webglVendor: dbg ? gl.getParameter(dbg.UNMASKED_VENDOR_WEBGL) : '',
    webglRenderer: dbg ? gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : '',
    ua: navigator.userAgent, platform: navigator.platform,
    cores: navigator.hardwareConcurrency, mem: navigator.deviceMemory,
    touch: navigator.maxTouchPoints, langs: navigator.languages.join(','),
    tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
    screen: [screen.width, screen.height, devicePixelRatio].join('x'),
    plugins: navigator.plugins.length, webdriver: navigator.webdriver,
    mobile: !!(navigator.userAgentData && navigator.userAgentData.mobile),
  };
}
"""


def h(s: str) -> str:
    return hashlib.sha256(str(s).encode()).hexdigest()[:12]


def main(n: int = 5) -> int:
    from playwright.sync_api import sync_playwright

    rows = plan(n, kind="mobile", country="IT", farm="fpcheck", rotate=True)
    seen: dict[str, list[str]] = {}
    print(f"{'slot':<5}{'device':<10}{'canvas':<14}{'gpu':<22}{'tz':<14}{'screen':<12}")
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-blink-features=AutomationControlled"])
        for r in rows:
            ident = r["ident"]
            ctx = b.new_context(
                user_agent=ident["ua"],
                viewport={"width": ident["width"], "height": ident["height"]},
                device_scale_factor=ident.get("dpr", 1),
                is_mobile=bool(ident.get("is_mobile")), has_touch=bool(ident.get("has_touch")),
                screen={"width": ident["width"], "height": ident["height"]},
                locale=r["locale"], timezone_id=r["tz"],
                extra_http_headers=client_hint_headers(ident),
            )
            ctx.add_init_script(stealth_script(ident))
            pg = ctx.new_page()
            pg.goto("about:blank")
            fp = pg.evaluate(JS_FP)
            ctx.close()
            parts = {
                "canvas": h(fp["canvas"]),
                "webgl": h(fp["webglVendor"] + "|" + fp["webglRenderer"]),
                "navigator": h(f"{fp['cores']}|{fp['mem']}|{fp['touch']}|{fp['langs']}|{fp['plugins']}"),
                "screen": h(fp["screen"]),
                "ua": h(fp["ua"]),
            }
            for k, v in parts.items():
                seen.setdefault(k, []).append(f"slot{r['slot']}:{v}")
            print(f"{r['slot']:<5}{r['device']:<10}{parts['canvas']:<14}{fp['webglRenderer'][:20]:<22}"
                  f"{fp['tz']:<14}{fp['screen']:<12}")
            assert fp["webdriver"] is False, f"slot{r['slot']} still exposes navigator.webdriver"
            assert fp["mobile"] is True, f"slot{r['slot']} uaData.mobile is not set"
        b.close()

    # entropy ceiling per bucket: what a *real* browser population can even produce
    from engine.eng_farm import MOBILE, DEVICES
    _gpus = {(DEVICES[d].get("gpu_vendor"), DEVICES[d].get("gpu_renderer")) for d in MOBILE}
    ceiling = {"canvas": n, "webgl": len(_gpus), "ua": n, "screen": n, "navigator": 15}
    bad = []
    for k, vals in seen.items():
        uniq = {v.split(":", 1)[1] for v in vals}
        cap = ceiling.get(k, n)
        ok = len(uniq) >= min(len(vals), cap)
        if not ok:
            dupes = [v for v in vals if [w.split(':', 1)[1] for w in vals].count(v.split(':', 1)[1]) > 1]
            bad.append(f"{k} repeats below the {cap}-value ceiling: {dupes[:4]}")
        print(f"  {k:<10} unique {len(uniq)}/{len(vals)}  (ceiling {cap})")

    fp_collisions = collisions(rows)
    print("\nplan collisions:", fp_collisions or "none")
    print("browser collisions:", bad or "none")
    return 1 if (bad or fp_collisions) else 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 5))
