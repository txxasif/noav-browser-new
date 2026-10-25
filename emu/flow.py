"""emu.flow — Meta -> IG onboarding runner (rule-based, uiautomator-driven).

Calibrated live 2026-10-19 on Redroid 13 (IG native app):
  passkey sheet -> login -> join card -> name -> username (no spaces, verified)
  -> Allow and create -> permission Deny x2 -> Not now -> Skip x4 -> home.
"""
from __future__ import annotations

import os
import time
from typing import Callable, Optional

from .adb import ChallengeRequired, DeadSession, Device, EmuError, PhoneWall, UsernameTaken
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
        if self.wait_foreground(30):
            return True
        self.dev.shell(f"monkey -p {IG_PKG} -c android.intent.category.LAUNCHER 1", timeout=30)
        return self.wait_foreground(30)

    def hygiene(self) -> None:
        self.log("hygiene: force-stop + pm clear (fresh onboarding state)")
        try:
            self.dev.connect()
        except Exception:
            pass
        self.dev.shell(f"am force-stop {IG_PKG}", timeout=20)
        code, out, err = self.dev.shell(f"pm clear {IG_PKG}", timeout=30)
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

    def login(self, email: str, password: str) -> None:
        ns = self.nodes()
        eds = U.edits(ns)
        if len(eds) < 2:
            raise EmuError("login form fields not found")
        self.log(f"login: {email[:3]}*** ({len(password)}-char pw)")
        # Fill by INDEX with a fresh dump each time (IME relayout otherwise
        # sends the password into empty space — the "password does nothing" bug).
        if not U.fill_edit(self.dev, 0, email):
            raise EmuError("email field did not accept input")
        if not U.fill_edit(self.dev, 1, password):
            raise EmuError("password field did not accept input")
        self.snap("login_filled")
        n = U.find_text(self.nodes(), ["log in"])
        if not n:
            raise EmuError("Log in button not found")
        self.dev.tap(int(n["cx"]), int(n["cy"]))
        self.tried_login = True
        time.sleep(2.0)

    def tap_card(self) -> None:
        ns = self.nodes()
        node, addr = U.find_email(ns)
        if not node:
            raise EmuError("join card (account email) not visible")
        self.log(f"join card: {addr}")
        self.dev.tap(int(node["cx"]), int(node["cy"]))
        time.sleep(2.5)

    def fill_name(self, display_name: str) -> None:
        if not U.fill_edit(self.dev, 0, display_name):
            raise EmuError("name field did not accept input")
        n = U.find_text(self.nodes(), ["next", "continue"])
        if n:
            self.dev.tap(int(n["cx"]), int(n["cy"]))
        else:
            self.dev.tap_base(360, 445)
        time.sleep(2.0)

    def fill_username(self, username: str) -> None:
        if " " in username:
            raise ValueError("username must not contain spaces")
        if not U.fill_edit(self.dev, 0, username):
            raise EmuError("username field did not accept input")
        # Verify no-space (an uncleared name leaks in otherwise).
        after = U.edits(self.nodes())
        if after and " " in str(after[0]["text"]):
            raise EmuError("username field contaminated with spaces — refusing to submit")
        n = U.find_text(self.nodes(), ["next", "continue"])
        if n:
            self.dev.tap(int(n["cx"]), int(n["cy"]))
        else:
            self.dev.tap_base(360, 513)
        time.sleep(2.5)

    def tap_exact_button(self, label: str, timeout: int = 20) -> bool:
        """Tap the clickable node whose text OR content-desc is exactly `label`.

        IG's igds buttons carry the visible label in `content-desc` with an EMPTY
        `text` (e.g. text="" desc="Allow and create"). Matching only `text` made
        every consent tap silently miss and the loop spin on the same screen.
        """
        end = time.time() + timeout
        want = label.strip().lower()
        while time.time() < end:
            for n in self.nodes():
                if not n["click"]:
                    continue
                if (str(n["text"]).strip().lower() == want
                        or str(n["desc"]).strip().lower() == want):
                    self.dev.tap(int(n["cx"]), int(n["cy"]))
                    time.sleep(1.2)
                    return True
            time.sleep(0.6)
        return False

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

    # -- main loop ---------------------------------------------------
    def run(self, email: str, password: str, display_name: str, username: str,
            max_steps: int = 70) -> str:
        """Full onboarding. Returns the IG handle on home. Raises on failure."""
        self.hygiene()
        self.snap("fresh")
        for step in range(max_steps):
            time.sleep(0.7)
            xml = U.dump_tree(self.dev)
            ns = U.parse_nodes(xml)
            low = U.hay(ns)
            self.snap(f"s{step:02d}", xml)
            self.log(f"[{step:02d}] {low[:140]} ({len(ns)} nodes)")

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

            if "something went wrong" in low and "try again" in low and step > 8:
                raise DeadSession("IG app dead session during join")
            if "mobile number required" in low or "what's your mobile number" in low:
                # NOTE: the login placeholder ("Username, email or mobile
                # number") also matches — require a wall-specific marker.
                if "required" in low or "enter" in low and "verification" in low:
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

            if (("username" in low or "email" in low) and "password" in low
                    and ("forgot" in low or "log in" in low) and not self.tried_login):
                self.login(email, password)
                continue

            if ("no instagram profile" in low or "create instagram" in low
                    or "join instagram" in low):
                node, _ = U.find_email(ns)
                if node:
                    self.tap_card()
                else:
                    self.dev.swipe_base(285, 800, 285, 520, 300)
                    time.sleep(1.5)
                continue

            if ("what's your name" in low or "add your name" in low) and "password" not in low:
                self.fill_name(display_name)
                continue

            if ("create a username" in low or "choose username" in low
                    or ("username" in low and "password" not in low and "name" not in low)):
                self.fill_username(username)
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
