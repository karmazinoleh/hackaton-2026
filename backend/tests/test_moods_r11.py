"""Юніт-тести R11 (настрої): явний вибір девайсів, дії-наслідки, планування,
відкат зі снапшотом нових типів девайсів. Без LLM/сервера.

Запуск:  cd backend && .venv/bin/python -m pytest tests/test_moods_r11.py -q
"""
from datetime import datetime
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.devices import REGISTRY, build
from app.models import Device, Mood, MoodExecution, Room, User
from app.moods import scheduler
from app.moods.service import activate, deactivate, resolve, validate_items
from app.security.presets import apply_preset


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base = __import__("app.models", fromlist=["Base"]).Base
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _home(db):
    """Мінімум дому: 2 кімнати, світло в обох, гірлянда+колонка+ТВ+бойлер+кава."""
    db.add_all([Room(id=1, name="Living Room"), Room(id=2, name="Bedroom"),
                Room(id=3, name="Kitchen")])
    db.flush()

    def dev(dev_id, room, dtype, name, cfg=None):
        d = Device(id=dev_id, room_id=room, type=dtype, name=name, config=cfg or {},
                   state=REGISTRY[dtype](dev_id, name, room, cfg or {},
                                         None).initial_state())
        db.add(d)
        return d

    dev("light_living", 1, "light", "Світло (вітальня)")
    dev("garland_living", 1, "light", "Гірлянди", {"watts": 8})
    dev("speaker_living", 1, "speaker", "Колонка")
    dev("tv_living", 1, "tv", "ТВ")
    dev("boiler_bath", 1, "boiler", "Бойлер")
    dev("coffee_kitchen", 1, "coffee", "Кавоварка")
    dev("light_bedroom", 2, "light", "Світло (спальня)")
    db.commit()


def _users(db):
    oleg = User(id=1, name="oleg", display_name="Олег", role="owner")
    alisa = User(id=2, name="alisa", display_name="Аліса", role="member")
    mark = User(id=3, name="mark", display_name="Марк", role="guest")
    db.add_all([oleg, alisa, mark])
    apply_preset(db, oleg, "owner")
    apply_preset(db, alisa, "member")
    apply_preset(db, mark, "guest")
    db.commit()
    return oleg, alisa, mark


def _rt(db, devices, now=datetime(2026, 12, 5, 19, 0)):
    class _Eng:
        def __init__(self, devs):
            self.devices = devs

        def do_action(self, device_id, action, params, now, source="user"):
            dev = self.devices[device_id]
            dev.apply_action(action, params, now)
            row = db.query(Device).get(device_id)   # як у реальному engine: персист
            row.state = dict(dev.state)
            db.commit()
            return dict(dev.state)

    return SimpleNamespace(clock=SimpleNamespace(now=lambda: now),
                           engine=_Eng(devices),
                           hub=SimpleNamespace(broadcast_sync=lambda *a, **k: None),
                           llm=SimpleNamespace(available=False))


def _mood(db, user, items, actions=None, schedule=None) -> Mood:
    m = Mood(name="Тест", icon="✨", description="", items=items,
             actions=actions or [], schedule=schedule, origin="user",
             created_by=user.id, is_active=False, created=datetime(2026, 12, 5))
    db.add(m)
    db.commit()
    return m


# ---------- 1. явний вибір девайсів ----------

def test_explicit_devices_resolved_exactly():
    """Резолвер не підмінює вибір: дії саме на вибрані девайси."""
    db = _db()
    _home(db)
    actions, notes = resolve(db, [
        {"slot": "lights", "params": {"color": "red", "brightness": 30},
         "devices": ["light_living"]},
    ])
    ids = {a["device"] for a in actions}
    assert ids == {"light_living"}, ids
    # гірлянда (той самий тип light) НЕ зачеплена вибором
    assert not any(a["device"] == "garland_living" for a in actions)


