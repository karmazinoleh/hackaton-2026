"""Structured-output моделі для всіх LLM-викликів (Pydantic = JSON Schema)."""
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class ArbiterOption(BaseModel):
    # str, не Literal: живі моделі іноді пропонують option 'ask_user' або
    # власні варіанти — рушій відфільтрує невідомі (engine._arbitrate)
    value: str
    label: str = ""


class ArbitrationDecision(BaseModel):
    decision: Literal["execute", "skip", "delay", "ask_user"]
    reason: str = ""
    reasoning: str = ""    # повне міркування для Decision Trace Inspector (N2)
    options: list[ArbiterOption] = []


class RuleDraft(BaseModel):
    """Чернетка правила від LLM — проходить rules/validator.py перед записом у БД."""
    name: str
    type: Literal["mandatory", "dynamic"]
    trigger: dict[str, Any]
    conditions: list[dict[str, Any]] = Field(default_factory=list)
    actions: list[dict[str, Any]]
    context_guard: Optional[dict[str, Any]] = None
    # SPEC §6 (розширено R7): {"date": "YYYY-MM-DD"} — одноразове; або
    # {"date_from": "...", "date_to": "..."} — подія-діапазон (одне правило).
    validity: Optional[dict[str, Any]] = None
    mode: Optional[str] = None                   # група «Режим» (E2 Mode Builder)
    explanation: str = ""


class HabitSuggestion(BaseModel):
    explanation: str = ""
    confidence: float = 0.0
    # Фіксований стиль картки звича (R14 UX): LLM дає лише ЧАСТИНИ,
    # фінальне речення компонує майнер за одним шаблоном.
    observation: str = ""   # одне речення «що помітили» (людські назви, час, скільки днів)
    routine: str = ""       # коротка назва звички: "a regular bedtime routine"
    rule: RuleDraft


class DailySummaryText(BaseModel):
    text: str


class ToolCall(BaseModel):
    name: str
    args: dict[str, Any] = Field(default_factory=dict)


class ChatTurn(BaseModel):
    """Протокол tool-calling поверх текстового API."""
    reply: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)


class CalendarProposalOut(BaseModel):
    explanation: str
    rule: RuleDraft


class CalendarProposalOut(BaseModel):
    explanation: str
    rule: RuleDraft


class CalendarEventDraft(BaseModel):
    """Чернетка події календаря з describe-first (R7).

    Рівно один спосіб дат: date (одноразова) АБО date_from+date_to (діапазон).
    time — "HH:MM" початку; без нього подія вважається цілонічною."""
    title: str
    date: Optional[str] = None
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    time: Optional[str] = None


class CalendarDescribeOut(BaseModel):
    """Результат describe-first поля календаря (R7).

    LLM повертає подію + пак operations у ТОМУ САМОМУ контракті, що
    propose_mode (op:create/op:update) — паритет із Mode Builder, одне
    proposal-ядро. Пак проходить validate_operations (валідатор + RBAC)."""
    title: str
    explanation: str = ""
    event: Optional[CalendarEventDraft] = None
    operations: list[dict[str, Any]] = Field(default_factory=list)


class MealProposalOut(BaseModel):
    """Пропозиція страви від кухаря холодильника (time_of_day ставить
    детерміновано за слотом доби — не довіряємо це моделі)."""
    title: str
    ingredients: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    explanation: str = ""
    uses_expiring_soon: bool = False


class MealsOut(BaseModel):
    meals: list[MealProposalOut] = Field(default_factory=list)


class MoodItem(BaseModel):
    """Слот настрою: кімната — людська назва або порожній рядок (весь дім)."""
    slot: str                                        # lights | music | drink | movie
    room: str = ""
    params: dict[str, Any] = Field(default_factory=dict)


class MoodDraft(BaseModel):
    """Чернетка настрою від LLM — проходить moods.service.validate_items
    (а при активації — rules/validator.validate_actions) перед записом у БД."""
    name: str
    icon: str = "✨"
    description: str = ""
    items: list[MoodItem]
    explanation: str = ""


class DeviceTypeField(BaseModel):
    """Схема ОДНОГО поля маніфеста (state/params) для LLM-чернетки типу (N5).
    Після generate_json чернетка проходить ДЕТЕРМІНОВАНУ валідацію
    devices/manifest_schema.validate_manifest — LLM нічого не вирішує сам."""
    type: Literal["enum", "number", "bool", "string"]
    label: str = ""
    values: list[str] = []
    min: Optional[float] = None
    max: Optional[float] = None
    readonly: bool = False


class DeviceTypeAction(BaseModel):
    params: dict[str, DeviceTypeField] = Field(default_factory=dict)


class DeviceTypeDraft(BaseModel):
    """Чернетка типу девайса з опису природною мовою («N5 рівень 3»):
    поля описує користувач, фізика — лише generic (перемикач/сенсор)."""
    type_id: str
    display: str
    icon: str = "🔌"
    physics: Literal["generic_switch", "generic_sensor"] = "generic_switch"
    sensitive: bool = False
    state: dict[str, DeviceTypeField]
    actions: dict[str, DeviceTypeAction]
    telemetry: list[str] = Field(default_factory=list)
    description: str = ""
