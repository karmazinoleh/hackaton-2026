"""Налаштування дому. Гейт LLM-описань: читати може будь-хто, змінювати — Owner."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ..db import get_db
from ..models import User
from ..prefs import use_llm_descriptions, set_llm_descriptions
from ..security.deps import get_current_user, require_owner

router = APIRouter(prefix="/api", tags=["settings"])


@router.get("/settings")
def read_settings(user: User = Depends(get_current_user), db=Depends(get_db)):
    return {"llm_descriptions": use_llm_descriptions(db)}


class SettingsIn(BaseModel):
    llm_descriptions: bool


@router.put("/settings")
def update_settings(body: SettingsIn,
                    user: User = Depends(require_owner), db=Depends(get_db)):
    set_llm_descriptions(db, body.llm_descriptions)
    return {"llm_descriptions": body.llm_descriptions}
