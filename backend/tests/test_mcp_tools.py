"""Юніт-тести нових registry-тулів (chat/MCP-каталог), in-memory SQLite, без LLM.

Покриває: home_status · get_device/device_history (RBAC Олег/Марк) ·
accept_habit/reject_habit (валідатор + права) · economy_status/switch_economy_plan
(RBAC фінансів) · proposal_decide (accept/reject транзакційно) ·
set_rule_active/delete_rule · sim-тули (owner-only, loop-гвард).

Запуск:  cd backend && .venv/bin/python -m tests.test_mcp_tools
"""
from datetime import datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import seed as seed_mod
from app.ai.tools import find_tool
from app.models import (Base, HabitProposal, ProviderPlan, Rule, RuleProposal,
                        Tariff, User)

NOW = datetime(2026, 12, 7, 12, 0)          # понеділок


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    seed_mod.seed_all(db)
    seed_mod.seed_economy(db)   # 3 демо-плани постачання
    return db


class _Dev:
    def __init__(self, state):
        self.state = state


class FakeRt:
    class clock:
        speed, fast = 60.0, False
        @staticmethod
        def now(): return NOW
        @staticmethod
        def set_speed(v): FakeRt.clock.speed = float(v)
    class hub:
        @staticmethod
        def broadcast_sync(*a, **k): pass
    class llm:
        @staticmethod
        def stats(): return {"calls": 0}
    class engine:
        devices = {"light_living": _Dev({"power_w": 6.0}),
                   "boiler_bath": _Dev({"power_w": 0.0})}
    loop = None
    @staticmethod
    def persist_clock(): pass


def _run(db, name, user, args=None):
    spec = find_tool(name)
    assert spec, f"tool {name} not registered"
    return spec["handler"](db, user, FakeRt, args or {})


def test_home_status_totals_and_mood():
    db = _db()
    oleg = db.get(User, 1)
    res = _run(db, "home_status", oleg)
    assert res["now"] == str(NOW) and res["total_w"] == 6.0
    assert "active_mood" in res and res["ai"] == {"calls": 0}


def test_get_device_rbac():
    db = _db()
    oleg, mark = db.get(User, 1), db.get(User, 3)
    ok = _run(db, "get_device", oleg, {"device_id": "boiler_bath"})
    assert ok["state"] and "set_mode" in ok["allowed_actions"], ok
    denied = _run(db, "get_device", mark, {"device_id": "boiler_bath"})
    assert denied["error"].startswith("ACCESS_DENIED"), denied


def test_device_history_guard():
    db = _db()
    oleg, mark = db.get(User, 1), db.get(User, 3)
    res = _run(db, "device_history", oleg, {"device_id": "light_living", "limit": 5})
    assert "events" in res
    assert _run(db, "device_history", mark,
                {"device_id": "boiler_bath"})["error"].startswith("ACCESS_DENIED")


def _habit(db) -> HabitProposal:
    p = HabitProposal(
        pattern={"cron": "0 19 * * *", "actions": ["light_living:turn_on"]},
        explanation="Evening light three days in a row",
        confidence=0.8, source_days=[str(NOW.date())], day_class="weekday",
        suggested_rule={"name": "Evening Light Habit",
                        "trigger": {"kind": "time", "cron": "0 19 * * *"},
                        "actions": [{"device": "light_living", "action": "turn_on"}]},
        status="pending", created=NOW)
    db.add(p)
    db.commit()
    return p


def test_accept_habit_validates_and_persists():
    db = _db()
    oleg, mark = db.get(User, 1), db.get(User, 3)
    p = _habit(db)
    denied = _run(db, "accept_habit", mark, {"habit_id": p.id})
    assert denied["error"].startswith("ACCESS_DENIED"), denied
    ok = _run(db, "accept_habit", oleg, {"habit_id": p.id, "as_type": "mandatory"})
    assert ok.get("ok"), ok
    rule = db.query(Rule).filter(Rule.origin == "habit").one()
    assert rule.is_active and db.get(HabitProposal, p.id).status == "accepted"


def test_accept_habit_rejects_hallucinated_device():
    db = _db()
    oleg = db.get(User, 1)
    p = _habit(db)
    # JSON-колонку мутуємо через переприсвоєння (in-place не відстежується)
    p.suggested_rule = {**p.suggested_rule,
                        "actions": [{"device": "ghost_dev", "action": "boom"}]}
    db.commit()
    res = _run(db, "accept_habit", oleg, {"habit_id": p.id})
    assert res["error"] == "VALIDATION_FAILED" and res["errors"], res
    assert db.query(Rule).filter(Rule.origin == "habit").count() == 0


def test_reject_habit_sets_virtual_cooldown():
    db = _db()
    oleg = db.get(User, 1)
    p = _habit(db)
    res = _run(db, "reject_habit", oleg, {"habit_id": p.id})
    assert res.get("ok")
    fresh = db.get(HabitProposal, p.id)
    assert fresh.status == "rejected" and fresh.rejected_at == NOW


