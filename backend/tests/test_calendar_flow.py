"""Юніт-тести R7 «Календар як головний інструмент планування» (issue #23).

Покриває: validity-діапазон у валідаторі та рушії · describe-first fallback
(AI-офлайн → порожня заготовка) · ручний шлях → accept → правило
origin='calendar' + CalendarEvent(source='user') · галюцинована дія
відсікається · RBAC (гість Марк → 403) · місяць-грід (події+оверайди,
розгортання діапазонів по днях).

Запуск:  cd backend && .venv/bin/python -m pytest tests/test_calendar_flow.py -q
"""
from datetime import datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import seed as seed_mod
from app.calendar import planner
from app.models import (Base, CalendarEvent, CalendarProposal, Rule,
                        RuleProposal, User)
from app.rules.engine import RulesEngine
from app.rules.proposals import apply_operations, validate_operations
from app.rules.validator import validate_rule

NOW = datetime(2026, 12, 7, 12, 0)          # понеділок
MONTH = "2026-12"


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    seed_mod.seed_all(db)
    return db


class FakeHub:
    @staticmethod
    def broadcast_sync(*a, **k): pass


class FakeClock:
    @staticmethod
    def now(): return NOW


class FakeLlmOffline:
    available = False


class FakeRt:
    clock = FakeClock
    hub = FakeHub
    llm = FakeLlmOffline()


class FakeState:
    def __init__(self, rt): self.rt = rt


class FakeRequest:
    def __init__(self, rt=FakeRt()):
        self.app = type("App", (), {"state": FakeState(rt)})()


def _vacation_ops():
    """Пак для події-діапазону: ОДНЕ правило validity {date_from, date_to}."""
    return [{"op": "create", "rule": {
        "name": "Away mode (vacation)", "type": "mandatory",
        "trigger": {"kind": "time", "cron": "0 9 * * *"},
        "actions": [{"device": "light_living", "action": "turn_off"}],
        "validity": {"date_from": "2026-12-14", "date_to": "2026-12-20"},
        "explanation": "away during the vacation"}}]


# ---------- validity-діапазон: валідатор ----------

def test_validity_range_accepted():
    db = _db(); oleg = db.get(User, 1)
    ok, errors = validate_rule(db, _vacation_ops()[0]["rule"], oleg)
    assert ok, errors


def test_validity_range_backwards_rejected():
    db = _db(); oleg = db.get(User, 1)
    rule = _vacation_ops()[0]["rule"] | {
        "validity": {"date_from": "2026-12-20", "date_to": "2026-12-14"}}
    ok, errors = validate_rule(db, rule, oleg)
    assert not ok and any("date_from" in e for e in errors), errors


def test_validity_range_half_open_rejected():
    db = _db(); oleg = db.get(User, 1)
    rule = _vacation_ops()[0]["rule"] | {"validity": {"date_from": "2026-12-14"}}
    ok, errors = validate_rule(db, rule, oleg)
    assert not ok and any("date_to" in e for e in errors), errors


def test_validity_date_and_range_are_exclusive():
    db = _db(); oleg = db.get(User, 1)
    rule = _vacation_ops()[0]["rule"] | {
        "validity": {"date": "2026-12-14", "date_from": "2026-12-14",
                     "date_to": "2026-12-20"}}
    ok, errors = validate_rule(db, rule, oleg)
    assert not ok and any("combine" in e for e in errors), errors


# ---------- validity-діапазон: рушій ----------

def _engine_with(validity: dict) -> RulesEngine:
    eng = RulesEngine(None, FakeHub, None)
    rule = Rule(id="r", name="r", type="mandatory", origin="calendar",
                created_by=1, validity=validity)
    return eng, rule


def test_engine_range_fires_within_only():
    eng, rule = _engine_with({"date_from": "2026-12-14", "date_to": "2026-12-20"})
    assert eng._valid_today(rule, datetime(2026, 12, 14, 9, 0))
    assert eng._valid_today(rule, datetime(2026, 12, 17, 23, 0))
    assert not eng._valid_today(rule, datetime(2026, 12, 13, 23, 0))
    assert not eng._valid_today(rule, datetime(2026, 12, 21, 0, 0))


def test_engine_single_date_still_works():
    eng, rule = _engine_with({"date": "2026-12-14"})
    assert eng._valid_today(rule, datetime(2026, 12, 14, 9, 0))
    assert not eng._valid_today(rule, datetime(2026, 12, 15, 9, 0))


def test_engine_half_bounds():
    eng, rule = _engine_with({"date_from": "2026-12-14"})       # без date_to
    assert eng._valid_today(rule, datetime(2026, 12, 30, 9, 0))
    assert not eng._valid_today(rule, datetime(2026, 12, 13, 9, 0))
    eng2, rule2 = _engine_with({"date_to": "2026-12-20"})       # без date_from
    assert eng2._valid_today(rule2, datetime(2026, 12, 1, 9, 0))
    assert not eng2._valid_today(rule2, datetime(2026, 12, 21, 9, 0))


