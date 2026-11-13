"""Coin Hunter — drives the Coinsta (SmartMiner) fleet with Instagram Creator v4 accounts.

Design rules learned the hard way (every one of them cost a device state):

* **Never hardcode coordinates.** The fleet mixes 1080x2340 and 1440x3088 panels, sheets move and
  the launcher/exit dialogs shift everything. Everything here resolves elements by TEXT through
  uiautomator2 (`d(textContains=…)`), so it works on any screen size.
* **Coinsta reads its account list at launch** and the miner never adopts an account added while
  it is running → after every add: restart the app, then AI Miner → Select All → Start Mining.
* **A DB-injected row is always "Blocked".** Only the app can resolve an account's IG web session:
  Account Manager → VERIFIED (or `+ → ADD → Login with Cookie`). "Blocked" is not in accounts.db —
  the app derives it from the missing IG_SESSION_V2_<pk> token blob.
* **Two db files must stay owned by the app uid** or the app exits(0) at boot with
  `SQLiteLog (14) cannot open file … app_prefs.db`.
* The launch promo shows a **Claim Gift** button — coins are free, click it every time.
"""
import argparse, json, re, subprocess, sys, time, traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[0]
PKG = "coinsta.app"
LAUNCHER_ACT = ".ac.LoginWith2FAActivity"
CREDS = ROOT / "data" / "igv4_creds.txt"
STATE = ROOT / "data" / "coin_hunter.json"
LOG = ROOT / "data" / "coin_hunter.log"


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with LOG.open("a") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ------------------------------------------------------------------------------------- devices
def device_ports():
    try:
        out = subprocess.run(["docker", "ps", "--filter", "name=cm-", "--format", "{{.Names}}\t{{.Ports}}"],
                             capture_output=True, text=True, timeout=30).stdout
    except Exception:
        return []
    rows = []
    for line in out.splitlines():
        if "\t" not in line:
            continue
        name, ports = line.split("\t", 1)
        m = re.search(r"0\.0\.0\.0:(\d+)->5555", ports or "")
        if m:
            rows.append({"name": name, "port": m.group(1)})
    return rows


