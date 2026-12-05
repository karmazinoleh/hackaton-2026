"""Habit Miner: статистика (чистий Python) -> короткий LLM-виклик -> пропозиція.

Етап 1 (0 токенів): n-грами дій (1..4), увесь грам вписується у 15 хв (правило
спрацює «разом»). Jitter симулятора ±5 хв може переходити межу бакета, тому
сусідні бакети одного патерну зливаються в кластер; канонічний бакет — той, що
охоплює найбільше днів. Патерн стає кандидатом лише коли траплявся СТРОГО
ПОСПІД (за календарем) >= MIN_STREAK діб і ще активний (останнє спостереження
не старше за вчора). Клас будні/вихідні/щодня визначає день тижня у cron.

Етап 2 (<=1 LLM-виклик на кандидата): людське пояснення + чернетка правила
(RuleDraft) -> при прийнятті проходить validator.py. LLM недоступний або
повернув сміття -> детермінована чернетка (фічі не ламається).

Анти-дублікати (усі детерміновані):
  * активне правило з тими самими діями у +-30 хв -> патерн вже автоматизовано;
  * pending-пропозиція з тим самим pattern_key -> оновлюємо streak/confidence,
    нову картку не створюємо;
  * rejected -> кулдаун REJECT_COOLDOWN_DAYS діб (за віртуальним часом),
    повторна пропозиція з confidence <= 0.5.
"""
from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from ..models import EventLog, HabitProposal, Rule
from ..prefs import use_llm_descriptions
from ..rules.validator import fill_action_defaults
from ..humanize import actions_human
from .schemas import HabitSuggestion

BUCKET_MIN = 15              # гранулярність часу патерну
GRAM_SPAN_MAX = 15           # дії грама виконуються правилом «разом»
NGRAM_SIZES = (1, 2, 3, 4)
WINDOW_DAYS = 14             # глибина пошуку
MIN_STREAK = 3               # «строго підряд» N діб
FRESH_DAYS = 1               # звича ще жива, якщо останній день <= вчора
MERGE_BUCKET_GAP = 2         # сусідні бакети <= 2 зливаються (jitter +-5 хв)
RULE_TIME_TOL_MIN = 30       # «вже автоматизовано»: той самий час +-N хв
REJECT_COOLDOWN_DAYS = 7     # скільки діб не нагадувати про відхилену звичу
MAX_PROPOSALS = 5


def _day_class(d: date) -> str:
    return "weekend" if d.weekday() >= 5 else "weekday"


def _class_label(days: list[date]) -> str:
    cls = {_day_class(d) for d in days}
    if cls == {"weekday"}:
        return "weekday"
    if cls == {"weekend"}:
        return "weekend"
    return "mixed"


def _cron(cand: dict) -> str:
    """Чернетка тригера строго з даних: час з канонічного бакета, день тижня
    з класу спостережених днів."""
    m = cand["bucket_start_min"]
    dow = {"weekday": "1-5", "weekend": "6,0"}.get(cand["day_class"], "*")
    return f"{m % 60} {m // 60} * * {dow}"


def _cron_minute(cron: str) -> int | None:
    """Хвилина доби з простого cron 'M H * * D'. Списки/діапазони -> None."""
    parts = cron.split()
    if len(parts) != 5:
        return None
    try:
        return int(parts[1]) * 60 + int(parts[0])
    except ValueError:
        return None


def _contiguous(small: list, big: list) -> bool:
    """small — підряд-підпослідовність big (рівність входить)."""
    if not small or len(small) > len(big):
        return False
    return any(big[i:i + len(small)] == small
               for i in range(len(big) - len(small) + 1))


