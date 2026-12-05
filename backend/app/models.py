"""Усі таблиці БД в одному файлі — див. docs/SPEC.md (розділ 'Схема БД').

Доменна домовленість: home_id скрізь = 1 (один будинок на демо-інсталяцію).
"""
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


# ---------- Користувачі та RBAC ----------

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    display_name: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(16), default="member")  # owner | member | guest
    # R12: профіль може мати власний логін для входу паролем (у сид-юзерів — None,
    # вони «підключаються» з admin-сесії через attach, як і раніше).
    login: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    password_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)


class AccessKey(Base):
    """R12: унікальний ключ доступу до профілю (вхід без пароля і без логіна).

    У БД зберігається ЛИШЕ хеш — сам ключ показують власнику один раз при
    створенні ( або ротації ). key_hint — останні 4 символи для списку в UI.
    """
    __tablename__ = "access_keys"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    key_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    key_hint: Mapped[str] = mapped_column(String(8), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # N3 (#32): вікно дії у ВІРТУАЛЬНОМУ часі (демо живе у віртуальному годиннику).
    # None = ключ постійний (R12-поведінка). Після valid_until ключ анулюється
    # сам (expired_at, хвилинний sweep у jobs.py), його key-сесії вмирають.
    valid_from: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expired_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Permission(Base):
    """Гранулярні дозволи. resource: 'device:<id>' | 'room:<id>' | 'module:rules'
    | 'module:finance' | '*' ; actions: список, напр. ["control","read"] або ["*"]."""
    __tablename__ = "permissions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    resource: Mapped[str] = mapped_column(String(64))
    actions: Mapped[list] = mapped_column(JSON, default=list)


# ---------- Дім ----------

class Home(Base):
    __tablename__ = "homes"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), default="Home")


class Room(Base):
    __tablename__ = "rooms"
    id: Mapped[int] = mapped_column(primary_key=True)
    home_id: Mapped[int] = mapped_column(Integer, default=1)
    name: Mapped[str] = mapped_column(String(32))
    # Геометрія плану квартири для UI: {"x":0,"y":0,"w":16,"h":3} — клітинки
    # сітки 16×12 (1 клітинка ≈ 32px на екрані). None = кімната без розміщення.
    plan_rect: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class Device(Base):
    __tablename__ = "devices"
    id: Mapped[str] = mapped_column(String(48), primary_key=True)  # 'boiler_bath'
    room_id: Mapped[str] = mapped_column(ForeignKey("rooms.id"))
    type: Mapped[str] = mapped_column(String(32))  # 'boiler' -> DeviceRegistry
    name: Mapped[str] = mapped_column(String(64))
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    state: Mapped[dict] = mapped_column(JSON, default=dict)


class DeviceType(Base):
    """Імпортований тип девайса через JSON-маніфест (N5, issue #44): той самий
    формат, що ClassVar manifest у плагінах. Валідація детермінована
    (devices/manifest_schema.py), фізика — generic (перемикач/сенсор, чесно
    вказано у physics). Таблиця належить КОРИСТУВАЧУ: сід її не чіпає,
    типи переживають рестарти і реєструються у REGISTRY на старті
    (registry.load_imported → generic-клас з ClassVar-маніфестом)."""
    __tablename__ = "device_types"
    type_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    display: Mapped[str] = mapped_column(String(64))
    icon: Mapped[str] = mapped_column(String(16), default="🔌")
    physics: Mapped[str] = mapped_column(String(32), default="generic_switch")
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False)
    manifest: Mapped[dict] = mapped_column(JSON, default=dict)
    source: Mapped[str] = mapped_column(String(16), default="import")  # import | llm
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"),
                                                    nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)


# ---------- Телеметрія ----------

class EventLog(Base):
    """Дискретні події (дії, присутність, водорозбір). Живе тут для AI-дайджесту/майнера."""
    __tablename__ = "event_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, index=True)
    device_id: Mapped[str] = mapped_column(String(48), index=True)
    kind: Mapped[str] = mapped_column(String(32))   # action | presence | water_draw | state
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    source: Mapped[str] = mapped_column(String(16))  # user | rule | sim | optimizer | ai | system


class Tariff(Base):
    """Тарифи як вікна хвилин доби. kind: 'kwh' | 'liters'."""
    __tablename__ = "tariffs"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))
    starts_min: Mapped[int] = mapped_column(Integer)  # 0..1439
    ends_min: Mapped[int] = mapped_column(Integer)
    price: Mapped[float] = mapped_column(Float)      # PLN за одиницю


