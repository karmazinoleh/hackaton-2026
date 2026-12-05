"""Seed демо-дому. Викликається автоматично, якщо БД порожня (main.py lifespan).

Три користувачі з різними правами = демо RBAC:
  Олег (owner) — все;  Аліса (member) — без фінансів і дверей;  Марк (guest) — лише спальня.
"""
from datetime import datetime, timedelta

from .models import (Base, CalendarEvent, Device, FridgeInventory, FoodItem, Home,
                     Mood, Permission, ProviderPlan, Room, Rule, Tariff, User)


# ---------- Економіка (E1): демо-плани постачання ----------
# Поточний план = дзеркало seed-тарифів (G12d 3-зонний — дефолт за фічєю E2:
# Mode Builder планує нагрів у найдешевших смугах), щоб «факт по поточному
# плану» ± збігався з weekly_report. Див. FEATURES E1/E2.
PROVIDER_PLANS = [
    {"name": "G12w Day/Night", "provider": "Tauron", "monthly_fee_pln": 12.0,
     "slots": [
         {"starts_min": 1320, "ends_min": 1440, "price_pln_kwh": 0.45},  # ніч 22:00–06:00
         {"starts_min": 0, "ends_min": 360, "price_pln_kwh": 0.45},
         {"starts_min": 360, "ends_min": 1320, "price_pln_kwh": 0.85},   # день
     ]},
    {"name": "G11 Single-Rate", "provider": "Tauron", "monthly_fee_pln": 10.0,
     "slots": [{"starts_min": 0, "ends_min": 1440, "price_pln_kwh": 0.78}]},
    {"name": "G12d Three-Zone", "provider": "PGE", "monthly_fee_pln": 15.0,
     "is_current": True,
     "slots": [
         {"starts_min": 1320, "ends_min": 1440, "price_pln_kwh": 0.35},  # ніч
         {"starts_min": 0, "ends_min": 360, "price_pln_kwh": 0.35},
         {"starts_min": 360, "ends_min": 600, "price_pln_kwh": 0.70},    # плече (ранок)
         {"starts_min": 600, "ends_min": 1080, "price_pln_kwh": 0.95},  # пік
         {"starts_min": 1080, "ends_min": 1320, "price_pln_kwh": 0.70},  # плече (вечір)
     ]},
]


def seed_economy(db) -> None:
    """Ідемпотентно: 3 демо-плани постачання. Викликається з lifespan навіть на
    існуючій БД (на відміну від seed_all)."""
    from .economy.core import check_slots_cover
    legacy_plan_names = {
        "G12w день/ніч": "G12w Day/Night",
        "G11 однотарифний": "G11 Single-Rate",
        "G12d 3-зонний": "G12d Three-Zone",
    }
    existing_plans = db.query(ProviderPlan).all()
    if existing_plans:
        changed = False
        for plan in existing_plans:
            if plan.name in legacy_plan_names:
                plan.name = legacy_plan_names[plan.name]
                changed = True
        if changed:
            db.commit()
        return
    for p in PROVIDER_PLANS:
        gaps = check_slots_cover(p["slots"])
        if gaps:
            raise RuntimeError(f"Tariff bands for plan “{p['name']}” are invalid: {gaps}")
        db.add(ProviderPlan(name=p["name"], provider=p["provider"],
                            monthly_fee_pln=p["monthly_fee_pln"],
                            slots=p["slots"],
                            is_current=p.get("is_current", False)))
    db.commit()


def seed_food(db) -> None:
    """Ідемпотентно: каталог продуктів для QR-сканера холодильника.
    Викликається з lifespan навіть на існуючій БД (сирець — app/fridge.py)."""
    from .fridge import localize_food_names, seed_food as _seed_food
    _seed_food(db)
    # легасі-бази (до локалізації A7): імена продуктів приводитись до каталогу
    localize_food_names(db)


