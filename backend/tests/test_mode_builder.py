"""Юніт-тести E2 Mode Builder (in-memory SQLite, без LLM). Див. FEATURES E2.

Покриває: validity-формат · пакет create (origin=mode, mode_id, is_active) ·
op:update з ревалідацією · галюцинація дії не пише сміття · RBAC Аліси ·
транзакційність пакета · tool propose_mode (права + pending-статус).

Запуск:  cd backend && .venv/bin/python -m tests.test_mode_builder
"""
from datetime import datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import seed as seed_mod
from app.ai.tools import find_tool
from app.models import Base, Rule, RuleProposal, User
from app.rules.validator import validate_rule
from app.rules.proposals import apply_operations, validate_operations

NOW = datetime(2026, 12, 7, 12, 0)          # понеділок


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    seed_mod.seed_all(db)
    return db


class FakeRt:
    """Для tool-хендлерів: лише clock.now() + WS-хаб-заглушка."""
    class clock:
        @staticmethod
        def now(): return NOW
    class hub:
        @staticmethod
        def broadcast_sync(*a, **k): pass


def _op_boiler_boost():
    return {"op": "create", "rule": {
        "name": "Вечірня тепла вода", "type": "mandatory",
        "trigger": {"kind": "time", "cron": "0 19 * * 1-5"},
        "actions": [{"device": "boiler_bath", "action": "set_mode",
                     "params": {"mode": "boost"}}],
        "explanation": "душ після роботи"}}


# ---------- validity (Фаза 0) ----------

def test_validity_date_format_checked():
    db = _db(); oleg = db.get(User, 1)
    bad = _op_boiler_boost()["rule"] | {"validity": {"date": "07-12-2026"}}
    ok, errors = validate_rule(db, bad, oleg)
    assert not ok and any("validity.date" in e for e in errors), errors

    good = _op_boiler_boost()["rule"] | {"validity": {"date": "2026-12-07"}}
    ok, errors = validate_rule(db, good, oleg)
    assert ok, errors


# ---------- пакет create: режим ----------

def test_create_batch_groups_rules_into_mode():
    db = _db(); oleg = db.get(User, 1)
    ops = [_op_boiler_boost(),
           {"op": "create", "rule": {
               "name": "Затишне світло", "type": "mandatory",
               "trigger": {"kind": "time", "cron": "0 19 * * 1-5"},
               "actions": [{"device": "light_living", "action": "turn_on"}]}},
           ]
    ok, errors, norm = validate_operations(db, oleg, ops)
    assert ok, errors
    res = apply_operations(db, FakeRt(), oleg, "Робочий тиждень", norm)
    assert len(res["created"]) == 2 and res["mode_id"], res
    rules = db.query(Rule).filter(Rule.mode == res["mode_id"]).all()
    assert len(rules) == 2
    assert all(r.origin == "mode" and r.is_active for r in rules)
    # дефолти параметрів дозаповнені з маніфеста (turn_on без params)
    a = db.query(Rule).filter(Rule.name == "Затишне світло").first()
    assert a.actions[0]["params"] == {}


def test_one_shot_date_rule_from_chat_contract():
    db = _db(); oleg = db.get(User, 1)
    ops = [{"op": "create", "rule": {
        "name": "Вдома цілий день", "type": "mandatory",
        "trigger": {"kind": "time", "cron": "0 8 * * 5"},
        "validity": {"date": "2026-12-11"},
        "actions": [{"device": "boiler_bath", "action": "set_mode",
                     "params": {"mode": "eco"}}]}}]
    ok, errors, norm = validate_operations(db, oleg, ops)
    assert ok, errors
    apply_operations(db, FakeRt(), oleg, "П'ятниця вдома", norm)
    r = db.query(Rule).filter(Rule.name == "Вдома цілий день").first()
    assert r.validity == {"date": "2026-12-11"} and r.origin == "mode"


# ---------- op:update — розширити існуюче правило ----------

def test_update_op_changes_cron_and_revalidates():
    db = _db(); oleg = db.get(User, 1)
    target = db.get(Rule, "rule_eco_leave")
    old_cron = target.trigger["cron"]
    ops = [{"op": "update", "rule_id": "rule_eco_leave",
            "changes": {"trigger": {"kind": "time", "cron": "30 9 * * 1-5"}}}]
    ok, errors, norm = validate_operations(db, oleg, ops)
    assert ok, errors
    apply_operations(db, FakeRt(), oleg, "", norm)
    db.refresh(target)
    assert target.trigger["cron"] == "30 9 * * 1-5" != old_cron
    # інші поля правила не зачеплені
    assert target.actions and target.type == "dynamic"


