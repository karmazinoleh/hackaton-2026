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
        out[name] = params or "no parameters"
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
        f"You are the Ambient Smart Home AI assistant, speaking with {user.display_name}. "
        f"The home's current date and time is {rt.clock.now()} (interpret “tomorrow” "
        f"and weekdays relative to this date).\n"
        f"DEVICES AVAILABLE TO THIS USER (only these): {dev_desc}\n"
        f"Use only action parameter values from the lists above (for example, mode "
        f"can be eco|boost|off; “comfort” is not a valid value).\n"
        f"Boiler vocabulary for USER-FACING TEXT (explanations, replies, outcome "
        f"goal): say “hot water ready by H:MM” for heating rules, “keep warm” for "
        f"the resting temperature between uses, and “ready to use” for the "
        f"temperature wanted at the demand moment (shower, dishes). NEVER use the "
        f"internal words target/standby/usage in user-facing text; they are only "
        f"for tool calls. Internals: standby_target_c is the keep-warm "
        f"temperature; usage_target_c is the ready-to-use temperature. For new "
        f"heating rules (shower or dishes), use set_target(usage_target_c) unless "
        f"the user specifies another temperature. Add a separate follow-up rule "
        f"to return to keep-warm using set_target(standby_target_c) + "
        f"set_mode(eco).\n"
        f"HOME MOODS (activate existing moods with mood_on, deactivate with mood_off): "
        f"{mood_desc}\n"
        f"ACTIVE RULES: {rules_desc}\n"
        f"Safety rules protect the home (for example, the boiler has a hard 85°C limit). "
        f"This is not a reason to refuse schedules: propose valid actions within the "
        f"manifests; the engine handles safety limits.\n"
        f"User permissions are restricted. If an item is not in the allowed lists, do "
        f"not execute it; explain that permission is missing without revealing other "
        f"users' data.\n"
        f"You can control devices, create modes (groups of rules), and create moods "
        f"using natural language. A mood is a one-time scene (lights, music, drink, "
        f"movie): activate an existing mood with mood_on or create a new one with "
        f"create_mood. Moods then run deterministically without AI.\n"
        f"SCHEDULES AND MODES (week, day, or specific-date requests):\n"
        f"- Before proposing changes, compare them with ACTIVE RULES. If a request "
        f"overlaps an existing rule (same device and time), propose updating that rule "
        f"(op:update with its rule_id), not creating a duplicate (op:create).\n"
        f"- Recurring schedule: encode weekdays in cron's fifth field: 'min hour * * 1-5' "
        f"means Mon–Fri, 'min hour * * 6' means Saturday, and 'min hour * * *' means "
        f"every day. Do not set validity.\n"
        f"- Specific-date schedule: set validity={{'date':'YYYY-MM-DD'}} and the "
        f"matching weekday in cron (for example, '0 19 * * 5' plus "
        f"validity={{'date':'2026-12-11'}}). Requests for today, tomorrow, or a named "
        f"date are one-time: always set validity to the exact date based on the home's "
        f"current date.\n"
        f"- Multi-day event (a vacation, a business trip): ONE rule covering the "
        f"whole range — validity={{'date_from':'YYYY-MM-DD','date_to':'YYYY-MM-DD'}} "
        f"(the home's schedule for the entire period as a single rule); never split "
        f"a date range into per-day rules.\n"
        f"- Put all operations into one propose_mode tool call. It does not apply "
        f"changes immediately; the user reviews them in a modal with Accept, Cancel, "
        f"and Edit buttons. The proposal is safe, so do not ask follow-up questions in "
        f"chat. Choose the most sensible option; the user can edit it in the modal. "
        f"After success, briefly summarize in English and say that the proposal is open.\n"
        f"- RULE TRIGGER TIME IS NOT THE USER'S EVENT TIME. If a rule prepares in "
        f"advance (for example, the boiler needs about an hour), schedule it early "
        f"(shower at 12:00 → boost at 11:00) and always fill outcome, e.g. "
        f"{{\"ready_at\":\"12:00\",\"goal\":\"Hot water ready for the shower\"}}. "
        f"ready_at is the user's event time and is emphasized in the UI. Explain this "
        f"relationship in the rule explanation and final reply. Do not hide the timing "
        f"offset.\n"
        f"- Immediate action without a schedule → control_device; a standalone rule "
        f"without a schedule → create_rule.\n"
        f"TOOLS: {tools}\n"
        'Return ONLY JSON: {"reply":"user-facing text in English",'
        '"tool_calls":[{"name":"...","args":{...}]}. '
        "If no tools are needed, return an empty tool_calls array.")


async def chat_reply(db: Session, user: User, rt, message: str) -> dict:
    """Повертає {reply, tool_log}. Зберігає історію в chat_messages."""
    db.add(ChatMessage(user_id=user.id, ts=rt.clock.now(), role="user", content=message))
    db.commit()

    if not rt.llm.available:
        reply = ("The AI module is temporarily offline (OpenCode service unavailable). "
                 "Home automations continue to run using deterministic rules.")
        _save(db, user, rt, reply, [])
        return {"reply": reply, "tool_log": []}

    history = (db.query(ChatMessage).filter(ChatMessage.user_id == user.id)
               .order_by(ChatMessage.id.desc()).limit(8).all())
    convo = "\n".join(f"{'User' if m.role == 'user' else 'Assistant'}: {m.content}"
                      for m in reversed(history))
    prompt = _system_prompt(db, user, rt) + f"\nCONVERSATION:\n{convo}\nAssistant:"

    tool_log: list[dict] = []
    reply = "…"
    tokens = 0   # R15: сумарна ціна всіх LLM-ходів цієї відповіді
    for step in range(3):
        try:
            before = rt.llm.tokens_est
            turn: ChatTurn = await asyncio.to_thread(rt.llm.generate_json, prompt, ChatTurn)
            tokens += rt.llm.tokens_est - before
        except Exception as e:
            import logging
            logging.getLogger("ai.chat").exception("chat LLM call failed")
            reply = f"AI returned an invalid response ({type(e).__name__}). Please try again."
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
                reply = ("Tools were executed, but the AI iteration limit was reached. "
                         "Review the results or rephrase your request.")
                break
            prompt = (prompt + "\nAssistant tool results: " + results_json
                      + "\nIf any result contains errors (VALIDATION_FAILED), fix them "
                        "and call the tool again. Otherwise, write the final response "
                        'as JSON {"reply":"...","tool_calls":[]}.')
            continue
        reply = turn.reply or "Done."
        break
    _save(db, user, rt, reply, tool_log, tokens)
    return {"reply": reply, "tool_log": tool_log}


def _save(db: Session, user: User, rt, reply: str, tool_log: list,
          tokens: int = 0) -> None:
    db.add(ChatMessage(user_id=user.id, ts=rt.clock.now(), role="assistant",
                       content=reply, tool_calls=tool_log, tokens=tokens))
    db.commit()
