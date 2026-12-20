"""eng_stealth — the JS surface Meta/IG actually fingerprints, patched coherently.

The Meta/IG engine already ships `_ANTIDETECT_TEMPLATE`, but the browser-side channels
(OTP Lab v2, Via) opened a plain Playwright context: correct UA and viewport, then a raw
Chromium telling the truth about itself (SwiftShader WebGL, empty plugins, `webdriver`,
no `chrome.runtime`, no media devices, WebRTC host IP). That mismatch is the cheapest
"this is automation" signal FB has.

This module builds one init script per identity. Everything is derived from the identity
(OS, Chrome major, screen, GPU, seed) so a profile keeps the *same* canvas/audio hash
across visits — random-per-load noise is itself a fingerprint.

    from engine.eng_stealth import stealth_script, client_hint_headers
    ctx.add_init_script(stealth_script(ident))
    headers.update(client_hint_headers(ident))
"""
from __future__ import annotations

import hashlib
import json

# GPU strings per OS — a Windows UA reporting "SwiftShader" is an instant flag.
_GPU = {
    "windows": [
        ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 6600 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ],
    "macos": [
        ("Google Inc. (Apple)", "ANGLE (Apple, Apple M1 Pro, OpenGL 4.1)"),
        ("Google Inc. (Apple)", "ANGLE (Apple, Apple M2, OpenGL 4.1)"),
    ],
    "linux": [
        ("Google Inc. (Intel)", "ANGLE (Intel, Mesa Intel(R) UHD Graphics 630 (CFL GT2), OpenGL 4.6)"),
        ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 1650/PCIe/SSE2, OpenGL 4.6.0)"),
    ],
}

# NB: every Chrome UA contains "AppleWebKit", so that token must never decide the OS.
_OS_KEY = (("windows nt", "windows"), ("win32", "windows"), ("win64", "windows"),
           ("linux", "linux"), ("x11", "linux"),
           ("macintosh", "macos"), ("mac os x", "macos"), ("darwin", "macos"), ("macintel", "macos"))

_VOICES = [
    "Microsoft David - English (United States)", "Microsoft Zira - English (United States)",
    "Google US English", "Samantha", "Alex",
]


def _seed(ident: dict) -> int:
    """Explicit per-profile seed wins: two slots on the same phone model must still get
    different canvas/audio noise, otherwise their JS hashes collide."""
    if ident.get("noise_seed"):
        return int(ident["noise_seed"])
    raw = f"{ident.get('ua','')}|{ident.get('width')}x{ident.get('height')}|{ident.get('platform','')}"
    return int(hashlib.sha256(raw.encode()).hexdigest(), 16)


def _os_key(ident: dict) -> str:
    blob = f"{ident.get('os','')} {ident.get('platform','')} {ident.get('ua','')}".lower()
    blob = blob.replace("applewebkit", "")          # would otherwise read as macOS
    for needle, key in _OS_KEY:
        if needle in blob:
            return key
    return "windows"


def is_mobile_identity(ident: dict) -> bool:
    """A 393x852 viewport with touch MUST advertise mobile hints, and vice versa."""
    if ident.get("is_mobile") or ident.get("mobile"):
        return True
    blob = f"{ident.get('platform','')} {ident.get('ua','')} {ident.get('os','')}".lower()
    return ("android" in blob or "iphone" in blob or "mobile safari" in blob
            or "armv8" in blob or "arm64" in blob)


