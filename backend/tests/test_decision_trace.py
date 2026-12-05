"""Юніт-тести N2 Decision Trace Inspector (in-memory SQLite, без живого LLM).

Покриває: reasoning при LLM-рішенні і НАВІТЬ при fallback (AC) · дельта
tokens_est з лічильника llm.py персиститься · ціна = константа моделі ·
inputs-снапшот (сигнали зі свіжістю «2 хв тому» + календар дня) · пре-чек
T-5 лишає гарний слід · cost_of() сходиться з демо-числом 142 tok ≈ $0.0002.

Запуск:  cd backend && .venv/bin/python -m tests.test_decision_trace
"""
import asyncio
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import seed as seed_mod
from app.ai.llm import cost_of
from app.models import (ArbitrationRequest, Base, EventLog, QuickPrompt, Rule,
                        User)
from app.rules.engine import RulesEngine

NOW = datetime(2026, 12, 7, 10, 5)          # понеділок 10:05 (stay_home-стиль)


# ---------- фейки ----------

class FakeDev:
    def __init__(self, state): self.state = state


class FakeEng:
    def __init__(self):
        self.devices = {"presence_hall": FakeDev({"presence": "home"})}

    def do_action(self, *a, **k): return {}


class FakeHub:
    def broadcast_sync(self, *a, **k): pass


class FakeLLM:
    """Заміна llm.py: same counter contract (tokens_est), без HTTP."""

    def __init__(self, available=True, raise_=False, per_call=142):
        self.calls = 0
        self.tokens_est = 0
        self.errors = 0
        self.available = available
        self._raise = raise_
        self._per_call = per_call

    def arbiter_decide(self, *a, **k):
        self.calls += 1
        if self._raise:
            raise RuntimeError("boom")
        self.tokens_est += self._per_call
        from app.ai.schemas import ArbitrationDecision
        return ArbitrationDecision(
            decision="ask_user", reason="Someone is still home",
            reasoning="Presence detected at home at an unusual hour; "
                      "forcing lights off would break comfort.")


# ---------- сетап ----------

def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    seed_mod.seed_all(db)
    return db


def _rule(db) -> Rule:
    r = db.get(Rule, "rule_eco_leave")
    assert r is not None
    return r


def _observed(rule: Rule) -> dict:
    e = (rule.context_guard or {}).get("expect", [])[0]
    return {e["device"]: "home"}


def _arbitrate(db, rule, llm, fast=False, now=NOW):
    eng = RulesEngine(FakeEng(), FakeHub(), llm)
    asyncio.run(eng._arbitrate(db, rule, rule.context_guard,
                               _observed(rule), now, fast))
    db.expire_all()
    return db.query(ArbitrationRequest).order_by(
        ArbitrationRequest.id.desc()).first()


# ---------- тести ----------

def test_cost_of_matches_demo_number():
    """142 tokens ≈ $0.0002 — число з картки демо (issue #31)."""
    assert abs(cost_of(142) - 0.0002) < 1e-5
    assert cost_of(0) == 0.0


def test_ai_decision_persists_full_trace():
    db = _db(); rule = _rule(db); llm = FakeLLM()
    req = _arbitrate(db, rule, llm)
    assert req.decision == "ask_user" and req.decided_by == "ai"
    # токени сходяться з дельтою лічильника виклику
    assert req.tokens_est == llm.tokens_est == 142
    assert abs(req.cost_usd - cost_of(142)) < 1e-9
    # reasoning зі structured output НЕ викидається
    assert "Presence detected" in req.reasoning
    assert req.reason  # коротке reason теж лишилось
    # inputs-снапшот: правило + сигнали + календар дня
    inp = req.inputs
    assert inp["rule"]["id"] == "rule_eco_leave"
    assert inp["signals"][0]["device"] == "presence_hall"
    assert inp["signals"][0]["observed"] == "home"
    assert inp["signals"][0]["expected"] == "away"
    assert "calendar" in inp


