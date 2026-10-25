"""
meta_auto_ai — shared configuration
===================================

Single place for: filesystem paths, the bundled engine import, the URL
registry, the 2FA key regex, Telegram constants and the stdout event emitter.
"""
from __future__ import annotations

import json
import os
import re
import sys

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
AI_DIR = os.path.dirname(os.path.abspath(__file__))
ENGINE_DIR = os.path.join(AI_DIR, "engine")
DATA_DIR = os.path.join(AI_DIR, "data")
ACCOUNTS_JSON = os.path.join(DATA_DIR, "accounts.json")
ACCOUNTS_CSV = os.path.join(DATA_DIR, "accounts.csv")
ACCOUNTS_TXT = os.path.join(AI_DIR, "accounts.txt")
SELFIE_PATH = os.path.join(AI_DIR, "selfie.png")
SELFIES_DIR = os.path.join(AI_DIR, "selfies")
IMG_DIR = os.path.join(AI_DIR, "img")


def get_random_selfie() -> str:
    """Return a randomly chosen selfie image from selfies/ or img/ directory, falling back to SELFIE_PATH."""
    import random
    candidates = []
    for d in (SELFIES_DIR, IMG_DIR):
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                    candidates.append(os.path.join(d, f))
    if candidates:
        return random.choice(candidates)
    return SELFIE_PATH

# Self-contained: AI_DIR + bundled ENGINE_DIR only. No sibling-project paths.
sys.path.insert(0, AI_DIR)
if not (os.path.isdir(ENGINE_DIR) and (
        os.path.isfile(os.path.join(ENGINE_DIR, "run.py"))
        or os.path.isfile(os.path.join(ENGINE_DIR, "run.pyc")))):
    raise ImportError(
        f"bundled engine not found: {os.path.join(ENGINE_DIR, 'run.py')} (or run.pyc)"
    )
sys.path.insert(0, ENGINE_DIR)

import run  # noqa: E402  (Anti-detect + offline captcha engine)
from eng_constants import CF_MAIL_ADMIN_TOKEN, CF_MAIL_DOMAIN, CF_MAIL_WORKER  # noqa: E402
# Keep current working directory anchored to AI_DIR (run.py sets chdir to its own dir)
os.chdir(AI_DIR)

# mail.td is the only supported mailbox provider for this build.
# The browser-backed mail.td flow is implemented in engine/eng_mix_mail.py.
# The legacy provider module is intentionally not imported or packaged.

SESSIONS_DIR = os.path.join(DATA_DIR, "sessions")
CAPTCHA_EXT_DIR = os.path.join(AI_DIR, "extensions", "Captcha")
os.environ.setdefault("RECAPTCHA_EXT_DIR", CAPTCHA_EXT_DIR)

for _d in (DATA_DIR, os.path.join(AI_DIR, "profiles"), os.path.join(AI_DIR, "cookies"), SESSIONS_DIR):
    os.makedirs(_d, exist_ok=True)



