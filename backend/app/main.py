"""FastAPI entrypoint: lifespan (БД+seed+Runtime), WebSocket, роутери."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from . import seed as seed_mod
from .api import (auth, chat, devices, economy, insights, moods, proposals,
                  rules, sim)
from .config import settings
from .db import SessionLocal, engine
from .jobs import Jobs
from .models import Base
from .runtime import Runtime

logging.basicConfig(level=logging.INFO)


def _ensure_mood_columns() -> None:
    """Мʼяка міграція R11: на існуючій БД (без reset) додаємо нові колонки
    moods.actions / moods.schedule, яких нема у старій схемі."""
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("moods")}
    with engine.begin() as conn:
        if "actions" not in cols:
            conn.execute(text("ALTER TABLE moods ADD COLUMN actions JSON DEFAULT '[]'"))
        if "schedule" not in cols:
            conn.execute(text("ALTER TABLE moods ADD COLUMN schedule JSON"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    _ensure_mood_columns()   # R11: колонки moods.actions/schedule на старих БД
    db = SessionLocal()
    try:
        from .models import User
        if db.query(User).first() is None:
            seed_mod.seed_all(db)
        seed_mod.seed_economy(db)   # ідемпотентно: 3 демо-плани (E1)
        seed_mod.seed_moods(db)     # ідемпотентно: 5 дефолтних настроїв (A6)
        seed_mod.seed_mood_devices(db)  # ідемпотентно: другі девайси слотів (R11b)
    finally:
        db.close()
    rt = Runtime()
    rt.jobs = Jobs(rt)
    rt.start()
    app.state.rt = rt
    yield
    rt.persist_clock()
    await rt.clock.stop()


app = FastAPI(title="Ambient Smart Home", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"])


@app.get("/api/health")
def health():
    return {"ok": True}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    # NB: Request не інжектиться у websocket-роут (scope без 'request') —
    # Runtime беремо через scope['app'].state (стандартний шлях Starlette).
    rt: Runtime = ws.app.state.rt
    await rt.hub.connect(ws)
    try:
        await ws.send_json({"type": "snapshot", "data": rt.engine.snapshot()})
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        rt.hub.disconnect(ws)


app.include_router(auth.router)
app.include_router(devices.router)
app.include_router(rules.router)
app.include_router(chat.router)
app.include_router(insights.router)
app.include_router(sim.router)
app.include_router(economy.router)
app.include_router(moods.router)
app.include_router(proposals.router)
