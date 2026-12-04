"""Смоук авторизації (E3): ендпоінти в процесі, без LLM і без рестарту сервера.

A) Матриця прав: 3 користувачі, 5 кімнат + 2 модулі, grants як у сіві.
B) Демо-кейс «права діють негайно»: Аліса без фінансів -> 403; PATCH дає
   module:finance -> 200 ТОЙ ЖЕ клієнт, без рестарту; пресет guest -> знову 403.
C) Рубежі RBAC: не-Owner не може PATCH/preset; невідома роль і self-demote
   Owner -> 422 VALIDATION_FAILED людською мовою.
D) Login-сесії (E3-P2): admin/nimda -> Bearer -> attach до демо-акаунтів
   -> logout; протермінований/хибний токен -> 401 без тихого fallback;
   demo-fallback X-User-Id лишається працювати.

Успіх = усі ASSERТи пройдено і rt.llm.calls == 0.
Запуск:  cd backend && .venv/bin/python scripts/smoke_auth.py
"""
import os
import pathlib

DB_FILE = "smarthome_auth_smoke.db"
os.environ["SMARTHOME_DB"] = DB_FILE   # до імпортів app
pathlib.Path(DB_FILE).unlink(missing_ok=True)

from fastapi.testclient import TestClient            # noqa: E402

from app.main import app                             # noqa: E402

OLEG, ALISA, MARK = {"X-User-Id": "1"}, {"X-User-Id": "2"}, {"X-User-Id": "3"}


def _status(r) -> str:
    return f"HTTP {r.status_code}: {r.json()}"


