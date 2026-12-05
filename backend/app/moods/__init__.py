"""Настрої дому (moods): узгоджені композиції світла, музики, напоїв і фільмів.

Див. docs/MOODS_PLAN.md. Архітектурні правила (AGENTS.md):
  - дії девайсів проходять ТІЛЬКИ через rules/validator.py (validate_actions);
  - LLM — тільки через ai/llm.py, з детермінованим fallback на пресети;
  - віртуальний час — rt.clock.now().
"""
from .presets import DEFAULT_MOODS  # noqa: F401
from .service import (SLOTS, activate, deactivate, resolve,  # noqa: F401
                      validate_items)
