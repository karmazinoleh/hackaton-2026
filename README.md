# Ambient Smart Home — хакатон 2026

Інтелектуальна система розумного дому: чат + «невидимий» ШІ, який працює у фоні.
**Детерміноване ядро** (правила у БД, 0 токенів на рутину) + **LLM лише на краях**
(арбітр контексту, звича, чат, календар). LLM-шлюз — локальний **OpenCode API**.

- Архітектура/схема БД/контракти → [`docs/SPEC.md`](docs/SPEC.md)
- Специфікації фіч (Олег/Аліса) → [`docs/FEATURES.md`](docs/FEATURES.md)
- Журнал задач → [`TASKS.md`](TASKS.md)

## Швидкий старт (новий розробник)

### 0. Вимоги

- Python 3.12+, Node 20+
- **OpenCode CLI**, встановлений і залогінений (джерело LLM для застосунку):
  ```sh
  opencode service status          # має показати http://127.0.0.1:...
  opencode api post /api/experimental/generate/text \
    --data '{"prompt":"Say PONG","model":{"id":"glm-5.3","providerID":"opencode-go"}}'
  # очікуємо {"data":{"text":"..."}}
  ```
  Якщо `403 Free usage limit` — виберіть платну/доступну модель зі `opencode api get /api/model` і пропишіть її у `backend/.env`.

### 1. Бекенд

```sh
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env            # за потреби змініть модель
.venv/bin/uvicorn app.main:app --reload --port 8000
```

Перший старт автоматично створює `smarthome.db` із демо-домом (3 користувачі,
5 кімнат, 21 девайс, тарифи, правила). Swagger: http://localhost:8000/docs

**Reset демо:** `rm backend/smarthome.db` → рестарт.

Смоук-перевірка:
```sh
curl localhost:8000/api/sim/time          # віртуальний час + лічильник LLM
curl localhost:8000/api/rooms             # дім зі станами девайсів
curl -X POST localhost:8000/api/sim/skip -H "Content-Type: application/json" -d '{"minutes":60}'
```

### 2. Фронтенд

```sh
cd frontend
npm install
npm run dev                     # http://localhost:5173 (проксі на :8000)
```

У шапці — перемикач користувача (Олег=Owner / Аліса / Марк-гість) для демонстрації RBAC.
Time Machine на Dashboard: швидкість часу, промотування, «Згенерувати 3 дні історії».

### 3. Розробка з OpenCode (AI-харнес команди)

У корені репозиторію запустіть `opencode`. Проєктні конвенції читаються автоматично
з `AGENTS.md`. Доступні скіли:
- **create-device** — додати новий тип девайса (плагін-патерн, один файл);
- **add-llm-feature** — додати новий AI-модуль через `app/ai/llm.py` (Structured Outputs).

### 4. Структура

```
backend/          FastAPI: ядро дому
  app/clock.py      віртуальний час (speed/skip/persist)
  app/devices/      плагіни девайсів + маніфести
  app/simulator/   фізика, жильці, тарифи, лічильники
  app/rules/        дворівневий рушій + валідатор + арбітр-контекст
  app/ai/           ШІ-харнес: llm.py (OpenCode API), чат, майнер, дайджест
  app/optimizer/    термо-модель + планувальник вікон
  app/security/     RBAC (3 рубежи)
  app/api/          роутери
frontend/         React+TS оболонка (сторінки = задачі Аліси)
docs/             SPEC.md, FEATURES.md
TASKS.md          журнал задач (Олег/Аліса)
```

### 5. Як демострувати арбітра за 30 секунд

```sh
# мешканець сьогодні вдома (скасовує «відхід на роботу»):
curl -X POST localhost:8000/api/sim/scenario/stay_home -d '{}' -H "Content-Type: application/json"
# промотувати до 10:00 наступного буднього дня:
curl -X POST localhost:8000/api/sim/skip -H "Content-Type: application/json" -d '{"minutes":...}'
# динамічне правило зіткнеться з контекстом -> арбітр -> питання «в один клік» у UI
```
