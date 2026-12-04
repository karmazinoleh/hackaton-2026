"""Економіка: плани постачання, бенчмарк, перехід плану, симуляція планувальника.

Ізольований фінансовий модуль: усі ендпоінти під `module:finance`
(read — перегляд/розрахунки, control — перехід плану). LLM тут нема —
тільки детермінована математика. Див. FEATURES E1.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..economy.benchmark import benchmark
from ..economy.core import check_slots_cover, slots_from_tariffs
from ..models import EventLog, ProviderPlan, Tariff, User
from ..optimizer.planner import (DEMAND_TARGET_C, run_all_planners,
                                 simulate_slots)
from ..security.deps import require_perm

router = APIRouter(prefix="/api/economy", tags=["economy"])


def _plan_out(p: ProviderPlan) -> dict:
    return {"id": p.id, "name": p.name, "provider": p.provider,
            "monthly_fee_pln": p.monthly_fee_pln, "slots": p.slots,
            "is_current": p.is_current}


@router.get("/plans")
def get_plans(user: User = Depends(require_perm("module:finance", "read")),
              db: Session = Depends(get_db)):
    return {"plans": [_plan_out(p) for p in
                      db.query(ProviderPlan).order_by(ProviderPlan.id).all()]}


@router.get("/benchmark")
def get_benchmark(days: int = 7, request: Request = None,
                  user: User = Depends(require_perm("module:finance", "read")),
                  db: Session = Depends(get_db)):
    now = request.app.state.rt.clock.now()
    return benchmark(db, now, days=days)


class SwitchIn(BaseModel):
    plan_id: int


@router.post("/switch")
def switch_plan(body: SwitchIn, request: Request,
                user: User = Depends(require_perm("module:finance", "control")),
                db: Session = Depends(get_db)):
    plan = db.get(ProviderPlan, body.plan_id)
    if not plan:
        raise HTTPException(404, "План не знайдено")
    errors = check_slots_cover(plan.slots)
    if errors:
        raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": errors})

    prev = db.query(ProviderPlan).filter(ProviderPlan.is_current).first()
    prev_name = prev.name if prev else None

    # перезаписуєємо ЛИШЕ kwh-тарифи слотами плану (liters не чіпаємо)
    for t in db.query(Tariff).filter(Tariff.kind == "kwh").all():
        db.delete(t)
    for s in plan.slots:
        db.add(Tariff(kind="kwh", starts_min=s["starts_min"],
                      ends_min=s["ends_min"], price=s["price_pln_kwh"]))
    for p in db.query(ProviderPlan).all():
        p.is_current = (p.id == plan.id)

    now = request.app.state.rt.clock.now()
    db.add(EventLog(ts=now, device_id="energy_meter_main", kind="action",
                    payload={"what": "switch_plan", "from": prev_name,
                             "to": plan.name},
                    source="user"))
    db.commit()

    # WS-подія + НЕГАЙНИЙ перерахунок вікон оптимізатора (демо без чекання 03:00)
    request.app.state.rt.hub.broadcast_sync("plan_switched",
                                            {"plan_id": plan.id, "name": plan.name,
                                             "prev": prev_name})
    new_plans = run_all_planners(db, now)   # бойлер + батарея + пральна

    def _opt_out(p) -> dict:
        return {"device_id": p.device_id, "window_start": p.window_start,
                "window_end": p.window_end,
                "expected_saving_pln": p.expected_saving_pln,
                "explanation": p.explanation}

    return {"ok": True, "plan": _plan_out(plan),
            "optimizer_plans": [_opt_out(p) for p in new_plans],
            "optimizer_plan": (_opt_out(new_plans[0]) if new_plans else None)}


class SlotIn(BaseModel):
    starts_min: int
    ends_min: int
    price_pln_kwh: float


class SimulateIn(BaseModel):
    kind: str = "boiler"          # boiler | battery | washer (E5: три типи навантажень)
    # --- бойлер (компенсація остигання) ---
    temp_c: float = 32.0
    target_c: float = DEMAND_TARGET_C   # запитана t°C НА МОМЕНТ ПОПИТУ
    volume_l: float = 80.0
    watts: float = 2000.0
    demand_min: int = 440        # якір попиту, хвилина доби (07:20 будень)
    # --- батарея (арбітраж вечірнього піку) ---
    forecast_kwh: float = 0.8    # прогноз вечірнього споживання
    eta_round: float = 0.92
    charge_w: float = 2500.0
    capacity_kwh: float = 5.0
    peak_min: int = 1080          # 18:00
    # --- пральна (зсуваємий вантаж) ---
    wash_minutes: float = 90.0
    wash_watts: float = 500.0
    deadline_min: int = 720       # «готове до 12:00»
    habit_min: int = 630          # звичка мешканців 10:30
    # --- спільне ---
    slots: list[SlotIn] | None = None   # None -> слоти поточних kwh-тарифів


@router.post("/planner/simulate")
def planner_simulate(body: SimulateIn, request: Request,
                     user: User = Depends(require_perm("module:finance", "read")),
                     db: Session = Depends(get_db)):
    """Пісочниця планувальника: чисте рішення на довільних умовах, у БД НЕ пише."""
    slots = ([s.model_dump() for s in body.slots]
             if body.slots else slots_from_tariffs(db))
    if body.kind == "battery":
        from ..optimizer.battery_planner import simulate_battery
        sim = simulate_battery(body.forecast_kwh, body.eta_round, body.charge_w,
                              body.capacity_kwh, slots, peak_min=body.peak_min)
        sim["kind"] = "battery"
        return sim
    if body.kind == "washer":
        from ..optimizer.washer_planner import simulate_washer
        sim = simulate_washer(body.wash_minutes, body.wash_watts,
                              body.deadline_min, body.habit_min, slots)
        sim["kind"] = "washer"
        return sim
    sim = simulate_slots(temp_c=body.temp_c, target_c=body.target_c,
                         volume_l=body.volume_l, watts=body.watts,
                         demand_min=body.demand_min, slots=slots)
    sim["kind"] = "boiler"
    return sim