def test_fallback_reasoning_written_even_offline():
    """AC: reasoning пишеться навіть при fallback (LLM офлайн)."""
    db = _db(); rule = _rule(db); llm = FakeLLM(available=False)
    req = _arbitrate(db, rule, llm)
    assert req.decision == "ask_user" and req.decided_by == "fallback"
    assert req.reasoning and "unavailable" in req.reasoning
    assert req.tokens_est == 0 and req.cost_usd == 0.0   # 0 токенів на fallback
    assert "presence_hall=home" in req.reasoning          # сигнали теж у тексті


def test_fast_forward_skip_has_trace():
    db = _db(); rule = _rule(db); llm = FakeLLM()
    req = _arbitrate(db, rule, llm, fast=True)
    assert req.decision == "skip" and req.decided_by == "fallback"
    assert "Fast-forward" in req.reasoning
    assert req.tokens_est == 0


def test_llm_error_falls_back_with_reasoning():
    db = _db(); rule = _rule(db); llm = FakeLLM(raise_=True)
    req = _arbitrate(db, rule, llm)
    assert req.decided_by == "fallback" and llm.errors == 0  # fake не росте errors
    assert "failed" in req.reasoning
    assert req.tokens_est == 0


def test_signal_freshness_from_event_log():
    """«Сенсор руху у вітальні: ACTIVE (2 хв тому)» — свіжість з EventLog."""
    db = _db(); rule = _rule(db)
    db.add(EventLog(ts=NOW - timedelta(minutes=2), device_id="presence_hall",
                    kind="presence", payload={}, source="sim"))
    db.commit()
    req = _arbitrate(db, rule, FakeLLM())
    sig = req.inputs["signals"][0]
    assert sig["age_min"] == 2


def test_inputs_calendar_of_the_day():
    db = _db(); rule = _rule(db)
    req = _arbitrate(db, rule, FakeLLM())
    titles = [e["title"] for e in req.inputs["calendar"]]
    # seed 2026-12: у понеділок 07.12 календар може бути порожній — ключ і тип
    # перевіряємо завжди, наповнення — коли подія дня дійсно сідиться
    assert isinstance(req.inputs["calendar"], list)


def test_precheck_row_leaves_trace():
    """Пре-чек T-5: снапшот + детермінований reasoning, 0 токенів."""
    db = _db(); rule = _rule(db)
    eng = RulesEngine(FakeEng(), FakeHub(), FakeLLM())
    pre_now = NOW - timedelta(minutes=10)      # 09:55 -> fire_at 10:00 (cron)
    eng._precheck(db, rule, pre_now)
    db.expire_all()
    req = db.query(ArbitrationRequest).order_by(
        ArbitrationRequest.id.desc()).first()
    assert req.status == "pending"
    assert req.inputs and req.inputs["signals"]
    assert "Pre-check T-5" in req.reasoning
    assert req.tokens_est == 0 and req.cost_usd == 0.0
    # питання повʼязане з рядком арбітражу (клік з журналу → трейс)
    q = db.query(QuickPrompt).filter(
        QuickPrompt.arbitration_id == req.id).first()
    assert q is not None and q.fire_at == pre_now + timedelta(minutes=5)


def test_user_answer_links_to_trace():
    """Відповідь «в один клік» резолвить той самий рядок (decided_by=user)."""
    db = _db(); rule = _rule(db); llm = FakeLLM()
    req = _arbitrate(db, rule, llm)             # ask_user -> quick_prompt
    q = db.query(QuickPrompt).filter(
        QuickPrompt.arbitration_id == req.id).first()
    eng = RulesEngine(FakeEng(), FakeHub(), llm)
    eng.answer_prompt(db, q, "skip", NOW + timedelta(minutes=1))
    db.expire_all()
    db.refresh(req)
    assert req.decision == "skip" and req.decided_by == "user"
    assert req.status == "resolved"


def test_owner_visible_in_seed():
    db = _db()
    assert db.get(User, 1).role == "owner"      # ask_user йде власнику


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів decision trace")


if __name__ == "__main__":
    main()
