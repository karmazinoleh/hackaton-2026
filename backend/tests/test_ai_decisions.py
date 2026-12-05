"""Юніт-тести R15 (журнал рішень ШІ, in-memory SQLite, без LLM). Див. FEATURES R15.

Покриває: збіжність лічильника з таблицями-джерелами за період ·
фільтр days · фільтр type · by_decider · RBAC module:ai (Аліса 200, Марк 403).

Запуск:  cd backend && .venv/bin/python -m tests.test_ai_decisions
"""
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app import seed as seed_mod
from app.ai.decisions import collect
from app.models import (ArbitrationRequest, Base, CalendarProposal,
                        ChatMessage, DailySummary, HabitProposal, Mood, Rule,
                        RuleProposal, User)
from app.security.rbac import has_perm

NOW = datetime(2026, 12, 7, 12, 0)          # понеділок


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    seed_mod.seed_all(db)
    return db


def _seed_decisions(db: Session, old_ts: datetime) -> None:
    """По одному рядку кожного типу в періоді + один застарілий арбітраж."""
    rule = db.query(Rule).first()
    db.add(ArbitrationRequest(ts=NOW, rule_id=rule.id, expected={"presence_hall": "away"},
                              observed={"presence_hall": "home"}, decision="delay",
                              reason="Someone is home", decided_by="ai",
                              status="resolved", tokens=142))
    db.add(ArbitrationRequest(ts=old_ts, rule_id=rule.id, expected={}, observed={},
                              decision="execute", decided_by="user", tokens=0))
    db.add(RuleProposal(user_id=1, created=NOW, kind="mode", name="Evening cozy mode",
                        operations=[{"op": "create", "rule": {"name": "x"}}],
                        status="pending", tokens=0))
    db.add(HabitProposal(created=NOW, pattern={"sequence": [
        {"device": "light_kitchen", "action": "turn_off"}], "streak": 3},
        explanation="Turns off the kitchen light", confidence=0.8,
        suggested_rule={}, status="accepted", tokens=57))
    db.add(CalendarProposal(event_id=1, created=NOW, explanation="You may be away",
                            proposed_rule={"name": "Out for the Evening"},
                            status="pending", tokens=88))
    db.add(ChatMessage(user_id=1, ts=NOW, role="assistant", content="Done.",
                       tool_calls=[{"tool": "control_device", "args": {}}],
                       tokens=210))
    db.add(Mood(name="AI mood", icon="✨", description="d", items=[{"slot": "lights"}],
                origin="ai", created_by=1, created=NOW, tokens=95))
    db.add(DailySummary(date="2026-12-07", created=NOW, digest={},
                        summary_text="Quiet day.", tokens_spent=310))
    db.commit()


def _counts_in_period(db: Session, since: datetime) -> dict:
    return {
        "arbitrator": db.query(ArbitrationRequest)
            .filter(ArbitrationRequest.ts >= since).count(),
        "proposals": (db.query(RuleProposal).filter(RuleProposal.created >= since).count()
                      + db.query(HabitProposal).filter(HabitProposal.created >= since).count()
                      + db.query(CalendarProposal).filter(CalendarProposal.created >= since).count()),
        "generations": (db.query(ChatMessage)
                        .filter(ChatMessage.ts >= since, ChatMessage.role == "assistant",
                                ChatMessage.tool_calls.isnot(None)).count()
                        + db.query(Mood).filter(Mood.created >= since, Mood.origin == "ai").count()
                        + db.query(DailySummary).filter(DailySummary.created >= since).count()),
    }


def test_reconciliation_with_source_tables():
    """Сума лічильника = count рядків у arbitration_requests + proposals (+ генерації)."""
    db = _db()
    _seed_decisions(db, old_ts=NOW - timedelta(days=20))
    out = collect(db, NOW, days=7)
    src = _counts_in_period(db, NOW - timedelta(days=7))
    assert out["counter"]["by_type"]["arbitrator"] == src["arbitrator"], out["counter"]
    assert out["counter"]["by_type"]["proposal"] == src["proposals"], out["counter"]
    assert out["counter"]["by_type"]["generation"] == src["generations"], out["counter"]
    assert out["counter"]["total"] == sum(src.values())
    # AC issue #30: арбітраж + пропозиції сходяться з таблицями
    assert (out["counter"]["by_type"]["arbitrator"]
            + out["counter"]["by_type"]["proposal"]
            == src["arbitrator"] + src["proposals"])


def test_days_filter_and_tokens():
    """Застарілий рядок (>7 днів) не потрапляє; токени сумуються per-рішення."""
    db = _db()
    _seed_decisions(db, old_ts=NOW - timedelta(days=20))
    out = collect(db, NOW, days=7)
    assert out["counter"]["total"] == 7                     # 8 рядків, 1 застарілий
    assert out["counter"]["tokens"] == 142 + 57 + 88 + 210 + 95 + 310
    assert all(e["ts"] >= NOW - timedelta(days=7) for e in out["decisions"])

    week30 = collect(db, NOW, days=30)
    assert week30["counter"]["total"] == 8                  # старий арбітраж повернувся


def test_by_decider_and_chat_filter():
    """M — «з них з AI»: user/fallback/default рахуються окремо; текстові ходи чату — не рішення."""
    db = _db()
    rule = db.query(Rule).first()
    db.add(ArbitrationRequest(ts=NOW, rule_id=rule.id, expected={}, observed={},
                              decision="execute", decided_by="user", tokens=0))
    db.add(ChatMessage(user_id=1, ts=NOW, role="assistant", content="Done.",
                       tool_calls=[{"tool": "control_device", "args": {}}],
                       tokens=50))
    db.add(ChatMessage(user_id=1, ts=NOW, role="assistant", content="Just a reply.",
                       tool_calls=None, tokens=50))
    db.commit()
    out = collect(db, NOW, days=7)
    d = out["counter"]["by_decider"]
    assert d.get("ai", 0) == out["counter"]["ai"]
    assert d.get("user") == 1                                # єдиний user-арбітраж у сиді
    assert "ai" in d or out["counter"]["ai"] == 0
    chat_rows = [e for e in out["decisions"]
                 if e["type"] == "generation" and e["subtype"] == "chat"]
    assert len(chat_rows) == 1 and chat_rows[0]["outcome"] == "1 tool call(s)"


def test_type_filter():
    db = _db()
    _seed_decisions(db, old_ts=NOW - timedelta(days=20))
    out = collect(db, NOW, days=7, kind="arbitrator")
    assert all(e["type"] == "arbitrator" for e in out["decisions"])
    assert out["counter"]["total"] == out["counter"]["by_type"]["arbitrator"]


# ---------- RBAC module:ai ----------

def test_rbac_ai_module():
    db = _db()
    oleg, alice, mark = (db.get(User, i) for i in (1, 2, 3))
    assert has_perm(db, oleg.id, "module:ai", "read")      # owner '*'
    assert has_perm(db, alice.id, "module:ai", "read")     # member-пресет містить module:ai
    assert not has_perm(db, mark.id, "module:ai", "read")  # гість — 403
    # і це не дає доступу до фінансів
    assert not has_perm(db, alice.id, "module:finance", "read")


if __name__ == "__main__":
    import traceback
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except Exception:
            traceback.print_exc()
            raise SystemExit(1)
    print(f"OK: {len(fns)} tests")
