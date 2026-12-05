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