def _covered_by_rule(db: Session, sequence: list[dict], bucket_min: int) -> bool:
    """Патерн (АБО його частина) вже автоматизований активним правилом:
    ті самі дії в довільному порядку, або кандидат є підряд-підпослідовністю
    дій правила (4-граму прийнято -> її 3-грами окремих карток не отримують)."""
    acts = [(s["device"], s["action"]) for s in sequence]
    sorted_acts = sorted(acts)
    for r in db.query(Rule).filter(Rule.is_active.is_(True)).all():
        if (r.trigger or {}).get("kind") != "time":
            continue
        t = _cron_minute(r.trigger.get("cron", ""))
        if t is None:
            continue
        r_acts = [(a.get("device"), a.get("action")) for a in (r.actions or [])]
        if not _contiguous(acts, r_acts) and sorted(r_acts) != sorted_acts:
            continue
        diff = abs(t - bucket_min)
        if min(diff, 1440 - diff) <= RULE_TIME_TOL_MIN:
            return True
    return False


def _clusters(day_buckets: dict[date, set[int]]) -> list[tuple[set[date], int]]:
    """Сусідні бакети одного патерну (jitter +-5 хв переходить межу 15 хв)
    зливаємо в кластер. Канонічний бакет — з найбільшою кількістю днів
    (нічия -> менший бакет, детермінізм)."""
    all_buckets = sorted({b for s in day_buckets.values() for b in s})
    groups: list[list[int]] = []
    for b in all_buckets:
        if groups and b - groups[-1][-1] > MERGE_BUCKET_GAP:
            groups.append([])
        elif not groups:
            groups.append([])
        groups[-1].append(b)
    result = []
    for grp in groups:
        days: set[date] = set()
        for d, bs in day_buckets.items():
            if bs & set(grp):
                days.add(d)
        canonical = max(
            grp,
            key=lambda b: (len([d for d, bs in day_buckets.items() if b in bs]), -b))
        result.append((days, canonical))
    return result


def _trailing_streak(ds: list[date]) -> int:
    """Довжина хвоста строго послідовних календарних днів."""
    streak, cur = 1, ds[-1]
    for d in reversed(ds[:-1]):
        if (cur - d).days != 1:
            break
        streak += 1
        cur = d
    return streak


def _contained_in(cand: dict, kept: dict) -> bool:
    """Кандидат — підпослідовність (підряд) більшого патерну з тим самим часом:
    світло зранку вже входить у «ранковий ритуал», окремої картки не треба."""
    if abs(cand["bucket_start_min"] - kept["bucket_start_min"]) > MERGE_BUCKET_GAP * BUCKET_MIN:
        return False
    big = [(s["device"], s["action"]) for s in kept["sequence"]]
    small = [(s["device"], s["action"]) for s in cand["sequence"]]
    if len(small) >= len(big):
        return False
    return _contiguous(small, big)