def main() -> None:
    with TestClient(app) as client:                  # lifespan: seed + Runtime
        rt = app.state.rt

        # ---- A: матриця ----
        m = client.get("/api/auth/matrix", headers=OLEG).json()
        assert len(m["users"]) == 3, m
        rooms = [r for r in m["resources"] if r["kind"] == "room"]
        modules = [r for r in m["resources"] if r["kind"] == "module"]
        assert len(rooms) == 5 and len(modules) == 2, m["resources"]
        assert set(m["presets"]) == {"owner", "member", "guest"}
        by_id = {u["id"]: u for u in m["users"]}
        assert by_id[3]["role"] == "guest"
        assert {"resource": "room:5", "actions": ["read", "control"]} \
            in by_id[3]["grants"]
        print(f"A1 матриця: 3 користувачі, {len(rooms)} кімнат, "
              f"{len(modules)} модулі, пресети {m['presets']}")

        # ---- B1: Аліса без фінансів ----
        r = client.get("/api/savings", headers=ALISA)
        assert r.status_code == 403, _status(r)
        print("B1 Аліса (member) -> /api/savings 403 (default deny)")

        # ---- B2: PATCH права -> той самий клієнт, без рестарту -> 200 ----
        r = client.patch("/api/auth/permissions", headers=OLEG,
                         json={"user_id": 2, "resource": "module:finance",
                               "actions": ["read"]})
        assert r.status_code == 200, _status(r)
        r = client.get("/api/savings", headers=ALISA)
        assert r.status_code == 200, _status(r)
        print("B2 PATCH додав module:finance -> /api/savings 200 НЕГАЙНО")

        # ---- B3: пресет guest -> знову 403, роль оновлена ----
        r = client.post("/api/auth/preset", headers=OLEG,
                        json={"user_id": 2, "role": "guest"})
        assert r.status_code == 200, _status(r)
        r = client.get("/api/savings", headers=ALISA)
        assert r.status_code == 403, _status(r)
        m2 = client.get("/api/auth/matrix", headers=OLEG).json()
        alisa = next(u for u in m2["users"] if u["id"] == 2)
        assert alisa["role"] == "guest" and alisa["grants"] == [
            {"resource": "room:5", "actions": ["read", "control"]}], alisa
        print("B3 пресет guest -> /api/savings 403 знову; grants = лише room:5")

        # ---- C1: не-Owner не керує правами ----
        for path, method in (("/api/auth/preset", "post"),
                             ("/api/auth/permissions", "patch")):
            r = client.request(method, path, headers=ALISA,
                               json={"user_id": 3, "role": "member",
                                     "resource": "room:1", "actions": ["read"]})
            assert r.status_code == 403, _status(r)
        print("C1 Аліса (guest) -> PATCH/preset 403 (лише Owner)")

        # ---- C2: валідація людською мовою ----
        r = client.post("/api/auth/preset", headers=OLEG,
                        json={"user_id": 2, "role": "boss"})
        assert r.status_code == 422, _status(r)
        assert r.json()["detail"]["error"] == "VALIDATION_FAILED", _status(r)
        assert any("невідома роль" in e for e in r.json()["detail"]["errors"])
        r = client.post("/api/auth/preset", headers=OLEG,
                        json={"user_id": 1, "role": "member"})
        assert r.status_code == 422, _status(r)
        assert r.json()["detail"]["error"] == "VALIDATION_FAILED", _status(r)
        r = client.post("/api/auth/preset", headers=OLEG,
                        json={"user_id": 99, "role": "guest"})
        assert r.status_code == 404, _status(r)
        print("C2 невідома роль / self-demote -> 422 VALIDATION_FAILED; "
              "немає user -> 404")

        # ---- D: login-сесії (admin/nimda -> attach -> logout) ----
        r = client.post("/api/auth/login",
                        json={"username": "admin", "password": "хибний"})
        assert r.status_code == 401, _status(r)
        r = client.post("/api/auth/login",
                        json={"username": "admin", "password": "nimda"})
        assert r.status_code == 200, _status(r)
        tok = r.json()["token"]
        assert r.json()["user"]["role"] == "owner"
        auth = {"Authorization": f"Bearer {tok}"}
        print("D1 логін admin/nimda -> сесія підключена до Owner")

        r = client.get("/api/auth/me", headers=auth)
        assert r.status_code == 200 and r.json()["role"] == "owner", _status(r)
        # RBAC працює і через Bearer: фінанси тільки після attach до Олега
        r = client.get("/api/savings", headers=auth)
        assert r.status_code == 200, _status(r)
        r = client.post("/api/auth/attach", headers=auth, json={"user_id": 2})
        assert r.status_code == 200 and r.json()["user"]["id"] == 2, _status(r)
        r = client.get("/api/savings", headers=auth)
        assert r.status_code == 403, _status(r)          # Аліса (guest з B3) без фінансів
        r = client.post("/api/auth/attach", headers=auth, json={"user_id": 1})
        assert r.status_code == 200, _status(r)
        print("D2 attach до Аліси -> savings 403; назад до Олега -> 200")

        r = client.post("/api/auth/logout", headers=auth)
        assert r.status_code == 200, _status(r)
        r = client.get("/api/auth/me", headers=auth)
        assert r.status_code == 401, _status(r)          # сесія відкликана
        r = client.get("/api/auth/me", headers={"Authorization": "Bearer fake-token"})
        assert r.status_code == 401, _status(r)
        print("D3 logout -> 401; хибний токен -> 401 (без тихого fallback)")

        # X-User-Id fallback не постраждав
        r = client.get("/api/auth/me", headers=OLEG)
        assert r.status_code == 200 and r.json()["id"] == 1, _status(r)
        print("D4 demo-fallback X-User-Id працює як раніше")

        # ---- інваріант: жодного LLM-виклику ----
        assert rt.llm.calls == 0, f"LLM викликів {rt.llm.calls} — мало бути 0"
        print("OK: усі зміни прав без жодного LLM-виклику")
        print("SMOKE AUTH: PASS")

    pathlib.Path(DB_FILE).unlink(missing_ok=True)


if __name__ == "__main__":
    main()
