"""Скрипти поведінки жильців — джерело «сирої» поведінки для майнера звичок.

Детермінований jitter (hash дати, ±5 хв) робить патерни повторюваними,
але живими. Сценарій stay_home (для демо арбітра) вимикає подію 'leave'.
"""
import hashlib
from datetime import datetime

WEEKDAY = [
    (6 * 60 + 50, "motion", "motion_hall"),
    (7 * 60 + 5, "light_on", "light_bathroom"),
    (7 * 60 + 10, "coffee", "coffee_kitchen"),
    (7 * 60 + 15, "boiler_boost", "boiler_bath"),
    (7 * 60 + 20, "shower", 40),
    (7 * 60 + 35, "light_off", "light_bathroom"),
    (7 * 60 + 40, "coffee_off", "coffee_kitchen"),
    (8 * 60 + 30, "leave", None),
    (18 * 60 + 30, "return", "motion_hall"),
    (18 * 60 + 35, "light_on", "light_living"),
    (19 * 60 + 0, "plug_on", "plug_tv"),
    (20 * 60 + 15, "motion", "motion_living"),
    (22 * 60 + 30, "night", None),
]
WEEKEND = [
    (8 * 60 + 40, "motion", "motion_hall"),
    (8 * 60 + 50, "light_on", "light_living"),
    (9 * 60 + 0, "coffee", "coffee_kitchen"),
    (9 * 60 + 10, "boiler_boost", "boiler_bath"),
    (9 * 60 + 15, "shower", 35),
    (9 * 60 + 45, "coffee_off", "coffee_kitchen"),
    (10 * 60 + 30, "washer", "washer_bath"),
    (13 * 60 + 0, "light_off", "light_living"),
    (17 * 60 + 30, "motion", "motion_hall"),
    (18 * 60 + 0, "light_on", "light_living"),
    (19 * 60 + 30, "plug_on", "plug_tv"),
    (23 * 60 + 0, "night", None),
]

FORGOTTEN_PLUG_DAYS = {4}  # п'ятниця: plug_tv «забули» до 02:00


class Occupants:
    """Крок симулятора. Двигун викликає step(now, engine) щу віртуальну хвилину."""

    def __init__(self) -> None:
        self._applied: set[tuple[str, str]] = set()
        self.stay_home_dates: set[str] = set()   # демо-сценарій арбітра
        self.leave_early: dict[str, int] = {}    # демо-сценарій пре-чеку {date: хвилина}
        # демо LLM-арбітражу: мешканець ПОВЕРТАЄТЬСЯ в нестандартний час
        # (напр. 09:57) -> контекст ламається МІЖ пре-чеком (T−5) і спрацюванням
        # -> динамічне правило йде напряму до AI-арбітра о T
        self.come_home: dict[str, int] = {}

    def stay_home(self, date_str: str) -> None:
        self.stay_home_dates.add(date_str)

    def come_home_at(self, date_str: str, at_min: int) -> None:
        self.come_home[date_str] = at_min

    def leave_early_on(self, date_str: str, at_min: int) -> None:
        """Вийти з дому в нестандартний час (напр. 17:50 замість звичного вечора
        вдома) -> presence=away -> пре-чек dynamic-правила побачить відхилення."""
        self.leave_early[date_str] = at_min

    def _jitter(self, date_str: str, name: str) -> int:
        h = int(hashlib.md5(f"{date_str}:{name}".encode()).hexdigest(), 16)
        return (h % 11) - 5

    def step(self, now: datetime, eng) -> None:
        date_str = now.date().isoformat()
        sched = WEEKEND if now.weekday() >= 5 else WEEKDAY
        minute = now.hour * 60 + now.minute
        for t, name, arg in sched:
            ev_min = t + self._jitter(date_str, name)
            key = (date_str, name)
            if key in self._applied:
                continue
            if minute != ev_min:
                continue
            # демо-сценарій: сьогодні лишилисься вдома -> подію відходу пропускаємо
            if name == "leave" and date_str in self.stay_home_dates:
                self._applied.add(key)
                continue
            self._applied.add(key)
            self._run(name, arg, now, eng)

        # демо-сценарій пре-чеку: нестандартний вихід з дому (будні/вихідні),
        # незалежний від основного розкладу — окремий ключ, щоб не конфліктувати
        # з ранковим 'leave'
        le = self.leave_early.get(date_str)
        if le is not None:
            key = (date_str, "leave_early")
            if minute == le and key not in self._applied:
                self._applied.add(key)
                self._run("leave", None, now, eng)
        # демо LLM-арбітражу: повернення додому між пре-чеком і спрацюванням
        ch = self.come_home.get(date_str)
        if ch is not None:
            key = (date_str, "come_home")
            if minute == ch and key not in self._applied:
                self._applied.add(key)
                eng.sim_presence("home", now)

    def _run(self, name: str, arg, now, eng) -> None:
        if name == "motion":
            eng.sim_motion(arg, now)
        elif name == "light_on":
            eng.do_action(arg, "turn_on", {}, now, source="sim")
        elif name == "light_off":
            eng.do_action(arg, "turn_off", {}, now, source="sim")
        elif name == "coffee":
            eng.do_action(arg, "brew", {}, now, source="sim")
        elif name == "coffee_off":
            eng.do_action(arg, "turn_off", {}, now, source="sim")
        elif name == "boiler_boost":
            if eng.devices["boiler_bath"].state["temp_c"] < 50:
                eng.do_action("boiler_bath", "set_mode", {"mode": "boost"}, now, source="sim")
        elif name == "plug_on":
            eng.do_action(arg, "turn_on", {}, now, source="sim")
        elif name == "shower":
            eng.sim_water_draw(float(arg), now)
        elif name == "washer":
            # E5 гвард-дедуп: якщо оптимізатор уже виправ сьогодні — не дублюємо
            w = eng.devices["washer_bath"]
            if w.state.get("last_wash_date") == now.date().isoformat():
                return
            eng.do_action(arg, "start_wash", {"program_minutes": 90}, now, source="sim")
        elif name == "return":
            eng.sim_presence("home", now)
            eng.sim_motion(arg, now)
        elif name == "leave":
            eng.sim_presence("away", now)
            for d in ("light_bathroom", "light_living", "light_kitchen"):
                if d in eng.devices and eng.devices[d].state["power"] == "on":
                    eng.do_action(d, "turn_off", {}, now, source="sim")
        elif name == "night":
            for d in ("light_living", "light_bathroom", "light_kitchen"):
                eng.do_action(d, "turn_off", {}, now, source="sim")
            forgotten = now.weekday() in FORGOTTEN_PLUG_DAYS
            if not forgotten and "plug_tv" in eng.devices:
                eng.do_action("plug_tv", "turn_off", {}, now, source="sim")
