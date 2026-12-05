"""Seed демо-дому. Викликається автоматично, якщо БД порожня (main.py lifespan).

Три користувачі з різними правами = демо RBAC:
  Олег (owner) — все;  Аліса (member) — без фінансів і дверей;  Марк (guest) — лише спальня.
"""
from datetime import datetime, timedelta

from .models import (Base, CalendarEvent, Device, FridgeInventory, FoodItem, Home,
                     Permission, ProviderPlan, Room, Rule, Tariff, User)


# ---------- Економіка (E1): демо-плани постачання ----------
# Поточний план = дзеркало seed-тарифів (ніч 0.45 / день 0.85), щоб «факт по
# поточному плану» ± збігався з weekly_report. Див. FEATURES E1.
PROVIDER_PLANS = [
    {"name": "G12w день/ніч", "provider": "Tauron", "monthly_fee_pln": 12.0,
     "is_current": True,
     "slots": [
         {"starts_min": 1320, "ends_min": 1440, "price_pln_kwh": 0.45},  # ніч 22:00–06:00
         {"starts_min": 0, "ends_min": 360, "price_pln_kwh": 0.45},
         {"starts_min": 360, "ends_min": 1320, "price_pln_kwh": 0.85},   # день
     ]},
    {"name": "G11 однотарифний", "provider": "Tauron", "monthly_fee_pln": 10.0,
     "slots": [{"starts_min": 0, "ends_min": 1440, "price_pln_kwh": 0.78}]},
    {"name": "G12d 3-зонний", "provider": "PGE", "monthly_fee_pln": 15.0,
     "slots": [
         {"starts_min": 1320, "ends_min": 1440, "price_pln_kwh": 0.35},  # ніч
         {"starts_min": 0, "ends_min": 360, "price_pln_kwh": 0.35},
         {"starts_min": 360, "ends_min": 600, "price_pln_kwh": 0.70},    # плече (ранок)
         {"starts_min": 600, "ends_min": 1080, "price_pln_kwh": 0.95},   # пік
         {"starts_min": 1080, "ends_min": 1320, "price_pln_kwh": 0.70},  # плече (вечір)
     ]},
]


def seed_economy(db) -> None:
    """Ідемпотентно: 3 демо-плани постачання. Викликається з lifespan навіть на
    існуючій БД (на відміну від seed_all)."""
    from .economy.core import check_slots_cover
    if db.query(ProviderPlan).first() is not None:
        return
    for p in PROVIDER_PLANS:
        gaps = check_slots_cover(p["slots"])
        if gaps:
            raise RuntimeError(f"Слоти плану «{p['name']}» некоректні: {gaps}")
        db.add(ProviderPlan(name=p["name"], provider=p["provider"],
                            monthly_fee_pln=p["monthly_fee_pln"],
                            slots=p["slots"],
                            is_current=p.get("is_current", False)))
    db.commit()


def seed_food(db) -> None:
    """Ідемпотентно: каталог продуктів для QR-сканера холодильника.
    Викликається з lifespan навіть на існуючій БД (сирець — app/fridge.py)."""
    from .fridge import seed_food as _seed_food
    _seed_food(db)