def test_economy_status_and_switch_rbac():
    db = _db()
    oleg, alisa = db.get(User, 1), db.get(User, 2)
    denied = _run(db, "economy_status", alisa)
    assert denied["error"].startswith("ACCESS_DENIED"), denied
    res = _run(db, "economy_status", oleg, {"days": 7})
    assert len(res["plans"]) == 3 and "benchmark" in res, res
    current = db.query(ProviderPlan).filter(ProviderPlan.is_current).one()
    other = db.query(ProviderPlan).filter(ProviderPlan.is_current.is_(False)).first()
    denied_sw = _run(db, "switch_economy_plan", alisa, {"plan_id": other.id})
    assert denied_sw["error"].startswith("ACCESS_DENIED"), denied_sw
    sw = _run(db, "switch_economy_plan", oleg, {"plan_id": other.id})
    assert sw.get("ok"), sw
    assert db.get(ProviderPlan, other.id).is_current
    assert not db.get(ProviderPlan, current.id).is_current
    # kwh-тарифи переписані слотами нового плану
    kinds = {t.price for t in db.query(Tariff).filter(Tariff.kind == "kwh").all()}
    assert kinds == {s["price_pln_kwh"] for s in db.get(ProviderPlan, other.id).slots}


def _proposal(db, user_id=1) -> RuleProposal:
    p = RuleProposal(user_id=user_id, created=NOW, kind="mode", name="Warm evening",
                     explanation="test",
                     operations=[{"op": "create", "rule": {
                         "name": "Warm evening", "type": "mandatory",
                         "trigger": {"kind": "time", "cron": "0 19 * * *"},
                         "actions": [{"device": "light_living",
                                      "action": "turn_on"}]}}],
                     status="pending")
    db.add(p)
    db.commit()
    return p


def test_proposal_decide_accept_creates_rule():
    db = _db()
    oleg, mark = db.get(User, 1), db.get(User, 3)
    p = _proposal(db)
    denied = _run(db, "proposal_decide", mark, {"proposal_id": p.id})
    assert denied["error"].startswith("ACCESS_DENIED"), denied
    ok = _run(db, "proposal_decide", oleg, {"proposal_id": p.id, "decision": "accept"})
    assert ok.get("ok") and ok["created"], ok
    assert db.get(RuleProposal, p.id).status == "accepted"


def test_proposal_decide_reject_and_bad_args():
    db = _db()
    oleg = db.get(User, 1)
    p = _proposal(db)
    bad = _run(db, "proposal_decide", oleg, {"proposal_id": p.id, "decision": "maybe"})
    assert bad["error"] == "VALIDATION_FAILED", bad
    rej = _run(db, "proposal_decide", oleg, {"proposal_id": p.id, "decision": "reject"})
    assert rej.get("ok") and db.get(RuleProposal, p.id).status == "rejected"
    again = _run(db, "proposal_decide", oleg,
                 {"proposal_id": p.id, "decision": "accept"})
    assert "already been rejected" in again["error"], again


def test_pending_proposals_scoped_to_author():
    db = _db()
    oleg = db.get(User, 1)
    p = _proposal(db)
    res = _run(db, "pending_proposals", oleg)
    assert res["proposals"][0]["id"] == p.id


def test_rule_toggle_and_delete():
    db = _db()
    oleg, mark = db.get(User, 1), db.get(User, 3)
    assert _run(db, "set_rule_active", mark,
                {"rule_id": "rule_eco_leave"})["error"].startswith("ACCESS_DENIED")
    off = _run(db, "set_rule_active", oleg,
               {"rule_id": "rule_eco_leave", "active": False})
    assert off.get("ok") and off["is_active"] is False
    on = _run(db, "set_rule_active", oleg,
              {"rule_id": "rule_eco_leave", "active": True})
    assert on["is_active"] is True
    gone = _run(db, "delete_rule", oleg, {"rule_id": "rule_light_evening"})
    assert gone.get("ok")
    assert db.query(Rule).filter(Rule.id == "rule_light_evening").count() == 0


def test_sim_tools_owner_only_and_loop_guard():
    db = _db()
    oleg, alisa = db.get(User, 1), db.get(User, 2)
    status = _run(db, "sim_status", oleg)
    assert status["now"] == str(NOW) and status["speed"] == 60.0
    denied = _run(db, "sim_skip", alisa, {"minutes": 30})
    assert denied["error"].startswith("ACCESS_DENIED"), denied
    no_loop = _run(db, "sim_skip", oleg, {"minutes": 30})
    assert "not running" in no_loop["error"], no_loop
    speed = _run(db, "sim_speed", oleg, {"speed": 120})
    assert speed["ok"] and speed["speed"] == 120.0


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів MCP-каталогу")


if __name__ == "__main__":
    main()
