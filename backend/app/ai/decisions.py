"""R15: журнал рішень ШІ — єдиний зріз по всіх джерелах.

«Invisible AI» має бути рахованним: скільки рішень ухвалив ШІ, які саме і скільки
токенів вони коштували. Нових таблиць НЕ створюємо — агрегуємо те, що вже пише
система (дані в БД = правда):

  arbitrator  <- arbitration_requests      (арбітр, пре-чек; decided_by ai|user|fallback)
  proposal    <- rule_proposals (чат-режими) · habit_proposals (майнер звич)
                                             · calendar_proposals (події календаря)
  generation  <- chat_messages (assistant-ходи з tool_calls) · moods (origin='ai')
                                             · daily_summaries (дайджест дня)

Токени на рядок — колонка tokens (дельта llm.tokens_est у момент рішення),
fallback-рядки = 0. Тест збіжності: сума по типу в collect() == count(*) у
таблиці-джерелі за той самий період.
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..models import (AccessKey, ArbitrationRequest, CalendarProposal,
                      ChatMessage, DailySummary, HabitProposal, Mood, Rule,
                      RuleProposal, User)

LIMIT = 200          # максимальна довжина журналу відповіді
# system (N3): детерміновані самозвані рішення системи без LLM — поки що
# лише самознищення access-ключів за таймером (decided_by="system", tokens=0)
TYPES = ("arbitrator", "proposal", "generation", "system")


def _truncate(s: str | None, n: int = 160) -> str:
    s = s or ""
    return s if len(s) <= n else s[:n - 1] + "…"


def _entry(ts, etype: str, subtype: str, title: str, input_, outcome: str,
           tokens: int, decided_by: str, ref_id) -> dict:
    return {"ts": ts, "type": etype, "subtype": subtype, "title": _truncate(title),
            "input": input_, "outcome": outcome, "tokens": int(tokens or 0),
            "decided_by": decided_by, "ref_id": ref_id}


def _rule_names(db: Session, rule_ids: list[str]) -> dict[str, str]:
    if not rule_ids:
        return {}
    rows = db.query(Rule).filter(Rule.id.in_(rule_ids)).all()
    return {r.id: r.name for r in rows}


def _since(db: Session, cls, column, since):
    return (db.query(cls).filter(column >= since).all(), column)


def collect(db: Session, now: datetime, days: int = 7,
            kind: str | None = None) -> dict:
    """Агрегат рішень ШІ за останні `days` днів віртуального часу.

    kind — фільтр журналу за типом (arbitrator|proposal|generation), None = всі.
    Лічильник = все з журналу; збіжність по типах перевіряється тестом.
    """
    since = now - timedelta(days=days)
    entries: list[dict] = []

    # ---------- арбітр / пре-чек ----------
    if kind in (None, "arbitrator"):
        reqs = (db.query(ArbitrationRequest)
                .filter(ArbitrationRequest.ts >= since).all())
        names = _rule_names(db, {r.rule_id for r in reqs})
        for r in reqs:
            decision = r.decision or "pending"
            entries.append(_entry(
                r.ts, "arbitrator", "arbitration",
                f"Arbitration: rule “{names.get(r.rule_id, r.rule_id)}”",
                {"expected": r.expected, "observed": r.observed},
                decision, r.tokens, r.decided_by or "ai", r.id))

    # ---------- пропозиції (чат / звича / календар) ----------
    if kind in (None, "proposal"):
        for p in db.query(RuleProposal).filter(RuleProposal.created >= since).all():
            ops = p.operations or []
            summary = [{"op": o.get("op"),
                        "rule": (o.get("rule") or {}).get("name")
                                if o.get("op") == "create" else o.get("rule_id")}
                       for o in ops]
            entries.append(_entry(
                p.created, "proposal", f"chat:{p.kind}",
                f"Mode Builder proposal: “{p.name}”",
                {"operations": summary, "user_id": p.user_id},
                p.status, p.tokens, "ai", p.id))
        for p in db.query(HabitProposal).filter(HabitProposal.created >= since).all():
            seq = (p.pattern or {}).get("sequence") or []
            entries.append(_entry(
                p.created, "proposal", "habit",
                f"Habit proposal: {_truncate(p.explanation, 80)}",
                {"sequence": [f"{s.get('device')}.{s.get('action')}" for s in seq],
                 "streak": (p.pattern or {}).get("streak")},
                p.status, p.tokens, "ai", p.id))
        for p in (db.query(CalendarProposal)
                  .filter(CalendarProposal.created >= since).all()):
            draft = p.proposed_rule or {}
            entries.append(_entry(
                p.created, "proposal", "calendar",
                f"Calendar proposal: “{draft.get('name', 'override')}”",
                {"explanation": p.explanation, "validity": draft.get("validity")},
                p.status, p.tokens, "ai", p.id))

    # ---------- генерації (чат-тули / настрої / дайджест) ----------
    if kind in (None, "generation"):
        chats = (db.query(ChatMessage)
                 .filter(ChatMessage.ts >= since, ChatMessage.role == "assistant").all())
        for m in chats:
            calls = m.tool_calls or []
            if not calls:      # текстова відповідь без інструментів — не рішення
                continue
            entries.append(_entry(
                m.ts, "generation", "chat",
                f"Chat decision: {_truncate(m.content, 80)}",
                {"tool_calls": [{"tool": c.get("tool"), "args": c.get("args")}
                                for c in calls], "user_id": m.user_id},
                f"{len(calls)} tool call(s)", m.tokens, "ai", m.id))
        for m in db.query(Mood).filter(Mood.created >= since,
                                       Mood.origin == "ai").all():
            entries.append(_entry(
                m.created, "generation", "mood",
                f"Mood generated: “{m.name}”",
                {"items": [i.get("slot") for i in (m.items or [])],
                 "description": m.description},
                "created", m.tokens, "ai", m.id))
        for s in db.query(DailySummary).filter(DailySummary.created >= since).all():
            entries.append(_entry(
                s.created, "generation", "digest",
                f"Daily summary {s.date}",
                {"digest": s.digest},
                _truncate(s.summary_text, 200), s.tokens_spent, "ai", s.id))
    # (digest: tokens_spent зберігається в щоденній таблиці — R15 переюзує її)

    # ---------- system (N3): самознищення access-ключів за таймером ----------
    if kind in (None, "system"):
        users = {u.id: u.display_name for u in db.query(User).all()}
        for k in (db.query(AccessKey)
                  .filter(AccessKey.expired_at.isnot(None),
                          AccessKey.expired_at >= since).all()):
            entries.append(_entry(
                k.expired_at, "system", "key_expired",
                f"Guest access key self-destructed: “{users.get(k.user_id, '?')}”",
                {"profile": users.get(k.user_id, "?"),
                 "valid_from": k.valid_from.isoformat() if k.valid_from else None,
                 "valid_until": k.valid_until.isoformat() if k.valid_until else None,
                 "key_hint": f"…{k.key_hint}"},
                "key annulled (window over); live sessions die on next request",
                0, "system", k.id))

    entries.sort(key=lambda e: e["ts"], reverse=True)
    shown = entries[:LIMIT]

    by_type = {t: 0 for t in TYPES}
    by_decider: dict[str, int] = {}
    for e in entries:
        by_type[e["type"]] += 1
        by_decider[e["decided_by"]] = by_decider.get(e["decided_by"], 0) + 1
    return {
        "period": {"from": since.isoformat(), "to": now.isoformat(), "days": days},
        "counter": {"total": len(entries), "by_type": by_type,
                    "by_decider": by_decider,
                    "ai": by_decider.get("ai", 0),
                    "tokens": sum(e["tokens"] for e in entries)},
        "decisions": shown,
    }