def test_update_op_unknown_rule_rejected():
    db = _db(); oleg = db.get(User, 1)
    ops = [{"op": "update", "rule_id": "no_such_rule", "changes": {"validity": None}}]
    ok, errors, _ = validate_operations(db, oleg, ops)
    assert not ok and any("does not exist" in e for e in errors), errors


# ---------- галюцинації та RBAC ----------

def test_hallucinated_action_rejected_no_garbage():
    db = _db(); oleg = db.get(User, 1)
    before = db.query(Rule).count()
    ops = [{"op": "create", "rule": {
        "name": "Танцювальний бойлер", "type": "mandatory",
        "trigger": {"kind": "time", "cron": "0 3 * * *"},
        "actions": [{"device": "boiler_bath", "action": "dance"}]}}]
    ok, errors, _ = validate_operations(db, oleg, ops)
    assert not ok and any("dance" in e for e in errors), errors
    assert db.query(Rule).count() == before, "сміття потрапило в БД"


def test_alisa_cannot_touch_lock_via_editing():
    db = _db(); alisa = db.get(User, 2)
    # пропозиція від Аліси з ДВЕРМИ: валідатор мусять відхилити
    ops = [{"op": "create", "rule": {
        "name": "Відчинити вдень", "type": "mandatory",
        "trigger": {"kind": "time", "cron": "0 10 * * *"},
        "actions": [{"device": "smart_lock_door", "action": "unlock"}]}}]
    ok, errors, _ = validate_operations(db, alisa, ops)
    assert not ok and any("RBAC" in e for e in errors), errors
    # але спальню Аліса може
    ops[0]["rule"]["actions"] = [{"device": "light_bedroom", "action": "turn_on"}]
    ok, errors, _ = validate_operations(db, alisa, ops)
    assert ok, errors


def test_transactional_batch_all_or_nothing():
    db = _db(); oleg = db.get(User, 1)
    before = db.query(Rule).count()
    bad = {"op": "create", "rule": {
        "name": "X", "type": "mandatory", "trigger": {"kind": "time", "cron": "0 4 * * *"},
        "actions": [{"device": "boiler_bath", "action": "dance"}]}}
    ok, errors, norm = validate_operations(db, oleg, [_op_boiler_boost(), bad])
    assert not ok
    assert db.query(Rule).count() == before, "частина пакета не мала застосовуватись"


# ---------- tool propose_mode ----------

def test_propose_mode_tool_pends_without_applying():
    db = _db(); oleg = db.get(User, 1)
    handler = find_tool("propose_mode")["handler"]
    before = db.query(Rule).count()
    res = handler(db, oleg, FakeRt(), {
        "name": "Робочий тиждень", "explanation": "економія + затишок",
        "operations": [_op_boiler_boost()]})
    assert res.get("ok") and res["proposal_id"], res
    p = db.get(RuleProposal, res["proposal_id"])
    assert p.status == "pending" and p.kind == "mode" and p.user_id == oleg.id
    assert db.query(Rule).count() == before, "дом не мав змінюватись до accept"


def test_propose_mode_tool_validates_and_reports_errors():
    db = _db(); oleg = db.get(User, 1)
    handler = find_tool("propose_mode")["handler"]
    ops = [{"op": "create", "rule": {
        "name": "X", "type": "mandatory", "trigger": {"kind": "time", "cron": "bad"},
        "actions": [{"device": "boiler_bath", "action": "dance"}]}}]
    res = handler(db, oleg, FakeRt(), {"name": "X", "operations": ops})
    assert res.get("error") == "VALIDATION_FAILED" and res["errors"], res
    assert db.query(RuleProposal).count() == 0, "невалідна пропозиція не мала зберігатись"


def test_propose_mode_tool_denied_without_rules_perm():
    db = _db(); mark = db.get(User, 3)      # гість: лише спальня, без module:rules
    handler = find_tool("propose_mode")["handler"]
    res = handler(db, mark, FakeRt(), {"name": "X", "operations": [_op_boiler_boost()]})
    assert res.get("error", "").startswith("ACCESS_DENIED"), res


def test_outcome_metadata_preserved_in_normalized_ops():
    db = _db(); oleg = db.get(User, 1)
    op = _op_boiler_boost()
    op["rule"]["trigger"]["cron"] = "0 11 * * 5"
    op["outcome"] = {"ready_at": "12:00", "goal": "Гаряча вода до душу"}
    ok, errors, norm = validate_operations(db, oleg, [op])
    assert ok, errors
    assert norm[0]["outcome"] == {"ready_at": "12:00",
                                  "goal": "Гаряча вода до душу"}, norm[0]
    # невалідний формат outcome тихо відкидається (не блокує пакет)
    op["outcome"] = {"ready_at": "завтра"}
    ok, errors, norm = validate_operations(db, oleg, [op])
    assert ok and norm[0]["outcome"] is None


