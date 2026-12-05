# SPEC — фундамент системи

> Єдине джерело правди про архітектуру, схему БД, контракти та ШІ-харнес.
> Фічеві специфікації — у **FEATURES.md**. Журнал задач — у **../TASKS.md**.

## 1. Філософія: детерміноване ядро + ШІ на краях

```
VirtualClock → Simulator → RulesEngine → Devices → Meters → EventBus → WS/UI
                     (чистий Python, 0 токенів на рутину)
LLM торкається системи ЛИШЕ у 4 точках:
  1) Арбітр — при розбіжності контексту dynamic-правила (рідко)
  2) Дайджест/майнер звич — 1 раз/добу на СТИСНЕНОМУ зведенні
  3) Чат / Mode Builder — on demand
  4) Пропозиції з календаря — при синку подій
Інваріант: усе, що породив ШІ, одразу компілюється у JSON у БД і далі
виконується детерміністично. LLM не стоїть у критичному шляху: при відмові
OpenCode-сервісу дім продовжує працювати (лише деградує чат/нові пропозиції).
Лічильник викликів: GET /api/sim/time → ai.calls / ai.tokens_est.
```

## 2. Технології

Python 3.12 · FastAPI · SQLAlchemy 2 + SQLite (файл = reset демо) · власний
VirtualClock (фіксований крок 1 віртуальна хвилина) · **OpenCode API** як LLM-шлюз ·
`icalendar` для .ics · фронтенд: Vite + React 18 + TS + TanStack Query.

## 3. Віртуальний час (`app/clock.py`, `app/runtime.py`)

- `speed` = віртуальних секунд за реальну секунду (60 → 1 хв/сек). `skip_to()` — промотування без очікування, `fast=True` на час skip: LLM-задачі (дайджест, календар) скипаються, правила/фізика — ні.
- Персистентність: `sim_state` (clock_now/clock_speed), відновлення при старті, чекпоінт кожні 10 вірт-хвилин і при graceful shutdown. **Час ніколи не «откатується» при рестарті.**
- Контроль: `GET /api/sim/time`, `POST /api/sim/speed`, `/skip`, `/generate_history {days}` (промотувати + одразу прогнати AI-задачі дня), `/scenario/stay_home {date}` (демо арбітра), `/scenario/leave_early {date, at}` (демо пре-чеку: нестандартний вихід → запитання за 5 хв до правила).

## 4. Девайси: плагін-архітектура (`app/devices/`)

- `BaseDevice` (ABC): `initial_state()`, `apply_action(action, params, now)`, `tick(now, minutes, ambient)`, клас-атрибути `type/display/sensitive/manifest`.
- `@register("boiler")` → `REGISTRY`; `manifests()` віддає JSON для UI/валідатора/LLM.
- **Маніфест — єдине джерело правди для трьох споживачів**: `rules/validator.py` (дія/параметри існують), фронтенд (кнопки карток), `ai/tools.py` (що дозволено LLM).
- Реалізовані типи: `boiler`, `heater`, `light` (колір, палітра `set_color`), `smart_plug`, `coffee` (`brew.drink`: espresso/cappuccino/latte/cacao/tea), `washer`, `speaker`, `tv` (медіа — для настроїв дому, `devices/media.py`), `smart_lock` (sensitive, granular `unlock`), `motion_sensor`, `presence_sensor`, `window_sensor` («розумне вікно»: датчик + привід open/close), `temp_sensor`, `energy_meter`, `water_meter`, `smart_fridge` (QR-інвентар+AI-кухар, див. FEATURES A8) та ін. — 27 типів.
- Новий тип = один файл у `devices/` (скіл **create-device**).
- **Інваріант покриття (A9)**: кожен тип має `actions` (керування) і/або
  `settings` (калібрування/фічі) — «сліпих» девайсів нема (тест
  `tests/test_devices.py::test_every_type_is_manageable`).
