"""Автоматический пересчёт таймингов при смене частоты профиля."""
from __future__ import annotations

from dataclasses import dataclass, field

from .constants import (
    MAX_SPEED,
    MIN_SPEED,
    PRIMARY_KEYS,
    TIMING_BY_KEY,
    TIMING_SPECS,
    SlotId,
    tck_from_rate,
)
from .model import Profile, profile_change_summary
from .units import (
    approximate_latency_ns,
    cl_is_valid,
    cls_to_mask,
    even_ceil_cl,
    shift_cl_mask,
    ticks_to_raw_unit,
    time_to_ticks,
)

MODE_PRESERVE_NS = "preserve_ns"
MODE_PRESERVE_CYCLES = "preserve_cycles"
RECALC_MODES = (MODE_PRESERVE_NS, MODE_PRESERVE_CYCLES)
MODE_LABELS = {
    MODE_PRESERVE_NS: "Сохранять время (нс) — безопасный",
    MODE_PRESERVE_CYCLES: "Сохранять такты — агрессивный",
}
MODE_HINTS = {
    MODE_PRESERVE_NS: (
        "Скорость растёт → CL и остальные тайминги в тактах увеличиваются. "
        "Физическое время (нс) остаётся прежним."
    ),
    MODE_PRESERVE_CYCLES: (
        "Число тактов остаётся прежним, поэтому на большей частоте время в нс "
        "уменьшается. Требует запаса по напряжению и охлаждению. Поля tRFC "
        "хранятся в целых нс и округляются до ближайшего возможного значения."
    ),
}


@dataclass
class RecalcChange:
    key: str
    label: str
    old_value: int
    new_value: int
    unit: str = ""
    old_ticks: int = 0
    new_ticks: int = 0


@dataclass
class RecalcResult:
    profile: Profile
    old_rate: int
    new_rate: int
    mode: str
    changes: list[RecalcChange] = field(default_factory=list)
    summary: str = ""

    @property
    def changed(self) -> bool:
        return bool(self.changes)


def _validate_rate(rate: int) -> int:
    rate = int(rate)
    if not MIN_SPEED <= rate <= MAX_SPEED:
        raise ValueError(f"Частота {rate} MT/s вне поддерживаемого диапазона {MIN_SPEED}..{MAX_SPEED}.")
    if rate % 10:
        raise ValueError("Частота должна быть кратна 10 MT/s.")
    return rate


def recalc_profile(
    profile: Profile,
    new_rate_mt: int,
    mode: str = MODE_PRESERVE_NS,
) -> RecalcResult:
    """Вернуть новый профиль с пересчитанными таймингами.

    Исходный объект не изменяется. Новый tCK = round(2_000_000 / частота) пс.

    preserve_ns:
        Сырые значения времени (пс/нс) не меняются. Так как tCK изменился,
        меняются производные значения в тактах. Маска XMP CL сдвигается так,
        чтобы эффективный CL соответствовал новой частоте.

    preserve_cycles:
        Для каждого ненулевого поля сохраняется старое число тактов, а сырое
        время пересчитывается под новый tCK. Это меняет физическое время в нс.
    """
    if mode not in RECALC_MODES:
        raise ValueError(f"Неизвестный режим пересчёта: {mode}")
    new_rate = _validate_rate(new_rate_mt)
    new_tck = tck_from_rate(new_rate)
    old = profile.clone()
    result = profile.clone()
    old_rate = old.data_rate
    if new_tck == old.tck_ps:
        result.tck_ps = new_tck
        return RecalcResult(result, old_rate, new_rate, mode, [], "Частота не изменилась.")

    if not old.tck_ps or not old.is_meaningful:
        result.tck_ps = new_tck
        return RecalcResult(
            result,
            old_rate,
            new_rate,
            mode,
            [RecalcChange("tCK", "tCK", old.tck_ps, new_tck, "пс")],
            "Установлен tCK профиля.",
        )

    changes: list[RecalcChange] = [
        RecalcChange("tCK", "tCK", old.tck_ps, new_tck, "пс", 1, 1)
    ]

    if mode == MODE_PRESERVE_NS:
        # Сырое время не меняется — меняются только производные такты и маска CL.
        old_cl = old.cl_ticks
        result.tck_ps = new_tck
        if result.fmt == "xmp":
            required = time_to_ticks(result.timings.get("tAA", 0), new_tck)
            target_cl = required if required % 2 == 0 else required + 1
            if 20 <= target_cl <= 98 and old.cl_mask:
                delta = target_cl - old_cl
                shifted = shift_cl_mask(old.cl_mask, delta) if delta else old.cl_mask
                if shifted:
                    result.cl_mask = shifted
                else:
                    result.cl_mask = cls_to_mask([target_cl])
            elif cl_is_valid(target_cl):
                result.cl_mask = cls_to_mask([target_cl])
        new_cl = result.cl_ticks
        if new_cl != old_cl:
            changes.append(
                RecalcChange(
                    "CL",
                    "CL (эфф.)",
                    old_cl,
                    new_cl,
                    "tCK",
                    old_cl,
                    new_cl,
                )
            )
        summary = (
            f"{old_rate} → {new_rate} MT/s · CL {old_cl} → {new_cl} · "
            f"{approximate_latency_ns(new_cl, new_tck):.2f} нс. Время в нс сохранено."
        )
    else:
        for spec in TIMING_SPECS:
            old_raw = old.timings.get(spec.key, 0)
            if old_raw <= 0:
                continue
            old_ticks = old.ticks_for(spec.key)
            new_raw = ticks_to_raw_unit(old_ticks, new_tck, spec.unit)
            new_ticks = time_to_ticks(new_raw * spec.scale, new_tck)
            if new_raw != old_raw:
                result.timings[spec.key] = new_raw
                changes.append(
                    RecalcChange(spec.key, spec.label, old_raw, new_raw, spec.unit, old_ticks, new_ticks)
                )
        result.tck_ps = new_tck
        if result.fmt == "xmp" and result.cl_mask:
            # Маска остаётся прежней: CL в тактах не изменился. Если маска не
            # покрывала требуемый CL, добавляем его.
            req = result.required_cl
            if not any(cl >= req for cl in result.supported_cls) and 20 <= req <= 98:
                result.cl_mask = cls_to_mask([even_ceil_cl(req)])
        new_cl = result.cl_ticks
        if new_cl != old.cl_ticks:
            changes.append(RecalcChange("CL", "CL (эфф.)", old.cl_ticks, new_cl, "tCK", old.cl_ticks, new_cl))
        summary = (
            f"{old_rate} → {new_rate} MT/s · CL {new_cl} · такты сохранены · "
            f"tAA {old.time_ns('tAA'):.3f} → {result.time_ns('tAA'):.3f} нс."
        )

    # Страховка: если после сдвига маска не покрывает CL, добавляем валидный CL.
    if result.fmt == "xmp":
        req = result.required_cl
        supported = result.supported_cls
        if supported and not any(cl >= req for cl in supported):
            target = even_ceil_cl(req)
            if cl_is_valid(target):
                result.cl_mask = cls_to_mask([target])
            else:
                result.cl_mask = 0
        elif result.cl_mask == 0:
            target = even_ceil_cl(req)
            if cl_is_valid(target):
                result.cl_mask = cls_to_mask([target])
    result.crc_ok = True
    return RecalcResult(result, old_rate, new_rate, mode, changes, summary)


