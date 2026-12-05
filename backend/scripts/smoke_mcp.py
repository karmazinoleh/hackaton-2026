"""MCP-смоук: streamable HTTP /mcp in-process (TestClient), 0 LLM-викликів.

A) initialize-хендшейк + сесія; instructions нагадують про віртуальний час.
B) tools/list: 27 тулів — той самий реєстр, що у вбудованому чаті.
C) tools/call home_status від Олега (X-User-Id) — час/потужність/AI-статистика.
D) RBAC-демо без перемикання конфігу: economy_status від Аліси (header) ->
   ACCESS_DENIED; get_device від гостя Марка через as_user_id -> ACCESS_DENIED.
E) Контроль: control_device light_living.turn_on -> ok + стан on (і відкат).
F) Вбудований чат бачить ті самі нові тули (tool_specs_for).

Успіх = усі ASSERТи пройдено і rt.llm.calls == 0.
Запуск:  cd backend && .venv/bin/python scripts/smoke_mcp.py
"""
import json
import os
import pathlib

DB_FILE = "smarthome_mcp_smoke.db"
os.environ["SMARTHOME_DB"] = DB_FILE     # до імпортів app
pathlib.Path(DB_FILE).unlink(missing_ok=True)

from fastapi.testclient import TestClient            # noqa: E402

from app.main import app                             # noqa: E402

PROTO = "2025-11-25"
BASE = {"Content-Type": "application/json",
        "Accept": "application/json, text/event-stream"}


def _post(client, body, session=None, extra=None):
    h = dict(BASE)
    if session:
        h["mcp-session-id"] = session
    if extra:
        h.update(extra)
    return client.post("/mcp", json=body, headers=h)


def _rpc(client, method, params, session, extra=None, rid=1):
    r = _post(client, {"jsonrpc": "2.0", "id": rid, "method": method,
                       "params": params}, session, extra)
    assert r.status_code == 200, f"{method}: HTTP {r.status_code}: {r.text[:400]}"
    msgs = [json.loads(l[5:].strip()) for l in r.text.splitlines()
            if l.startswith("data:")]
    return next(m for m in msgs if m.get("id") == rid)["result"]


def _call(client, name, arguments, session, extra=None):
    res = _rpc(client, "tools/call", {"name": name, "arguments": arguments},
               session, extra, rid=900 + hash(name) % 100)
    assert not res.get("isError"), res
    return json.loads(res["content"][0]["text"])


def main() -> None:
    with TestClient(app) as client:
        rt = app.state.rt

        # ---- A: initialize + сесія ----
        r = _post(client, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {"protocolVersion": PROTO, "capabilities": {},
                                       "clientInfo": {"name": "smoke_mcp",
                                                      "version": "0"}}})
        assert r.status_code == 200, r.text[:400]
        session = r.headers.get("mcp-session-id")
        assert session, "no Mcp-Session-Id header"
        body = next(json.loads(l[5:].strip()) for l in r.text.splitlines()
                    if l.startswith("data:"))
        assert "VIRTUAL" in body["result"]["instructions"], body["result"]["instructions"]
        print(f"  A: initialize OK, session {session[:8]}…")

        _post(client, {"jsonrpc": "2.0", "method": "notifications/initialized"},
              session)          # 202 Accepted

        # ---- B: tools/list = реєстр чату ----
        tools = {t["name"]: t for t in _rpc(client, "tools/list", {}, session)["tools"]}
        for must in ("home_status", "get_device", "proposal_decide",
                     "switch_economy_plan", "sim_skip", "control_device"):
            assert must in tools, f"tool {must} missing"
        assert "args" in tools["home_status"]["inputSchema"]["properties"]
        assert "as_user_id" in tools["home_status"]["inputSchema"]["properties"]
        print(f"  B: tools/list OK ({len(tools)} тулів)")

        # ---- C: home_status від Олега ----
        res = _call(client, "home_status", {}, session, {"X-User-Id": "1"})
        assert res["now"] and res["total_w"] >= 0 and "ai" in res, res
        print(f"  C: home_status OK — {res['now']}, {res['total_w']} W")

        # ---- D: RBAC-демо ----
        den = _call(client, "economy_status", {"args": {"days": 7}}, session,
                    {"X-User-Id": "2"})                       # Аліса без фінансів
        assert den["error"].startswith("ACCESS_DENIED"), den
        # і той самий виклик від Олега через as_user_id=3 (гість Марк)
        den2 = _call(client, "get_device",
                     {"args": {"device_id": "boiler_bath"}, "as_user_id": 3},
                     session, {"X-User-Id": "1"})
        assert den2["error"].startswith("ACCESS_DENIED"), den2
        ok = _call(client, "get_device", {"args": {"device_id": "boiler_bath"}},
                   session, {"X-User-Id": "1"})
        assert ok["state"] and "set_mode" in ok["allowed_actions"]
        print("  D: RBAC OK — Аліса→фінанси і Марк→бойлер чесно відмовлено")

        # ---- E: контроль девайса ----
        res = _call(client, "control_device",
                    {"args": {"device_id": "light_living", "action": "turn_on",
                              "params": {}}},
                    session, {"X-User-Id": "1"})
        assert res.get("ok") and res["state"].get("power") == "on", res
        back = _call(client, "control_device",
                     {"args": {"device_id": "light_living", "action": "turn_off",
                               "params": {}}},
                     session, {"X-User-Id": "1"})
        assert back["state"].get("power") == "off", back
        print("  E: control_device OK — світло увімкнено й повернено")

        # ---- F: вбудований чат бачить той самий каталог ----
        from app.ai.tools import find_tool, tool_specs_for
        from app.db import SessionLocal
        from app.models import User
        db = SessionLocal()
        try:
            specs = {t["name"] for t in tool_specs_for(db, db.get(User, 1))}
        finally:
            db.close()
        assert find_tool("home_status") and "sim_skip" in specs
        assert rt.llm.calls == 0, "смоук не має палити токени"
        print("  F: чат-каталог синхронний з MCP (0 LLM-викликів)")

    pathlib.Path(DB_FILE).unlink(missing_ok=True)
    print("PASS: MCP-смоук (initialize → tools → RBAC → control)")


if __name__ == "__main__":
    main()