def test_fixup_heat_triggers_use_optimizer():
    """E2: тригер нагріву ставиться КАНОНІЧНИМ планувальником — найдешевше
    ФІЗИЧНО придатне вікно слотів G12d, set_target з компенсацією остигання."""
    from app.devices import REGISTRY
    from app.rules.proposals import fixup_heat_triggers

    cls = REGISTRY["boiler"]
    dev = cls("boiler_bath", "Бойлер", 1,
             {"volume_l": 80, "watts_eco": 800, "watts_boost": 2000}, None)
    dev.state = dev.initial_state()          # 32°C, ціль 55

    class FRt:
        class clock:
            @staticmethod
            def now(): return NOW
        class engine:
            devices = {"boiler_bath": dev}
            @staticmethod
            def ambient(now): return 20.0

    db = _db(); oleg = db.get(User, 1)
    ops = [{"op": "create", "rule": {
        "name": "Вечірній душ", "type": "mandatory",
        "trigger": {"kind": "time", "cron": "0 18 * * 5"},   # інтуїція ШІ: за годину
        "actions": [
            {"device": "boiler_bath", "action": "set_target", "params": {"target_c": 65}},
            {"device": "boiler_bath", "action": "set_mode", "params": {"mode": "boost"}}]},
        "outcome": {"ready_at": "19:00", "goal": "Гаряча вода до душу"}}]
    ok, errors, norm = validate_operations(db, oleg, ops)
    assert ok, errors
    fixup_heat_triggers(db, FRt(), norm)
    rule = norm[0]["rule"]
    m, h = (int(x) for x in rule["trigger"]["cron"].split()[:2])
    start = h * 60 + m
    # з 32°C до 65°C треба ~95 хв: дешеве плече 18:00+ фізично НЕ встигає,
    # тож найкраще придатне вікно — пік до 18:00 (0.95), раніше за душ
    assert 1020 <= start < 1140, f"тригер {m} {h} має бути раніше 19:00 і придатним"
    # set_target піднято з компенсацією остигання — не нижче запитаних 65°C
    st = next(a for a in rule["actions"] if a["action"] == "set_target")
    assert st["params"]["target_c"] >= 65, st
    out = norm[0]["outcome"]
    assert out.get("cost_pln") is not None, "у outcome мусить бути чесна вартість"
    assert out.get("saved_pln") is None or out["saved_pln"] >= 0
    assert "вікно" in rule["explanation"].lower() or "pln" in rule["explanation"].lower()

    # без outcome.ready_at («повернення в eco») — тригер не чіпаємо
    ops_ret = [{"op": "create", "rule": {
        "name": "Норма", "type": "mandatory",
        "trigger": {"kind": "time", "cron": "0 20 * * 5"},
        "actions": [
            {"device": "boiler_bath", "action": "set_target", "params": {"target_c": 55}},
            {"device": "boiler_bath", "action": "set_mode", "params": {"mode": "eco"}}]}}]
    ok, errors, norm2 = validate_operations(db, oleg, ops_ret)
    assert ok, errors
    fixup_heat_triggers(db, FRt(), norm2)
    assert norm2[0]["rule"]["trigger"]["cron"] == "0 20 * * 5", \
        "операції без ready_at планувальник не переміщує"


def test_boiler_default_temperatures_actions():
    """E2: дефолти бойлера — підтримувана/використання; зміна НЕ гріє одразу."""
    from datetime import datetime as dtm
    from app.devices import REGISTRY
    cls = REGISTRY["boiler"]
    dev = cls("boiler_test", "тест", 1,
              {"volume_l": 80, "watts_eco": 800, "watts_boost": 2000}, None)
    dev.state = dev.initial_state()
    assert dev.state["standby_target_c"] == 55 and dev.state["usage_target_c"] == 65
    dev.apply_action("set_usage_target", {"target_c": 68}, dtm(2026, 12, 7))
    dev.apply_action("set_standby_target", {"target_c": 50}, dtm(2026, 12, 7))
    assert dev.state["usage_target_c"] == 68 and dev.state["standby_target_c"] == 50
    assert dev.state["target_c"] == 55, "зміна дефолтів не має запускати нагрів"
    # валідатор приймає нові дії (вони в маніфесті) для правил «повернутись у норму»
    db = _db(); oleg = db.get(User, 1)
    ok, errors = validate_rule(db, {
        "name": "норма", "type": "mandatory",
        "trigger": {"kind": "time", "cron": "0 22 * * *"},
        "actions": [{"device": "boiler_bath", "action": "set_standby_target",
                     "params": {"target_c": 55}},
                    {"device": "boiler_bath", "action": "set_mode",
                     "params": {"mode": "eco"}}]}, oleg)
    assert ok, errors


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів Mode Builder")


if __name__ == "__main__":
    main()