def seed_moods(db) -> None:
    """Ідемпотентно: 5 дефолтних настроїв (origin="default") + права Аліси на
    ТВ/колонку вітальні (слоти movie/music у настроях). Викликається з
    lifespan на кожному старті — працює і на існуючій БД, не тільки свіжій."""
    from datetime import datetime as _dt
    from .moods.presets import DEFAULT_MOODS
    defaults = {m["icon"]: m for m in DEFAULT_MOODS}
    existing_defaults = db.query(Mood).filter(Mood.origin == "default").all()
    if not existing_defaults:
        now = _dt.now()
        for m in DEFAULT_MOODS:
            db.add(Mood(name=m["name"], icon=m["icon"], description=m["description"],
                        items=[{"slot": it["slot"], "room_hint": it.get("room_hint", ""),
                                "params": it.get("params", {})} for it in m["items"]],
                        origin="default", created_by=None, is_active=False, created=now))
    else:
        # Legacy pre-localization databases only: sync default moods whose
        # name/description is still Ukrainian to the English presets.
        # User-edited defaults (English text) are NEVER overwritten — owner
        # edits must survive restarts (PUT /moods/{id} allows editing them).
        def _has_cyrillic(mood: Mood) -> bool:
            return any("\u0400" <= ch <= "\u04FF"
                        for ch in (mood.name or "") + (mood.description or ""))
        for mood in existing_defaults:
            if not _has_cyrillic(mood):
                continue
            preset = defaults.get(mood.icon)
            if preset:
                mood.name = preset["name"]
                mood.description = preset["description"]
                mood.items = [{"slot": it["slot"], "room_hint": it.get("room_hint", ""),
                               "params": it.get("params", {})} for it in preset["items"]]
    # Аліса: щоб настрої (фільм/музика у вітальні) реально вмикались і для неї.
    # Гірлянда свідомо НЕ дається — лишається демо «чесного пропуску» слоту.
    alisa = db.query(User).filter(User.name == "alisa").first()
    if alisa:
        for dev_id in ("device:tv_living", "device:speaker_living"):
            exists = (db.query(Permission)
                      .filter(Permission.user_id == alisa.id,
                              Permission.resource == dev_id).first())
            if not exists:
                db.add(Permission(user_id=alisa.id, resource=dev_id,
                                  actions=["control", "read"]))
    db.commit()


LEGACY_ROOM_NAMES = {
    "Хол": "Hallway",
    "Кухня": "Kitchen",
    "Ванна": "Bathroom",
    "Вітальня": "Living Room",
    "Спальня": "Bedroom",
}


def localize_rooms(db) -> None:
    """Rename legacy demo rooms in place so ids (and permissions) survive.

    If an older version already created an English duplicate, devices are moved
    to it and the legacy row is deleted — the demo home keeps exactly 5 rooms.
    """
    for legacy_name, name in LEGACY_ROOM_NAMES.items():
        legacy = db.query(Room).filter(Room.name == legacy_name).first()
        if not legacy:
            continue
        existing = db.query(Room).filter(Room.name == name).first()
        if existing is None or existing.id == legacy.id:
            legacy.name = name
            continue
        for device in db.query(Device).filter(Device.room_id == legacy.id).all():
            device.room_id = existing.id
        old_res, new_res = f"room:{legacy.id}", f"room:{existing.id}"
        for perm in db.query(Permission).filter(Permission.resource == old_res).all():
            duplicate = (db.query(Permission)
                         .filter(Permission.user_id == perm.user_id,
                                 Permission.resource == new_res).first())
            if duplicate:
                db.delete(perm)
            else:
                perm.resource = new_res
        db.delete(legacy)
    db.commit()