def client_hint_headers(ident: dict) -> dict:
    """Full, *consistent* client-hint set with spec-valid fullVersionList."""
    if is_mobile_identity(ident):
        major = str(ident.get("major") or "151")
        full_ver = str(ident.get("full_version") or f"{major}.0.0.0")
        model = str(ident.get("model") or "SM-S918B")
        android = str(ident.get("android_version") or "14")
        ch_ua = ident.get("ch_ua") or (f'"Not=A?Brand";v="99", "Chromium";v="{major}", '
                                       f'"Google Chrome";v="{major}"')
        ch_full_list = (f'"Not=A?Brand";v="99.0.0.0", "Chromium";v="{full_ver}", '
                        f'"Google Chrome";v="{full_ver}"')
        return {
            "sec-ch-ua": ch_ua,
            "sec-ch-ua-mobile": "?1",                    # <- the whole point
            "sec-ch-ua-platform": '"Android"',
            "sec-ch-ua-platform-version": f'"{android}.0.0"',
            "sec-ch-ua-arch": '""',
            "sec-ch-ua-bitness": '""',
            "sec-ch-ua-model": f'"{model}"',
            "sec-ch-ua-full-version": f'"{full_ver}"',
            "sec-ch-ua-full-version-list": ch_full_list,
            "accept-language": "en-US,en;q=0.9",
        }
    os_key = _os_key(ident)
    major = str(ident.get("major") or "140")
    full_ver = str(ident.get("full_version") or f"{major}.0.0.0")
    plat = {"windows": "Windows", "macos": "macOS", "linux": "Linux"}[os_key]
    ver = {"windows": "15.0.0", "macos": "14.6.1", "linux": "6.5.0"}[os_key]
    ch_ua = ident.get("ch_ua") or f'"Not=A?Brand";v="99", "Chromium";v="{major}", "Google Chrome";v="{major}"'
    ch_full_list = f'"Not=A?Brand";v="99.0.0.0", "Chromium";v="{full_ver}", "Google Chrome";v="{full_ver}"'
    return {
        "sec-ch-ua": ch_ua,
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": f'"{plat}"',
        "sec-ch-ua-platform-version": f'"{ver}"',
        "sec-ch-ua-arch": '"x86"' if os_key == "windows" else '"arm"' if os_key == "macos" else '"x86"',
        "sec-ch-ua-bitness": '"64"',
        "sec-ch-ua-model": '""',
        "sec-ch-ua-full-version": f'"{full_ver}"',
        "sec-ch-ua-full-version-list": ch_full_list,
        "accept-language": "en-US,en;q=0.9",
    }


def stealth_script(ident: dict) -> str:
    """One init script: deterministic per-profile noise, native-looking patches."""
    os_key = _os_key(ident)
    # A phone identity must report the phone's GPU. Falling back to the desktop pool here
    # made every Android profile advertise Intel/NVIDIA ANGLE — five creators, two hashes.
    if ident.get("gpu_vendor") and ident.get("gpu_renderer"):
        gpu = (ident["gpu_vendor"], ident["gpu_renderer"])
    else:
        gpu_pool = _GPU[os_key]
        gpu = gpu_pool[_seed(ident) % len(gpu_pool)]
    mobile = is_mobile_identity(ident)
    cfg = {
        "mobile": mobile,
        "model": ident.get("model") or "",
        "android": ident.get("android_version") or "14",
        "maxTouch": 5 if mobile else 0,
        "os": os_key,
        "major": int(ident.get("major") or 140),
        "width": int(ident.get("width") or 1366),
        "height": int(ident.get("height") or 768),
        "platform": ("Linux armv8l" if mobile else
                     {"windows": "Win32", "macos": "MacIntel", "linux": "Linux x86_64"}[os_key]),
        "gpuVendor": gpu[0],
        "gpuRenderer": gpu[1],
        "cores": int(ident.get("cores") or (8 if os_key != "macos" else 10)),
        "mem": int(ident.get("mem") or 8),
        "seed": _seed(ident) & 0xFFFFFFFF,
        "voices": _VOICES,
    }
    return _TEMPLATE.replace("__CFG__", json.dumps(cfg))


