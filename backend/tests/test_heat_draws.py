"""Юніт-тести #46: майбутні водозабори (demo draws) у прогнозі нагріву.

Запуск:  cd backend && .venv/bin/python -m tests.test_heat_draws
"""
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, Device, Room, User
from app.api.devices import heat_preview
from app.optimizer.thermal import adjust_plan_for_draws, mix_volumes, simulate_heat_curve

CP = 4186.0


def _mirror_off(minutes: int, temp0: float, target: float, watts: float,
                vol: float, ambient: float) -> list[float]:
    """Точне дзеркало СТАРОГО циклу heat-preview (перемикач off)."""
    k = 0.05 / 60.0
    gain = watts * 60.0 / (CP * vol)
    t = temp0
    out = [temp0]
    for _ in range(minutes):
        if t < target:
            t = min(target, t + gain)
        t = ambient + (t - ambient) * (1 - k)
        out.append(t)
    return out


def test_mix_volumes_weighted():
    """Змішування об'ємів: 80 л @60°C + 40 л @20°C -> 40°C."""
    assert mix_volumes(60.0, 40.0, 80.0, 20.0) == 40.0
    # нульовий забір нічого не змінює; забір >= об'єму -> вхідна вода
    assert mix_volumes(60.0, 0.0, 80.0, 20.0) == 60.0
    assert mix_volumes(60.0, 500.0, 80.0, 20.0) == 20.0


def test_off_parity_without_draws():
    """Перемикач off: крива 1:1 зі старим дзеркалом _thermal_tick."""
    res = simulate_heat_curve(180, 600, 32.0, 55.0, 2000.0, 80.0, 20.5)
    mirror = _mirror_off(180, 32.0, 55.0, 2000.0, 80.0, 20.5)
    pts = {p["min"]: p["temp_c"] for p in res["points"]}
    for m, want in enumerate(mirror):
        if m % 5 == 0 or m == 180:
            assert abs(pts[m] - want) < 0.01, (m, pts[m], want)


def test_draw_causes_dip_and_ready_miss():
    """Забір 60 л за 15 хв до готовності: провал на кривій, ready не в цілі."""
    draws = {705: 60.0}               # 60 л о 11:45 (хвилина доби) = 105-та хв вікна
    res = simulate_heat_curve(180, 600, 32.0, 55.0, 2000.0, 80.0, 20.5,
                              draws, ready_rel=120)
    assert len(res["draws_applied"]) == 1
    d = res["draws_applied"][0]
    assert d["min"] == 105 and d["liters"] == 60.0
    # провал: після забору t значно нижче цілі, потім знову греє
    before = res["temps"][104]
    assert d["temp_after_c"] < before - 20.0   # 60л @20.5°C проти ~50°C: провал
    assert res["ready_temp_c"] is not None
    assert res["ready_temp_c"] < 55.0 - 0.25, "готовність настала раніше за відновлення"


def test_adjustment_restores_ready_guarantee():
    """Скоригований план гарантує target на момент попиту (з урахуванням забору).

    Сценарій: старт 10:00, забір 60 л о 11:45 (rel 105), готовність 12:50
    (rel 170): відновлення 65 хв — вистачає НЕ ВДЯЧКУ: temp перед забором
    ~69°C (піднята ціль), після змішування ~31°C, boost за 65 хв дотягує.
    """
    draws = {705: 60.0}
    watts_by_mode = {"eco": 800.0, "boost": 2000.0}
    adj = adjust_plan_for_draws(180, 600, 32.0, 55.0, 80.0, 20.5,
                                watts_by_mode, "boost", draws, ready_rel=170)
    assert adj is not None and adj["applied"]
    assert adj["target_c"] > 55.0, "має знадобитись піднята ціль (set_target)"
    # відтворюємо скоригований план: після забору t на ready — в цілі (±0.25)
    check = simulate_heat_curve(180 + adj["start_shift_min"],
                                (600 - adj["start_shift_min"]) % 1440,
                                32.0, adj["target_c"],
                                watts_by_mode[adj["mode"]], 80.0, 20.5,
                                draws, ready_rel=adj["start_shift_min"] + 170)
    assert check["ready_temp_c"] >= 55.0 - 0.25, adj
    assert adj["note"], "пояснення у примітці обовʼязкове"


def test_adjustment_honest_infeasible():
    """Забір надто близько до готовності: жоден mode/target/зсув не рятує —
    чесне applied=False з поясненням (не обіцяємо неможливого)."""
    draws = {705: 60.0}
    adj = adjust_plan_for_draws(180, 600, 32.0, 55.0, 80.0, 20.5,
                                {"eco": 800.0, "boost": 2000.0},
                                "boost", draws, ready_rel=120)  # 15 хв на відновлення
    assert adj is not None and adj["applied"] is False and adj["feasible"] is False
    assert adj["note"]