def seed_all(db) -> None:
    home = db.query(Home).first()
    if not home:
        db.add(Home(name="Дім"))
    db.flush()

    # ---------- користувачі ----------
    if not db.query(User).first():
        oleg = User(id=1, name="oleg", display_name="Олег", role="owner")
        alisa = User(id=2, name="alisa", display_name="Аліса", role="member")
        mark = User(id=3, name="mark", display_name="Марк (гість)", role="guest")
        db.add_all([oleg, alisa, mark])
        db.flush()
        db.add(Permission(user_id=oleg.id, resource="*", actions=["*"]))
        for res, acts in [
            ("room:5", ["*"]),                                  # спальня Аліси
            ("device:boiler_bath", ["control", "read"]),
            ("device:coffee_kitchen", ["control", "read"]),
            ("device:light_living", ["control", "read"]),
            ("device:fridge_kitchen", ["control", "read"]),     # холодильник (A6)
            ("module:rules", ["read", "create_rule"]),
        ]:
            db.add(Permission(user_id=alisa.id, resource=res, actions=acts))
        db.add(Permission(user_id=mark.id, resource="room:5",
                          actions=["read", "control"]))
        # Аліса/Марк НЕ мають module:finance, дверей, hall/living решти — default deny

    # ---------- кімнати ----------
    rooms = {"hall": "Hallway", "kitchen": "Kitchen", "bath": "Bathroom",
             "living": "Living Room", "bed": "Bedroom"}
    ids = {}
    for key, name in rooms.items():
        row = db.query(Room).filter(Room.name == name).first()
        if not row:
            row = Room(name=name)
            db.add(row)
            db.flush()
        ids[key] = row.id

    # ---------- девайси ----------
    def add_device(dev_id: str, room_key: str, dtype: str, name: str,
                   config: dict | None = None):
        if db.query(Device).get(dev_id):
            return
        from .devices import REGISTRY
        cfg = config or {}
        defaults = (REGISTRY[dtype].manifest.get("defaults", {}) or {}).get("config", {})
        cfg = {**defaults, **cfg}
        inst = REGISTRY[dtype](dev_id, name, ids[room_key], cfg, None)
        db.add(Device(id=dev_id, room_id=ids[room_key], type=dtype, name=name,
                      config=cfg, state=inst.initial_state()))

    add_device("motion_hall", "hall", "motion_sensor", "Датчик руху (хол)")
    add_device("presence_hall", "hall", "presence_sensor", "Присутність")
    add_device("smart_lock_door", "hall", "smart_lock", "Вхідні двері")
    add_device("energy_meter_main", "hall", "energy_meter", "Лічильник електроенергії")
    add_device("water_meter_main", "hall", "water_meter", "Лічильник води")
    add_device("battery_home", "hall", "battery", "Домашня батарея (5 кВт·год)")
    add_device("light_kitchen", "kitchen", "light", "Світло (кухня)")
    add_device("coffee_kitchen", "kitchen", "coffee", "Кавоварка")
    add_device("plug_kettle", "kitchen", "smart_plug", "Розетка (чайник)",
               {"load_w": 1200})
    add_device("boiler_bath", "bath", "boiler", "Бойлер")
    add_device("light_bathroom", "bath", "light", "Світло (ванна)")
    add_device("washer_bath", "bath", "washer", "Пральна машина")
    add_device("temp_bath", "bath", "temp_sensor", "Температура (ванна)")
    add_device("window_bath", "bath", "window_sensor", "Вікно (ванна)")
    add_device("light_living", "living", "light", "Світло (вітальня)")
    add_device("plug_tv", "living", "smart_plug", "Розетка (ТВ)", {"load_w": 90})
    add_device("heater_living", "living", "heater", "Обігрівач (вітальня)")
    add_device("motion_living", "living", "motion_sensor", "Датчик руху (вітальня)")
    add_device("temp_living", "living", "temp_sensor", "Температура (вітальня)")
    add_device("window_living", "living", "window_sensor", "Вікно (вітальня)")
    add_device("light_bedroom", "bed", "light", "Світло (спальня)")
    add_device("temp_bedroom", "bed", "temp_sensor", "Температура (спальня)")
    add_device("window_bedroom", "bed", "window_sensor", "Вікно (спальня)")

    # ---------- A3: нові типи (демо розширюваності плагін-архітектури) ----------
    add_device("thermostat_bed", "bed", "thermostat", "Термостат (спальня)")
    add_device("ac_living", "living", "ac", "Кондиціонер (вітальня)")
    add_device("floor_bath", "bath", "floor_heating", "Тепла підлога (ванна)")
    add_device("kettle_kitchen", "kitchen", "kettle", "Чайник")
    add_device("tv_living", "living", "tv", "Телевізор")
    add_device("vacuum_living", "living", "robot_vacuum", "Робот-пилосос")
    add_device("humidifier_bed", "bed", "humidifier", "Зволожувач (спальня)")
    add_device("dishwasher_kitchen", "kitchen", "dishwasher", "Посудомийка")
    add_device("curtain_living", "living", "curtain", "Штори (вітальня)")
    add_device("garage_hall", "hall", "garage_door", "Гаражні двері")
    add_device("humidity_bed", "bed", "humidity_sensor", "Вологість (спальня)")
    add_device("co2_bed", "bed", "air_quality_sensor", "CO₂ (спальня)")

    # ---------- A6: розумний холодильник ----------
    add_device("fridge_kitchen", "kitchen", "smart_fridge", "Розумний холодильник")

    # стартовий інвентар: частина вже «полежала» — для демо термінів/AI-кухаря
    if db.query(FridgeInventory).count() == 0:
        seed_food(db)   # каталог потрібен одразу (терміни рахуються від сіду)
        now = datetime.now()
        # (код, днів тому поклали, qty)
        for code, age_days, qty in [
            ("smarthome:food:eggs", 1, 6), ("smarthome:food:milk", 1, 2),
            ("smarthome:food:cheese", 3, 1), ("smarthome:food:yogurt", 2, 3),
            ("smarthome:food:berries", 2, 1),          # термін мине за ~1 день!
            ("smarthome:food:chicken", 0, 2),          # м'ясо: 3 доби
            ("smarthome:food:tomato", 1, 4), ("smarthome:food:bread", 1, 1),
            ("smarthome:food:pasta", 1, 1), ("smarthome:food:oatmeal", 10, 1),
        ]:
            food = db.query(FoodItem).get(code)
            if not food:
                continue
            added = now - timedelta(days=age_days)
            db.add(FridgeInventory(device_id="fridge_kitchen", food_code=code,
                                   qty=qty, added_at=added, status="active",
                                   expires_at=added + timedelta(days=food.shelf_life_days)))

    # ---------- тарифи ----------
    if not db.query(Tariff).first():
        db.add_all([
            Tariff(kind="kwh", starts_min=0, ends_min=360, price=0.45),     # ніч
            Tariff(kind="kwh", starts_min=360, ends_min=1320, price=0.85),  # день
            Tariff(kind="kwh", starts_min=1320, ends_min=1440, price=0.45),
            Tariff(kind="liters", starts_min=0, ends_min=1440, price=0.012),
        ])

    # ---------- стартові правила ----------
    if not db.query(Rule).filter(Rule.id == "rule_boiler_safety").first():
        db.add(Rule(
            id="rule_boiler_safety", name="Жорстка межа бойлера (безпека)",
            type="mandatory", origin="user", created_by=1,
            trigger={"kind": "telemetry", "device": "boiler_bath",
                     "field": "temp_c", "op": "gt", "value": 85},
            actions=[{"device": "boiler_bath", "action": "set_mode",
                      "params": {"mode": "off"}}],
            priority=100, explanation="Mandatory: спрацьовує завжди, без ШІ."))
    if not db.query(Rule).filter(Rule.id == "rule_window_heat").first():
        db.add(Rule(
            id="rule_window_heat", name="Відкрите вікно -> обігрівач вимкнено",
            type="mandatory", origin="user", created_by=1,
            trigger={"kind": "telemetry", "device": "window_living",
                     "field": "open", "op": "eq", "value": True},
            actions=[{"device": "heater_living", "action": "set_mode",
                      "params": {"mode": "off"}}],
            priority=60, explanation="Mandatory: економія енергії."))
    if not db.query(Rule).filter(Rule.id == "rule_eco_leave").first():
        db.add(Rule(
            id="rule_eco_leave", name="Економія вдень (робочий день)",
            type="dynamic", origin="user", created_by=1,
            trigger={"kind": "time", "cron": "0 10 * * 1-5"},
            conditions=[],
            actions=[
                {"device": "boiler_bath", "action": "set_mode", "params": {"mode": "off"}},
                {"device": "plug_tv", "action": "turn_off", "params": {}},
                {"device": "heater_living", "action": "set_mode", "params": {"mode": "off"}},
            ],
            context_guard={"expect": [{"device": "presence_hall", "field": "presence",
                                       "op": "eq", "value": "away"}]},
            on_mismatch="arbitrate", priority=10,
            explanation="Dynamic: якщо вдома хтось залишився — вирішує AI-арбітр."))
    if not db.query(Rule).filter(Rule.id == "rule_light_evening").first():
        db.add(Rule(
            id="rule_light_evening", name="Вечірнє світло у вітальні (19:00)",
            type="dynamic", origin="user", created_by=1,
            trigger={"kind": "time", "cron": "0 19 * * *"},
            conditions=[],
            actions=[{"device": "light_living", "action": "turn_on", "params": {}}],
            context_guard={
                "expect": [{"device": "presence_hall", "field": "presence",
                            "op": "eq", "value": "home"}],
                "source": "manual", "samples": 0,
                "pre_check_min": 5, "on_no_answer": "execute"},
            on_mismatch="arbitrate", priority=10,
            explanation="Dynamic: за 5 хв до 19:00 звіряє присутність; якщо вдома "
                        "ніхто — питає, чи виконувати сьогодні (пре-чек)."))

    # ---------- демо-події календаря (завжди «сьогодні/завтра», щоб демо було живе) ----------
    now = datetime.now()
    if not db.query(CalendarEvent).filter(CalendarEvent.title.like("Пиво%")).first():
        beer = now.replace(hour=19, minute=0, second=0, microsecond=0)
        if beer < now:
            beer += timedelta(days=1)
        db.add(CalendarEvent(title="Пиво з друзями в місті", starts_at=beer,
                             ends_at=beer + timedelta(hours=2), source="mock"))
        db.add(CalendarEvent(title="Робоча нарада онлайн (вдома)",
                             starts_at=beer.replace(hour=9, minute=0) + timedelta(days=1),
                             ends_at=beer.replace(hour=10, minute=0) + timedelta(days=1),
                             source="mock"))
    db.commit()
