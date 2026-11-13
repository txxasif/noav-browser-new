# Coin Hunter — full design (state machine, edge cases, recovery)

## Answer to "after adding a batch, close the app, reopen, click AI Miner?"
**Yes — that is the required sequence**, not an optimisation. Coinsta builds its account list at
process start and the AI Miner entry is dead while a session lives, so:

```
ADD phase (no session)      force-stop → start → dismiss → + ADD → Login with Cookie → VERIFIED …
                             … repeat for the batch
RESTART (mandatory)         force-stop → start
MINE phase                  AI Miner → Select All → Start Mining
MONITOR                     read the dashboard, decide refill / re-start / drop account
```

## Per-device state machine
```
IDLE ──need accounts──► ADDING ──batch full──► RESTARTING ──► MINING ──► MONITORING
 ▲                                                                        │
 └──────────── refill (miner idle / no orders / all rows Done) ◄───────────┘
                     │
                     ├─ session report / suspended popup → DRAIN(device) → mark accounts dead
                     └─ app dead / crash (exit 0)        → RESTARTING (retry ≤3, else device quarantine)
```
Guards: only one worker process (pid lock) · one session per device · never add while MINING ·
never verify more than the rows in the current batch.

## Global scheduler
- pool = v4 creds (`data/igv4_creds.txt`) minus assigned minus dead
- health gate per candidate: `alive | suspended | logged-out` (Playwright + cookie, pass consent)
- assignment = least-loaded healthy device; batch = 3/device; max 9 per fill on 3 devices
- state in `data/coin_hunter.json`:

```json
{ "devices": { "5556": { "state": "MINING", "since": 0, "batch": ["a","b","c"] } },
  "accounts": { "luca126272": { "device": "5557", "verify": "verified",
                                "state": "mining", "cooldown_until": 0, "note": "" } } }
```

## Edge cases and the exact handling
| # | situation | detection | action |
|---|---|---|---|
1 | offer/bonus card on launch | text `বিশেষ`/`bonus`, or a textless `ImageButton` inside the top card | `Claim Gift` first (coins), then the X |
2 | Join-our-Telegram modal | text `Join Our Telegram Channel` | `Later` — **never** `Join Channel` (leaves the app) |
3 | "Exit the App?" dialog | `Are you sure you want to exit` | `Stay` |
4 | IG cookie consent | `Allow the use of cookies` | `Allow all cookies` → fallback `Decline optional cookies` |
5 | Select Login Method | `Select Login Method` | keep **Standard Engine**, `Continue` |
6 | "New Account — you will be logged out" | `New Account` | `CONTINUE` |
7 | Login-with-Cookie dialog | `Login with Cookie` / an `EditText` | paste cookie → submit; **invalid cookie** → mark account `bad_cookie` |
8 | row shows `Blocked` | `Blocked` next to `@handle` | VERIFIED that row only → CONTINUE → consent; still Blocked after retries → `verify_failed` |
9 | IG suspended the account | Session Report `Account suspended by Instagram`, or a `suspended/` URL on health check | mark `suspended`, never retry, hand the slot to the next account |
10 | cooldown row | `Free up in …` | skip until that timestamp (parse `d hh:mm:ss`) |
11 | AI Miner greyed / dead | button not clickable, `Active accounts:` visible | the session is alive → force-stop + start (the app has **no** Stop button; the panel ✕ only hides the card) |
12 | miner idle | `No order – waiting standby (N s)` for 5 min, or `Active 0/N`, rows all `Done`/`Skipped` | refill: ADD batch → RESTART → MINE |
13 | account already listed | `@handle` present in Account Manager | skip the add, only verify |
14 | list full | `Accounts X✅ / N` with N = `max_accounts` (50) | stop adding on that device; rotate to another |
15 | app exited itself | no activity, `exit(0)` in logcat | RESTARTING; 3 fails → device quarantine + alert |
16 | uiautomator2 agent dead | `u2.connect` timeout | reinstall/restart atx-agent, retry once |
17 | device offline | `adb devices` missing / docker `Exited` | skip device, keep the pool intact |
18 | pool empty | no unassigned healthy creds | IDLE — sleep, poll every 10 min |
19 | throttling on add | add error twice on the same handle | backoff 5 min, then `bad_cookie` |
20 | several panels/sizes | — | everything resolved from the live hierarchy (uiautomator2), no coordinates |

## Timing (measured)
add+verify ≈ 60–90 s/account · force-stop+start ≈ 6 s · Select All + Start Mining ≈ 4 s ·
monitor pass ≈ 5 s/device · batch of 3 ≈ 4–5 min per device.

## Loop
```
every 60 s:  for each device → read state (one hierarchy dump)
             if MINING and alive      → nothing
             if MINING and idle/no-orders → force-stop → add batch → restart → mine
             if IDLE and pool has new → add batch → restart → mine
every 15 min: refresh health for the next candidates; rewrite state file
```