def seed_all(db) -> None:
    home = db.query(Home).first()
    if not home:
        db.add(Home(name="Home"))
    elif home.name == "Дім":
        home.name = "Home"
    db.flush()
    localize_rooms(db)

    # ---------- користувачі ----------
    if not db.query(User).first():
        oleg = User(id=1, name="oleg", display_name="Oleg", role="owner")
        alisa = User(id=2, name="alisa", display_name="Alice", role="member")
        mark = User(id=3, name="mark", display_name="Mark (Guest)", role="guest")
        # issue #50: профіль з УСІМА правами, але БЕЗ фіч симуляції —
        # повний вигляд інтерфейсу без демо-керування часом.
        typical = User(id=4, name="typical", display_name="Typical User",
                       role="full")
        db.add_all([oleg, alisa, mark, typical])
        db.flush()
        # набори прав — спільні з API пресетами (E3): одне джерело правди.
        # Права настроїв для Аліси (tv/speaker/module:moods) — усередині
        # пресета "member" (див. security/presets.py), як і холодильник (A6).
        from .security.presets import apply_preset
        apply_preset(db, oleg, "owner")
        apply_preset(db, alisa, "member")
        apply_preset(db, mark, "guest")
        apply_preset(db, typical, "full")
        # Аліса/Марк НЕ мають module:finance, дверей, hall/living решти — default deny
        # Типовий користувач має все, КРІМ module:sim (Time Machine) — default deny

    # ---------- кімнати ----------
    # plan_rect — геометрія на сітці плану 16×12 (клітинки); 0,0 = лівий верх.
    rooms = {
        "hall": ("Hallway", {"x": 0, "y": 0, "w": 16, "h": 3}),
        "kitchen": ("Kitchen", {"x": 0, "y": 3, "w": 4, "h": 4}),
        "bath": ("Bathroom", {"x": 4, "y": 3, "w": 4, "h": 4}),
        "living": ("Living Room", {"x": 8, "y": 3, "w": 8, "h": 9}),
        "bed": ("Bedroom", {"x": 0, "y": 7, "w": 8, "h": 5}),
    }
    ids = {}
    for key, (name, plan_rect) in rooms.items():
        row = db.query(Room).filter(Room.name == name).first()
        if not row:
            row = Room(name=name, plan_rect=plan_rect)
            db.add(row)
            db.flush()
        elif row.plan_rect is None:   # ідемпотентне лікування старої БД
            row.plan_rect = plan_rect
        ids[key] = row.id

    # ---------- девайси ----------
    # plan_pos — позиція девайса У КЛІТИНКАХ СВОЄЇ КІМНАТИ (від її лівого верха).
    PLAN_POS = {
        # хол
        "smart_lock_door": {"x": 1, "y": 1}, "presence_hall": {"x": 3, "y": 1},
        "motion_hall": {"x": 5, "y": 1}, "energy_meter_main": {"x": 7, "y": 1},
        "water_meter_main": {"x": 9, "y": 1}, "battery_home": {"x": 11, "y": 1},
        # кухня
        "light_kitchen": {"x": 1, "y": 1}, "coffee_kitchen": {"x": 2, "y": 1},
        "plug_kettle": {"x": 2, "y": 2}, "fridge_kitchen": {"x": 1, "y": 3},
        # ванна
        "boiler_bath": {"x": 1, "y": 1}, "washer_bath": {"x": 2, "y": 1},
        "light_bathroom": {"x": 1, "y": 2}, "temp_bath": {"x": 2, "y": 2},
        "window_bath": {"x": 3, "y": 2}, "floor_bath": {"x": 4, "y": 2},
        # вітальня
        "light_living": {"x": 2, "y": 2}, "garland_living": {"x": 3, "y": 1},
        "speaker_living": {"x": 5, "y": 1}, "tv_living": {"x": 5, "y": 3},
        "plug_tv": {"x": 6, "y": 3}, "heater_living": {"x": 1, "y": 4},
        "motion_living": {"x": 4, "y": 4}, "temp_living": {"x": 2, "y": 5},
        "window_living": {"x": 6, "y": 5},
        "ac_living": {"x": 1, "y": 1}, "curtain_living": {"x": 3, "y": 3},
        "vacuum_living": {"x": 4, "y": 2},
        # спальня
        "light_bedroom": {"x": 2, "y": 2}, "temp_bedroom": {"x": 3, "y": 2},
        "window_bedroom": {"x": 5, "y": 2}, "thermostat_bed": {"x": 4, "y": 2},
        "humidifier_bed": {"x": 1, "y": 3}, "humidity_bed": {"x": 6, "y": 2},
        "co2_bed": {"x": 6, "y": 3},
        # A3-типи: кухня і хол (розширюваність плагін-архітектури)
        "kettle_kitchen": {"x": 3, "y": 1}, "dishwasher_kitchen": {"x": 3, "y": 2},
        "garage_hall": {"x": 13, "y": 1},
    }

    def add_device(dev_id: str, room_key: str, dtype: str, name: str,
                   config: dict | None = None):
        if db.query(Device).get(dev_id):
            return
        from .devices import REGISTRY
        cfg = config or {}
        defaults = (REGISTRY[dtype].manifest.get("defaults", {}) or {}).get("config", {})
        # розміщення на плані квартири — частина config (мігрує разом з девайсом)
        cfg = {**defaults, "plan_pos": PLAN_POS[dev_id], **cfg}
        inst = REGISTRY[dtype](dev_id, name, ids[room_key], cfg, None)
        db.add(Device(id=dev_id, room_id=ids[room_key], type=dtype, name=name,
                      config=cfg, state=inst.initial_state()))

    add_device("motion_hall", "hall", "motion_sensor", "Motion Sensor (Hallway)")
    add_device("presence_hall", "hall", "presence_sensor", "Presence Sensor")
    add_device("smart_lock_door", "hall", "smart_lock", "Front Door")
    add_device("energy_meter_main", "hall", "energy_meter", "Electricity Meter")
    add_device("water_meter_main", "hall", "water_meter", "Water Meter")
    add_device("battery_home", "hall", "battery", "Home Battery (5 kWh)")
    add_device("light_kitchen", "kitchen", "light", "Kitchen Light")
    add_device("coffee_kitchen", "kitchen", "coffee", "Coffee Machine")
    add_device("plug_kettle", "kitchen", "smart_plug", "Kettle Outlet",
               {"load_w": 1200})
    add_device("boiler_bath", "bath", "boiler", "Boiler")
    add_device("light_bathroom", "bath", "light", "Bathroom Light")
    add_device("washer_bath", "bath", "washer", "Washing Machine")
    add_device("temp_bath", "bath", "temp_sensor", "Bathroom Temperature")
    add_device("window_bath", "bath", "window_sensor", "Bathroom Window")
    add_device("light_living", "living", "light", "Living Room Light")
    add_device("garland_living", "living", "light", "Christmas Lights",
               {"decorative": True, "watts": 8})
    add_device("speaker_living", "living", "speaker", "Living Room Speaker")
    add_device("tv_living", "living", "tv", "Living Room TV")
    add_device("plug_tv", "living", "smart_plug", "TV Outlet", {"load_w": 90})
    add_device("heater_living", "living", "heater", "Living Room Heater")
    add_device("motion_living", "living", "motion_sensor", "Motion Sensor (Living Room)")
    add_device("temp_living", "living", "temp_sensor", "Living Room Temperature")
    add_device("window_living", "living", "window_sensor", "Living Room Window")
    add_device("light_bedroom", "bed", "light", "Bedroom Light")
    add_device("temp_bedroom", "bed", "temp_sensor", "Bedroom Temperature")
    add_device("window_bedroom", "bed", "window_sensor", "Bedroom Window")

    # ---------- A3: нові типи (демо розширюваності плагін-архітектури) ----------
    add_device("thermostat_bed", "bed", "thermostat", "Thermostat (Bedroom)")
    add_device("ac_living", "living", "ac", "Air Conditioner (Living Room)")
    add_device("floor_bath", "bath", "floor_heating", "Underfloor Heating (Bathroom)")
    add_device("kettle_kitchen", "kitchen", "kettle", "Kettle")
    add_device("vacuum_living", "living", "robot_vacuum", "Robot Vacuum")
    add_device("humidifier_bed", "bed", "humidifier", "Humidifier (Bedroom)")
    add_device("dishwasher_kitchen", "kitchen", "dishwasher", "Dishwasher")
    add_device("curtain_living", "living", "curtain", "Curtains (Living Room)")
    add_device("garage_hall", "hall", "garage_door", "Garage Door")
    add_device("humidity_bed", "bed", "humidity_sensor", "Humidity (Bedroom)")
    add_device("co2_bed", "bed", "air_quality_sensor", "CO₂ (Bedroom)")

    # ---------- A6: розумний холодильник ----------
    add_device("fridge_kitchen", "kitchen", "smart_fridge", "Smart Fridge")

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
            Tariff(kind="kwh", starts_min=0, ends_min=360, price=0.35),      # ніч (G12d)
            Tariff(kind="kwh", starts_min=360, ends_min=600, price=0.70),    # плече (ранок)
            Tariff(kind="kwh", starts_min=600, ends_min=1080, price=0.95),   # пік
            Tariff(kind="kwh", starts_min=1080, ends_min=1320, price=0.70),  # плече (вечір)
            Tariff(kind="kwh", starts_min=1320, ends_min=1440, price=0.35),  # ніч
            Tariff(kind="liters", starts_min=0, ends_min=1440, price=0.012),
        ])

    # ---------- стартові правила ----------
    if not db.query(Rule).filter(Rule.id == "rule_boiler_safety").first():
        db.add(Rule(
            id="rule_boiler_safety", name="Boiler Safety Limit",
            type="mandatory", origin="user", created_by=1,
            trigger={"kind": "telemetry", "device": "boiler_bath",
                     "field": "temp_c", "op": "gt", "value": 85},
            actions=[{"device": "boiler_bath", "action": "set_mode",
                      "params": {"mode": "off"}}],
            priority=100, explanation="Mandatory: always executes without AI."))
    if not db.query(Rule).filter(Rule.id == "rule_window_heat").first():
        db.add(Rule(
            id="rule_window_heat", name="Open Window → Heater Off",
            type="mandatory", origin="user", created_by=1,
            trigger={"kind": "telemetry", "device": "window_living",
                     "field": "open", "op": "eq", "value": True},
            actions=[{"device": "heater_living", "action": "set_mode",
                      "params": {"mode": "off"}}],
            priority=60, explanation="Mandatory: saves energy."))
    if not db.query(Rule).filter(Rule.id == "rule_eco_leave").first():
        db.add(Rule(
            id="rule_eco_leave", name="Weekday Daytime Savings",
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
            explanation="Dynamic: if someone is home, the AI arbitrator decides."))
    if not db.query(Rule).filter(Rule.id == "rule_light_evening").first():
        db.add(Rule(
            id="rule_light_evening", name="Living Room Evening Lights (19:00)",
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
            explanation="Dynamic: checks presence 5 minutes before 19:00; if nobody is "
                        "home, asks whether to run today (pre-check)."))

    # ---------- демо-події календаря (завжди «сьогодні/завтра», щоб демо було живе) ----------
    now = datetime.now()
    if not db.query(CalendarEvent).filter(CalendarEvent.title.like("Drinks%")).first():
        beer = now.replace(hour=19, minute=0, second=0, microsecond=0)
        if beer < now:
            beer += timedelta(days=1)
        db.add(CalendarEvent(title="Drinks with friends downtown", starts_at=beer,
                             ends_at=beer + timedelta(hours=2), source="mock"))
        db.add(CalendarEvent(title="Online work meeting (at home)",
                             starts_at=beer.replace(hour=9, minute=0) + timedelta(days=1),
                             ends_at=beer.replace(hour=10, minute=0) + timedelta(days=1),
                             source="mock"))
        # R7: подія-ДІАПАЗОН для місяць-гріду (відпустка наступного тижня) +
        # рекурентна побутова подія (кожна субота) — describe-first демо-сценарій
        vac = (now + timedelta(days=7)).replace(hour=0, minute=0, second=0,
                                                microsecond=0)
        db.add(CalendarEvent(title="Vacation: cabin trip", starts_at=vac,
                             ends_at=vac + timedelta(days=6), source="mock"))
        days_to_sat = (5 - now.weekday()) % 7 or 7
        sat = (now + timedelta(days=days_to_sat)).replace(
            hour=14, minute=0, second=0, microsecond=0)
        db.add(CalendarEvent(title="House cleaning", starts_at=sat,
                             ends_at=sat + timedelta(hours=2), source="mock"))
    db.commit()

    # ---------- calendar-оверайд (демо фічі calendar) ----------
    # Дзеркало того, що створює accept_calendar при прийнятті пропозиції з
    # календаря (api/insights.py): dynamic-правило origin=calendar з
    # validity.date на дату події «Drinks with friends downtown» (о 14:00 —
    # за 5 год до події, як у детерміністичній чернетці calendar/proposals.py).
    # (після commit — session має autoflush=False, pending insert не видно)
    drinks = db.query(CalendarEvent).filter(
        CalendarEvent.title == "Drinks with friends downtown").first()
    if drinks:
        date_str = drinks.starts_at.date().isoformat()
        rule_name = f"Out for the Evening {date_str} (Drinks with friends downtown)"
        rule = db.query(Rule).filter(Rule.id == "rule_calendar_evening").first()
        if not rule:
            db.add(Rule(
                id="rule_calendar_evening", name=rule_name,
                type="dynamic", origin="calendar", created_by=1,
                trigger={"kind": "time", "cron": "0 14 * * *"},
                conditions=[],
                actions=[
                    {"device": "plug_tv", "action": "turn_off", "params": {}},
                    {"device": "light_living", "action": "turn_off", "params": {}},
                    {"device": "heater_living", "action": "set_mode",
                     "params": {"mode": "off"}},
                    {"device": "boiler_bath", "action": "set_mode",
                     "params": {"mode": "off"}},
                ],
                context_guard=None, validity={"date": date_str}, priority=20,
                explanation=("Calendar override: residents are out this evening — "
                             "turn off non-essential devices.")))
        else:
            # Стара БД (переїзд без reset): правило ще не спрацювало, але
            # вказує на минулу дату події -> оновлюємо validity на актуальну.
            from .models import RuleExecution
            fired = db.query(RuleExecution).filter(
                RuleExecution.rule_id == rule.id).first()
            if not fired and (rule.validity or {}).get("date") != date_str:
                rule.validity = {"date": date_str}
                rule.name = rule_name
    db.commit()


