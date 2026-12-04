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


def _system_prompt(db: Session, user: User, rt) -> str:
    devices = allowed_devices(db, user)
    dev_desc = json.dumps(
        [{"id": d["id"], "name": d["name"], "actions": list(d["actions"].keys()),
          "state": {k: d["state"].get(k) for k in list(d["state"])[:6]}}
         for d in devices], ensure_ascii=False)
    rules = db.query(Rule).filter(Rule.is_active.is_(True)).all()
    tools = json.dumps(tool_specs_for(db, user), ensure_ascii=False)
    from ..models import Mood
    mood_desc = json.dumps(
        [{"id": m.id, "name": m.name, "icon": m.icon, "is_active": m.is_active}
         for m in db.query(Mood).all()], ensure_ascii=False)
    return (
        f"Ти — AI-асистент розумного дому «Дім», спілкуєшся з користувачем "
        f"{user.display_name}. Поточний час дому: {rt.clock.now()}.\n"
        f"ДОСТУПНІ ЙОМУ ДЕВАЙСИ (лише ці!): {dev_desc}\n"
        f"АКТИВНІ ПРАВИЛА: {json.dumps([r.name for r in rules], ensure_ascii=False)}\n"
        f"НАСТРОЇ ДОМУ (вмикаються одним кліком mood_on, вимикаються mood_off): "
        f"{mood_desc}\n"
        f"Права користувача обмежені: якщо щось не в списку — не виконуй і чесно "
        f"скажи, що бракує прав (без деталей чужих даних).\n"
        f"Ти можеш керувати девайсами, створювати режими (набори правил) і настрої "
        f"природною мовою. Правило створюй через create_rule; тригер time.cron у "
        f"форматі 'хв год * * *'. Настрій — разова композиція (світло+музика+напій+"
        f"фільм) одним кліком: існуючий вмикай mood_on, новий створюй create_mood. "
        f"Після цього правило/настрій виконується детерміністично без ШІ.\n"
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
            prompt = (prompt + "\nАсистент виконав інструменти: "
                      + json.dumps(results, ensure_ascii=False, default=str)[:2500]
                      + "\nСформулюй фінальну відповідь для користувача JSON "
                        '{"reply":"...","tool_calls":[]}')
            continue
        reply = turn.reply or "Готово."
        break
    _save(db, user, rt, reply, tool_log)
    return {"reply": reply, "tool_log": tool_log}


def _save(db: Session, user: User, rt, reply: str, tool_log: list) -> None:
    db.add(ChatMessage(user_id=user.id, ts=rt.clock.now(), role="assistant",
                       content=reply, tool_calls=tool_log))
    db.commit()
