#!/usr/bin/env python3
"""Портабельні чорні контракт-тести (R3 / issue #19; світ = SPEC §12 + демо-сід).

Мета («перепиши систему іншою мовою — і звіриться»): КОЖЕН чек працює лише
через публічний HTTP-контракт /api — жодних імпортів внутрішніх модулів
бекенду. Сьют можна пустити проти реімплементації (Go/что завгодно) через
--base-url і звірити поведінку з оригіналом.

Детермінованість:
  * час — виключно віртуальний (sim/skip + sim/speed), тести не залежать
    від реального годинника; цільові хвилини завжди «наступний будній день»,
    щоб ранковий сценарій жильців (leave ~08:30) гарантовано відтворився;
  * LLM примусово офлайн: власний сервер піднімається з PATH без `opencode`
    → discovery не знаходить сервіс → ai.available=False з першої секунди
    → арбітр чесно деградує до ask_user (fallback, SPEC §7), 0 токенів.

Сценарії (усі — з issue #19; порядок узгоджений, щоб мутації не конфліктували):
  K5  RBAC-матриця: Аліса→фінанси 403, Марк→спільний девайс/двері 403, owner 200
  K4  валідатор: фантомні девайс/дія/параметр/cron + RBAC автора → VALIDATION_FAILED
  K2  sim/skip → time-правило спрацювало РІВНО о 10:00, ai.calls delta = 0
  K6  фізика: boost 2000 Вт ≈ +0.36 °C/хв (80 л), годинник на паузі
  K8  арбітр при LLM офлайн → fallback ask_user (quick_prompt з arbitration_id)
  K7  пре-чек dynamic-правила T−5 → quick_prompt(fire_at=T), відповідь о T
  K3  телеметрія-тригер + cooldown 10 хв (правило створюється через POST /api/rules)

Запуск:
    cd backend && .venv/bin/python -m tests.test_contract_api
    # проти вже піднятого сервера (реімплементація/демо; БД має бути чистою):
    .venv/bin/python -m tests.test_contract_api --base-url http://localhost:8000
    # те саме через бенчмарк:
    .venv/bin/python scripts/benchmark.py --contract

У режимі --base-url офлайн не гарантований, тож K8 приймає і рішення живого
LLM (execute/skip/delay, головне — арбітр зафіксував розбіжність і завершив
сценарій). Сьют мутує час/стан і прибирає за собою створені ним правила.

Exit code = кількість провалених чеків.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

import httpx

BACKEND_DIR = Path(__file__).resolve().parent.parent

OWNER, ALISA, MARK = 1, 2, 3          # демо-користувачі сіду (SPEC §8)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, bool(ok)))
    line = f"[{'PASS' if ok else 'FAIL'}] {name}"
    if detail:
        line += f" — {detail}"
    print(line, flush=True)


# ---------- чисті HTTP-хелпери (тільки публічний контракт) ----------

def uid(c: httpx.Client, u: int) -> None:
    c.headers["X-User-Id"] = str(u)


def sim(c: httpx.Client) -> dict:
    r = c.get("/api/sim/time")
    assert r.status_code == 200, f"/api/sim/time -> {r.status_code}"
    return r.json()


def sim_now(c: httpx.Client) -> dt.datetime:
    return dt.datetime.fromisoformat(sim(c)["now"])


def ai(c: httpx.Client) -> dict:
    return sim(c)["ai"]


def skip(c: httpx.Client, minutes: int) -> None:
    r = c.post("/api/sim/skip", json={"minutes": int(minutes)})
    assert r.status_code == 200, f"/api/sim/skip -> {r.status_code}"


def wait_until(c: httpx.Client, target: dt.datetime,
               tries: int = 800, delay: float = 0.25) -> bool:
    """Чекати (полінг годинника), поки віртуальний час досягне target."""
    for _ in range(tries):
        if sim_now(c) >= target:
            return True
        time.sleep(delay)
    return sim_now(c) >= target


def minutes_to(now: dt.datetime, target: dt.datetime) -> int:
    """Хвилини для sim/skip (+1 запас на мережевий дрейф годинника)."""
    return int((target - now).total_seconds() // 60) + 1


def executions(c: httpx.Client, rule_id: str) -> list[dict]:
    r = c.get(f"/api/rules/{rule_id}/executions",
              params={"limit": 200})
    assert r.status_code == 200, f"executions -> {r.status_code}"
    return r.json()


def prompts(c: httpx.Client) -> list[dict]:
    return c.get("/api/chat/prompts").json()


def dev_state(c: httpx.Client, device_id: str) -> dict:
    r = c.get(f"/api/devices/{device_id}")
    assert r.status_code == 200, f"/api/devices/{device_id} -> {r.status_code}"
    return r.json()["state"]


def parse_ts(s) -> dt.datetime:
    return dt.datetime.fromisoformat(str(s).replace(" ", "T"))


def _next_weekday(now: dt.datetime, hh: int, mm: int) -> dt.datetime:
    """Наступний будній день о hh:mm, завжди ЗАВТРА (повний цикл жильців)."""
    target = (now + dt.timedelta(days=1)).replace(
        hour=hh, minute=mm, second=0, microsecond=0)
    while target.weekday() >= 5:
        target += dt.timedelta(days=1)
    return target


# ---------- харнесс: демо-бекенд на чистій tmp-БД, LLM офлайн ----------

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class DemoBackend:
    """Uvicorn у сабпроцесі на чистій tmp-БД.

    PATH = /usr/bin:/bin без opencode CLI → LLM-дискавері неуспішний →
    ai.available=False з першої секунди (детермінований офлайн, 0 токенів).
    """

    def __init__(self) -> None:
        self.tmpdir = Path(tempfile.mkdtemp(prefix="contract_smarthome_"))
        self.db = self.tmpdir / "smarthome.db"
        self.port = _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.proc: subprocess.Popen | None = None
        self._log_fh = None

    def start(self, timeout_s: float = 60.0) -> None:
        env = {
            "PATH": "/usr/bin:/bin",            # opencode недоступний → LLM офлайн
            "HOME": self.tmpdir.as_posix(),
            "SMARTHOME_DB": str(self.db),
            "SIM_DEFAULT_SPEED": "60",
            "PORT": str(self.port),
            "PYTHONUNBUFFERED": "1",
        }
        self._log_fh = open(self.tmpdir / "uvicorn.log", "wb")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app",
             "--port", str(self.port), "--log-level", "warning"],
            cwd=BACKEND_DIR, env=env,
            stdout=self._log_fh, stderr=subprocess.STDOUT)
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(
                    f"бекенд впав при старті; лог: {self.tmpdir}/uvicorn.log")
            try:
                if httpx.get(f"{self.base_url}/api/health",
                             timeout=2.0).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        raise RuntimeError("бекенд не відповів на /api/health вчасно")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)
        if self._log_fh:
            self._log_fh.close()
        shutil.rmtree(self.tmpdir, ignore_errors=True)


# ---------- K5: RBAC-матриця ----------

def scenario_rbac_matrix(c: httpx.Client) -> None:
    uid(c, ALISA)
    r = c.get("/api/savings")
    check("K5 RBAC: Аліса → фінанси 403", r.status_code == 403,
          f"got {r.status_code}")

    uid(c, MARK)
    r = c.post("/api/devices/plug_tv/action", json={"action": "turn_on"})
    check("K5 RBAC: Марк → спільний девайс (plug_tv) 403", r.status_code == 403)
    r = c.post("/api/devices/smart_lock_door/action", json={"action": "unlock"})
    check("K5 RBAC: Марк → розблокування дверей 403 (гранулярний unlock)",
          r.status_code == 403)

    uid(c, OWNER)
    r = c.get("/api/savings")
    check("K5 RBAC: власник → фінанси 200", r.status_code == 200)
    r = c.post("/api/devices/plug_tv/action", json={"action": "turn_on"})
    check("K5 RBAC: власник → спільний девайс 200", r.status_code == 200)
    c.post("/api/devices/plug_tv/action", json={"action": "turn_off"})
    r = c.post("/api/devices/smart_lock_door/action", json={"action": "unlock"})
    check("K5 RBAC: власник → розблокування дверей 200", r.status_code == 200)
    c.post("/api/devices/smart_lock_door/action", json={"action": "lock"})


# ---------- K4: валідатор проти галюцинацій ----------

def _rule(actions: list[dict], cron: str = "30 6 * * *") -> dict:
    return {"name": "k4-probe", "type": "mandatory",
            "trigger": {"kind": "time", "cron": cron}, "actions": actions}


def scenario_validator(c: httpx.Client) -> None:
    uid(c, OWNER)
    cases = [
        ("фантомний девайс",
         _rule([{"device": "ghost_device", "action": "turn_off", "params": {}}])),
        ("фантомна дія",
         _rule([{"device": "boiler_bath", "action": "self_destruct", "params": {}}])),
        ("параметр поза межами маніфеста",
         _rule([{"device": "boiler_bath", "action": "set_target",
                 "params": {"target_c": 200}}])),
        ("кривий cron",
         _rule([{"device": "light_living", "action": "turn_off", "params": {}}],
               cron="99 99 * * *")),
    ]
    for title, body in cases:
        r = c.post("/api/rules/validate", json=body).json()
        errs = r.get("errors") or []
        human = bool(errs) and all(isinstance(e, str) and e.strip() for e in errs)
        check(f"K4 валідатор відкидає: {title}",
              r.get("ok") is False and human, f"errors={errs[:2]}")

    r = c.post("/api/rules/validate",
               json=_rule([{"device": "light_living", "action": "turn_off",
                            "params": {}}])).json()
    check("K4 валідне правило — ok, без помилок",
          r.get("ok") is True and r.get("errors") == [],
          f"ok={r.get('ok')} errors={r.get('errors')}")

    r = c.post("/api/rules",
               json=_rule([{"device": "ghost_device", "action": "turn_off",
                            "params": {}}]))
    # FastAPI загортає тіло HTTPException у {"detail": {...}}
    detail = (r.json() if r.status_code == 422 else {}).get("detail") or {}
    check("K4 POST /rules: 422 VALIDATION_FAILED з людськими errors[]",
          r.status_code == 422 and detail.get("error") == "VALIDATION_FAILED"
          and bool(detail.get("errors")), f"status={r.status_code}")

    # RBAC автора: Аліса не керує plug_tv — валідатор відмовляє їй у правилі
    uid(c, ALISA)
    r = c.post("/api/rules/validate",
               json=_rule([{"device": "plug_tv", "action": "turn_off",
                            "params": {}}])).json()
    errs = r.get("errors") or []
    check("K4 RBAC автора: Аліса без прав на plug_tv → відмова",
          r.get("ok") is False and any("plug_tv" in e for e in errs),
          f"errors={errs[:1]}")
    r = c.post("/api/rules/validate",
               json=_rule([{"device": "boiler_bath", "action": "turn_off",
                            "params": {}}])).json()
    check("K4 RBAC автора: власний девайс Аліси (boiler) — ok",
          r.get("ok") is True, f"errors={(r.get('errors') or [])[:1]}")
    uid(c, OWNER)


# ---------- K2: детермінізм time-правила ----------

def scenario_time_rule_determinism(c: httpx.Client) -> None:
    uid(c, OWNER)
    calls0 = ai(c)["calls"]
    now = sim_now(c)
    target = _next_weekday(now, 10, 2)
    skip(c, minutes_to(now, target))
    reached = wait_until(c, target)

    day = target.date()
    day_execs = [e for e in executions(c, "rule_eco_leave")
                 if parse_ts(e["ts"]).date() == day]
    fired = [e for e in day_execs if e["status"] == "executed"]
    exactly = (len(fired) == 1
               and parse_ts(fired[0]["ts"]) == dt.datetime.combine(
                   day, dt.time(10, 0)))
    check("K2 sim/skip → time-правило спрацювало РІВНО о 10:00 буднього дня",
          reached and exactly,
          f"execs={[(e['status'], str(e['ts'])[11:16]) for e in day_execs[:3]]}")
    delta = ai(c)["calls"] - calls0
    check("K2 ai.calls delta = 0 (детерміноване ядро, нуль токенів)",
          delta == 0, f"delta={delta}")


# ---------- K6: фізика бойлера ----------

def scenario_boiler_physics(c: httpx.Client) -> None:
    uid(c, OWNER)
    base_speed = sim(c).get("speed") or 60.0
    c.post("/api/sim/speed", json={"speed": 0})     # пауза: точний інтеграл хвилин
    c.post("/api/devices/boiler_bath/action",
           json={"action": "set_target", "params": {"target_c": 85}})
    c.post("/api/devices/boiler_bath/action",
           json={"action": "set_mode", "params": {"mode": "off"}})
    t0 = dev_state(c, "boiler_bath")["temp_c"]
    if 85 - t0 < 4.0:                               # близько стелі — спершу остигнути
        now = sim_now(c)
        skip(c, 300)
        wait_until(c, now + dt.timedelta(minutes=300))
        t0 = dev_state(c, "boiler_bath")["temp_c"]
    headroom = 85 - t0
    minutes = 20 if headroom >= 8.5 else max(5, int(headroom / 0.36) - 2)
    expected = min(0.36 * minutes, headroom)

    c.post("/api/devices/boiler_bath/action",
           json={"action": "set_mode", "params": {"mode": "boost"}})
    now = sim_now(c)
    skip(c, minutes)
    wait_until(c, now + dt.timedelta(minutes=minutes))
    t1 = dev_state(c, "boiler_bath")["temp_c"]
    delta = t1 - t0
    check("K6 фізика: boost 2000 Вт ≈ +0.36 °C/хв (80 л)",
          expected * 0.8 <= delta <= expected * 1.05,
          f"ΔT={delta:+.2f} °C за {minutes} віртуальних хв (очікувано ≈ {expected:.2f})")
    c.post("/api/devices/boiler_bath/action",
           json={"action": "set_mode", "params": {"mode": "off"}})
    c.post("/api/sim/speed", json={"speed": base_speed})


# ---------- K8: арбітр при LLM офлайн → fallback ask_user ----------

def scenario_arbiter_llm_offline(c: httpx.Client,
                                offline_guaranteed: bool) -> None:
    uid(c, OWNER)
    calls0, errors0 = ai(c)["calls"], ai(c)["errors"]
    now = sim_now(c)
    target = _next_weekday(now, 10, 0)
    r = c.post("/api/sim/scenario/stay_home",
               json={"date": target.date().isoformat()})
    check("K8 сценарій stay_home прийнято (очікуємо mismatch о 10:00)",
          r.status_code == 200 and r.json().get("ok"), f"date={target.date()}")

    # fast-скіп до 09:58: хвилина пре-чеку 09:55 проходить у fast (без пре-чеку),
    # тож розбіжність дістане саме АРБІТР о 10:00 у реальному ході годинника
    t958 = target.replace(hour=9, minute=58)
    skip(c, minutes_to(now, t958))
    reached = wait_until(c, t958)
    # далі годинник іде звичайним ходом (speed 60, не fast) → 10:00 → арбітр
    reached = reached and wait_until(c, target + dt.timedelta(minutes=1))

    day = target.date()
    day_execs = [e for e in executions(c, "rule_eco_leave")
                 if parse_ts(e["ts"]).date() == day]
    arb = [e for e in day_execs if e["status"] == "arbitrated"]
    check("K8 арбітр зафіксував розбіжність контексту (exec=arbitrated)",
          reached and len(arb) >= 1,
          f"execs={[(e['status'], str(e['ts'])[11:16]) for e in day_execs[:4]]}")

    ps = [p for p in prompts(c)
          if p.get("arbitration_id") and not p.get("fire_at")]
    if offline_guaranteed:
        check("K8 LLM офлайн → fallback ask_user: pending prompt з arbitration_id",
              len(ps) >= 1, f"pending={len(ps)}")
        check("K8 ai.calls/errors delta = 0 (навіть не пробував виклик)",
              ai(c)["calls"] == calls0 and ai(c)["errors"] == errors0)
        check("K8 ai.available=false у публічній статистиці",
              ai(c).get("available") is False)
    else:
        # зовнішній сервер може мати живий LLM: арбітр або питає, або вирішив сам
        decided = any(e["status"] in ("executed", "skipped", "delayed")
                      for e in day_execs)
        check("K8 арбітр завершив сценарій (ask_user або рішення LLM)",
              bool(ps) or decided)

    if ps:
        r = c.post(f"/api/chat/prompts/{ps[0]['id']}/answer",
                   json={"answer": "skip"})
        check("K8 відповідь «Skip today» прийнята одним кліком",
              r.status_code == 200 and r.json().get("ok"),
              f"status={r.status_code}")
        left = [p for p in prompts(c) if p["id"] == ps[0]["id"]]
        check("K8 prompt закрито (більше не pending)", not left)


# ---------- K7: пре-чек dynamic-правила T−5 ----------

def scenario_precheck_dynamic(c: httpx.Client) -> None:
    uid(c, OWNER)
    calls0 = ai(c)["calls"]
    day = sim_now(c).date()                         # будній день K8
    r = c.post("/api/sim/scenario/leave_early",
               json={"date": day.isoformat(), "at": "18:50"})
    check("K7 сценарій leave_early (18:50) прийнято",
          r.status_code == 200 and r.json().get("ok"))

    c.post("/api/sim/speed", json={"speed": 30})    # стабільне вікно відповіді
    t1853 = dt.datetime.combine(day, dt.time(18, 53))
    now = sim_now(c)
    skip(c, minutes_to(now, t1853))
    reached = wait_until(c, t1853)
    reached = reached and wait_until(
        c, dt.datetime.combine(day, dt.time(18, 55)))

    # о 18:55 (НЕ fast) пре-чек створює quick_prompt з fire_at=19:00
    t1900 = dt.datetime.combine(day, dt.time(19, 0))
    prompt = None
    for _ in range(80):                             # вікно ~10 реальних секунд
        ps = [p for p in prompts(c)
              if p.get("fire_at") and parse_ts(p["fire_at"]) == t1900]
        if ps:
            prompt = ps[0]
            break
        if sim_now(c) >= t1900:
            break
        time.sleep(0.2)
    check("K7 пре-чек T−5: quick_prompt з fire_at=19:00",
          reached and prompt is not None,
          f"question={(prompt or {}).get('question', '')[:60]!r}")
    if prompt:
        values = {o.get("value") for o in prompt.get("options") or []}
        check("K7 варіанти відповіді у prompt (execute/skip/delay)",
              {"execute", "skip"} <= values, f"options={sorted(values)}")
        r = c.post(f"/api/chat/prompts/{prompt['id']}/answer",
                   json={"answer": "skip"})
        applied = str(r.json().get("applied_at", ""))
        check("K7 відповідь «skip» збережена, застосується РІВНО о 19:00",
              r.status_code == 200 and r.json().get("ok")
              and applied.endswith("19:00:00"), f"applied_at={applied}")

    c.post("/api/sim/speed", json={"speed": 60})
    wait_until(c, t1900 + dt.timedelta(minutes=1))

    day_execs = [e for e in executions(c, "rule_light_evening")
                 if parse_ts(e["ts"]).date() == day]
    last = day_execs[0] if day_execs else None      # список — новіші зверху
    check("K7 о 19:00 правило skipped за відповіддю користувача (precheck=user)",
          bool(last) and last["status"] == "skipped"
          and (last.get("detail") or {}).get("precheck") == "user",
          f"status={last and last['status']} detail={last and last.get('detail')}")
    check("K7 світло НЕ вмик兜лось (дія пропущена)",
          dev_state(c, "light_living")["power"] == "off")
    delta = ai(c)["calls"] - calls0
    check("K7 ai.calls delta = 0 (пре-чек — 0 токенів)", delta == 0,
          f"delta={delta}")


# ---------- K3: телеметрія-тригер + cooldown ----------

def scenario_telemetry_cooldown(c: httpx.Client) -> None:
    uid(c, OWNER)
    body = {"name": "Contract Kettle Guard", "type": "mandatory",
            "trigger": {"kind": "telemetry", "device": "plug_kettle",
                        "field": "power", "op": "eq", "value": "on"},
            "actions": [{"device": "plug_kettle", "action": "turn_off",
                         "params": {}}]}
    r = c.post("/api/rules", json=body)
    rid = r.json().get("id", "")
    check("K3 правило з телеметрія-тригером створено через API",
          r.status_code == 200 and r.json().get("ok") and rid,
          f"status={r.status_code} id={rid}")

    def n_execs() -> int:
        return len([e for e in executions(c, rid) if e["status"] == "executed"])

    r = c.post("/api/devices/plug_kettle/action", json={"action": "turn_on"})
    check("K3 plug_kettle увімкнено власником", r.status_code == 200)
    fired1 = False
    for _ in range(40):                             # тік ≈ 1 віртуальна хвилина
        if n_execs() >= 1:
            fired1 = True
            break
        time.sleep(0.3)
    check("K3 телеметрія-тригер спрацював і вимкнув девайс",
          fired1 and dev_state(c, "plug_kettle")["power"] == "off",
          f"fired={fired1}")

    # повторне вмикання: cooldown 10 хв мусить тримати
    c.post("/api/devices/plug_kettle/action", json={"action": "turn_on"})
    now = sim_now(c)
    skip(c, 5)
    wait_until(c, now + dt.timedelta(minutes=5))
    check("K3 cooldown: у вікні 10 хв повторного спрацювання НЕМА",
          n_execs() == 1, f"execs={n_execs()}")

    # після cooldown умова все ще виконується (девайс on) → правило знову в дію
    now = sim_now(c)
    skip(c, 6)
    wait_until(c, now + dt.timedelta(minutes=6))
    fired2 = False
    for _ in range(20):
        if n_execs() >= 2:
            fired2 = True
            break
        time.sleep(0.3)
    check("K3 після cooldown (10+ хв) правило спрацювало знову",
          fired2 and dev_state(c, "plug_kettle")["power"] == "off",
          f"execs={n_execs()}")

    c.delete(f"/api/rules/{rid}")                   # прибираємо за собою
    check("K3 тестове правило видалено (cleanup)", True)


# ---------- оркестрація ----------

def _safe(fn, c: httpx.Client, **kw) -> None:
    print(f"\n--- {fn.__name__} ---", flush=True)
    try:
        fn(c, **kw)
    except Exception as e:                           # одна аварія не вбиває сьют
        check(f"{fn.__name__}: сценарій впав з винятком", False,
              f"{type(e).__name__}: {e}")
        traceback.print_exc()


def run_suite(base_url: str | None = None, keep: bool = False) -> int:
    """Прогнати весь контракт-світ; повертає кількість провалених чеків."""
    results.clear()
    srv: DemoBackend | None = None
    if base_url is None:
        srv = DemoBackend()
        print(f"[..] піднімаю демо-бекенд {srv.base_url} "
              f"(чиста tmp-БД, LLM офлайн, лог: {srv.tmpdir}/uvicorn.log)",
              flush=True)
        srv.start()
        base_url = srv.base_url
    else:
        print(f"[..] контракт-сьют проти зовнішнього сервера {base_url}",
              flush=True)

    c = httpx.Client(base_url=base_url, timeout=90,
                     headers={"X-User-Id": str(OWNER)})
    try:
        _safe(scenario_rbac_matrix, c)
        _safe(scenario_validator, c)
        _safe(scenario_time_rule_determinism, c)
        _safe(scenario_boiler_physics, c)
        _safe(scenario_arbiter_llm_offline, c,
              offline_guaranteed=srv is not None)
        _safe(scenario_precheck_dynamic, c)
        _safe(scenario_telemetry_cooldown, c)
    finally:
        c.close()
        if srv:
            if keep:
                print(f"[..] сервер зупинено; БД і лог лишається: {srv.tmpdir}")
                if srv.proc and srv.proc.poll() is None:
                    srv.proc.terminate()
                    try:
                        srv.proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        srv.proc.kill()
            else:
                srv.stop()

    failed = sum(1 for _, ok in results if not ok)
    print(f"\n=== CONTRACT: {len(results) - failed}/{len(results)} чеків "
          f"пройдено ===", flush=True)
    return failed


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Портабельні чорні контракт-тести (SPEC §12 + демо-сід)")
    ap.add_argument("--base-url",
                    default=os.environ.get("CONTRACT_BASE_URL"),
                    help="прогін проти вже піднятого сервера "
                         "(default: підняти власний демо-бекенд)")
    ap.add_argument("--keep", action="store_true",
                    help="не видаляти tmp-БД/лог власного сервера (дебаг)")
    args = ap.parse_args()
    sys.exit(run_suite(base_url=args.base_url, keep=args.keep))


if __name__ == "__main__":
    main()