class ProviderPlan(Base):
    """План постачання електроенергії (E1). slots МУСЯТЬ покривати 1440 хв без
    перерв (перевірка: economy.core.check_slots_cover, при сіді та при switch).
    Поточний план (is_current) = дзеркало kwh-рядків tariffs."""
    __tablename__ = "provider_plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(64))
    monthly_fee_pln: Mapped[float] = mapped_column(Float, default=0.0)
    slots: Mapped[list] = mapped_column(JSON, default=list)  # [{starts_min, ends_min, price_pln_kwh}]
    is_current: Mapped[bool] = mapped_column(Boolean, default=False)


class ResourceUsage(Base):
    """5-хвилинні відліки лічильників + вартість за тарифом на момент ts."""
    __tablename__ = "resource_usage"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, index=True)
    device_id: Mapped[str | None] = mapped_column(String(48), nullable=True)  # None = загальнодомове
    kind: Mapped[str] = mapped_column(String(8))     # kwh | liters
    amount: Mapped[float] = mapped_column(Float)
    cost_pln: Mapped[float] = mapped_column(Float)
    price: Mapped[float] = mapped_column(Float)


# ---------- Правила ----------

class Rule(Base):
    """Правило = ДАНІ, не код. Див. контракт у docs/SPEC.md."""
    __tablename__ = "rules"
    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    home_id: Mapped[int] = mapped_column(Integer, default=1)
    name: Mapped[str] = mapped_column(String(128))
    type: Mapped[str] = mapped_column(String(16))     # mandatory | dynamic
    origin: Mapped[str] = mapped_column(String(16))   # user | habit | mode | optimizer | calendar
    created_by: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    mode: Mapped[str | None] = mapped_column(String(64), nullable=True)  # група "Режим"
    trigger: Mapped[dict] = mapped_column(JSON)
    conditions: Mapped[list] = mapped_column(JSON, default=list)
    actions: Mapped[list] = mapped_column(JSON, default=list)
    context_guard: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # тільки dynamic
    on_mismatch: Mapped[str] = mapped_column(String(16), default="arbitrate")
    validity: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {"date":"2026-12-04"} для calendar
    priority: Mapped[int] = mapped_column(Integer, default=10)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    explanation: Mapped[str] = mapped_column(String(256), default="")


class RuleExecution(Base):
    """Доказ детермінізму: лог кожного спрацювання (включно зі skip)."""
    __tablename__ = "rule_executions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, index=True)
    rule_id: Mapped[str] = mapped_column(String(48), index=True)
    status: Mapped[str] = mapped_column(String(16))   # executed | skipped | arbitrated | delayed
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class ArbitrationRequest(Base):
    __tablename__ = "arbitration_requests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, index=True)
    rule_id: Mapped[str] = mapped_column(String(48))
    expected: Mapped[dict] = mapped_column(JSON)
    observed: Mapped[dict] = mapped_column(JSON)
    decision: Mapped[str | None] = mapped_column(String(16), nullable=True)  # execute|skip|delay|ask_user
    reason: Mapped[str] = mapped_column(String(512), default="")
    decided_by: Mapped[str] = mapped_column(String(16), default="ai")  # ai | user | fallback
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | resolved
    # Decision Trace Inspector (N2): reasoning пишеться і на fallback
    # (детермінований текст), inputs — снапшот сигналів на момент арбітражу
    # (правило, сенсори зі свіжістю, календар дня); cost_usd — оцінна вартість.
    reasoning: Mapped[str] = mapped_column(String(2048), default="")
    inputs: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    # R15: скільки estimated-токенів коштувало це рішення (дельта llm.tokens_est;
    # fallback/пре-чек без LLM = 0)
    tokens: Mapped[int] = mapped_column(Integer, default=0)


class QuickPrompt(Base):
    """Інтерактивне питання арбітра «в один клік»."""
    __tablename__ = "quick_prompts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    arbitration_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    question: Mapped[str] = mapped_column(String(512))
    options: Mapped[list] = mapped_column(JSON, default=list)  # [{"label","value"}]
    answer: Mapped[str | None] = mapped_column(String(64), nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | answered | consumed
    # пре-чек (T-5): плановий час спрацювання правила. Відповідь зберігається
    # одразу, але ЗАСТОСОВУЄТЬСЯ рушієм у момент fire_at (не при кліку).
    fire_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)


class ContextSnapshot(Base):
    """«Пам'ять» динамічного правила: що відбувалось у момент спрацювання.

    Джерело для автозакріплення context_guard (learning-режим) та аудит
    «чому арбітр запитав саме тоді»."""
    __tablename__ = "context_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, index=True)
    rule_id: Mapped[str] = mapped_column(String(48), index=True)
    observed: Mapped[dict] = mapped_column(JSON, default=dict)