# ---------- describe-first: fallback і ручна заготовка ----------

def test_describe_offline_blank_draft():
    db = _db(); oleg = db.get(User, 1)
    p = planner.describe_proposal(db, FakeRt(), oleg, "Vacation Dec 10–17")
    assert p.kind == "calendar" and p.status == "pending"
    assert p.operations == []                       # порожня заготовка = ручний шлях
    assert (p.meta or {}).get("event", {}).get("title") == "Vacation Dec 10–17"


def test_blank_manual_proposal():
    db = _db(); oleg = db.get(User, 1)
    p = planner.blank_manual_proposal(db, FakeRt(), oleg, "House cleaning")
    assert p.kind == "calendar" and p.meta["event"]["title"] == "House cleaning"


# ---------- accept: правило origin=calendar + подія ----------

def test_accept_calendar_package_creates_rule_and_event():
    db = _db(); oleg = db.get(User, 1)
    ok, errors, norm = validate_operations(db, oleg, _vacation_ops())
    assert ok, errors
    res = apply_operations(db, FakeRt(), oleg, "Vacation", norm, origin="calendar")
    assert len(res["created"]) == 1
    rule = db.get(Rule, res["created"][0]["id"])
    assert rule.origin == "calendar"
    assert rule.validity == {"date_from": "2026-12-14", "date_to": "2026-12-20"}

    p = planner.create_calendar_proposal(
        db, FakeRt(), oleg, "Vacation Dec 10–17", norm,
        event={"title": "Vacation", "date_from": "2026-12-14",
               "date_to": "2026-12-20", "time": "09:00"})
    info = planner.finish_accept(db, FakeRt(), p)
    assert info and info["title"] == "Vacation"
    e = db.get(CalendarEvent, info["event_id"])
    assert e.source == "user"
    assert str(e.starts_at) == "2026-12-14 09:00:00"
    assert str(e.ends_at).startswith("2026-12-20")


def test_rejected_proposal_leaves_no_event():
    db = _db(); oleg = db.get(User, 1)
    n_events = db.query(CalendarEvent).count()
    planner.blank_manual_proposal(db, FakeRt(), oleg, "Ghost event")   # reject = нічого
    assert db.query(CalendarEvent).count() == n_events


def test_event_bounds_whole_day_and_bad_dates():
    assert planner.event_bounds({"title": "X", "date": "2026-12-10"}, "X")[2].hour == 23
    assert planner.event_bounds({"title": "X", "date": "10-12-2026"}, "X") is None
    assert planner.event_bounds({"title": "X", "date_from": "2026-12-10"}, "X") is None


# ---------- валідатор відсікає галюцинації в паках календаря ----------

def test_hallucinated_action_rejected():
    db = _db(); oleg = db.get(User, 1)
    ops = [{"op": "create", "rule": {
        "name": "Bad", "type": "mandatory",
        "trigger": {"kind": "time", "cron": "0 9 * * *"},
        "actions": [{"device": "death_star", "action": "fire"}]}}]
    ok, errors, _ = validate_operations(db, oleg, ops)
    assert not ok and any("does not exist" in e for e in errors)


# ---------- RBAC: гість не планує події ----------

def test_guest_cannot_plan_events():
    db = _db(); mark = db.get(User, 3)
    ok, errors = validate_rule(db, _vacation_ops()[0]["rule"], mark)
    # валідатор: дія light_living поза правами Марка
    assert not ok and any("RBAC" in e for e in errors)
    # і на рівні ендпоінта
    from app.api.calendar import _require_rules_perm
    from fastapi import HTTPException
    raised = None
    try:
        _require_rules_perm(db, mark)
    except HTTPException as e:
        raised = e
    assert raised is not None and raised.status_code == 403


# ---------- місяць-грід ----------

def test_grid_expands_events_and_overrides():
    from app.api.calendar import grid
    db = _db()
    ok, errors, norm = validate_operations(db, db.get(User, 1), _vacation_ops())
    assert ok, errors
    apply_operations(db, FakeRt(), db.get(User, 1), "Vacation", norm, origin="calendar")
    res = grid(FakeRequest(), month=MONTH, db=db)
    days = res["days"]
    assert set(days) and res["month"] == MONTH
    # діапазон 14–20 розгорнуто по днях
    assert len(days["2026-12-14"]["overrides"]) == 1
    assert len(days["2026-12-17"]["overrides"]) == 1
    assert len(days["2026-12-13"]["overrides"]) == 0
    assert len(days["2026-12-21"]["overrides"]) == 0
    # seed-події потрапили у свій день
    beer_days = [d for d, v in days.items()
                 if any("Drinks" in e["title"] for e in v["events"])]
    assert beer_days, "seeded event must appear in the grid"


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів R7 календаря")


if __name__ == "__main__":
    main()
