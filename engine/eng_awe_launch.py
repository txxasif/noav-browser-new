"""engine.eng_awe_launch — Android Web Engine backend for Meta Creator.

Replaces the stock Playwright launcher with the standalone
``android-web-engine`` (AWE) runtime while keeping Meta Creator's existing
sync-Playwright flow untouched:

  * Patchright (sync API) instead of stock Playwright
  * AWE's 20-phone persona catalogue (``awe_engine.personas``)
  * AWE's CDP overrides (native UA / Client-Hints metadata, device metrics,
    touch, timezone, hardwareConcurrency)
  * AWE's main-world Android parity init script
  * AWE's Android AOSP font sandbox (FONTCONFIG_FILE)
  * Proxy exit-IP -> timezone / locale / geolocation

The rest of the package still sees the same ``w.context`` / ``w.page`` /
``self.page`` objects (sync Playwright-compatible Patchright objects), so
``meta_signup``, ``ensure_meta_verified`` and the phone/2FA steps run unchanged.

Selected by default; set ``META_BROWSER_ENGINE=classic`` to restore the old
launcher.  ``AWE_DIR`` overrides the android-web-engine checkout location.
"""
from __future__ import annotations

import asyncio
import importlib
import importlib.util
import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))


def awe_engine_enabled() -> bool:
    val = (os.environ.get("META_BROWSER_ENGINE") or "awe").strip().lower()
    return val not in ("classic", "legacy", "old", "playwright", "0", "false", "off", "no")


def awe_root() -> str:
    return os.path.abspath(
        os.environ.get("AWE_DIR")
        or os.path.join(_HERE, "..", "..", "android-web-engine")
    )


def load_awe():
    """Import the standalone android-web-engine as the ``awe_engine`` package.

    Meta Creator already owns the name ``engine``, so AWE's package is loaded
    under a private alias.  Its internal relative imports resolve inside it.
    """
    root = awe_root()
    if "awe_engine" not in sys.modules:
        eng_dir = os.path.join(root, "engine")
        init_py = os.path.join(eng_dir, "__init__.py")
        if not os.path.isfile(init_py):
            raise RuntimeError(f"Android Web Engine not found at {root!r} (set AWE_DIR)")
        spec = importlib.util.spec_from_file_location(
            "awe_engine", init_py, submodule_search_locations=[eng_dir]
        )
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Could not load Android Web Engine package from {eng_dir!r}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["awe_engine"] = mod
        spec.loader.exec_module(mod)
    personas = importlib.import_module("awe_engine.personas")
    stealth = importlib.import_module("awe_engine.stealth")
    launcher = importlib.import_module("awe_engine.launcher")
    proxy_geo = importlib.import_module("awe_engine.proxy_geo")
    return root, personas, stealth, launcher, proxy_geo


def _run_coro(coro):
    """Run an async helper (proxy geo lookup) from this sync worker thread."""
    try:
        return asyncio.run(coro)
    except RuntimeError:
        # A loop is already running in this thread (rare) — use a helper thread.
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=1) as ex:
            return ex.submit(asyncio.run, coro).result()


def _resolve_geo(proxy_geo, proxy_cfg):
    # Match AWE's SessionManager (resolve_geo=True): resolve the egress IP ->
    # timezone / locale even for a direct connection (a system VPN changes the
    # exit country without a Playwright proxy dict).
    try:
        return _run_coro(proxy_geo.resolve_proxy_geo(proxy_cfg))
    except Exception:
        pass
    return dict(proxy_geo.DEFAULT_GEO)


def _mark_profile_clean(prof: str) -> None:
    """Suppress password-manager bubbles and crash-restore state (classic parity)."""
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
            ls_profile["exit_type"] = "Normal"
            ls_profile["exited_cleanly"] = True
        with open(local_state_file, "w", encoding="utf-8") as f:
            json.dump(local_state, f)
    except Exception:
        pass


def _prepare_profile(self):
    """Profile directory selection — same contract as EngineLaunchMixin._launch."""
    w = self.w
    override = os.environ.get("NOVA_PROFILE_DIR") or os.environ.get("INSTA_PROFILE_DIR")
    base = os.path.join(os.getcwd(), "profiles")
    os.makedirs(base, exist_ok=True)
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
    w.user_data_dir = prof
    try:
        from .resource_runtime import register_profile  # type: ignore
    except Exception:
        try:
            from resource_runtime import register_profile  # type: ignore
        except Exception:
            register_profile = None
    if register_profile:
        try:
            register_profile(prof)
        except Exception:
            pass
    if not override:
        try:
            self._prune_profiles(base)
        except Exception:
            pass
    os.makedirs(prof, exist_ok=True)
    _mark_profile_clean(prof)
    return prof