# ---------- Звича / AI ----------

class HabitProposal(Base):
    __tablename__ = "habit_proposals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    home_id: Mapped[int] = mapped_column(Integer, default=1)
    created: Mapped[datetime] = mapped_column(DateTime)
    pattern: Mapped[dict] = mapped_column(JSON)          # сировий патерн від майнера
    explanation: Mapped[str] = mapped_column(String(512))
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    source_days: Mapped[list] = mapped_column(JSON, default=list)  # ISO-даті поспіль (streak)
    suggested_rule: Mapped[dict] = mapped_column(JSON)   # готовий чернетку правила
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|accepted|rejected
    tokens: Mapped[int] = mapped_column(Integer, default=0)  # R15: токени LLM-складання
    accepted_as: Mapped[str | None] = mapped_column(String(16), nullable=True)  # mandatory|dynamic
    pattern_key: Mapped[str | None] = mapped_column(String(160), index=True,
                                                    nullable=True)  # клас|бакет|послідовність
    day_class: Mapped[str] = mapped_column(String(8), default="mixed")  # weekday|weekend|mixed
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime,
                                                         nullable=True)  # кулдаун повтору


class DailySummary(Base):
    __tablename__ = "daily_summaries"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    date: Mapped[str] = mapped_column(String(10), index=True)  # '2026-12-04'
    digest: Mapped[dict] = mapped_column(JSON, default=dict)   # компактне зведення ДО LLM
    summary_text: Mapped[str] = mapped_column(String(2048), default="")
    tokens_spent: Mapped[int] = mapped_column(Integer, default=0)
    created: Mapped[datetime] = mapped_column(DateTime)


class SavingsLog(Base):
    """Live Feedback: конкретний внесок моделі з поясненням."""
    __tablename__ = "savings_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, index=True)
    device_id: Mapped[str | None] = mapped_column(String(48), nullable=True)
    what: Mapped[str] = mapped_column(String(256))
    saved_kwh: Mapped[float] = mapped_column(Float, default=0.0)
    saved_liters: Mapped[float] = mapped_column(Float, default=0.0)
    saved_pln: Mapped[float] = mapped_column(Float, default=0.0)
    explanation: Mapped[str] = mapped_column(String(512), default="")


class OptimizerPlan(Base):
    __tablename__ = "optimizer_plans"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime)
    device_id: Mapped[str] = mapped_column(String(48))
    window_start: Mapped[datetime] = mapped_column(DateTime)
    window_end: Mapped[datetime] = mapped_column(DateTime)
    expected_saving_pln: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(16), default="planned")  # planned|done|skipped
    explanation: Mapped[str] = mapped_column(String(512), default="")


# ---------- Чат і календар ----------

class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime)
    role: Mapped[str] = mapped_column(String(16))       # user | assistant
    content: Mapped[str] = mapped_column(String(4096))
    tool_calls: Mapped[list | None] = mapped_column(JSON, nullable=True)
    tokens: Mapped[int] = mapped_column(Integer, default=0)  # R15: сумарні токени LLM-ходів відповіді


class RuleProposal(Base):
    """Пропозиція ШІ з чату (E2 Mode Builder): пакет операцій над правилами.

    operations: [{"op":"create","rule":{...}} |
                {"op":"update","rule_id":"...","changes":{"trigger":{...},"actions":[...]}}]
    НІЧОГО не застосовується до дому до accept: користувач бачить модалку
    (Підтвердити/Скасувати/Редагувати), застосування — лише через validator.py.
    """
    __tablename__ = "rule_proposals"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), index=True)
    created: Mapped[datetime] = mapped_column(DateTime)
    kind: Mapped[str] = mapped_column(String(16), default="mode")  # mode | update
    name: Mapped[str] = mapped_column(String(128))
    explanation: Mapped[str] = mapped_column(String(512), default="")
    operations: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|accepted|rejected
    tokens: Mapped[int] = mapped_column(Integer, default=0)  # R15: токени ходу чату-джерела (0: атрибуція на ході)
    # R7 календар: чернетка події, з якої створена пропозиція ({"event": {
    #   "title": ..., "date"/"date_from"/"date_to": "YYYY-MM-DD", "time": "HH:MM"}}).
    # CalendarEvent(source='user') створюється лише при accept пропозиції.
    meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class CalendarEvent(Base):
    __tablename__ = "calendar_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(256))
    starts_at: Mapped[datetime] = mapped_column(DateTime)
    ends_at: Mapped[datetime] = mapped_column(DateTime)
    source: Mapped[str] = mapped_column(String(16), default="ics")  # ics | mock | user


