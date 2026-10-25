"""emu.igv2_ru — Russian-language IG app signup (learned live 2026-10-25 on ig2 via a US proxy).

Why: with the system language ru-RU the same signup reached the *restored* screen
("Вы снова можете использовать Instagram") and the feed instead of the phone wall.

    welcome -> (phone screen) "эл. адресом" -> email -> 6-digit code -> password
    -> birthday spinner (DPAD) -> name -> username -> terms -> human wall -> image captcha
    -> restored -> onboarding (skip everything) -> feed -> logout
    -> Via browser login (+ emailed code) -> cookie from Via's jar.

Reuses ArabicCreator's adb/uiautomator/OCR plumbing; only strings + flow differ.
"""
from __future__ import annotations

import time
from typing import Callable, Dict, Optional

from emu import via_login
from emu.igv2_ar import ArabicCreator, ArError, ArPreblock, IG_PKG

M_WELCOME = ("Начать", "Создать новый аккаунт", "Зарегистрироваться с эл. адресом")
M_EMAIL = "Укажите ваш электронный адрес"
M_CODE = "Поле для ввода кода"
M_PASSWORD = "Создайте пароль"
M_BIRTHDAY = "Укажите дату рождения"
M_NAME = "Полное имя"
M_USERNAME = "Создайте имя пользователя"
M_TERMS = "Примите Условия"
M_WALL = "подтвердите, что вы — человек"
M_CAPTCHA_FIELD = "Введите код на изображении"
M_RESTORED = ("Вы снова можете использовать Instagram", "больше не приостановлен")
M_APPEAL = ("запрос на обжалование", "отправили запрос на пересмотр", "Мы проверяем", "на рассмотрении")   # seen live 2026-10-25
M_PHONE = ("Введите свой номер мобильного телефона", "необходимо подтвердить этот номер",
           "Подтвердите номер", "Введите код из SMS")           # wall seen live 2026-10-25 after the captcha
M_RATE = ("Повторите попытку позже", "Повторите попытку позднее", "ограничиваем", "ограничиваем частоту",
          "Попробуйте позже")
M_HOME = ("Главная лента Instagram",)
RATE_FRAGMENTS = ("Повторите попытку позже", "ограничива", "Попробуйте позже")   # NOT the bare "Повторите попытку": the language-pack error uses it