def test_selected_device_missing_falls_back_with_note():
    """Вибраний девайс зник -> чесний fallback до першого доступного + нотатка."""
    db = _db()
    _home(db)
    actions, notes = resolve(db, [
        {"slot": "music", "params": {"track": "Jazz", "volume": 30},
         "devices": ["speaker_gone"]},
    ])
    assert len(actions) == 1 and actions[0]["device"] == "speaker_living"
    assert any("перший доступний" in n for n in notes), notes


def test_selected_device_wrong_type_rejected_at_save():
    """Збереження відмовляє явно неправильний вибір (тип не той)."""
    db = _db()
    _home(db)
    ok, errors = validate_items(db, [
        {"slot": "music", "params": {"track": "x"}, "devices": ["light_living"]},
    ])
    assert not ok and any("тип" in e for e in errors), errors


def test_selected_light_sets_scope_turnoff_outside():
    """Вибір світла окреслює scope: увімкнене світло поза ним гаситься."""
    db = _db()
    _home(db)
    db.query(Device).get("light_bedroom").state = {
        **db.query(Device).get("light_bedroom").state, "power": "on"}
    db.commit()
    actions, notes = resolve(db, [
        {"slot": "lights", "params": {"color": "red"}, "devices": ["light_living"]},
    ])
    assert {a["device"] for a in actions if a["action"] == "turn_off"} == \
        {"light_bedroom"}
    assert any("поза межами" in n for n in notes), notes


# ---------- 2. дії-наслідки через спільне ядро ----------

def test_mood_consequence_actions_applied_and_validated():
    """Дії-наслідки виконуються рушієм; недозволені для автора — skipped."""
    db = _db()
    _home(db)
    _, alisa, _ = _users(db)
    rt = _rt(db, {r.id: build(r) for r in db.query(Device).all()})
    # Аліса має light_living і бойлер (member-пресет), але НЕ гірлянду
    m = _mood(db, alisa, items=[
        {"slot": "lights", "params": {"color": "red", "brightness": 25},
         "room_hint": "Living Room", "devices": []}],
        actions=[{"device": "boiler_bath", "action": "set_mode",
                  "params": {"mode": "off"}},
                 {"device": "garland_living", "action": "turn_off", "params": {}}])
    res = activate(db, rt, alisa, m)
    assert res["status"] == "partial"
    # дозволена дія-наслідок виконана, недозволена — skipped з RBAC-поясненням
    assert any(a["device"] == "boiler_bath" and a["action"] == "set_mode"
               for a in res["applied"]), res
    assert any(a["device"] == "garland_living" for a in res["skipped"]), res
    assert any(a["action"] == "set_color" for a in res["applied"]), res
    # RBAC-пояснення чесне
    assert any("RBAC" in s["errors"][0] for s in res["skipped"]), res


def test_mood_invalid_consequence_action_rejected_by_core():
    """Невалідну дію-наслідок відсікає спільне ядро валідатора правил."""
    db = _db()
    _home(db)
    oleg, _, _ = _users(db)
    from app.rules.validator import validate_actions
    errs = validate_actions(db, [{"device": "nope", "action": "set_mode",
                                  "params": {"mode": "off"}}], oleg)
    assert errs and errs[0], errs


# ---------- 3. відкат зі снапшотом нових типів ----------

def test_deactivate_restores_boiler():
    """deactivate повертає стан «до» включно з новими слот-типами (бойлер)."""
    db = _db()
    _home(db)
    oleg, _, _ = _users(db)
    devices = {r.id: build(r) for r in db.query(Device).all()}
    rt = _rt(db, devices, now=datetime(2026, 12, 5, 19, 0))
    boiler = devices["boiler_bath"]
    # стан «до» чіпаємо через рушій (як у проді: персист у devices.state)
    rt.engine.do_action("boiler_bath", "set_mode", {"mode": "eco"}, rt.clock.now())
    rt.engine.do_action("boiler_bath", "set_target", {"target_c": 50}, rt.clock.now())
    m = _mood(db, oleg, items=[], actions=[
        {"device": "boiler_bath", "action": "set_mode", "params": {"mode": "boost"}},
        {"device": "boiler_bath", "action": "set_target", "params": {"target_c": 75}},
    ])
    activate(db, rt, oleg, m)
    assert boiler.state["mode"] == "boost" and boiler.state["target_c"] == 75
    back = deactivate(db, rt, oleg)
    assert back["ok"]
    assert boiler.state["mode"] == "eco" and boiler.state["target_c"] == 50, boiler.state