def mine_candidates(db: Session, now: datetime, days: int = WINDOW_DAYS) -> list[dict]:
    """Детермінований етап: event_log -> кандидати-звича (0 токенів).

    Лише «руки» користувача (source sim/user, симулятор = мешканці демо-дому);
    дії правил/оптимізатора виключені — автоматизоване звичою не є.
    """
    since = (now - timedelta(days=days)).replace(hour=0, minute=0,
                                                 second=0, microsecond=0)
    events = (db.query(EventLog)
              .filter(EventLog.ts >= since, EventLog.ts < now,
                      EventLog.kind == "action",
                      EventLog.source.in_(("sim", "user")))
              .order_by(EventLog.ts).all())
    by_day: dict[date, list[tuple[int, str, str]]] = {}
    for e in events:
        action = e.payload.get("action")
        if not action:
            continue
        by_day.setdefault(e.ts.date(), []).append(
            (e.ts.hour * 60 + e.ts.minute, e.device_id, action))
    occ: dict[tuple, dict[date, set[int]]] = {}
    for day, seq in by_day.items():
        seq.sort()
        for n in NGRAM_SIZES:
            for i in range(len(seq) - n + 1):
                w = seq[i:i + n]
                if w[-1][0] - w[0][0] > GRAM_SPAN_MAX:
                    continue
                key = tuple((d, a) for _, d, a in w)
                occ.setdefault(key, {}).setdefault(day, set()).add(
                    w[0][0] // BUCKET_MIN)

    today = now.date()
    out: list[dict] = []
    for key, day_buckets in occ.items():
        for days_set, bucket in _clusters(day_buckets):
            ds = sorted(days_set)
            if not ds or (today - ds[-1]).days > FRESH_DAYS:
                continue            # звича згасла — не пропонуємо
            streak = _trailing_streak(ds)
            if streak < MIN_STREAK:
                continue
            start = bucket * BUCKET_MIN
            out.append({
                "pattern_key": f"{_class_label(ds)}|{bucket}|"
                                + "->".join(f"{d}.{a}" for d, a in key),
                "day_class": _class_label(ds),
                "bucket_start_min": start,
                "approx_time": f"{start // 60:02d}:{start % 60:02d}",
                "sequence": [{"device": d, "action": a} for d, a in key],
                "days": [d.isoformat() for d in ds],
                "streak": streak,
            })
    out.sort(key=lambda c: (c["streak"], len(c["sequence"])), reverse=True)
    kept: list[dict] = []
    for c in out:
        if _covered_by_rule(db, c["sequence"], c["bucket_start_min"]):
            continue
        if any(_contained_in(c, k) for k in kept):
            continue
        kept.append(c)
        if len(kept) >= MAX_PROPOSALS:
            break
    return kept


def _det_confidence(cand: dict) -> float:
    return round(min(0.95, 0.55 + 0.08 * cand["streak"]), 2)


# Фіксований стиль пояснень звича (R14 UX, за вибором власника): усі картки
# звучать однаково. LLM дає лише observation/routine, кінцеве речення
# компонує детермінована компоновка нижче — стиль не залежить від моделі.
STYLE_TAIL = ("This looks like {routine}, so we suggest automating it to save "
              "you a tap. You can adjust or disable this anytime.")


def _det_observation(db: Session, cand: dict) -> str:
    """«Що помітили» з самих даних — фолбек, коли модель не дала частини."""
    acts = actions_human(db, cand["sequence"])
    when = {"weekday": "on weekdays", "weekend": "on weekends"}.get(
        cand["day_class"], "every day")
    return (f"{acts} has been happening at {cand['approx_time']} {when}, "
            f"for the past {cand['streak']} days")


def _styled_explanation(db: Session, cand: dict,
                        observation: str = "", routine: str = "") -> str:
    obs = (observation or "").strip().rstrip(".").strip()
    r = (routine or "").strip() or "a regular routine"
    if not obs:
        obs = _det_observation(db, cand)
    return f"We noticed that {obs}. " + STYLE_TAIL.format(routine=r)


def _fallback_explanation(db: Session, cand: dict) -> str:
    # R14: людські назви (display name з БД + лейбл дії), не сирі id
    acts = actions_human(db, cand["sequence"])
    when = {"weekday": "on weekdays", "weekend": "on weekends"}.get(
        cand["day_class"], "every day")
    return (f"You regularly perform: {acts} at {cand['approx_time']} "
            f"{when}, for {cand['streak']} consecutive days.")


def _deterministic_draft(db: Session, cand: dict) -> dict:
    return {
        "name": f"Habit: {actions_human(db, cand['sequence'])} at "
                f"{cand['approx_time']}",
        "type": "dynamic",
        "trigger": {"kind": "time", "cron": _cron(cand)},
        "conditions": [],
        "actions": [{"device": s["device"], "action": s["action"], "params": {}}
                    for s in cand["sequence"]],
        "context_guard": None,
        "explanation": _fallback_explanation(db, cand),
    }


def _compose(llm, cand: dict, db: Session) -> tuple[str, float, dict, int]:
    """(<=1) LLM-виклик: пояснення + чернетка. Будь-яка помилка -> fallback.

    Гейт налаштувань дому (prefs.use_llm_descriptions): вимкнено -> одразу
    детермінована гілка, 0 токенів."""
    if llm and llm.available and use_llm_descriptions(db):
        try:
            dev_list = ", ".join(f"{s['device']}.{s['action']}" for s in cand["sequence"])
            when = {"weekday": "weekdays", "weekend": "weekends"}.get(
                cand["day_class"], "weekdays and weekends")
            before = llm.tokens_est
            sug: HabitSuggestion = llm.generate_json(
                f"The smart home detected a recurring resident action: {dev_list} "
                f"at {cand['approx_time']} ({when}), for {cand['streak']} consecutive days. "
                "Fill in the parts of a FIXED-STYLE habit explanation so every card "
                "sounds the same. "
                "observation: ONE short sentence about what you noticed, in human "
                "device names, mentioning when and for how long, NO trailing period "
                '- e.g. "the bathroom, kitchen, and living room lights, along with '
                'the TV plug, have been turned off at 23:00 on both weekdays and '
                'weekends, for the past 3 days". '
                'routine: a short noun phrase like "a regular bedtime routine". '
                "Then propose an automation rule. "
                f"The trigger must be exactly: {{\"kind\": \"time\", "
                f"\"cron\": \"{_cron(cand)}\"}}. "
                f"Actions must come only from this list: {cand['sequence']}. "
                'JSON: {"observation":"...","routine":"...","explanation":"...",'
                '"confidence":0.8,'
                '"rule":{"name":"...","type":"mandatory|dynamic",'
                '"trigger":{"kind":"time","cron":"..."},'
                '"actions":[{"device":"...","action":"...","params":{}}],'
                '"context_guard":null,"explanation":"..."}}\nReturn JSON only.',
                HabitSuggestion)
            rule_draft = sug.rule.model_dump()
            # час і день тижня — тільки з даних, LLM їх не зсуває
            rule_draft["trigger"] = {"kind": "time", "cron": _cron(cand)}
            # фіксований стиль: частини моделі -> один шаблон (без частин — з даних)
            explanation = _styled_explanation(db, cand, sug.observation, sug.routine)
            rule_draft["explanation"] = explanation
            return explanation, sug.confidence, rule_draft, \
                llm.tokens_est - before   # R15: ціна складання пропозиції
        except Exception:
            pass    # LLM офлайн / повернув сміття -> детермінований fallback
    return (_fallback_explanation(db, cand), _det_confidence(cand),
            _deterministic_draft(db, cand), 0)


def _refresh_pending(p: HabitProposal, cand: dict) -> None:
    """Звича триває: нарощуємо streak/confidence, нову картку не плодимо."""
    if len(cand["days"]) > len(p.source_days or []):
        p.source_days = cand["days"]
        p.pattern = cand
        p.day_class = cand["day_class"]
        p.confidence = max(p.confidence or 0.0, _det_confidence(cand))
        # канонічний бакет міг зсунутись — час у чернетці тримаємо актуальним
        if isinstance(p.suggested_rule, dict):
            p.suggested_rule["trigger"] = {"kind": "time", "cron": _cron(cand)}


def run_daily_mining(db: Session, llm, now: datetime) -> list[int]:
    """Вечірній job (23:00 за віртуальним часом): пошук звич -> HabitProposal."""
    created: list[int] = []
    for cand in mine_candidates(db, now):
        existing = (db.query(HabitProposal)
                    .filter(HabitProposal.pattern_key == cand["pattern_key"])
                    .order_by(HabitProposal.id.desc()).first())
        if existing:
            if existing.status == "accepted":
                continue          # вже живе як правило (страховка до фільтра по rules)
            if existing.status == "pending":
                _refresh_pending(existing, cand)
                continue
            if existing.status == "rejected" and existing.rejected_at is not None:
                if now - existing.rejected_at < timedelta(days=REJECT_COOLDOWN_DAYS):
                    continue    # кулдаун: не нагадуємо N діб
        explanation, confidence, rule_draft, tokens = _compose(llm, cand, db)
        if existing and existing.status == "rejected":
            confidence = min(confidence, 0.5)   # повторна спроба після відхилення
        rule_draft["actions"] = fill_action_defaults(db, rule_draft.get("actions", []))
        p = HabitProposal(
            created=now, pattern=cand, explanation=explanation, confidence=confidence,
            source_days=cand["days"], suggested_rule=rule_draft, status="pending",
            pattern_key=cand["pattern_key"], day_class=cand["day_class"], tokens=tokens)
        db.add(p)
        db.flush()
        created.append(p.id)
    db.commit()
    return created
