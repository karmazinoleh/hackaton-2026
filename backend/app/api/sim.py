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


async def _demo_morning(rt, demo: str, come_home_min: int | None = None) -> str:
    """Спільна механіка самодостатніх демо-сценаріїв: найближчий будній ранок
    + промотування туди (fast) + розгін ×300, щоб події демо пройшли за
    секунди. Повертає цільову дату."""
    from datetime import datetime, time
    now = rt.clock.now()
    d = now.date()
    now_min = now.hour * 60 + now.minute
    if d.weekday() < 5 and now_min < 9 * 60 + 55:
        # будній ранок до 09:55 — сьогодні підходить (leave ~08:30 вже/скоро);
        # до 09:30 ще й промотуємо, щоб не чекати решту ранку
        if now_min < 9 * 60 + 30:
            await rt.clock.skip_to(datetime.combine(d, time(9, 30)))
    else:
        while True:
            d += timedelta(days=1)
            if d.weekday() < 5:      # правило 10:00 діє пн–пт
                break
        await rt.clock.skip_to(datetime.combine(d, time(9, 30)))
    date = d.isoformat()
    occ = rt.engine.occupants
    if demo == "stay_home":
        occ.stay_home(date)
    elif demo == "come_home" and come_home_min is not None:
        occ.come_home_at(date, come_home_min)
    elif demo == "leave_early":
        occ.leave_early_on(date, 9 * 60 + 15)
    rt.clock.set_speed(300)
    rt.persist_clock()
    return date


@router.post("/scenario/stay_home", dependencies=[Depends(require_sim)])
async def stay_home(body: StayHomeIn, request: Request):
    """Демо пре-чеку правил 10:00: мешканець залишається вдома -> правило
    отримає mismatch замість очікуваного presence=away -> запитання о 09:55.

    Без явного date — самодостатній демо-режим: сам обирає найближчий будній
    ранок, промотує туди і розганяє час, щоб запитання з'явилось за секунди.
    З явним date — точна поведінка (сценарій-тест PrecheckTest)."""
    rt = request.app.state.rt
    if body.date is None:
        date = await _demo_morning(rt, demo="stay_home")
        return {"ok": True, "date": date,
                "note": f"Resident stays home on {date}. The pre-check question "
                        f"appears at 09:55 virtual time — watch the banner, "
                        f"answer in one click or leave it unanswered "
                        f"(default: execute). Reports → AI DECISIONS will log it."}
    date = body.date
    rt.engine.occupants.stay_home(date)
    return {"ok": True, "date": date,
            "note": "The 'leave' event was cancelled for this date. Expect an "
                    "arbitrator prompt after the next dynamic-rule trigger."}


class LeaveEarlyIn(BaseModel):
    date: str | None = None
    at: str  # "HH:MM", напр. "17:50"


@router.post("/scenario/leave_early", dependencies=[Depends(require_sim)])
async def leave_early(body: LeaveEarlyIn, request: Request):
    """Демо пре-чеку (T-5): мешканець виходить у нестандартний час ->
    presence=away -> за 5 хв до спрацювання dynamic-правила прийде запитання
    «виконати все одно?».

    З явним date+at — точна поведінка (PrecheckTest); без date —
    самодостатній демо-режим: найближчий будній, вихід о 09:15 ->
    пре-чек вечірнього правила 19:00 спитає о 18:55."""
    rt = request.app.state.rt
    if body.date is None:
        date = await _demo_morning(rt, demo="leave_early")
        return {"ok": True, "date": date, "at": "09:15",
                "note": f"On {date} the resident leaves at 09:15 (unusually). "
                        f"The evening 19:00 rule will ask at 18:55 — watch the "
                        f"banner (about two minutes at ×300)."}
    date = body.date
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


@router.post("/scenario/arbiter_demo", dependencies=[Depends(require_sim)])
async def arbiter_demo(request: Request):
    """Демо LLM-арбітра «Чому AI так вирішив?» в один клік.

    Хитрість демо: пре-чек о T−5 бачить ЗВИЧАЙНИЙ контекст (presence=away —
    мовчить), а о 09:57 мешканець несподівано ПОВЕРТАЄТЬСЯ додому ->
    розбіжність з'являється МІЖ пре-чеком і спрацюванням -> о 10:00 правило
    йде прямо до AI-арбітра (LLM, structured output з reasoning) -> банер
    «в один клік» + рядок у Reports → AI DECISIONS з reasoning і токенами."""
    rt = request.app.state.rt
    date = await _demo_morning(rt, demo="come_home", come_home_min=9 * 60 + 57)
    return {"ok": True, "date": date,
            "note": f"Resident unexpectedly returns home at 09:57 on {date} — "
                    f"the 10:00 rule goes straight to the AI arbitrator. Watch "
                    f"the banner (a few seconds), then open Reports → AI "
                    f"DECISIONS → click the row for the full 'Why did the AI "
                    f"decide that?' trace."}
