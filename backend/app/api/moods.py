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
from ..moods import scheduler, service
from ..moods import ai as moods_ai
from ..models import Mood, MoodExecution, MoodProposal, User
from ..security.deps import get_current_user, require_perm

router = APIRouter(prefix="/api/moods", tags=["moods"])


def _mood_public(m: Mood) -> dict:
    return {"id": m.id, "name": m.name, "icon": m.icon, "description": m.description,
            "items": m.items, "origin": m.origin, "created_by": m.created_by,
            "is_active": m.is_active, "actions": m.actions or [],
            "schedule": m.schedule}


class MoodItemIn(BaseModel):
    slot: str
    room_hint: str = ""
    params: dict = {}
    devices: list[str] = []      # R11: явний вибір девайсів слоту (id)


class ActionIn(BaseModel):
    """Дія-наслідок настрою (формат правил): виконується рушієм при активації."""
    device: str
    action: str
    params: dict = {}


class ScheduleIn(BaseModel):
    date: str                     # YYYY-MM-DD
    time: str                     # HH:MM


class MoodIn(BaseModel):
    name: str
    icon: str = "✨"
    description: str = ""
    items: list[MoodItemIn] = []
    actions: list[ActionIn] = []  # R11: дії-наслідки
    schedule: ScheduleIn | None = None   # R11: план активації
    origin: str = "user"          # user | ai (дефолтні створює тільки сид)


class GenerateIn(BaseModel):
    prompt: str


def _get_or_404(db: Session, mood_id: int) -> Mood:
    m = db.get(Mood, mood_id)
    if not m:
        raise HTTPException(404, "mood not found")
    return m


def _validate_payload(db: Session, user: User, body: MoodIn, request: Request):
    """Спільна валідація збереження (create/update): слоти + явний вибір
    девайсів, дії-наслідки через СПІЛЬНЕ ЯДРО validate_actions (маніфести
    + RBAC), розклад — parse_schedule. Повертає (items, schedule, errors)."""
    items = [it.model_dump() for it in body.items]
    _, errors = service.validate_items(db, items)
    from ..rules.validator import validate_actions
    for i, errs in enumerate(
            validate_actions(db, [a.model_dump() for a in body.actions], user)):
        if errs:
            errors.extend(errs)
    schedule, sc_errors = scheduler.parse_schedule(
        body.schedule.model_dump() if body.schedule else None,
        request.app.state.rt.clock.now())
    errors.extend(sc_errors)
    return items, schedule, errors


def _broadcast_schedule(rt, m: Mood) -> None:
    """WS: розклад настрою змінився (створено/оновлено/знято)."""
    sc = m.schedule or {}
    rt.hub.broadcast_sync("mood_scheduled", {
        "id": m.id, "name": m.name, "icon": m.icon,
        "status": "scheduled" if sc.get("date") else "cancelled",
        "by": "", "at": f"{sc.get('date', '')} {sc.get('time', '')}".strip()})


def _check_edit_rights(db: Session, user: User, m: Mood, changing: bool = True) -> None:
    """Редагування/видалення: автор або власник; дефолтні — недоторканні."""
    if m.origin == "default" and changing:
        raise HTTPException(403, "дефолтний настрій не змінюється — створіть "
                                 "собі копію через POST /api/moods")
    if user.role != "owner" and m.created_by != user.id:
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' не автор "
                                 f"настрою «{m.name}»")


@router.get("")
def list_moods(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return [_mood_public(m) for m in db.query(Mood).order_by(Mood.id).all()]


@router.get("/active")
def active_mood(db: Session = Depends(get_db)):
    m = db.query(Mood).filter(Mood.is_active.is_(True)).first()
    return _mood_public(m) if m else None


# ---------- пропозиції ШІ (R11b): ШІ не створює настрій сам ----------
# ВАЖЛИВО: маршрути /proposals оголошені ДО /{mood_id}, щоб не з'їдались.

def _proposal_public(p: MoodProposal) -> dict:
    return {"id": p.id, "user_id": p.user_id, "kind": p.kind, "name": p.name,
            "explanation": p.explanation, "payload": p.payload,
            "status": p.status, "created": p.created}


@router.get("/proposals")
def list_mood_proposals(user: User = Depends(get_current_user),
                        db: Session = Depends(get_db)):
    rows = (db.query(MoodProposal).filter(MoodProposal.status == "pending")
            .order_by(MoodProposal.id.desc()).limit(20).all())
    return [_proposal_public(p) for p in rows]


@router.post("/proposals/{pid}/accept")
def accept_mood_proposal(pid: int, request: Request,
                         user: User = Depends(require_perm("module:moods", "control")),
                         db: Session = Depends(get_db)):
    """Підтвердження пропозиції ШІ — єдина точка, де ШІ-настрій/розклад стає
    реальністю. Повторна валідація проти КОРИСТУВАЧА, ЩО ПІДТВЕРДЖУЄ
    (другий рубіж RBAC, як у Mode Builder)."""
    rt = request.app.state.rt
    p = db.get(MoodProposal, pid)
    if not p:
        raise HTTPException(404, "proposal not found")
    if p.status != "pending":
        raise HTTPException(409, f"пропозиція вже {p.status}")
    if user.role != "owner" and p.user_id != user.id:
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' не автор "
                                 f"пропозиції «{p.name}»")

    if p.kind == "schedule":
        mood = db.get(Mood, p.payload.get("mood_id"))
        if not mood:
            raise HTTPException(404, "настрій пропозиції вже не існує")
        if mood.is_active:
            raise HTTPException(409, "настрій уже активний — спершу вимкніть його")
        schedule, errors = scheduler.parse_schedule(
            p.payload.get("schedule"), rt.clock.now())
        if errors:
            raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": errors})
        mood.schedule = schedule
        db.commit()
        _broadcast_schedule(rt, mood)
        p.status = "accepted"
        db.commit()
        rt.hub.broadcast_sync("mood_proposal_accepted", {
            "id": pid, "name": p.name, "kind": p.kind, "by": user.display_name,
            "mood_id": mood.id})
        return {"ok": True, "kind": "schedule", "mood_id": mood.id,
                "schedule": schedule}

    # kind == create: знову через спільне ядро (могли змінитися девайси/права)
    norm, errors = service.validate_mood_payload(db, user, p.payload,
                                                 rt.clock.now())
    if errors:
        raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": errors})
    m = service.create_mood_from_payload(db, user, norm, rt.clock.now(),
                                         origin="ai")
    p.status = "accepted"
    db.commit()
    rt.hub.broadcast_sync("mood_created", {"id": m.id, "name": m.name,
                                            "by": user.display_name})
    rt.hub.broadcast_sync("mood_proposal_accepted", {
        "id": pid, "name": p.name, "kind": p.kind, "by": user.display_name,
        "mood_id": m.id})
    if norm["schedule"]:
        _broadcast_schedule(rt, m)
    return {"ok": True, "kind": "create", "mood_id": m.id}