# ------------------------------------------------------------------------------------- ui driver
class Ui:
    """uiautomator2 wrapper — text/description based, never positional."""

    def __init__(self, port):
        import uiautomator2 as u2
        self.port = port
        self.d = u2.connect(f"localhost:{port}")
        self.w, self.h = self.d.window_size()
        self.suspended = set()

    # -- element helpers ---------------------------------------------------------------
    def texts(self):
        return [t for t in re.findall(r'text="([^"]{1,60})"', self.d.dump_hierarchy() or "") if t.strip()]

    def has(self, needle):
        return any(needle.lower() in t.lower() for t in self.texts())

    def _tap_node_text(self, xml, label, exact=False):
        """Tap a node directly from a captured hierarchy XML by its bounds, falling back to u2 selector."""
        pat = rf'text="{re.escape(label)}"' if exact else rf'text="[^"]*{re.escape(label)}[^"]*"'
        for m in re.finditer(r"<node[^>]*>", xml):
            n = m.group(0)
            if re.search(pat, n, re.I):
                b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', n)
                if b:
                    x1, y1, x2, y2 = map(int, b.groups())
                    self.d.click((x1 + x2) // 2, (y1 + y2) // 2)
                    return True
        el = self.d(text=label) if exact else self.d(textContains=label)
        if el.exists:
            try:
                el.click()
                return True
            except Exception:
                pass
        return False

    def sweep_modals(self, xml=None):
        """Single-dump modal sweeper: immediately closes unexpected modals (Session Report,
        Telegram 'Later', Exit 'Stay', Promo 'Claim Gift'/btnClose, Cookie consent) wherever they appear."""
        x = xml if xml is not None else (self.d.dump_hierarchy() or "")
        closed = []
        if not x:
            return closed
        # 1. Session Report modal (can pop asynchronously anytime mining stops and freeze at Auto-close 0s)
        if "Session Report" in x or "Auto-close in" in x or ("ACCOUNT DETAILS" in x and "Close" in x):
            for h in re.findall(r"@([A-Za-z0-9._]+)\s*\|\s*suspended", x):
                self.suspended.add(h)
            if self.suspended:
                record_suspended(self.suspended, self.port)
            if self._tap_node_text(x, "Close", exact=True):
                closed.append("session-report-close")
                time.sleep(0.8)
                return closed
        # 2. Exit the App dialog
        if "Are you sure you want to exit" in x:
            if self._tap_node_text(x, "Stay", exact=False):
                closed.append("exit-dialog")
                time.sleep(0.6)
                return closed
        # 3. Join Our Telegram Channel modal -> always tap Later, never Join Channel
        if "Join Our Telegram Channel" in x or "Join Channel" in x:
            if self._tap_node_text(x, "Later", exact=True):
                closed.append("telegram-later")
                time.sleep(0.8)
                return closed
        # 4. Promo / Bonus card: claim gift first, then close X (btnClose)
        if "Claim Gift" in x:
            if self._tap_node_text(x, "Claim Gift", exact=False):
                closed.append("claimed-gift")
                time.sleep(1.0)
                return closed
        if f"{PKG}:id/btnClose" in x:
            m = re.search(rf'resource-id="{PKG}:id/btnClose"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', x)
            if m:
                x1, y1, x2, y2 = map(int, m.groups())
                self.d.click((x1 + x2) // 2, (y1 + y2) // 2)
                closed.append("promo-x")
                time.sleep(0.6)
                return closed
        # 5. IG Cookie consent / bottom sheets
        for banner in ("Allow all cookies", "Decline optional cookies", "Only allow essential cookies",
                       "Cancel and use default"):
            if banner in x and self._tap_node_text(x, banner, exact=False):
                closed.append(banner)
                time.sleep(0.8)
                return closed
        return closed

    def click(self, needle, contains=True, timeout=3.0):
        end = time.time() + timeout
        swept = False
        while time.time() < end:
            el = self.d(textContains=needle) if contains else self.d(text=needle)
            if el.exists:
                try:
                    el.click()
                    return True
                except Exception:
                    pass
            if not swept and needle not in ("Close", "Later", "Stay", "Claim Gift"):
                if self.sweep_modals():
                    swept = True
                    continue
                swept = True
            time.sleep(0.4)
        return False

    def click_any(self, names, timeout=2.0):
        for n in names:
            if self.click(n, timeout=timeout):
                return n
        return None

    def click_desc(self, needle, timeout=3.0):
        end = time.time() + timeout
        while time.time() < end:
            el = self.d(descriptionContains=needle)
            if el.exists:
                el.click()
                return True
            time.sleep(0.4)
        return False

    def click_id(self, rid, timeout=3.0):
        """Click by resource-id (full `pkg:id/name` or bare name)."""
        rid = rid if ":" in rid else f"{PKG}:id/{rid}"
        end = time.time() + timeout
        swept = False
        while time.time() < end:
            el = self.d(resourceId=rid)
            if el.exists:
                try:
                    el.click()
                    return True
                except Exception:
                    pass
            if not swept and not rid.endswith(":id/btnClose"):
                if self.sweep_modals():
                    swept = True
                    continue
                swept = True
            time.sleep(0.4)
        return False

    def pill_bounds(self):
        """The floating `Account Manager` / `Login with Cookie` pill is drawn on a Canvas View in
        LoginActivity: no text, no id. It is the unnamed View in the bottom third of the screen."""
        x = self.d.dump_hierarchy(compressed=False) or ""
        best = None
        for m in re.finditer(r'<node[^>]*resource-id=""[^>]*class="android\.view\.View"[^>]*'
                             r'package="coinsta\.app"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', x):
            x1, y1, x2, y2 = map(int, m.groups())
            if y1 > self.h * 0.7 and (x2 - x1) > self.w * 0.25 and (y2 - y1) > 100:
                best = (x1, y1, x2, y2)
        return best

    def click_pill(self, which):
        """which = 'manager' (top half) | 'cookie' (bottom half)."""
        b = self.pill_bounds()
        if not b:
            return False
        x1, y1, x2, y2 = b
        frac = 0.25 if which == "manager" else 0.75
        self.d.click((x1 + x2) // 2, int(y1 + frac * (y2 - y1)))
        return True

    def click_verified_near(self, handle, labels=("verify", "verified")):
        """Tap the VERIFY / VERIFIED button on the row that carries `handle` (row found by text,
        button by y). An unresolved row shows an orange VERIFY; a resolved one shows VERIFIED."""
        x = self.d.dump_hierarchy() or ""
        rows = re.findall(r'<node[^>]*text="([^"]*)"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', x)
        target_y = None
        for text, x1, y1, x2, y2 in rows:
            if handle.lower() in (text or "").lower():
                target_y = (int(y1) + int(y2)) // 2
                break
        if target_y is None:
            return False
        best = None
        for n in re.findall(r"<node[^>]*>", x):
            t = (re.search(r'text="([^"]*)"', n) or [None, ""])[1]
            if (t or "").strip().lower() not in labels:
                continue
            b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', n)
            if not b:
                continue
            cy = (int(b.group(2)) + int(b.group(4))) // 2
            cx = (int(b.group(1)) + int(b.group(3))) // 2
            if best is None or abs(cy - target_y) < abs(best[1] - target_y):
                best = (cx, cy)
        if best and abs(best[1] - target_y) < 160:
            self.d.click(best[0], best[1])
            return True
        return False

    def type_into_field(self, value):
        """Paste text into the first EditText (cookie box)."""
        el = self.d(className="android.widget.EditText")
        if not el.exists:
            el = self.d(className="android.widget.EditText", focused=True)
        if not el.exists:
            return False
        el.click()
        time.sleep(0.4)
        try:
            el.set_text(value)
        except Exception:
            self.d.shell(["input", "text", value.replace(" ", "%s")])
        time.sleep(0.4)
        return True


# ------------------------------------------------------------------------------------- flows
def dismiss_everything(ui, rounds=4):
    """Close any unexpected modal (Session Report, Telegram 'Later', Promo 'Claim Gift'/btnClose,
    Exit 'Stay', Cookie consent) using a single hierarchy snapshot per round."""
    closed = []
    for _ in range(rounds):
        batch = ui.sweep_modals()
        if not batch:
            break
        closed.extend(batch)
        time.sleep(0.5)
    return closed


def launch(ui, wait=6.0):
    """Cold-start Coinsta. `.ac.Main_follow` is NOT exported (Permission Denial when the app is
    closed) — the exported launcher activity is `.ac.LoginWith2FAActivity`, which forwards to Main."""
    try:
        ui.d.shell(["am", "force-stop", PKG])
        time.sleep(1.0)
        ui.d.shell(["am", "start", "-n", f"{PKG}/{LAUNCHER_ACT}"])
    except Exception:
        ui.d.app_start(PKG)
    time.sleep(wait)


def _click_chip(ui):
    """The `+ <handle>` chip on Main_follow is `coinsta.app:id/bbbbb` (~495px wide on a 1440px
    panel, so a width-ratio heuristic misses it). Geometry stays as the last-resort fallback."""
    if ui.click_id("bbbbb", timeout=1.5):
        return True
    x = ui.d.dump_hierarchy() or ""
    best = None
    for n in re.findall(r"<node[^>]*>", x):
        if 'clickable="true"' not in n:
            continue
        b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', n)
        if not b:
            continue
        x1, y1, x2, y2 = map(int, b.groups())
        w, h = x2 - x1, y2 - y1
        if w > ui.w * 0.3 and 0.15 * ui.h < y1 < 0.42 * ui.h and h < ui.h * 0.12:
            if best is None or y1 < best[1]:
                best = (x1, y1, x2, y2)
    if best:
        x1, y1, x2, y2 = best
        ui.d.click((x1 + x2) // 2, (y1 + y2) // 2)
        return True
    return False


def open_account_manager(ui):
    """Main_follow: chip (bbbbb) -> Account Manager.  LoginActivity: top half of the floating pill.
    Detected by the modal title text `Account Manager  v8.4.1` (the pill itself has no text)."""
    if ui.has("Account Manager"):
        return True
    dismiss_everything(ui, rounds=2)
    for opener in (lambda: _click_chip(ui),
                   lambda: ui.click_pill("manager")):
        try:
            opener()
        except Exception:
            pass
        for _ in range(5):
            time.sleep(1)
            if ui.has("Account Manager"):
                return True
    return ui.has("Account Manager")


def close_account_manager(ui):
    if ui.has("Account Manager"):
        ui.click("✕", contains=False, timeout=1.5)
        time.sleep(1.0)


def add_with_cookie(ui, handle, line):
    """+ ADD -> [New Account: CONTINUE] -> Standard Engine Continue -> pill `Login with Cookie` ->
    paste the FULL `username|password|cookies` line -> Login.  `line` is the creds line verbatim."""
    if not open_account_manager(ui):
        return False, "account manager did not open"
    if ui.has("@" + handle):
        return True, "already listed"
    ui.click("ADD", timeout=2.0)
    time.sleep(2)
    # a logged-in account makes Coinsta ask before it switches: "You will be logged out…"
    if ui.has("You will be logged out") or ui.has("New Account"):
        if not ui.click("CONTINUE", timeout=2.0):
            ui.click_id("android:id/button1", timeout=1.5)
        time.sleep(2)
    if ui.has("Select Login Method"):
        ui.click("Continue", contains=False, timeout=2.0)   # Standard Engine stays selected
        time.sleep(4)
    # LoginActivity opens instagram.com; the pill is canvas-drawn, so click its lower half
    for _ in range(8):
        if ui.pill_bounds():
            break
        time.sleep(1)
    if not ui.click_pill("cookie"):
        return False, "login-with-cookie pill not found"
    time.sleep(2.5)
    if not ui.has("Login via Cookie"):
        return False, "cookie dialog did not open"
    if not ui.type_into_field(line):
        return False, "no cookie input field"
    if not ui.click("Login", contains=False, timeout=2.0):
        return False, "login button missing"
    # the app resolves the account in the background; the proof is a row in the Account Manager
    for _ in range(12):
        time.sleep(2.5)
        if open_account_manager(ui) and ui.has("@" + handle):
            return True, "added"
    return False, "account row never appeared"


def verify_all(ui, handles, per_account_timeout=70):
    """Account Manager -> orange VERIFY on the given rows -> `ACCOUNT VERIFIED` splash (auto-closes).
    The row flips to a green VERIFIED; a row that already shows VERIFIED is left alone."""
    done = {}
    if not open_account_manager(ui):
        return {h: "manager not open" for h in handles}
    for handle in handles:
        if not ui.has("@" + handle):
            open_account_manager(ui)
        # only tap when the row is unresolved (button text VERIFY), never on VERIFIED
        if not ui.click_verified_near(handle, labels=("verify",)):
            done[handle] = "verified (already)" if ui.has("VERIFIED") else "row not found"
            continue
        t0 = time.time()
        state = "clicked"
        while time.time() - t0 < per_account_timeout:
            time.sleep(2)
            x = ui.d.dump_hierarchy() or ""
            if ui.sweep_modals(x):
                continue
            if "ACCOUNT VERIFIED" in x or "Your Account is Now Active" in x:
                state = "splash"
                continue
            if "You will be logged out" in x and ui.click("CONTINUE", timeout=1.5):
                state = "switched"
                continue
            if "Select Login Method" in x:
                ui.click("Continue", contains=False, timeout=1.5)
                state = "login-method"
                continue
            if "Account Manager" in x and "ACCOUNT VERIFIED" not in x:
                state = "back"
                break
            if ui.pill_bounds() and "Account Manager" not in x:
                ui.click_pill("manager")          # splash closed onto the blank LoginActivity
        # resolved when the handle's row no longer offers VERIFY
        x = ui.d.dump_hierarchy() or ""
        seg = x.split("@" + handle, 1)[1][:1500] if "@" + handle in x else ""
        still = re.search(r'text="VERIFY"', seg) is not None
        done[handle] = "unverified" if still else f"verified ({state})"
        time.sleep(1)
    return done


def start_mining(ui):
    """Main_follow -> AI Miner (smartminer) -> Select All -> Start Mining."""
    for _ in range(3):
        dismiss_everything(ui, rounds=2)
        if ui.has("Start Mining"):
            break
        ui.click_id("smartminer", timeout=2.5) or ui.click("AI Miner", timeout=2.0)
        time.sleep(2.5)
        dismiss_everything(ui, rounds=2)           # Telegram "Later" can land over the miner sheet
        if ui.has("Start Mining"):
            break
    if not ui.has("Start Mining"):
        return False
    ui.click("Select All", contains=False, timeout=2.5)
    time.sleep(1.0)
    if ui.click("Start Mining", timeout=3.0):
        time.sleep(3)
        return True
    return False


def mining_running(ui):
    """Running = the Smart AI card (`service_layout`, tvTitle `Smart AI | …`, `Active: n/m`)."""
    return bool(ui.d(resourceId=f"{PKG}:id/service_layout").exists
                and (ui.has("Smart AI") or ui.has("Active:")))


def device_report(ui):
    """Handles listed in the Account Manager and those whose button still reads VERIFY
    (unresolved / 'Blocked' in the old wording)."""
    x = ui.d.dump_hierarchy() or ""
    handles = sorted(set(re.findall(r"@([A-Za-z0-9_.]{4,30})", x)))
    unresolved = []
    for h in handles:
        seg = x.split(f"@{h}", 1)[1][:1500] if f"@{h}" in x else ""
        nxt = re.search(r"@[A-Za-z0-9_.]{4,30}", seg)
        if nxt:
            seg = seg[:nxt.start()]
        if re.search(r'text="VERIFY"', seg):
            unresolved.append(h)
    return handles, unresolved


# ------------------------------------------------------------------------------------- state
def load_state():
    if STATE.exists():
        try:
            return json.loads(STATE.read_text())
        except Exception:
            pass
    return {"assignments": {}, "cycles": 0}


def save_state(st):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1))


def record_suspended(handles, port=None):
    """Persist accounts flagged as `Account suspended by Instagram` in Session Report so the
    scheduler never retries them."""
    if not handles:
        return
    st = load_state()
    ledger = st.setdefault("assignments", {})
    healthy = st.setdefault("health", {})
    now = int(time.time())
    for h in handles:
        healthy[h] = {"verdict": "suspended", "why": "Session Report: Account suspended by Instagram", "at": now}
        rec = ledger.setdefault(h, {"device": str(port or ""), "added": now})
        rec["state"] = "suspended"
        rec["mining"] = False
    save_state(st)
    log(f"marked suspended from Session Report: {sorted(handles)}")


def v4_lines():
    """handle -> the verbatim `username|password|cookies` line (what Login via Cookie expects)."""
    out = {}
    if CREDS.exists():
        for line in CREDS.read_text().splitlines():
            parts = line.split("|")
            if len(parts) >= 3 and "sessionid=" in parts[2]:
                out[parts[0]] = line.strip()
    return out


def v4_accounts():
    out = {}
    if not CREDS.exists():
        return out
    for line in CREDS.read_text().splitlines():
        parts = line.split("|")
        if len(parts) < 3:
            continue
        uname, _pw, cookie = parts[0], parts[1], parts[2]
        if "sessionid=" not in cookie:
            continue
        out[uname] = cookie
    return out



def ig_health(cookie, timeout_s=70):
    """Load instagram.com with the account cookie and report whether IG still trusts it.

    The Coinsta Session Report stops with `Account suspended by Instagram (1357xxx)` for a
    suspended account — feeding those to the fleet wastes a device slot and a verify cycle,
    so every candidate is checked here first. Cached in the state ledger.
    """
    try:
        import sys as _sys
        _sys.path.insert(0, str(ROOT))
        import igv4
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        return "unknown", f"no browser ({type(e).__name__})"
    d = {}
    for kv in cookie.split("; "):
        if "=" in kv:
            k, v = kv.split("=", 1)
            d[k.strip()] = v
    cookies = [{"name": k, "value": v, "domain": ".instagram.com", "path": "/", "secure": True,
                "httpOnly": k in ("sessionid", "ds_user_id", "csrftoken", "mid", "rur", "ig_did", "datr")}
               for k, v in d.items()]
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch(headless=True, executable_path=igv4._chrome())
            ctx = b.new_context(user_agent=igv4.UA, viewport={"width": 393, "height": 852},
                                is_mobile=True, has_touch=True, locale="en-US")
            ctx.add_cookies(cookies)
            pg = ctx.new_page()
            pg.goto("https://www.instagram.com/", wait_until="domcontentloaded", timeout=timeout_s * 1000)
            pg.wait_for_timeout(2500)
            txt = " ".join(pg.locator("body").inner_text().split()).lower()
            url = pg.url
            ctx.close(); b.close()
    except Exception as e:  # noqa: BLE001
        return "unknown", f"load failed ({type(e).__name__})"
    if "suspended" in txt or "/accounts/suspended" in url or "disabled your account" in txt:
        return "suspended", txt[:90]
    # a logged-out shell is the password form, not a feed with "Log in" links in the sidebar
    if "/accounts/login" in url or ("password" in txt and "forgot" in txt):
        return "logged-out", txt[:90]
    if any(k in txt for k in ("suggested for you", "your story", "followers", "following", "explore")):
        return "alive", txt[:90]
    return "unknown", txt[:90]


def cycle(ports, dry=False, max_adds=0, verify=True):
    st = load_state()
    ledger = st.setdefault("assignments", {})
    pool = v4_accounts()
    lines = v4_lines()
    log(f"pool {len(pool)} · assigned {len(ledger)} · devices {ports}")
    new = [h for h in pool if h not in ledger]
    if max_adds:
        new = new[:max_adds]

    load = {p: sum(1 for v in ledger.values() if v.get("device") == p) for p in ports}
    healthy = st.setdefault("health", {})
    for handle in new:
        port = min(ports, key=lambda p: load[p])
        load[port] += 1
        if dry:
            log(f"DRY add {handle} → :{port}")
            continue
        # a suspended account can never mine — check before spending a verify cycle
        state_h = healthy.get(handle)
        if not state_h or state_h.get("verdict") == "unknown":
            verdict, why = ig_health(pool[handle])
            healthy[handle] = {"verdict": verdict, "why": why, "at": int(time.time())}
            save_state(st)
            log(f"  health {handle}: {verdict} — {why[:60]}")
        if healthy[handle]["verdict"] != "alive":
            log(f"skip {handle}: {healthy[handle]['verdict']}")
            continue
        try:
            ui = Ui(port)
            launch(ui, 7)
            closed = dismiss_everything(ui)
            ok, msg = add_with_cookie(ui, handle, lines[handle])
            log(f"add {handle} → :{port}: {msg} {('(closed: ' + ', '.join(closed) + ')') if closed else ''}")
            if ok and verify:
                res = verify_all(ui, [handle])
                log(f"  verify {handle}: {res.get(handle)}")
            # Coinsta reads its account list once per process: restart, then mine
            launch(ui, 7)
            dismiss_everything(ui)
            started = start_mining(ui) and mining_running(ui)
            log(f"  mining call on :{port}: {'started' if started else 'not started'}")
            ledger[handle] = {"device": port, "added": int(time.time()),
                              "state": msg, "mining": started}
            save_state(st)
        except Exception as e:  # noqa: BLE001
            log(f"add {handle} on :{port} failed: {type(e).__name__}: {e}")

    for port in ports:
        if dry:
            continue
        try:
            ui = Ui(port)
            launch(ui, 6)
            dismiss_everything(ui)
            open_account_manager(ui)
            handles, blocked = device_report(ui)
            close_account_manager(ui)
            if blocked:
                log(f":{port} unresolved rows: {blocked} → verifying")
                res = verify_all(ui, blocked)
                log(f"  {res}")
                launch(ui, 7)
                dismiss_everything(ui)
            if not mining_running(ui):
                log(f":{port} miner idle → starting")
                start_mining(ui)
        except Exception as e:  # noqa: BLE001
            log(f":{port} cycle failed: {type(e).__name__}: {e}")

    st["cycles"] = int(st.get("cycles", 0)) + 1
    st["last_cycle"] = int(time.time())
    save_state(st)


def main():
    ap = argparse.ArgumentParser("coin_hunter")
    ap.add_argument("--devices", default="")
    ap.add_argument("--interval", type=int, default=300)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-adds", type=int, default=1, help="accounts to add per cycle (default 1)")
    ap.add_argument("--no-verify", action="store_true")
    a = ap.parse_args()

    ports = [p.strip() for p in a.devices.split(",") if p.strip()] or [d["port"] for d in device_ports()]
    if not ports:
        sys.exit("no cm-* devices")
    log(f"coin hunter v2 · devices {ports} · interval {a.interval}s · max-adds {a.max_adds}")
    while True:
        try:
            cycle(ports, dry=a.dry_run, max_adds=a.max_adds, verify=not a.no_verify)
        except Exception as e:  # noqa: BLE001
            log("cycle error: " + "".join(traceback.format_exception_only(type(e), e)).strip())
        if a.once:
            return
        time.sleep(max(60, a.interval))


if __name__ == "__main__":
    main()
