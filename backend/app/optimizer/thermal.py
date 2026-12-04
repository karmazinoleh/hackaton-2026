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
