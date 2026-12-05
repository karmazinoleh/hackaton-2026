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
    validity: Optional[dict[str, Any]] = None   # {"date": "YYYY-MM-DD"} — одноразове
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
