"""E2 Mode Builder: операції пропозицій над правилами (validate + apply).

Єдиний шлях у БД для пакетів з чату: validate_operations() перевіряє ВСІ
операції до будь-якого запису (транзакційність), apply_operations()
застосовує вже перевірений пакет. Проміжних станів нема: або всі операції
валідні, або користувач бачить VALIDATION_FAILED і дім не змінюється.

Операції (контракт з LLM і модалки):
  {"op": "create", "rule": {name, type, trigger, conditions?, actions,
                            context_guard?, validity?, explanation?}}
  {"op": "update", "rule_id": "...", "changes": {trigger?, actions?, validity?,
                                                  name?, conditions?,
                                                  context_guard?, explanation?}}
"""
import re
import uuid

from sqlalchemy.orm import Session

from ..models import Rule, User
from .learning import learn_guard
from .validator import fill_action_defaults, validate_rule

CONTENT_FIELDS = ("name", "trigger", "conditions", "actions",
                  "context_guard", "validity", "explanation")


def merged_rule_dict(rule: Rule, changes: dict) -> dict:
    """Зміни поверх поточного правила -> повний чернетку-словник для валідатора."""
    return {
        "name": changes.get("name", rule.name),
        "type": rule.type,
        "trigger": changes.get("trigger", rule.trigger or {}),
        "conditions": changes.get("conditions", rule.conditions or []),
        "actions": changes.get("actions", rule.actions or []),
        "context_guard": changes.get("context_guard", rule.context_guard),
        "validity": changes.get("validity", rule.validity),
        "explanation": changes.get("explanation", rule.explanation),
    }


def _clean_outcome(o) -> dict | None:
    """Необовʼязкові метадані операції для UI модалки (E2): КОЛИ РЕЗУЛЬТАТ
    буде готовий користувачу (ready_at) — не плутати з часом спрацювання
    правила (trigger). Заповнює LLM у propose_mode; UI показує ready_at
    великим акцентом, а час тригера — другим рядком.
    """
    if not isinstance(o, dict) or not o.get("ready_at"):
        return None
    ra = str(o["ready_at"]).strip()
    if not re.match(r"^\d{1,2}:\d{2}$", ra):
        return None
    return {"ready_at": ra, "goal": str(o.get("goal", ""))[:120]}


