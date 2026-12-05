"""Термомодель бойлера (для планувальника; чиста математика, без LLM).

Q = c·V·ΔT (кДж) -> кВт·год; час нагріву з потужності; охолодження Ньютона.
"""
import math

BOILER_C = 4.186  # кДж/(кг·K) ~ вода


def kwh_to_heat(volume_l: float, d_temp_c: float, efficiency: float = 0.98) -> float:
    return BOILER_C * volume_l * d_temp_c / 3600.0 / efficiency


def minutes_to_heat(volume_l: float, d_temp_c: float, watts: float) -> float:
    kwh = kwh_to_heat(volume_l, d_temp_c)
    return kwh * 60.0 * 1000.0 / watts


def cooled(temp_c: float, ambient_c: float, hours: float, k_per_h: float = 0.05) -> float:
    return ambient_c + (temp_c - ambient_c) * (1 - k_per_h * hours)


def mix_volumes(temp_c: float, liters: float, volume_l: float, inlet_c: float) -> float:
    """Забір liters літрів заміщується холодною водою inlet_c (зважене змішування).

    Дзеркало ThermalDevice._draw_fluid і _day_sim: вхідна вода = ambient (~20°C),
    НЕ ~10°C — інакше прогноз розходиться з реальною симуляцією девайса.
    Забір більший за об'єм бойлера фізично заміщує ВСЮ воду (кламп).
    """
    if volume_l <= 0 or liters <= 0:
        return temp_c
    liters = min(liters, volume_l)
    return (temp_c * max(volume_l - liters, 0.0) + inlet_c * liters) / volume_l


def simulate_heat_curve(minutes: int, start_min_abs: int, temp0: float,
                        target_c: float, watts: float, volume_l: float,
                        ambient_c: float, draws_at: dict[int, float] | None = None,
                        cool_k_per_h: float = 0.05,
                        ready_rel: int | None = None) -> dict:
    """Хвилинне дзеркало ThermalDevice._thermal_tick (+ забори води, #46).

    Нагрів з клампом по target + охолодження Ньютона; у хвилину забору СПЕРЕДУ
    віднімається змішування об'ємів (як у _day_sim: крок «забір» перед «фізика»).
    Без draws_at крива 1:1 з попередньою поведінкою heat-preview.

    start_min_abs — хвилина доби старту (0..1439); draws_at — {хвилина доби: літри};
    ready_rel — відносна хвилина «готовності» (None = не перевіряти).

    -> {points (кожні 5 хв + остання), temps{m: t}, reaches_min | None,
        draws_applied[{min, at, liters, temp_after_c}], ready_temp_c | None}
    """
    draws_at = draws_at or {}
    k = cool_k_per_h / 60.0
    gain = watts * 60.0 / (4186.0 * volume_l)
    t = float(temp0)
    started_below = t < target_c
    points = [{"min": 0, "temp_c": round(t, 2)}]
    temps: dict[int, float] = {}
    reaches: int | None = None
    draws_applied: list[dict] = []
    for m in range(1, int(minutes) + 1):
        mod = (int(start_min_abs) + m) % 1440
        liters = draws_at.get(mod)
        if liters:
            t = mix_volumes(t, liters, volume_l, ambient_c)
            draws_applied.append({"min": m, "at": f"{mod // 60:02d}:{mod % 60:02d}",
                                  "liters": float(liters), "temp_after_c": round(t, 2)})
        if t < target_c:                      # дзеркало тіку: кламп + холод
            t = min(target_c, t + gain)
        t = ambient_c + (t - ambient_c) * (1 - k)
        # «до цілі» має сенс лише якщо стартували ЗНИЗУ (інакше це охолодження)
        if started_below and reaches is None and t >= target_c - 0.1:
            reaches = m
        temps[m] = t
        if m % 5 == 0 or m == int(minutes):
            points.append({"min": m, "temp_c": round(t, 2)})
    ready_temp = temps.get(int(ready_rel)) if ready_rel is not None else None
    return {"points": points, "temps": temps, "reaches_min": reaches,
            "draws_applied": draws_applied,
            "ready_temp_c": (round(ready_temp, 4) if ready_temp is not None else None)}


