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
- **Слот `lights` керує світлом ВСЬОГО дому**: кімнати з `room_hint`
  отримують запитаний вигляд, а увімкнене світло ПОЗА ними вимикається —
  «Різдво» не лишає спаленою спальню. Слот без room_hint = весь дім
  (вимикати нічого); mood без слоту lights світло не чіпає.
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
   "params": {"color": "warm_gold", "brightness": 60},
   "devices": ["light_living", "garland_living"]},
  {"slot": "music", "params": {"track": "Різдвяні колядки", "volume": 40},
   "devices": ["speaker_living"]},
  {"slot": "drink", "params": {"drink": "cacao", "minutes": 8}, "devices": []},
  {"slot": "movie", "params": {"title": "Один вдома"}, "devices": []}
]
```

R11: `devices` — явний вибір девайсів слота (порожньо = авто-резолвер);
резолвер не підмінює вибір (fallback до першого доступного лише якщо вибране
недоступне — з чесною нотаткою).

### Правила в настрої і розклад (R11)

Окремі JSON-поля рядка `moods`:

```json
"actions": [{"device": "boiler_bath", "action": "set_mode", "params": {"mode": "eco"}}],
"schedule": {"date": "2026-12-25", "time": "19:00", "last_fired": null}
```

`actions` — дії-наслідки (формат правил), валідуються спільним ядром
`validator.validate_actions` і виконуються рушієм при активації.
`schedule` — план активації: тик щохвилини (`moods/scheduler.py`), від імені
автора (дефолтні — Owner), одне спрацювання на дату (last_fired).

Кольори: `warm_gold, candle, white, red, green, blue, purple, pink, orange, teal`.
Напої: `espresso, cappuccino, latte, cacao, tea`.

### API (під `/api`, авторизація X-User-Id)

```
GET    /api/moods                          — список (усім мешканцям)
GET    /api/moods/active                   — активний або null
GET    /api/moods/{id}, /{id}/executions   — деталей + журнал
POST   /api/moods                          — створити (module:moods control)
                                             items[].devices + actions + schedule
PUT    /api/moods/{id}                     — автор або owner; дефолтні — 403
DELETE /api/moods/{id}                     — не дефолтні; автор або owner
POST   /api/moods/{id}/activate            — снапшот+застосувати (заміняє активний)
POST   /api/moods/deactivate               — відкат по снапшоту
POST   /api/moods/{id}/schedule            — запланувати {date, time} (R11)
DELETE /api/moods/{id}/schedule            — зняти з розкладу (R11)
GET    /api/moods/proposals                — пропозиції ШІ (pending) (R11b)
POST   /api/moods/proposals/{id}/accept    — підтвердити (єдина точка, де
                                             ШІ-пропозиція стає настроєм;
                                             повторна валідація + RBAC)
POST   /api/moods/proposals/{id}/reject    — відхилити
POST   /api/moods/generate {prompt}        — AI-чернетка (source: ai|fallback;
                                             чернетка може нести schedule на свято)
```

**R11b (ітерация за фідбеком):** чат-тули `create_mood`/`schedule_mood`
прибрано — ШІ не створює і не планує нічого сам. Замість них один тул
`propose_mood` (новий настрій або розклад для існуючого) → `mood_proposals`
→ користувач бачить картку з Підтвердити/Відхилити. У сиді зʼявились другі
девайси слотів: Кавоварка (вітальня), Колонка (спальня), Телевізор (кухня).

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
- ~~Форма створення/редагування з дропдаунами по слотах~~ → зроблено в R11
  (чекліст девайсів по кімнатах, живе превʼю, редактор дій-наслідків,
  планування дата/час, іконки з фіксованого набору). Редагування існуючого
  настрою через PUT у формі — досі опційно.
- Дефолтні — без кнопок редагування/видалення; дублікат через форму.

## 5a. R11 (issue #26) — зроблено

| Компонент | Де |
|---|---|
| Явний вибір девайсів слотів (fallback з чесною нотаткою) | `app/moods/service.py::resolve`, `validate_items` |
| Дії-наслідки настрою (формат правил, спільне ядро валідації) | `moods.actions` + `service.activate` |
| Відкат з маніфестів (бойлер/обігрівач/розетки, не лише світло/медіа) | `service._undo_chain` / `_snapshot_actions` |
| Планувальник (дата/час, від імені автора, ідемпотентно) | `app/moods/scheduler.py`, `Runtime._on_minute` |
| API: `POST/DELETE /api/moods/{id}/schedule`, actions+schedule у CRUD | `app/api/moods.py` |
| ШІ: schedule у MoodDraft (свято → розклад), чат-тул `schedule_mood` | `app/ai/schemas.py`, `app/moods/ai.py`, `app/ai/tools.py` |
| UI: чекліст девайсів, превʼю, редактор наслідків, розклад | `frontend/src/pages/Moods.tsx` |
| Тести (10) | `backend/tests/test_moods_r11.py` |

Мʼяка міграція старих БД (без reset): `main.py::_ensure_mood_columns`
додає колонки `moods.actions` / `moods.schedule` при старті.

## 5b. R11b — вибір серед кількох девайсів + «ШІ пропонує, а не створює»

- **Другі девайси слотів у інших кімнатах** (`seed_mood_devices`, ідемпотентно):
  `coffee_living` Кавоварка (вітальня) · `speaker_bed` Колонка (спальня) ·
  `tv_kitchen` Телевізор (кухня). Тепер у формі і в пропозиціях ШІ є РЕАЛЬНИЙ
  вибір: дві кавоварки, дві колонки, два ТВ (+5 джерел світла).
- **ШІ більше не створює настрій і не ставить розклад сам** (питання з issue):
  тули `create_mood`/`schedule_mood` прибрано, замість них — `propose_mood`:
  валідований пакет → рядок у `mood_proposals` (kind: create | schedule) →
  WS `mood_proposal_ready`. Нічого не застосовується, доки користувач не
  натисне «Підтвердити».
- **API пропозицій** (як у Mode Builder E2): `GET /api/moods/proposals`,
  `POST /api/moods/proposals/{id}/accept|reject` (module:moods control;
  автор або owner; accept ПОВТОРНО валідує проти того, хто підтверджує —
  другий рубіж RBAC; schedule перевіряється на момент accept, «минуле»
  чесно відхиляється).
- **UI**: картка «Пропозиції ШІ» на сторінці настроїв — іконка, слоти з
  явними девайсами, розклад, пояснення, кнопки Підтвердити/Відхилити.
- Чернетка з `/api/moods/generate` лишається чернеткою — у БД нічого не
  пишеться, доки користувач не натисне «Зберегти чернетку».

## 6. Відкриті питання (поза скоупом бекенду)

- Планування настроїв у календарі («щоп'ятниці 20:00 — Кінонічь»):
  міст calendar/proposals → правила (окрема задача).
- Кольори: лишились фіксованою палітрою (12→10 імен) — простіше для
  валідатора, LLM і UI.