def fixup_heat_triggers(db: Session, rt, normalized: list[dict]) -> None:
    """Оптимізатор замість інтуїції LLM (E2): операції, що гріють до цілі до
    outcome.ready_at, переплановуються КАНОНІЧНИМ планувальником (simulate_slots):
      · тригер -> найдешевше ФІЗИЧНО придатне вікно серед тарифних смуг
        поточного плану (дефолт G12d 3-зонний), а не «за годину до душу»;
      · set_target -> heat_end_c з компенсацією остигання (бісекція до 85°C);
      · у explanation/outcome -> чесна вартість + економія проти контрфакту
        «нагрів просто перед попитом».
    LLM знає НАМІР (душ о 19:00, 65°C), фізику і гроші рахує ядро (0 токенів).

    Операції без outcome.ready_at («повернення в eco») не чіпаємо.
    """
    from ..economy.core import slots_from_tariffs
    from ..optimizer.planner import simulate_slots
    from ..optimizer.thermal import heat_with_cooling

    now = rt.clock.now()
    slots = slots_from_tariffs(db)
    for op in normalized:
        if op.get("op") != "create":
            continue        # update-опи — правки користувача, не переплануємо
        outcome = op.get("outcome") or {}
        ready_at = outcome.get("ready_at")
        if not ready_at:
            continue
        rule = op.get("rule") or {}
        acts = rule.get("actions") or []
        heat = next((a for a in acts if a.get("action") == "set_mode"
                     and (a.get("params") or {}).get("mode") in ("eco", "boost")),
                    None)
        if not heat:
            continue
        trig = rule.get("trigger") or {}
        if trig.get("kind") != "time":
            continue
        dev = (getattr(rt.engine, "devices", {}) or {}).get(heat["device"])
        if dev is None or getattr(dev, "type", "") not in ("boiler", "heater"):
            continue
        t_act = next((a for a in acts if a.get("action") == "set_target"), None)
        target = float((t_act or {}).get("params", {}).get("target_c")
                       or dev.state.get("target_c", 55))
        temp_now = float(dev.state.get("temp_c", 32))
        if temp_now >= target:
            continue          # вже готово — нічого готувати заздалегідь
        watts = dev.config.get("watts_" + heat["params"]["mode"])
        if not watts:
            continue
        ambient = rt.engine.ambient(now)
        try:
            rh, rm = (int(x) for x in str(ready_at).split(":"))
        except ValueError:
            continue
        demand_min = rh * 60 + rm

        res = simulate_slots(temp_now, target, dev.config.get("volume_l", 80),
                             float(watts), demand_min, slots, ambient)
        best = res.get("best")
        if not best:
            # нема придатного вікна (або слотів) — честний фолбек: фізика без цін
            req, _ = heat_with_cooling(temp_now, target, ambient,
                                       dev.config.get("volume_l", 80), float(watts))
            start = (demand_min - int(req) - 5) % 1440
            op["outcome"] = {**outcome, "heat_min": int(req)}
        else:
            start = int(best["start_min"]) % 1440
            # дії = як у правилі оптимізатора: ціль з компенсацією + boost
            for a in acts:
                if a.get("action") == "set_target":
                    a["params"] = {**a.get("params", {}),
                                   "target_c": best["heat_end_c"]}
                elif a.get("action") == "set_mode":
                    a["params"] = {**a.get("params", {}), "mode": "boost"}
            saved = res.get("saved_pln")
            if saved is not None and saved > 0:
                money = (res.get("why") or [""])[0]
                rule["explanation"] = f"{money} {res.get('explanation', '')}".strip()[:256]
            else:
                # дешевші смуги фізично не встигають прогрітись до попиту —
                # чесно кажемо, що вікно найдешевше СЕРЕД ПРИДАТНИХ
                saved = None
                rule["explanation"] = (
                    f"Cheapest feasible window is {best['hhmm']} "
                    f"({best['price']:.2f} PLN/kWh): cheaper slots do not have enough "
                    f"time to heat. {res.get('explanation', '')}").strip()[:256]
            op["outcome"] = {**outcome, "heat_min": int(best.get("tau_min", 0)),
                             "cost_pln": best.get("cost_pln"),
                             "saved_pln": saved,
                             "window_start": start}
        fields = str(trig.get("cron", "")).split()
        while len(fields) < 5:
            fields.append("*")
        fields[0], fields[1] = str(start % 60), str(start // 60)
        trig["cron"] = " ".join(fields[:5])
        rule["trigger"] = trig


def validate_operations(db: Session, user: User,
                        operations: list[dict]) -> tuple[bool, list[str], list[dict]]:
    """Валідує пакет операцій (RBAC автора + маніфести + validity).

    Повертає (ok, errors, normalized): normalized містить для create
    дозаповнені дефолтами правила, для update — повний merged-чернетку
    (щоб apply не повторював злиття й не розсинхронізувався з перевіркою).
    """
    errors: list[str] = []
    normalized: list[dict] = []
    if not operations:
        return False, ["operations is empty; there is nothing to propose"], []

    for i, op in enumerate(operations or []):
        pre = f"operations[{i}]"
        if not isinstance(op, dict):
            errors.append(f"{pre}: must be an object")
            continue
        kind = op.get("op")
        if kind == "create":
            draft = dict(op.get("rule") or {})
            draft["actions"] = fill_action_defaults(db, draft.get("actions", []))
            ok, errs = validate_rule(db, draft, user)
            errors.extend(f"{pre}: {e}" for e in errs)
            normalized.append({"op": "create", "rule": draft,
                               "outcome": _clean_outcome(op.get("outcome"))})
        elif kind == "update":
            rid = op.get("rule_id")
            row = db.query(Rule).get(rid) if rid else None
            if not row:
                errors.append(f"{pre}: rule '{rid}' does not exist")
                continue
            changes = op.get("changes") or {}
            if not any(f in changes for f in CONTENT_FIELDS):
                errors.append(f"{pre}.changes is empty; there is nothing to update")
                continue
            merged = merged_rule_dict(row, changes)
            merged["actions"] = fill_action_defaults(db, merged["actions"])
            ok, errs = validate_rule(db, merged, user)
            errors.extend(f"{pre}: {e}" for e in errs)
            # changes зберігаємо в normalized, щоб accept міг пере-злити їх з
            # актуальним станом правила (правило могли змінити між пропозицією
            # і підтвердженням) і повторно валідувати тим самим шляхом
            normalized.append({"op": "update", "rule_id": rid,
                               "name": row.name, "changes": changes,
                               "merged": merged,
                               "outcome": _clean_outcome(op.get("outcome"))})
        else:
            errors.append(f"{pre}.op: create | update")

    return len(errors) == 0, errors, normalized


def _slug(name: str) -> str:
    """Колізіє-стійкий id: кириличні назви все одно стають 'rule', а пакет
    створює кілька правил за одну мілісекунду -> uuid-суфікс замість часу."""
    s = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40] or "rule"
    return f"{s}_{uuid.uuid4().hex[:8]}"


