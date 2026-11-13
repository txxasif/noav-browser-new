"""emu.flow — Meta -> IG onboarding runner (rule-based, uiautomator-driven).

Calibrated live 2026-10-19 on Redroid 13 (IG native app):
  passkey sheet -> login -> join card -> name -> username (no spaces, verified)
  -> Allow and create -> permission Deny x2 -> Not now -> Skip x4 -> home.
"""
from __future__ import annotations

import os
import time
from typing import Callable, Optional

from .adb import (AlreadyUsed, ChallengeRequired, DeadSession, Device, EmuError, ForeignSmsCode,
                  PhoneWall, UsernameTaken)
from . import ui as U

IG_PKG = "com.instagram.android"


class Onboarder:
    def __init__(self, dev: Device, log=None, art_dir: Optional[str] = None):
        self.dev = dev
        self.log = log or (lambda m: print(m, flush=True))
        self.art_dir = art_dir
        if art_dir:
            os.makedirs(art_dir, exist_ok=True)
        self._n = 0
        self.tried_login = False
        self._login_taps = 0  # Log-in submit retries (a tap can be absorbed by the IME/layout shift)
        self.phone_handler: Optional[Callable[['Onboarder'], bool]] = None  # opt-in: pass the phone wall with a virtual number
        self._wall_tries = 0
        self.code_provider: Optional[Callable[[], str]] = None  # opt-in: email OTP for the login code screen
        self._code_tries = 0
        # How long a tap waits for the screen to move before returning. Callers
        # that immediately await a marker (the direct chain) set this low: the
        # 2.5 s default was paid in full whenever a tap changed only a button's
        # state — measured 3.2 s per no-op tap, ~25 s per direct account.
        self.settle_s = 2.5

    # -- artifacts ---------------------------------------------------
    def snap(self, tag: str, xml: str = "") -> None:
        """Persist the step tree. Reuses the caller's dump (a second uiautomator
        dump + a screencap per step cost ~2-3 s each) and screenshots every 3rd
        step only — enough evidence, far less I/O."""
        if not self.art_dir:
            return
        try:
            xml = xml or U.dump_tree(self.dev)
            base = os.path.join(self.art_dir, f"{self._n:02d}_{tag}")
            with open(base + ".xml", "w") as fh:
                fh.write(xml or "<empty/>")
            if self._n % 3 == 0:
                self.dev.screenshot(base + ".png")
        except Exception:
            pass
        self._n += 1

    def nodes(self) -> list:
        return U.parse_nodes(U.dump_tree(self.dev))

    # -- hygiene -----------------------------------------------------
    def wait_foreground(self, timeout: int = 45) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            xml = U.dump_tree(self.dev)
            if f'package="{IG_PKG}"' in xml and len(U.parse_nodes(xml)) > 5:
                return True
            time.sleep(1.0)
        return False

    def launch(self) -> bool:
        self.dev.shell(f"am start -W -n {IG_PKG}/.activity.MainTabActivity", timeout=90)
        if self.wait_foreground(45):
            return True
        self.dev.shell(f"monkey -p {IG_PKG} -c android.intent.category.LAUNCHER 1", timeout=30)
        return self.wait_foreground(45)

    def hygiene(self) -> None:
        self.log("hygiene: force-stop + pm clear (fresh onboarding state)")
        try:
            self.dev.connect()
        except Exception:
            pass
        self.dev.shell(f"am force-stop {IG_PKG}", timeout=20)
        code, out, err = self.dev.shell(f"pm clear {IG_PKG}", timeout=30)
        U.reset_dumper(self.dev)      # pm clear un-binds the UI agent's window
        self.log(f"pm clear rc={code} {(out or err or '')[:120]}")
        self.dev.shell(f"settings put secure android_id {os.urandom(8).hex()}", timeout=10)
        self.dev.shell("settings put secure show_ime_with_hard_keyboard 0", timeout=10)
        if not self.launch():
            raise EmuError("IG not foreground after hygiene launch")

    # -- steps -------------------------------------------------------
    def dismiss_passkey(self) -> bool:
        """GMS Credential-Manager sheet (Back never touches IG underneath)."""
        self.dev.back()
        time.sleep(0.8)
        return True

    def login(self, email: str, password: str, nodes=None) -> None:
        ns = nodes if nodes is not None else self.nodes()
        eds = U.edits(ns)
        if len(eds) < 2:
            raise EmuError("login form fields not found")
        self.log(f"login: {email[:3]}*** ({len(password)}-char pw)")
        # Both fields in ONE pass: 2 dumps total instead of 3-4 per field.
        if not U.fill_edits(self.dev, [(0, email), (1, password)], nodes=ns):
            # Retry once — a dropped keystroke (IME animation) is the usual miss.
            self.log("login: refilling the form (first pass incomplete)")
            if not U.fill_edits(self.dev, [(0, email), (1, password)]):
                raise EmuError("login form did not accept input")
        self.snap("login_filled")
        n = U.find_text(self.nodes(), ["log in"])
        if not n:
            raise EmuError("Log in button not found")
        before = U.sig(self.dev)
        self.dev.tap(int(n["cx"]), int(n["cy"]))
        self.tried_login = True
        U.wait_change_fast(self.dev, before, timeout=8.0)

    def tap_card(self) -> None:
        ns = self.nodes()
        node, addr = U.find_email(ns)
        if not node:
            raise EmuError("join card (account email) not visible")
        self.log(f"join card: {addr}")
        self.dev.tap(int(node["cx"]), int(node["cy"]))
        time.sleep(2.5)

    def fill_name(self, display_name: str, nodes=None) -> None:
        if not U.fill_edits(self.dev, [(0, display_name)], nodes=nodes):
            raise EmuError("name field did not accept input")
        n = U.find_text(nodes if nodes is not None else self.nodes(), ["next", "continue"])
        if n:
            self.dev.tap(int(n["cx"]), int(n["cy"]))
        else:
            self.dev.tap_base(360, 445)
        U.wait_stable(self.dev, timeout=3.0, quiet=0.3)

    def fill_username(self, username: str, nodes=None) -> None:
        import re as _re
        # IG's own suggestion is already valid — accept it as-is, don't retype
        # (re-fill restarts validation and risks contamination).
        current = ""
        try:
            eds = U.edits(nodes if nodes is not None else self.nodes())
            current = str((eds[0].get("text") if eds else "") or "")
        except Exception:
            pass
        if _re.fullmatch(r"[A-Za-z0-9._]{3,30}", current or ""):
            self.log(f"username: keeping IG suggestion @{current}")
            if not self.tap_exact_button("Next", timeout=6, nodes=nodes):
                raise EmuError("username Next missing")
            return
        else:
            if " " in username:
                raise ValueError("username must not contain spaces")
            if not U.fill_edits(self.dev, [(0, username)]):
                raise EmuError("username field did not accept input")
            # Verify no-space (an uncleared name leaks in otherwise).
            after = U.edits(self.nodes())
            if after and " " in str(after[0]["text"]):
                raise EmuError("username field contaminated with spaces — refusing to submit")
            current = username
        n = U.find_text(self.nodes(), ["next", "continue"])
        if n:
            self.dev.tap(int(n["cx"]), int(n["cy"]))
        else:
            self.dev.tap_base(360, 513)
        U.wait_stable(self.dev, timeout=3.0, quiet=0.3)

    def tap_exact_button(self, label: str, timeout: int = 20, nodes=None) -> bool:
        """Tap the clickable node whose text OR content-desc is exactly `label`.

        IG's igds buttons carry the visible label in `content-desc` with an EMPTY
        `text` (e.g. text="" desc="Allow and create"). Matching only `text` made
        every consent tap silently miss and the loop spin on the same screen.
        """
        end = time.time() + timeout
        want = label.strip().lower()
        while True:
            pool = nodes if nodes is not None else self.nodes()
            nodes = None
            for n in pool:
                if not n["click"]:
                    continue
                if (str(n["text"]).strip().lower() == want
                        or str(n["desc"]).strip().lower() == want):
                    before = U.sig(self.dev)
                    self.dev.tap(int(n["cx"]), int(n["cy"]))
                    # Pixels move in ~0.15 s; a dump costs ~1.9 s. Settle cheap,
                    # let the caller's next dump read the new screen.
                    U.wait_change_fast(self.dev, before, timeout=self.settle_s)
                    U.wait_stable(self.dev, timeout=self.settle_s,
                                  quiet=min(0.30, max(0.12, self.settle_s / 4)))
                    return True
            if time.time() >= end:
                return False
            time.sleep(0.3)

    def tap_primary_cta(self, timeout: int = 8) -> bool:
        """Tap the big bottom button even when it has NO label.

        IG's igds buttons often expose the visible text only as a non-clickable
        TextView while the clickable parent is an anonymous View. Worse,
        find_text("next") matches the FOOTER sentence "Next, allow access or
        skip these steps…" and taps dead space. So: prefer a labeled exact
        match, else the widest clickable block in the lower third.
        """
        end = time.time() + timeout
        while time.time() < end:
            ns = self.nodes()
            H = self.dev.screen_size()[1]
            W = self.dev.screen_size()[0]
            cands = [n for n in ns
                     if n["click"] and (int(n["x2"]) - int(n["x1"])) > 0.45 * W
                     and int(n["y1"]) > 0.5 * H]
            if cands:
                # bottom-most, then widest: the CTA sits at the very bottom.
                cands.sort(key=lambda n: (int(n["y1"]), (int(n["x2"]) - int(n["x1"]))), reverse=True)
                n = cands[0]
                # skip a full-screen scrim (it swallows taps and does nothing)
                if (int(n["y2"]) - int(n["y1"])) < 0.30 * H:
                    self.dev.tap(int(n["cx"]), int(n["cy"]))
                    time.sleep(1.5)
                    return True
            time.sleep(0.6)
        return False

    def deny_system_dialog(self, timeout: int = 20) -> bool:
        """System permission popup (ALLOW / DON'T ALLOW) -> Don't allow."""
        end = time.time() + timeout
        while time.time() < end:
            for n in self.nodes():
                t = str(n["text"]).strip().lower().replace("’", "'")
                if t == "don't allow" and n["click"]:
                    self.dev.tap(int(n["cx"]), int(n["cy"]))
                    time.sleep(1.2)
                    return True
            time.sleep(0.6)
        return False


    @staticmethod
    def abort_reason(low: str):
        """Why this account must be dropped (row DELETED, next account), or None.

        Learned live: each of these screens is a dead end — no tap or wait can
        ever clear it, and sitting on it burns the whole account window.
          * "Can't find account / We can't find an account with <email>" — the
            Meta account is gone.
          * "Choose a way to confirm it's you" / "notification on another
            device" — the Meta account already made an IG profile.
          * "Check your text messages / Enter the code we sent to +***NN" — Meta
            wants an SMS to a number we do not own.
        """
        low = (low or "").lower()
        if ("can't find account" in low or "can’t find account" in low
                or "we can't find an account with" in low
                or "we can’t find an account with" in low):
            return AlreadyUsed("Meta account does not exist any more (Can't find account)")
        for marker in ("choose a way to confirm", "notification on another device",
                       "approve the login from another device"):
            if marker in low:
                return AlreadyUsed(f"account already used for IG: {marker}")
        if (("check your text messages" in low or "enter the code we sent to" in low)
                and "+***" in low.replace(" ", "")):
            return ForeignSmsCode("Meta wants an SMS for a number we do not own")
        # Unmasked variants (seen live): "Enter confirmation code ... sent via SMS to +224…"
        # and "Check your WhatsApp messages". Email-code screens never say SMS/WhatsApp.
        if (("confirmation code" in low and "via sms to" in low)
                or "check your whatsapp messages" in low
                or "code we sent to your whatsapp" in low):
            return ForeignSmsCode("Meta wants an SMS/WhatsApp code for a number we do not own")
        return None

    # -- main loop ---------------------------------------------------
    def run(self, email: str, password: str, display_name: str, username: str,
            max_steps: int = 70) -> str:
        """Full onboarding. Returns the IG handle on home. Raises on failure."""
        self.hygiene()
        self.snap("fresh")
        for step in range(max_steps):
            _t0 = time.time()
            time.sleep(0.15)
            xml = U.dump_tree(self.dev)
            ns = U.parse_nodes(xml)
            low = U.hay(ns)
            self.snap(f"s{step:02d}", xml)
            self.log(f"[{step:02d}] {U.prof_report()} | {low[:110]}")

            # IG died / was backgrounded: the dump is the Android launcher or
            # the status bar. The loop used to spin 20+ steps on that screen
            # ("ethernet. battery charging") until the step cap. Relaunch once,
            # then abort the account instead of burning the window.
            if not any(str(n.get("pkg") or "") == IG_PKG for n in ns):
                self._lost_app = getattr(self, "_lost_app", 0) + 1
                if self._lost_app > 2:
                    raise EmuError("Instagram left the foreground (launcher/system)")
                self.log("IG not in the foreground — relaunching")
                self.dev.shell(f"am start -n {IG_PKG}/.activity.MainTabActivity", timeout=60)
                U.wait_change_fast(self.dev, U.sig(self.dev), timeout=6.0)
                continue
            if U.on_home(ns):
                handle = U.capture_handle(ns)
                self.log(f"HOME @{handle}")
                return handle or username

            # "Review policies" sheet (opened by tapping a policy link). While it
            # is up every consent button is covered and the loop stalls forever.
            if "review policies" in low:
                self.log("close review-policies sheet")
                self.dev.back()
                time.sleep(1.0)
                continue

            if "use passkey from a different device" in low or "sign in another way" in low:
                self.log("dismiss passkey sheet")
                self.dismiss_passkey()
                continue

            # DEAD END (user rule 2026-10-19): a human-check/interstitial on the
            # join means the account is burned. Quit immediately, never retry it.
            for marker in ("confirm you're human", "confirm youre human",
                           "help us confirm", "we restrict", "verify it's you",
                           "verify its you", "checkpoint", "account suspended",
                           "check your notifications on another device",
                           "waiting for approval"):
                if marker in low:
                    raise ChallengeRequired(f"human check: {marker}")
            # USED-UP account (operator rule): a Meta account that already
            # created IG hits "Choose a way to confirm it's you" (device
            # approval) at login — delete it from the list, never retry it.
            _abort = self.abort_reason(low)
            if _abort is not None:
                raise _abort

            if "something went wrong" in low and "try again" in low and step > 8:
                raise DeadSession("IG app dead session during join")
            if "mobile number required" in low or "what's your mobile number" in low:
                # NOTE: the login placeholder ("Username, email or mobile
                # number") also matches — require a wall-specific marker.
                if "required" in low or "enter" in low and "verification" in low:
                    if self.phone_handler and self._wall_tries < 2:
                        self._wall_tries += 1
                        self.log("phone wall — trying a virtual number")
                        if self.phone_handler(self):
                            continue
                    raise PhoneWall("IG phone wall")
            if ("username" in low and ("notavailable" in U.norm(low) or "taken" in U.norm(low)
                                       or "isntavailable" in U.norm(low) or "invalid" in low)):
                raise UsernameTaken(username)

            if ("log in" in low and "sign up" in low and "password" not in low
                    and "username" not in low and not self.tried_login):
                n = U.find_text(ns, ["log in"])
                if n:
                    self.dev.tap(int(n["cx"]), int(n["cy"]))
                    time.sleep(1.5)
                continue
            if "i already have a profile" in low and not self.tried_login:
                n = U.find_text(ns, ["i already have a profile"])
                if n:
                    self.dev.tap(int(n["cx"]), int(n["cy"]))
                    time.sleep(1.5)
                continue

            if (self.code_provider and self._code_tries < 4 and U.edits(ns)
                    and ("confirmation code" in low or "security code" in low
                         or "enter the code" in low or "6-digit code" in low)):
                self._code_tries += 1
                code = ""
                for _ in range(6):
                    code = (self.code_provider() or "").strip()
                    if code:
                        break
                    time.sleep(5)
                if code:
                    self.log(f"login code screen — entering emailed code ({self._code_tries})")
                    U.fill_edits(self.dev, [(0, code)])
                    n = U.find_text(self.nodes(), ["continue", "next", "confirm"])
                    if n:
                        self.dev.tap(int(n["cx"]), int(n["cy"]))
                    time.sleep(2.5)
                continue

            if (("username" in low or "email" in low) and "password" in low
                    and ("forgot" in low or "log in" in low) and not self.tried_login):
                self.login(email, password, nodes=ns)
                continue

            # The Log-in tap can be absorbed (IME up, layout shift): still on
            # the form after a submit -> tap it again, loudly after 4 tries.
            if (("username" in low or "email" in low) and "password" in low
                    and ("forgot" in low or "log in" in low) and self.tried_login):
                # The submit request can take 10-20 s on a cold account. Waiting
                # for PIXELS is free; re-tapping early double-submits and then
                # declares "absorbed" on a login that was simply in flight.
                if U.wait_change_fast(self.dev, U.sig(self.dev), timeout=14.0):
                    continue
                self._login_taps += 1
                if self._login_taps > 3:
                    raise EmuError("login never navigated (3 taps, 14 s each)")
                n = U.find_text(ns, ["log in"])
                if n:
                    self.log(f"login form still up after 14 s — re-tapping ({self._login_taps})")
                    self.dev.tap(int(n["cx"]), int(n["cy"]))
                continue

            # Meta shows this sheet with two wordings: "No Instagram profile
            # found" and "No Instagram account found" (both carry the account
            # row to tap). Matching only the first left the loop spinning on
            # 26 identical dumps until the 70-step cap.
            if ("no instagram profile" in low or "no instagram account" in low
                    or "doesn't have an instagram" in low or "doesn’t have an instagram" in low
                    or "create instagram" in low or "join instagram" in low):
                node, _ = U.find_email(ns)
                if node:
                    self.tap_card()
                else:
                    self.dev.swipe_base(285, 800, 285, 520, 300)
                    time.sleep(1.5)
                continue

            if ("what's your name" in low or "add your name" in low) and "password" not in low:
                self.fill_name(display_name, nodes=ns)
                continue

            if ("create a username" in low or "choose username" in low
                    or ("username" in low and "password" not in low and "name" not in low)):
                self.fill_username(username, nodes=ns)
                continue

            if "birthday" in low or "date of birth" in low:
                if not self.tap_exact_button("Next", timeout=8):
                    self.dev.tap_base(360, 700)
                continue

            if ("allow the following" in low or "what this means" in low
                    or "finish creating your instagram profile" in low):
                # The button sits BELOW the fold; a blind tap hits the
                # "combine and use your info" LINK (opens Review policies).
                found = self.tap_exact_button("Allow and create", timeout=6)
                for _ in range(4):
                    if found:
                        break
                    self.dev.swipe_base(360, 900, 360, 400, 300)
                    time.sleep(0.6)
                    found = self.tap_exact_button("Allow and create", timeout=5)
                if not found:
                    self.tap_primary_cta(timeout=4)
                    self.log("Allow and create not visible — used primary CTA")
                continue
            if "agree to instagram" in low or ("i agree" in low and not U.on_home(ns)):
                found = self.tap_exact_button("I agree", timeout=6)
                for _ in range(4):
                    if found:
                        break
                    self.dev.swipe_base(360, 900, 360, 400, 300)
                    time.sleep(0.6)
                    found = self.tap_exact_button("I agree", timeout=5)
                if not found:
                    self.tap_primary_cta(timeout=4)
                    self.log("I agree not visible — used primary CTA")
                continue

            # Permission CHOOSER screen ("Allow Instagram to access your
            # device?" with Notifications + Contacts rows) -> tap Next.
            if ("allow instagram to access your device" in low
                    or "next, allow access or skip these steps" in low):
                # The visible label is a non-clickable TextView; the clickable
                # parent is an anonymous View (measured 41,2058-1039,2180).
                if not self.tap_exact_button("Next", timeout=4):
                    self.tap_primary_cta()
                continue

            # System permission dialogs (contacts / notifications).
            if ("allow instagram to access your contacts" in low
                    or "allow instagram to send you notifications" in low):
                self.deny_system_dialog()
                continue

            # Dismiss-only chain after account creation.
            if "save password" in low or "save your login info" in low or "remember login info" in low:
                if not self.tap_exact_button("Not now", timeout=8):
                    if not self.tap_exact_button("Never", timeout=6):
                        self.tap_exact_button("Skip", timeout=6)
                continue
            if ("turn on notifications" in low or "only get message notifications" in low):
                if not self.tap_exact_button("Not now", timeout=8):
                    self.tap_exact_button("Skip", timeout=6)
                continue
            if ("add a profile photo" in low or "create a profile that shows your vibe" in low
                    or "add profile photo" in low or "add name" in low and "add bio" in low):
                if not self.tap_exact_button("Skip", timeout=8):
                    self.tap_exact_button("Done", timeout=6)
                continue
            # "Do you want to find friends faster?" -> No, skip (never follow
            # Facebook friends). Learned live 2026-10-20 on ig1.
            if "do you want to find friends faster" in low:
                if not self.tap_exact_button("No, skip", timeout=6):
                    self.tap_exact_button("no skip", timeout=4)
                continue
            if "get more relevant friend suggestions" in low or "follow 5 or more people" in low:
                if not self.tap_exact_button("Skip", timeout=8):
                    # Last resort: follow a few suggested profiles.
                    for _ in range(3):
                        n = U.find_text(self.nodes(), ["follow"])
                        if not n:
                            break
                        self.dev.tap(int(n["cx"]), int(n["cy"]))
                        time.sleep(1.0)
                continue
            if "enter the email where you can be contacted" in low or "add an email address" in low:
                if not self.tap_exact_button("Skip", timeout=8):
                    self.tap_exact_button("Next", timeout=6)
                continue

            time.sleep(1.0)
        raise EmuError("onboarding timed out")
