"""DEMO API: керування віртуальним часом + сценарії для показу суддям.

Мутації часу — фіча симуляції/демо: вимагають право module:sim control
(issue #50: профіль з усіма правами, але без симуляції). GET /sim/time
лишається відкритим — поточний час дому показує топбар для всіх.
"""
import asyncio
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..security.deps import require_perm

# Право «керувати демо-часом»: owner має його через маску ('*','*'),
# інші профілі — лише через явний грант module:sim (сторінка Access).
require_sim = require_perm("module:sim", "control")

router = APIRouter(prefix="/api/sim", tags=["sim"])


@router.get("/time")
def time_state(request: Request):
    rt = request.app.state.rt
    return {"now": str(rt.clock.now()), "speed": rt.clock.speed,
            "fast": rt.clock.fast, "ai": rt.llm.stats(),
            "generating": rt.history_generating}


class SpeedIn(BaseModel):
    speed: float


@router.post("/speed", dependencies=[Depends(require_sim)])
def set_speed(body: SpeedIn, request: Request):
    rt = request.app.state.rt
    rt.clock.set_speed(body.speed)
    rt.persist_clock()
    return {"ok": True, "speed": rt.clock.speed}


class SkipIn(BaseModel):
    minutes: int


@router.post("/skip", dependencies=[Depends(require_sim)])
async def skip(body: SkipIn, request: Request):
    rt = request.app.state.rt
    asyncio.create_task(rt.clock.skip_minutes(body.minutes))
    return {"ok": True, "target": str(rt.clock.now() + timedelta(minutes=body.minutes))}


class HistoryIn(BaseModel):
    days: int = 3


@router.post("/generate_history", dependencies=[Depends(require_sim)])
async def generate_history(body: HistoryIn, request: Request):
    """Миттєво згенерувати історію: N діб (3/7/30) хвилинних тіків offline
    + AI-задачі останнього дня. Фонова задача; прогрес — WS history_progress,
    завершення — WS history_ready / generating у GET /api/sim/time."""
    rt = request.app.state.rt
    from ..sim_history import run_history_generation, validate_days
    err = validate_days(body.days)
    if err:
        raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": [err]})
    if rt.history_generating:
        raise HTTPException(409, {"error": "GENERATION_RUNNING",
                                  "errors": ["History generation is already running — "
                                             "wait for history_ready."]})
    target = rt.clock.now() + timedelta(days=body.days)
    asyncio.create_task(run_history_generation(rt, body.days))
    return {"ok": True, "target": str(target), "days": body.days}


class StayHomeIn(BaseModel):
    date: str | None = None


@router.post("/scenario/stay_home", dependencies=[Depends(require_sim)])
def stay_home(body: StayHomeIn, request: Request):
    """Демо арбітра: мешканець сьогодні залишається вдома -> правило 10:00
    отримає mismatch замість очікуваного presence=away."""
    rt = request.app.state.rt
    date = body.date or rt.clock.now().date().isoformat()
    rt.engine.occupants.stay_home(date)
    return {"ok": True, "date": date,
            "note": "The 'leave' event was cancelled for this date. Expect an "
                    "arbitrator prompt after the next dynamic-rule trigger."}


class LeaveEarlyIn(BaseModel):
    date: str | None = None
    at: str  # "HH:MM", напр. "17:50"


@router.post("/scenario/leave_early", dependencies=[Depends(require_sim)])
def leave_early(body: LeaveEarlyIn, request: Request):
    """Демо пре-чеку (T-5): мешканець сьогодні виходить у нестандартний час
    (напр. 17:50). presence стане 'away' -> за 5 хв до спрацювання
    dynamic-правила прийде запитання «виконати все одно?»."""
    rt = request.app.state.rt
    date = body.date or rt.clock.now().date().isoformat()
    try:
        hh, mm = body.at.strip().split(":")
        at_min = int(hh) * 60 + int(mm)
        if not (0 <= at_min < 1440):
            raise ValueError
    except ValueError:
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                    "errors": ["at: time must use HH:MM format (00:00–23:59)"]})
    rt.engine.occupants.leave_early_on(date, at_min)
    return {"ok": True, "date": date, "at": body.at.strip(),
            "note": f"At {body.at.strip()}, presence changes to away. Dynamic rules "
                    "with pre-checks will ask 5 minutes before they trigger."}