def adjust_plan_for_draws(minutes: int, start_min_abs: int, temp0: float,
                          target_c: float, volume_l: float, ambient_c: float,
                          watts_by_mode: dict[str, float], mode: str,
                          draws_at: dict[int, float], ready_rel: int,
                          max_c: float = 85.0, cool_k_per_h: float = 0.05,
                          max_shift_min: int = 480, step_min: int = 15,
                          tol_c: float = 0.25) -> dict | None:
    """#46: прогноз показує, що після забору target НЕ досягається до готовності.
    Детермінований ланцюг (0 токенів), мінімум змін виграє:
      1) той самий mode → початкова target (перевіряємо), потім зсув старту
         назад кроками 15 хв (до 8 год) з тією ж target;
      2) інший mode (eco↔boost) → те саме;
      3) якщо й це не помогло — компенсація ціллю: бісекція heat_end на
         [target, 85] (як у планувальника) щоб на ready була ЗАПИТАНА t°C.
    -> {applied, mode, target_c, start_shift_min, ready_temp_c,
        reaches_target_min, points, note} | None (None = нічого змінювати не треба)
    """
    if temp0 >= target_c:
        return None                      # охолодження (follow-up), не нагрів

    def ready_of(m: str, shift: int, tgt: float) -> dict:
        # готовність — ФІКСОВАНА точка доби: при зсуві старту назад вона
        # віддаляється у вікні на туж величину (ready_rel + shift)
        return simulate_heat_curve(minutes + shift, (start_min_abs - shift) % 1440,
                                   temp0, tgt, watts_by_mode.get(m, watts_by_mode[mode]),
                                   volume_l, ambient_c, draws_at,
                                   cool_k_per_h=cool_k_per_h,
                                   ready_rel=ready_rel + shift)

    def ok(res: dict) -> bool:
        return res["ready_temp_c"] is not None and \
            res["ready_temp_c"] >= target_c - tol_c

    # початковий план уже тримає готовність? -> нічого змінювати не треба
    if ok(ready_of(mode, 0, target_c)):
        return None

    for m in [mode, "boost" if mode == "eco" else "eco"]:
        for shift in range(0, max_shift_min + 1, step_min):
            res = ready_of(m, shift, target_c)
            if ok(res):
                return {"applied": True, "mode": m, "target_c": round(target_c, 1),
                        "start_shift_min": shift,
                        "ready_temp_c": round(res["ready_temp_c"], 2),
                        "reaches_target_min": res["reaches_min"],
                        "points": res["points"],
                        "note": (f"With the planned water draws the target is not "
                                 f"reached in time. Start moved {shift} min earlier"
                                 + (f" and mode switched to {m}" if m != mode else "")
                                 + f" ({m}) keeps {target_c:.0f}°C by the ready time.")}
            # компенсація ціллю: heat_end (set_target) бісекцією на [target, 85]
            hi_res = ready_of(m, shift, max_c)
            if not ok(hi_res):
                continue                 # навіть 85°C не рятує цей (m, shift)
            lo, hi = target_c, max_c
            for _ in range(24):          # монотонно: вища target → вища t на ready
                mid = (lo + hi) / 2.0
                if ok(ready_of(m, shift, mid)):
                    hi = mid
                else:
                    lo = mid
            res = ready_of(m, shift, hi)
            tgt_show = math.ceil(hi * 10.0) / 10.0   # округлення ВГОРУ: не їсти допуск
            return {"applied": True, "mode": m, "target_c": tgt_show,
                    "start_shift_min": shift,
                    "ready_temp_c": round(res["ready_temp_c"], 2),
                    "reaches_target_min": res["reaches_min"],
                    "points": res["points"],
                    "note": (f"With the planned water draws the requested "
                             f"{target_c:.0f}°C is not reached in time. "
                             f"Heat to {tgt_show:.1f}°C (set_target"
                             + (f", mode {m}" if m != mode else "")
                             + (f", start {shift} min earlier" if shift else "")
                             + f") delivers {res['ready_temp_c']:.1f}°C by the ready time.")}
    # нічого не допомогло: чесно повідомляємо, що гарантія недосяжна
    worst = ready_of(mode, max_shift_min, max_c)
    return {"applied": False, "feasible": False, "mode": mode,
            "target_c": round(target_c, 1), "start_shift_min": 0,
            "ready_temp_c": (round(worst["ready_temp_c"], 2)
                             if worst["ready_temp_c"] is not None else None),
            "reaches_target_min": None, "points": None,
            "note": (f"The planned water draws are too large or too close to the "
                     f"ready time: even heating to the maximum {max_c:.0f}°C from "
                     f"the earliest possible start delivers only "
                     f"{(worst['ready_temp_c'] or 0):.1f}°C by the ready time "
                     f"(requested {target_c:.0f}°C).")}


def heat_with_cooling(temp_c: float, target_c: float, ambient_c: float,
                      volume_l: float, watts: float,
                      cool_k_per_h: float = 0.05) -> tuple[int, float]:
    """Дзеркало тіку бойлера (devices/thermal.py): нагрів до target з ОДНОЧАСНИМ
    лінійним охолодженням, поки temp < target. -> (хвилини, кВт·год).

    Використовується планувальником замість ідеальної формули kwh_to_heat:
    прогноз 1:1 з тим, що реально намотує лічильник (без η-запасу — девайс його
    не має, охолодження під час нагріву доводить τ).
    """
    if temp_c >= target_c:
        return 0, 0.0
    k = cool_k_per_h / 60.0
    t = temp_c
    minutes = 0
    gain = watts * 60.0 / (4186.0 * volume_l)
    while t < target_c - 1e-9 and minutes < 720:
        t_new = min(target_c, t + gain)      # нагрів хвилини (кламп по target)
        minutes += 1
        if t_new >= target_c - 1e-9:
            break                             # досягли — термостат далі не гріє
        t = ambient_c + (t_new - ambient_c) * (1 - k)
    return minutes, watts * minutes / 60.0 / 1000.0
