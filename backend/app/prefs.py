"""Налаштування дому (key-value у sim_state — переживає рестарт).

Гейт LLM-описань (розширення R14): коли вимкнено, майнер звича і підсумки
дня йдуть детермінованим шляхом (app/humanize.py) навіть з живим LLM —
0 токенів, читається так само добре.
"""
from sqlalchemy.orm import Session

from .models import SimState

KEY_LLM_DESCRIPTIONS = "llm_descriptions"   # "1" = LLM (дефолт), "0" = детерміновані тексти


def use_llm_descriptions(db: Session) -> bool:
    row = db.get(SimState, KEY_LLM_DESCRIPTIONS)
    return True if row is None else row.value == "1"


def set_llm_descriptions(db: Session, enabled: bool) -> None:
    db.merge(SimState(key=KEY_LLM_DESCRIPTIONS, value="1" if enabled else "0"))
    db.commit()