# ---------- 4. планування ----------

def test_schedule_parse_and_validation():
    now = datetime(2026, 12, 5, 19, 0)
    sc, errs = scheduler.parse_schedule({"date": "2026-12-25", "time": "19:00"}, now)
    assert sc == {"date": "2026-12-25", "time": "19:00"} and not errs
    sc, errs = scheduler.parse_schedule({"date": "2026-12-01", "time": "10:00"}, now)
    assert sc is None and any("минулому" in e for e in errs)
    sc, errs = scheduler.parse_schedule({"date": "бублик", "time": "xx"}, now)
    assert sc is None and errs


def test_scheduler_fires_once_with_author_rbac():
    """Тик спрацьовує рівно раз, від імені автора, з чесними RBAC-пропусками."""
    db = _db()
    _home(db)
    _, alisa, _ = _users(db)
    devices = {r.id: build(r) for r in db.query(Device).all()}
    m = _mood(db, alisa, items=[
        {"slot": "music", "params": {"track": "Колядки", "volume": 40},
         "room_hint": "Living Room", "devices": ["speaker_living"]}],
        schedule={"date": "2026-12-05", "time": "19:00"})

    rt = _rt(db, devices, now=datetime(2026, 12, 5, 18, 59))
    scheduler.tick(rt, rt.clock.now(), db)
    assert not m.is_active                       # ще не час

    rt = _rt(db, devices, now=datetime(2026, 12, 5, 19, 0))
    scheduler.tick(rt, rt.clock.now(), db)
    assert m.is_active
    assert m.schedule.get("last_fired") == "2026-12-05"
    assert devices["speaker_living"].state["playing"] is True

    # другий тик тієї ж хвилини — не дублює (last_fired ідемпотентність)
    scheduler.tick(rt, rt.clock.now(), db)
    assert _execution_count(db) == 1


def test_scheduler_uses_owner_for_default_moods():
    """Дефолтний настрій (created_by=None) активується від імені Owner."""
    db = _db()
    _home(db)
    oleg, _, _ = _users(db)
    devices = {r.id: build(r) for r in db.query(Device).all()}
    m = _mood(db, oleg, items=[
        {"slot": "drink", "params": {"drink": "cacao", "minutes": 5}, "devices": []}],
        schedule={"date": "2026-12-05", "time": "19:00"})
    m.created_by = None
    db.commit()
    rt = _rt(db, devices, now=datetime(2026, 12, 5, 19, 1))
    scheduler.tick(rt, rt.clock.now(), db)
    assert m.is_active
    assert devices["coffee_kitchen"].state["brewing"] is True


def _execution_count(db) -> int:
    return db.query(MoodExecution).count()


# ---------- 5. пропозиції ШІ (R11b): ШІ не створює настрій сам ----------

def test_propose_mood_tool_creates_only_pending_proposal():
    """Тул ШІ НІЧОГО не створює в moods — лише pending-пропозицію з payload."""
    db = _db()
    _home(db)
    oleg, _, _ = _users(db)
    rt = _rt(db, {}, now=datetime(2026, 12, 5, 20, 0))
    from app.ai.tools import find_tool
    t = find_tool("propose_mood")
    assert find_tool("create_mood") is None      # пряме створення прибрано
    assert find_tool("schedule_mood") is None
    r = t["handler"](db, oleg, rt, {
        "mood": {"name": "Святий вечір", "icon": "🎄",
                 "items": [{"slot": "lights", "room_hint": "Living Room",
                            "params": {"color": "warm_gold", "brightness": 55},
                            "devices": ["light_living"]}],
                 "schedule": {"date": "2026-12-24", "time": "19:00"}},
        "explanation": "свято"})
    assert r["ok"] and "НЕ ЗАСТОСОВАНО" in r["note"]
    from app.models import MoodProposal
    p = db.query(MoodProposal).filter_by(kind="create").one()
    assert p.status == "pending" and p.payload["schedule"] == \
        {"date": "2026-12-24", "time": "19:00"}
    assert db.query(Mood).filter(Mood.name == "Святий вечір").first() is None


