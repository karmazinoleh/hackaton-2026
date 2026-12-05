"""Тести A7-розширення: керування і кастомізація КОЖНОГО типу девайса.

Ключовий інваріант: у Registry НЕМА «сліпих» типів — кожен має або actions
(керування), або settings (калібрування/фічі), зазвичай обидва. Навіть вікна:
window_sensor тепер привід з open/close, а не лише датчик.

Запуск:  cd backend && .venv/bin/python -m tests.test_devices
"""
from datetime import datetime, timedelta

from app.devices import REGISTRY
from app.devices.base import validate_config_updates

NOW = datetime(2026, 12, 5, 12, 0)


def _dev(type_: str, config: dict | None = None):
    cls = REGISTRY[type_]
    defaults = cls.manifest.get("defaults", {}).get("config", {})
    return cls(f"{type_}_t", "test", 1, {**defaults, **(config or {})}, None)


# ---------- інваріант покриття ----------

def test_every_type_is_manageable():
    """Жодного типу без actions І без settings — «некерованих» девайсів нема."""
    blind = []
    for t, cls in REGISTRY.items():
        has_actions = bool(cls.manifest.get("actions"))
        has_settings = bool(cls.manifest.get("settings"))
        if not has_actions and not has_settings:
            blind.append(t)
    assert blind == [], f"сліпі типи: {blind}"
    # і кожен маніфест з actions/settings має правильну структуру
    for t, cls in REGISTRY.items():
        for k in ("actions", "settings"):
            for name, spec in (cls.manifest.get(k) or {}).items():
                assert isinstance(spec, dict), f"{t}.{k}.{name}: не схема"


def test_settings_schema_valid():
    """Уся секція settings усіх типів валідується: defaults проходять,
    сміття відкидається."""
    for t, cls in REGISTRY.items():
        schema = cls.manifest.get("settings") or {}
        if not schema:
            continue
        defaults = cls.manifest.get("defaults", {}).get("config", {})
        clean, errors = validate_config_updates(cls.manifest, dict(defaults))
        assert errors == [], f"{t}: заводські defaults не проходять: {errors}"
        bad = {k: "сміття" for k in schema}
        clean2, errors2 = validate_config_updates(cls.manifest, bad)
        assert clean2 == {} and errors2, f"{t}: сміття мало відкинутись"


# ---------- розумне вікно ----------

def test_window_open_close_actions():
    w = _dev("window_sensor")
    assert w.state["open"] is False
    w.apply_action("open", {}, NOW)
    assert w.state["open"] is True and w.state["last_change"] == str(NOW)
    w.apply_action("close", {}, NOW + timedelta(minutes=1))
    assert w.state["open"] is False


def test_window_auto_close():
    w = _dev("window_sensor", {"auto_close_min": 30})
    w.apply_action("open", {}, NOW)
    w.tick(NOW + timedelta(minutes=29), 1, 20.0)
    assert w.state["open"] is True, "ще рано закривати"
    w.tick(NOW + timedelta(minutes=31), 1, 20.0)
    assert w.state["open"] is False, "вікно саме зачинилось через 30 хв"


def test_window_simulator_compat():
    """Старий виклик set_open(value) (симулятор/occupants) працює як раніше."""
    w = _dev("window_sensor")
    w.set_open(True)
    assert w.state["open"] is True


# ---------- замок і гараж: авто ----------

def test_lock_auto_relock():
    lock = _dev("smart_lock", {"auto_relock_min": 5})
    lock.apply_action("unlock", {}, NOW)
    assert lock.state["lock"] == "unlocked"
    lock.tick(NOW + timedelta(minutes=4), 1, 20.0)
    assert lock.state["lock"] == "unlocked"
    lock.tick(NOW + timedelta(minutes=6), 1, 20.0)
    assert lock.state["lock"] == "locked", "двері самі замикаються"


def test_garage_auto_close():
    g = _dev("garage_door", {"auto_close_min": 60})
    g.apply_action("open_door", {}, NOW)
    g.tick(NOW + timedelta(minutes=59), 1, 20.0)
    assert g.state["door"] == "open"
    g.tick(NOW + timedelta(minutes=61), 1, 20.0)
    assert g.state["door"] == "closed"


# ---------- сенсори: керування і калібрування ----------

def test_motion_trigger_and_hold():
    m = _dev("motion_sensor", {"hold_min": 3})
    assert m.state["state"] == "clear"
    m.apply_action("trigger", {}, NOW)
    assert m.state["state"] == "motion"
    m.tick(NOW + timedelta(minutes=2), 1, 20.0)
    assert m.state["state"] == "motion"
    m.tick(NOW + timedelta(minutes=4), 1, 20.0)
    assert m.state["state"] == "clear", "через hold_min рух саме очищається"


def test_presence_manual_actions():
    p = _dev("presence_sensor")
    p.apply_action("mark_away", {}, NOW)
    assert p.state["presence"] == "away"
    p.apply_action("mark_home", {}, NOW)
    assert p.state["presence"] == "home"


def test_temp_sensor_calibration():
    t = _dev("temp_sensor", {"offset_c": 2.0})
    t.tick(NOW, 1, 20.0)
    assert t.state["temp_c"] == 22.0, "ambient 20 + калібрування 2"


def test_air_quality_baseline():
    a = _dev("air_quality_sensor", {"baseline_ppm": 400, "amplitude_ppm": 200})
    # о 21:00 phase=1 -> target = 400 + 200 = 600 (було 900)
    a.state["co2_ppm"] = 600.0
    a.tick(datetime(2026, 12, 5, 21, 0), 1, 20.0)
    assert a.state["co2_ppm"] == 600


def test_meters_reset_and_factor():
    em = _dev("energy_meter", {"factor_pct": 10.0})
    em.add_kwh(1.0, 100)
    assert abs(em.state["total_kwh"] - 1.1) < 1e-6, "калібрування +10%"
    em.apply_action("reset", {}, NOW)
    assert em.state["total_kwh"] == 0.0

    wm = _dev("water_meter", {"factor_pct": -50.0})
    wm.add_liters(10.0)
    assert abs(wm.state["total_liters"] - 5.0) < 1e-6, "калібрування -50%"


# ---------- валідація нових settings ----------

def test_new_settings_validation():
    clean, errors = validate_config_updates(
        REGISTRY["window_sensor"].manifest, {"auto_close_min": 30})
    assert errors == [] and clean["auto_close_min"] == 30.0
    clean, errors = validate_config_updates(
        REGISTRY["smart_lock"].manifest, {"auto_relock_min": -1})
    assert clean == {} and errors, "відʼємний авто-замок неприпустимий"
    clean, errors = validate_config_updates(
        REGISTRY["temp_sensor"].manifest, {"offset_c": 99})
    assert clean == {} and errors, "калібрування поза межами -5..5"


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів керування девайсами "
          f"({len(REGISTRY)} типів у Registry)")


if __name__ == "__main__":
    main()