# ==========================================================================
# Urls — every endpoint used by the Meta + Instagram flow
# ==========================================================================
class Urls:
    """Single source of truth for all URLs (Instagram + Meta)."""

    # --- Meta ---
    META_AI = "https://www.meta.ai/"
    META_AI_APEX = "https://meta.ai/"
    META_SIGNUP = run._META_AUTH_URL                      # https://auth.meta.com/
    META_POST_CHECKPOINT = run._META_POST_URL

    # --- Temp-mail providers ---
    MAILTD = "https://mail.td/"
    TEMPMAILFISH = "https://tempmail.fish/"
    GRABMAIL = "https://grabmail.io/"
    TMAILOR = "https://tmailor.com/"
    MAIL_PROVIDERS = ("mailtd", "mailfish", "grabmail", "tmailor", "yamin", "mailcf", "guerrilla")
    # Public grabmail domains (keyless). A premium key swaps these for the private pool.
    GRABMAIL_DOMAINS = ("grabmail.io", "mixozia.com", "linqmail.com")
    # Switched OFF: new accounts never use these (they are kept in the code, just not chosen).
    # Remove a name from this tuple to turn that provider back on. Reading saved accounts still works.
    DISABLED_MAIL_PROVIDERS = ("yamin", "mailcf", "guerrilla")
    MAIL_PROVIDER_DEFAULT = "mailfish"
    CF_MAIL_DOMAIN = CF_MAIL_DOMAIN
    CF_MAIL_WORKER = CF_MAIL_WORKER
    CF_MAIL_ADMIN_TOKEN = CF_MAIL_ADMIN_TOKEN
    YAMIN_MAIL_API = "https://email.yamin.bd"
    YAMIN_DOMAINS = ("epicz.xyz",)
    CAPTCHA_MODES = ("extension", "audio")  # chosen first, the other on fallback


    # --- Instagram core ---
    IG_HOME = "https://www.instagram.com/"
    IG_LOGIN = "https://www.instagram.com/accounts/login/"
    IG_SIGNUP = "https://www.instagram.com/accounts/emailsignup/"
    IG_REGISTERED = "https://www.instagram.com/accounts/registered/"
    IG_SUSPENDED = "https://www.instagram.com/accounts/suspended/"

    @staticmethod
    def ig_profile(username: str) -> str:
        return f"https://www.instagram.com/{username}/"

    # --- Instagram settings (web) ---
    IG_SETTINGS = "https://www.instagram.com/accounts/settings/?entrypoint=profile"
    IG_EDIT_PROFILE = "https://www.instagram.com/accounts/edit/"

    # --- Accounts Center (username / password / 2FA live here on web) ---
    AC_BASE = "https://accountscenter.instagram.com"
    AC_HOME = "https://accountscenter.instagram.com/?entry_point=app_settings"
    AC_PROFILES = "https://accountscenter.instagram.com/profiles/"
    AC_PASSWORD_SECURITY = "https://accountscenter.instagram.com/password_and_security/"
    AC_CHANGE_PASSWORD = (
        "https://accountscenter.instagram.com/password_and_security/password/change/"
    )
    AC_TWO_FACTOR = (
        "https://accountscenter.instagram.com/password_and_security/two_factor/"
    )
    AC_CONTACT_POINTS = (
        "https://accountscenter.instagram.com/personal_info/contact_points/"
    )


# Matches the space-grouped base32 2FA key shown during setup, e.g.
# "RSPS 45W3 4LP2 X2WB ROMD IAVQ VV5O LN22"
TWOFA_KEY_RE = re.compile(r"[A-Z2-7]{4}(?:\s+[A-Z2-7]{4}){3,}")