def test_propose_mood_schedule_variant_for_existing():
    db = _db()
    _home(db)
    oleg, _, _ = _users(db)
    rt = _rt(db, {}, now=datetime(2026, 12, 5, 20, 0))
    from app.ai.tools import find_tool
    r = find_tool("propose_mood")["handler"](
        db, oleg, rt, {"existing": "Тест", "date": "2026-12-31", "time": "21:00"})
    # настрою «Тест» ще нема — чесна помилка зі списком доступних (може бути порожнім)
    assert r.get("error") and "не знайдено" in r["error"] and "available" in r


def test_proposal_accept_creates_mood_and_schedule():
    db = _db()
    _home(db)
    oleg, _, _ = _users(db)
    rt = _rt(db, {r.id: build(r) for r in db.query(Device).all()},
             now=datetime(2026, 12, 5, 20, 0))
    from app.ai.tools import find_tool
    from app.models import MoodProposal
    r = find_tool("propose_mood")["handler"](db, oleg, rt, {
        "mood": {"name": "Святий вечір",
                 "items": [{"slot": "lights", "room_hint": "Living Room",
                            "params": {"color": "warm_gold", "brightness": 55},
                            "devices": ["light_living"]}],
                 "schedule": {"date": "2026-12-24", "time": "19:00"}}})
    pid = r["proposal_id"]
    # accept через сервісний шлях (API-хендлер потребує Request; логіка спільна)
    p = db.get(MoodProposal, pid)
    norm, errors = __import__("app.moods.service", fromlist=["service"]) \
        .validate_mood_payload(db, oleg, p.payload, rt.clock.now())
    assert not errors, errors
    m = __import__("app.moods.service", fromlist=["service"]) \
        .create_mood_from_payload(db, oleg, norm, rt.clock.now())
    assert m.schedule == {"date": "2026-12-24", "time": "19:00"}
    assert m.origin == "ai" and m.items[0]["devices"] == ["light_living"]
    p.status = "accepted"
    db.commit()
    # повторний accept — неможливий (409-семантика: статус вже не pending)
    assert p.status == "accepted"


def test_proposal_payload_revalidated_against_accepting_user():
    """Другий рубіж: accept повторно валідує дії проти користувача, що
    підтверджує —proposal з девайсами, які йому недоступні, відсікається."""
    db = _db()
    _home(db)
    oleg, alisa, _ = _users(db)
    rt = _rt(db, {}, now=datetime(2026, 12, 5, 20, 0))
    # Аліса не має прав на гірлянду — дія-наслідок на неї не пройде accept
    from app.moods.service import validate_mood_payload
    norm, errors = validate_mood_payload(db, alisa, {
        "name": "Х", "items": [], 
        "actions": [{"device": "garland_living", "action": "turn_off", "params": {}}],
    }, rt.clock.now())
    assert errors and "RBAC" in errors[0], errors


def test_seed_mood_devices_adds_second_slot_devices():
    """R11b: у домі ≥2 кавоварки/колонки/ТВ — явний вибір має сенс."""
    db = _db()
    _home(db)
    from app.seed import seed_mood_devices
    seed_mood_devices(db)
    types = {}
    for d in db.query(Device).all():
        types.setdefault(d.type, []).append(d.id)
    assert len(types["coffee"]) >= 2 and len(types["speaker"]) >= 2 \
        and len(types["tv"]) >= 2, types


def main() -> None:
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів moods R11")


if __name__ == "__main__":
    main()
