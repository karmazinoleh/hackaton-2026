"""Юніт-тести simulate_slots (чиста функція, без БД/LLM). Див. FEATURES E1.

Запуск:  cd backend && .venv/bin/python -m tests.test_planner
"""
from datetime import date, datetime

from app.economy.core import check_slots_cover, price_at
from app.optimizer.planner import (COMFORT_C, DEMAND_ANCHORS, demand_anchor,
                                  simulate_slots)

# Смуги поточного плану G12w (дзеркало seed-тарифів)
G12W = [
    {"starts_min": 1320, "ends_min": 1440, "price_pln_kwh": 0.45},
    {"starts_min": 0, "ends_min": 360, "price_pln_kwh": 0.45},
    {"starts_min": 360, "ends_min": 1320, "price_pln_kwh": 0.85},
]
G11 = [{"starts_min": 0, "ends_min": 1440, "price_pln_kwh": 0.78}]


def test_night_window_current_plan():
    """G12w, бойлер 32°C, душ 07:20 -> найдешевший НІЧНИЙ слот, що доживає."""
    sim = simulate_slots(temp_c=32.0, target_c=62.0, volume_l=80, watts=2000,
                         demand_min=440, slots=G12W)
    assert sim["best"] is not None, "мусить знайти план"
    best = sim["best"]
    assert best["price"] == 0.45, "виграшний слот мусить бути нічним"
    assert best["temp_at_demand"] >= COMFORT_C, "обраний слот «доживає»"
    # при рівних цінах усіх нічних слотів виграє НАЙПІЗНІШИЙ (менше втрат)
    feasible = [c for c in sim["candidates"] if c["feasible"]]
    assert best["start_rel"] == min(c["start_rel"] for c in feasible)
    # найдешевший слот взагалі (найдальший нічний) відкинуто: остигне
    assert any("остигне" in (c["reject_reason"] or "") and c["price"] == 0.45
               for c in sim["candidates"]), "хоч один найдешевший слот мусив «не дожити»"


def test_ready_boiler_no_plan():
    """Бойлер 61.5°C при цілі 62 -> «запасне» тепло не купуємо."""
    sim = simulate_slots(temp_c=61.5, target_c=62.0, volume_l=80, watts=2000,
                         demand_min=440, slots=G12W)
    assert sim["best"] is None and sim["candidates"] == []
    assert "не купуємо" in "".join(sim["why"])


def test_cheapest_rejected_feasibility_wins():
    """Найдешевший слот не «доживає» -> обирається ДОРОЖЧИЙ, але придатний."""
    # холодний бойлер: ΔT=42°C -> τ≈119 хв; вузька «суперніч» 01:15–01:40 на 8 год раніше за душ 09:15
    slots = [
        {"starts_min": 75, "ends_min": 100, "price_pln_kwh": 0.20},
        {"starts_min": 0, "ends_min": 75, "price_pln_kwh": 0.90},
        {"starts_min": 100, "ends_min": 1440, "price_pln_kwh": 0.90},
    ]
    sim = simulate_slots(temp_c=20.0, target_c=62.0, volume_l=80, watts=2000,
                         demand_min=560, slots=slots)
    best = sim["best"]
    assert best is not None and best["price"] == 0.90
    cheap = [c for c in sim["candidates"] if c["price"] == 0.20]
    assert cheap and all(not c["feasible"] for c in cheap)
    assert all("остигне" in (c["reject_reason"] or "") for c in cheap)
    assert any("відкинуто" in w for w in sim["why"]), "пояснення мусить назвати причину відсіювання"


def test_flat_plan_latest_slot_wins():
    """Однотарифний план: усі ціни рівні -> пізніший (ближчий до попиту) слот."""
    sim = simulate_slots(temp_c=32.0, target_c=62.0, volume_l=80, watts=2000,
                         demand_min=440, slots=G11)
    best = sim["best"]
    assert best["price"] == 0.78
    feasible = [c for c in sim["candidates"] if c["feasible"]]
    assert best["start_rel"] == min(c["start_rel"] for c in feasible)
    assert any("рівна ціна" in (c["reject_reason"] or "") for c in feasible)


def test_demand_anchors():
    """Якір попиту: будень 07:20, вихідний 09:15 (узгоджено з occupants.py)."""
    assert demand_anchor(date(2026, 12, 4)) == 440      # п'ятниця
    assert demand_anchor(date(2026, 12, 5)) == 9 * 60 + 15   # субота
    assert DEMAND_ANCHORS["weekday"] == (7, 20)


def test_slot_helpers():
    """price_at по краях смуг + детекція дір у покритті доби."""
    assert price_at(G12W, 0) == 0.45 and price_at(G12W, 359) == 0.45
    assert price_at(G12W, 360) == 0.85 and price_at(G12W, 1439) == 0.45
    assert price_at([{"starts_min": 0, "ends_min": 100, "price": 1.0}], 200) is None
    assert check_slots_cover([]) != []
    holes = check_slots_cover([{"starts_min": 0, "ends_min": 600, "price": 0.5}])
    assert holes and "Діра" in holes[0]


def test_all_feasible_meet_comfort():
    """Інваріант: обраний слот і всі придатні кандидати тримають поріг комфорту."""
    for slots in (G12W, G11):
        sim = simulate_slots(temp_c=30.0, target_c=62.0, volume_l=80, watts=2000,
                             demand_min=555, slots=slots)
        for c in sim["candidates"]:
            if c["feasible"]:
                assert c["temp_at_demand"] >= COMFORT_C
        if sim["best"]:
            assert sim["best"]["temp_at_demand"] >= COMFORT_C


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів simulate_slots")


if __name__ == "__main__":
    main()
