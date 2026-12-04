"""Смоук геометрії плану квартири: /api/rooms віддає plan_rect + plan_pos.

Перевіряє: 5 кімнат з валідними прямокутниками на сітці 16×12 без попарних
перетинів · усі 26 девайсів seed мають позицію ВНУТРІШНІЙ межах своєї кімнати ·
дія над девайсом не ламається від доданого plan_pos у config.

Запуск:  cd backend && .venv/bin/python -m scripts.smoke_plan_geometry
"""
import os
import pathlib

DB_FILE = "smarthome_plan_smoke.db"
os.environ["SMARTHOME_DB"] = DB_FILE   # до імпортів app
pathlib.Path(DB_FILE).unlink(missing_ok=True)

from fastapi.testclient import TestClient            # noqa: E402

from app.main import app                             # noqa: E402

GRID_W, GRID_H = 16, 12


def main() -> None:
    with TestClient(app) as client:                  # lifespan: seed + Runtime
        snap = client.get("/api/rooms").json()
        rooms = snap["rooms"]
        assert len(rooms) == 5, rooms

        # ---- A: plan_rect у всіх кімнат, у межах сітки ----
        rects = {}
        for r in rooms:
            rect = r["plan_rect"]
            assert rect and set(rect) == {"x", "y", "w", "h"}, (r["name"], rect)
            assert 0 <= rect["x"] and rect["x"] + rect["w"] <= GRID_W, rect
            assert 0 <= rect["y"] and rect["y"] + rect["h"] <= GRID_H, rect
            rects[r["name"]] = rect

        # ---- B: кімнати не перетинаються (попарний AABB) ----
        names = list(rects)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                ra, rb = rects[a], rects[b]
                overlap = (ra["x"] < rb["x"] + rb["w"] and rb["x"] < ra["x"] + ra["w"]
                           and ra["y"] < rb["y"] + rb["h"] and rb["y"] < ra["y"] + ra["h"])
                assert not overlap, f"кімнати {a} і {b} перетинаються"

        # ---- C: plan_pos у всіх девайсів, у межах СВОЄЇ кімнати ----
        total = 0
        for r in rooms:
            rect = r["plan_rect"]
            for d in r["devices"]:
                pos = d.get("plan_pos")
                assert pos and set(pos) == {"x", "y"}, (d["id"], pos)
                assert 0 <= pos["x"] < rect["w"] and 0 <= pos["y"] < rect["h"], \
                    (r["name"], d["id"], pos)
                total += 1
        assert total == 26, f"очікувалось 26 девайсів seed, знайдено {total}"

        # ---- D: plan_pos у config не ламає дії девайса ----
        r = client.post("/api/devices/light_kitchen/action",
                        headers={"X-User-Id": "1"},
                        json={"action": "turn_on", "params": {}})
        assert r.status_code == 200, r.text
        assert r.json()["state"]["power"] == "on", r.json()

    pathlib.Path(DB_FILE).unlink(missing_ok=True)
    print("PLAN GEOMETRY SMOKE: PASS "
          "(5 кімнат · 26 позицій · сітка 16×12 · дії працюють)")


if __name__ == "__main__":
    main()