def apply_operations(db: Session, rt, user: User, mode_name: str,
                    normalized: list[dict], origin: str = "mode") -> dict:
    """Застосовує ВЖЕ перевірений пакет (validate_operations вернув ok=True).

    origin: 'mode' (E2 Mode Builder, чат) або 'calendar' (R7: подія з
    UI-календаря — і чат, і календар входять до одного proposal-ядра).
    Створені правила: origin=<origin>, спільний group_id (mode_id), 
    is_active=True — користувач підтвердив у модалці. Update — запис
    merged-чернетки. Кожна зміна пушить WS rule_created.
    """
    group_id = None
    if any(op["op"] == "create" for op in normalized):
        group_id = ("cal_" if origin == "calendar" else "mode_") + _slug(mode_name)

    created: list[dict] = []
    updated: list[dict] = []
    now = rt.clock.now()
    for op in normalized:
        if op["op"] == "create":
            d = op["rule"]
            rule = Rule(
                id=_slug(d.get("name", "rule")), name=d.get("name", "Rule"),
                type=d.get("type", "mandatory"), origin=origin, created_by=user.id,
                trigger=d.get("trigger", {}), conditions=d.get("conditions", []),
                actions=d.get("actions", []), context_guard=d.get("context_guard"),
                validity=d.get("validity"), mode=group_id,
                explanation=d.get("explanation", ""))
            if rule.type == "dynamic" and not (rule.context_guard or {}).get("expect"):
                rule.context_guard = learn_guard(db, rule, now)
            db.add(rule)
            db.commit()
            rt.hub.broadcast_sync("rule_created",
                                  {"id": rule.id, "name": rule.name, "mode": group_id,
                                   "origin": origin, "by": user.display_name})
            created.append({"id": rule.id, "name": rule.name, "mode": group_id})
        else:  # update
            row = db.query(Rule).get(op["rule_id"])
            m = op["merged"]
            row.name = m["name"]
            row.trigger = m["trigger"]
            row.conditions = m["conditions"]
            row.actions = m["actions"]
            row.context_guard = m["context_guard"]
            row.validity = m["validity"]
            row.explanation = m["explanation"]
            db.commit()
            rt.hub.broadcast_sync("rule_created",
                                  {"id": row.id, "name": row.name, "updated": True,
                                   "by": user.display_name})
            updated.append({"id": row.id, "name": row.name})

    return {"created": created, "updated": updated, "mode_id": group_id}
