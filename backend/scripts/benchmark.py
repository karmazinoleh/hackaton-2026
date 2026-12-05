#!/usr/bin/env python3
"""Smoke benchmark suite for the Ambient Smart Home backend.

Black-box HTTP checks against a RUNNING backend (default http://localhost:8000).
Proves the core guarantees of the architecture in ~1 minute:

  B1  service health + virtual clock exposed
  B2  home snapshot integrity (rooms / devices / manifests)
  B3  granular RBAC (member denied finance, guest denied shared devices)
  B4  device action round-trip through the engine
  B5  rule validator (accepts valid rule, rejects hallucinated device)
  B6  dynamic rule fires at 10:00 with ZERO LLM calls (deterministic core)
  B7  boiler thermal physics (clock paused: exactly N minutes of boost @2000 W)
  B8  live LLM harness: chat -> OpenCode API -> tool call -> device state (--llm)

  --contract  портабельні чорні контракт-тести (R3 / issue #19): 7 сценаріїв
              SPEC §12 (детермінізм time-правила, телеметрія+cooldown,
              валідатор, RBAC-матриця, фізика, пре-чек T-5, арбітр з офлайн
              fallback) — сам піднімає демо-бекенд на чистій tmp-БД без LLM;
              --base-url = прогін проти зовнішнього сервера (реімплементація).

Usage:
    cd backend
    .venv/bin/python scripts/benchmark.py            # fast, no LLM tokens
    .venv/bin/python scripts/benchmark.py --llm      # + live chat check (1 LLM call)
    .venv/bin/python scripts/benchmark.py --contract  # контракт-світ (self-hosted)

NOTE: the suite advances the virtual clock to the next weekday 10:02 and
briefly switches the boiler to boost. Run it on a fresh demo database:
    rm backend/smarthome.db && restart the backend

Exit code = number of failed checks.
"""
import argparse
import datetime as dt
import sys
import time
from pathlib import Path

import httpx

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    tag = "PASS" if ok else "FAIL"
    line = f"[{tag}] {name}"
    if detail:
        line += f" — {detail}"
    print(line)


