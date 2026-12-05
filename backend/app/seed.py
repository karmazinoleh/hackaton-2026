"""Seed демо-дому. Викликається автоматично, якщо БД порожня (main.py lifespan).

Три користувачі з різними правами = демо RBAC:
  Олег (owner) — все;  Аліса (member) — без фінансів і дверей;  Марк (guest) — лише спальня.
"""
from datetime import datetime, timedelta

from .models import (Base, CalendarEvent, Device, Home, Mood, Permission,
                     ProviderPlan, Room, Rule, Tariff, User)


# ---------- Економіка (E1): демо-плани постачання ----------
# Поточний план = дзеркало seed-тарифів (G12d 3-зонний — дефолт за фічєю E2:
# Mode Builder планує нагрів у найдешевших смугах), щоб «факт по поточному
# плану» ± збігався з weekly_report. Див. FEATURES E1/E2.
PROVIDER_PLANS = [
    {"name": "G12w день/ніч", "provider": "Tauron", "monthly_fee_pln": 12.0,
     "slots": [
         {"starts_min": 1320, "ends_min": 1440, "price_pln_kwh": 0.45},  # ніч 22:00–06:00
         {"starts_min": 0, "ends_min": 360, "price_pln_kwh": 0.45},
         {"starts_min": 360, "ends_min": 1320, "price_pln_kwh": 0.85},   # день
     ]},
    {"name": "G11 однотарифний", "provider": "Tauron", "monthly_fee_pln": 10.0,
     "slots": [{"starts_min": 0, "ends_min": 1440, "price_pln_kwh": 0.78}]},
    {"name": "G12d 3-зонний", "provider": "PGE", "monthly_fee_pln": 15.0,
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


def seed_moods(db) -> None:
    """Ідемпотентно: 5 дефолтних настроїв (origin="default") + права Аліси на
    ТВ/колонку вітальні (слоти movie/music у настроях). Викликається з
    lifespan на кожному старті — працює і на існуючій БД, не тільки свіжій."""
    from datetime import datetime as _dt
    from .moods.presets import DEFAULT_MOODS
    if db.query(Mood).filter(Mood.origin == "default").first() is None:
        now = _dt.now()
        for m in DEFAULT_MOODS:
            db.add(Mood(name=m["name"], icon=m["icon"], description=m["description"],
                        items=[{"slot": it["slot"], "room_hint": it.get("room_hint", ""),
                                "params": it.get("params", {})} for it in m["items"]],
                        origin="default", created_by=None, is_active=False, created=now))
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


# R11b: другі девайси слотів у інших кімнатах — щоб явний вибір у настроях
# мав сенс (дві кавоварки, дві колонки, два ТВ), а не «єдиний варіант».
MOOD_SLOT_EXTRA_DEVICES = [
    ("coffee_living", "Living Room", "coffee", "Кавоварка (вітальня)"),
    ("speaker_bed", "Bedroom", "speaker", "Колонка (спальня)"),
    ("tv_kitchen", "Kitchen", "tv", "Телевізор (кухня)"),
]


def seed_mood_devices(db) -> None:
    """Ідемпотентно: додаткові девайси слотів настроїв у різних кімнатах
    (R11b). Викликається з lifespan — працює і на існуючій БД."""
    from .devices import REGISTRY
    rooms = {r.name: r.id for r in db.query(Room).all()}
    added = []
    for dev_id, room_name, dtype, name in MOOD_SLOT_EXTRA_DEVICES:
        if db.query(Device).get(dev_id):
            continue
        room_id = rooms.get(room_name)
        if room_id is None:
            continue
        cfg = dict((REGISTRY[dtype].manifest.get("defaults", {}) or {}).get("config", {}))
        inst = REGISTRY[dtype](dev_id, name, room_id, cfg, None)
        db.add(Device(id=dev_id, room_id=room_id, type=dtype, name=name,
                      config=cfg, state=inst.initial_state()))
        added.append(dev_id)
    if added:
        db.commit()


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
        # набори прав — спільні з API пресетами (E3): одне джерело правди.
        # Права настроїв для Аліси (tv/speaker/module:moods) — усередині
        # пресета "member" (див. security/presets.py).
        from .security.presets import apply_preset
        apply_preset(db, oleg, "owner")
        apply_preset(db, alisa, "member")
        apply_preset(db, mark, "guest")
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
    add_device("garland_living", "living", "light", "Ялинкові гірлянди",
               {"decorative": True, "watts": 8})
    add_device("speaker_living", "living", "speaker", "Колонка (вітальня)")
    add_device("tv_living", "living", "tv", "Телевізор (вітальня)")
    add_device("plug_tv", "living", "smart_plug", "Розетка (ТВ)", {"load_w": 90})
    add_device("heater_living", "living", "heater", "Обігрівач (вітальня)")
    add_device("motion_living", "living", "motion_sensor", "Датчик руху (вітальня)")
    add_device("temp_living", "living", "temp_sensor", "Температура (вітальня)")
    add_device("window_living", "living", "window_sensor", "Вікно (вітальня)")
    add_device("light_bedroom", "bed", "light", "Світло (спальня)")
    add_device("temp_bedroom", "bed", "temp_sensor", "Температура (спальня)")
    add_device("window_bedroom", "bed", "window_sensor", "Вікно (спальня)")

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