class CalendarProposal(Base):
    __tablename__ = "calendar_proposals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(Integer, ForeignKey("calendar_events.id"))
    created: Mapped[datetime] = mapped_column(DateTime, index=True)  # R15: момент пропозиції (для періоду)
    explanation: Mapped[str] = mapped_column(String(512))
    proposed_rule: Mapped[dict] = mapped_column(JSON)   # правило-оверайд на конкретну дату
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|accepted|rejected
    tokens: Mapped[int] = mapped_column(Integer, default=0)  # R15: токени LLM-пояснення


# ---------- Настрої (moods) ----------

class Mood(Base):
    """Настрій = узгоджений набір слотів (світло+музика+напій+фільм), що
    вмикається одним кліком. Слоти резолвляться у конкретні девайси ПРИ
    активації — тому настрій переживає заміну девайсів. Див. docs/MOODS_PLAN.md."""
    __tablename__ = "moods"
    id: Mapped[int] = mapped_column(primary_key=True)
    home_id: Mapped[int] = mapped_column(Integer, default=1)
    name: Mapped[str] = mapped_column(String(64))
    icon: Mapped[str] = mapped_column(String(16), default="✨")
    description: Mapped[str] = mapped_column(String(256), default="")
    items: Mapped[list] = mapped_column(JSON, default=list)  # [{slot, room_hint, params}]
    origin: Mapped[str] = mapped_column(String(16), default="user")  # default | user | ai
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    created: Mapped[datetime] = mapped_column(DateTime)
    tokens: Mapped[int] = mapped_column(Integer, default=0)  # R15: токени генерації чернетки (для origin='ai')
    # снапшот станів ДО активації як список «відкатних» дій — для deactivate
    snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class MoodExecution(Base):
    """Журнал активацій/відкатів настроїв (доказ детермінізму, як rule_executions)."""
    __tablename__ = "mood_executions"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, index=True)
    mood_id: Mapped[int] = mapped_column(ForeignKey("moods.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(16))    # executed | partial | restored
    applied: Mapped[list] = mapped_column(JSON, default=list)   # [{device, action, params}]
    skipped: Mapped[list] = mapped_column(JSON, default=list)   # + errors[] чому пропущено


# ---------- Розумний холодильник (A6): каталог QR-продуктів, інвентар, страви ----------

class FoodItem(Base):
    """Каталог продуктів: QR-код (сканер холодильника) -> ім'я/категорія/термін.
    Термін придатності конкретного екземпляра рахується від дати скану:
    expires_at = added_at + shelf_life_days."""
    __tablename__ = "food_items"
    code: Mapped[str] = mapped_column(String(64), primary_key=True)  # 'smarthome:food:milk'
    name: Mapped[str] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(String(16))   # dairy|meat|fish|eggs|veg|fruit|grain|bakery|...
    shelf_life_days: Mapped[int] = mapped_column(Integer)


class FridgeInventory(Base):
    """Один запис = продукт у холодильнику (після QR-скану).
    status: active -> consumed (з'їли) | discarded (викинули) | expired (минув термін)."""
    __tablename__ = "fridge_inventory"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(String(48), index=True)
    food_code: Mapped[str] = mapped_column(String(64), index=True)
    qty: Mapped[float] = mapped_column(Float, default=1.0)
    added_at: Mapped[datetime] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)


class MealProposal(Base):
    """Пропозиція страви від AI-кухаря (source='llm') або детермінованого
    фолбеку (source='draft' — працює завжди, навіть без LLM).
    Одна пропозиція на слот доби: breakfast | lunch | dinner | snack."""
    __tablename__ = "meal_proposals"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(String(48), index=True)
    slot_date: Mapped[str] = mapped_column(String(10), index=True)   # '2026-12-05'
    time_of_day: Mapped[str] = mapped_column(String(16), index=True)
    title: Mapped[str] = mapped_column(String(128))
    ingredients: Mapped[list] = mapped_column(JSON, default=list)
    missing: Mapped[list] = mapped_column(JSON, default=list)        # чого не вистачає (підказка для покупок)
    explanation: Mapped[str] = mapped_column(String(512), default="")
    uses_expiring_soon: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(8), default="draft")  # llm | draft
    created: Mapped[datetime] = mapped_column(DateTime)


# ---------- стан симулятора ----------

class SimState(Base):
    """Ключ-значення: збереження віртуального часу/швидкості між рестартами."""
    __tablename__ = "sim_state"
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[str] = mapped_column(String(64))
