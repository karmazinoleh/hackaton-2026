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
    """Слот настрою: кімната — людська назва або порожній рядок (весь дім).
    devices (R11) — явний вибір девайсів слота за id; порожньо = авто-резолвер."""
    slot: str                                        # lights | music | drink | movie
    room: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    devices: list[str] = Field(default_factory=list)


class MoodSchedule(BaseModel):
    """План активації настрою (R11): «увімкни це на Різдво/день народження»."""
    date: str                                        # YYYY-MM-DD
    time: str = "20:00"                              # HH:MM


class MoodDraft(BaseModel):
    """Чернетка настрою від LLM — проходить moods.service.validate_items
    (а при активації — rules/validator.validate_actions) перед записом у БД.
    schedule: якщо користувач назвав свято/дату, коли настрій треба увімкнути."""
    name: str
    icon: str = "✨"
    description: str = ""
    items: list[MoodItem]
    explanation: str = ""
    schedule: MoodSchedule | None = None
