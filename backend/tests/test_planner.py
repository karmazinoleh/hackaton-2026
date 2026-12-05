"""Юніт-тести simulate_slots (чиста функція, без БД/LLM). Див. FEATURES E1.

Семантика: target_c = ЗАПИТАНА t°C НА МОМЕНТ ПОПИТУ; планувальник компенсує
остигання (heat_end_c <= 85°C, бісекція) і цінує нагрів по 5-хв чанках лічильника.

Запуск:  cd backend && .venv/bin/python -m tests.test_planner
"""
from datetime import date

from app.economy.core import check_slots_cover, heating_cost_pln, price_at
from app.optimizer.planner import (BOILER_MAX_C, DEMAND_SCHEDULE, demand_anchor,
                                   simulate_slots)
from app.optimizer.thermal import heat_with_cooling

# Смуги поточного плану G12w (дзеркало seed-тарифів)
G12W = [
    {"starts_min": 1320, "ends_min": 1440, "price_pln_kwh": 0.45},
    {"starts_min": 0, "ends_min": 360, "price_pln_kwh": 0.45},
    {"starts_min": 360, "ends_min": 1320, "price_pln_kwh": 0.85},
]
G11 = [{"starts_min": 0, "ends_min": 1440, "price_pln_kwh": 0.78}]
G12D = [
    {"starts_min": 1320, "ends_min": 1440, "price_pln_kwh": 0.35},
    {"starts_min": 0, "ends_min": 360, "price_pln_kwh": 0.35},
    {"starts_min": 360, "ends_min": 600, "price_pln_kwh": 0.70},
    {"starts_min": 600, "ends_min": 1080, "price_pln_kwh": 0.95},
    {"starts_min": 1080, "ends_min": 1320, "price_pln_kwh": 0.70},
]


def test_night_window_delivers_requested_temp():
    """G12w, бойлер 32°C, запитані 55°C на 07:20 -> нічний слот, доставка = запиту."""
    sim = simulate_slots(temp_c=32.0, target_c=55.0, volume_l=80, watts=2000,
                         demand_min=440, slots=G12W)
    best = sim["best"]
    assert best is not None
    assert best["price"] == 0.45, "виграшний слот — нічний"
    # ГАРАНТІЯ КОНТРАКТУ: на момент попиту — запитана t°C (±0.25)
    assert abs(best["temp_at_demand"] - 55.0) <= 0.25
    assert best["heat_end_c"] >= 55.0, "компенсація: гріємо не нижче запитаного"
    assert best["heat_end_c"] <= BOILER_MAX_C
    # ГРОШІ (база vs план): база — boost просто перед попитом
    assert sim["baseline"] is not None
    assert sim["baseline"]["cost_pln"] > best["cost_pln"]
    assert sim["saved_pln"] == round(sim["baseline"]["cost_pln"] - best["cost_pln"], 2)
    assert sim["saved_pln"] > 0
    # при рівних нічних цінах виграє найдешевший з найменшими втратами:
    feasible = [c for c in sim["candidates"] if c["feasible"]]
    assert best["cost_pln"] == min(c["cost_pln"] for c in feasible)
    same_price = [c for c in feasible if c["cost_pln"] == best["cost_pln"]]
    assert best["start_rel"] == min(c["start_rel"] for c in same_price)


def test_user_case_70c_at_noon():
    """Кейс з пісочниці: 30°C, запитані 70°C о 12:00, 3-зонний план.

    Раніше «гріємо до 70 і остигнемо до 59.1»; тепер heat_end ~82-84°C по
    нічній ціні 0.35, і рівно 70°C на момент попиту. Найдальші слоти відкинуті:
    навіть з максимуму 85°C не дотягнуть.
    """
    sim = simulate_slots(temp_c=30.0, target_c=70.0, volume_l=80, watts=2000,
                         demand_min=720, slots=G12D)
    best = sim["best"]
    assert best is not None
    assert abs(best["temp_at_demand"] - 70.0) <= 0.25, "доставка = запит"
    assert best["heat_end_c"] > 70.0, "компенсація остигання працює"
    assert best["heat_end_c"] <= BOILER_MAX_C
    # найдальші дешеві слоти фізично не можуть доставити 70°C
    far = [c for c in sim["candidates"] if c["start_rel"] >= 465]
    assert far and all(not c["feasible"] for c in far)
    assert all("the maximum" in (c["reject_reason"] or "") for c in far)
    # а сусідній слот доставки — рівно на стелі 85°C (компенсація впирається у фізику)
    cap = next(c for c in sim["candidates"] if c["start_rel"] == 450)
    assert cap["feasible"] and cap["heat_end_c"] == BOILER_MAX_C
    assert any("cooling compensation" in w.lower() or "heating ends" in w.lower()
               for w in sim["why"])


def test_unreachable_target_no_plan():
    """Запит 85°C на момент попиту недосяжний: будь-яке чекання потребує >85°C."""
    sim = simulate_slots(temp_c=30.0, target_c=85.0, volume_l=80, watts=2000,
                         demand_min=720, slots=G12D)
    assert sim["best"] is None
    assert any("not enough time" in (c["reject_reason"] or "").lower()
               or "the maximum" in (c["reject_reason"] or "")
               for c in sim["candidates"])

    sim2 = simulate_slots(temp_c=30.0, target_c=90.0, volume_l=80, watts=2000,
                          demand_min=720, slots=G12D)
    assert sim2["best"] is None and sim2["candidates"] == []
    assert "physical maximum" in "".join(sim2["why"])


