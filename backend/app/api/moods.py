"""Настрої (moods): CRUD + активація/відкат + AI-генерація.

RBAC: перегляд — будь-який мешканець; створення/редагування/активація —
module:moods control (гість -> 403). Дефолтні настрої не видаляються і не
редагуються — тільки дублікатом у свій. Далі кожна дія все одно проходить
rules/validator.validate_actions (RBAC ПОВІДОВО на девайс)."""
import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..ai.schemas import MoodDraft
from ..db import get_db
from ..moods import service
from ..moods import ai as moods_ai
from ..models import Mood, MoodExecution, User
from ..security.deps import get_current_user, require_perm

router = APIRouter(prefix="/api/moods", tags=["moods"])


def _mood_public(m: Mood) -> dict:
    return {"id": m.id, "name": m.name, "icon": m.icon, "description": m.description,
            "items": m.items, "origin": m.origin, "created_by": m.created_by,
            "is_active": m.is_active}


class MoodItemIn(BaseModel):
    slot: str
    room_hint: str = ""
    params: dict = {}


class MoodIn(BaseModel):
    name: str
    icon: str = "✨"
    description: str = ""
    items: list[MoodItemIn] = []
    origin: str = "user"          # user | ai (дефолтні створює тільки сид)
    tokens: int = 0               # R15: токени генерації (повертає /moods/generate)


class GenerateIn(BaseModel):
    prompt: str


def _get_or_404(db: Session, mood_id: int) -> Mood:
    m = db.get(Mood, mood_id)
    if not m:
        raise HTTPException(404, "mood not found")
    return m


def _check_edit_rights(db: Session, user: User, m: Mood, changing: bool = True) -> None:
    """Редагування/видалення: автор або власник; дефолтні — недоторканні."""
    if m.origin == "default" and changing:
        raise HTTPException(403, "Default moods cannot be changed. Create your own copy with POST /api/moods.")
    if user.role != "owner" and m.created_by != user.id:
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' did not create "
                                 f"mood “{m.name}”.")


@router.get("")
def list_moods(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return [_mood_public(m) for m in db.query(Mood).order_by(Mood.id).all()]


@router.get("/active")
def active_mood(db: Session = Depends(get_db)):
    m = db.query(Mood).filter(Mood.is_active.is_(True)).first()
    return _mood_public(m) if m else None


@router.get("/{mood_id}")
def get_mood(mood_id: int, db: Session = Depends(get_db)):
    return _mood_public(_get_or_404(db, mood_id))


@router.get("/{mood_id}/executions")
def mood_executions(mood_id: int, limit: int = 20, db: Session = Depends(get_db)):
    rows = (db.query(MoodExecution).filter(MoodExecution.mood_id == mood_id)
            .order_by(MoodExecution.id.desc()).limit(limit).all())
    return [{"ts": r.ts, "status": r.status, "applied": r.applied,
             "skipped": r.skipped, "user_id": r.user_id} for r in rows]


@router.post("")
def create_mood(body: MoodIn, request: Request,
                user: User = Depends(require_perm("module:moods", "control")),
                db: Session = Depends(get_db)):
    items = [it.model_dump() for it in body.items]
    ok, errors = service.validate_items(db, items)
    if not ok:
        raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": errors})
    origin = body.origin if body.origin in ("user", "ai") else "user"
    m = Mood(name=body.name, icon=body.icon or "✨", description=body.description,
             items=items, origin=origin, created_by=user.id, is_active=False,
             created=request.app.state.rt.clock.now(),
             tokens=body.tokens if origin == "ai" else 0)
    db.add(m)
    db.commit()
    return {"ok": True, "id": m.id}


@router.put("/{mood_id}")
def update_mood(mood_id: int, body: MoodIn, request: Request,
                user: User = Depends(require_perm("module:moods", "control")),
                db: Session = Depends(get_db)):
    m = _get_or_404(db, mood_id)
    _check_edit_rights(db, user, m)
    items = [it.model_dump() for it in body.items]
    ok, errors = service.validate_items(db, items)
    if not ok:
        raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": errors})
    m.name, m.icon, m.description, m.items = body.name, body.icon or "✨", \
        body.description, items
    db.commit()
    return {"ok": True, "id": m.id}


@router.delete("/{mood_id}")
def delete_mood(mood_id: int,
                user: User = Depends(require_perm("module:moods", "control")),
                db: Session = Depends(get_db)):
    m = _get_or_404(db, mood_id)
    if m.origin == "default":
        raise HTTPException(403, "Default moods cannot be deleted.")
    _check_edit_rights(db, user, m)
    db.delete(m)
    db.commit()
    return {"ok": True}


@router.post("/{mood_id}/activate")
def activate_mood(mood_id: int, request: Request,
                  user: User = Depends(require_perm("module:moods", "control")),
                  db: Session = Depends(get_db)):
    m = _get_or_404(db, mood_id)
    rt = request.app.state.rt
    return service.activate(db, rt, user, m)


@router.post("/deactivate")
def deactivate_mood(request: Request,
                    user: User = Depends(require_perm("module:moods", "control")),
                    db: Session = Depends(get_db)):
    rt = request.app.state.rt
    return service.deactivate(db, rt, user)


@router.post("/generate")
async def generate_mood(body: GenerateIn, request: Request,
                        user: User = Depends(require_perm("module:moods", "control")),
                        db: Session = Depends(get_db)):
    """AI-чернетка настрою з опису природною мовою (у БД НЕ пишеться).

    LLM недоступний -> детермінований fallback за ключовими словами."""
    rt = request.app.state.rt
    prompt = moods_ai.build_prompt(db, body.prompt)
    if not rt.llm.available:
        return moods_ai.fallback(body.prompt)
    try:
        before = rt.llm.tokens_est
        draft: MoodDraft = await asyncio.to_thread(
            rt.llm.generate_json, prompt, MoodDraft)
        tokens = rt.llm.tokens_est - before   # R15: ціна генерації (фронт передає у POST /moods)
    except Exception:
        return moods_ai.fallback(body.prompt)
    ok, errors, warnings = moods_ai.validate_draft(db, draft)
    return {"source": "ai", "ok": ok, "errors": errors, "warnings": warnings,
            "draft": moods_ai.draft_to_payload(draft),
            "explanation": draft.explanation, "tokens": tokens}
