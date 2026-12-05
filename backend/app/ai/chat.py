"""AI Mode Builder — чат з домом (OpenCode API, RBAC-фільтровані інструменти).

Протокол tool-calling поверх stateless-тексту:
  system-prompt (дозволені девайси+дії, права, час) -> ChatTurn{reply, tool_calls}
  -> виконання інструментів (RBAC у handler) -> результат назад моделі -> <=3 ітерацій.
Фінальні правила завжди проходять validator.py — галюцинації не потрапляють у БД.
"""
import asyncio
import json

from sqlalchemy.orm import Session

from ..models import ChatMessage, Rule, User
from .schemas import ChatTurn
from .tools import allowed_devices, find_tool, tool_specs_for


def _actions_compact(d: dict) -> dict:
    """Дії девайса зі СТРОГИМ переліком допустимих параметрів (enum/min-max).

    Потрапляє в system-prompt, щоб модель не вигадувала значень на кшталт
    mode='comfort' — валідатор таке відсіче, але краще не витрачати ітерацію.
    """
    out = {}
    for name, spec in (d["actions"] or {}).items():
        params = {}
        for k, p in (spec.get("params") or {}).items():
            if p.get("type") == "enum":
                params[k] = p.get("values", [])
            else:
                params[k] = {"min": p.get("min"), "max": p.get("max")}
        out[name] = params or "без параметрів"
    return out


def _system_prompt(db: Session, user: User, rt) -> str:
    devices = allowed_devices(db, user)
    dev_desc = json.dumps(
        [{"id": d["id"], "name": d["name"],
          "actions": _actions_compact(d),
          "state": {k: d["state"].get(k) for k in list(d["state"])[:6]},
          "boiler_defaults": {k: d["state"].get(k)
                             for k in ("standby_target_c", "usage_target_c")
                             if k in (d["state"] or {})}}
         for d in devices], ensure_ascii=False)
    rules = db.query(Rule).filter(Rule.is_active.is_(True)).all()
    rules_desc = json.dumps(
        [{"id": r.id, "name": r.name, "type": r.type,
          "trigger": r.trigger, "validity": r.validity,
          "actions": [{"action": a.get("action"), "params": a.get("params"),
                       "device": a.get("device")} for a in (r.actions or [])]}
         for r in rules], ensure_ascii=False)
    tools = json.dumps(tool_specs_for(db, user), ensure_ascii=False)
    from ..models import Mood
    mood_desc = json.dumps(
        [{"id": m.id, "name": m.name, "icon": m.icon, "is_active": m.is_active}
         for m in db.query(Mood).all()], ensure_ascii=False)
    return (
        f"Ти — AI-асистент розумного дому «Дім», спілкуєшся з користувачем "
        f"{user.display_name}. Поточна дата/час дому: {rt.clock.now()} "
        f"(«завтра»/«у п'ятницю» рахуй від цієї дати).\n"
        f"ДОСТУПНІ ЙОМУ ДЕВАЙСИ (лише ці!): {dev_desc}\n"
        f"Параметри дій: використовуй ЛИШЕ допустимі значення зі списків вище "
        f"(напр. mode: eco|boost|off — «comfort» не існує).\n"
        f"Дефолти бойлера: standby_target_c = підтримувана t°C (стан спокою), "
        f"usage_target_c = t°C ДЛЯ ВИКОРИСТАННЯ. У нових правилах нагріву "
        f"(душ/посуд) став set_target(usage_target_c), якщо користувач не назвав "
        f"іншу температуру; після використання додай окреме правило повернення: "
        f"set_target(standby_target_c) + set_mode(eco).\n"
        f"НАСТРОЇ ДОМУ (вмикаються одним кліком mood_on, вимикаються mood_off): "
        f"{mood_desc}\n"
        f"АКТИВНІ ПРАВИЛА: {rules_desc}\n"
        f"Настрій можна ЗАПЛАНУВАТИ на конкретну дату/час — напр. на свято "
        f"(«увімкни Різдво 25 грудня»): ЗАВЖДИ через пропозицію propose_mood "
        f"(варіант 2 — existing+date+time, або schedule всередині нового "
        f"настрою). Спрацює сам після підтвердження, детерміністично.\n"
        f"Правила безпеки автоматично страхують дім (напр., бойлер жорстко "
        f"обмежений 85°C) — це НЕ привід відмовляти у розкладах: пропонуй "
        f"спокійно все в межах маніфестів, зайву небезпеку відсіче рушій.\n"
        f"Права користувача обмежені: якщо щось не в списку — не виконуй і чесно "
        f"скажи, що бракує прав (без деталей чужих даних).\n"
        f"Ти можеш керувати девайсами, створювати режими (набори правил) і настрої "
        f"природною мовою. Настрій — разова композиція (світло+музика+напій+"
        f"фільм) одним кліком: існуючий вмикай mood_on, вимикай mood_off. "
        f"ПОРІВНЯНО з ними настрій НІКОЛИ не створюй і не плануй сам — лише "
        f"ЗАПРОПОНУЙ через propose_mood: нічого не застосується, поки "
        f"користувач не натисне «Підтвердити» у вікні пропозиції.\n"
        f"РОЗКЛАДИ І РЕЖИМИ (опис тижня/дня/конкретної дати):\n"
        f"— ПЕРЕД пропозицією звір з АКТИВНИМИ ПРАВИЛАМИ: якщо прохання перекриває "
        f"існуюче правило (той самий девайс і час) — запропонуй ОНОВЛЕННЯ існуючого "
        f"(op:update з його rule_id), а не дубль (op:create).\n"
        f"— повторюваний розклад → день тижня в 5-му полі cron: 'хв год * * 1-5' "
        f"= пн–пт, 'хв год * * 6' = сб, 'хв год * * *' = щодня; validity НЕ задавай.\n"
        f"— правило на конкретну дату → validity={{'date':'YYYY-MM-DD'}} і той день "
        f"тижня у cron (напр. '0 19 * * 5' + validity={{'date':'2026-12-11'}}). "
        f"Фрази «сьогодні», «завтра», «у п'ятницю N-го» — ОДНОРАЗОВІ: обов'язково "
        f"додай validity з конкретною датою (рахуй від поточної дати дому).\n"
        f"— УСІ операції ОДНИМ tool_call propose_mode — він нічого не застосовує до "
        f"дому: користувач побачить вікно з кнопками Підтвердити/Скасувати/Редагувати. "
        f"Пропозиція БЕЗПЕЧНА, тому НЕ задавай уточнювальних питань у чаті: сформулюй "
        f"найрозумніший варіант одразу, користувач відредагує деталі у вікні. "
        f"Після успіху дай коротке резюме українською і скажи, що відкрито вікно "
        f"пропозиції.\n"
        f"— ЧАС ПРАВИЛА ≠ час події користувача: якщо правило ПІДГОТОВЧЕ (напр. "
        f"бойлер гріється ~1 год), став час спрацювання ЗАРАНИТИ (душ о 12:00 → "
        f"boost о 11:00) і обов'язково заповни outcome: "
        f"{{\"ready_at\":\"12:00\",\"goal\":\"Гаряча вода до душу\"}} — ready_at "
        f"це час ПОДІЇ КОРИСТУВАЧА (душ), UI показує його головним. Також "
        f"поясни зв'язок у explanation правила і у фінальній відповіді. "
        f"Не мовчи про зсув часу — інакше користувач подумає, що "
        f"час підмінено.\n"
        f"— негайна дія без розкладу → control_device; окреме правило без розкладу "
        f"→ create_rule.\n"
        f"ІНСТРУМЕНТИ: {tools}\n"
        'Відповідай ЛИШЕ JSON: {"reply":"текст для користувача українською",'
        '"tool_calls":[{"name":"...","args":{...}}]}. '
        "Якщо інструменти не потрібні — порожній масив tool_calls.")


