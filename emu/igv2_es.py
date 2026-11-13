"""emu.igv2_es — Spanish-language IG app signup (strings being learned live; copy of igv2_ru with es strings).

Why: with the system language ru-RU the same signup reached the *restored* screen
("Вы снова можете использовать Instagram") and the feed instead of the phone wall.

    welcome -> (phone screen) "correo electrónico" -> email -> 6-digit code -> password
    -> birthday spinner (DPAD) -> name -> username -> terms -> human wall -> image captcha
    -> restored -> onboarding (skip everything) -> feed -> logout
    -> Via browser login (+ emailed code) -> cookie from Via's jar.

Reuses ArabicCreator's adb/uiautomator/OCR plumbing; only strings + flow differ.
"""
from __future__ import annotations

import os
import subprocess
import time
from typing import Callable, Dict, Optional

from emu import via_login
from emu.igv2_ar import ArabicCreator, ArError, ArPreblock, IG_PKG

M_WELCOME = ("Comenzar", "Crear cuenta nueva", "Registrarte con el correo electrónico",
             # English UI (observed live 2026-10-28 on a container left in en_US)
             "Create new account", "Get started", "Sign up with email")
M_EMAIL = "¿Cuál es tu correo electrónico?"
M_CODE = "Código de confirmación"
M_PASSWORD = "Crea una contraseña"
M_BIRTHDAY = "¿Cuándo naciste?"
M_NAME = "Nombre completo"
M_USERNAME = "Crea un nombre de usuario"
M_TERMS = "Aceptar las condiciones"
M_WALL = "Confirma que eres una persona"
M_CAPTCHA_FIELD = "Introduce el código de la imagen"
M_RESTORED = ("Ya puedes volver a usar Instagram", "ya no está suspendida",
              "You can use Instagram again", "no longer suspended")
M_APPEAL = ("solicitud de apelación", "solicitud de revisión", "estamos revisando", "en revisión",
            "appeal request", "under review", "we're reviewing")   # seen live 2026-10-25
M_PHONE = ("Introduce tu número de móvil", "Enter your mobile number",
           "You'll need to confirm this mobile number", "Enter confirmation code",
           "6-digit confirmation code", "Enter the 6-digit confirmation code",
           "Tendrás que confirmar este número de móvil", "Introduce tu número de celular",
           "Introduce tu número de teléfono", "necesitamos confirmar este número",
           "Confirma tu número", "Introduce el código de SMS")           # wall seen live 2026-10-25 after the captcha
# Video-selfie challenge: reached AFTER the SMS code is accepted (learned live
# 2026-10-28 with a Guinea +224 number). The emulator has no camera HAL, so this
# is a terminal outcome to park — never retried as a captcha failure.
M_SELFIE = ("Confirm you're a real person", "Confirm you are a real person",
            "video selfie", "Start video selfie", "Upload photo instead")

# English UI alternatives for every marker the flow matches (a container can be
# left in en_US: observed live 2026-10-28). Kept beside the Spanish strings so a
# single helper can test both without duplicating the whole flow.
EN = {
    M_WELCOME: ("Create new account", "Get started", "Sign up with email"),
    M_EMAIL: ("What's your email?",),
    M_CODE: ("Enter confirmation code", "confirmation code"),
    M_PASSWORD: ("Create a password",),
    M_BIRTHDAY: ("When's your birthday?",),
    M_NAME: ("Full name",),
    M_USERNAME: ("Create a username",),
    M_TERMS: ("Agree to terms",),
    M_WALL: ("Confirm you're human", "Confirm you are human"),
    M_CAPTCHA_FIELD: ("Enter the code from the image",),
}


def _hit(low: str, marker: str) -> bool:
    """True when ``marker`` (or its English alternative) appears in ``low``."""
    return marker in low or any(e in low for e in EN.get(marker, ()))


M_RATE = ("Vuelve a intentarlo más tarde", "Inténtalo de nuevo más tarde", "limitamos", "Inténtalo más tarde")
M_HOME = ("Inicio de Instagram",)
RATE_FRAGMENTS = ("Vuelve a intentarlo más tarde", "limitamos", "Inténtalo de nuevo más tarde", "Inténtalo más tarde")   # NOT the bare "Повторите попытку": the language-pack error uses it