def preview_rate_ticks(profile: Profile, rate_mt: int) -> dict[str, int]:
    """Такты, которые получились бы при смене только частоты (для подсказок UI)."""
    tck = tck_from_rate(_validate_rate(rate_mt))
    return {s.key: time_to_ticks(profile.timings.get(s.key, 0) * s.scale, tck) for s in TIMING_SPECS}


# --- Шаблон нового профиля -------------------------------------------------
# Типовой ориентир 6000 CL30-38-38-96. Это не гарантия стабильности на
# конкретном модуле: шаблон предназначен как удобная отправная точка.
_TEMPLATE_RAW_6000: dict[str, int] = {
    "tAA": 10000,
    "tRCD": 12666,
    "tRP": 12666,
    "tRAS": 32000,
    "tRC": 44666,
    "tWR": 30000,
    "tRFC1": 295,
    "tRFC2": 160,
    "tRFCsb": 130,
    "tRRD_L": 5000,
    "tCCD_L": 5000,
    "tCCD_L_WR": 20000,
    "tCCD_L_WR2": 10000,
    "tFAW": 26666,
    "tCCD_L_WTR": 10000,
    "tCCD_S_WTR": 5000,
    "tRTP": 7500,
}


def make_template_profile(fmt: str, rate_mt: int, slot: SlotId | None = None) -> Profile:
    """Создать типовой профиль-заготовку для выбранного формата и частоты."""
    rate = _validate_rate(rate_mt)
    if fmt not in ("xmp", "expo"):
        raise ValueError("Формат должен быть xmp или expo")
    if slot is None:
        slot = SlotId(fmt, 1)
    profile = Profile(
        slot=SlotId(fmt, 1),
        tck_ps=tck_from_rate(6000),
        timings=dict(_TEMPLATE_RAW_6000),
        vdd_mv=1350,
        vddq_mv=1350,
        vpp_mv=1800,
        vmemctrl_mv=1100,
        cl_mask=cls_to_mask([30]),
        command_rate=2,
        name="STUDIO 6000 CL30" if fmt == "xmp" else "",
    )
    if rate != 6000:
        profile = recalc_profile(profile, rate, MODE_PRESERVE_NS).profile
    profile.slot = slot
    if fmt == "xmp" and slot.index <= 3:
        profile.name = f"STUDIO {rate} CL{profile.cl_ticks}"[:16].rstrip()
    elif fmt == "expo":
        profile.name = ""
        profile.cl_mask = 0
        profile.command_rate = 0
        profile.boost_flags = 0
        profile.lowers = {}
    profile.raw_block = b""
    profile.enabled = True
    profile.crc_ok = True
    return profile
