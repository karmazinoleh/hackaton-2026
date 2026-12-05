"""Structured-output моделі для всіх LLM-викликів (Pydantic = JSON Schema)."""
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class ArbiterOption(BaseModel):
    value: Literal["execute", "skip", "delay"]
    label: str = ""


class ArbitrationDecision(BaseModel):
    decision: Literal["execute", "skip", "delay", "ask_user"]
    reason: str = ""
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
    explanation: str
    confidence: float = 0.0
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
