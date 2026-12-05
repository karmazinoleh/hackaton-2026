"""Скрипти поведінки жильців — джерело «сирої» поведінки для майнера звичок.

Детермінований jitter (hash дати, ±5 хв) робить патерни повторюваними,
але живими. Сценарій stay_home (для демо арбітра) вимикає подію 'leave'.

R13 (#28): сценарний календар — plan_window() детерміновано розставляє
варіанти днів на період генерації історії (late_home / guest / forgot /
vacation), щоб арбітр мав розбіжності контексту, а звіти — різноманітні
події. Ранкова рутина (кава/світло/душ) зберігається в усіх варіантах,
тому майнер звичок стабільно знаходить streak ≥3.
"""
import hashlib
from datetime import date, datetime, timedelta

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

# R13: додаткові події «гостя на вихідних» — нашаровуються поверх WEEKEND.
GUEST_EXTRA = [
    (11 * 60 + 30, "guest_motion", "motion_hall"),
    (14 * 60 + 0, "guest_coffee", "coffee_kitchen"),
    (14 * 60 + 10, "guest_coffee_off", "coffee_kitchen"),
    (15 * 60 + 30, "guest_shower", 30),
    (17 * 60 + 0, "guest_tv", "plug_tv"),
    (20 * 60 + 30, "guest_motion", "motion_living"),
]

# Події «забув»-дня: техніка працює цілий день (видна дельта kWh у звітах).
FORGOT_EXTRA = [
    (10 * 60 + 5, "forgot_plug_on", "plug_tv"),
    (10 * 60 + 6, "forgot_light_on", "light_living"),
]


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
        # R13: детермінований план сценаріїв генерації історії {date: kind}
        self.scenario_plan: dict[str, str] = {}

    def stay_home(self, date_str: str) -> None:
        self.stay_home_dates.add(date_str)

    def come_home_at(self, date_str: str, at_min: int) -> None:
        self.come_home[date_str] = at_min

    # ---------- план сценаріїв (детермінований, R13) ----------
    def plan_window(self, start: date, days: int) -> dict[str, str]:
        """Розставити варіанти днів на вікно генерації історії.

        Детерміновано (та сама модель вікна -> той самий план):
          late_home — «затримався вдома в будень» (leave скасовано, presence
                      залишається home -> розбіжність ContextGuard -> арбітр);
          forgot    — «забув» девайси: plug_tv/світло живуть цілий день;
          guest     — гостьові події на суботу;
          vacation  — вихідний розклад у будень (лише для вікон ≥21 дня).
        Ранкова рутина не змінюється в жодному варіанті — майнер звичок
        стабільно бачить ≥3 підряд будні з одним ранковим патерном.
        """
        dates = [start + timedelta(days=i) for i in range(days)]
        weekdays = [d for d in dates if d.weekday() < 5]
        plan: dict[str, str] = {}

        # «затримався вдома» — 2-й будень вікна, далі кожні ~7 буднів
        if len(weekdays) >= 2:
            late = weekdays[1::7]
        else:
            late = weekdays[:1]
        for d in late:
            plan[d.isoformat()] = "late_home"

        # «забув» — 3-й будень, далі кожні ~10 буднів (не перетинаючись)
        for d in weekdays[2::10]:
            if d.isoformat() not in plan:
                plan[d.isoformat()] = "forgot"

        # гість — щосуботи вікна
        for d in dates:
            if d.weekday() == 5 and d.isoformat() not in plan:
                plan[d.isoformat()] = "guest"

        # рання відпустка — 2 підряд будні в середині довгого вікна
        if days >= 21 and len(weekdays) > 11:
            for d in weekdays[9:11]:
                plan[d.isoformat()] = "vacation"

        self.scenario_plan = plan
        return plan

    def leave_early_on(self, date_str: str, at_min: int) -> None:
        """Вийти з дому в нестандартний час (напр. 17:50 замість звичного вечора
        вдома) -> presence=away -> пре-чек dynamic-правила побачить відхилення."""
        self.leave_early[date_str] = at_min

    def _jitter(self, date_str: str, name: str) -> int:
        h = int(hashlib.md5(f"{date_str}:{name}".encode()).hexdigest(), 16)
        return (h % 11) - 5

    def step(self, now: datetime, eng) -> None:
        date_str = now.date().isoformat()
        scen = self.scenario_plan.get(date_str)
        # vacation: вихідний розклад у будень (ранкова відпустка)
        sched = (WEEKEND if now.weekday() >= 5 else WEEKDAY) if scen != "vacation" else WEEKEND
        minute = now.hour * 60 + now.minute
        for t, name, arg in sched:
            ev_min = t + self._jitter(date_str, name)
            key = (date_str, name)
            if key in self._applied:
                continue
            if minute != ev_min:
                continue
            # демо-сценарій: сьогодні лишилисься вдома -> подію відходу пропускаємо
            if name == "leave" and (date_str in self.stay_home_dates
                                    or scen == "late_home"):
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

        # R13: додаткові події сценаріїв (гість / «забув»), поверх основного
        # розкладу — prefixed-ключі не конфліктують зі звичайними подіями
        if scen == "guest":
            self._run_extras(GUEST_EXTRA, date_str, minute, now, eng)
        elif scen == "forgot":
            self._run_extras(FORGOT_EXTRA, date_str, minute, now, eng)

    def _run_extras(self, extras: list, date_str: str, minute: int, now, eng) -> None:
        for t, name, arg in extras:
            ev_min = t + self._jitter(date_str, name)
            key = (date_str, name)
            if key in self._applied or minute != ev_min:
                continue
            self._applied.add(key)
            self._run(name, arg, now, eng)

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
        elif name == "guest_motion":
            eng.sim_motion(arg, now)
        elif name == "guest_coffee":
            eng.do_action(arg, "brew", {}, now, source="sim")
        elif name == "guest_coffee_off":
            eng.do_action(arg, "turn_off", {}, now, source="sim")
        elif name == "guest_shower":
            eng.sim_water_draw(float(arg), now)
        elif name == "guest_tv":
            eng.do_action(arg, "turn_on", {}, now, source="sim")
        elif name == "forgot_plug_on":
            eng.do_action(arg, "turn_on", {}, now, source="sim")
        elif name == "forgot_light_on":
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
            # «забув»-день: plug_tv/світло вітальні живуть цілу ніч (R13)
            forgot = now.weekday() in FORGOTTEN_PLUG_DAYS or \
                self.scenario_plan.get(now.date().isoformat()) == "forgot"
            for d in ("light_living", "light_bathroom", "light_kitchen"):
                if forgot and d == "light_living":
                    continue
                eng.do_action(d, "turn_off", {}, now, source="sim")
            if not forgot and "plug_tv" in eng.devices:
                eng.do_action("plug_tv", "turn_off", {}, now, source="sim")
