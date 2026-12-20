# IG app onboarding → IG Lite SSO → cookie harvest (learned live, ig1, 2026-11-15)

Device: `ig1` = `127.0.0.1:5561` (redroid, 1080x2340, `sm-s911b` identity).
Account: handle `asif988688`, name `Asif`, IG userid `58252120056` (phone-number signup, consent clicked by hand).

All coordinates below are device pixels on 1080x2340. Dump with
`adb -s 127.0.0.1:5561 shell uiautomator dump /sdcard/ui.xml` (do NOT use `dump /dev/tty` — empty on this image).

## 1. `com.instagram.android` — post-signup NUX (7 screens)

Entry activity: `com.instagram.nux.activity.SessionlessNuxActivity` → `OnboardingActivity`
(`com.instagram.nux.impl.dynamicflow.onboarding.OnboardingActivity`).

| # | Screen (exact text) | Action | Tap |
|---|---|---|---|
| 1 | `Allow Instagram to access your device?` (rows: Notifications, Contacts) | `Next` | 540,2058 |
| 2 | SYSTEM `Allow Instagram to access your contacts?` | `DON'T ALLOW` | 540,1362 |
| 3 | SYSTEM `Allow Instagram to send you notifications?` | `DON'T ALLOW` | 540,1362 |
| 4 | `Only get message notifications` (`igds_headline_headline`) | `Not now` | 540,2057 |
| 5 | `Create a profile that shows your vibe` — suggested `@asif988688`, name from signup, Add bio | `Done` (or `Skip` in the action bar: 990,133) | 540,2089 |
| 6 | `Follow 5 or more people` — suggestions are IP-local (Italian celebs here), first 6 checkboxes pre-ticked | `Skip` (do NOT press Follow) | 990,133 |
| 7 | `Add an email address` — email field + Next + Skip | `Skip` (or fill it — see §4) | 990,133 |
| 8 | `See more of what you love in your feed` — reel taste picker, `More like this` / `Less like this` | `Skip` | 990,133 |
| 9 | Consent host `com.facebook.privacy.consent.bloks.instagram.InstagramConsentFlowHostActivity` → `Allow the use of cookies by Instagram?` | `Decline optional cookies` | 540,1996 |

After 9 the app lands on `com.instagram.mainactivity.InstagramMainActivity` with the handy feed, tab ids
`feed_tab / clips_tab / direct_tab / search_tab / profile_tab`.

Notes:
- Steps 2–3 are *system* dialogs (`com.android.permissioncontroller`); deny them — granting contacts sync on a
  farm device is a needless signal and notification permission is worthless here.
- The consent sheet is a **separate activity**; if you only watch `mCurrentFocus` for `instagram.android`
  you will think the flow hung.
- Prefs for the account are namespaced `58252120056_*.xml` inside
  `/data/data/com.instagram.android/shared_prefs/` — that prefix is the fastest way to read the IG userid.

## 2. `com.instagram.lite` — SSO login, no password

Package is FB-Lite-derived: launcher is **`com.instagram.lite/com.facebook.lite.MainActivity`**
(there is no `com.instagram.lite.MainActivity`; `monkey -p com.instagram.lite` does nothing useful —
start the component explicitly).

