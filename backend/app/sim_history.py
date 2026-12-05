"""Генерація історії (R13, issue #28): миттєвий offline-прогін N діб.

Замість пришвидшення часу — синхронний прогін хвилинних тіків БЕЗ реального
очікування: той самий рушій (фізика + правила + optimizer 03:00), LLM-задачі
скипаються під час прогону (fast=True) і виконуються раз для останнього дня.
Спільний раннер для REST /api/sim/generate_history і MCP-тула sim_generate_history.
"""
import time
from datetime import timedelta

ALLOWED_DAYS = (3, 7, 30)
# ліміт тіків: 31 доба + запас (захист від зіпсованого target у skip_to)
MAX_HISTORY_TICKS = 60 * 24 * 31 + 1440


def validate_days(days: int) -> str | None:
    """Людське повідомлення про помилку або None, якщо days дозволено."""
    if days not in ALLOWED_DAYS:
        return (f"days: choose one of {', '.join(map(str, ALLOWED_DAYS))} "
                f"(got {days})")
    return None


async def run_history_generation(rt, days: int) -> dict:
    """Промотати N діб offline і прогнати AI-задачі останнього дня.

    Консистентність із по-хвилинним тіком гарантована тим, що це той самий
    рушій (engine.tick + rules.on_minute + jobs.on_minute щохвилини), тільки
    без sleep: персист девайсів пакетується (engine.batch_mode), WS йде
    погодинним history_progress замість щохвилинного tick.
    """
    if rt.history_generating:
        return {"ok": False, "error": "History generation is already running."}

    start = rt.clock.now()
    target = start + timedelta(days=days)
    plan = rt.engine.occupants.plan_window(start.date(), days)

    rt.history_generating = True
    rt.engine.batch_mode = True
    rt.engine.gen_start = start
    rt.engine.gen_target = target
    t0 = time.perf_counter()
    try:
        await rt.clock.skip_to(target, max_ticks=MAX_HISTORY_TICKS)
        # хвіст лічильників/станів — БД консистентна одразу після прогону
        rt.engine.flush_pending(target)

        from .ai.daily import make_daily_summary
        from .ai.miner import run_daily_mining
        from .db import SessionLocal
        from .optimizer.planner import run_plan_job
        run_plan_job(target)                    # план оптимізатора на цільовий день
        db = SessionLocal()
        try:
            make_daily_summary(db, rt.llm, target)   # дайджест останнього дня
            run_daily_mining(db, rt.llm, target)     # майнер звич (LLM → fallback)
        finally:
            db.close()
        rt.jobs.run_daily_now(target)           # дозволити повторний вечірній job
        rt.persist_clock()
    finally:
        rt.engine.batch_mode = False
        rt.engine.gen_start = None
        rt.engine.gen_target = None
        rt.history_generating = False
        rt.rules.end_batch()

    elapsed = time.perf_counter() - t0
    result = {"ok": True, "target": str(target), "days": days,
              "elapsed_s": round(elapsed, 2), "scenarios": plan}
    # один WS-патч у кінці замість десятків тисяч подій (фронт скидає спінер)
    rt.hub.broadcast_sync("history_ready", result)
    return result