_TEMPLATE = r"""
(() => {
  const CFG = __CFG__;
  const def = (obj, prop, value) => {
    try { Object.defineProperty(obj, prop, { get: () => value, configurable: true, enumerable: true }); }
    catch (e) {}
  };
  // ---- native-looking patches (Function.prototype.toString proxy) -------------
  const nativeSrc = new WeakMap();
  const origToString = Function.prototype.toString;
  Function.prototype.toString = new Proxy(origToString, {
    apply(target, thisArg, args) {
      if (nativeSrc.has(thisArg)) return nativeSrc.get(thisArg);
      return Reflect.apply(target, thisArg, args);
    }
  });
  const patch = (fn, name) => {
    try {
      nativeSrc.set(fn, 'function ' + (name || '') + '() { [native code] }');
    } catch (e) {}
    return fn;
  };

  // ---- deterministic PRNG (same profile -> same canvas/audio hash) ----------
  let s = CFG.seed >>> 0;
  const rnd = () => { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; };

  // ---- navigator -------------------------------------------------------------
  def(Navigator.prototype, 'webdriver', false);
  def(Navigator.prototype, 'platform', CFG.platform);
  def(Navigator.prototype, 'vendor', 'Google Inc.');
  def(Navigator.prototype, 'hardwareConcurrency', CFG.cores);
  def(Navigator.prototype, 'deviceMemory', CFG.mem);
  def(Navigator.prototype, 'maxTouchPoints', CFG.maxTouch);
  def(Navigator.prototype, 'languages', ['en-US', 'en']);
  def(Navigator.prototype, 'language', 'en-US');
  def(Navigator.prototype, 'pdfViewerEnabled', !CFG.mobile);
  def(Navigator.prototype, 'doNotTrack', null);

  if (CFG.mobile) {
    // Real Android Chrome has NO desktop PDF viewer plugins
    try {
      const emptyP = Object.create(PluginArray.prototype);
      Object.defineProperty(emptyP, 'length', { get: patch(() => 0, 'get length'), enumerable: true });
      Object.defineProperty(emptyP, 'item', { value: patch(() => null, 'item') });
      Object.defineProperty(emptyP, 'namedItem', { value: patch(() => null, 'namedItem') });
      Object.defineProperty(emptyP, 'refresh', { value: patch(() => {}, 'refresh') });
      Object.defineProperty(emptyP, Symbol.iterator, { value: patch(function* () {}, '[Symbol.iterator]') });
      def(Navigator.prototype, 'plugins', emptyP);
      const emptyM = Object.create(MimeTypeArray.prototype);
      Object.defineProperty(emptyM, 'length', { get: patch(() => 0, 'get length'), enumerable: true });
      Object.defineProperty(emptyM, 'item', { value: patch(() => null, 'item') });
      Object.defineProperty(emptyM, 'namedItem', { value: patch(() => null, 'namedItem') });
      Object.defineProperty(emptyM, Symbol.iterator, { value: patch(function* () {}, '[Symbol.iterator]') });
      def(Navigator.prototype, 'mimeTypes', emptyM);
    } catch (e) {}
  } else {
    const mkPlugin = (name, filename, desc) => {
      const p = Object.create(Plugin.prototype);
      def(p, 'name', name); def(p, 'filename', filename); def(p, 'description', desc); def(p, 'length', 1);
      return p;
    };
    const plugins = [
      mkPlugin('PDF Viewer', 'internal-pdf-viewer', 'Portable Document Format'),
      mkPlugin('Chrome PDF Viewer', 'internal-pdf-viewer', 'Portable Document Format'),
      mkPlugin('Chromium PDF Viewer', 'internal-pdf-viewer', 'Portable Document Format'),
    ];
    def(Navigator.prototype, 'plugins', plugins);
    def(Navigator.prototype, 'mimeTypes', []);
    try {
      Object.defineProperty(Navigator.prototype.plugins, 'item', { value: patch(() => null, 'item'), configurable: true });
      Object.defineProperty(Navigator.prototype.plugins, 'namedItem', { value: patch(() => null, 'namedItem'), configurable: true });
      Object.defineProperty(Navigator.prototype.plugins, 'refresh', { value: patch(() => {}, 'refresh'), configurable: true });
    } catch (e) {}
  }

  // ---- userAgentData (high-entropy hints must match the headers) ------------
  const uaData = {
    brands: [
      { brand: 'Not=A?Brand', version: '99' },
      { brand: 'Chromium', version: String(CFG.major) },
      { brand: 'Google Chrome', version: String(CFG.major) },
    ],
    mobile: !!CFG.mobile,
    platform: CFG.mobile ? 'Android' : (CFG.os === 'macos' ? 'macOS' : CFG.os === 'windows' ? 'Windows' : 'Linux'),
    getHighEntropyValues: patch(function (hints) {
      return Promise.resolve({
        architecture: CFG.mobile ? '' : 'x86', bitness: CFG.mobile ? '' : '64',
        model: CFG.mobile ? CFG.model : '',
        platformVersion: CFG.mobile ? CFG.android + '.0.0' : (CFG.os === 'windows' ? '15.0.0' : '14.0.0'),
        uaFullVersion: CFG.major + '.0.0.0', fullVersionList: this.brands, wow64: false,
      });
    }, 'getHighEntropyValues'),
    toJSON: patch(function () { return { brands: this.brands, mobile: this.mobile, platform: this.platform }; }, 'toJSON'),
  };
  def(Navigator.prototype, 'userAgentData', uaData);

  // ---- screen ---------------------------------------------------------------
  def(Screen.prototype, 'width', CFG.width);
  def(Screen.prototype, 'height', CFG.height);
  def(Screen.prototype, 'availWidth', CFG.width);
  def(Screen.prototype, 'availHeight', CFG.height - 40);
  def(Screen.prototype, 'colorDepth', 24);
  def(Screen.prototype, 'pixelDepth', 24);
  def(window, 'outerWidth', CFG.width);
  def(window, 'outerHeight', CFG.height);

  // ---- WebGL (mobile GPU caps + strip desktop-only S3TC/BPTC extensions) ----
  const DESKTOP_ONLY_EXTS = new Set([
    'WEBGL_compressed_texture_s3tc', 'WEBGL_compressed_texture_s3tc_srgb',
    'EXT_texture_compression_bptc', 'EXT_texture_compression_rgtc',
    'WEBGL_compressed_texture_pvrtc', 'WEBKIT_WEBGL_compressed_texture_s3tc',
  ]);
  const wrapGL = (proto) => {
    if (!proto) return;
    const orig = proto.getParameter;
    proto.getParameter = patch(function (p) {
      if (p === 37445 || p === 7936) return CFG.gpuVendor;
      if (p === 37446 || p === 7937) return CFG.gpuRenderer;
      if (CFG.mobile && (p === 3379 || p === 34024 || p === 34076)) return 16384;
      if (CFG.mobile && p === 3386) return new Int32Array([16384, 16384]);
      return orig.apply(this, arguments);
    }, 'getParameter');
    if (CFG.mobile && proto.getSupportedExtensions) {
      const origExts = proto.getSupportedExtensions;
      proto.getSupportedExtensions = patch(function () {
        const l = origExts.apply(this, arguments);
        return Array.isArray(l) ? l.filter(x => !DESKTOP_ONLY_EXTS.has(x)) : l;
      }, 'getSupportedExtensions');
    }
    if (CFG.mobile && proto.getExtension) {
      const origExt = proto.getExtension;
      proto.getExtension = patch(function (name) {
        if (DESKTOP_ONLY_EXTS.has(String(name || ''))) return null;
        return origExt.apply(this, arguments);
      }, 'getExtension');
    }
  };
  wrapGL(window.WebGLRenderingContext && WebGLRenderingContext.prototype);
  wrapGL(window.WebGL2RenderingContext && WebGL2RenderingContext.prototype);

  // ---- Synchronous about:blank iframe guard (stops iframe prototype bypass) -
  if (CFG.mobile) {
    const seenWin = new WeakSet();
    seenWin.add(window);
    const patchIframeWin = (w) => {
      try {
        if (!w || seenWin.has(w)) return;
        seenWin.add(w);
        if (w.Navigator && w.Navigator.prototype) {
          def(w.Navigator.prototype, 'webdriver', false);
          def(w.Navigator.prototype, 'platform', CFG.platform);
          def(w.Navigator.prototype, 'pdfViewerEnabled', false);
          try {
            const ep = Object.create(w.PluginArray.prototype);
            Object.defineProperty(ep, 'length', { get: () => 0, enumerable: true });
            def(w.Navigator.prototype, 'plugins', ep);
          } catch (_) {}
        }
        wrapGL(w.WebGLRenderingContext && w.WebGLRenderingContext.prototype);
        wrapGL(w.WebGL2RenderingContext && w.WebGL2RenderingContext.prototype);
      } catch (_) {}
    };
    try {
      const cwDesc = Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, 'contentWindow');
      if (cwDesc && cwDesc.get) {
        Object.defineProperty(HTMLIFrameElement.prototype, 'contentWindow', {
          get: patch(function () { const w = cwDesc.get.call(this); patchIframeWin(w); return w; }, 'get contentWindow'),
          configurable: true, enumerable: true,
        });
      }
    } catch (_) {}
  }

  // ---- canvas + audio: DOUBLE-READ-STABLE deterministic per-profile noise ---
  const hashBit = (seed, idx) => {
    let x = (seed ^ Math.imul(idx + 1, 2654435761)) >>> 0;
    x = Math.imul(x ^ (x >>> 16), 2246822507) >>> 0;
    x = Math.imul(x ^ (x >>> 13), 3266489909) >>> 0;
    return ((x ^ (x >>> 16)) >>> 0) & 1;
  };
  const cToDataURL = HTMLCanvasElement.prototype.toDataURL;
  HTMLCanvasElement.prototype.toDataURL = patch(function () {
    try {
      const w = this.width, h = this.height;
      if (w > 16 && h > 16 && w <= 2048 && h <= 2048) {
        const clone = document.createElement('canvas');
        clone.width = w; clone.height = h;
        const cctx = clone.getContext('2d');
        if (cctx) {
          cctx.drawImage(this, 0, 0);
          const d = cctx.getImageData(0, 0, Math.min(16, w), Math.min(16, h));
          for (let i = 0; i < d.data.length; i += 4) {
            if (d.data[i + 3] > 0) {
              const delta = hashBit(CFG.seed, i);
              d.data[i] = d.data[i] < 255 ? d.data[i] + delta : d.data[i] - delta;
            }
          }
          cctx.putImageData(d, 0, 0);
          return cToDataURL.apply(clone, arguments);
        }
      }
    } catch (e) {}
    return cToDataURL.apply(this, arguments);
  }, 'toDataURL');
  const gID = CanvasRenderingContext2D.prototype.getImageData;
  CanvasRenderingContext2D.prototype.getImageData = patch(function () {
    const out = gID.apply(this, arguments);
    try {
      const lim = Math.min(out.data.length, 16 * 16 * 4);
      for (let i = 0; i < lim; i += 4) {
        if (out.data[i + 3] > 0) {
          const delta = hashBit(CFG.seed, i);
          out.data[i] = out.data[i] < 255 ? out.data[i] + delta : out.data[i] - delta;
        }
      }
    } catch (e) {}
    return out;
  }, 'getImageData');
  if (window.AnalyserNode) {
    const gFD = AnalyserNode.prototype.getFloatFrequencyData;
    AnalyserNode.prototype.getFloatFrequencyData = patch(function (arr) {
      gFD.apply(this, arguments);
      try { for (let i = 0; i < Math.min(arr.length, 128); i++) arr[i] += (hashBit(CFG.seed, i) ? 1 : -1) * 1e-4; } catch (e) {}
      return arr;
    }, 'getFloatFrequencyData');
  }

  // ---- permissions / media devices / speech --------------------------------
  if (navigator.permissions && navigator.permissions.query) {
    const q = navigator.permissions.query.bind(navigator.permissions);
    navigator.permissions.query = patch(function (p) {
      if (p && p.name === 'notifications') return Promise.resolve({ state: 'denied', onchange: null });
      return q(p);
    }, 'query');
  }
  if (navigator.mediaDevices && navigator.mediaDevices.enumerateDevices) {
    navigator.mediaDevices.enumerateDevices = patch(function () {
      if (CFG.mobile) {
        // Real Android Chrome returns empty device labels before permission (never Realtek/USB webcam)
        return Promise.resolve([
          { deviceId: '', kind: 'audioinput', label: '', groupId: '' },
          { deviceId: '', kind: 'videoinput', label: '', groupId: '' },
          { deviceId: '', kind: 'audiooutput', label: '', groupId: '' },
        ]);
      }
      return Promise.resolve([
        { deviceId: 'default', kind: 'audioinput', label: 'Default - Microphone (Realtek(R) Audio)', groupId: 'g1' },
        { deviceId: 'default', kind: 'audiooutput', label: 'Default - Speakers (Realtek(R) Audio)', groupId: 'g1' },
        { deviceId: 'cam1', kind: 'videoinput', label: 'Integrated Camera (04f2:b6d9)', groupId: 'g2' },
      ]);
    }, 'enumerateDevices');
  }
  if (window.speechSynthesis) {
    const vList = CFG.mobile ? ['Google US English'] : CFG.voices;
    speechSynthesis.getVoices = patch(() => vList.map((v, idx) => ({ name: v, lang: 'en-US', default: idx === 0, localService: true, voiceURI: v })), 'getVoices');
  }

  // ---- chrome object + connection + battery --------------------------------
  if (!window.chrome) window.chrome = {};
  if (!CFG.mobile) {
    // Android Chrome exposes no chrome.app / csi / loadTimes — adding them is a tell.
    window.chrome.runtime = window.chrome.runtime || { id: undefined, connect: patch(() => {}, 'connect'), sendMessage: patch(() => {}, 'sendMessage') };
    window.chrome.app = window.chrome.app || { isInstalled: false, InstallState: { DISABLED: 'disabled' }, RunningState: { RUNNING: 'running' } };
    window.chrome.csi = window.chrome.csi || patch(() => ({ onloadT: Date.now(), startE: Date.now() - 1200, pageT: 900 }), 'csi');
    window.chrome.loadTimes = window.chrome.loadTimes || patch(() => ({ commitLoadTime: (Date.now() / 1000) - 1.2, finishDocumentLoadTime: (Date.now() / 1000) - 0.4 }), 'loadTimes');
  }
  if (CFG.mobile) {
    // coarse pointer + orientation are how mobile pages branch
    try {
      const mm = window.matchMedia.bind(window);
      window.matchMedia = patch(function (q) {
        if (/pointer:\s*coarse/.test(q)) return { matches: true, media: q, addEventListener() {}, removeEventListener() {} };
        if (/hover:\s*none/.test(q)) return { matches: true, media: q, addEventListener() {}, removeEventListener() {} };
        return mm(q);
      }, 'matchMedia');
    } catch (e) {}
    try {
      Object.defineProperty(window.screen, 'orientation', { configurable: true, value: { type: 'portrait-primary', angle: 0, addEventListener() {}, removeEventListener() {} } });
    } catch (e) {}
    def(navigator, 'standalone', false);
    if (window.visualViewport) { def(window.visualViewport, 'scale', 1); }
  }
  if (navigator.connection) {
    def(navigator.connection, 'rtt', 50);
    def(navigator.connection, 'downlink', 10);
    def(navigator.connection, 'effectiveType', '4g');
    def(navigator.connection, 'saveData', false);
  }
  if (navigator.getBattery) {
    navigator.getBattery = patch(() => Promise.resolve({
      charging: true, chargingTime: 0, dischargingTime: Infinity, level: 0.87,
      addEventListener: patch(() => {}, 'addEventListener'), removeEventListener: patch(() => {}, 'removeEventListener'),
    }), 'getBattery');
  }

  // ---- WebRTC: never leak the host/private IP ------------------------------
  const RTC = window.RTCPeerConnection || window.webkitRTCPeerConnection;
  if (RTC) {
    const Patched = function (cfg) {
      const pc = new RTC(cfg);
      const orig = pc.createOffer.bind(pc);
      pc.createOffer = function () {
        return orig().then(offer => {
          if (offer && offer.sdp) {
            offer.sdp = offer.sdp.replace(/a=candidate:.*(host|srflx).*\r\n/g, '');
          }
          return offer;
        });
      };
      return pc;
    };
    Patched.prototype = RTC.prototype;
    window.RTCPeerConnection = patch(Patched, 'RTCPeerConnection');
  }
})();
"""


def mouse_jitter(px: int, py: int, seed: int = 0) -> list:
    """Simple bezier-ish path for `page.mouse.move` so taps are not teleports."""
    import random
    rng = random.Random(seed)
    steps, pts = rng.randint(6, 12), []
    cx, cy = rng.randint(-60, 60), rng.randint(-40, 40)
    for i in range(1, steps + 1):
        t = i / steps
        x = px * t + cx * (1 - t) * t
        y = py * t + cy * (1 - t) * t
        pts.append((int(x + rng.uniform(-1, 1)), int(y + rng.uniform(-1, 1))))
    return pts
