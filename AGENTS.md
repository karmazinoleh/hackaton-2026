# AGENTS.md — конвенції проєкту

Розумний дім для хакатону: **детерміноване ядро + LLM на краях**. Перед роботою
прочитай `docs/SPEC.md` (архітектура, схема БД, контракти) і `TASKS.md` (бери
наступну незакриту задачу свого виконавця; познач `[~]`, після завершення `[x]`
і додай рядок у журнал виконань).

## Runbook

```sh
# бекенд (з кореню)
cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000
# фронт
cd frontend && npm run dev
# reset демо-даних
rm backend/smarthome.db   # пересувався при рестарті бекенду
# смоук
curl localhost:8000/api/sim/time && curl localhost:8000/api/rooms
```

## Залізні правила

1. **LLM — тільки через `app/ai/llm.py`** (OpenCode API). Ніколи не викликай
   провайдерів напряму і не будуй нових HTTP-клієнтів. Нові structured outputs —
   схеми у `app/ai/schemas.py` + `llm.generate_json()`. Кожен LLM-модуль мусить
   мати детермінований fallback.
2. **Правила — тільки через `app/rules/validator.py`** (з API, з чату, зі звича,
   з календаря — без винятків). Валідатор перевіряє існування девайсів/дій та RBAC автора.
3. **RBAC — у кожному новому ендпоінті й tool-хендлері**: `Depends(require_perm(...))`
   або перевірка всередині хендлера. Нові ресурси модулів додавай у `security/rbac.py`.
4. **Новий тип девайса = один файл у `app/devices/`** з `@register` + манifest
   (див. скіл `create-device`). Не розширюй `rules/engine.py`, UI чи чат під типи.
5. **Віртуальний час — тільки `rt.clock.now()`**, не `datetime.now()`. Фонові
   LLM-задачі вішай на `app/jobs.py` (перевір `fast`, щоб не палити токени при промотуванні).
6. Фізика в `tick()` мутує `state` + `self.dirty`; диспетчер сам персистить і пушить WS.
7. Тексти для користувача — українською. Помилки API — людською мовою (`VALIDATION_FAILED` + errors[]).
8. Не змінюй контракт хвилинного кроку `clock.py` і JSON-поля правил із SPEC §6
   без узгодження — на них завʼязані рушій, валідатор і фронт.

## Смок після кожної зміни ядра

1. `rm backend/smarthome.db` → рестарт → `/api/rooms` повертає 5 кімнат.
2. `POST /api/sim/skip {minutes:60}` → `GET /api/sim/time` рухається.
3. `POST /api/chat/message` (Олег) → відповідь із tool_log.
4. `GET /api/savings` від Аліси (id=2) → 403.