def ensure_r12_columns(engine) -> None:
    """R12: додати нові колонки users у СТАРІ демо-БД (create_all не додає
    колонки до існуючих таблиць). Ідемпотентно — дивиться PRAGMA table_info."""
    from sqlalchemy import text
    from .models import User
    wanted = {"login": "VARCHAR(64)", "password_hash": "VARCHAR(256)"}
    with engine.begin() as conn:
        existing = [row[1] for row in conn.execute(text("PRAGMA table_info(users)"))]
        for col, ddl in wanted.items():
            if col not in existing:
                conn.execute(text(f"ALTER TABLE users ADD COLUMN {col} {ddl}"))


def ensure_n3_columns(engine) -> None:
    """N3 (#32): вікно дії та самознищення ключів у СТАРИХ демо-БД.
    Ідемпотентно — той самий патерн PRAGMA + ALTER, що й ensure_r12_columns."""
    from sqlalchemy import text
    from .models import AccessKey
    wanted = {"valid_from": "DATETIME", "valid_until": "DATETIME",
              "expired_at": "DATETIME"}
    with engine.begin() as conn:
        existing = [row[1] for row in
                    conn.execute(text("PRAGMA table_info(access_keys)"))]
        for col, ddl in wanted.items():
            if col not in existing:
                conn.execute(text(f"ALTER TABLE access_keys ADD COLUMN {col} {ddl}"))


