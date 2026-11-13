# Coin Hunter — Coinsta (SmartMiner) account feeder

## What it is
`coin_hunter.py` + `#/coin` panel + `/api/coin/*` routes. It watches the Instagram Creator **v4**
pool (`data/igv4_creds.txt`) and drives the Coinsta app on the `cm-*` emulators: add account →
verify → start SmartMiner, on a loop.

```
python coin_hunter.py --devices 5555,5556,5557 --interval 900 --max-adds 1
python coin_hunter.py --once --dry-run          # what it would do
```

## How to click WITHOUT positions (the important part)
`adb shell uiautomator dump` is unusable on Coinsta — the WebView/animations never go idle
(`ERROR: could not get idle state`), so the XML goes stale and every hardcoded coordinate drifts
between the 1080x2340 and 1440x3088 panels. Use **uiautomator2 (atx-agent)** and resolve by text:

```python
import uiautomator2 as u2
d = u2.connect("localhost:5556")
d(textContains="AI Miner").click()
d(descriptionContains="Home").click()
d(className="android.widget.EditText").set_text(cookie)      # cookie box
d(text="Select All").click()
d.click(x, y)                                                 # last resort
```
Row-relative controls (e.g. the VERIFIED button that belongs to `@handle`) are found by taking the
handle's `bounds`, then the `VERIFIED` node whose **y** is closest to it — computed at runtime from
the hierarchy, never hardcoded.

## Flow that the app actually needs (learned live)
1. **launch** `coinsta.app/.ac.Main_follow` (the launcher activity; `.ac.LoginActivity` is the WebView
   container used while resolving an account).
2. **dismiss**: promo/bonus card → its `ImageButton` X (no text) · `Claim Gift` (free coins — always
   click) · `Stay` on "Exit the App" · `Allow all cookies` / `Decline optional cookies` on IG's
   consent page · `Close`.
3. **add**: `+ <handle>` chip → **Account Manager** → `+ ADD` → *Select Login Method* (Standard
   Engine stays selected) → `Continue` → **Login with Cookie** → paste `csrftoken=…; sessionid=…;
   ds_user_id=…` → submit. The app logs in and resolves the IG web session itself.
4. **verify**: Account Manager → the row's **VERIFIED** → dialog *"New Account — you will be logged
   out…"* → `CONTINUE` → Select Login Method → `Continue` → IG consent → `Allow all cookies`. The
   app then writes `IG_SESSION_V2_<pk>` and the **Blocked** badge disappears.
5. **mine**: `AI Miner` → `Select All` → `Start Mining`. Coinsta reads its account list **once per
   process**, so after every add the app must be restarted before Start Mining or the new account is
   ignored (this is the "AI Miner doesn't pick up the new account" symptom).

## Why a DB-injected account always shows "Blocked"
`accounts.db` fields (`account_error`, `verify_level`, `verify_up`) are **identical** to a working
row — "Blocked" is computed at runtime from the missing `IG_SESSION_V2_<pk>` token blob in
`app_prefs.db` (`fb_dtsg`, `lsd`, `__hs`, `av`, `jazoest`). Only the app can mint those, through the
VERIFIED / Login-with-Cookie flow. A plain browser harvest with the same cookie yields `fb_dtsg`
but **not** `lsd`/`jazoest`, so a code-only resolve cannot replace step 4.

## Two hard rules that cost device state
* **Never swap the DBs under a running app.** Force-stop first, then push, and restore ownership
  (a db left as `root:root` → `SQLiteLog (14) cannot open file … app_prefs.db` → the app calls
  `exit(0)` at boot). Derive the owner from `stat -c '%u:%g' /data/data/coinsta.app`.
* **Never point `pk`/`Uname` at a token-less row** — the app boots with an empty username and quits.

## Health gate (added after the Session Report finding)
A Coinsta *Session Report* for an account that IG has suspended stops immediately with
`Account suspended by Instagram (1357031)`. That is the other meaning of "Blocked": the account is
dead, not merely unresolved. `ig_health(cookie)` loads instagram.com with the cookie first and
classifies `alive | suspended | logged-out`; suspended accounts are skipped so the fleet does not
burn a device slot on them.

## Panel / API
`#/coin` (sidebar **Coin Hunter**): device multi-select + All, interval, dry-run, Start/Stop,
worker log, KPI (devices, assigned, cycles, engine).
`GET /api/coin/status` · `GET /api/coin/devices` · `POST /api/coin/start {devices,interval,once,dryRun}`
· `POST /api/coin/stop` · `POST /api/coin/reset`.
State: `data/coin_hunter.json` · log: `data/coin_hunter.log`.