class RussianCreator(ArabicCreator):
    LANG = "ru"

    # ---------------- device prep ----------------
    def ensure_arabic(self, reboot: bool = True) -> bool:        # name kept for run() parity
        loc = self.sh("shell", "getprop", "persist.sys.locale").strip()
        self.log(f"locale: {loc or '(unset)'}")
        return loc.startswith("ru")

    def hard_reset(self) -> bool:
        """Plain ``pm clear``: IG downloads the Russian pack on first launch (needs the route up).

        Restoring a stashed pack (the Arabic trick) landed on a restart loop in testing; a clean
        clear + download worked (learned live 2026-10-25)."""
        self.sh("shell", "am", "force-stop", IG_PKG)
        self.sh("shell", "pm", "clear", IG_PKG)
        time.sleep(1.5)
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
                raise ArPreblock(low[:80])
            time.sleep(poll)
        return ""

    def _next(self, markers, timeout: float = 25.0, label: str = "Далее") -> bool:
        end = time.time() + timeout
        while time.time() < end:
            self.tap_label(label, tries=1, wait=0.5)
            if self._wait_any(markers, 5.0):
                return True
        return False

    # ---------------- signup steps ----------------
    def open_email_signup(self) -> None:
        end = time.time() + 110                           # cold start after pm clear is 40-80 s over a proxy
        while time.time() < end:
            low = self._txt()
            if M_EMAIL in low:
                return
            if IG_PKG not in self._focus():              # first launch only downloads the pack, then drops to the launcher
                self.log("IG left the foreground (pack download done?) — relaunching")
                self.sh("shell", "am", "start", "-n", f"{IG_PKG}/.activity.MainTabActivity")
                time.sleep(4.0)
                continue
            if "не удается установить" in low:
                self.log("language pack not ready — retrying")
                if not self.tap_label("Повторить", tries=1, wait=4.0):
                    self.tap_label("Повторите", tries=1, wait=4.0)
                time.sleep(6.0)
                continue
            if "эл. адресом" in low:
                self.tap_label("Зарегистрироваться с эл. адресом", tries=1, wait=1.0)
            elif "Начать" in low:
                self.tap_label("Начать", tries=1, wait=1.5)
            elif "Создать новый аккаунт" in low:
                self.tap_label("Создать новый аккаунт", tries=1, wait=1.5)
            else:
                time.sleep(0.8)
        self.log(f"welcome screens: {self._txt()[:160]!r}")
        self.snap("no_email_screen")
        raise ArError("email screen not reached")

    def submit_email(self, email: str) -> None:
        self.fill_first_edit(email)
        if not self._next([M_CODE, "Введите код подтверждения"], 25):
            raise ArError("email screen: next did not advance")

    def submit_code(self, code: str) -> None:
        self.fill_first_edit(code, clear=0)          # the screen advances by itself on 6 digits
        if not self._wait_any([M_PASSWORD], 12):
            self._next([M_PASSWORD], 20)

    def set_password(self, password: str) -> None:
        self.fill_first_edit(password, clear=20)
        self._next([M_BIRTHDAY], 25)

    def _age(self) -> Optional[int]:
        import re
        m = re.search(r"Дата рождения \((\d+)", self._txt())
        return int(m.group(1)) if m else None

    def set_birthday(self, year: int = 1995) -> None:
        """Spinner dialog: type the year into its numberpicker EditText (DPAD/swipes drop most
        events; typing is exact — verified live 2026-10-25), Enter, УСТАНОВИТЬ.
        Success is read from the FIELD's age label (day/month stay today's => age = now - year)."""
        want = time.localtime().tm_year - year
        for attempt in range(3):
            if self._age() == want:
                return
            self.tap_label("Дата рождения", tries=2, wait=1.0)
            if not self._wait_any(["Установите дату"], 8):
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
            time.sleep(1.5)
            ok = self.find(self.nodes(), text="УСТАНОВИТЬ", clickable=None)
            if ok:
                self.tap(int(ok["cx"]), int(ok["cy"]), 1.5)
            self.log(f"birthday: typed {year} (round {attempt}, age now {self._age()})")
        if self._age() != want:
            raise ArError(f"birthday year did not land (age {self._age()}, wanted {want})")

    def set_name(self, display: str) -> None:
        self._wait_any([M_NAME], 15)
        self.fill_first_edit(display)
        self._next([M_USERNAME, "Имя пользователя"], 25)

    def set_username(self, username: str) -> None:
        self.fill_first_edit(username, clear=30)
        time.sleep(1.2)                                   # availability check
        self._next([M_TERMS, "Условия"], 25)

    def accept_terms(self) -> None:
        if not self.tap_label("Принимаю", wait=3):
            raise ArError("terms accept button not found")

    def pass_wall(self) -> None:
        """Spinner (~10-30 s) -> 'Продолжить' on the human wall -> captcha screen (or an outcome)."""
        end = time.time() + 70
        while time.time() < end:
            low = self._txt()
            if M_CAPTCHA_FIELD in low or any(m in low for m in M_RESTORED):
                return
            if M_WALL in low or ("Продолжить" in low and "человек" in low):
                self.tap_label("Продолжить", tries=1, wait=1.5)
                continue
            if any(f in low for f in RATE_FRAGMENTS) and len(low) < 400:
                raise ArPreblock(low[:80])
            time.sleep(0.8)

    # ---------------- captcha + outcome ----------------
    def _classified(self, low: str) -> str:
        if any(m in low for m in M_APPEAL):
            # Seen live: the appeal screen flips to "restored" within ~30 s in the APP, yet the web
            # still answers "Аккаунт не найден" for that profile (hidden until reviewed). Treat
            # any appeal as under-review: park it and revisit the browser login later.
            return "appeal"
        if any(m in low for m in M_RESTORED):
            return "passed"
        if any(m in low for m in M_PHONE) and "Пропустить" not in low:
            return "phone"
        if any(f in low for f in RATE_FRAGMENTS) and len(low) < 400:
            return "preblock"
        if any(h in low for h in M_HOME):
            return "passed"
        self.log(f"unclassified screen: {low[:140]!r}")
        self.snap("unclassified")
        return "dead"

    def solve_captcha(self, attempts: int = 8) -> str:
        ocr = self._ocr()
        last = ""
        for i in range(1, attempts + 1):
            low = self._txt()
            if M_CAPTCHA_FIELD not in low:
                return self._classified(low)
            code = self.read_captcha(ocr)
            self.log(f"captcha {i}: read {code or '(none)'}")
            if not code or code == last:
                self.tap_label("запросите новый", wait=3)
                last = ""
                continue
            last = code
            self.fill_first_edit(code, clear=0, min_y=300)
            before = self._band_sig()
            self.tap_label("Далее", tries=2, wait=0.8)
            end = time.time() + 14
            while time.time() < end:
                low = self._txt()
                if M_CAPTCHA_FIELD not in low:
                    return self._classified(low)
                if abs(self._band_sig() - before).mean() > 6:
                    break                                   # image refreshed = rejected
                time.sleep(0.4)
        return "dead"

    # ---------------- onboarding + logout ----------------
    SKIPS = ("Пропустить", "Нет, пропустить", "Не сейчас", "Позже", "Не разрешать")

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
                self.tap_label("ЗАПРЕТИТЬ", tries=2, wait=1.0)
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
            if any(h in low for h in M_HOME) and "Дом" in low:
                return "ok"
            if any(m in low for m in M_APPEAL) and not any(m in low for m in M_RESTORED):
                return "appeal"
            same = same + 1 if low[:120] == last else 0
            last = low[:120]
            if same >= 6:                                    # wedged on one screen: poke the back button
                self.sh("shell", "input", "keyevent", "4")
                same = 0
            if "Страница сейчас недоступна" in low:
                self.tap_label("Обновить", tries=1, wait=2.5)
                continue
            for lab in self.SKIPS:                           # prefer an explicit skip
                if self.tap_label(lab, tries=1, wait=1.5):
                    break
            else:
                if "Готово" in low:
                    self.tap_label("Готово", tries=1, wait=3)
                elif "Далее" in low:
                    self.tap_label("Далее", tries=1, wait=2.5)
                elif "Продолжить" in low:
                    self.tap_label("Продолжить", tries=1, wait=2.5)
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
                self.tap_label("ЗАПРЕТИТЬ", tries=2, wait=1.0)
                continue
            low = self._txt()
            if "пытался(-ась) войти" in low or "Подозрительная попытка входа" in low:
                ok = self.tap_label("В аккаунт пытался(-ась) войти я", tries=2, wait=3.0)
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
        self.tap_label("Профиль", tries=3, wait=2.0)
        if not self.tap_label("Параметры", tries=3, wait=2.5):
            return False
        self._wait_any(["Настройки и действия"], 15)
        end = time.time() + 40
        while time.time() < end:
            ns = self.nodes()
            hit = next((n for n in ns if n["t"] == "Выйти" or n["d"] == "Выйти"), None)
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
            btn = next((n for n in ns if n["t"] == "Выйти"), None)
            if btn:
                self.tap(int(btn["cx"]), int(btn["cy"]), 3)
                return bool(self._wait_any(["Использовать другой профиль", "Создать новый аккаунт"], 20))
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
        code = code_fetcher()
        if not code:
            return {"status": "no_email_code", "handle": "", "cookie": "", "detail": f"no OTP for {email}"}
        self.submit_code(code)
        self.set_password(password)
        self.set_birthday(year)
        self._next([M_NAME], 20)
        self.set_name(display)
        self.set_username(username)
        self.accept_terms()
        self.pass_wall()
        outcome = self.solve_captcha()
        self.log(f"signup outcome: {outcome}")
        if outcome != "passed":
            return {"status": outcome, "handle": "", "cookie": "", "detail": f"post-captcha outcome: {outcome}"}
        ob = self.finish_onboarding()
        self.snap("onboarded")
        if ob != "ok":
            return {"status": ob, "handle": username, "cookie": "", "detail": f"onboarding: {ob}"}
        if not self.logout():
            return {"status": "no_cookie", "handle": username, "cookie": "", "detail": "logout failed"}
        got = via_login.login_and_export(self, username, password, login_code_fetcher=login_code_fetcher,
                                         approve=self.approve_login)
        if not got:
            return {"status": "no_cookie", "handle": username, "cookie": "", "detail": "via login: no sessionid"}
        return {"status": "banked", "handle": username, "cookie": got, "via": "via", "detail": "via cookie"}