def localize_legacy_demo_data(db) -> None:
    """Translate built-in demo records in databases created by older versions.

    Only exact legacy seed strings are changed; user-authored names and text stay
    untouched.
    """
    localize_rooms(db)
    for home in db.query(Home).all():
        if home.name == "Дім":
            home.name = "Home"
    user_names = {"Олег": "Oleg", "Аліса": "Alice", "Марк (гість)": "Mark (Guest)"}
    device_names = {
        "motion_hall": ("Датчик руху (хол)", "Motion Sensor (Hallway)"),
        "presence_hall": ("Присутність", "Presence Sensor"),
        "smart_lock_door": ("Вхідні двері", "Front Door"),
        "energy_meter_main": ("Лічильник електроенергії", "Electricity Meter"),
        "water_meter_main": ("Лічильник води", "Water Meter"),
        "battery_home": ("Домашня батарея (5 кВт·год)", "Home Battery (5 kWh)"),
        "light_kitchen": ("Світло (кухня)", "Kitchen Light"),
        "coffee_kitchen": ("Кавоварка", "Coffee Machine"),
        "plug_kettle": ("Розетка (чайник)", "Kettle Outlet"),
        "boiler_bath": ("Бойлер", "Boiler"),
        "light_bathroom": ("Світло (ванна)", "Bathroom Light"),
        "washer_bath": ("Пральна машина", "Washing Machine"),
        "temp_bath": ("Температура (ванна)", "Bathroom Temperature"),
        "window_bath": ("Вікно (ванна)", "Bathroom Window"),
        "light_living": ("Світло (вітальня)", "Living Room Light"),
        "garland_living": ("Ялинкові гірлянди", "Christmas Lights"),
        "speaker_living": ("Колонка (вітальня)", "Living Room Speaker"),
        "tv_living": ("Телевізор (вітальня)", "Living Room TV"),
        "plug_tv": ("Розетка (ТВ)", "TV Outlet"),
        "heater_living": ("Обігрівач (вітальня)", "Living Room Heater"),
        "motion_living": ("Датчик руху (вітальня)", "Motion Sensor (Living Room)"),
        "temp_living": ("Температура (вітальня)", "Living Room Temperature"),
        "window_living": ("Вікно (вітальня)", "Living Room Window"),
        "light_bedroom": ("Світло (спальня)", "Bedroom Light"),
        "temp_bedroom": ("Температура (спальня)", "Bedroom Temperature"),
        "window_bedroom": ("Вікно (спальня)", "Bedroom Window"),
        "fridge_kitchen": ("Розумний холодильник", "Smart Fridge"),
        # A3-типи (легасі-бази, створені до локалізації): імена -> англійські
        "thermostat_bed": ("Термостат (спальня)", "Thermostat (Bedroom)"),
        "ac_living": ("Кондиціонер (вітальня)", "Air Conditioner (Living Room)"),
        "floor_bath": ("Тепла підлога (ванна)", "Underfloor Heating (Bathroom)"),
        "kettle_kitchen": ("Чайник", "Kettle"),
        "vacuum_living": ("Робот-пилосос", "Robot Vacuum"),
        "humidifier_bed": ("Зволожувач (спальня)", "Humidifier (Bedroom)"),
        "dishwasher_kitchen": ("Посудомийка", "Dishwasher"),
        "curtain_living": ("Штори (вітальня)", "Curtains (Living Room)"),
        "garage_hall": ("Гаражні двері", "Garage Door"),
        "humidity_bed": ("Вологість (спальня)", "Humidity (Bedroom)"),
        "co2_bed": ("CO₂ (спальня)", "CO₂ (Bedroom)"),
    }
    rule_names = {
        "rule_boiler_safety": ("Жорстка межа бойлера (безпека)", "Boiler Safety Limit"),
        "rule_window_heat": ("Відкрите вікно -> обігрівач вимкнено", "Open Window → Heater Off"),
        "rule_eco_leave": ("Економія вдень (робочий день)", "Weekday Daytime Savings"),
        "rule_light_evening": ("Вечірнє світло у вітальні (19:00)", "Living Room Evening Lights (19:00)"),
    }
    # Rules generated by the optimizers keep their date suffix; translate the prefix.
    rule_name_prefixes = {
        "Заряд батареї ": "Battery charge ",
        "Кінець заряду батареї ": "Battery charging complete ",
        "Розряд батареї у пік ": "Battery peak discharge ",
        "Кінець розряду батареї ": "Battery discharge complete ",
        "Оптимальне прання ": "Optimized wash ",
        "Оптимальний нагрів бойлера ": "Optimized boiler heating ",
    }
    rule_explanations = {
        "Mandatory: спрацьовує завжди, без ШІ.": "Mandatory: always executes without AI.",
        "Mandatory: економія енергії.": "Mandatory: saves energy.",
        "Dynamic: якщо вдома хтось залишився — вирішує AI-арбітр.":
            "Dynamic: if someone is home, the AI arbitrator decides.",
        "Dynamic: за 5 хв до 19:00 звіряє присутність; якщо вдома ніхто — питає, чи виконувати сьогодні (пре-чек).":
            "Dynamic: checks presence 5 minutes before 19:00; if nobody is home, asks whether to run today (pre-check).",
    }

    def _translate_optimizer_text(text: str) -> str:
        """Translate explanations of plans generated by the old Ukrainian version."""
        import re
        text = re.sub(
            r"Гріти о (\d{2}:\d{2}) до (\d+)°C \(~(\d+) хв, ([\d.]+) кВт·год\): "
            r"на момент попиту (\d{2}:\d{2}) вода буде ([\d.]+)°C\.",
            r"Heat at \1 to \2°C (~\3 min, \4 kWh): water reaches \6°C by demand at \5.",
            text)
        text = re.sub(
            r"Обігрів просто перед попитом обійшовся б у ~([\d.]+) PLN "
            r"\(τ≈(\d+) хв\) — економія ~([\d.]+) PLN\.",
            r"Heating just before demand would cost ~\1 PLN (τ≈\2 min) — "
            r"saving ~\3 PLN.", text)
        text = re.sub(
            r"Заряд о (\d{2}:\d{2}) \(([\d.]+) PLN\), розряд з (\d{2}:\d{2}) "
            r"покриє вечірній пік\.",
            r"Charge at \1 (\2 PLN), discharge from \3 covers the evening peak.", text)
        text = re.sub(
            r"Втрати round-trip η=([\d.]+) вже враховані в об'ємі заряду\. "
            r"Проти покупки вечора напросто \(~([\d.]+) PLN\) — економія ~([\d.]+) PLN\.",
            r"Round-trip losses η=\1 are included in the charge amount. "
            r"Compared with buying evening usage from the grid (~\2 PLN), saves ~\3 PLN.",
            text)
        text = re.sub(
            r"Прання о (\d{2}:\d{2}) \(([\d.]+) PLN\) замість звичайного "
            r"(\d{2}:\d{2}) \(~([\d.]+) PLN\) — економія ~([\d.]+) PLN; "
            r"готове до (\d{2}:\d{2})\.",
            r"Wash at \1 (\2 PLN) instead of the usual \3 (~\4 PLN) — "
            r"saving ~\5 PLN; ready by \6.", text)
        return text
    calendar_titles = {
        "Пиво з друзями в місті": "Drinks with friends downtown",
        "Робоча нарада онлайн (вдома)": "Online work meeting (at home)",
    }

    changed = False
    for user in db.query(User).all():
        if user.display_name in user_names:
            user.display_name = user_names[user.display_name]
            changed = True
    for device in db.query(Device).all():
        legacy = device_names.get(device.id)
        if legacy and device.name == legacy[0]:
            device.name = legacy[1]
            changed = True
    for rule in db.query(Rule).all():
        legacy_name = rule_names.get(rule.id)
        if legacy_name and rule.name == legacy_name[0]:
            rule.name = legacy_name[1]
            changed = True
        for old_prefix, new_prefix in rule_name_prefixes.items():
            if rule.name.startswith(old_prefix):
                rule.name = new_prefix + rule.name[len(old_prefix):]
                changed = True
        translated = rule_explanations.get(rule.explanation)
        if translated:
            rule.explanation = translated
            changed = True
        elif rule.origin == "optimizer" and rule.explanation:
            new_explanation = _translate_optimizer_text(rule.explanation)
            if new_explanation != rule.explanation:
                rule.explanation = new_explanation
                changed = True
    for event in db.query(CalendarEvent).all():
        translated = calendar_titles.get(event.title)
        if translated:
            event.title = translated
            changed = True
    for plan in db.query(ProviderPlan).all():
        translated = {
            "G12w день/ніч": "G12w Day/Night",
            "G11 однотарифний": "G11 Single-Rate",
            "G12d 3-зонний": "G12d Three-Zone",
        }.get(plan.name)
        if translated:
            plan.name = translated
            changed = True
    if changed:
        db.commit()
