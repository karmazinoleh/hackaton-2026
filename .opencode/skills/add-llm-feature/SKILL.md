---
name: Add LLM Feature
description: Додати новий AI-модуль розумного дому (арбітр, генератор звітів, чат-інструмент) через OpenCode API з structured outputs і fallback
---

# Add LLM Feature — новий AI-модуль

## Workflow

1. **Тільки через `backend/app/ai/llm.py`** — це єдиний шлюз до OpenCode API
   (`POST /api/experimental/generate/text`, транспорт CLI/авто-дискавері).
   Не створюй нових HTTP-клієнтів і не викликай провайдерів напряму.
2. Structured output: опиши Pydantic-схему в `backend/app/ai/schemas.py`
   і виклич `rt.llm.generate_json(prompt, MySchema)`. Він сам витягне JSON,
   провалідує і зробить 1 авто-retry із текстом помилки.
3. **Fallback обов'язковий**: кожен виклик — у try/except; при недоступності LLM
   (`llm.available == False` після першої помилки ховається на 5 хв) модуль
   повертає детермінований результат (шаблон/ правило поведінки за замовчуванням),
   а не падає. Ядро дому не залежить від LLM.
4. Токен-бюджет: сирі дані СТИСНИ спочатку (`ai/digest.py` — приклад: сотні
   подій → 1КБ JSON). LLM отримує зведення, не сирий `event_log`.
5. Фоновий запуск — тільки через `backend/app/jobs.py` за **віртуальним** часом
   (`rt.clock.now()`), і перевіряй `fast`, щоб не палити токени при промотуванні.
   On-demand з роутера — `await asyncio.to_thread(llm.generate_json, ...)`,
   щоб не блокувати event loop.
6. Якщо модуль виконує дії в домі (старти девайсів, правила) — спочатку через
   `rules/validator.py` і RBAC; LLM тільки ПРОПОНУЄ JSON, бекенд вирішує.
7. Лічильник уже вбудований (`llm.calls/tokens_est`) — не дублюй його.

## Приклад (з реального коду: ai/arbiter у rules/engine.py)

```python
res = await asyncio.to_thread(
    self.llm.arbiter_decide, rule.name, expected, observed, now)
# schemas.ArbitrationDecision: decision: Literal[...], reason: str, options: [...]
```

## Перевірка

```sh
cd backend && .venv/bin/uvicorn app.main:app --port 8000 &
curl localhost:8000/api/sim/time       # ai.calls до
curl -X POST localhost:8000/api/chat/message -H "Content-Type: application/json" \
  -H "X-User-Id: 1" -d '{"text":"..."}'
curl localhost:8000/api/sim/time       # ai.calls після: +N, tokens_est виріс
# fallback-тест: спинити opencode-сервіс -> функція має повернути детермінований результат
```

## Підводні камені

- Модель іноді загортає JSON у ```-паркан — `_extract_json` уже це обробляє, не парси вручну.
- Не давай моделі список усіх девайсів — тільки дозволені цьому користувачеві (`ai/tools.allowed_devices`).
- Довгий LLM-виклик у clock-циклі заморожує хвилинний тік — тільки `asyncio.to_thread`.