# --------------------------------------------------------------------------
# Telegram (Taskly bot) — pool of persistent, pre-logged-in profiles
# --------------------------------------------------------------------------
TELEGRAM_PROFILES_DIR = os.path.join(AI_DIR, "telegram_profiles")
os.makedirs(TELEGRAM_PROFILES_DIR, exist_ok=True)
LEGACY_TELEGRAM_PROFILE = os.path.join(AI_DIR, "telegram_profile")
TG_ACCOUNTS_JSON = os.path.join(DATA_DIR, "tg_accounts.json")
TG_MAX_ACCOUNTS = 20          # session storage cap
TG_MAX_PARALLEL = 6           # max simultaneous Telegram submissions (one per profile)
TG_DEFAULT_MODE = "web"       # "web" (Telegram Web browser) | "mtproto" (Telethon)
DEFAULT_CREATE_PARALLEL = 5   # default parallel Instagram creations
MAX_CREATE_PARALLEL = 10      # hard cap on parallel creations
TELEGRAM_URL = "https://web.telegram.org/a/"
TG_BOT_NAME = "Taksly Bot"
TG_DEFAULT_TASK = "Create Inst (No mail)"
# TG browsers follow the pipeline Background/Visible switch directly
# (headless flag threaded through worker → tg_worker → PooledTelegramBot).
# No separate TG visibility knob — one switch, both browsers.
TG_BOTS = {
    # Taskly/Taksly — BOT MIGRATED 2026-09-30.
    # The old @tasklyBux_bot (peer 8661341341) is DEAD: it now answers every
    # message with "This bot can't be displayed because it violated Telegram's
    # Terms of Service." (verified over MTProto). The operator's own news
    # channel @tasklybux_news (id 3856090156) posted "New Bot : @Taskl1_bot".
    # NOTE the deliberate spelling traps in the new handle: "Taskl" + the
    # DIGIT 1, display name "Taksly Bot" (with a k). Matching on the display
    # name or on "taskly_bot" will not resolve — use `username` verbatim.
    "taskly": {
        "id": "taskly",
        "name": "Taksly Bot",
        "peer_id": "8793845158",
        "username": "Taskl1_bot",
        "url": "https://web.telegram.org/a/#8793845158",
        # Operator news channel (announces bot moves + task list changes).
        "news_username": "tasklybux_news",
        "news_peer_id": "3856090156",
        "task_keyword": "Create Inst",
        "tasks": ["📱 Create Inst (2FA)", "🔥 Create Inst (No mail)"],
        "task_aliases": {
            "Create Inst (2FA)": "📱 Create Inst (2FA)",
            "📱 Create Inst (2FA)": "📱 Create Inst (2FA)",
            "Create Inst (No mail)": "🔥 Create Inst (No mail)",
            "🔥 Create Inst (No mail)": "🔥 Create Inst (No mail)",
        },
    },
    "paygo": {
        "id": "paygo",
        "name": "PayGoBot",
        "peer_id": "8249657346",
        # MTProto resolves this @handle (the web path uses peer_id/url). The
        # old "PayGoBot" handle now belongs to a DIFFERENT, silent bot
        # (id 210540698) — resolving it returned no menu, so balance checks and
        # MTProto PayGo submits hit the wrong chat. The real bot (peer
        # 8249657346, display "PayGoBot") is @PayGoeasy_bot.
        "username": "PayGoeasy_bot",
        "url": "https://web.telegram.org/a/#8249657346",
        "task_keyword": "Create Inst",
        # PayGo Tasks submenu (live 2026-10-02 over MTProto): TWO tasks —
        #   "📱 Create Inst (2FA) ($0.0220)" — SAME protocol as Taskly's 2FA
        #      task (identical preview text, First name/Login/Password/Email
        #      creds, 📥 Get code, "Account Registered" confirm). Drained via
        #      the "PayGo 2FA" pool panel (tg_tasks.PAYGO_2FA_POOL).
        #   "🍪 Cookies ($0.0200)" → "📱 Create Inst (Cookies)" — cookie export
        #      + submit (the older flow below; drained via "PayGo Pool").
        # The old "🔥 Create Inst (2FA)" button is GONE — the
        # strict 2FA-only config below was stale and every PayGo pick failed.
        # Flow (probed live): Start → same First name/Login/Password creds →
        # "🍪 Please send the account Cookie:" (min 100 chars; a 209-char
        # sessionid/ds_user_id/csrftoken/mid/ig_did header passes the format
        # gate) → "👉 Press the button to confirm registration" →
        # "✅ Account registered" (same register gate as 2FA tasks).
        # Offered tasks are the single source of truth in tg_tasks.py.
        # "Create Inst (No mail)" is Taskly-ONLY. There are deliberately NO
        # cross-bot remaps here: asking a bot for a task it does not offer
        # must fail loud, never silently run a different task. Labels mirror
        # the bot buttons (see tg_tasks.py).
        "tasks": ["📱 Create Inst (2FA)", "📱 Create Inst (Cookies)"],
        "task_aliases": {
            "📱 Create Inst (2FA)": "📱 Create Inst (2FA)",
            "Create Inst (2FA)": "📱 Create Inst (2FA)",
            "📱 Create Inst (Cookies)": "📱 Create Inst (Cookies)",
            "Create Inst (Cookies)": "📱 Create Inst (Cookies)",
        },
    },
    # FastPay2025_bot — IG 2FA PAYOUT bot (reverse-engineered live 2026-09-28).
    # It is NOT a task issuer: picking "Instagram 2FA" asks for the account's
    # 2FA Key, GENERATES the TOTP itself, and pays on Confirm.
    #   gate (once): join t.me/FastPyOfficial + t.me/FastPayOfficial2026 ->
    #                Verify -> select English
    #   menu:        Task -> Instagram -> "Instagram 2FA | ৳3.0 | $0.024"
    #   task:        send base32 key -> "2FA Code: NNNNNN" -> Confirm ->
    #                "Task Completed Successfully!" (pending balance)
    # Pays for EXISTING accounts' `twofa_secret`, so it is driven by the
    # standalone ops tool tg_fastpay.py — not the create-account engine flow.
    "fastpay": {
        "id": "fastpay",
        "name": "FastPay Bot",
        "peer_id": "8628150338",
        "username": "FastPay2025_bot",
        "url": "https://web.telegram.org/a/#8628150338",
        "task_keyword": "Instagram",
        "required_channels": ["FastPyOfficial", "FastPayOfficial2026"],
        "language": "en",
        "tasks": ["Instagram 2FA"],
        "task_aliases": {
            "Instagram 2FA": "Instagram 2FA",
            "IG 2FA": "Instagram 2FA",
        },
    },
}
TG_DEFAULT_BOT = "taskly"
TG_BOT_CHOICES = ("taskly", "paygo", "fastpay")


def emit_event(evt: dict) -> None:
    """Emit one dashboard event on stdout (parsed by server.js)."""
    print(f"__EVENT__{json.dumps(evt)}", flush=True)