def launch_awe(self):
    """Launch the AWE (Patchright sync) context for this Meta Creator slot."""
    w = self.w
    root, personas, stealth, awelaunch, proxy_geo = load_awe()
    prof = _prepare_profile(self)

    # ---- Persona -----------------------------------------------------------
    seed = os.path.basename(str(prof).rstrip("/")) or str(getattr(w, "slot_id", 1))
    handset_key = None
    pinned = getattr(self, "device_model", None)
    if pinned:
        for h in personas.ANDROID_HANDSETS:
            if h.get("model") == pinned or h.get("key") == pinned:
                handset_key = h["key"]
                break
    persona = personas.generate_persona(seed=seed, handset_key=handset_key)
    self._awe_persona = persona
    self.is_mobile = True
    self.profile_mode = "awe-android"
    self.device_model = persona["model"]

    # ---- Proxy + geo -------------------------------------------------------
    proxy_cfg = getattr(w, "_override_proxy_cfg", None) or w._get_proxy_config()
    geo = _resolve_geo(proxy_geo, proxy_cfg)
    self._awe_geo = geo

    # ---- Browser binary + version -----------------------------------------
    browser_bin = os.environ.get("AWE_CHROMIUM_BIN") or awelaunch.find_browser_binary()
    chrome_full = awelaunch.get_chrome_version(browser_bin)
    self._chrome_full = chrome_full
    ua = (
        f"Mozilla/5.0 (Linux; Android {persona['android_version']}; {persona['model']}) "
        f"AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{chrome_full} Mobile Safari/537.36"
    )
    self.device_ua = ua

    # Fill the legacy identity fields read by other mixins.
    self._device_ident = {
        "model": persona["model"],
        "android_version": persona["android_version"],
        "ua_os": f"Linux; Android {persona['android_version']}; {persona['model']}",
        "platform": persona.get("platform", "Linux armv81"),
        "gpu_vendor": persona["gpu_vendor"],
        "gpu_renderer": persona["gpu_renderer"],
        "hw": persona["cores"],
        "mem": persona["mem"],
        "max_touch": persona.get("max_touch", 5),
        "screen": {"width": int(persona["width"]), "height": int(persona["height"]),
                   "pixelRatio": float(persona["dpr"])},
        "profile_mode": self.profile_mode,
        "timezone": geo.get("timezone", "America/New_York"),
        "brand": persona.get("brand", ""),
        "key": persona.get("key", ""),
    }
    try:
        with open(os.path.join(prof, "device.json"), "w", encoding="utf-8") as _df:
            json.dump({
                "model": persona["model"],
                "ua": ua,
                "profile_mode": self.profile_mode,
                "viewport": {"width": int(persona["width"]), "height": int(persona["height"])},
                "timezone": geo.get("timezone", ""),
                "engine": "android-web-engine",
                "persona_key": persona.get("key", ""),
            }, _df)
    except Exception:
        pass

    # ---- Args --------------------------------------------------------------
    args = [
        f"--fingerprint={persona['seed_int']}",
        "--fingerprint-platform=android",
        f"--fingerprint-platform-version={persona['android_version']}",
        f"--fingerprint-hardware-concurrency={persona['cores']}",
        f"--timezone={geo.get('timezone', 'America/New_York')}",
        f"--lang={geo.get('locale', 'en-US')}",
        "--enable-webgl",
        "--enable-unsafe-swiftshader",
        "--disable-blink-features=AutomationControlled",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--disable-background-timer-throttling",
        "--disable-renderer-backgrounding",
        "--disable-dev-shm-usage",
        "--disable-component-update",
        "--disable-default-apps",
        f"--renderer-process-limit={max(1, min(8, int(os.environ.get('AWE_RENDERER_LIMIT', '2') or 2)))}",
        f"--js-flags=--max-old-space-size={max(128, min(1024, int(os.environ.get('AWE_V8_HEAP_MB', '256') or 256)))}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        "--metrics-recording-only",
        "--password-store=basic",
        "--use-mock-keychain",
        "--disable-save-password-bubble",
        "--disable-session-crashed-bubble",
        "--no-sandbox",
        "--disable-setuid-sandbox",
    ]

    # Captcha extension (same bundle the classic launcher loads).
    ext_dir = os.environ.get("RECAPTCHA_EXT_DIR") or ""
    if not ext_dir or not os.path.isdir(ext_dir):
        ext_dir = os.path.join(root, "..", "meta_creator", "extensions", "Captcha")
    if not os.path.isdir(ext_dir):
        ext_dir = os.path.join(os.path.dirname(_HERE), "extensions", "Captcha")
    captcha_mode = getattr(self, "captcha_mode", "extension")
    have_ext = (
        captcha_mode == "extension"
        and os.path.isdir(ext_dir)
        and os.environ.get("INSTA_NO_EXTENSION") != "1"
    )
    if have_ext:
        ext_dir = os.path.normpath(ext_dir).replace("\\", "/")
        args += [f"--load-extension={ext_dir}", f"--disable-extensions-except={ext_dir}"]
        try:
            try:
                from .eng_antidetect import _get_extension_id_from_manifest, _pin_extensions_in_profile
            except Exception:
                from eng_antidetect import _get_extension_id_from_manifest, _pin_extensions_in_profile
            ext_id = _get_extension_id_from_manifest(os.path.join(ext_dir, "manifest.json"), ext_dir)
            if ext_id:
                _pin_extensions_in_profile(prof, [ext_id])
        except Exception:
            pass
        self.log(f'[🧩] Captcha extension: {os.path.basename(ext_dir)} (loaded via AWE/Chrome)')
    else:
        # AWE's base args include --disable-extensions; add it only when no ext.
        args.append("--disable-extensions")

    if not bool(getattr(w, "is_headless", False)):
        args += ["--window-size=500,950"]

    fontconf = os.path.join(root, "fonts", "android-fonts.conf")
    env = os.environ.copy()
    if os.path.isfile(fontconf):
        env["FONTCONFIG_FILE"] = os.path.abspath(fontconf)
    env["TZ"] = geo.get("timezone", "America/New_York")

    # ---- Launch via Patchright (sync) -------------------------------------
    from patchright.sync_api import sync_playwright
    self.log(f'[🤖] Engine: Android Web Engine (Patchright sync) | {persona["brand"]} {persona["model"]} / Android {persona["android_version"]} | Chrome {chrome_full}')
    self.log(f'[🌍] Geo: {geo.get("country", "US")} {geo.get("timezone", "America/New_York")} {geo.get("locale", "en-US")} | ip={geo.get("ip", "?")}')
    w.playwright = sync_playwright().start()
    ctx = w.playwright.chromium.launch_persistent_context(
        user_data_dir=prof,
        executable_path=browser_bin,
        headless=bool(getattr(w, "is_headless", False)),
        env=env,
        proxy=proxy_cfg,
        user_agent=ua,
        viewport={"width": int(persona["width"]), "height": int(persona["height"])},
        screen={"width": int(persona["width"]), "height": int(persona["height"])},
        device_scale_factor=float(persona["dpr"]),
        is_mobile=True,
        has_touch=True,
        locale=geo.get("locale", "en-US"),
        timezone_id=geo.get("timezone", "America/New_York"),
        geolocation=geo.get("geolocation"),
        permissions=["geolocation"] if geo.get("geolocation") else [],
        args=args,
        ignore_default_args=["--enable-automation"],
    )
    w.context = ctx
    try:
        ctx.on("close", lambda: w.on_browser_closed())
    except Exception:
        pass
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    self.page = page
    w.page = page

    # ---- CDP overrides (AWE parity, sync flavour) --------------------------
    cdp = ctx.new_cdp_session(page)
    cdp.send("Page.enable")
    meta = awelaunch.build_cdp_user_agent_metadata(persona, chrome_full)
    cdp.send("Emulation.setUserAgentOverride", {
        "userAgent": ua,
        "acceptLanguage": geo.get("accept_language", "en-US,en;q=0.9"),
        "platform": persona.get("platform", "Linux armv81"),
        "userAgentMetadata": meta,
    })
    cdp.send("Emulation.setDeviceMetricsOverride", {
        "width": int(persona["width"]),
        "height": int(persona["height"]),
        "deviceScaleFactor": float(persona["dpr"]),
        "mobile": True,
        "screenWidth": int(persona["width"]),
        "screenHeight": int(persona["height"]),
        "screenOrientation": {"type": "portraitPrimary", "angle": 0},
    })
    cdp.send("Emulation.setTouchEmulationEnabled", {
        "enabled": True,
        "maxTouchPoints": int(persona.get("max_touch", 5)),
    })
    cdp.send("Emulation.setTimezoneOverride", {"timezoneId": geo.get("timezone", "America/New_York")})
    try:
        cdp.send("Emulation.setHardwareConcurrencyOverride", {
            "hardwareConcurrency": int(persona.get("cores", 8)),
        })
    except Exception:
        pass
    # Main-world init script (Patchright isolates ctx.add_init_script).
    cdp.send("Page.addScriptToEvaluateOnNewDocument", {
        "source": stealth.build_android_parity_script(persona, geo),
    })
    self._awe_cdp = cdp
    return True
