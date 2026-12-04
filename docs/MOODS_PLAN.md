# Moods («Настрої») — план і статус фічі

> **Статус: бекенд реалізовано (A6).** Фронтенд — лишилось (галерея настроїв,
> форма створення, поле «опиши настрій — ШІ зберіть»).
> Mood = одна кнопка, яка one-shotом вмикає узгоджений «стан дому»:
> колір світла + музика на колонці + напій із кавоварки + фільм на ТВ,
> все підібране під одну ідею («Різдво», «Романтичний вечір», «Кінонічь»).

## 1. Що таке Mood (концепція)

- **Набір слотів**, а не жорсткий список девайсів:
  - `lights` — колір/яскравість (опційно room_hint — кімната)
  - `music` — трек/плейлист на колонці
  - `drink` — напій на кавоварці (espresso/cappuccino/latte/cacao/tea)
  - `movie` — фільм/передача на ТВ
- Слоти заповнюються **резолвером під час активації**: mood каже «тепле
  золотаве світло у вітальні», резолвер мапить це на конкретні `light`
  девайси. Тому mood переживає заміну девайсів і працює в будь-якому домі.
- **Три джерела створення**:
  1. **Дефолтні** — сидяться ідемпотентно при старті (`seed_moods`, 5 штук).
  2. **Користувач сам** — CRUD через `POST/PUT /api/moods`.
  3. **ШІ** — «опиши настрій словами» → `MoodDraft` → валідація → користувач
     редагує/підтверджує. Чат-тул `create_mood` зберігає одразу (origin="ai").
     LLM-офлайн → детермінований fallback за ключовими словами (пресети).
- **Один активний настрій на будинок**. При активації пишеться снапшот
  «відкатних» дій; `deactivate` повертає стан «до настрою» без LLM.
  Активація нового mood спочатку чесно відкачує попередній.

## 2. Реалізовано (бекенд)

| Компонент | Де |
|---|---|
| Девайс-слоти: Speaker, TV | `app/devices/media.py` (новий файл, скіл create-device) |
| Light: колір + `set_color` (палітра 10) · Coffee: `drink` | `app/devices/appliances.py` |
| Таблиці `moods`, `mood_executions` | `app/models.py` |
| Валідація дій настроїв — через ЯДРО валідатора правил | `app/rules/validator.py` → `validate_actions()` |
| RBAC: ресурс `module:moods` (read/control), Аліса має, Марк — ні | `app/security/rbac.py`, `seed.py` |
| Резолвер слотів, активація/відкат зі снапшотом, журнал | `app/moods/service.py` |
| 5 дефолтних настроїв + fallback за ключовими словами | `app/moods/presets.py` |
| AI-генерація: промпт + `MoodDraft` + fallback | `app/moods/ai.py`, `app/ai/schemas.py` |
| API: CRUD, `/activate`, `/deactivate`, `/generate`, `/executions` | `app/api/moods.py` |
| Чат-тули: `mood_on`, `mood_off`, `create_mood` + system-prompt | `app/ai/tools.py`, `app/ai/chat.py` |
| Сид: колонка+ТВ+гірлянда у вітальні, права Аліси | `app/seed.py` |

## 3. Контракти

### Формат items (JSON у БД)

```json
[
  {"slot": "lights", "room_hint": "Living Room",
   "params": {"color": "warm_gold", "brightness": 60}},
  {"slot": "music", "params": {"track": "Різдвяні колядки", "volume": 40}},
  {"slot": "drink", "params": {"drink": "cacao", "minutes": 8}},
  {"slot": "movie", "params": {"title": "Один вдома"}}
]
```

Кольори: `warm_gold, candle, white, red, green, blue, purple, pink, orange, teal`.
Напої: `espresso, cappuccino, latte, cacao, tea`.

### API (під `/api`, авторизація X-User-Id)

```
GET    /api/moods                          — список (усім мешканцям)
GET    /api/moods/active                   — активний або null
GET    /api/moods/{id}, /{id}/executions   — деталей + журнал
POST   /api/moods                          — створити (module:moods control)
PUT    /api/moods/{id}                     — автор або owner; дефолтні — 403
DELETE /api/moods/{id}                     — не дефолтні; автор або owner
POST   /api/moods/{id}/activate            — снапшот+застосувати (заміняє активний)
POST   /api/moods/deactivate               — відкат по снапшоту
POST   /api/moods/generate {prompt}        — AI-чернетка (source: ai|fallback)
```

### Потік активації (усі кроки без LLM)

resolve(слоти→девайси) → validate_actions(кожна дія: існування девайса,
дія/параметри з маніфесту, RBAC користувача) → снапшот відкатних дій →
do_action для дозволених (недозволені — skipped з людською помилкою,
mood усе одно частково виконується) → mood_executions + WS `mood_changed`.

## 4. Демо-сценарій (перевірено смоуком)

1. `POST /api/moods/1/activate` (Олег) → світло+гірлянда warm_gold 60%,
   колядки vol 40, какао на кавоварці, «Один вдома» на ТВ.
2. `POST /api/moods/deactivate` → усе повернулось (стан «до»).
3. Аліса активує → status=partial: світло/музика/кава ок, гірлянда+ТВ
   skipped з RBAC-поясненням. Марк → 403.
4. `POST /api/moods/generate {"prompt":"хочу різдвяну атмосферу"}` →
   чернетка (LLM онлайн — від моделі; офлайн — fallback «Різдво»).
5. Чат: «Увімкни настрій Різдво» → mood_on → tool_log зі статусом.

## 5. Лишлось (фронт, задача A5/A6-UI)

- Галерея карток (icon+градієнт, active-бейдж, кнопка «Увімкнути»),
  WS-оновлення `mood_changed`.
- Форма створення/редагування з дропдаунами по слотах (палітра кольорів,
  напої — з маніфестів), «Створити з ШІ» (generate → чернетка → підтвердження).
- Дефолтні — без кнопок редагування/видалення; дублікат через форму.

## 6. Відкриті питання (поза скоупом бекенду)

- Планування настроїв у календарі («щоп'ятниці 20:00 — Кінонічь»):
  міст calendar/proposals → правила (окрема задача).
- Кольори: лишились фіксованою палітрою (12→10 імен) — простіше для
  валідатора, LLM і UI.
