"""MCP-сервер розумного дому: streamable HTTP на /mcp (монтується у FastAPI).

Каталог тулів = ТОЙ САМИЙ реєстр `app/ai/tools.py`, що й у вбудованому чаті:
RBAC, валідатор правил і фізика — один кодовий шлях і для людини у чаті,
і для зовнішнього агента (OpenCode/Claude/будь-який MCP-клієнт). Кожен
handler заново перевіряє права — галюцинації моделі не обходять бекенд.

Ідентичність агента: заголовок `X-User-Id` (demo-шлях бекенду; за замовчуванням
Owner) АБО аргумент `as_user_id` у виклику тula — чесне RBAC-демо «а що бачить
Аліса/Марк» без перемикання конфігу.

Монтування (main.py):
    mcp_app, mcp_manager = build_mcp_app()
    app.mount("/mcp", mcp_app)          # внутрішній шлях "/" -> зовнішній "/mcp"
    # у lifespan: `async with mcp_manager.run():` (Starlette не тягне lifespans
    # змонтованих підприкладів — керуємо сесіями вручну).

Сумісність: mcp 1.30 + pydantic 2.10 (тули реєструються з
structured_output=False — SDK не будує вихідну pydantic-модель).
"""
import json as _json
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from .ai.tools import TOOLS
from .db import SessionLocal
from .models import User

# Призначається з main.lifespan (Runtime створюється там же, де й для REST/WS).
rt = None

INSTRUCTIONS = (
    "Ambient Smart Home — a deterministic core with AI at the edges. "
    "The home runs on a VIRTUAL demo clock: call home_status first and interpret "
    "'today/tomorrow/weekday' against that time, never against the real date. "
    "All control passes the same RBAC as the human UI: acting as a user without "
    "permission returns ACCESS_DENIED — report that honestly instead of retrying. "
    "Never invent device ids, actions or parameter values: list_devices/get_device "
    "return the exact ids, allowed actions and enum values. Rules and proposals are "
    "always validated server-side; on VALIDATION_FAILED read the errors[] and fix "
    "the arguments. Optional as_user_id on every tool acts as another home member."
)

server = FastMCP(
    "home",
    instructions=INSTRUCTIONS,
    # Mount("/mcp", ...) зрізає префікс — внутрішній маршрут тулів "/".
    streamable_http_path="/",
    # Локальний демо-бекенд: судді можуть заходити і по LAN-адресі.
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=False),
)


def _headers(ctx: Context) -> dict:
    """HTTP-заголовки потоку (streamable HTTP) або порожній словник."""
    try:
        request = ctx.request_context.request
        return dict(request.headers) if request is not None else {}
    except Exception:
        return {}


def _resolve_user(db, ctx: Context, as_user_id: int | None) -> User:
    """as_user_id -> заголовок X-User-Id -> власник (demo-дефолт бекенду)."""
    uid = as_user_id
    if uid is None:
        raw = _headers(ctx).get("x-user-id")
        if raw:
            try:
                uid = int(raw)
            except (TypeError, ValueError):
                pass
    if uid is not None:
        u = db.get(User, int(uid))
        if u:
            return u
    owner = db.query(User).filter(User.role == "owner").first()
    return owner or db.query(User).first()


def _wrap(spec: dict) -> None:
    """Реєстр-тул -> MCP-тул: args (JSON-обʼєкт за описом) + as_user_id."""
    name = spec["name"]
    description = (spec["description"]
                   + f"\n\nCall arguments (JSON): {spec['params']}"
                   + "\nOptional as_user_id: act as another home member (RBAC demo).")

    def fn(args: dict | None = None, as_user_id: int | None = None,
           ctx: Context = None):
        db = SessionLocal()
        try:
            user = _resolve_user(db, ctx, as_user_id)
            res: dict = spec["handler"](db, user, rt, args or {})
        finally:
            db.close()
        return _json.dumps(res, ensure_ascii=False, default=str)[:12000]

    fn.__name__ = name
    server.add_tool(fn, name=name, description=description,
                    structured_output=False)


for _spec in TOOLS:
    _wrap(_spec)


def build_mcp_app() -> tuple[Any, Any]:
    """(Starlette-підприклад для mount("/", ...), сесійний менеджер lifespan-у).

    Внутрішні Route("/mcp") і Route("/mcp/") відповідають БЕЗ 307-редиректа
    (httpx-клієнти MCP за замовчуванням не ходять за редиректами — тому
    Route("/", ...)+Mount("/mcp") не підходить). Сесійний менеджер — той,
    що створює FastMCP.streamable_http_app(); main.py входить у `mgr.run()`
    у своєму lifespan (uvicorn --reload перезапускає процес — менеджер
    створюється заново разом з ним; виклик build_mcp_app() — один раз).
    """
    _ = server.streamable_http_app()   # створює сесійний менеджер FastMCP
    mgr = server.session_manager

    from mcp.server.fastmcp.server import StreamableHTTPASGIApp
    from starlette.applications import Starlette
    from starlette.routing import Route

    app = Starlette(routes=[Route("/mcp", StreamableHTTPASGIApp(mgr)),
                            Route("/mcp/", StreamableHTTPASGIApp(mgr))],
                    lifespan=lambda _app: mgr.run())
    return app, mgr