- Маніфест може містити секцію **`settings`** — налаштовувані ключі config
  (той самий формат полів, що actions): валідуються `validate_config_updates`,
  змінюються `PATCH /api/devices/{id}/config` (RBAC `control`, live-застосування
  екземпляру рушія, EventLog `kind=config`), скидаються `POST .../reset-config`.
  Девелоперські фічі: авто-закриття вікон/гаража, авто-замикання дверей,
  калібрування сенсорів/лічильників, reset лічильників, ручний trigger
  датчика руху і mark_home/away присутності.
- **Імпорт нових типів без коду (N5, #44)**: JSON-маніфест (той самий формат)
  → `POST /api/device-types/import` (owner) → детермінована валідація
  `devices/manifest_schema.py` (форма · дублікати type_id · посилання
  actions→state) → рядок у `device_types` → `make_dynamic_class` генерує
  нащадка `GenericDevice` з ClassVar-маніфестом → усі споживачі (рушій,
  валідатор, чат, UI) працюють без змін. Фізика — чесні generic-заглушки
  (`generic_switch`/`generic_sensor`, прямо вказано у маніфесті); LLM-чернетка
  з опису словами (`/device-types/generate`) — лише проєкт, підтвердження
  через той самий import; LLM офлайн → ручна JSON-форма працює повністю.
  `load_imported()` у lifespan реєструє типи користувача до старту рушія;
  сід таблицю не чіпає. Підключення інстансів: `POST /api/devices` (control
  на кімнату), фізичне переміщення між кімнатами: `POST /api/devices/{id}/move`
  (control на девайс і цільову кімнату, EventLog kind=move, WS device_moved,
  чат-тул `move_device`), відключення: `DELETE /api/devices/{id}` (активні
  правила блокують 409).

### Маніфест (Boiler)

```json
{
  "type": "boiler",
  "state": {
    "power": {"type": "enum", "values": ["on", "off"]},
    "mode": {"type": "enum", "values": ["eco", "boost", "off"]},
    "target_c": {"type": "number", "min": 30, "max": 85},
    "temp_c": {"type": "number", "readonly": true}
  },
  "actions": {
    "set_mode": {"params": {"mode": {"type": "enum", "values": ["eco", "boost", "off"]}}},
    "set_target": {"params": {"target_c": {"type": "number", "min": 30, "max": 85}}},
    "turn_on": {"params": {}}, "turn_off": {"params": {}}
  },
  "telemetry": ["temp_c", "power_w"]
}
```

`smart_lock` позначено `"sensitive": true`, дія `unlock` має `"requires": "unlock"` — окремий гранулярний дозвіл.

## 5. Симулятор (`app/simulator/`)

- `engine.py`: тік = occupants.step → фізика всіх девайсів → dirty-персист у `devices.state` → кВт·год акумулюються у 5-хвилинні відліки `resource_usage` з ціною за тарифом на момент ts; WS-пуш `tick`/`device_state`.
- `occupants.py`: детерміновані сценарії буддень/вихідний з jitter ±5 хв (hash дати) — сирова поведінка для звич. `leave`/`return` керують `presence_hall`. П'ятниця: plug_tv «забувають» (сценарій для звіту).
- `tariffs.py`: вікна у хвилинах доби (нині: ніч 0.45 / день 0.85 PLN/кВт·год; вода 0.012 PLN/л).
- Фізика бойлера (перевірена): ΔT/хв = P·60/(c·V) → 2000 Вт ≈ +0.36°C/хв на 80 л; охолодження Ньютона k=0.05/год; водорозбір — зважене змішування з холодною.

## 6. Правила: контракт і рушій (`app/rules/`)

### JSON-контракт

```json
{
  "id": "rule_eco_leave",
  "name": "Економія вдень (робочий день)",
  "type": "dynamic",                     // mandatory | dynamic
  "origin": "user",                      // user | habit | mode | optimizer | calendar
  "created_by": 1,
  "trigger": {"kind": "time", "cron": "0 10 * * 1-5"},   // або
  // {"kind": "telemetry", "device": "boiler_bath", "field": "temp_c", "op": "gt", "value": 85}
  "conditions": [{"device": "x", "field": "power", "op": "eq", "value": "on"}],
  "actions": [{"device": "boiler_bath", "action": "set_mode", "params": {"mode": "off"}}],
  "context_guard": {                      // тільки dynamic
    "expect": [{"device": "presence_hall", "field": "presence", "op": "eq", "value": "away"}],
    "source": "learned",                  // manual | learned | learning (автонавчання)
    "samples": 4,                         // скільки днів підтримує висновок
    "pre_check_min": 5,                   // пре-чек за N хв до спрацювання (дефолт 5)
    "on_no_answer": "execute"             // нема відповіді до T: execute | skip | arbitrate
  },
  "on_mismatch": "arbitrate",            // arbitrate | skip
  "validity": {"date": "2026-12-04"},    // одноразове; АБО {"date_from": "...",
  // "date_to": "..."} — подія-діапазон (R7: відпустка 10–17 = одне правило)
  "priority": 10, "is_active": true
}
```

### Потік виконання (усі кроки без LLM, крім останнього)

1. Кожна віртуальна хвилина: time-тригери через `croniter`, телеметрія-тригери з cooldown 10 хв.
2. `validity` не покриває сьогодні (одноразова дата або діапазон `date_from..date_to`, R7) → тихо ігнорується.
3. **Пре-чек (T−5, тільки dynamic з time-тригером і непорожнім guard):** за
   `pre_check_min` хв до спрацювання guard звіряється з сенсорами; розбіжність →
   `quick_prompts` з `fire_at` + питання в чаті (`rule_executions.status=precheck`).
   Відповідь зберігається одразу, застосовується о T; без відповіді — `on_no_answer`
   (дефолт execute). У `fast` пре-чеки не створюються.
4. `conditions` (чисті предикати) fail → `rule_executions.status=skipped`.
5. Dynamic + `context_guard` fail → **арбітраж**: рядок у `arbitration_requests` (expected/observed + **reasoning/inputs/tokens_est/cost_usd** — N2 Decision Trace) → LLM (structured output) → `execute | skip | delay(20хв) | ask_user` → `ask_user` створює `quick_prompts` (кнопки «в один клік»).
6. Дії виконуються через `engine.do_action(source='rule'|'optimizer')` — кожна дія пише `event_log` + `rule_executions.status=executed`.
7. Правило з `origin='optimizer'` при виконанні списує очікувану економію з `optimizer_plans` у `savings_log` + WS-подія `savings` (банер UI).
8. Спрацювання learning-правила (guard.source=learning) пише `context_snapshots`;
   після накопичення (строга більшість, вікно 3 доби) guard піднімається автоматично.

**Валідатор** (`validator.py`) — єдиний шлях у таблицю `rules` (API, чат-інструмент `create_rule`, прийняття звича, calendar-пропозиція) та спільне ядро перевірок дій для настроїв (`moods/service.py` → `validate_actions`): девайс існує · дія/параметри з маніфесту · cron парситься · **RBAC автора**: `created_by` має право `control`/`unlock` на кожен девайс у actions.

## 7. ШІ-харнес — OpenCode API (`app/ai/llm.py`)

```
POST /api/experimental/generate/text
  {"prompt": "...", "model": {"id": "glm-5.3-flash", "providerID": "opencode-go"}}
→ {"data": {"text": "..."}}
```

- **Транспорт авто**: якщо задано `OPENCODE_BASE_URL`+`OPENCODE_API_TOKEN` → прямий HTTP; інакше → `opencode api post ... --data '<json>'` через subprocess (CLI сам робить discovery+auth — перевірено; ~200 мс накладних).
- Дискавері URL для діагностики: `opencode service status`.
- **Structured outputs поверх текстового API**: `generate_json(prompt, PydanticModel)` → витяг JSON (`_extract_json`, знімає ```-fence) → `model_validate` → 1 авто-retry з текстом помилки. Схеми — `app/ai/schemas.py` (`ArbitrationDecision`, `HabitSuggestion`, `ChatTurn`, `DailySummaryText`, `CalendarProposalOut`, `RuleDraft`, `MoodDraft`).
- Лічильник `calls/tokens_est/errors`; cooldown 5 хв після першої помилки (`available=False`) — усі модулі мають детермінований fallback (арбітр → ask_user; майнер → шаблонна чернетка; чат → «AI офлайн»).
- Фонові задачі за віртуальним часом (`app/jobs.py`): 03:00 оптимізатор (без LLM), 12:00 календар (LLM polish), 23:00 дайджест+підсумок+майнер (1 виклик), 07/12/18:00 AI-кухар холодильника (LLM, fallback-рецепти), кожні 10 хв — sweep термінів продуктів (детермінований). Під час `fast` промотування — скип LLM-задач.

## 8. RBAC (`app/security/`)

- Модель: рядки `permissions(user_id, resource, actions[])`. Ресурси: `device:<id>` · `room:<id>` (покриває девайси кімнати) · `module:rules` · `module:finance` · `module:moods` · `*`. Дії: `control` · `read` · `create_rule` · `unlock` · `*`. Default deny; Owner має `('*','*')`.
- **Три рубежі**: (1) API-dep `require_perm` (403 до бізнес-логіки); (2) валідатор правил (не впустить правило з девайсами поза правами автора); (3) чат: system-prompt містить лише дозволені девайси/дії, а кожен tool-handler перевіряє право ще раз — галюцинація виклику забороненого інструмента відбивається бекендом, модель чесно пояснює відмову.
- Демо-користувачі: **Олег** (owner, все) · **Аліса** (member: спальня, бойлер/кава/вітальня-світло, правила; **без фінансів і дверей**) · **Марк** (guest: лише спальня) · **Typical User** (пресет `full`: усі кімнати + всі модулі, але **без `module:sim`** — інтерфейс без фіч симуляції; issue #50). Симуляція (`/api/sim/*` мутації, чат-тули `sim_*`) — під правом `module:sim control`; власник має його через маску, іншим видається сторінкою Access.
- Auth демо: заголовок `X-User-Id` (перемикач у шапці UI). Задача E3 — замінити на токени.
- **R12, сесії (`security/tokens.py`)**: bearer-сесії мають тип — `admin`
  (демо-оператор, attach до будь-якого акаунта) · `password` (профіль з
  логіном) · `key` (вхід за ключем доступу, **прив'язана** до профілю: attach
  → 403, селектор у UI приховано). TTL 12 год реального часу + revocation
  list. Нові профілі — owner-only через Access (CRUD + ключі, див. FEATURES R12).
- **N3 (#32), вікно дії ключа**: ключ може мати `valid_from/valid_until`
  у **віртуальному** часі (демо живе у віртуальному годиннику — вікно теж
  віртуальне). Вхід поза вікном → 401: до початку «not active yet», після —
  «ключ прострочений» (expired). Хвилинний sweep у `jobs.py` (працює і в
  fast-forward) самознищує ключ (`expired_at`), всі його живі key-сесії
  вмирають на наступному запиті, WS `key_expired` оновлює Access і повертає
  гостя на логін, подія пишеться в журнал рішень R15 (тип `system`,
  decided_by=`system`, tokens=0). Ручне відкликання (`keys/revoke`) — окремий
  статус `revoked`. Ключ без вікна = постійний (R12-поведінка).

## 9. Оптимізатор (`app/optimizer/`)

- Термомодель: `kwh = c·V·ΔT/3600` (η=0.98), час нагріву з P, охолодження k=0.05/год.
- Планувальник (03:00): знайти найдешевше вікно [попит−8год … попит−τнагрів−10хв] (крок 15 хв) перед ранковим попитом (06:30) → створити **mandatory-правило** з `validity={date}` і рядок у `optimizer_plans` (expected_saving_pln + пояснення «Бойлер увімкнеться о 03:20 (0.45 PLN/кВт·год) на 45 хв — заощадить ~2.40 PLN»).
- Виконання — детерміністичне; при спрацюванні правило списує економію в `savings_log` (банер UI «−2.40 PLN»).

## 10. Календар (`app/calendar/`)

**R7 — головний інструмент планування.** Чат і календар — два входи до ОДНОГО
proposal-ядра (`rule_proposals`, валідатор, модалка Підтвердити/Скасувати/
Редагувати — спільний ProposalModal на фронті).

- **Describe-first** (`POST /api/calendar/describe {description}`): одне поле
  «що за подія» → 1–2 LLM-виклики (схема `CalendarDescribeOut`: подія + пак
  operations у контракті propose_mode) → `RuleProposal(kind='calendar',
  meta.event=...)` → WS `proposal_ready`. Fallback при AI-офлайн або двічі
  невалідному паку — **порожня заготовка** → модалка в ручному режимі
  («що має статися» з маніфестів + час/дата, без LLM: `POST /calendar/manual`).
- **Прийняття** — через спільний `POST /api/proposals/{id}/accept` (з
  відредагованим паком і meta): правила компілюються з `origin='calendar'`
  (валідатор + RBAC автора на кожну дію), і ЛИШЕ при accept створюється
  `CalendarEvent(source='user')` з meta пропозиції (reject не лишає сліду в гріді).
- **Діапазони**: `validity {date_from, date_to}` — одна подія-діапазон = одне
  правило (рушій `engine._valid_today` пропускає дні поза діапазоном).
- **Рекурентність**: день тижня в cron (5-те поле), без validity; UI-чіп «Repeat».
- **Місяць-грід** (`GET /api/calendar/grid?month=`): події всіх джерел
  (ics/mock/user) з розгортанням діапазонів по днях + оверайди дня (активні
  правила з validity, що перетинає місяць).
- **Legacy .ics-шлях** лишився: `sync_ics` читає `backend/demo/mock_calendar.ics`
  (сумісно з Google/Apple експортом) у `calendar_events` (source=ics); job 12:00
  для подій на найближчі 24 год створює `calendar_proposals` (детермінована
  чернетка правила-оверайда на дату події + LLM-пояснення), accept → правило
  `origin='calendar'` з `validity.date`. RBAC accept/reject —
  `module:rules create_rule`.

## 11. Схема БД (SQLite, `app/models.py`)

```mermaid
erDiagram
    USER ||--o{ PERMISSION : granted
    USER ||--o{ ACCESS_KEY : issued
    USER ||--o{ RULE : creates
    USER ||--o{ CHAT_MESSAGE : writes
    ROOM ||--o{ DEVICE : contains
    DEVICE ||--o{ EVENT_LOG : emits
    DEVICE ||--o{ RESOURCE_USAGE : consumes
    RULE ||--o{ RULE_EXECUTION : runs
    RULE ||--o{ ARBITRATION_REQUEST : raises
    ARBITRATION_REQUEST ||--o{ QUICK_PROMPT : asks
    HABIT_PROPOSAL ||--o{ RULE : compiles_to
    CALENDAR_PROPOSAL ||--o{ RULE : compiles_to
    CALENDAR_EVENT ||--o{ CALENDAR_PROPOSAL : triggers
    OPTIMIZER_PLAN ||--o{ SAVINGS_LOG : yields
```

| Таблиця | Ключові поля | Призначення |
|---|---|---|
| `users` | name, display_name, role(owner/member/guest), login?, password_hash? (R12: профілі з входом паролем) | мешканці |
| `access_keys` (R12+N3) | user_id, key_hash, key_hint, revoked_at; valid_from?, valid_until?, expired_at? (N3: вікно дії у віртуальному часі + момент самознищення) | ключі доступу: показ один раз, у БД лише хеш; ревокація з Access; ключ із вікном самознищується хвилинним sweep-ом |
| `permissions` | user_id, resource, actions[JSON] | гранулярний RBAC |
| `homes`, `rooms` | name | один дім, 5 кімнат |
| `devices` | **id-стрінг** (`boiler_bath`), room_id, type, config[JSON], state[JSON] | інстанси девайсів; type → Registry |
| `device_types` | type_id, display, icon, physics(generic_switch/generic_sensor), manifest[JSON], source(import/llm) | імпортовані типи (N5): дані користувача, сід не чіпає; на старті → REGISTRY |
| `event_log` | ts, device_id, kind(action/presence/water_draw), payload, source(user/rule/sim/optimizer/ai) | сирова поведінка для дайджесту |
| `tariffs` | kind(kwh/liters), starts_min, ends_min, price | вікна хвилин доби |
| `resource_usage` | ts, device_id(NULL=дім), kind, amount, cost_pln, price | 5-хв відліки лічильників з грошима |
| `rules` | type, origin, created_by, trigger/conditions/actions/context_guard[JSON], on_mismatch, validity, priority, is_active | правила = ДАНІ |
| `rule_executions` | ts, rule_id, status(executed/skipped/arbitrated/delayed/precheck), detail | доказ детермінізму |
| `arbitration_requests` | expected, observed, decision, decided_by, status, **reasoning, inputs, tokens_est, cost_usd** (N2 Decision Trace) | робота арбітра + повний слід рішення для картки «Чому AI так вирішив?» (reasoning пишеться і на fallback; inputs — снапшот сигналів+календаря; tokens — дельта лічильника llm.py) |
| `quick_prompts` | question, options, answer, status(pending/answered/consumed), fire_at | «в один клік»; fire_at = пре-чек, відповідь застосовується о T |
| `context_snapshots` | ts, rule_id, observed | «пам'ять» dynamic-правила: контекст у момент спрацювання (learning + аудит) |
| `habit_proposals` | pattern, explanation, confidence, suggested_rule, status, accepted_as | звича-пропозиції |
| `daily_summaries` | date, digest (ДО LLM), summary_text, tokens_spent | підсумки дня |
| `savings_log` | what, saved_kwh/pln, explanation | Live Feedback |
| `optimizer_plans` | window_start/end, expected_saving_pln, status, explanation | вікна оптимізатора |
| `chat_messages` | user_id, role, content, tool_calls | чат |
| `rule_proposals` | user_id, kind(mode/update/calendar), name, operations[JSON], meta[JSON: event-чернетка R7], status(pending/accepted/rejected) | пропозиції ШІ з чату (E2) і з календаря (R7): один proposal-хаб, пакет create/update-операцій, застосовується лише після підтвердження через валідатор |
| `calendar_events`, `calendar_proposals` | title/starts_at (source: ics | mock | **user** — R7); proposed_rule, status | .ics + події, створені з UI-календаря, + пропозиції |
| `moods` | name, icon, items[JSON-слоти], origin(default/user/ai), created_by, is_active, snapshot | настрої дому (див. MOODS_PLAN.md) |
| `mood_executions` | ts, mood_id, status(executed/partial/restored), applied/skipped[JSON] | доказ активацій/відкатів настроїв |
| `sim_state` | key/value | персист віртуального часу |

## 12. Карта API (всі під префіксом /api, авторизація через X-User-Id)

| Метод, шлях | Право | Призначення |
|---|---|---|
| GET /auth/users, /auth/me | — | список користувачів, свої права (+ session_kind) |
| POST /auth/login | — | вхід: admin / логін+пароль профілю / ключ доступу (R12; N3: ключ поза вікном → 401 expired / not active yet) |
| POST /auth/users, DELETE /auth/users/{id} | owner | створення/видалення профілів (R12; ключ — в одній відповіді; N3: опційне вікно дії ключа valid_from/valid_until) |
| GET /auth/keys, POST /auth/keys/revoke | owner | список ключів і ревокація одним кліком (R12; N3: статуси scheduled/active/expired/revoked + seconds_left) |
| PATCH /auth/permissions | owner | зміна прав |
| GET /rooms | — | снапшот кімнат+девайсів+маніфестів |
| GET /devices/manifests, GET /devices/{id} | — | можливості типів / стан (+config+settings) |
| POST /devices | room:id control | N5: підключити девайс (тип → назва → кімната; live-інстанс у рушії) |
| POST /devices/{id}/move, DELETE /devices/{id} | device:id control (+цільова кімната) / owner | N5: фізичне переміщення між кімнатами / відключення (активні правила блокують 409) |
| GET /device-types | — | N5: каталог типів (вбудовані + імпортовані) |
| POST /device-types/import, /device-types/generate, DELETE /device-types/{id} | owner | N5: імпорт JSON-маніфеста (валідація 422) / LLM-чернетка з опису (503→ручна форма) / видалення імпортованого |
| POST /devices/{id}/action | device:id control (+unlock) | дія над девайсом |
| PATCH /devices/{id}/config, POST /devices/{id}/reset-config | device:id control | кастомізація фіч девайса (A7) |
| GET /fridge/{id}/catalog, /inventory, /meals | device:id read | холодильник: каталог QR, інвентар з термінами, страви слоту |
| POST /fridge/{id}/scan, /remove, /meals/generate | device:id control | ingestion для фізичного QR-сканера / AI-кухар (A6) |
| GET/POST/PATCH/DELETE /rules, POST /rules/validate, POST /rules/{id}/learn-guard, GET /rules/{id}/executions | module:rules create_rule | правила (PATCH/DELETE/learn-guard теж під RBAC) |
| GET /moods, /moods/{id}, /moods/active, /moods/{id}/executions; POST/PUT/DELETE /moods, POST /moods/{id}/activate, /moods/deactivate, POST /moods/generate | module:moods control (перегляд — усім) | настрої: композиції світла+музики+напоїв+фільмів одним кліком |
| GET/POST /chat/history, /chat/message | — | чат (RBAC-фільтровані tools); history повертає tool_calls |
| GET /proposals, POST /proposals/{id}/accept|reject | accept: module:rules create_rule (+валідатор) | E2 Mode Builder: пропозиції ШІ (accept приймає відредагований пакет) |
| GET /chat/prompts, POST /chat/prompts/{id}/answer | — | арбітр «в один клік» |
| GET /habits/proposals, POST …/{id}/accept {as_type}, POST …/{id}/reject | — | звича |
| POST /habits/run-daily | — | форс-прогін AI-задач дня |
| GET /savings, GET /reports/weekly | module:finance read | **ізольований модуль** |
| GET /calendar/grid?month=YYYY-MM | — | R7 місяць-грід: події всіх джерел + оверайди дня одним запитом |
| POST /calendar/describe {description} | module:rules create_rule | R7 describe-first: опис → ШІ → RuleProposal(kind=calendar) (fallback — порожня заготовка) |
| POST /calendar/manual {title} | module:rules create_rule | R7 ручна порожня заготовка (без LLM) |
| GET /calendar/events, /calendar/proposals, POST …/{id}/accept, …/reject | мутації: module:rules create_rule | календар (.ics + user-події) |
| GET /sim/time, POST /sim/speed, /sim/skip, /sim/generate_history, /sim/scenario/stay_home, /sim/scenario/leave_early | — | Time Machine |
| WS /ws | — | snapshot + події дому |

## 13. Що вже верифіковано смоук-тестами

1. Правило `eco_leave` виконалось рівно о 10:00 буднього дня, `rule_executions.status=executed`, **ai.calls=0**.
2. Чат-керування: промпт → LLM → `control_device` → світло ввімкнено (5.5 с, кінцевий ланцюжок OpenCode API → FastAPI → движок).
3. Аліса → «скільки витратили?» → чесна відмова (фінанси поза правами). Марк → «відчини двері» → відмова (девайс поза правами). API-рівень: 403 на `/savings`, `/devices/smart_lock_door/action`.
4. Персист часу: graceful stop → рестарт → продовження з 22:20.
5. Фізика: boost 2000 Вт → +0.36°C/хв (збіг з формулою).
