"""FastAPI entrypoint: lifespan (БД+seed+Runtime), WebSocket, роутери."""
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from . import seed as seed_mod
from . import mcp_server as mcp_mod
from .api import (auth, calendar, chat, device_types, devices, economy,
                  fridge, insights, moods, proposals, reports, rules, sim)
from .api import settings as settings_api
from .api import device_insights
from .config import settings
from .db import SessionLocal, engine
from .jobs import Jobs
from .models import Base
from .runtime import Runtime

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        # міграції ЛЕГАСІ-БД перед будь-яким запитом до моделей:
        # ensure_* додає колонки (login/password_hash, вікно ключів N3) в
        # старі таблиці, які create_all не ALTER-ить — без цього перший
        # db.query(User) на старій БД падає OperationalError
        seed_mod.ensure_r12_columns(engine)   # R12: login/password_hash у старих БД
        seed_mod.ensure_n3_columns(engine)    # N3: вікно дії/самознищення ключів
        from .models import User
        if db.query(User).first() is None:
            seed_mod.seed_all(db)
        seed_mod.localize_legacy_demo_data(db)
        seed_mod.seed_economy(db)   # ідемпотентно: 3 демо-плани (E1)
        seed_mod.seed_food(db)      # ідемпотентно: каталог QR-продуктів (A6)
        seed_mod.seed_moods(db)     # ідемпотентно: 5 дефолтних настроїв (A6)
        # N5: імпортовані типи девайсів КОРИСТУВАЧА -> REGISTRY до старту рушія
        # (таблиця device_types сидом не перетирається — типи переживають рестарти)
        from .devices.registry import load_imported
        load_imported(db)
    finally:
        db.close()
    rt = Runtime()
    rt.jobs = Jobs(rt)
    rt.start()
    app.state.rt = rt
    mcp_mod.rt = rt          # MCP-тули працюють з тим самим Runtime
    async with mcp_manager.run():   # сесії streamable HTTP (/mcp)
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
app.include_router(device_types.router)
app.include_router(device_insights.router)
app.include_router(rules.router)
app.include_router(chat.router)
app.include_router(insights.router)
app.include_router(calendar.router)
app.include_router(settings_api.router)
app.include_router(reports.router)
app.include_router(sim.router)
app.include_router(economy.router)
app.include_router(fridge.router)
app.include_router(moods.router)
app.include_router(proposals.router)

# MCP: той самий реєстр тулів, що і у вбудованому чаті, назовні через /mcp.
# Mount у корінь ПІСЛЯ роутерів: власні /api/* і /ws маршрути FastAPI мають
# пріоритет (router звіряє маршрути в порядку реєстрації), решта потрапляє
# в MCP-підприклад з точними Route("/mcp") та Route("/mcp/") без редиректів.
mcp_app, mcp_manager = mcp_mod.build_mcp_app()
app.mount("/", mcp_app)
