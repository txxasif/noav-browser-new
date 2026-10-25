"""emu — Redroid emulator driver for IG Creator v2.

Pure-Python adb + uiautomator driver (no OCR, no extra deps):
  adb.py        — device handle (connect/root/pull/push/shell/tap/fill), and the
                  fingerprint gate every cycle goes through
  fingerprint.py— coherent per-instance device identity (derived redroid image),
                  instance creation/adoption, runtime ANDROID_ID, verification
  ui.py         — uiautomator dump parsing + text queries + screen-state helpers
  flow.py       — Meta -> IG onboarding (hygiene, login, join card, profile steps)
  cookies.py    — web-cookie mint for TG tasks (host-browser login, same creds)
"""
