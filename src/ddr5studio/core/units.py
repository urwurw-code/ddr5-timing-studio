"""Преобразования времени DDR5 и правило округления JESD400-5B (0.3%)."""
from __future__ import annotations

from .constants import DEFAULT_CL_MAX, DEFAULT_CL_MIN, tck_from_rate


def time_to_ticks(time_ps: int, tck_ps: int) -> int:
    """Время в пс -> число тактов по алгоритму JESD400-5B.

    Эквивалент float-кода из DDR5 SPD tools:
        floor((time_ps * 997 / tck_ps + 1000) / 1000)
    но без потери точности.
    """
    time_ps = max(0, int(time_ps))
    if time_ps == 0:
        return 0
    tck_ps = max(1, int(tck_ps))
    return (time_ps * 997 + tck_ps * 1000) // (tck_ps * 1000)


def ticks_to_raw_ps(ticks: int, tck_ps: int) -> int:
    """Минимальное целое время (пс), которое даёт ровно ``ticks`` тактов."""
    ticks = max(0, int(ticks))
    tck_ps = max(1, int(tck_ps))
    if ticks == 0:
        return 0
    # Ищем минимум, для которого time_to_ticks(time, tck) == ticks.
    raw = (ticks * tck_ps * 1000) // 997
    while raw > 0 and time_to_ticks(raw - 1, tck_ps) >= ticks:
        raw -= 1
    while time_to_ticks(raw, tck_ps) < ticks:
        raw += 1
    return raw


def ticks_to_raw_unit(ticks: int, tck_ps: int, unit: str) -> int:
    """Подобрать целое значение в единицах поля (ps/ns) под число тактов."""
    ticks = max(0, int(ticks))
    if ticks == 0:
        return 0
    if unit == "ps":
        return ticks_to_raw_ps(ticks, tck_ps)
    target_ps = ticks_to_raw_ps(ticks, tck_ps)
    base_ns = max(0, target_ps // 1000)
    candidates = {max(0, base_ns + d) for d in range(-2, 5)}
    exact = [ns for ns in sorted(candidates) if time_to_ticks(ns * 1000, tck_ps) == ticks]
    if exact:
        return min(exact)
    # Нет точного значения (шаг 1 нс больше такта): минимально не занижаем.
    above = [ns for ns in sorted(candidates) if time_to_ticks(ns * 1000, tck_ps) >= ticks]
    if above:
        return min(above)
    return max(0, base_ns + 2)


def voltage_to_byte(mv: int) -> int:
    """DDR5 voltage code: 3 бита целых вольт + 5 бит шага 50 мВ.

    ``mv`` задаётся в милливольтах: 1350 → 0x27 (1.35 В).
    """
    cv = max(0, int(round(int(mv) / 10.0)))  # санти-вольты, как в Utilities.cs
    whole = min(7, cv // 100)
    rem = max(0, cv - whole * 100)
    hundredths = min(31, int(round(rem / 5.0)))
    return ((whole & 0x7) << 5) | (hundredths & 0x1F)


def byte_to_voltage(code: int) -> int:
    """Код напряжения DDR5 → милливольты (0x25 → 1250 мВ)."""
    code = int(code) & 0xFF
    return (((code >> 5) & 0x07) * 100 + (code & 0x1F) * 5) * 10


def encode_voltage_mv(mv: int) -> int:
    """Нормализовать вводимое напряжение к сетке кода DDR5 (50 мВ)."""
    return byte_to_voltage(voltage_to_byte(mv))


def cl_is_valid(cl: int) -> bool:
    return DEFAULT_CL_MIN <= cl <= DEFAULT_CL_MAX and cl % 2 == 0


def even_ceil_cl(required: int) -> int:
    required = max(DEFAULT_CL_MIN, int(required))
    if required % 2:
        required += 1
    return min(DEFAULT_CL_MAX, required)


def mask_to_cls(mask: int) -> list[int]:
    return [DEFAULT_CL_MIN + 2 * bit for bit in range(40) if (mask >> bit) & 1]


def cls_to_mask(values: list[int] | tuple[int, ...] | set[int]) -> int:
    mask = 0
    for cl in values:
        if cl_is_valid(cl):
            mask |= 1 << ((cl - DEFAULT_CL_MIN) // 2)
    return mask


def shift_cl_mask(mask: int, delta_cl: int) -> int:
    """Сдвинуть все поддерживаемые CL на чётное delta_cl (например +2)."""
    result = 0
    for cl in mask_to_cls(mask):
        new_cl = cl + delta_cl
        if cl_is_valid(new_cl):
            result |= 1 << ((new_cl - DEFAULT_CL_MIN) // 2)
    return result


def effective_cl(t_aa_ps: int, tck_ps: int, cl_mask: int | None = None) -> tuple[int, int]:
    """Вернуть (требуемые такты tAA, эффективный CL).

    Для XMP эффективный CL — минимальный supported CL из маски, который
    не меньше требуемого. Если подходящего нет, возвращается требуемый CL
    (валидатор сообщит о несоответствии маски).
    """
    required = time_to_ticks(t_aa_ps, tck_ps)
    if cl_mask:
        supported = [cl for cl in mask_to_cls(cl_mask) if cl >= required]
        if supported:
            return required, min(supported)
    return required, required


def approximate_latency_ns(cl: int, tck_ps: int) -> float:
    return cl * tck_ps / 1000.0


def rate_for_tck(tck_ps: int) -> int:
    """Обратно-совместимый псевдоним для тестов/UI."""
    from .constants import nominal_rate_from_tck

    return nominal_rate_from_tck(tck_ps)


def rate_to_tck(rate_mt: int) -> int:
    return tck_from_rate(rate_mt)