`pm clear com.instagram.lite` first (the user's rule), then:

| # | Screen | Action | Tap |
|---|---|---|---|
| 1 | SYSTEM `Allow Instagram Lite to access your contacts?` | `DON'T ALLOW` | 540,1362 |
| 2 | Account chooser: avatar row **`Asif`** + `Log in` button, bottom `Switch accounts` / `Create account` | the SSO row is already there (device AccountManager `www.instagram.com` accounts) | — |
| 2b | Sheet `Save your login info?` (`We'll save the login info for asif988688…`) | `Not now` | 540,1496 |
| 3 | `Find friends faster by syncing device contacts` | `Next` | 540,2117 |
| 4 | `Allow Instagram Lite to access information about your contacts?` | `Not now` | 540,1438 |
| 5 | `Create a profile that shows your vibe` (name pre-filled `Asif`) | `Skip` | 990,134 |
| 6 | `Turn on notifications to stay up to date` | `Turn on` → SYSTEM dialog → `DON'T ALLOW` | 540,2117 then 540,1362 |
| 7 | `Follow 5 or more people` | `Skip` | 990,134 |
| 8 | `Follow to see more of what you love` (bottom sheet) | `Skip` | 540,1557 |
| 9 | `Pick what you want to see more of` (4 reels) | `Skip` | 990,134 |
| 10 | SYSTEM notifications dialog again (lite asks twice) | `DON'T ALLOW` | 540,1362 |

→ lite home feed, logged in as `asif988688`, **without ever typing a password**: the AccountManager token
(`dumpsys account | grep www.instagram.com`, 26 accounts on this device) is what logs it in.

## 3. Cookies: what the two apps do and do NOT give you

| Surface | Path | Result |
|---|---|---|
| IG app `com.instagram.android` | — | **no `app_webview` at all**; no `sessionid`/`ds_user_id` anywhere in `shared_prefs`, `databases`, `files`, `datastore` (only a `ds_user_id` hit inside the encrypted `files/mobileconfig/…/1.mctable`). Session is a mobile token + AndroidKeyStore blobs. |
| IG Lite `com.instagram.lite` | `app_webview/Default/Cookies` | dir is created but the SQLite `cookies` table is **empty (0 rows)** — lite is native, it keeps `current_user_id=58252120056` in `shared_prefs/com.instagram.lite.xml` and nothing cookie-shaped anywhere (`grep -rl 'sessionid\|ds_user_id\|csrftoken\|ig_did'` → no files). |
| Via browser `mark.via.gp` (`mark.via.Shell`) | `app_webview/Default/Cookies` | **plaintext jar** — `host_key / name / value` filled, `encrypted_value` empty. Verified: after the IG consent sheet `csrftoken=dTYiZfx9srLD1XksDQC8CN` under `.instagram.com`. This is the harvest surface. |

So the working recipe (already implemented in `emu/browser.py`, `emu/via_login.py`, `emu/igv2_ar.py`):
**app onboarding → instagram.com in Via on the same device/IP → web login → copy the SQLite jar with root →
build the `name=value; …` header** (keep `datr, ig_did, sessionid, ds_user_id, rur`).
`emu/cookies.py:mint_web_cookies` is the host-side equivalent (Playwright) when the device route is blocked.

Via first run: `Welcome` → `Agree` (540,1990), then `Allow the use of cookies from Instagram on this
browser?` → `Decline optional cookies` (540,1816), then the mobile login form
(`Username, email or mobile number` / `Password` / `Log in` / `Forgot password?` / `Create new account`).

**Blocker for this account:** the web login needs the signup password, which a phone-number signup only the
operator knows. Two ways out: (a) type the password into the Via form, or (b) add an email inside the app
(NUX screen 7 or Accounts Center → Contact info), then `Forgot password?` → code to that mailbox → set a known
password, then log in. (b) is fully automatable with the repo's mail.td inbox helpers.

## 4. PHONE-number signup, learned end-to-end (fresh device, 2026-11-15)

Driver: `scratch/ig_signup_loop.py` (adb + uiautomator, no Playwright). Screen markers, in order:

| # | Screen | What to do |
|---|---|---|
| 1 | login page — `Username, email or mobile number` / `Create new account` | tap **Create new account** |
| 2 | `What's your mobile number?` — single field, no country picker, numeric IME with `+` | type the full **E.164** (`+39…`), `Next` |
| 3 | `Enter the confirmation code` — *"we sent via SMS **or WhatsApp** to +39…"* | codes from the OtpReciversbot numbers **do not arrive** (see §5) |
| 3b | sheet from `I didn't get the code` | `Send code via SMS` · `Change mobile number` · **`Confirm by email`** |
| 4 | `What's your email?` (the sheet's email option **replaces** phone confirmation with the email-signup form, the number stays attached) | grabmail inbox, `Next` |
| 5 | `Enter the confirmation code … sent to <inbox>` | 6-digit code from `core.grabmail_api.list_messages` (subject `<code> is your Instagram code`), arrives in ~5 s |
| 6 | `Create a password` + `Remember login info` checkbox | password (driver uses `Asif2026!ig`), `Next` |
| 7 | `What's your birthday?` → dialog `Set date` (3 wheels) | tap the **year** wheel, `input text 1996`, `keyevent 66` closes+commits; the page then needs its own **Next** (30 y/o keeps you out of the age gate) |
| 8 | `What's your name?` | full name, `Next` |
| 9 | `Create a username` — suggestion is the inbox prefix, `Input Username is valid.` | overwrite with a neutral handle, `Next` |
| 10 | `Agree to Instagram's terms and policies` | **`I agree`** (540,1287) |
| 11 | **`Confirm you're human to use your profile, <handle>`** (`ChallengeActivity`) | see §5 — this is where the app signup dies |

`ChallengeActivity` → `Continue` → the image captcha (`Confirm you're human` / `Can't read this text? Hear this
code or Get a new code` / `Enter the code from the image` / `Next`). The layout is a **SimpleWebViewActivity**
if a policy link is tapped instead — back does not always pop it, `am start -n …InstagramMainActivity` does.

## 5. What actually blocks (measured, 2026-11-15)

| Signal | Result |
|---|---|
| OtpReciversbot numbers, app path | OTP screen appears, **no SMS and no WhatsApp code inside 7+ min** (2 numbers). Email confirmation is the only way through. |
| OtpReciversbot numbers, web path (`igv4.py --numbers …`) | `NoOtp` — resend ladder + 90 s window, nothing (`2 dead numbers in a row`). |
| App signup completing the form | **2/2 → `Confirm you're human`** before the account is usable (marco.rossi.6300, marco.rossi.3737). |
| Image captcha readability | glyphs are scribbled over: OCR (`RapidOCR` + inverse/morph variant vote) reads the clean head (e.g. `3662…`) but the last 1–2 glyphs are covered — ~1 confident 6-digit read in 3 refreshes. `Hear this code` is audio-only (no ASR in the repo). |
| Cookie surfaces | unchanged from §3 — the app/Lite give nothing, Via's jar is plaintext. |

Consequence: with this number source, `Confirm by email` gets the form through, the human check is the wall, and
the numbers themselves never deliver a code — so nothing lands until either (a) a captcha-solvable source is in
place, (b) phone verification actually works (a number whose SMS the provider forwards), or (c) the web path is
fed numbers that deliver (`igv4 --bot az`).