def test_ready_boiler_no_plan():
    """Бойлер 60°C при запитаних 55°C -> «запасне» тепло не купуємо."""
    sim = simulate_slots(temp_c=60.0, target_c=55.0, volume_l=80, watts=2000,
                         demand_min=440, slots=G12W)
    assert sim["best"] is None and sim["candidates"] == []
    assert "Avoid heating extra water" in "".join(sim["why"])


def test_straddle_price_integration():
    """Нагрівне вікно, що перетинає зміну тарифу: ціна по 5-хв чанках лічильника,
    а не «ціна старту на все кВт·год» (стара брехня ~2× на цих межах)."""
    # старт 05:45 (345), τ = 66 хв -> чанки сітки, ціна на момент фіксу чанка
    cost, breakdown = heating_cost_pln(345, 66.0, 2000.0, G12W)
    kwh_min = 2000.0 / 60.0 / 1000.0
    # чанки [345,350):p(350)=0.45, [350,355):p(355)=0.45, далі фікс о 360+ -> 0.85
    expected = round(kwh_min * 10 * 0.45 + kwh_min * 56 * 0.85, 2)
    assert cost == expected, "дзеркало _flush_usage: ціна на момент фіксу чанка"
    assert set(breakdown) == {0.45, 0.85}
    # повністю в одній смузі: 01:00, τ=60 -> усе по 0.45
    cost2, bd2 = heating_cost_pln(60, 60.0, 2000.0, G12W)
    assert set(bd2) == {0.45} and cost2 == round(kwh_min * 60 * 0.45, 2)
    # перехід доби (старт 23:50 -> 00:xx) — той самий нічний тариф обабіч
    cost3, bd3 = heating_cost_pln(1430, 60.0, 2000.0, G12W)
    assert cost3 == round(kwh_min * 60 * 0.45, 2)


def test_flat_plan_latest_slot_wins():
    """Однотарифний план: вартість падає до попиту (менше компенсації) ->
    найдешевший слот — найближчий до попиту (мінімум втрат)."""
    sim = simulate_slots(temp_c=32.0, target_c=55.0, volume_l=80, watts=2000,
                         demand_min=440, slots=G11)
    best = sim["best"]
    assert best["price"] == 0.78
    feasible = [c for c in sim["candidates"] if c["feasible"]]
    assert best["cost_pln"] == min(c["cost_pln"] for c in feasible)
    assert best["start_rel"] == min(c["start_rel"] for c in feasible)
    assert any("More expensive slot" in (c["reject_reason"] or "") for c in feasible)
    # інваріант компенсації: дальший слот гріє вище і споживає більше
    by_rel = {c["start_rel"]: c for c in feasible}
    rels = sorted(by_rel, reverse=True)
    assert by_rel[rels[0]]["kwh"] >= by_rel[rels[-1]]["kwh"]


def test_demand_anchors():
    """Розклад попиту: будень душ 07:20 + посуд 19:45; вихідний душ 09:15."""
    assert demand_anchor(date(2026, 12, 4)) == 440            # п'ятниця
    assert demand_anchor(date(2026, 12, 5)) == 9 * 60 + 15   # субота
    wd = DEMAND_SCHEDULE["weekday"]
    assert wd[0]["at"] == (7, 20) and wd[0]["target_c"] == 55.0
    assert wd[1]["at"] == (19, 45) and wd[1]["target_c"] == 45.0
    assert len(DEMAND_SCHEDULE["weekend"]) == 2


def test_slot_helpers_and_physics_mirror():
    """price_at по краях + діри + дзеркало фізики (збіг τ з формулою ±охолодження)."""
    assert price_at(G12W, 0) == 0.45 and price_at(G12W, 359) == 0.45
    assert price_at(G12W, 360) == 0.85 and price_at(G12W, 1439) == 0.45
    assert price_at([{"starts_min": 0, "ends_min": 100, "price": 1.0}], 200) is None
    assert check_slots_cover([]) != []
    assert "Gap" in check_slots_cover([{"starts_min": 0, "ends_min": 600,
                                         "price": 0.5}])[0]
    # дзеркало: 80 л / 2000 Вт -> ~0.36°C/хв мінус невелике охолодження під час нагріву
    tau, kwh = heat_with_cooling(32.0, 55.0, 20.0, 80, 2000)
    ideal = (55.0 - 32.0) / (2000 * 60.0 / (4186.0 * 80))
    assert ideal < tau < ideal * 1.15, "τ трохи довший за ідеал через одночасне охолодження"
    assert abs(kwh - 2000 * tau / 60.0 / 1000.0) < 1e-9


def test_invariants_all_feasible_deliver():
    """Інваріант: КОЖЕН придатний кандидат доставляє запитану t°C (±0.25)."""
    for slots in (G12W, G11, G12D):
        sim = simulate_slots(temp_c=30.0, target_c=55.0, volume_l=80, watts=2000,
                             demand_min=555, slots=slots)
        for c in sim["candidates"]:
            if c["feasible"]:
                assert abs(c["temp_at_demand"] - 55.0) <= 0.25
                assert c["heat_end_c"] <= BOILER_MAX_C


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів simulate_slots")


if __name__ == "__main__":
    main()