async def chat_reply(db: Session, user: User, rt, message: str) -> dict:
    """Повертає {reply, tool_log}. Зберігає історію в chat_messages."""
    db.add(ChatMessage(user_id=user.id, ts=rt.clock.now(), role="user", content=message))
    db.commit()

    if not rt.llm.available:
        reply = ("AI-модуль тимчасово офлайн (OpenCode-сервіс недоступний). "
                 "Автоматизації дому продовжують працювати за детерміністичними правилами.")
        _save(db, user, rt, reply, [])
        return {"reply": reply, "tool_log": []}

    history = (db.query(ChatMessage).filter(ChatMessage.user_id == user.id)
               .order_by(ChatMessage.id.desc()).limit(8).all())
    convo = "\n".join(f"{'Користувач' if m.role == 'user' else 'Асистент'}: {m.content}"
                      for m in reversed(history))
    prompt = _system_prompt(db, user, rt) + f"\nРОЗМОВА:\n{convo}\nАсистент:"

    tool_log: list[dict] = []
    reply = "…"
    for step in range(3):
        try:
            turn: ChatTurn = await asyncio.to_thread(rt.llm.generate_json, prompt, ChatTurn)
        except Exception as e:
            import logging
            logging.getLogger("ai.chat").exception("chat LLM call failed")
            reply = f"AI не відповів коректно ({type(e).__name__}), спробуй ще раз."
            break
        if turn.tool_calls:
            results = []
            for tc in turn.tool_calls:
                spec = find_tool(tc.name)
                if not spec:
                    results.append({"tool": tc.name, "error": "unknown tool"})
                    continue
                try:
                    res = spec["handler"](db, user, rt, tc.args)
                except Exception as e:
                    res = {"error": str(e)}
                results.append({"tool": tc.name, "result": res})
                tool_log.append({"tool": tc.name, "args": tc.args, "result": res})
            results_json = json.dumps(results, ensure_ascii=False, default=str)[:2500]
            if step == 2:
                # бюджет LLM-викликів вичерпано: інструменти виконали, підсумок
                # формулюємо детерміновано (філософія: ядро не залежить від ШІ)
                reply = ("Інструменти виконано, але вичерпано ліміт ітерацій ШІ — "
                         "подивіться результати або спробуйте переформулювати запит.")
                break
            prompt = (prompt + "\nАсистент виконав інструменти: " + results_json
                      + "\nЯкщо в результатах є помилки (VALIDATION_FAILED) — "
                        "ВИПРАВ їх і виклик інструмент ще раз. Інакше сформулюй "
                        'фінальну відповідь JSON {"reply":"...","tool_calls":[]}')
            continue
        reply = turn.reply or "Готово."
        break
    _save(db, user, rt, reply, tool_log)
    return {"reply": reply, "tool_log": tool_log}


def _save(db: Session, user: User, rt, reply: str, tool_log: list) -> None:
    db.add(ChatMessage(user_id=user.id, ts=rt.clock.now(), role="assistant",
                       content=reply, tool_calls=tool_log))
    db.commit()
