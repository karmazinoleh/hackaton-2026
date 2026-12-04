"""Habit Miner: статистика (чистий Python) -> короткий LLM-виклик -> пропозиція.

Етап 1 (0 токенів): n-грами дій у вікнах +-20 хв, support >= 3 днів.
Етап 2 (1 виклик): LLM перетворює кандидата на людське пояснення + чернетку правила
(RuleDraft) -> проходить validator.py при прийнятті в UI.
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..models import EventLog, HabitProposal
from ..rules.validator import fill_action_defaults
from .digest import build_digest
from .schemas import HabitSuggestion


def mine_candidates(db: Session, days: int = 14) -> list[dict]:
    since = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) \
        - timedelta(days=days)
    events = (db.query(EventLog)
              .filter(EventLog.ts >= since, EventLog.kind == "action",
                      EventLog.source.in_(("sim", "user")))
              .order_by(EventLog.ts).all())
    # послідовності на день
    by_day: dict[str, list] = {}
    for e in events:
        key = e.ts.date().isoformat()
        by_day.setdefault(key, []).append(
            (e.ts.hour * 60 + e.ts.minute, e.device_id, e.payload.get("action")))
    seqs = [sorted(v) for v in by_day.values() if v]
    # n-грами (len 2..4) з вікном 60 хв
    from collections import Counter
    counter: Counter = Counter()
    for seq in seqs:
        for n in (2, 3, 4):
            for i in range(len(seq) - n + 1):
                window = seq[i:i + n]
                if window[-1][0] - window[0][0] > 60:
                    continue
                gram = tuple((m // 30, d, a) for m, d, a in window)  # бакет по 30 хв
                counter[gram] += 1
    out = []
    for gram, support in counter.most_common(30):
        if support < 3:
            continue
        out.append({
            "bucket_start_min": gram[0][0] * 30,
            "approx_time": f"{gram[0][0] * 30 // 60:02d}:{gram[0][0] * 30 % 60:02d}",
            "sequence": [{"device": d, "action": a} for _, d, a in gram],
            "support_days": support,
        })
        if len(out) >= 5:
            break
    return out


def run_daily_mining(db: Session, llm, now: datetime) -> list[int]:
    """Вечірній job: дайджест дня + пошук звич -> HabitProposal (pending)."""
    created: list[int] = []
    digest = build_digest(db, now)
    candidates = mine_candidates(db)
    for cand in candidates:
        dev_list = ", ".join(f"{s['device']}.{s['action']}" for s in cand["sequence"])
        if llm and llm.available:
            try:
                sug: HabitSuggestion = llm.generate_json(
                    f"Знайдено повторювану послідовність у розумному домі: {dev_list} "
                    f"о {cand['approx_time']}, повторювалась {cand['support_days']} днів. "
                    "Сформулюй пояснення звички українською та запропонуй правило-автоматизацію. "
                    f"Чернетка правила має посилатись лише на ці дії: {cand['sequence']}. "
                    'JSON: {"explanation":"...","confidence":0.9,"rule":{"name":"...",'
                    '"type":"mandatory|dynamic","trigger":{"kind":"time","cron":"M H * * *"},'
                    '"actions":[{"device":"...","action":"...","params":{}}],'
                    '"context_guard":null,"explanation":"..."}}\nЛише JSON.',
                    HabitSuggestion)
                explanation, rule_draft = sug.explanation, sug.rule.model_dump()
                confidence = sug.confidence
            except Exception:
                continue
        else:
            explanation = (f"Повторювана послідовність: {dev_list} "
                           f"о {cand['approx_time']} ({cand['support_days']} днів).")
            rule_draft = _deterministic_draft(cand)
            confidence = min(0.9, cand["support_days"] / 7)
        rule_draft["actions"] = fill_action_defaults(db, rule_draft.get("actions", []))
        db.add(HabitProposal(
            created=now, pattern=cand, explanation=explanation, confidence=confidence,
            source_days=cand["support_days"], suggested_rule=rule_draft, status="pending"))
        db.flush()
        created.append(db.query(HabitProposal).order_by(HabitProposal.id.desc()).first().id)
    db.commit()
    return created


def _deterministic_draft(cand: dict) -> dict:
    m = cand["bucket_start_min"]
    cron = f"{m % 60} {m // 60} * * 1-5" if cand["sequence"] else "0 6 * * *"
    return {
        "name": f"Звича {cand['approx_time']}",
        "type": "dynamic",
        "trigger": {"kind": "time", "cron": cron},
        "conditions": [],
        "actions": [{"device": s["device"], "action": s["action"], "params": {}}
                    for s in cand["sequence"][:3]],
        "context_guard": None,
        "explanation": "Автознайдена звича (детерміністична чернетка).",
    }
