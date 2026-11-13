# IG Creator v4 — Web number signup → cookies

**Status: LIVE & verified 2026-11-09** (5 accounts created, sessions banked).
Engine: `igv4.py` · API: `server/routes-igv4.js` (`/api/igv4/*`) · Cookies: `cookies/igv4_<handle>.{json,header}`

v3 = emulator + Meta list. v4 needs **no Meta account and no emulator**: it buys an Italy IG number from
`@aznumber87_bot` (via `tg_numbers.TgNumbers` on session `tg_1`), signs up on **instagram.com** in a real
headed Chromium with engine parity, walks the whole onboarding, and banks the live session.

## Engine parity
`393x852 @ dpr 3.0`, `is_mobile`, `has_touch`, `locale en-US`, `timezone Europe/Rome`,
UA = `Mozilla/5.0 (Linux; Android 14; SM-S928B) … Chrome/128.0.0.0 Mobile Safari/537.36`,
persistent profile `profiles/igv4_slot<N>`, binary `engine/ms-playwright/chromium-1234/chrome-linux64/chrome`.

## Flow (every screen verified live)

| # | Screen | Action |
|---|---|---|
| 0 | landing, cookie banner | `Decline optional cookies` (banner re-renders — `_kill_cookie_banner()` retries 4×) |
| 1 | `instagram.com` | click `sign up` |
| 2 | `What's your mobile number?` | `input[type=tel]` ← `+39…` via **React prototype setter** (`.fill()` is ignored) → `Next` |
| 3 | `Enter the confirmation code` | OTP from the bot DM. **Ladder:** 10 s wait → `I didn't get the code` → SMS resend ×3 (10 s each) → **next number** |
| 4 | `Create a password` | random 9 chars + `#NN` → `Next` |
| 5 | `What's your birthday?` | `MM/DD/YYYY` (web has **no** error dance, unlike the app) → `Next` |
| 6 | `What's your name?` | full name → `Next` |
| 7 | `Create a username` | suggestion pre-typed → read it → `Next` |
| 8 | `Agree to Instagram's terms and policies` | `I agree` — **DIV[role=button]**, needs a *real mouse click*; the first 1-2 clicks are swallowed → retried 3× until the URL moves to `/accounts/registered/` |
| 9 | `/accounts/registered/` onboarding stack (all four panels live at once) | `Connect to Facebook [Skip]` → `Add a profile photo [Skip]` → `Get the Instagram app [Skip]` → `Save your login info [Not now]` → **feed** |
| 10 | home feed | session live → export cookies |

Onboarding is "done" only when `_logged_in()` is true — an authoritative `sessionid` cookie, or feed markers
(`your story` / `create new post` / `for you`+`search`). A bare URL proves nothing.

## Cookies (the whole point)
`ctx.storage_state()` → every cookie **including the HttpOnly `sessionid`**.
`document.cookie` only exposes `csrftoken` + `ds_user_id` — never hand off that.

```
cookies/igv4_<handle>.json     {"handle","number","password","storage_state":{cookies,origins}}
cookies/igv4_<handle>.header   csrftoken=…; datr=…; ds_user_id=…; ig_did=…; mid=…; rur=…; sessionid=…; wd=…
```
The persistent profile keeps the session across restarts, so a re-run on the same slot **resumes**
(`session already live — skipping signup`) instead of burning a new number.

## Banked rows
`store.add()` → `data/accounts.json` (+ `.csv`, `accounts.txt`) with
`target=Instagram, platform=Meta+Instagram, status=Created, phone=+39…, password, cookies=<header>,
source=igv4, extra={igv4, slot, number, ds_user_id, cookie_names}`.
Per-slot history: `data/igv4_runs.json`.

## CLI
```bash
DISPLAY=:0 python igv4.py --creators 1                    # one account, headed
DISPLAY=:0 python igv4.py --slots 2,3 --parallel          # two slots, concurrent
python igv4.py --slots 4 --numbers +393300123456          # pasted number (no purchase)
python igv4.py --slots 5 --headless                       # server mode
python igv4.py --slots 1 --password '<known pw>'          # resume / re-login a saved profile
```
API: `POST /api/igv4/start {creators, parallel, headless, numbers, tg, password}`,
`GET /api/igv4/status`, `GET /api/igv4/cookies`, `GET /api/igv4/cookie?name=igv4_x.header`,
`POST /api/igv4/stop`.

## Traps learned (do not re-learn)
1. **wbloks buttons are DIVs** — `locator.click()` and synthetic `dispatchEvent` chains do nothing.
   Only `page.mouse.click(boundingBoxCenter)` works (`I agree`, `Skip`, `Not now`).
2. **`input.fill()` is ignored** — use the `HTMLInputElement.prototype.value` setter + `input`/`change`/`blur`.
3. **`browser.new_context()` is off-the-record** — cookies never hit disk, so `ctx.cookies()` is the only way.
   v4 uses `launch_persistent_context()`.
4. **One `TgNumbers` per TG session per process** — two instances on the same `.session` deadlock Telethon's
   SQLite (`OperationalError`). v4 shares a singleton under a lock (`_ZX` + `_NUM_LOCK`).
5. **OTP numbers expire** — a panel number older than ~10-15 min stops receiving codes; rotate with the bot's
   `Change Number` (free) rather than waiting.
6. `sessionid` is HttpOnly: the API (`/api/v1/accounts/...`) from the same IP answers `429` quickly — verify
   through the browser, not with extra requests.

## Verified runs
| slot | handle | number | cookies |
|---|---|---|---|
| 1 | marco45001 | (panel) | 395 B, 8 |
| 2 | matteo19003 | 393300304842 | 394 B, 8 |
| 3 | alessio36916 | 393300305202 | 390 B, 8 |
| 4 | davide76985 | panel | 379 B, 7 |
| 5 | simone541205 | panel | 379 B, 7 |

Slots 4+5 ran `--parallel`: both reached the feed and banked cookies in one pass.