def wait_for(c: httpx.Client, target: dt.datetime, tries: int = 150) -> None:
    """Poll the virtual clock until it reaches `target` (skip tasks run async)."""
    for _ in range(tries):
        now = dt.datetime.fromisoformat(c.get("/api/sim/time").json()["now"])
        if now >= target:
            return
        time.sleep(0.1)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default=None,
                    help="target backend (default: http://localhost:8000; "
                         "with --contract: self-host unless given)")
    ap.add_argument("--llm", action="store_true",
                    help="include the live LLM chat check (costs 1 OpenCode API call)")
    ap.add_argument("--contract", action="store_true",
                    help="run the portable black-box contract suite "
                         "(tests/test_contract_api.py) instead of B1-B7")
    args = ap.parse_args()

    if args.contract:
        # Портабельний контракт-світ: сам піднімає демо-бекенд на чистій БД
        # (без зовнішнього сервера і LLM-ключів); --base-url вказує, якщо
        # звіряємося з уже запущеною реімплементацією.
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from tests.test_contract_api import run_suite
        sys.exit(run_suite(base_url=args.base_url))

    base_url = args.base_url or "http://localhost:8000"
    c = httpx.Client(base_url=base_url, timeout=90,
                     headers={"X-User-Id": "1"})

    def uid(u: int) -> None:
        c.headers["X-User-Id"] = str(u)

    # ---------- B1: health + clock ----------
    try:
        r = c.get("/api/health")
        check("B1 health endpoint", r.status_code == 200)
        sim = c.get("/api/sim/time").json()
        check("B1 virtual clock + LLM stats exposed",
              "now" in sim and "ai" in sim,
              f"now={sim.get('now')} speed={sim.get('speed')} "
              f"llm_transport={sim.get('ai', {}).get('transport')}")
    except httpx.HTTPError as e:
        print(f"[FAIL] backend unreachable at {args.base_url}: {e}")
        print("Start it first:  cd backend && .venv/bin/uvicorn app.main:app --port 8000")
        sys.exit(1)

    # ---------- B2: snapshot integrity ----------
    rooms = c.get("/api/rooms").json()["rooms"]
    ndev = sum(len(r["devices"]) for r in rooms)
    check("B2 home snapshot (rooms/devices)",
          len(rooms) == 5 and ndev >= 20, f"{len(rooms)} rooms / {ndev} devices")

    # ---------- B3: granular RBAC ----------
    uid(2)
    r = c.get("/api/savings")
    check("B3 RBAC: member blocked from finance (403)", r.status_code == 403)
    uid(3)
    r = c.post("/api/devices/plug_tv/action", json={"action": "turn_on"})
    check("B3 RBAC: guest blocked from living-room plug (403)", r.status_code == 403)
    uid(2)
    r = c.post("/api/devices/light_bedroom/action", json={"action": "turn_on"})
    check("B3 RBAC: member controls own room (200)", r.status_code == 200)

    # ---------- B4: device action round-trip ----------
    uid(1)
    st_on = c.post("/api/devices/light_living/action",
                   json={"action": "turn_on"}).json()["state"]["power"]
    st_off = c.post("/api/devices/light_living/action",
                    json={"action": "turn_off"}).json()["state"]["power"]
    check("B4 device action round-trip (on -> off)",
          st_on == "on" and st_off == "off")

    # ---------- B5: rule validator ----------
    good = {"name": "bench-check", "type": "mandatory",
            "trigger": {"kind": "time", "cron": "30 6 * * *"},
            "actions": [{"device": "light_living", "action": "turn_off", "params": {}}]}
    ok1 = c.post("/api/rules/validate", json=good).json().get("ok")
    bad = {"name": "bench-hallucination", "type": "mandatory",
           "trigger": {"kind": "time", "cron": "30 6 * * *"},
           "actions": [{"device": "ghost_device", "action": "turn_off", "params": {}}]}
    rb = c.post("/api/rules/validate", json=bad).json()
    check("B5 validator accepts valid rule, rejects hallucinated device",
          ok1 is True and rb.get("ok") is False and rb.get("errors"),
          f"errors={rb.get('errors', [])[:1]}")

    # ---------- B6: deterministic rule engine (0 LLM calls) ----------
    calls_before = c.get("/api/sim/time").json()["ai"]["calls"]
    now = dt.datetime.fromisoformat(c.get("/api/sim/time").json()["now"])
    target = now.replace(hour=10, minute=2, second=0, microsecond=0)
    if target <= now:
        target += dt.timedelta(days=1)
    while target.weekday() >= 5:  # Mon..Fri only
        target += dt.timedelta(days=1)
    minutes = int((target - now).total_seconds() // 60) + 1
    c.post("/api/sim/skip", json={"minutes": minutes})
    for _ in range(240):
        if dt.datetime.fromisoformat(c.get("/api/sim/time").json()["now"]) >= target:
            break
        time.sleep(0.5)
    execs = c.get("/api/rules/rule_eco_leave/executions").json()
    day_str = target.date().isoformat()
    fired = any(e["status"] == "executed" and str(e["ts"]).startswith(day_str)
               for e in execs)
    calls_after = c.get("/api/sim/time").json()["ai"]["calls"]
    check("B6 dynamic rule fired at 10:00 with ZERO LLM calls",
          fired and calls_after == calls_before,
          f"fired={fired} llm_calls_delta={calls_after - calls_before}")

    # ---------- B7: boiler thermal physics ----------
    # At speed>0 the clock keeps running between our HTTP requests, which
    # would skew the measurement: pause the clock, heat for EXACTLY the
    # skipped minutes, then restore the original speed.
    base_speed = c.get("/api/sim/time").json().get("speed") or 60.0
    c.post("/api/sim/speed", json={"speed": 0})
    c.post("/api/devices/boiler_bath/action",
           json={"action": "set_target", "params": {"target_c": 85}})
    c.post("/api/devices/boiler_bath/action",
           json={"action": "set_mode", "params": {"mode": "off"}})
    t0 = c.get("/api/devices/boiler_bath").json()["state"]["temp_c"]
    # adaptive: if a previous run left the boiler near its max target, cool it
    if 85 - t0 < 4.0:
        now = dt.datetime.fromisoformat(c.get("/api/sim/time").json()["now"])
        c.post("/api/sim/skip", json={"minutes": 300})
        wait_for(c, now + dt.timedelta(minutes=300))
        t0 = c.get("/api/devices/boiler_bath").json()["state"]["temp_c"]
    headroom = 85 - t0
    minutes = 20 if headroom >= 8.5 else max(5, int(headroom / 0.36) - 2)
    expected = min(0.36 * minutes, headroom)
    c.post("/api/devices/boiler_bath/action",
           json={"action": "set_mode", "params": {"mode": "boost"}})
    now = dt.datetime.fromisoformat(c.get("/api/sim/time").json()["now"])
    c.post("/api/sim/skip", json={"minutes": minutes})
    wait_for(c, now + dt.timedelta(minutes=minutes))
    t1 = c.get("/api/devices/boiler_bath").json()["state"]["temp_c"]
    delta = t1 - t0
    check("B7 boiler physics (boost 2000 W ≈ +0.36 °C/min)",
          expected * 0.8 <= delta <= expected * 1.05,
          f"dT={delta:+.2f} °C over exactly {minutes} virtual minutes "
          f"(expected ≈ {expected:.1f})")
    c.post("/api/sim/speed", json={"speed": base_speed})

    # ---------- B8: live LLM harness (optional, 1 OpenCode API call) ----------
    if args.llm:
        uid(1)
        calls0 = c.get("/api/sim/time").json()["ai"]["calls"]
        r = c.post("/api/chat/message",
                   json={"text": "Please turn on the living room light."}).json()
        tools = [t["tool"] for t in r.get("tool_log", [])]
        state = c.get("/api/devices/light_living").json()["state"]["power"]
        calls1 = c.get("/api/sim/time").json()["ai"]["calls"]
        check("B8 chat -> OpenCode API -> tool -> device state",
              "control_device" in tools and state == "on" and calls1 > calls0,
              f"tools={tools} llm_calls={calls1 - calls0} reply={r.get('reply', '')[:60]!r}")
        c.post("/api/devices/light_living/action", json={"action": "turn_off"})

    failed = sum(1 for _, ok in results if not ok)
    print(f"\n=== {len(results) - failed}/{len(results)} checks passed ===")
    sys.exit(failed)


if __name__ == "__main__":
    main()