class SpanishCreator(ArabicCreator):
    LANG = "es"

    # ---------------- device prep ----------------
    def ensure_arabic(self, reboot: bool = True) -> bool:        # name kept for run() parity
        loc = self.sh("shell", "getprop", "persist.sys.locale").strip()
        self.log(f"locale: {loc or '(unset)'}")
        return loc.startswith("es")

    PACK_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "igv2_packs", "es")   # per language: PACK_DIR is overridden by subclasses
    PACK_STAGE = "/sdcard/_igpack"

    def _app_dir(self):
        self.sh("root")
        uid = self.sh("shell", "stat", "-c", "%u:%g", f"/data/data/{IG_PKG}").strip() or "10077:10077"
        return f"/data/data/{IG_PKG}", uid

    def save_pack(self) -> bool:
        """After IG came up in Russian, copy its language pack to the HOST once (data/igv2_packs/ru)."""
        if os.path.isdir(self.PACK_DIR) and os.listdir(self.PACK_DIR):
            return True
        app, _ = self._app_dir()
        has = self.sh("shell", f"ls {app}/modules 2>/dev/null | grep -c i18n_{self.LANG}").strip()
        if has in ("", "0"):
            return False
        self.sh("shell", f"rm -rf {self.PACK_STAGE}; mkdir -p {self.PACK_STAGE}; cp -a {app}/modules {self.PACK_STAGE}/; "
                         f"[ -d {app}/app_strings ] && cp -a {app}/app_strings {self.PACK_STAGE}/; chmod -R 777 {self.PACK_STAGE}")
        os.makedirs(self.PACK_DIR, exist_ok=True)
        subprocess.run(["adb", "-s", self.serial, "pull", f"{self.PACK_STAGE}/.", self.PACK_DIR],
                       capture_output=True, timeout=120)
        ok = bool(os.listdir(self.PACK_DIR))
        self.log(f"language pack cached on the host: {ok}")
        return ok

    def hard_reset(self) -> bool:
        """``pm clear`` then, when the host has a cached Russian pack, push it back so IG does not
        download ~19 MB (1-5 min, sometimes never) through the proxy on every try."""
        self.sh("shell", "am", "force-stop", IG_PKG)
        self.sh("shell", "pm", "clear", IG_PKG)
        time.sleep(1.5)
        if os.path.isdir(self.PACK_DIR) and os.listdir(self.PACK_DIR):
            app, uid = self._app_dir()
            subprocess.run(["adb", "-s", self.serial, "shell", f"rm -rf {self.PACK_STAGE}; mkdir -p {self.PACK_STAGE}"],
                           capture_output=True, timeout=30)
            subprocess.run(["adb", "-s", self.serial, "push", f"{self.PACK_DIR}/.", self.PACK_STAGE],
                           capture_output=True, timeout=120)
            self.sh("shell", f"mkdir -p {app}/modules; cp -a {self.PACK_STAGE}/modules/. {app}/modules/ 2>/dev/null; "
                             f"[ -d {self.PACK_STAGE}/app_strings ] && cp -a {self.PACK_STAGE}/app_strings {app}/ 2>/dev/null; "
                             f"chown -R {uid} {app}/modules {app}/app_strings 2>/dev/null; restorecon -R {app} 2>/dev/null")
            self.log("language pack restored from the host cache")
        return True

    def launch(self) -> None:
        for _ in range(3):
            self.sh("shell", "am", "force-stop", IG_PKG)
            self.sh("shell", "am", "start", "-W", "-n", f"{IG_PKG}/.activity.MainTabActivity")
            end = time.time() + 40
            while time.time() < end:
                time.sleep(1.5)
                foc = self._focus()
                if "permissioncontroller" in foc:
                    self.sh("shell", "input", "keyevent", "4")
                    continue
                if IG_PKG in foc:
                    return
        raise ArError("IG did not come to foreground")

    # ---------------- helpers ----------------
    def tap_label(self, label: str, tries: int = 4, wait: float = 2.5) -> bool:
        """EXACT label first. Russian screens put the same word in headings ("Далее выберите
        включение…") that a substring match would hit instead of the button."""
        for _ in range(tries):
            ns = self.nodes()
            n = (next((x for x in ns if x["clk"] and label in (str(x["t"]).strip(), str(x["d"]).strip())), None)
                 or next((x for x in ns if label in (str(x["t"]).strip(), str(x["d"]).strip())), None)
                 or self.find(ns, desc=label) or self.find(ns, text=label)
                 or self.find(ns, desc=label, clickable=None) or self.find(ns, text=label, clickable=None))
            if n:
                self.tap(int(n["cx"]), int(n["cy"]), wait)
                return True
            time.sleep(0.5)
        return False

    def _txt(self) -> str:
        return self.screen_text(self.nodes())

    def _wait_any(self, needles, timeout: float = 25.0, poll: float = 0.4) -> str:
        """Poll until one needle shows; raises ArPreblock on the rate-limit modal. '' on timeout."""
        end = time.time() + timeout
        while time.time() < end:
            low = self._txt()
            for n in needles:
                if n in low:
                    return n
            if any(f in low for f in RATE_FRAGMENTS) and "Instagram" in low and len(low) < 400:
                self._dismiss_rate_limit(low)
                continue
            time.sleep(poll)
        return ""

    def _dismiss_rate_limit(self, low: str) -> None:
        """The "Vuelve a intentarlo más tarde" modal is only a notice: tapping OK lets the signup go on and the
        account IS created (seen live 2026-10-25) — but IG keeps it hidden until reviewed, so it is
        flagged for parking. Quit only if it keeps coming back."""
        self._rl_hits = getattr(self, "_rl_hits", 0) + 1
        self.flagged = True
        if self._rl_hits > 2:                 # IG keeps refusing: quit this try and cool the proxy
            raise ArPreblock(low[:80])
        self.log(f"rate-limit modal #{self._rl_hits} — dismissing with OK (account will be parked)")
        self.snap(f"rate_limit_{self._rl_hits}")
        for lab in ("OK", "Aceptar", "Entendido", "Vale", "Cerrar"):
            if self.tap_label(lab, tries=1, wait=1.5):
                return
        # unknown label: tap the dialog's own positive button (android:id/button1) or its lowest clickable text
        ns = self.nodes()
        btn = (next((n for n in ns if "button1" in str(n["res"])), None)
               or next(iter(sorted((n for n in ns if n["clk"] and str(n["t"]).strip()), key=lambda n: -int(n["cy"]))), None))
        if btn:
            self.log(f"rate-limit modal: tapping its button {str(btn['t'])!r}")
            self.tap(int(btn["cx"]), int(btn["cy"]), 1.5)

    def _must(self, ok: bool, step: str) -> None:
        """A step that did not reach its next screen fails HERE with the real screen text."""
        if ok:
            return
        low = self._txt()
        self.log(f"{step}: next screen not reached — {low[:200]!r}")
        self.snap(f"stuck_{step}")
        raise ArError(f"{step}: next did not advance")

    def _next(self, markers, timeout: float = 25.0, label: str = "Siguiente") -> bool:
        end = time.time() + timeout
        while time.time() < end:
            self.tap_label(label, tries=1, wait=0.5)
            if self._wait_any(markers, 5.0):
                return True
        return False

    # ---------------- signup steps ----------------
    def open_email_signup(self) -> None:
        end = time.time() + 300                           # cold start + language-pack download over a proxy: 1-4 min
        seen, since, restarts = "", time.time(), 0
        while time.time() < end:
            low = self._txt()
            if low[:120] != seen:
                seen, since = low[:120], time.time()
            elif time.time() - since > 50 and restarts < 3 and not _hit(low, M_EMAIL):
                restarts += 1                              # frozen on one screen (e.g. "Cargando…"): restart IG
                self.log(f"screen frozen for 50s ({low[:60]!r}) — restarting IG ({restarts}/3)")
                self.sh("shell", "am", "force-stop", IG_PKG)
                time.sleep(1.5)
                self.sh("shell", "am", "start", "-n", f"{IG_PKG}/.activity.MainTabActivity")
                seen, since = "", time.time()
                continue
            if _hit(low, M_EMAIL):
                try:
                    self.save_pack()
                except Exception as exc:  # noqa: BLE001
                    self.log(f"pack cache skipped: {exc}")
                return
            if IG_PKG not in self._focus():              # first launch only downloads the pack, then drops to the launcher
                self.log("IG left the foreground (pack download done?) — relaunching")
                self.sh("shell", "am", "start", "-n", f"{IG_PKG}/.activity.MainTabActivity")
                time.sleep(4.0)
                continue
            if "Instalando" in low or "Espera un momento" in low:   # pack is downloading — just wait
                time.sleep(3.0)
                continue
            if "no se puede instalar" in low:
                self.log("language pack not ready — retrying")
                if not self.tap_label("Reintentar", tries=1, wait=4.0):
                    self.tap_label("Reintentar", tries=1, wait=4.0)
                time.sleep(6.0)
                continue
            # the LOGIN screen also says "correo electrónico" ("Usuario, correo electrónico o móvil"), so the
            # sign-up-by-email button is found by its own wording, never by that fragment alone
            em_btn = next((x for x in self.nodes() if x["clk"] and "regist" in (str(x["t"]) + str(x["d"])).lower()
                           and "correo" in (str(x["t"]) + str(x["d"])).lower()), None)
            if em_btn:
                self.tap(int(em_btn["cx"]), int(em_btn["cy"]), 1.0)
            elif "Comenzar" in low:
                self.tap_label("Comenzar", tries=1, wait=1.5)
            elif "Crear cuenta nueva" in low:
                self.tap_label("Crear cuenta nueva", tries=1, wait=1.5)
            else:
                time.sleep(0.8)
        self.log(f"welcome screens: {self._txt()[:160]!r}")
        self.snap("no_email_screen")
        raise ArError("email screen not reached")

    def submit_email(self, email: str) -> None:
        for attempt in range(3):
            if IG_PKG not in self._focus() or not _hit(self._txt(), M_EMAIL):   # IG drops to the launcher after the pack download
                self.log("email screen not up (IG left the foreground?) — relaunching")
                self.sh("shell", "am", "start", "-n", f"{IG_PKG}/.activity.MainTabActivity")
                time.sleep(4.0)
                self.open_email_signup()
            self.fill_first_edit(email, clear=80)          # clear first: a retry must not append a second copy
            if self._next([M_CODE, "Introduce el código", "Enter confirmation code"], 25):
                return
            cur = self._txt()
            if "We restrict certain activity" in cur or "restrict certain activity" in cur.lower():
                # inline error under the email field (English whatever the app language): this IP/device is refused
                self.snap("email_restricted")
                raise ArPreblock("restricted at the email step")
            self.log(f"email next did not advance (attempt {attempt + 1}/3): {cur[:120]!r}")
            self.snap(f"email_attempt{attempt + 1}")
        low = self._txt()
        self.log(f"email screen stuck for {email.partition('@')[2]}: {low[:200]!r}")
        self.snap("email_stuck")
        raise ArError("email screen: next did not advance")

    def submit_code(self, code: str) -> None:
        self.fill_first_edit(code, clear=0)          # the screen advances by itself on 6 digits
        # next screen varies (password / birthday / name ...): drive_signup() handles whichever shows up

    def drive_signup(self, password: str, display: str, username: str, year: int = 1995) -> None:
        """State-driven: act on whatever signup screen is showing until the terms page is accepted
        or the wall/captcha appears. IG changes the ORDER (the password screen was seen skipped)."""
        end = time.time() + 300
        seen, since, filled = "", time.time(), {}
        while time.time() < end:
            low = self._txt()
            if _hit(low, M_CAPTCHA_FIELD) or _hit(low, M_WALL) or any(m in low for m in M_RESTORED):
                return
            if _hit(low, M_TERMS) or "Aceptar las condiciones" in low:
                if getattr(self, "_last_screen", "") and not getattr(self, "_pw_set", False):
                    self.log("WARNING: the password screen never appeared — the account password is unknown")
                self.accept_terms()
                return
            if any(f in low for f in RATE_FRAGMENTS) and len(low) < 400:
                self._dismiss_rate_limit(low)
                continue
            screen = ("password" if _hit(low, M_PASSWORD) else "birthday" if _hit(low, M_BIRTHDAY)
                      else "name" if (_hit(low, M_NAME) or "¿Cómo te llamas?" in low)
                      else "username" if (_hit(low, M_USERNAME) or "Nombre de usuario" in low) else "")
            if screen and screen != getattr(self, "_last_screen", ""):
                self.log(f"signup screen: {screen}")
                self._last_screen = screen
            # fill each screen ONCE (re-typing restarts IG's validation and Далее never enables);
            # afterwards only re-tap Далее until the screen changes; refill if it stays 25 s
            now = time.time()
            fresh = screen and (screen not in filled or now - filled[screen] > 25)
            if screen == "password":
                if fresh:
                    self.fill_first_edit(password, clear=20)
                    self._pw_set = True
                    filled[screen] = now
                self.tap_label("Siguiente", tries=1, wait=1.5)
            elif screen == "birthday":
                if fresh:
                    self.set_birthday(year)
                    filled[screen] = now
                self.tap_label("Siguiente", tries=1, wait=1.5)
            elif screen == "name":
                if fresh:
                    self.fill_first_edit(display)
                    filled[screen] = now
                self.tap_label("Siguiente", tries=1, wait=1.5)
            elif screen == "username":
                if fresh:
                    self.fill_first_edit(username, clear=30)
                    filled[screen] = now
                    time.sleep(2.5)                       # availability check must finish before Далее enables
                self.tap_label("Siguiente", tries=1, wait=1.5)
            else:
                time.sleep(0.8)
            if low[:100] != seen:
                seen, since = low[:100], time.time()
            elif time.time() - since > 45:           # wedged on the same screen
                self._must(False, "signup")
        self._must(False, "signup")

    def set_password(self, password: str) -> None:
        self.fill_first_edit(password, clear=20)
        self._must(self._next([M_BIRTHDAY, "When's your birthday?"], 25), "password")

    def _age(self) -> Optional[int]:
        import re
        m = re.search(r"Fecha de nacimiento \((\d+)", self._txt())
        return int(m.group(1)) if m else None

    def set_birthday(self, year: int = 1995) -> None:
        """Spinner dialog: type the year into its numberpicker EditText (DPAD/swipes drop most
        events; typing is exact — verified live 2026-10-25), Enter, УСТАНОВИТЬ.
        Success is read from the FIELD's age label (day/month stay today's => age = now - year)."""
        want = time.localtime().tm_year - year
        for attempt in range(3):
            if self._age() == want:
                return
            self.tap_label("Fecha de nacimiento", tries=2, wait=1.0)
            if not self._wait_any(["Elige una fecha"], 8):
                continue
            ed = [n for n in self.nodes() if "numberpicker_input" in str(n["res"])]
            if not ed:
                continue
            yr = max(ed, key=lambda n: int(n["cx"]))      # right-most picker = year
            self.tap(int(yr["cx"]), int(yr["cy"]), 1.0)
            self.key("123")
            self.key("67", n=6)
            self.type_text(str(year))
            time.sleep(0.5)
            self.key("66")
            time.sleep(1.0)
            if "mInputShown=true" in self.sh("shell", "dumpsys input_method | grep -m1 mInputShown"):
                self.key("4")                            # hide the keyboard; the dialog stays, its buttons move
                time.sleep(1.2)
            ok = None
            for _ in range(4):                           # dumps taken mid-animation give stale positions
                ok = (self.find(self.nodes(), text="GUARDAR", clickable=None)
                      or next((n for n in self.nodes() if "android:id/button1" in str(n["res"])), None))
                if ok:
                    break
                time.sleep(0.8)
            if ok:
                self.tap(int(ok["cx"]), int(ok["cy"]), 1.5)
            else:
                self.log("birthday: GUARDAR not found")
            age = self._age()
            self.log(f"birthday: typed {year} (round {attempt}, age now {age})")
            if age == want:
                return
        for _ in range(4):                              # a dump taken mid-animation reads None: look again before failing
            time.sleep(0.8)
            if self._age() == want:
                return
        raise ArError(f"birthday year did not land (age {self._age()}, wanted {want})")

    def set_name(self, display: str) -> None:
        self._wait_any([M_NAME, "Full name"], 15)
        self.fill_first_edit(display)
        self._must(self._next([M_USERNAME, "Nombre de usuario", "Create a username"], 25), "name")

    def set_username(self, username: str) -> None:
        self.fill_first_edit(username, clear=30)
        time.sleep(1.2)                                   # availability check
        self._must(self._next([M_TERMS, "Condiciones", "Agree to terms"], 25), "username")

    def accept_terms(self) -> None:
        """Tap 'Принимаю' until the terms page is really gone (a single tap was seen to be dropped)."""
        for attempt in range(5):
            if not self.tap_label("Acepto", tries=2, wait=1.0):
                low = self._txt()
                if not _hit(low, M_TERMS) and "Aceptar las condiciones" not in low:
                    return                            # the page already moved on (e.g. after the modal was dismissed)
                raise ArError("terms accept button not found")
            end = time.time() + 12
            while time.time() < end:
                low = self._txt()
                # modal FIRST: it covers the page, so "terms text gone" would wrongly read as accepted
                if any(f in low for f in RATE_FRAGMENTS) and len(low) < 400:
                    self._dismiss_rate_limit(low)       # the terms page is still behind it: tap Принимаю again
                    break
                if not _hit(low, M_TERMS) and "Aceptar las condiciones" not in low:
                    return
                time.sleep(0.8)
            self.log(f"terms page still up after tap {attempt + 1} — tapping again")
        raise ArError("terms page never accepted")

    def pass_wall(self) -> None:
        """Spinner (~10-30 s) -> 'Продолжить' on the human wall -> captcha screen (or an outcome)."""
        end = time.time() + 70
        while time.time() < end:
            low = self._txt()
            if _hit(low, M_CAPTCHA_FIELD) or any(m in low for m in M_RESTORED):
                return
            if _hit(low, M_WALL) or ("Continuar" in low and "persona" in low):
                self.tap_label("Continuar", tries=1, wait=1.5)
                continue
            if any(f in low for f in RATE_FRAGMENTS) and len(low) < 400:
                self._dismiss_rate_limit(low)
                continue
            if _hit(low, M_TERMS) or "Aceptar las condiciones" in low:       # modal was dismissed, terms page is back
                self.accept_terms()
                continue
            time.sleep(0.8)

    # ---------------- captcha + outcome ----------------
    def _classified(self, low: str) -> str:
        if any(m in low for m in M_APPEAL):
            # Seen live: the appeal screen flips to "restored" within ~30 s in the APP, yet the web
            # still answers "No se encontró la cuenta" for that profile (hidden until reviewed). Treat
            # any appeal as under-review: park it and revisit the browser login later.
            return "appeal"
        if any(m in low for m in M_RESTORED):
            return "passed"
        if any(m in low for m in M_SELFIE):
            return "selfie"
        if any(m in low for m in M_PHONE) and "Omitir" not in low:
            return "phone"
        if any(f in low for f in RATE_FRAGMENTS) and len(low) < 400:
            return "preblock"
        if any(h in low for h in M_HOME):
            return "passed"
        if "Aceptar las condiciones" in low:
            return "preblock"                    # never got past the terms step
        self.log(f"unclassified screen: {low[:140]!r}")
        self.snap("unclassified")
        return "dead"

    def solve_captcha(self, attempts: int = 8) -> str:
        ocr = self._ocr()
        last = ""
        for i in range(1, attempts + 1):
            low = self._txt()
            if not _hit(low, M_CAPTCHA_FIELD):
                return self._classified(low)
            code = self.read_captcha(ocr)
            self.log(f"captcha {i}: read {code or '(none)'}")
            if not code or code == last:
                self.tap_label("solicita uno nuevo", wait=3)
                last = ""
                continue
            last = code
            self.fill_first_edit(code, clear=0, min_y=300)
            before = self._band_sig()
            self.tap_label("Siguiente", tries=2, wait=0.8)
            end = time.time() + 14
            while time.time() < end:
                low = self._txt()
                if not _hit(low, M_CAPTCHA_FIELD):
                    return self._classified(low)
                if abs(self._band_sig() - before).mean() > 6:
                    break                                   # image refreshed = rejected
                time.sleep(0.4)
        return "dead"

    # ---------------- phone wall via a virtual number (opt-in: IGV2_ZENEX_KEY) ----------------
    _TWO_DIGIT = {"20", "27", "30", "31", "32", "33", "34", "36", "39", "40", "41", "43", "44", "45", "46", "47",
                  "48", "49", "51", "52", "53", "54", "55", "56", "57", "58", "60", "61", "62", "63", "64", "65",
                  "66", "81", "82", "84", "86", "90", "91", "92", "93", "94", "95", "98"}

    def _dial_len(self, number: str) -> int:
        return 1 if number[0] in "17" else 2 if number[:2] in self._TWO_DIGIT else 3

    def _pick_country(self, dial: str) -> bool:
        """Open the country sheet and scroll until the row whose code reads +<dial> is on screen."""
        cur = next((n for n in self.nodes() if "+" in str(n["t"]) and int(n["cx"]) < 300
                    and "EditText" not in str(n["c"])), None)
        if not cur:
            return False
        self.tap(int(cur["cx"]), int(cur["cy"]), 2.0)
        w, h = self._screen()
        for _ in range(90):
            hit = next((n for n in self.nodes() if str(n["t"]).strip() == "+" + dial), None)
            if hit:
                self.tap(int(hit["cx"]), int(hit["cy"]), 1.5)
                return True
            self.sh("shell", "input", "swipe", str(w // 2), str(int(h * 0.82)), str(w // 2), str(int(h * 0.37)), "250")
            time.sleep(0.5)
        return False

    def pass_phone_wall(self, zenex) -> bool:
        """Learned live 2026-10-25: country sheet (scroll to '+NNN'), number field, 'Отправить код';
        IG may answer 'sent via WhatsApp' -> tap 'Отправить код в SMS'; then the 6-digit field + 'Далее'.
        The number comes from the busiest Instagram/Facebook range of the Zenex live feed."""
        rows = sorted(zenex.ranges("INSTAGRAM") + zenex.ranges("FACEBOOK"), key=lambda x: -int(x.get("hits") or 0))
        if not rows:
            self.log("zenex: no live ranges")
            return False
        # Optional country lock: IGV2_ZENEX_DIAL=224 keeps only ranges whose
        # prefix matches (Guinea +224) instead of always taking the busiest one.
        want = str(os.environ.get("IGV2_ZENEX_DIAL", "")).strip().lstrip("+")
        if want:
            mine = [r for r in rows if str(r.get("range", "")).startswith(want)]
            if mine:
                rows = mine
                self.log(f"zenex: country +{want} ranges={len(mine)}")
            else:
                self.log(f"zenex: no live range for +{want} — falling back to the busiest")
        num = zenex.get_number(rows[0]["range"])["full_number"]
        dl = self._dial_len(num)
        dial, nat = num[:dl], num[dl:]
        self.log(f"zenex: number +{dial} {nat} from range {rows[0]['range']}")
        if not self._pick_country(dial):
            self.log(f"zenex: country +{dial} not in the list")
            return False
        ed = next((n for n in self.nodes() if "EditText" in str(n["c"])), None)
        if not ed:
            return False
        self.tap(int(ed["cx"]), int(ed["cy"]), 0.8)
        self.key("123")
        self.key("67", n=14)
        self.type_text(nat)
        self.key("4") if "mInputShown=true" in self.sh("shell", "dumpsys input_method | grep -m1 mInputShown") else None
        self.tap_label("Enviar código", tries=3, wait=4.0)
        low = self._txt()
        if "WhatsApp" in low and "Enviar código por SMS" in low:
            self.tap_label("Enviar código por SMS", tries=2, wait=3.0)
        code = zenex.wait_code(num, int(os.environ.get("IGV2_ZENEX_WAIT", "150")))
        self.log(f"zenex: sms {'arrived' if code else 'did NOT arrive'}")
        if not code:
            return False
        self.fill_first_edit(code, clear=0, min_y=300)
        self.tap_label("Siguiente", tries=2, wait=4.0)
        end = time.time() + 20
        while time.time() < end:
            low = self._txt()
            if any(m in low for m in M_SELFIE):
                self.log("zenex: code accepted — IG escalates to a video selfie (no camera HAL)")
                return False
            if not any(m in low for m in M_PHONE):
                return True
            time.sleep(1.0)
        return False

    # ---------------- onboarding + logout ----------------
    SKIPS = ("Omitir", "No, omitir", "Ahora no", "Más tarde", "No permitir")

    def finish_onboarding(self) -> str:
        """Skip every post-signup step until the feed. 'ok' | 'phone' | 'appeal' | 'dead'.

        Screens seen live (ru): contacts 'Далее' (+ system ЗАПРЕТИТЬ), notifications 'Далее'
        (opens Android settings -> back) / 'Пропустить', find-friends, follow list, profile
        photo, 'Нет, пропустить', 'Готово'."""
        end = time.time() + 150
        last, same = "", 0
        while time.time() < end:
            foc = self._focus()
            if "permissioncontroller" in foc:
                self.tap_label("NO PERMITIR", tries=2, wait=1.0)
                continue
            if "com.android.settings" in foc:                # notification settings opened by 'Далее'
                self.sh("shell", "input", "keyevent", "4")
                time.sleep(1.5)
                continue
            if IG_PKG not in foc:
                self.sh("shell", "am", "start", "-n", f"{IG_PKG}/.activity.MainTabActivity")
                time.sleep(3.0)
                continue
            ns = self.nodes()
            low = self.screen_text(ns)
            if any(h in low for h in M_HOME) and "Inicio" in low:
                return "ok"
            if any(m in low for m in M_APPEAL) and not any(m in low for m in M_RESTORED):
                return "appeal"
            same = same + 1 if low[:120] == last else 0
            last = low[:120]
            if same >= 6:                                    # wedged on one screen: poke the back button
                self.sh("shell", "input", "keyevent", "4")
                same = 0
            if "Esta página no está disponible" in low:
                self.tap_label("Actualizar", tries=1, wait=2.5)
                continue
            for lab in self.SKIPS:                           # prefer an explicit skip
                if self.tap_label(lab, tries=1, wait=1.5):
                    break
            else:
                if "Listo" in low:
                    self.tap_label("Listo", tries=1, wait=3)
                elif "Siguiente" in low:
                    self.tap_label("Siguiente", tries=1, wait=2.5)
                elif "Continuar" in low:
                    self.tap_label("Continuar", tries=1, wait=2.5)
                else:
                    time.sleep(0.8)
        return "ok" if any(h in self._txt() for h in M_HOME) else "dead"

    def approve_login(self) -> bool:
        """Open the app; if it shows 'Suspicious login attempt prevented', confirm it was us."""
        self.sh("shell", "am", "force-stop", IG_PKG)
        self.sh("shell", "am", "start", "-n", f"{IG_PKG}/.activity.MainTabActivity")
        end = time.time() + 25
        while time.time() < end:
            if "permissioncontroller" in self._focus():
                self.tap_label("NO PERMITIR", tries=2, wait=1.0)
                continue
            low = self._txt()
            if "intentó iniciar sesión" in low or "Intento de inicio de sesión sospechoso" in low:
                ok = self.tap_label("Fui yo", tries=2, wait=3.0)
                self.log("approve: tapped 'it was me'" if ok else "approve: prompt seen, button missing")
                return ok
            if any(h in low for h in M_HOME):
                time.sleep(2.0)
                continue
            time.sleep(1.0)
        return False

    def logout(self) -> bool:
        self.sh("shell", "am", "start", "-n", f"{IG_PKG}/.activity.MainTabActivity")
        w, h = self._screen()
        self.tap_label("Perfil", tries=3, wait=2.0)
        if not self.tap_label("Configuración", tries=3, wait=2.5):
            return False
        self._wait_any(["Configuración y actividad"], 15)
        end = time.time() + 40
        while time.time() < end:
            ns = self.nodes()
            hit = next((n for n in ns if n["t"] == "Cerrar sesión" or n["d"] == "Cerrar sesión"), None)
            if hit and int(hit["cy"]) < h - 60:
                self.tap(int(hit["cx"]), int(hit["cy"]), 1.5)
                break
            self.sh("shell", "input", "swipe", str(w // 2), str(int(h * 0.78)), str(w // 2), str(int(h * 0.22)), "250")
            time.sleep(0.5)
        else:
            return False
        # confirm dialog: the exact 'Выйти' button (title is 'Выйти из аккаунта?')
        for _ in range(8):
            ns = self.nodes()
            btn = next((n for n in ns if n["t"] == "Cerrar sesión"), None)
            if btn:
                self.tap(int(btn["cx"]), int(btn["cy"]), 3)
                return bool(self._wait_any(["Usar otro perfil", "Crear cuenta nueva"], 20))
            time.sleep(0.6)
        return False

    def _screen(self):
        out = self.sh("shell", "wm", "size")
        import re
        m = re.search(r"(\d+)x(\d+)", out.splitlines()[-1] if out else "")
        return (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)

    # ---------------- orchestration ----------------
    def run(self, *a, **kw) -> Dict[str, str]:
        try:
            return self._run(*a, **kw)
        except ArPreblock as exc:
            self.snap("ratelimit")
            self.log(f"rate-limit — dead end: {exc}")
            return {"status": "preblock", "handle": "", "cookie": "",
                    "detail": "rate-limit during signup (dead end)"}

    def _run(self, email: str, password: str, display: str, username: str,
             code_fetcher: Optional[Callable[[], str]] = None,
             year: int = 1995, deadline_s: int = 900, login_code_fetcher=None) -> Dict[str, str]:
        self._deadline = time.time() + deadline_s
        self.ensure_arabic()
        self.clean_state()
        self.launch()
        self.snap("welcome")
        self.open_email_signup()
        self.submit_email(email)
        if not code_fetcher:
            raise ArError("code_fetcher required")
        t_code = time.time()
        code = code_fetcher()
        self.log(f"email code {'arrived' if code else 'did NOT arrive'} in {time.time() - t_code:.0f}s ({email.partition('@')[2]})")
        if not code:
            return {"status": "no_email_code", "handle": "", "cookie": "", "detail": f"no OTP for {email}"}
        self.submit_code(code)
        self.drive_signup(password, display, username, year)
        self.pass_wall()
        outcome = self.solve_captcha()
        self.log(f"signup outcome: {outcome}")
        if outcome == "phone" and os.environ.get("IGV2_HOLD_PHONE"):
            self.log("HOLD: parked on the phone wall for manual learning — process exits, device left as is")
            self.snap("phone_wall")
            os._exit(0)
        if outcome == "phone" and os.environ.get("IGV2_ZENEX_KEY"):
            from emu.zenex import Zenex
            if self.pass_phone_wall(Zenex(os.environ["IGV2_ZENEX_KEY"])):
                outcome = "passed"                      # the account now has a verified number
            elif any(m in self._txt() for m in M_SELFIE):
                # The SMS code WAS accepted; IG then asks for a video selfie.
                # Park it as its own outcome so a retry does not burn captchas
                # and numbers on a wall the emulator cannot pass (no camera HAL).
                outcome = "selfie"
        if outcome != "passed":
            return {"status": outcome, "handle": "", "cookie": "", "detail": f"post-captcha outcome: {outcome}"}
        ob = self.finish_onboarding()
        self.snap("onboarded")
        if ob != "ok":
            return {"status": ob, "handle": username, "cookie": "", "detail": f"onboarding: {ob}"}
        if getattr(self, "flagged", False):                       # rate-limit modal at signup: hidden until reviewed
            return {"status": "appeal", "handle": username, "cookie": "", "skip_verify": True,
                    "detail": "created after the rate-limit modal — web hides it until IG's review"}
        if os.environ.get("IGV2_KEEP_SESSION"):
            # Coinsta approval test: leave the account logged in on THIS emulator (the approver), keep the
            # proxy relay alive (this process owns it) and hand the credentials over via data/ (untracked).
            import json as _json
            keep = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "igv2_keep.json")
            os.makedirs(os.path.dirname(keep), exist_ok=True)
            with open(keep, "w", encoding="utf-8") as fh:
                _json.dump({"username": username, "password": password, "email": email, "serial": self.serial,
                            "lang": "ru", "at": int(time.time())}, fh)
            self.log(f"KEEP: @{username} left logged in on {self.serial} (credentials in data/igv2_keep.json) — holding the relay up")
            for _ in range(720):                       # up to 1 h; kill this process when the test is done
                time.sleep(5)
            return {"status": "kept", "handle": username, "cookie": "", "skip_verify": True, "detail": "session kept"}
        if not self.logout():
            return {"status": "no_cookie", "handle": username, "cookie": "", "detail": "logout failed"}
        # app logged out -> web login in the scripted browser (CDP): real tap on the blue pill, the
        # emailed code, in-app approval and the "continue as" / "save login" pages are all handled there
        from emu import ar_browser
        from emu.adb import Device, EmuError
        try:
            got = ar_browser.login_and_export(Device(self.serial), username, password, log=self.log,
                                              timeout_s=170, code_fetcher=login_code_fetcher)
        except EmuError as exc:
            hidden = "not found" in str(exc)
            return {"status": "appeal" if hidden else "no_cookie", "handle": username, "cookie": "",
                    "skip_verify": hidden, "detail": f"web login: {str(exc)[:120]}"}
        jar = dict(p.strip().split("=", 1) for p in got["cookie"].split(";") if "=" in p)
        cookie = "; ".join(f"{k}={jar[k]}" for k in ("datr", "ig_did", "sessionid", "ds_user_id", "rur") if jar.get(k))
        return {"status": "banked", "handle": username, "cookie": cookie, "via": "browser", "detail": "browser cookie"}
