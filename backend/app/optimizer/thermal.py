"""Термомодель бойлера (для планувальника; чиста математика, без LLM).

Q = c·V·ΔT (кДж) -> кВт·год; час нагріву з потужності; охолодження Ньютона.
"""
BOILER_C = 4.186  # кДж/(кг·K) ~ вода


def kwh_to_heat(volume_l: float, d_temp_c: float, efficiency: float = 0.98) -> float:
    return BOILER_C * volume_l * d_temp_c / 3600.0 / efficiency


def minutes_to_heat(volume_l: float, d_temp_c: float, watts: float) -> float:
    kwh = kwh_to_heat(volume_l, d_temp_c)
    return kwh * 60.0 * 1000.0 / watts


def cooled(temp_c: float, ambient_c: float, hours: float, k_per_h: float = 0.05) -> float:
    return ambient_c + (temp_c - ambient_c) * (1 - k_per_h * hours)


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