@router.post("/proposals/{pid}/reject")
def reject_mood_proposal(pid: int, request: Request,
                         user: User = Depends(require_perm("module:moods", "control")),
                         db: Session = Depends(get_db)):
    p = db.get(MoodProposal, pid)
    if not p:
        raise HTTPException(404, "proposal not found")
    if p.status != "pending":
        raise HTTPException(409, f"пропозиція вже {p.status}")
    if user.role != "owner" and p.user_id != user.id:
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' не автор "
                                 f"пропозиції «{p.name}»")
    p.status = "rejected"
    db.commit()
    request.app.state.rt.hub.broadcast_sync("mood_proposal_rejected", {
        "id": pid, "name": p.name, "by": user.display_name})
    return {"ok": True}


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
    items, schedule, errors = _validate_payload(db, user, body, request)
    if errors:
        raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": errors})
    origin = body.origin if body.origin in ("user", "ai") else "user"
    m = Mood(name=body.name, icon=body.icon or "✨", description=body.description,
             items=items, actions=[a.model_dump() for a in body.actions],
             schedule=schedule, origin=origin, created_by=user.id, is_active=False,
             created=request.app.state.rt.clock.now())
    db.add(m)
    db.commit()
    _broadcast_schedule(request.app.state.rt, m)
    return {"ok": True, "id": m.id}


@router.put("/{mood_id}")
def update_mood(mood_id: int, body: MoodIn, request: Request,
                user: User = Depends(require_perm("module:moods", "control")),
                db: Session = Depends(get_db)):
    m = _get_or_404(db, mood_id)
    _check_edit_rights(db, user, m)
    items, schedule, errors = _validate_payload(db, user, body, request)
    if errors:
        raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": errors})
    m.name, m.icon, m.description, m.items = body.name, body.icon or "✨", \
        body.description, items
    m.actions = [a.model_dump() for a in body.actions]
    m.schedule = schedule
    db.commit()
    _broadcast_schedule(request.app.state.rt, m)
    return {"ok": True, "id": m.id}


@router.post("/{mood_id}/schedule")
def schedule_mood(mood_id: int, body: ScheduleIn, request: Request,
                  user: User = Depends(require_perm("module:moods", "control")),
                  db: Session = Depends(get_db)):
    """Запланувати настрій на дату/час (R11). Спрацює детерміністично
    від імені автора (дефолтні — від Owner), через той самий валідатор."""
    m = _get_or_404(db, mood_id)
    if m.is_active:
        raise HTTPException(409, "настрій уже активний — спершу вимкніть його")
    sc, errors = scheduler.parse_schedule(body.model_dump(),
                                          request.app.state.rt.clock.now())
    if errors:
        raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": errors})
    m.schedule = sc
    db.commit()
    _broadcast_schedule(request.app.state.rt, m)
    return {"ok": True, "schedule": m.schedule}


@router.delete("/{mood_id}/schedule")
def unschedule_mood(mood_id: int, request: Request,
                    user: User = Depends(require_perm("module:moods", "control")),
                    db: Session = Depends(get_db)):
    m = _get_or_404(db, mood_id)
    m.schedule = None
    db.commit()
    request.app.state.rt.hub.broadcast_sync("mood_scheduled", {
        "id": m.id, "name": m.name, "icon": m.icon, "status": "cancelled",
        "by": user.display_name, "at": ""})
    return {"ok": True}


@router.delete("/{mood_id}")
def delete_mood(mood_id: int,
                user: User = Depends(require_perm("module:moods", "control")),
                db: Session = Depends(get_db)):
    m = _get_or_404(db, mood_id)
    if m.origin == "default":
        raise HTTPException(403, "дефолтний настрій не видаляється")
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
    prompt = moods_ai.build_prompt(db, body.prompt, rt.clock.now())
    if not rt.llm.available:
        return moods_ai.fallback(body.prompt)
    try:
        draft: MoodDraft = await asyncio.to_thread(
            rt.llm.generate_json, prompt, MoodDraft)
    except Exception:
        return moods_ai.fallback(body.prompt)
    ok, errors, warnings = moods_ai.validate_draft(db, draft)
    # розклад з чернетки — та сама перевірка, що й при збереженні
    sc, sc_errors = scheduler.parse_schedule(
        draft.schedule.model_dump() if draft.schedule else None, rt.clock.now())
    errors = errors + sc_errors
    ok = ok and not sc_errors
    return {"source": "ai", "ok": ok, "errors": errors, "warnings": warnings,
            "draft": moods_ai.draft_to_payload(draft),
            "explanation": draft.explanation}
