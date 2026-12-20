"""engine.eng_mix_launch — anti-detect persistent-context launcher (Nova parity).

Verbatim slice from ``engine/run.py`` ``_MetaInstagramRunner`` (no logic change).
Mixed into :class:`engine._MetaInstagramRunner`; ``self`` provides the other
engine helpers (same browser session invariant unchanged). Zero local-repo
dependencies (``store`` only via function-local lazy import).
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import sys
import threading
import time

import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
try:
    from .eng_constants import HERE, _NOVA_FLAGS  # package import
except ImportError:  # top-level `import run` (ENGINE_DIR on sys.path)
    from eng_constants import HERE, _NOVA_FLAGS  # noqa: E402
try:
    from .eng_antidetect import _build_antidetect_script, _get_extension_id_from_manifest, _pin_extensions_in_profile, device_identity, pc_mobile_identity, pc_mobile_models, resolve_timezone  # noqa: E402
except ImportError:
    from eng_antidetect import _build_antidetect_script, _get_extension_id_from_manifest, _pin_extensions_in_profile, device_identity, pc_mobile_identity, pc_mobile_models, resolve_timezone  # noqa: E402
try:
    from .resource_runtime import register_profile  # type: ignore
except ImportError:  # top-level `import run` (ENGINE_DIR on sys.path)
    from resource_runtime import register_profile  # type: ignore  # noqa: E402

_BROWSER_EXE_CACHE: dict[tuple[str, ...], str] = {}
_BROWSER_EXE_LOCK = threading.Lock()
_BROWSER_INSTALL_LOCK = threading.Lock()
_BROWSER_INSTALL_ATTEMPTED = False


def _find_bundled_chromium() -> str | None:
    """Find the bundled Chromium once instead of walking it per slot.

    The old launch path recursively scanned the complete Playwright tree for
    every parallel slot.  At 10–20 slots this duplicated a large amount of
    filesystem work during the exact startup burst where resources are
    already most constrained.
    """
    candidates = (
        os.path.join(HERE, "..", "_internal", "ms-playwright"),
        os.path.join(HERE, "_internal", "ms-playwright"),
        os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""),
        os.path.join(HERE, "ms-playwright"),
    )
    key = tuple(os.path.normcase(os.path.abspath(p)) if p else "" for p in candidates)
    with _BROWSER_EXE_LOCK:
        cached = _BROWSER_EXE_CACHE.get(key)
        if cached:
            return cached
        for root in candidates:
            if not root or not os.path.isdir(root):
                continue
            for current, _dirs, files in os.walk(root):
                for filename in files:
                    if filename.lower() in ("chrome.exe", "chrome"):
                        found = os.path.normpath(os.path.join(current, filename))
                        _BROWSER_EXE_CACHE[key] = found
                        return found
    return None


def _ensure_playwright_browser() -> bool:
    """Install a missing browser once per worker, never once per slot."""
    global _BROWSER_INSTALL_ATTEMPTED
    found = _find_bundled_chromium()
    if found:
        return True
    with _BROWSER_INSTALL_LOCK:
        found = _find_bundled_chromium()
        if found:
            return True
        if _BROWSER_INSTALL_ATTEMPTED:
            return False
        _BROWSER_INSTALL_ATTEMPTED = True
        try:
            import subprocess
            subprocess.run(
                [sys.executable, "-m", "playwright", "install", "chromium", "chromium-headless-shell"],
                check=True,
                timeout=300,
            )
        except Exception:
            return False
    return bool(_find_bundled_chromium())


def _bounded_env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(value, maximum))


def _low_end_enabled() -> bool:
    """True for weak boxes (INSTA_LOW_END=1): tighter RAM/CPU preset.

    Low-end = ~4GB RAM / <=4 CPU / HDD. Each headless Chromium is
    ~150-350MB, so the saving comes from: 1 renderer process (not 3),
    256MB V8 heap (not 512), no background throttling work, no crash
    logging. Pair with --captcha audio (headless-shell, ~100MB lighter
    per slot than the full Chromium needed for the Visual AI extension)
    and Parallel 2-3.
    """
    return os.environ.get("INSTA_LOW_END", "0").strip().lower() in (
        "1", "true", "yes", "on",
    )


def _pc_mode_enabled() -> bool:
    """Use the MetaAuto-AI PC-Mobile contract unless explicitly disabled."""
    raw = os.environ.get("PC_MODE", os.environ.get("META_PROFILE_MODE", "1"))
    return str(raw).strip().lower() in ("1", "true", "yes", "on", "pc", "pc-mobile")


_QUIET_ASYNCIO_INSTALLED = False


def _install_quiet_asyncio_handler() -> None:
    """Silence Playwright's benign driver-teardown traceback.

    Stopping an engine while a slot is still launching kills the Playwright
    driver mid-handshake. The driver connection then raises inside an asyncio
    task nobody awaits, so CPython prints:

        Task exception was never retrieved
        ... Connection.init: Connection closed while reading from the driver

    A second teardown shape lands on deliberate STOP too: the loop is torn
    down while Playwright route/dispatch callbacks are still in flight, so
    its own ``_done_callback``/``_on_route`` raises a bare CancelledError
    into "Exception in callback ..." (empty message, observed 2026-10-04).
    Both are expected noise on STOP (the process exits cleanly), but they
    dump multi-frame tracebacks into the dashboard log where they look like
    a crash — drop ONLY these specific benign shapes; every other asyncio
    error still goes to the default handler.
    """
    global _QUIET_ASYNCIO_INSTALLED
    if _QUIET_ASYNCIO_INSTALLED:
        return
    try:
        import asyncio

        _BENIGN = (
            "Connection closed while reading from the driver",
            "Connection.init",
            "Connection closed",
            "Target page, context or browser has been closed",
        )

        def _handler(loop, context):  # noqa: ANN001
            try:
                exc = context.get("exception")
                text = str(exc) if exc is not None else str(context.get("message") or "")
                if any(b in text for b in _BENIGN):
                    return
                # STOP-teardown CancelledError from Playwright's own dispatch:
                # "Exception in callback Connection.dispatch.<locals>._done_callback()"
                # with an empty CancelledError. Match narrowly (type + callback
                # shape) so real cancellation bugs still surface.
                msg = str(context.get("message") or "")
                try:
                    import asyncio as _aio
                    _cancelled = isinstance(exc, _aio.CancelledError)
                except Exception:
                    _cancelled = ("cancelled" in type(exc).__name__.lower()) if exc is not None else False
                if _cancelled and "exception in callback" in msg.lower() and any(
                    k in msg.lower() for k in (
                        "playwright", "connection.dispatch",
                        "_done_callback", "_on_route",
                    )
                ):
                    return
            except Exception:
                pass
            try:
                loop.default_exception_handler(context)
            except Exception:
                pass

        # Current loop (if any).
        try:
            asyncio.get_event_loop().set_exception_handler(_handler)
        except Exception:
            pass

        # Loops created later (Playwright starts its driver on its own thread).
        class _QuietPolicy(asyncio.DefaultEventLoopPolicy):  # type: ignore[misc]
            def new_event_loop(self):  # noqa: D102
                loop = super().new_event_loop()
                try:
                    loop.set_exception_handler(_handler)
                except Exception:
                    pass
                return loop

        try:
            asyncio.set_event_loop_policy(_QuietPolicy())
        except Exception:
            pass
        _QUIET_ASYNCIO_INSTALLED = True
    except Exception:
        pass


class EngineLaunchMixin:
    def _launch(self):
        # Android Web Engine backend (default). Set META_BROWSER_ENGINE=classic
        # to restore the legacy Playwright launcher below.
        try:
            from .eng_awe_launch import awe_engine_enabled, launch_awe
        except Exception:  # top-level `import run` / direct sys.path import
            try:
                from eng_awe_launch import awe_engine_enabled, launch_awe
            except Exception:
                awe_engine_enabled = None
        if awe_engine_enabled is not None and awe_engine_enabled():
            return launch_awe(self)
        w = self.w
        # Fresh profile per run (new account each time), but persistent/warm for
        # the duration of the run. Override with NOVA_PROFILE_DIR/INSTA_PROFILE_DIR.
        override = os.environ.get("NOVA_PROFILE_DIR") or os.environ.get("INSTA_PROFILE_DIR")
        base = os.path.join(os.getcwd(), "profiles")
        os.makedirs(base, exist_ok=True)
        # Nova site-launcher parity: one device = one persistent profile dir.
        # Reopen the account's creation-time dir (cookies, storage, Meta device
        # ids) instead of a fresh one, unless another browser holds it.
        _pin = getattr(self, "profile_dir_pin", None)
        if _pin and os.path.isdir(_pin):
            try:
                from warm_pool import lock_holder_alive
                _busy = lock_holder_alive(_pin)
            except Exception:
                _busy = False
            if _busy:
                self.log('[⚠️] Creation profile is in use — falling back to a fresh profile.')
                _pin = None
        else:
            _pin = None
        if _pin:
            prof = _pin
            self.log(f'[📱] Reusing creation device profile: {os.path.basename(_pin)}')
        elif override:
            override = os.path.expanduser(override)
            # slot_id may be a STRING (the test harnesses pass an id like
            # "test_meta_20260928_..."): int() raised and killed the launch.
            # A non-numeric slot is a single dedicated profile -> slot 1.
            try:
                slot_num = int(getattr(w, "slot_id", 1) or 1)
            except (TypeError, ValueError):
                slot_num = 1
            if slot_num > 1 and os.environ.get("INSTA_ALLOW_SHARED_PROFILE", "0") not in ("1", "true", "yes"):
                prof = os.path.join(override, f"slot_{slot_num}")
                self.log(f'[⚠️] Partitioning shared profile override for slot {slot_num}.')
            else:
                prof = override
        else:
            prof = os.path.join(base, f"insta_{w.slot_id}_{time.time_ns()}")
        # Set ownership before any fallible setup so the worker's finally path
        # can always release the registry entry.
        w.user_data_dir = prof
        register_profile(prof)
        if not override:
            # Register before pruning so a just-created slot can never remove
            # its own directory during a concurrent launch burst.
            self._prune_profiles(base)
        os.makedirs(prof, exist_ok=True)

        # Disable Chrome Password Manager & Save Password Bubble in profile, and
        # (re)stamp a CLEAN exit marker. Called again right before every launch
        # attempt: if a previous attempt died hard, the retry on the same profile
        # would otherwise show Chrome's "Restore pages? Chromium didn't shut down
        # correctly" bubble (seen on Windows headed runs).
        def _mark_profile_clean():
            try:
                default_dir = os.path.join(prof, "Default")
                os.makedirs(default_dir, exist_ok=True)
                pref_file = os.path.join(default_dir, "Preferences")
                prefs = {}
                if os.path.isfile(pref_file):
                    try:
                        with open(pref_file, "r", encoding="utf-8") as f:
                            prefs = json.load(f)
                    except Exception:
                        prefs = {}
                prefs["credentials_enable_service"] = False
                p_dict = prefs.setdefault("profile", {})
                if isinstance(p_dict, dict):
                    p_dict["password_manager_enabled"] = False
                    p_dict["exit_type"] = "Normal"
                    p_dict["exited_cleanly"] = True
                    content_settings = p_dict.setdefault("default_content_setting_values", {})
                    if isinstance(content_settings, dict):
                        content_settings["notifications"] = 2
                with open(pref_file, "w", encoding="utf-8") as f:
                    json.dump(prefs, f)

                local_state_file = os.path.join(prof, "Local State")
                local_state = {}
                if os.path.isfile(local_state_file):
                    try:
                        with open(local_state_file, "r", encoding="utf-8") as f:
                            local_state = json.load(f)
                    except Exception:
                        local_state = {}
                ls_profile = local_state.setdefault("profile", {})
                if isinstance(ls_profile, dict):
                    ls_profile["password_manager_enabled"] = False
                    # Crash-restore state also lives in Local State on some
                    # builds — stamp it clean there too.
                    ls_profile["exit_type"] = "Normal"
                    ls_profile["exited_cleanly"] = True
                with open(local_state_file, "w", encoding="utf-8") as f:
                    json.dump(local_state, f)
            except Exception:
                pass

        _mark_profile_clean()

        proxy = w._get_proxy_config()
        # Install BEFORE the driver starts so its event loop inherits the
        # handler (Playwright runs the driver on its own loop/thread).
        _install_quiet_asyncio_handler()
        if self.core and hasattr(self.core, "sync_playwright"):
            w.playwright = self.core.sync_playwright().start()
        else:
            from playwright.sync_api import sync_playwright
            w.playwright = sync_playwright().start()
        # Keep UA + Client Hints consistent with the real browser build.
        self._chrome_full = self._detect_chrome_version(w)

        # Profile selection.  PC-Mobile is the consumer Meta AI contract from
        # the MetaAuto-AI recon; PC_MODE=0 keeps the older stock-mobile path.
        self.is_mobile = (os.environ.get("INSTA_DEVICE_MODE", "mobile").lower() != "desktop")
        _seed = os.path.basename(str(prof).rstrip("/")) or str(getattr(w, "slot_id", "ig"))
        _pinned = getattr(self, "device_model", None)
        _pc_models = pc_mobile_models()
        pc_mode = bool(self.is_mobile and _pc_mode_enabled()
                       and (not _pinned or _pinned in _pc_models))
        if self.is_mobile:
            if pc_mode:
                ident = pc_mobile_identity(_seed, model=_pinned if _pinned in _pc_models else None)
                self.log(
                    f'[📱] Browser profile: PC-Mobile ({ident["model"]} / Android '
                    f'{ident["android_version"]} / Chrome {self._chrome_full})'
                )
            else:
                # Deterministic per-profile identity: diverse across accounts,
                # stable on resume, and shared by the launcher and init script.
                if os.environ.get("INSTA_DEVICE_VARY", "1").strip().lower() in ("0", "false", "no"):
                    ident = {
                        "model": "SM-S928B", "android_version": "14",
                        "ua_os": "Linux; Android 14; SM-S928B", "platform": "Linux armv8l",
                        "gpu_vendor": "Qualcomm", "gpu_renderer": "Adreno (TM) 750",
                        "hw": 8, "mem": 8, "max_touch": 5,
                        "screen": {"width": 393, "height": 852, "pixelRatio": 3},
                        "profile_mode": "stock-mobile",
                    }
                else:
                    ident = device_identity(_seed)
                self.log(f'[📱] Browser profile: Stock Mobile (Android / Touch) — {ident["model"]} / {ident["gpu_renderer"]}')
            # Pinned per account (Nova parity): reuse the creation-time model so
            # every resume/open presents the SAME phone.
            if _pinned and not pc_mode:
                ident = dict(ident, model=_pinned,
                             ua_os=f"Linux; Android {ident.get('android_version', '14')}; {_pinned}")
            self._device_ident = ident
            self.profile_mode = ident.get("profile_mode", "pc-mobile" if pc_mode else "stock-mobile")
            model = ident["model"]
            self.device_model = model
            ua = (f"Mozilla/5.0 ({ident['ua_os']}) AppleWebKit/537.36 "
                  f"(KHTML, like Gecko) Chrome/{self._chrome_full} Mobile Safari/537.36")
            _screen = ident.get("screen") or {"width": 393, "height": 852}
            viewport = {"width": int(_screen["width"]), "height": int(_screen["height"])}
            scale = 3
            touch = True
            platform = ident["platform"]
            gpu_vendor = ident["gpu_vendor"]
            gpu_renderer = ident["gpu_renderer"]
        else:
            pc_mode = False
            self._device_ident = None
            self.profile_mode = "desktop"
            ua = (f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                  f"(KHTML, like Gecko) Chrome/{self._chrome_full} Safari/537.36")
            viewport = {"width": 1280, "height": 800}
            scale = 1
            touch = False
            platform = "Linux x86_64"
            gpu_vendor = "Intel"
            gpu_renderer = "Intel(R) UHD Graphics 630"
            self.log('[🖥️] Browser profile: Desktop (Linux x86_64 / 1280x800)')
        self.device_ua = ua
        try:
            with open(os.path.join(prof, "device.json"), "w", encoding="utf-8") as _df:
                import json as _json
                _json.dump({
                    "model": getattr(self, "device_model", model if self.is_mobile else "desktop"),
                    "ua": ua,
                    "profile_mode": getattr(self, "profile_mode", "unknown"),
                    "viewport": viewport,
                    "timezone": (self._device_ident or {}).get("timezone", "")
                    if self.is_mobile else "",
                }, _df)
        except Exception:
            pass

        # Bundle the reCAPTCHA solver extension into every automation profile if requested.
        args = list(_NOVA_FLAGS)
        # High-density / low-memory profile (default on; INSTA_LOW_MEM=0 disables).
        # Headless Chromium's real footprint is ~150-350 MB, so these cuts let a
        # low-end box run 10+ headless slots. GPU/compositing off (headless uses
        # SwiftShader anyway), a capped V8 heap and a renderer limit keep each
        # browser small; WebGL is still spoofed by the anti-detect init script.
        if os.environ.get("INSTA_LOW_MEM", "1") != "0":
            renderer_limit = _bounded_env_int("INSTA_RENDERER_LIMIT", 1, 1, 8)
            v8_heap_mb = _bounded_env_int("INSTA_V8_HEAP_MB", 128 if _low_end_enabled() else 192, 128, 2048)
            args += [
                "--disable-gpu",
                "--disable-gpu-compositing",
                "--disable-accelerated-2d-canvas",
                "--disable-software-rasterizer",
                "--disable-background-networking",
                f"--js-flags=--max-old-space-size={v8_heap_mb}",
                f"--renderer-process-limit={renderer_limit}",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                "--disable-logging",
                "--disable-crash-reporter",
            ]
            # INSTA_INPROCESS_AUDIO=1: run Chromium's audio service inside the
            # browser process instead of a dedicated audio process per slot
            # (--disable-features=AudioServiceOutOfProcess; ~1 process and
            # ~10MB PSS saved per browser). Safe for this engine: pages run
            # muted (--mute-audio), the audio-captcha solver downloads the mp3
            # via the request API and transcribes with in-process Whisper
            # (eng_mix_audio.py) so it never touches the audio service, and
            # WebAudio fingerprint surfaces render in the renderer regardless
            # of where the audio service lives. Opt-in (default off) so stock
            # behavior is byte-identical unless requested.
            if os.environ.get("INSTA_INPROCESS_AUDIO", "0").strip().lower() in (
                "1", "true", "yes", "on",
            ):
                # A second --disable-features occurrence merges with _NOVA_FLAGS'
                # list (established Chromium/Playwright pattern).
                args += ["--disable-features=AudioServiceOutOfProcess"]
            # INSTA_DENSE_RENDER=1: cap compositor/raster parallelism per
            # browser (all three are real cc/base switches, verified against
            # Chromium source). 30 renderers x N raster threads oversubscribe
            # 12 cores; 1 raster thread + main-threaded animation/scroll keeps
            # output correct while cutting thread/context-switch churn.
            # Automation-safe: scrolling/clicks/waits are DOM-driven and the
            # YOLO captcha solver is ML-tolerant to sub-perceptual raster
            # differences. Deliberately NOT included: any fingerprint-visible
            # switch (e.g. force-prefers-reduced-motion is matchMedia-visible).
            # Opt-in (default off); A/B on a few slots before fleet-wide use.
            if os.environ.get("INSTA_DENSE_RENDER", "0").strip().lower() in (
                "1", "true", "yes", "on",
            ):
                args += [
                    "--num-raster-threads=1",
                    "--disable-threaded-animation",
                    "--disable-threaded-scrolling",
                    "--disable-checker-imaging",
                ]
            # INSTA_MAX_IMAGE_MB=N: cap the per-image decoded-bitmap cache
            # (real switch; Fuchsia production ships =10). IG pages are
            # image-heavy and the default cap scales with box RAM (generous on
            # 30GB). A 1080x1350 photo decodes to ~6MB, so anything >=32MB
            # only touches abnormally large images. Unset = stock behavior.
            _max_img = os.environ.get("INSTA_MAX_IMAGE_MB", "").strip()
            if _max_img:
                try:
                    _max_img_mb = max(16, min(int(_max_img), 512))
                    args += [f"--max-decoded-image-size-mb={_max_img_mb}"]
                except (TypeError, ValueError):
                    pass
        # Suppress the "Chrome for Testing v… is only for automated testing"
        # infobar (CfT's "user education UI"). CfT reads a JSON config via
        # --chrome-for-testing-config; keys are camelCase (verified against
        # chrome/browser/chrome_for_testing/config.cc). Written per-profile so
        # nothing leaks into user data.
        try:
            _cft_cfg = os.path.join(prof, "cft_config.json")
            with open(_cft_cfg, "w", encoding="utf-8") as _cf:
                _cf.write('{"enableUserEducationUI": false}')
            args.append(f"--chrome-for-testing-config={_cft_cfg}")
        except Exception:
            pass
        # Headed tiling: IG/Meta windows open on the LEFT half (small cascade
        # per slot so parallel slots don't stack exactly); TG browsers tile
        # RIGHT (warm_pool._TG_TILE). Without this the later-booted TG window
        # lands on top of the IG onboarding mid-typing.
        if not bool(getattr(w, "is_headless", False)):
            if pc_mode:
                # Keep the visible window consistent with the emulated
                # viewport; a 500px tiled window makes the PC-Mobile contract
                # incoherent even though the page viewport is correct.
                args += [f"--window-size={viewport['width']},{viewport['height']}"]
            # INSTA_UI_MODE controls the headed window strategy:
            #   new (default) — Wayland-native visible windows, exactly like the
            #     "new" branch: the compositor owns focus, so automation can
            #     NEVER steal the user's keystrokes mid-typing. Window position
            #     is not set (Wayland ignores it).
            #   isolated — force --ozone-platform=x11 for left/right tiling and
            #     run on the private virtual display (virtual_display.py).
            elif os.environ.get("INSTA_UI_MODE", "new").strip().lower() in ("new", "desktop", "wayland"):
                args += ["--window-size=500,950"]
            else:
                try:
                    _cascade = (abs(hash(str(getattr(w, "slot_id", 1)))) % 4) * 40
                except Exception:
                    _cascade = 0
                # --ozone-platform=x11: on Wayland sessions Chrome ignores
                # --window-position (windows stack and "jump"); Xwayland runs on
                # :0, so force X11 and the tiling above actually applies.
                args += ["--window-size=500,950", f"--window-position={_cascade},0"]
                if sys.platform.startswith("linux"):
                    args += ["--ozone-platform=x11"]
            # INSTA_START_MINIMIZED=1: open headed windows minimized so slot
            # launches never steal OS focus from your terminal. Restore from
            # the taskbar whenever you want to watch.
            if os.environ.get("INSTA_START_MINIMIZED", "") == "1":
                args += ["--start-minimized"]
        captcha_mode = getattr(self, "captcha_mode", os.environ.get("CAPTCHA_MODE", "extension")).lower()
        ext_dir = os.environ.get("RECAPTCHA_EXT_DIR")
        if not ext_dir or not os.path.isdir(ext_dir):
            ext_dir = os.path.join(HERE, "extensions", "Captcha")
        if not os.path.isdir(ext_dir):
            ext_dir = os.path.join(HERE, "..", "extensions", "Captcha")
        if not os.path.isdir(ext_dir):
            ext_dir = os.path.join(HERE, "extensions", "recaptcha_solver")
        if not os.path.isdir(ext_dir):
            ext_dir = os.path.join(HERE, "..", "extensions", "recaptcha_solver")

        is_headless_launch = bool(getattr(w, "is_headless", False))
        # Headless extension support: Playwright's default headless is the
        # chromium-headless-shell, which CANNOT load unpacked extensions. The
        # 'chromium' channel opts into Chrome's NEW headless mode (full Chromium)
        # which DOES support extensions — so the Visual AI captcha extension can
        # run headless. Opt out with INSTA_HEADLESS_EXTENSION=0.
        headless_ext_ok = (is_headless_launch
                           and os.environ.get("INSTA_HEADLESS_EXTENSION", "1") != "0")
        have_ext = (captcha_mode == "extension"
                    and (not is_headless_launch or headless_ext_ok)
                    and os.path.isdir(ext_dir)
                    and os.environ.get("INSTA_NO_EXTENSION") != "1")
        use_new_headless = bool(have_ext and is_headless_launch)
        if (captcha_mode == "extension" and is_headless_launch
                and os.path.isdir(ext_dir) and not headless_ext_ok):
            self.log('[🧩] Background mode: headless shell cannot load extensions — Audio STT first (Visual on Visible fallback)…')
        if have_ext:
            ext_dir = os.path.normpath(ext_dir).replace("\\", "/")
            args += [f"--load-extension={ext_dir}",
                     f"--disable-extensions-except={ext_dir}"]
            # Pin extension in profile Preferences so Chromium activates it immediately
            try:
                manifest_path = os.path.join(ext_dir, "manifest.json")
                ext_id = _get_extension_id_from_manifest(manifest_path, ext_dir)
                if ext_id and prof:
                    _pin_extensions_in_profile(prof, [ext_id])
            except Exception:
                pass
            ext_name = "JA Captcha (Visual AI)" if "Captcha" in ext_dir else "reCAPTCHA Solver"
            if use_new_headless:
                self.log(f'[🧩] Extension: {ext_name} (loaded & pinned) — headless via channel=chromium (new headless)')
            else:
                self.log(f'[🧩] Extension: {ext_name} (loaded & pinned)')
        elif captcha_mode == "none":
            self.log('[⚡] Captcha solver: Disabled (pool session — no captcha required)')
        else:
            self.log('[🎙️] Captcha solver: Offline Audio STT (Whisper / Vosk)')

        launch_kwargs = dict(
            user_data_dir=prof,
            headless=w.is_headless,
            proxy=proxy,
            user_agent=ua,
            viewport=viewport,
            device_scale_factor=scale,
            is_mobile=self.is_mobile,
            has_touch=touch,
            args=args,
            ignore_default_args=["--enable-automation"],
        )
        if pc_mode:
            # Keep Accept-Language clean via extra_http_headers; Sec-CH-UA-*
            # Client Hints are now set natively via CDP Emulation.setUserAgentOverride
            # (below) so high-entropy hints are ONLY sent after Accept-CH (zero CORS
            # breakage and zero unsolicited-header bot tells).
            launch_kwargs.update(
                screen={"width": viewport["width"], "height": viewport["height"]},
                locale="en-US",
                timezone_id=(self._device_ident or {}).get("timezone") or "America/New_York",
                color_scheme="light",
                extra_http_headers={"Accept-Language": "en-US,en;q=0.9"},
            )
            # Also pass --user-agent on CLI so ServiceWorkerGlobalScope never leaks HeadlessChrome
            launch_kwargs["args"] = list(launch_kwargs["args"]) + [f"--user-agent={ua}"]
        # Nova parity (visible runs): Nova opens a plain Chrome window sized
        # 400x820 with --touch-events and scale 1.0 — no CDP device-metrics
        # emulation. Playwright viewport/is_mobile/device_scale_factor is what
        # makes the window look like an emulator, so drop it for Meta signup
        # AND IG onboarding (same device). INSTA_NOVA_WINDOW=0 disables.
        if (getattr(self, "_nova_window", True) and self.is_mobile and not w.is_headless
                and os.environ.get("INSTA_NOVA_WINDOW", "1").strip().lower() not in ("0", "false", "no", "off")):
            for _k in ("viewport", "device_scale_factor", "screen"):
                launch_kwargs.pop(_k, None)
            launch_kwargs["no_viewport"] = True
            launch_kwargs["is_mobile"] = False
            launch_kwargs["args"] = list(launch_kwargs["args"]) + [
                "--window-size=400,820", "--force-device-scale-factor=1.0",
                "--touch-events=enabled", "--enable-viewport",
                "--use-mobile-user-agent",
            ]
        bundled_bin = _find_bundled_chromium()

        if bundled_bin and os.path.isfile(bundled_bin):
            launch_kwargs["executable_path"] = bundled_bin
            launch_kwargs.pop("channel", None)
        elif use_new_headless:
            # Full Chromium (new headless) instead of the extension-less
            # headless shell, so the Visual AI captcha extension loads headless.
            launch_kwargs["channel"] = "chromium"

        # -- Headless parity assertion (INSTA_HEADLESS_STRICT, default ON) -----
        # Ported from meta_auto_ai: Headless must behave 100% like Visible for
        # anything that touches Instagram. The one way it can silently differ is
        # the Visual AI extension failing to load (the extension-less headless
        # shell, or a fallback launch that dropped `channel`) while the run
        # quietly proceeds on the weaker Audio STT solver — which Google then
        # rate-limits ("automated queries"). _verify_headless_parity() below
        # PROVES the extension's MV3 service worker is alive, and refuses to
        # start (or relaunches pinned to full Chromium) otherwise.
        # INSTA_HEADLESS_STRICT=0 restores the old silent-fallback behaviour.
        _strict_headless = bool(
            is_headless_launch
            and have_ext
            and str(os.environ.get("INSTA_HEADLESS_STRICT", "1")).strip().lower()
            not in ("0", "false", "no", "off")
        )

        # Resilient multi-engine launch: bundled Chromium is standard and has 100% unpacked extension support.
        # Fall back to Chrome/Edge if bundled Chromium is missing or fails.
        launched = False

        if not launched:
            try:
                _mark_profile_clean()
                w.context = w.playwright.chromium.launch_persistent_context(**launch_kwargs)
                self.log('[🌐] Engine: bundled Chromium (anti-detect enabled)')
                launched = True
            except Exception as exc:
                self.log(f'[⚠️] Bundled Chromium launch failed ({exc}), trying fallbacks…')

        if not launched:
            candidates = [
                ("system Google Chrome", {"channel": "chrome"}),
                ("system Microsoft Edge", {"channel": "msedge"}),
            ]
            system_bins = []
            if os.name == "nt":
                local_app = os.environ.get("LOCALAPPDATA", "")
                prog = os.environ.get("ProgramFiles", "C:\\Program Files")
                prog_x86 = os.environ.get("ProgramFiles(x86)", "C:\\Program Files (x86)")
                system_bins = [
                    os.path.join(prog, "Google\\Chrome\\Application\\chrome.exe"),
                    os.path.join(prog_x86, "Google\\Chrome\\Application\\chrome.exe"),
                    os.path.join(local_app, "Google\\Chrome\\Application\\chrome.exe"),
                    os.path.join(prog_x86, "Microsoft\\Edge\\Application\\msedge.exe"),
                    os.path.join(prog, "Microsoft\\Edge\\Application\\msedge.exe"),
                    os.path.join(prog, "BraveSoftware\\Brave-Browser\\Application\\brave.exe"),
                ]
            else:
                for b in ("/usr/bin/google-chrome-stable", "/usr/bin/google-chrome", "/usr/bin/chromium-browser", "/usr/bin/chromium"):
                    if os.path.isfile(b):
                        system_bins.append(b)

            for sb in system_bins:
                if sb and os.path.isfile(sb):
                    candidates.append((f"executable ({os.path.basename(sb)})", {"executable_path": sb}))

            candidates.append(("bundled Chromium", {}))

            for desc, extra in candidates:
                try:
                    kw = dict(launch_kwargs)
                    kw.pop("executable_path", None)
                    if "channel" in extra:
                        kw["channel"] = extra["channel"]
                    elif not use_new_headless:
                        kw.pop("channel", None)
                    kw.update(extra)
                    _mark_profile_clean()
                    w.context = w.playwright.chromium.launch_persistent_context(**kw)
                    self.log(f'[🌐] Engine: {desc} (anti-detect enabled)')
                    launched = True
                    break
                except Exception:
                    pass

            if not launched:
                # Missing runtimes are a packaging problem.  Coordinate the
                # repair once per worker instead of letting every slot launch
                # its own installer and fallback storm.
                self.log('[⏳] Missing Playwright browser — one shared install attempt…')
                if _ensure_playwright_browser():
                    kw = dict(launch_kwargs)
                    kw.pop("executable_path", None)
                    kw.pop("channel", None)
                    _mark_profile_clean()
                    try:
                        w.context = w.playwright.chromium.launch_persistent_context(**kw)
                        self.log('[🌐] Engine: bundled Chromium (newly installed)')
                        launched = True
                    except Exception as exc:
                        self.log(f'[❌] Post-install browser launch failed: {exc}')
                else:
                    self.log('[❌] Shared Playwright browser install unavailable; aborting this slot.')
            if not launched:
                try:
                    _mark_profile_clean()
                    w.context = w.playwright.chromium.launch_persistent_context(**launch_kwargs)
                except Exception as exc:
                    self.log(f'[❌] Browser launch failed after fallback: {exc}')
        # Headless must run identical to Visible: PROVE the Visual AI extension
        # actually loaded, or refuse (INSTA_HEADLESS_STRICT, default ON).
        if _strict_headless:
            self._verify_headless_parity(ext_dir, launch_kwargs, w)
        # Block third-party ads/analytics/trackers at the network layer. Cuts
        # page weight, memory and load time during signup. Env-gated:
        # INSTA_BLOCK_TRACKERS=0 disables (for A/B). Only well-known
        # non-essential domains are blocked — nothing Meta/Instagram/Google
        # reCAPTCHA or the mail providers need. One route per domain so
        # non-matching requests are never intercepted (no per-request cost).
        if os.environ.get("INSTA_BLOCK_TRACKERS", "1") != "0":
            _blocked_hosts = (
                "doubleclick.net", "google-analytics.com", "googletagmanager.com",
                "googlesyndication.com", "googleadservices.com", "adservice.google.com",
                "amazon-adsystem.com", "scorecardresearch.com", "quantserve.com",
                "criteo.com", "criteo.net", "taboola.com", "outbrain.com",
                "hotjar.com", "mixpanel.com", "segment.com", "segment.io",
                "optimizely.com", "newrelic.com", "nr-data.net", "appsflyer.com",
                "adjust.com", "branch.io", "ads-twitter.com", "analytics.tiktok.com",
            )
            _blocked_n = 0
            for _host in _blocked_hosts:
                try:
                    w.context.route(f"**{_host}**", lambda route: route.abort())
                    _blocked_n += 1
                except Exception:
                    pass
            if _blocked_n:
                self.log(f'[🚫] Ad/tracker blocking on ({_blocked_n} domains; INSTA_BLOCK_TRACKERS=0 to disable).')
        # Block heavy video/audio streams and web fonts during signup (keeps images & captcha 100% untouched)
        if os.environ.get("INSTA_BLOCK_MEDIA", "1") != "0":
            try:
                def _abort_heavy(route):
                    try:
                        req = route.request
                        rt = req.resource_type
                        if rt in ("media", "font"):
                            route.abort()
                        elif "logging_client_events" in req.url or "/tr/" in req.url or "google-analytics" in req.url:
                            route.abort()
                        else:
                            route.continue_()
                    except Exception:
                        pass
                w.context.route("**/*", _abort_heavy)
                self.log('[🚫] Video/audio media, web fonts & telemetry blocked (images/captcha untouched).')
            except Exception:
                pass
        # Extra low-level leak patches (CDP/webdriver/plugins/chrome.runtime).
        # The PC-Mobile contract uses the inline init script only.  The
        # playwright-stealth package injects its own userAgentData brands and
        # can contradict the real Chromium version, which may freeze Meta's
        # Sign-up button.  Keep it available for the legacy stock profile.
        if not pc_mode:
            try:
                from playwright_stealth import Stealth
                Stealth(
                    navigator_user_agent_override=ua,
                    navigator_platform_override=platform,
                    navigator_languages_override=("en-US", "en"),
                    webgl_vendor_override=gpu_vendor,
                    webgl_renderer_override=gpu_renderer,
                ).apply_stealth_sync(w.context)
                self.log('[🛡️] Stealth patches applied (stock profile).')
            except Exception as exc:
                self.log(f'[⚠️] Stealth skipped: {exc}')
        else:
            self.log('[🛡️] Stealth: inline profile only (PC-Mobile parity).')
        # Port of anti-detect fingerprinting (Page.addScriptToEvaluateOnNewDocument).
        try:
            w.context.add_init_script(_build_antidetect_script(
                ua, self._chrome_full, is_mobile=self.is_mobile,
                identity=getattr(self, "_device_ident", None)))
            self.log('[🧬] Anti-detect fingerprint injected.')
        except Exception as exc:
            self.log(f'[⚠️] Anti-detect inject failed: {exc}')
        try:
            w.context.on("close", lambda: w.on_browser_closed())
        except Exception:
            pass
        self.page = w.context.pages[0] if w.context.pages else w.context.new_page()
        w.page = self.page
        # Native CDP Client Hints & Hardware Concurrency override (Paradigm A+ parity)
        if pc_mode and self.is_mobile:
            try:
                _cdp = w.context.new_cdp_session(self.page)
                _full = self._chrome_full or "130.0.0.0"
                _maj = _full.split(".")[0]
                _ident = getattr(self, "_device_ident", None) or {}
                _cdp.send("Emulation.setUserAgentOverride", {
                    "userAgent": ua,
                    "acceptLanguage": "en-US,en;q=0.9",
                    "platform": _ident.get("platform", "Linux armv8l"),
                    "userAgentMetadata": {
                        "brands": [
                            {"brand": "Not(A:Brand", "version": "99"},
                            {"brand": "Chromium", "version": _maj},
                            {"brand": "Google Chrome", "version": _maj},
                        ],
                        "fullVersionList": [
                            {"brand": "Not(A:Brand", "version": "99.0.0.0"},
                            {"brand": "Chromium", "version": _full},
                            {"brand": "Google Chrome", "version": _full},
                        ],
                        "fullVersion": _full,
                        "platform": "Android",
                        "platformVersion": f"{_ident.get('android_version', '14')}.0.0",
                        "architecture": "",
                        "model": _ident.get("model", "SM-S918B"),
                        "mobile": True,
                        "bitness": "",
                        "wow64": False,
                    },
                })
                try:
                    _cdp.send("Emulation.setHardwareConcurrencyOverride", {
                        "hardwareConcurrency": int(_ident.get("hw", 8)),
                    })
                except Exception:
                    pass
            except Exception:
                pass

    # ------------------------------------------------------------------ #
    # Headless parity: prove headless == visible, or refuse to run
    # (ported from meta_auto_ai/engine/eng_mix_launch.py)
    # ------------------------------------------------------------------ #
    def _verify_headless_parity(self, ext_dir, launch_kwargs, w):
        """PROVE the Visual AI captcha extension actually loaded, or fail.

        The extension is a Manifest V3 extension whose only runtime artefact is
        a service worker. When it loads, that worker appears in
        ``context.service_workers``; when the extension-less headless shell (or
        a fallback launch that dropped ``channel``) is used, it is silently
        absent and the run proceeds on the weaker Audio STT solver. This turns
        that silent downgrade into a hard, named failure.
        """
        ext_name = ("JA Captcha (Visual AI)" if "Captcha" in str(ext_dir)
                    else "reCAPTCHA Solver")

        def _worker_alive(deadline=12.0):
            # MV3 workers can start lazily, so poke a page to trigger
            # activation, then poll briefly before declaring it dead.
            try:
                pg = (w.context.pages[0] if w.context.pages
                      else w.context.new_page())
                try:
                    pg.goto("about:blank", timeout=15000)
                except Exception:
                    pass
            except Exception:
                pass
            end = time.time() + deadline
            while time.time() < end:
                try:
                    if w.context.service_workers:
                        return True
                except Exception:
                    pass
                time.sleep(0.5)
            return False

        if _worker_alive():
            self.log(f'[🧩] Headless parity OK — {ext_name} service worker is live '
                     f'(identical captcha solver to Visible).')
            return True

        # Not alive. One rescue attempt: relaunch pinned to full Chromium, since
        # the headless shell is the only reason the worker would be missing.
        self.log(f'[❌] Headless parity FAILED: {ext_name} did not load '
                 f'(channel={launch_kwargs.get("channel")!r}). Refusing to start '
                 f'a session on the weaker Audio STT solver.')
        try:
            w.context.close()
        except Exception:
            pass
        kw = dict(launch_kwargs)
        kw["channel"] = "chromium"
        try:
            w.context = w.playwright.chromium.launch_persistent_context(**kw)
        except Exception as exc:
            raise RuntimeError(
                f"Headless parity: {ext_name} did not load and the new-headless "
                f"relaunch failed ({exc}). Headless cannot run identical to "
                f"Visible here. Install the full Chromium build "
                f"(`playwright install chromium`) or run visible (dashboard "
                f"'Visible' / headless=0). To accept the weaker Audio STT solver "
                f"instead, set INSTA_HEADLESS_STRICT=0.") from exc
        if _worker_alive():
            self.log('[🧩] Headless parity OK after new-headless relaunch.')
            return True
        raise RuntimeError(
            f"Headless parity: {ext_name} still did not load after relaunching "
            f"with channel='chromium'. Headless cannot run identical to Visible "
            f"on this machine. Run visible, or set INSTA_HEADLESS_STRICT=0 to "
            f"accept Audio STT.")