def test_adjustment_none_when_no_need():
    """Без заборів скоригування не потрібне (None), навіть на ready."""
    adj = adjust_plan_for_draws(180, 600, 32.0, 55.0, 80.0, 20.5,
                                {"eco": 800.0, "boost": 2000.0},
                                "boost", {}, ready_rel=120)
    assert adj is None, "без заборів точка готовності і так у цілі"


# ---------- API-рівень: heat_preview зі стабами rt/db ----------

class _Dev:
    def __init__(self):
        self.state = {"power": "on", "mode": "eco", "target_c": 55,
                      "temp_c": 32.0, "power_w": 0, "volume_l": 80}
        self.config = {"volume_l": 80, "watts_eco": 800, "watts_boost": 2000,
                       "standby_w": 15}


class _Engine:
    def __init__(self):
        self.devices = {"boiler_bath": _Dev()}

    def ambient(self, _dt):
        return 20.5


class _Clock:
    def now(self):
        return datetime(2026, 12, 5, 12, 0)   # субота 12:00


class _RT:
    def __init__(self):
        self.engine = _Engine()
        self.clock = _Clock()
        self.demo_draws = {}


class _Req:
    def __init__(self, rt):
        self.app = SimpleNamespace(state=SimpleNamespace(rt=rt))


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(User(id=1, name="oleg", display_name="Олег", role="owner"))
    db.add(Room(id=1, home_id=1, name="Bathroom"))
    db.add(Device(id="boiler_bath", room_id=1, type="boiler", name="Бойлер",
                  config={"volume_l": 80, "watts_boost": 2000, "watts_eco": 800},
                  state={"power": "on", "mode": "eco", "target_c": 55,
                         "temp_c": 32.0, "power_w": 0, "volume_l": 80}))
    db.commit()
    return db


def test_heat_preview_api_off_is_literal():
    """off: поле consider_draws=False, заборів немає, старі ключі на місці."""
    rt, db = _RT(), _db()
    out = heat_preview("boiler_bath", _Req(rt), db, mode="boost",
                       start_min=600, minutes=180, target_c=55.0)
    assert out["ok"] and out["consider_draws"] is False
    assert out["draws"] == [] and out["adjusted"] is None
    assert out["reaches_target_min"] is not None and out["points"]
    # вікно 12:00–15:00: якорів DEMAND_SCHEDULE немає -> ті самі точки при on
    on = heat_preview("boiler_bath", _Req(rt), db, mode="boost",
                      start_min=600, minutes=180, target_c=55.0,
                      consider_draws=True)
    assert on["points"] == out["points"], "on без заборів у вікні == off"


def test_heat_preview_api_demo_draw_shows_dip_and_adjusts():
    """on + demo draw о 11:45, готовність 12:50: провал у кривій + adjusted план."""
    rt, db = _RT(), _db()
    rt.demo_draws = {"boiler_bath": [{"min": 705, "liters": 60.0}]}  # 11:45
    # старт 10:00 (600), готовність 12:50 (770): draw на 105-й хв, ready на 170-й
    out = heat_preview("boiler_bath", _Req(rt), db, mode="boost",
                       start_min=600, minutes=180, target_c=55.0,
                       consider_draws=True, ready_min=770)
    assert out["consider_draws"] is True
    assert any(d["min"] == 105 for d in out["draws"])
    dip = next(p for p in out["points"] if p["min"] >= 105)
    assert dip["temp_c"] < 55.0
    assert out["ready_temp_c"] is not None and out["ready_temp_c"] < 54.75
    assert out["ready_ok"] is False
    assert out["adjusted"] and out["adjusted"]["applied"], "пропозиція мусить бути скоригована"
    adj = out["adjusted"]
    assert {"mode", "target_c", "start_shift_min", "note"} <= set(adj)
    # скоригований план справді гарантує ЗАПИТАНІ 55°C на момент попиту
    check = heat_preview("boiler_bath", _Req(rt), db, mode=adj["mode"],
                         start_min=(600 - adj["start_shift_min"]) % 1440,
                         minutes=180 + adj["start_shift_min"],
                         target_c=adj["target_c"], consider_draws=True,
                         ready_min=770)
    assert check["ready_temp_c"] >= 55.0 - 0.25, (adj, check["ready_temp_c"])


def test_heat_preview_api_off_ignores_ready_and_draws():
    """off: ready_min/demo-оверайди не впливають на криву (1:1 з поточною)."""
    rt, db = _RT(), _db()
    rt.demo_draws = {"boiler_bath": [{"min": 705, "liters": 60.0}]}
    base = heat_preview("boiler_bath", _Req(rt), db, mode="boost",
                        start_min=600, minutes=180, target_c=55.0)
    with_ready = heat_preview("boiler_bath", _Req(rt), db, mode="boost",
                              start_min=600, minutes=180, target_c=55.0,
                              ready_min=720)
    assert with_ready["points"] == base["points"]
    assert with_ready["draws"] == [] and with_ready["adjusted"] is None
